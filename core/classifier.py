"""Clasificador local basado en catálogo de los 13 documentos + Otros documentos."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from core.pdf_processor import PageInfo, compact_normalize, normalize_text

# Subcadenas compactas de documentos soporte que claramente van en "Otros documentos.pdf"
OTROS_CONOCIDOS_COMPACTOS = (
    "CERTIFICADODEDISPONIBILIDADDETESORERIA",
    "CERTIFICADODEINHABILIDADESEINCOMPATIBILIDADES",
    "REGISTROUNICOTRIBUTARIO",
    "CERTIFICADODEEXISTENCIAYREPRESENTACION",
    "FACTURAELECTRONICADEVENTA",
    "POLIZADESEGURO",
    "ANTECEDENTESDISCIPLINARIOS",
    "ANTECEDENTESFISCALES",
    "ANTECEDENTESJUDICIALES",
    "PROCURADURIAGENERAL",
    "CONTRALORIAGENERAL",
    "PLANILLAINTEGRADADELIQUIDACION",
    "CEDULADECIUDADANIA",
    "CERTIFICACIONBANCARIA",
)


@dataclass
class ClassificationResult:
    """Resultado de clasificación de una página."""

    doc_id: str  # id del documento (o "otros_documentos")
    doc_numero: int | None  # 1..13 o None para Otros documentos
    doc_nombre: str
    nombre_archivo: str
    confianza: float
    dudosa: bool = False
    metodo: str = "ocr_reglas"  # "ocr_reglas" o "ollama_vision"
    secciones_encontradas: list[int] = field(default_factory=list)
    razon: str = ""


def _patron_tolerante_espacios(patron: str) -> str:
    """Convierte '\\s+' en '\\s*' para que funcione aunque el OCR pegue palabras sin espacios."""
    return patron.replace("\\s+", "\\s*")


def _match_patron(patron: str, texto_norm: str, texto_compact: str) -> bool:
    """Evalúa el patrón tanto sobre texto con espacios como sobre texto compacto sin espacios."""
    if re.search(patron, texto_norm):
        return True
    pat_flex = _patron_tolerante_espacios(patron)
    if re.search(pat_flex, texto_norm):
        return True
    # Para patrones de texto simple, probar también en versión compacta
    pat_compact = re.sub(r"\\s[\+\*\?]?", "", patron)
    pat_compact = pat_compact.replace("(?:^|\\n)", "")
    try:
        if pat_compact and re.search(pat_compact, texto_compact):
            return True
    except re.error:
        pass
    return False


def _es_otro_documento_conocido(compact_full: str, compact_title: str) -> str | None:
    """Detecta documentos de soporte frecuentes que claramente van en Otros documentos.pdf."""
    for kw in OTROS_CONOCIDOS_COMPACTOS:
        if kw in compact_title or kw in compact_full:
            return kw
    return None


def detectar_secciones_pagina(page: PageInfo, doc_spec: dict[str, Any]) -> list[int]:
    """Devuelve la lista ordenada de números de sección detectados en la página."""
    norm_full = normalize_text(page.full_text)
    compact_full = compact_normalize(page.full_text)
    encontradas: list[int] = []
    for sec in doc_spec.get("secciones_orden", []):
        for pat in sec.get("patrones", []):
            if _match_patron(pat, norm_full, compact_full):
                encontradas.append(int(sec["orden"]))
                break
    return sorted(set(encontradas))


def clasificar_pagina_local(
    page: PageInfo,
    catalogo: dict[str, Any],
    umbral_confianza: float = 0.65,
) -> ClassificationResult:
    """
    Clasifica una página usando reglas del catálogo sobre texto nativo / OCR.
    Tolerante a palabras pegadas por OCR y a tildes mal leídas.
    """
    norm_full = normalize_text(page.full_text)
    norm_title = normalize_text(page.title_text or page.header_text)
    norm_header = normalize_text(page.header_text)

    compact_full = compact_normalize(page.full_text)
    compact_title = compact_normalize(page.title_text or page.header_text)
    compact_header = compact_normalize(page.header_text)

    otros_spec = catalogo["otros_documentos"]

    # Si casi no hay texto legible, marcar como dudosa para que Ollama la vea
    if len(compact_full) < 25:
        return ClassificationResult(
            doc_id=otros_spec["id"],
            doc_numero=None,
            doc_nombre="Otros documentos (baja legibilidad OCR)",
            nombre_archivo=otros_spec["nombre_archivo"],
            confianza=0.1,
            dudosa=True,
            metodo="ocr_reglas",
            razon="Texto OCR muy escaso o página muy borrosa",
        )

    # Verificar primero si el TÍTULO corresponde a un documento de soporte conocido (ej. CDT o Inhabilidades)
    otro_en_titulo = _es_otro_documento_conocido(compact_title, compact_title)
    if otro_en_titulo is not None:
        return ClassificationResult(
            doc_id=otros_spec["id"],
            doc_numero=None,
            doc_nombre="Otros documentos",
            nombre_archivo=otros_spec["nombre_archivo"],
            confianza=0.95,
            dudosa=False,
            metodo="ocr_reglas",
            razon=f"Documento soporte reconocido en título ({otro_en_titulo})",
        )

    mejor_score = 0.0
    mejor_doc: dict[str, Any] | None = None
    mejor_razon = ""

    for doc in catalogo["documentos"]:
        # Verificar palabras excluyentes SOLO en la zona de título (27% superior)
        # para evitar falsas exclusiones cuando el cuerpo menciona otro documento
        excluido_titulo = any(
            compact_normalize(excl) in compact_title
            for excl in doc.get("palabras_excluyentes", [])
        )
        if excluido_titulo:
            continue

        score = 0.0
        razones: list[str] = []

        # 1. Patrones de título en zona de título / encabezado (señal más fuerte)
        titulo_en_title = False
        titulo_en_cuerpo = False

        if doc["id"] == "contrato":
            # Regla especial para #4 Contrato: en el título aparece "CONTRATO N°..."
            # SIN estar precedido por "DEL CONTRATO" (que es de Actas/Resoluciones/Informes)
            tiene_contrato_num = bool(
                re.search(r"CONTRATO\s*N[°ºO\.]?\s*\d+", norm_title)
                or re.search(r"CONTRATON\d+", compact_title)
            )
            es_del_contrato = bool(
                re.search(
                    r"(?:ADJUDICACION|SUPERVISOR|INICIO|SUPERVISION|LIQUIDACION|PREVIO|PUBLICACION)DELCONTRATO",
                    compact_title,
                )
            )
            if tiene_contrato_num and not es_del_contrato:
                titulo_en_title = True
        else:
            for pat in doc.get("patrones_titulo", []):
                if _match_patron(pat, norm_title, compact_title) or _match_patron(
                    pat, norm_header, compact_header
                ):
                    titulo_en_title = True
                    break
                if _match_patron(pat, norm_full, compact_full):
                    titulo_en_cuerpo = True

        if titulo_en_title:
            score += 0.68
            razones.append("título en encabezado")
        elif titulo_en_cuerpo:
            score += 0.42
            razones.append("título en cuerpo")

        # 2. Palabras clave de contenido (en versión compacta para tolerar palabras pegadas por OCR)
        claves = doc.get("palabras_clave", [])
        if claves:
            hits = sum(1 for kw in claves if compact_normalize(kw) in compact_full)
            if hits > 0:
                kw_score = min(0.32, 0.15 + 0.09 * (hits - 1))
                score += kw_score
                razones.append(f"{hits} palabras clave")

        # 3. Secciones específicas del documento
        secciones = detectar_secciones_pagina(page, doc)
        if secciones and len(doc.get("secciones_orden", [])) > 1:
            sec_bonus = min(0.25, 0.10 * len(secciones))
            score += sec_bonus
            razones.append(f"secciones {secciones}")

        score = min(1.0, score)
        if score > mejor_score:
            mejor_score = score
            mejor_doc = doc
            mejor_razon = ", ".join(razones)

    if mejor_doc is not None and mejor_score >= umbral_confianza:
        secciones = detectar_secciones_pagina(page, mejor_doc)
        return ClassificationResult(
            doc_id=mejor_doc["id"],
            doc_numero=int(mejor_doc["numero"]),
            doc_nombre=mejor_doc["nombre"],
            nombre_archivo=mejor_doc["nombre_archivo"],
            confianza=round(mejor_score, 3),
            dudosa=False,
            metodo="ocr_reglas",
            secciones_encontradas=secciones,
            razon=mejor_razon,
        )

    otro_en_cuerpo = _es_otro_documento_conocido(compact_full, compact_title)
    if otro_en_cuerpo is not None:
        return ClassificationResult(
            doc_id=otros_spec["id"],
            doc_numero=None,
            doc_nombre="Otros documentos",
            nombre_archivo=otros_spec["nombre_archivo"],
            confianza=0.90,
            dudosa=False,
            metodo="ocr_reglas",
            razon=f"Documento soporte reconocido ({otro_en_cuerpo})",
        )

    if mejor_doc is not None and mejor_score >= 0.28:
        secciones = detectar_secciones_pagina(page, mejor_doc)
        return ClassificationResult(
            doc_id=mejor_doc["id"],
            doc_numero=int(mejor_doc["numero"]),
            doc_nombre=mejor_doc["nombre"],
            nombre_archivo=mejor_doc["nombre_archivo"],
            confianza=round(mejor_score, 3),
            dudosa=True,
            metodo="ocr_reglas",
            secciones_encontradas=secciones,
            razon=f"Confianza media ({mejor_score:.2f}): {mejor_razon}",
        )

    es_dudosa = page.ocr_avg_confidence < 0.72
    return ClassificationResult(
        doc_id=otros_spec["id"],
        doc_numero=None,
        doc_nombre="Otros documentos",
        nombre_archivo=otros_spec["nombre_archivo"],
        confianza=0.75 if not es_dudosa else 0.40,
        dudosa=es_dudosa,
        metodo="ocr_reglas",
        razon="No coincide con los 13 formatos numerados -> Otros documentos",
    )


def ordenar_paginas_documento(
    paginas_con_clasificacion: list[tuple[PageInfo, ClassificationResult]],
) -> list[tuple[PageInfo, ClassificationResult]]:
    """
    Ordena las páginas pertenecientes a un mismo documento multipágina
    usando las secciones detectadas (p. ej. 1..15 en Estudio previo o Cláusulas 1..18 en Contrato).
    """
    if len(paginas_con_clasificacion) <= 1:
        return paginas_con_clasificacion

    def clave_orden(item: tuple[PageInfo, ClassificationResult]) -> tuple[int, int, int, int]:
        page, clf = item
        secs = clf.secciones_encontradas
        if secs:
            return (0, min(secs), max(secs), page.global_index)
        return (1, 999, 999, page.global_index)

    return sorted(paginas_con_clasificacion, key=clave_orden)


def _extraer_consecutivo_doc(page: PageInfo, doc_id: str) -> int | None:
    """Extrae el número consecutivo (ej. N° 015 -> 15) de Acta recibido, Orden de pago o Egreso."""
    compact_title = compact_normalize(page.title_text or page.header_text)
    patrones = {
        "acta_recibido": r"SATISFACCIONN?(\d{1,5})",
        "orden_pago": r"ORDENDEPAGON?(\d{1,5})",
        "egreso": r"COMPROBANTEDEEGRESON?(\d{1,5})",
    }
    pat = patrones.get(doc_id)
    if pat:
        m = re.search(pat, compact_title)
        if m:
            return int(m.group(1))
    # Respaldo genérico sobre el título normalizado
    norm_title = normalize_text(page.title_text or page.header_text)
    m2 = re.search(r"N[°ºO\.]?\s*(\d{1,5})", norm_title)
    return int(m2.group(1)) if m2 else None


def _extraer_huella_pago(page: PageInfo, doc_id: str) -> tuple[int | None, str, str]:
    """Devuelve (consecutivo, fecha_detectada, valor_detectado) para distinguir pagos distintos."""
    consec = _extraer_consecutivo_doc(page, doc_id)
    norm_full = normalize_text(page.full_text)
    compact_full = compact_normalize(page.full_text)

    m_fecha = re.search(r"\b(\d{1,2}/\d{1,2}/20\d{2})\b", norm_full)
    if not m_fecha:
        m_fecha = re.search(r"ALOS(\d{1,2})DIASDELMESDE([A-Z]+)DE(20\d{2})", compact_full)
        fecha = "".join(m_fecha.groups()) if m_fecha else ""
    else:
        fecha = m_fecha.group(1)

    # Buscar montos tipo $ 8.050.000,00 (tomando el último valor monetario, suele ser Neto/Total)
    montos = re.findall(r"\d{1,3}(?:[\.,]\d{3})+(?:[\.,]\d{2})?", norm_full)
    valor = montos[-1] if montos else ""
    return consec, fecha, valor


def _tiene_titulo_propio(page: PageInfo, doc_spec: dict[str, Any]) -> bool:
    """Indica si la página trae encabezado/título propio (inicio de una instancia independiente)."""
    norm_header = normalize_text(page.header_text or page.title_text)
    compact_header = compact_normalize(page.header_text or page.title_text)
    for pat in doc_spec.get("patrones_titulo", []):
        if _match_patron(pat, norm_header, compact_header):
            return True
    return False


def _similitud_texto(a: str, b: str) -> float:
    """Similitud rápida por 4-gramas sobre texto compacto para detectar escaneos duplicados exactos."""
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) < 6 or len(b) < 6:
        return 0.0
    sa = {a[i : i + 4] for i in range(len(a) - 3)}
    sb = {b[i : i + 4] for i in range(len(b) - 3)}
    union = len(sa | sb)
    return (len(sa & sb) / union) if union else 0.0


def dividir_instancias_multiples(
    doc_spec: dict[str, Any],
    items: list[tuple[PageInfo, ClassificationResult]],
) -> tuple[list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]], list[str]]:
    """
    Para documentos que admiten múltiples egresos (#9 Acta recibido, #10 Orden de pago, #11 Egreso):
    - Si hay 1 instancia: conserva el nombre estándar (ej. '11 Egreso.pdf').
    - Si hay 2 o más instancias distintas: las ordena por consecutivo y las nombra
      '11 Egreso 1.pdf', '11 Egreso 2.pdf', etc., sin correr la numeración 1..13.
    - Solo marca duplicado si coinciden consecutivo, fecha y valor (nunca si tienen distinto N°, fecha o valor,
      porque dos pagos del mismo contrato comparten casi todo el texto base).

    Retorna (lista_de_(nombre_archivo, items_de_la_instancia), lista_de_advertencias).
    """
    nombre_base = str(doc_spec["nombre_archivo"])
    if not items:
        return [], []

    if not doc_spec.get("permite_multiples", False) or len(items) == 1:
        return [(nombre_base, items)], []

    doc_id = str(doc_spec["id"])
    prefijo = str(doc_spec.get("prefijo_multiple") or nombre_base.removesuffix(".pdf"))

    # Agrupar páginas en instancias (cada página con título en el encabezado inicia una instancia)
    instancias_raw: list[list[tuple[PageInfo, ClassificationResult]]] = []
    for item in items:
        page, _ = item
        if not instancias_raw or _tiene_titulo_propio(page, doc_spec) or int(doc_spec.get("paginas_esperadas_max", 1)) == 1:
            instancias_raw.append([item])
        else:
            instancias_raw[-1].append(item)

    advertencias: list[str] = []
    instancias_unicas: list[tuple[int | None, int, list[tuple[PageInfo, ClassificationResult]], tuple[int | None, str, str], str]] = []

    for inst in instancias_raw:
        primera_pag = inst[0][0]
        huella = _extraer_huella_pago(primera_pag, doc_id)
        compact_inst = compact_normalize(" ".join(p.full_text for p, _ in inst))

        es_duplicado = False
        for _, _, _, huella_prev, compact_prev in instancias_unicas:
            # Si cualquiera de los identificadores clave (consecutivo, fecha o valor) difiere claramente -> son distintos
            num_difiere = (
                huella[0] is not None
                and huella_prev[0] is not None
                and huella[0] != huella_prev[0]
            )
            fecha_difiere = bool(huella[1] and huella_prev[1] and huella[1] != huella_prev[1])
            valor_difiere = bool(huella[2] and huella_prev[2] and huella[2] != huella_prev[2])
            if num_difiere or fecha_difiere or valor_difiere:
                continue

            mismo_num = huella[0] is not None and huella[0] == huella_prev[0]
            sim = _similitud_texto(compact_inst, compact_prev)
            if (mismo_num and sim >= 0.92) or (huella[0] is None and huella_prev[0] is None and sim >= 0.98):
                es_duplicado = True
                desc_num = f" N° {huella[0]}" if huella[0] is not None else ""
                advertencias.append(
                    f"Posible página duplicada detectada en {doc_spec['nombre']}{desc_num} "
                    f"(origen: {primera_pag.source_pdf.name} pág. {primera_pag.source_page_index + 1}); "
                    "se omitió la copia repetida para no duplicar la numeración."
                )
                break

        if not es_duplicado:
            instancias_unicas.append((huella[0], primera_pag.global_index, inst, huella, compact_inst))

    # Ordenar instancias distintas por consecutivo ascendente (y por orden de entrada si falta consecutivo)
    instancias_unicas.sort(key=lambda x: (0 if x[0] is not None else 1, x[0] or 0, x[1]))

    if len(instancias_unicas) == 1:
        return [(nombre_base, instancias_unicas[0][2])], advertencias

    resultado: list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]] = []
    for idx, (_, _, inst_items, _, _) in enumerate(instancias_unicas, start=1):
        resultado.append((f"{prefijo} {idx}.pdf", inst_items))

    return resultado, advertencias

