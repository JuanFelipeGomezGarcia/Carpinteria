"""Validación del expediente completo, verificación de colegio/vigencia/contrato y reportes JSON/HTML."""

from __future__ import annotations

import base64
import html
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.classifier import ClassificationResult
from core.pdf_processor import PageInfo, compact_normalize, normalize_text
from core.signature_checker import SignatureCheckResult

# Palabras genéricas de nombres de colegios que se excluyen al comparar con la carpeta
STOPWORDS_COLEGIO = {
    "IE", "IED", "IER", "IET", "IEM", "INS", "INST", "INSTITUCION", "EDUCATIVA",
    "COLEGIO", "COL", "ESCUELA", "SEDE", "DE", "DEL", "LA", "EL", "LOS", "LAS",
    "Y", "E", "DEPARTAMENTAL", "MUNICIPAL", "TECNICA", "RURAL", "URBANA",
    "OFICIAL", "NACIONAL", "CENTRO", "EDUCATIVO",
}


@dataclass
class FinancialValidation:
    """Cuadre financiero entre la suma de los egresos y el valor del contrato."""

    valor_contrato: float | None = None
    fuente_valor_contrato: str | None = None
    egresos_detalle: list[dict[str, Any]] = field(default_factory=list)
    suma_egresos: float = 0.0
    suma_egresos_neto: float = 0.0
    saldo_liberado: float | None = None
    estado: str = "SIN_EGRESOS"  # "CUADRA", "CUADRA_CON_LIBERACION", "NO_CUADRA", "SIN_EGRESOS", "NO_VERIFICABLE"
    diferencia: float = 0.0
    mensaje: str = ""


@dataclass
class ContextValidation:
    """Resultado de la validación por OCR de colegio, vigencia y número de contrato (solo warning)."""

    colegio_esperado: str | None = None
    colegio_detectado: str | None = None
    colegio_coincide: bool = True
    warning_colegio: str | None = None

    vigencia_esperada: str | None = None
    vigencia_detectada: str | None = None
    vigencia_coincide: bool = True
    warning_vigencia: str | None = None

    contrato_esperado: str | None = None
    contrato_detectado: str | None = None
    contrato_coincide: bool = True
    contratos_mezclados: list[str] = field(default_factory=list)
    warning_contrato: str | None = None


@dataclass
class DocumentAudit:
    """Estado de auditoría de un documento oficial (1..13 obligatorios + #14 opcional)."""

    numero: int
    doc_id: str
    nombre: str
    nombre_archivo: str
    encontrado: bool
    obligatorio: bool = True
    paginas_encontradas: int = 0
    paginas_esperadas_min: int = 1
    paginas_esperadas_max: int = 1
    instancias_cantidad: int = 0
    archivos_generados: list[str] = field(default_factory=list)
    secciones_faltantes: list[str] = field(default_factory=list)
    alerta_paginas: str | None = None
    firmas: list[SignatureCheckResult] = field(default_factory=list)
    paginas_rotadas: int = 0
    uso_ollama: bool = False
    numero_contrato_esperado: str | None = None
    numero_contrato_detectado: str | None = None
    numeros_contrato_encontrados: list[str] = field(default_factory=list)
    contrato_coincide: bool = True

    @property
    def tiene_problemas(self) -> bool:
        if not self.encontrado:
            return self.obligatorio
        if self.alerta_paginas or self.secciones_faltantes:
            return True
        if not self.contrato_coincide:
            return True
        if any(f.estado != "FIRMADO" for f in self.firmas):
            return True
        return False

    @property
    def cumple_todo(self) -> bool:
        """Check verde: encontrado + todas las hojas/secciones + N° contrato coincide + todas las firmas válidas."""
        return self.encontrado and not self.tiene_problemas

    @property
    def resumen_estado_corto(self) -> str:
        if not self.encontrado:
            return "Falta el documento" if self.obligatorio else "Opcional (no incluido)"
        problemas: list[str] = []
        if not self.contrato_coincide:
            det = self.numero_contrato_detectado or "N/D"
            esp = self.numero_contrato_esperado or "?"
            problemas.append(f"N° contrato {det} ≠ {esp}")
        if self.alerta_paginas:
            problemas.append(self.alerta_paginas)
        firmas_mal = [f for f in self.firmas if f.estado != "FIRMADO"]
        if firmas_mal:
            detalle_f = ", ".join(f"{f.rol} ({f.estado})" for f in firmas_mal)
            problemas.append(f"Firmas: {detalle_f}")
        if not problemas:
            extra = (
                f" ({self.instancias_cantidad} archivos)"
                if self.instancias_cantidad > 1
                else f" ({self.paginas_encontradas} pág.)"
            )
            return f"Cumple con todo{extra}"
        return " | ".join(problemas)


@dataclass
class ContractReport:
    """Resumen completo tras organizar y auditar una carpeta de contrato."""

    carpeta_contrato: str
    fecha_proceso: str
    pdfs_entrada: list[str]
    total_paginas_entrada: int
    documentos_auditoria: list[DocumentAudit]
    otros_documentos_paginas: int
    otros_documentos_archivo: str | None
    paginas_rotadas_total: int
    llamadas_ollama_clasificacion: int
    llamadas_ollama_firmas: int
    ollama_estado: str
    paginas_en_blanco_omitidas: int = 0
    fotos_convertidas: int = 0
    duracion_segundos: float = 0.0
    validacion_contexto: ContextValidation = field(default_factory=ContextValidation)
    validacion_financiera: FinancialValidation = field(default_factory=FinancialValidation)
    archivos_no_soportados: list[str] = field(default_factory=list)
    advertencias_generales: list[str] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)
    resumen_html_path: str | None = None
    resumen_json_path: str | None = None
    paginas_clasificadas: list[tuple[PageInfo, ClassificationResult]] = field(
        default_factory=list, repr=False
    )
    paginas_por_archivo_final: dict[int, str] = field(default_factory=dict, repr=False)
    paginas_omitidas: list[tuple[PageInfo, str]] = field(default_factory=list, repr=False)

    @property
    def documentos_obligatorios(self) -> list[DocumentAudit]:
        return [d for d in self.documentos_auditoria if d.obligatorio]

    @property
    def documentos_opcionales(self) -> list[DocumentAudit]:
        return [d for d in self.documentos_auditoria if not d.obligatorio]

    @property
    def documentos_faltantes(self) -> list[DocumentAudit]:
        return [d for d in self.documentos_auditoria if d.obligatorio and not d.encontrado]

    @property
    def documentos_con_alerta_paginas(self) -> list[DocumentAudit]:
        return [
            d for d in self.documentos_auditoria
            if d.encontrado and (d.alerta_paginas or d.secciones_faltantes)
        ]

    @property
    def documentos_con_alerta_contrato(self) -> list[DocumentAudit]:
        return [
            d for d in self.documentos_auditoria
            if d.encontrado and not d.contrato_coincide
        ]

    @property
    def alertas_firmas(self) -> list[SignatureCheckResult]:
        out: list[SignatureCheckResult] = []
        for d in self.documentos_auditoria:
            for f in d.firmas:
                if f.estado != "FIRMADO":
                    out.append(f)
        return out

    @property
    def documentos_ok(self) -> list[DocumentAudit]:
        return [d for d in self.documentos_auditoria if d.obligatorio and d.cumple_todo]


def inferir_colegio_y_vigencia(carpeta_contrato: Path) -> tuple[str | None, str | None]:
    """
    Infiere (colegio, vigencia) a partir de la estructura estándar:
    .../<Colegio>/<Vigencia>/Contratos/<Contrato>
    """
    try:
        padre = carpeta_contrato.parent
        if padre.name.strip().lower() == "contratos":
            vigencia = padre.parent.name.strip()
            colegio = padre.parent.parent.name.strip()
            return (colegio or None), (vigencia or None)
    except Exception:
        pass
    return None, None


def _extraer_numero_carpeta_contrato(nombre_carpeta: str) -> str | None:
    """Extrae el número principal de una carpeta como 'Contrato 14' o '014' -> '14'."""
    nums = re.findall(r"\d+", nombre_carpeta)
    if not nums:
        return None
    # Ignorar años de 4 dígitos si vienen en el nombre (ej. 'Contrato 14 - 2026')
    sin_anios = [n for n in nums if not (len(n) == 4 and 2018 <= int(n) <= 2035)]
    elegido = sin_anios[0] if sin_anios else nums[0]
    return str(int(elegido))


def _tokens_distintivos_colegio(nombre_colegio: str) -> list[str]:
    norm = normalize_text(nombre_colegio)
    tokens = [t for t in re.findall(r"[A-Z0-9]+", norm) if len(t) >= 2 and t not in STOPWORDS_COLEGIO]
    if not tokens:
        tokens = [t for t in re.findall(r"[A-Z0-9]+", norm) if len(t) >= 2]
    return tokens


def _extraer_colegio_detectado_en_paginas(pages: list[PageInfo]) -> str | None:
    candidatos: Counter[str] = Counter()
    for p in pages:
        lineas = [ln.strip() for ln in (p.title_text or p.header_text).splitlines() if ln.strip()]
        for ln in lineas[:3]:
            comp = compact_normalize(ln)
            if any(pref in comp for pref in ("INSTITUCIONEDUCATIVA", "COLEGIO", "CENTROEDUCATIVO", "ESCUELA")):
                limpio = re.sub(r"\s+", " ", ln).strip()
                if len(limpio) >= 8:
                    candidatos[limpio] += 1
                    break
    if not candidatos:
        return None
    return candidatos.most_common(1)[0][0]


def validar_contexto_contrato(
    pages: list[PageInfo],
    carpeta_contrato: Path,
    colegio_esperado: str | None = None,
    vigencia_esperada: str | None = None,
    contrato_esperado: str | None = None,
) -> ContextValidation:
    """
    Valida mediante OCR si los documentos pertenecen al colegio, vigencia y número de contrato
    seleccionados (y si se mezclaron hojas de otro número de contrato).
    Solo genera advertencias (warning); nunca bloquea el ordenamiento.
    """
    col_inf, vig_inf = inferir_colegio_y_vigencia(carpeta_contrato)
    colegio_obj = (colegio_esperado or col_inf or "").strip() or None
    vigencia_raw = (vigencia_esperada or vig_inf or "").strip() or None
    # Soportar carpetas tipo "2026" o "Vigencia 2026" / "Año 2026"
    m_vig = re.search(r"(20\d{2})", vigencia_raw) if vigencia_raw else None
    vigencia_obj = m_vig.group(1) if m_vig else vigencia_raw

    contrato_raw = (contrato_esperado or carpeta_contrato.name).strip()
    num_contrato_obj = _extraer_numero_carpeta_contrato(contrato_raw)

    res = ContextValidation(
        colegio_esperado=colegio_obj,
        vigencia_esperada=vigencia_obj,
        contrato_esperado=num_contrato_obj,
    )

    if not pages:
        return res

    # --- 1. Validación de Colegio ---
    colegio_detectado = _extraer_colegio_detectado_en_paginas(pages)
    res.colegio_detectado = colegio_detectado

    if colegio_obj:
        tokens_dist = _tokens_distintivos_colegio(colegio_obj)
        if tokens_dist:
            paginas_con_texto = 0
            paginas_coinciden = 0
            for p in pages:
                comp_full = compact_normalize(p.full_text)
                if len(comp_full) < 30:
                    continue
                paginas_con_texto += 1
                if all(tok in comp_full for tok in tokens_dist):
                    paginas_coinciden += 1

            if paginas_con_texto > 0 and paginas_coinciden == 0:
                res.colegio_coincide = False
                det_txt = f" (en los documentos se leyó: '{colegio_detectado}')" if colegio_detectado else ""
                res.warning_colegio = (
                    f"Posible colegio equivocado: seleccionaste la carpeta '{colegio_obj}', "
                    f"pero ese nombre no aparece en los documentos del contrato{det_txt}. "
                    "El contrato se organizó de todas maneras; verifica que esté en la institución correcta."
                )

    # --- 2. Validación de Vigencia (Año) ---
    votos_anios: Counter[str] = Counter()
    for p in pages:
        comp_title = compact_normalize(p.title_text or p.header_text)
        comp_full = compact_normalize(p.full_text)
        norm_full = normalize_text(p.full_text)

        for anio in re.findall(r"N[°ºO\.]?\d{1,5}DE(20\d{2})", comp_title):
            if 2018 <= int(anio) <= 2035:
                votos_anios[anio] += 3

        for anio in re.findall(r"VIGENCIA(20\d{2})", comp_full):
            if 2018 <= int(anio) <= 2035:
                votos_anios[anio] += 3

        for anio in re.findall(r"\b\d{1,2}/\d{1,2}/(20\d{2})\b", norm_full):
            if 2018 <= int(anio) <= 2035:
                votos_anios[anio] += 2

        for anio in re.findall(
            r"(?:EXPEDIDO|SEFIRMA|DADAEN|FIRMAN|ENCONSTANCIA|NOVIEMBRE|DICIEMBRE|ENERO|FEBRERO|MARZO|ABRIL|MAYO|JUNIO|JULIO|AGOSTO|SEPTIEMBRE|OCTUBRE)[A-Z0-9]{0,25}DE(20\d{2})",
            comp_full,
        ):
            if 2018 <= int(anio) <= 2035:
                votos_anios[anio] += 1

    if votos_anios:
        anio_dominante = votos_anios.most_common(1)[0][0]
        res.vigencia_detectada = anio_dominante
        if vigencia_obj and re.fullmatch(r"20\d{2}", vigencia_obj):
            if anio_dominante != vigencia_obj:
                res.vigencia_coincide = False
                res.warning_vigencia = (
                    f"Posible vigencia equivocada: seleccionaste el año '{vigencia_obj}', "
                    f"pero los documentos corresponden mayoritariamente a la vigencia '{anio_dominante}'. "
                    "El contrato se organizó de todas maneras; verifica la carpeta del año."
                )

    # --- 3. Validación de Número de Contrato (evitando confundir con N° de Orden de Pago / Egreso / Acta recibido) ---
    votos_contrato: Counter[str] = Counter()
    for p in pages:
        comp_title = compact_normalize(p.title_text or p.header_text)
        norm_full = normalize_text(p.full_text)

        # Títulos de documentos numerados con el número del contrato (ej. CONTRATO N° 014 DE 2026, CDP N° 014 DE 2026)
        es_titulo_consecutivo_propio = any(
            kw in comp_title
            for kw in (
                "ORDENDEPAGO",
                "COMPROBANTEDEEGRESO",
                "RECIBIDOASATISFACCION",
                "LIBERACIONDESALDOS",
            )
        )
        if not es_titulo_consecutivo_propio:
            for num in re.findall(
                r"(?:CONTRATO|PRESUPUESTAL|CONVENIENCIA|CONTRACTUAL)N[°ºO\.]?0*(\d{1,5})DE20\d{2}",
                comp_title,
            ):
                if int(num) > 0:
                    votos_contrato[str(int(num))] += 3

        # Fila 'N° CONTRATO  014' dentro de las tablas de datos (incluye #3, #6, #8, #9, #10, #11)
        for num in re.findall(r"N[°ºO\.]?\s*CONTRATO\s*[:\s]*0*(\d{1,5})\b", norm_full):
            if int(num) > 0:
                votos_contrato[str(int(num))] += 2

    if votos_contrato:
        contrato_dom, votos_dom = votos_contrato.most_common(1)[0]
        res.contrato_detectado = contrato_dom

        # Detectar si se mezclaron hojas de otro número de contrato (con evidencia clara >= 3 pts)
        otros_contratos = [
            num for num, pts in votos_contrato.items()
            if num != contrato_dom and pts >= 3
        ]
        if otros_contratos:
            res.contratos_mezclados = sorted([contrato_dom, *otros_contratos], key=int)

        partes_warn: list[str] = []
        if num_contrato_obj and contrato_dom != num_contrato_obj:
            res.contrato_coincide = False
            partes_warn.append(
                f"seleccionaste '{contrato_raw}' (N° {num_contrato_obj}), "
                f"pero los documentos corresponden al Contrato N° {contrato_dom}"
            )
        if res.contratos_mezclados:
            res.contrato_coincide = False
            partes_warn.append(
                f"se detectaron hojas con distintos números de contrato ({', '.join(res.contratos_mezclados)}); "
                "verifica que no se haya mezclado un documento de otro contrato"
            )
        if partes_warn:
            res.warning_contrato = (
                "Posible número de contrato equivocado o mezclado: "
                + "; además, ".join(partes_warn)
                + ". El contrato se organizó de todas maneras."
            )

    return res


# Alias de compatibilidad
validar_colegio_y_vigencia = validar_contexto_contrato


def formatear_cop(valor: float) -> str:
    """Formatea un valor numérico al formato monetario colombiano (ej. $ 8.050.000,00)."""
    entero = int(round(valor * 100))
    signo = "-" if entero < 0 else ""
    entero = abs(entero)
    pesos = entero // 100
    centavos = entero % 100
    pesos_str = f"{pesos:,}".replace(",", ".")
    return f"{signo}$ {pesos_str},{centavos:02d}"


def _parse_monto_col(texto: str) -> float | None:
    """
    Convierte un monto en formato colombiano ('$ 8.050.000,00', '714.000,00', '8.050.000') a float.
    """
    if not texto:
        return None
    limpio = re.sub(r"[^\d\.,]", "", texto.strip())
    if not limpio:
        return None
    # Caso estándar colombiano: puntos de miles y coma decimal (ej. 8.050.000,00)
    if "," in limpio:
        partes = limpio.rsplit(",", 1)
        ent = partes[0].replace(".", "").replace(",", "")
        dec = partes[1] if len(partes[1]) <= 2 else ""
        if not ent.isdigit():
            return None
        val = float(f"{ent}.{dec}" if dec else ent)
        return val if val > 0 else None
    # Sin coma: puntos como separadores de miles (ej. 8.050.000)
    solo_dig = limpio.replace(".", "")
    if solo_dig.isdigit():
        val = float(solo_dig)
        return val if val >= 1000 else None
    return None


def _buscar_monto_tras_etiqueta(texto: str, patrones_etiqueta: list[str]) -> float | None:
    """
    Busca el primer monto monetario colombiano que aparezca justo después de una etiqueta.
    Prioriza montos con formato colombiano completo (con puntos de miles, ej. 8.050.000,00)
    para evitar fragmentos truncados por OCR (ej. 'S8050').
    """
    norm = normalize_text(texto)
    # 1. Preferir montos con puntos de miles explícitos (ej. 8.050.000,00 o 714.000,00)
    for pat in patrones_etiqueta:
        for m in re.finditer(pat, norm):
            ventana = norm[m.end() : m.end() + 110]
            m_val = re.search(r"(?:\$\s*)?(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?)", ventana)
            if m_val:
                val = _parse_monto_col(m_val.group(1))
                if val is not None and val >= 10000:
                    return val

    # 2. Respaldo para montos sin puntos de miles (ej. 714000,00)
    for pat in patrones_etiqueta:
        for m in re.finditer(pat, norm):
            ventana = norm[m.end() : m.end() + 90]
            m_val = re.search(r"(?:\$\s*)?(\d{5,}(?:,\d{1,2})?)", ventana)
            if m_val:
                val = _parse_monto_col(m_val.group(1))
                if val is not None and val >= 10000:
                    return val
    return None


def _extraer_valor_contrato(
    instancias_por_doc: dict[str, list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]]]
) -> tuple[float | None, str | None]:
    """
    Extrae el valor total del contrato usando consenso entre los documentos del expediente
    (#4 Contrato, #1 CDP, #3 Resolución, #5 RP, #2 Estudio previo, #6 Designación, #7 Acta inicio,
    #8 Informe, #12 Liquidación) para ser inmune a errores puntuales de OCR en una hoja.
    """
    fuentes = [
        ("contrato", [r"TOTAL\.\.\.", r"VALOR\s+DEL\s+PRESENTE\s+CONTRATO", r"VALOR\s+DEL\s+CONTRATO"]),
        ("cdp", [r"DISPONIBILIDAD\b", r"\bVALOR\b"]),
        ("rp", [r"\bVALOR\b"]),
        ("resolucion_adjudicacion", [r"\bVALOR\b"]),
        ("estudio_previo", [r"TOTAL\.\.\.", r"VALOR\s+ESTIMADO"]),
        ("designacion_supervision", [r"\bVALOR\b"]),
        ("acta_inicio", [r"\bVALOR\b"]),
        ("informe_supervision", [r"VALOR\s+TOTAL\s+DEL\s+CONTRATO", r"\bVALOR\b"]),
        ("acta_liquidacion", [r"VALOR\s+TOTAL\s+DEL\s+CONTRATO", r"\bVALOR\b"]),
    ]

    votos: Counter[float] = Counter()
    primera_fuente: dict[float, str] = {}

    for doc_id, patrones in fuentes:
        insts = instancias_por_doc.get(doc_id, [])
        if not insts:
            continue
        nombre_arch, items = insts[0]
        texto_doc = "\n".join(p.full_text for p, _ in items)
        val = _buscar_monto_tras_etiqueta(texto_doc, patrones)
        if val is None:
            for m_par in re.finditer(r"\(\s*\$?\s*(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?)\s*\)", texto_doc):
                v = _parse_monto_col(m_par.group(1))
                if v is not None and v >= 10000:
                    val = v
                    break
        if val is not None:
            # Peso extra a Contrato, CDP y RP
            peso = 2 if doc_id in ("contrato", "cdp", "rp") else 1
            votos[val] += peso
            primera_fuente.setdefault(val, nombre_arch)

    if not votos:
        return None, None

    valor_ganador = votos.most_common(1)[0][0]
    return valor_ganador, primera_fuente[valor_ganador]


def _extraer_valores_egreso(page: PageInfo) -> tuple[float | None, float | None]:
    """
    Extrae (valor_bruto, valor_neto) de un Comprobante de Egreso (#11):
    - valor_bruto: 'TOTAL FACTURA...' (si no aparece, 'VALOR' de Imputación Presupuestal).
      Es el monto que se compara contra el valor total del contrato (antes de retenciones).
    - valor_neto: 'NETO A PAGAR...' (después de Reteiva/Reteica/Estampillas).
    """
    texto = page.full_text
    bruto = _buscar_monto_tras_etiqueta(
        texto,
        [
            r"TOTAL\s+FACTURA\.*",
            r"IMPUTACION\s+PRESUPUESTAL[\s\S]{0,160}\bVALOR\b",
            r"\bVALOR\b",
        ],
    )
    neto = _buscar_monto_tras_etiqueta(
        texto,
        [r"NETO\s+A\s+PAGAR\.*"],
    )
    if bruto is None and neto is not None:
        bruto = neto
    return bruto, neto


def _extraer_saldo_liberado(
    instancias_por_doc: dict[str, list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]]]
) -> float | None:
    """Extrae el valor de 'SALDO A LIBERAR' del documento #14 si vino en el contrato."""
    insts = instancias_por_doc.get("liberacion_saldos", [])
    if not insts:
        return None
    _, items = insts[0]
    # Preferir última página (donde aparece la tabla SALDO A LIBERAR)
    val = _buscar_monto_tras_etiqueta(
        items[-1][0].full_text,
        [r"SALDO\s+A\s+LIBERAR", r"\bVALOR\b"],
    )
    if val is not None:
        return val
    texto_todo = "\n".join(p.full_text for p, _ in items)
    return _buscar_monto_tras_etiqueta(
        texto_todo,
        [r"SALDO\s+POR\s+VALOR\s+DE", r"LIBERAR\s+DEL\s+CONTRATO"],
    )


def validar_valores_egresos_vs_contrato(
    instancias_por_doc: dict[str, list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]]]
) -> FinancialValidation:
    """Suma los valores de todos los egresos (#11) y verifica si cuadran con el valor del contrato."""
    valor_contrato, fuente_contrato = _extraer_valor_contrato(instancias_por_doc)
    egresos_insts = instancias_por_doc.get("egreso", [])
    saldo_liberado = _extraer_saldo_liberado(instancias_por_doc)

    if not egresos_insts:
        return FinancialValidation(
            valor_contrato=valor_contrato,
            fuente_valor_contrato=fuente_contrato,
            saldo_liberado=saldo_liberado,
            estado="SIN_EGRESOS",
            mensaje=(
                f"Valor del contrato ({fuente_contrato}): {formatear_cop(valor_contrato)}. "
                "Aún no hay egresos para comparar."
                if valor_contrato is not None
                else "No se encontraron egresos en la carpeta."
            ),
        )

    detalle: list[dict[str, Any]] = []
    suma_bruto = 0.0
    suma_neto = 0.0
    faltan_valores = False

    for nombre_arch, items_eg in egresos_insts:
        bruto, neto = _extraer_valores_egreso(items_eg[0][0])
        if bruto is None:
            faltan_valores = True
        else:
            suma_bruto += bruto
        if neto is not None:
            suma_neto += neto
        detalle.append(
            {
                "archivo": nombre_arch,
                "valor_bruto": bruto,
                "valor_neto": neto,
            }
        )

    if valor_contrato is None or faltan_valores:
        return FinancialValidation(
            valor_contrato=valor_contrato,
            fuente_valor_contrato=fuente_contrato,
            egresos_detalle=detalle,
            suma_egresos=suma_bruto,
            suma_egresos_neto=suma_neto,
            saldo_liberado=saldo_liberado,
            estado="NO_VERIFICABLE",
            mensaje="No se pudo leer con certeza el valor numérico de todos los egresos o del contrato por OCR.",
        )

    diff = suma_bruto - valor_contrato
    n_eg = len(detalle)

    if abs(diff) <= 1.0:
        return FinancialValidation(
            valor_contrato=valor_contrato,
            fuente_valor_contrato=fuente_contrato,
            egresos_detalle=detalle,
            suma_egresos=suma_bruto,
            suma_egresos_neto=suma_neto,
            saldo_liberado=saldo_liberado,
            estado="CUADRA",
            diferencia=0.0,
            mensaje=(
                f"La suma de los egresos ({formatear_cop(suma_bruto)} en {n_eg} egreso(s)) "
                f"coincide exactamente con el valor del contrato ({formatear_cop(valor_contrato)})."
            ),
        )

    if saldo_liberado is not None and abs((suma_bruto + saldo_liberado) - valor_contrato) <= 1.0:
        return FinancialValidation(
            valor_contrato=valor_contrato,
            fuente_valor_contrato=fuente_contrato,
            egresos_detalle=detalle,
            suma_egresos=suma_bruto,
            suma_egresos_neto=suma_neto,
            saldo_liberado=saldo_liberado,
            estado="CUADRA_CON_LIBERACION",
            diferencia=0.0,
            mensaje=(
                f"La suma de los egresos ({formatear_cop(suma_bruto)}) + liberación de saldos "
                f"({formatear_cop(saldo_liberado)}) coincide con el valor del contrato ({formatear_cop(valor_contrato)})."
            ),
        )

    return FinancialValidation(
        valor_contrato=valor_contrato,
        fuente_valor_contrato=fuente_contrato,
        egresos_detalle=detalle,
        suma_egresos=suma_bruto,
        suma_egresos_neto=suma_neto,
        saldo_liberado=saldo_liberado,
        estado="NO_CUADRA",
        diferencia=diff,
        mensaje=(
            f"La suma de los egresos ({formatear_cop(suma_bruto)} en {n_eg} egreso(s)) NO coincide "
            f"con el valor del contrato ({formatear_cop(valor_contrato)}). "
            f"Diferencia: {formatear_cop(diff)}."
        ),
    )


DOCS_TITULO_CONSECUTIVO_PROPIO = {
    "acta_recibido",
    "orden_pago",
    "egreso",
    "liberacion_saldos",
}


def extraer_numero_contrato_de_documento(
    doc_id: str,
    instancias: list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]],
) -> tuple[str | None, list[str]]:
    """
    Extrae el número de contrato detectado en un documento específico (o en cada una de
    sus instancias si es múltiple: #9, #10, #11).

    - En documentos cuyo título tiene consecutivo propio (#9, #10, #11, #14), ignora el
      número del título y lee únicamente el número de contrato en tabla/cuerpo
      ('N° CONTRATO 014', 'CONTRATO N° 004 DE LA VIGENCIA 2026').
    - En los demás documentos (#1..#8, #12, #13), combina título (tolerante a OCR tipo
      "N' 014 ot 2026") y menciones explícitas de 'N° CONTRATO'.

    Retorna `(texto_resumen, lista_numeros_unicos_ordenados)`.
    """
    numeros_por_instancia: list[str] = []

    for _, items_inst in instancias:
        votos: Counter[str] = Counter()
        for pg, _ in items_inst:
            raw_title = pg.title_text or pg.header_text or ""
            raw_full = pg.full_text or ""
            norm_title = normalize_text(raw_title)
            norm_full = normalize_text(raw_full)
            comp_title = compact_normalize(raw_title)

            # 1. Fila de tabla 'N° CONTRATO  014' (señal más confiable en #3, #6, #8, #9, #10, #11, #14)
            for num in re.findall(r"N[°ºO\.\'´`]?\s*CONTRATO\s*[:\-\s]*0*(\d{1,5})\b", norm_full):
                if 0 < int(num) < 2000:
                    votos[str(int(num))] += 5

            # 2. Frase explícita 'CONTRATO N° 014 DE 2026' o 'CONTRATO N° 004 DE LA VIGENCIA 2026'
            for num in re.findall(
                r"CONTRATO\s+(?:NO?\.?|N[°ºO\.\'´`]?|#)\s*0*(\d{1,5})\s+(?:DE|DEL|OT|0E|0T)\s+(?:LA\s+VIGENCIA\s+)?20\d{2}\b",
                norm_full,
            ):
                if 0 < int(num) < 2000:
                    votos[str(int(num))] += 4

            # 3. Título del documento (solo cuando el título lleva el N° del contrato, NO en #9/#10/#11/#14)
            if doc_id not in DOCS_TITULO_CONSECUTIVO_PROPIO:
                for num in re.findall(
                    r"(?:CONTRATO|PRESUPUESTAL|CONVENIENCIA|CONTRACTUAL|RESOLUCION|ADJUDICACION|SUPERVISION|INICIO|LIQUIDACION)\s*"
                    r"(?:NO?\.?|N[°ºO\.\'´`]?|#)?\s*0*(\d{1,5})\s*(?:DE|DEL|OT|0E|0T)\s*20\d{2}\b",
                    norm_title,
                ):
                    if 0 < int(num) < 2000:
                        votos[str(int(num))] += 4

                # Versión compacta (por si OCR pegó espacios: 'PRESUPUESTALN014DE2026')
                for num in re.findall(
                    r"(?:CONTRATO|PRESUPUESTAL|CONVENIENCIA|CONTRACTUAL|RESOLUCION|ADJUDICACION|SUPERVISION|INICIO|LIQUIDACION)"
                    r"N[°ºO\.]?0*(\d{1,5})(?:DE|OT)20\d{2}",
                    comp_title,
                ):
                    if 0 < int(num) < 2000:
                        votos[str(int(num))] += 3

            # 4. Respaldo en cuerpo para 'CONTRATO N° 014' (sin año pegado)
            for num in re.findall(
                r"\bCONTRATO\s+(?:NO\.?|N[°ºO\.\'´`])\s*0*(\d{1,5})\b",
                norm_full,
            ):
                if 0 < int(num) < 2000:
                    votos[str(int(num))] += 2

        if votos:
            # Si una instancia solo tiene 1 número o uno claramente dominante, tomar ese;
            # si dentro de un mismo documento multipágina se mezclaron 2 contratos distintos con fuerza, conservar ambos.
            top_n, top_v = votos.most_common(1)[0]
            numeros_por_instancia.append(top_n)
            for otro_n, otro_v in votos.most_common()[1:]:
                if otro_v >= 4 and otro_v >= top_v * 0.4:
                    numeros_por_instancia.append(otro_n)

    unicos = list(dict.fromkeys(numeros_por_instancia))
    if not unicos:
        return None, []
    return ", ".join(unicos), unicos


def evaluar_documento(
    doc_spec: dict[str, Any],
    instancias: list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]],
    firmas_doc: list[SignatureCheckResult],
    contrato_esperado: str | None = None,
) -> DocumentAudit:
    """Evalúa completitud de páginas, secciones, N° de contrato y firmas de un documento oficial."""
    num = int(doc_spec["numero"])
    doc_id = doc_spec["id"]
    obligatorio = bool(doc_spec.get("obligatorio", True))
    pmin = int(doc_spec.get("paginas_esperadas_min", 1))
    pmax = int(doc_spec.get("paginas_esperadas_max", 1))

    if not instancias:
        return DocumentAudit(
            numero=num,
            doc_id=doc_id,
            nombre=doc_spec["nombre"],
            nombre_archivo=doc_spec["nombre_archivo"],
            encontrado=False,
            obligatorio=obligatorio,
            paginas_esperadas_min=pmin,
            paginas_esperadas_max=pmax,
            instancias_cantidad=0,
            numero_contrato_esperado=contrato_esperado,
            contrato_coincide=True,
        )

    archivos_gen = [nombre_arch for nombre_arch, _ in instancias]
    todos_items = [item for _, items_inst in instancias for item in items_inst]
    num_pags_total = len(todos_items)
    rotadas = sum(1 for p, _ in todos_items if p.rotation_applied % 360 != 0)
    uso_ollama = any(clf.metodo == "ollama_vision" for _, clf in todos_items) or any(
        f.metodo == "ollama_vision" for f in firmas_doc
    )

    num_cto_txt, nums_cto = extraer_numero_contrato_de_documento(doc_id, instancias)
    if contrato_esperado and nums_cto:
        contrato_coincide = all(n == contrato_esperado for n in nums_cto)
    else:
        contrato_coincide = True

    secciones_faltantes: list[str] = []
    alerta_paginas: str | None = None
    secciones_spec = doc_spec.get("secciones_orden", [])

    if doc_spec.get("permite_multiples", False) and len(instancias) > 1:
        alertas_inst: list[str] = []
        for nombre_arch, items_inst in instancias:
            n_p = len(items_inst)
            if n_p < pmin:
                alertas_inst.append(f"{nombre_arch}: {n_p} pág. (esperado mín. {pmin})")
            elif n_p > pmax:
                alertas_inst.append(f"{nombre_arch}: {n_p} pág. (esperado máx. {pmax})")
        if alertas_inst:
            alerta_paginas = "; ".join(alertas_inst)
    else:
        secciones_presentes: set[int] = set()
        for _, clf in todos_items:
            secciones_presentes.update(clf.secciones_encontradas)

        if len(secciones_spec) > 1:
            for sec in secciones_spec:
                if sec.get("obligatoria", True) and int(sec["orden"]) not in secciones_presentes:
                    secciones_faltantes.append(str(sec["nombre"]))

        if num_pags_total < pmin:
            alerta_paginas = (
                f"Tiene {num_pags_total} página(s), pero normalmente este formato tiene al menos {pmin}."
            )
        elif secciones_faltantes:
            alerta_paginas = (
                f"Posible página faltante: no se detectaron {len(secciones_faltantes)} sección(es) esperada(s)."
            )
        elif num_pags_total > pmax:
            alerta_paginas = (
                f"Tiene {num_pags_total} página(s) (más de las {pmax} habituales; revisa si hay páginas duplicadas)."
            )

    return DocumentAudit(
        numero=num,
        doc_id=doc_id,
        nombre=doc_spec["nombre"],
        nombre_archivo=doc_spec["nombre_archivo"],
        encontrado=True,
        obligatorio=obligatorio,
        paginas_encontradas=num_pags_total,
        paginas_esperadas_min=pmin,
        paginas_esperadas_max=pmax,
        instancias_cantidad=len(instancias),
        archivos_generados=archivos_gen,
        secciones_faltantes=secciones_faltantes,
        alerta_paginas=alerta_paginas,
        firmas=firmas_doc,
        paginas_rotadas=rotadas,
        uso_ollama=uso_ollama,
        numero_contrato_esperado=contrato_esperado,
        numero_contrato_detectado=num_cto_txt,
        numeros_contrato_encontrados=nums_cto,
        contrato_coincide=contrato_coincide,
    )


def guardar_reportes(carpeta_contrato: Path, report: ContractReport) -> None:
    """Guarda resumen_revision.json y resumen_revision.html dentro de la carpeta del contrato."""
    json_path = carpeta_contrato / "resumen_revision.json"
    html_path = carpeta_contrato / "resumen_revision.html"

    vc = report.validacion_contexto
    payload = {
        "carpeta_contrato": report.carpeta_contrato,
        "fecha_proceso": report.fecha_proceso,
        "duracion_segundos": round(report.duracion_segundos, 2),
        "pdfs_entrada": report.pdfs_entrada,
        "total_paginas_entrada": report.total_paginas_entrada,
        "paginas_en_blanco_omitidas": report.paginas_en_blanco_omitidas,
        "fotos_convertidas": report.fotos_convertidas,
        "paginas_rotadas_total": report.paginas_rotadas_total,
        "otros_documentos_archivo": report.otros_documentos_archivo,
        "otros_documentos_paginas": report.otros_documentos_paginas,
        "llamadas_ollama_clasificacion": report.llamadas_ollama_clasificacion,
        "llamadas_ollama_firmas": report.llamadas_ollama_firmas,
        "ollama_estado": report.ollama_estado,
        "validacion_contexto": {
            "colegio_esperado": vc.colegio_esperado,
            "colegio_detectado": vc.colegio_detectado,
            "colegio_coincide": vc.colegio_coincide,
            "warning_colegio": vc.warning_colegio,
            "vigencia_esperada": vc.vigencia_esperada,
            "vigencia_detectada": vc.vigencia_detectada,
            "vigencia_coincide": vc.vigencia_coincide,
            "warning_vigencia": vc.warning_vigencia,
            "contrato_esperado": vc.contrato_esperado,
            "contrato_detectado": vc.contrato_detectado,
            "contrato_coincide": vc.contrato_coincide,
            "contratos_mezclados": vc.contratos_mezclados,
            "warning_contrato": vc.warning_contrato,
        },
        "advertencias_generales": report.advertencias_generales,
        "errores": report.errores,
        "documentos": [
            {
                "numero": d.numero,
                "id": d.doc_id,
                "obligatorio": d.obligatorio,
                "nombre_archivo": d.nombre_archivo,
                "archivos_generados": d.archivos_generados,
                "instancias_cantidad": d.instancias_cantidad,
                "encontrado": d.encontrado,
                "cumple_todo": d.cumple_todo,
                "paginas_encontradas": d.paginas_encontradas,
                "alerta_paginas": d.alerta_paginas,
                "secciones_faltantes": d.secciones_faltantes,
                "paginas_rotadas": d.paginas_rotadas,
                "firmas": [
                    {
                        "archivo": f.doc_archivo,
                        "rol": f.rol,
                        "pagina_documento": f.pagina_documento,
                        "estado": f.estado,
                        "metodo": f.metodo,
                        "detalle": f.detalle,
                    }
                    for f in d.firmas
                ],
            }
            for d in report.documentos_auditoria
        ],
    }

    with json_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)

    warnings_html_items: list[str] = []
    if vc.warning_colegio:
        warnings_html_items.append(vc.warning_colegio)
    if vc.warning_vigencia:
        warnings_html_items.append(vc.warning_vigencia)
    if vc.warning_contrato:
        warnings_html_items.append(vc.warning_contrato)
    warnings_html_items.extend(report.advertencias_generales)

    warnings_block = ""
    if warnings_html_items:
        items_li = "".join(f"<li>{html.escape(w)}</li>" for w in warnings_html_items)
        warnings_block = (
            '<div style="border:1px solid #d97706;background:#fef3c7;padding:12px 16px;border-radius:8px;margin:14px 0;">'
            f'<b>⚠️ Advertencias importantes:</b><ul>{items_li}</ul></div>'
        )

    filas_html: list[str] = []
    for d in report.documentos_auditoria:
        archivos_lbl = (
            "<br>".join(html.escape(a) for a in d.archivos_generados)
            if d.archivos_generados
            else html.escape(d.nombre_archivo)
        )
        if not d.encontrado and not d.obligatorio:
            check = "➖"
            badge = '<span style="color:#6b7280;font-weight:bold;">➖ OPCIONAL</span>'
            obs = "Documento opcional; no vino incluido en este contrato."
        elif d.cumple_todo:
            check = "✅"
            badge = '<span style="color:#15803d;font-weight:bold;">✅ CUMPLE TODO</span>'
            rot_txt = f" ({d.paginas_rotadas} pág. enderezada(s))" if d.paginas_rotadas else ""
            opc_txt = " (Opcional incluido)" if not d.obligatorio else ""
            obs = f"{d.paginas_encontradas} página(s), hojas y firmas completas.{rot_txt}{opc_txt}"
        elif not d.encontrado:
            check = "❌"
            badge = '<span style="color:#b91c1c;font-weight:bold;">❌ FALTANTE</span>'
            obs = "No se encontró en los archivos (se respeta la numeración)."
        else:
            check = "❌"
            badge = '<span style="color:#b45309;font-weight:bold;">⚠️ INCOMPLETO / FIRMA</span>'
            partes = []
            if d.alerta_paginas:
                partes.append(html.escape(d.alerta_paginas))
            if d.secciones_faltantes:
                partes.append("Secciones no detectadas: " + html.escape(", ".join(d.secciones_faltantes[:5])))
            for f in d.firmas:
                if f.estado != "FIRMADO":
                    partes.append(
                        f"{html.escape(f.doc_archivo)} — Firma {html.escape(f.rol)} (pág. {f.pagina_documento}): {html.escape(f.estado)}"
                    )
            obs = "<br>".join(partes)

        filas_html.append(
            f"<tr><td style='text-align:center;font-size:18px;'>{check}</td>"
            f"<td>{d.numero}</td><td><b>{archivos_lbl}</b></td>"
            f"<td>{d.paginas_encontradas}</td><td>{badge}</td><td>{obs}</td></tr>"
        )

    firmas_cards = []
    for f in report.alertas_firmas:
        img_tag = ""
        if f.recorte_png:
            b64 = base64.b64encode(f.recorte_png).decode("ascii")
            img_tag = f'<img src="data:image/png;base64,{b64}" style="max-width:420px;border:1px solid #ccc;margin-top:8px;">'
        firmas_cards.append(
            f'<div style="border:1px solid #f59e0b;background:#fffbeb;padding:12px;margin:10px 0;border-radius:8px;">'
            f'<b>{html.escape(f.doc_archivo)}</b> — Pág. {f.pagina_documento} — Rol: <b>{html.escape(f.rol)}</b> '
            f'({html.escape(f.estado)})<br><small>{html.escape(f.detalle)}</small><br>{img_tag}</div>'
        )

    html_doc = f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Resumen de revisión - {html.escape(Path(report.carpeta_contrato).name)}</title>
<style>
  body {{ font-family: Segoe UI, Arial, sans-serif; margin: 24px; color: #1f2937; }}
  table {{ border-collapse: collapse; width: 100%; margin-top: 16px; }}
  th, td {{ border: 1px solid #d1d5db; padding: 8px 10px; text-align: left; }}
  th {{ background: #f3f4f6; }}
</style>
</head>
<body>
  <h2>Checklist de revisión del contrato (13 obligatorios + #14 opcional)</h2>
  <p><b>Carpeta:</b> {html.escape(report.carpeta_contrato)}<br>
     <b>Fecha:</b> {html.escape(report.fecha_proceso)} ({report.duracion_segundos:.1f}s)<br>
     <b>Obligatorios OK:</b> {len(report.documentos_ok)}/{len(report.documentos_obligatorios)} |
     <b>Páginas procesadas:</b> {report.total_paginas_entrada} |
     <b>En blanco omitidas:</b> {report.paginas_en_blanco_omitidas} |
     <b>Enderezadas:</b> {report.paginas_rotadas_total} |
     <b>Fotos a PDF:</b> {report.fotos_convertidas} |
     <b>Otros documentos:</b> {report.otros_documentos_paginas} pág. |
     <b>Consultas a Ollama:</b> {report.llamadas_ollama_clasificacion + report.llamadas_ollama_firmas}</p>
  {warnings_block}
  <table>
    <thead><tr><th>Check</th><th>#</th><th>Documento(s) generado(s)</th><th>Págs</th><th>Estado</th><th>Observaciones</th></tr></thead>
    <tbody>{''.join(filas_html)}</tbody>
  </table>
  {'<h3>Alertas de firmas para revisión visual</h3>' + ''.join(firmas_cards) if firmas_cards else ''}
</body>
</html>
"""
    html_path.write_text(html_doc, encoding="utf-8")

    report.resumen_json_path = str(json_path)
    report.resumen_html_path = str(html_path)
