"""Clasificador local basado en catálogo de los 13 documentos + Otros documentos."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import cv2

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


def detectar_secciones_texto(texto: str, doc_spec: dict[str, Any]) -> list[int]:
    """Devuelve la lista ordenada de números de sección detectados en un texto dado."""
    norm_full = normalize_text(texto)
    compact_full = compact_normalize(texto)
    encontradas: list[int] = []
    for sec in doc_spec.get("secciones_orden", []):
        for pat in sec.get("patrones", []):
            if _match_patron(pat, norm_full, compact_full):
                encontradas.append(int(sec["orden"]))
                break
    return sorted(set(encontradas))


def detectar_secciones_pagina(page: PageInfo, doc_spec: dict[str, Any]) -> list[int]:
    """Devuelve la lista ordenada de números de sección detectados en la página."""
    return detectar_secciones_texto(page.full_text, doc_spec)


def _construir_resultado_por_id(
    page: PageInfo,
    doc_id: str,
    catalogo: dict[str, Any],
    confianza: float,
    metodo: str,
    razon: str,
    dudosa: bool = False,
) -> ClassificationResult:
    otros_spec = catalogo["otros_documentos"]
    if doc_id == otros_spec["id"]:
        return ClassificationResult(
            doc_id=otros_spec["id"],
            doc_numero=None,
            doc_nombre="Otros documentos",
            nombre_archivo=otros_spec["nombre_archivo"],
            confianza=confianza,
            dudosa=dudosa,
            metodo=metodo,
            razon=razon,
        )
    spec = next((d for d in catalogo["documentos"] if d["id"] == doc_id), None)
    if spec is None:
        return ClassificationResult(
            doc_id=otros_spec["id"],
            doc_numero=None,
            doc_nombre="Otros documentos",
            nombre_archivo=otros_spec["nombre_archivo"],
            confianza=0.5,
            dudosa=True,
            metodo=metodo,
            razon=f"ID desconocido ({doc_id}) -> Otros documentos",
        )
    return ClassificationResult(
        doc_id=spec["id"],
        doc_numero=int(spec["numero"]),
        doc_nombre=spec["nombre"],
        nombre_archivo=spec["nombre_archivo"],
        confianza=confianza,
        dudosa=dudosa,
        metodo=metodo,
        secciones_encontradas=detectar_secciones_pagina(page, spec),
        razon=razon,
    )


def clasificar_pagina_local(
    page: PageInfo,
    catalogo: dict[str, Any],
    umbral_confianza: float = 0.65,
    colegio: str = "",
) -> ClassificationResult:
    """
    Clasifica una página usando reglas del catálogo sobre texto nativo / OCR
    y la memoria de correcciones aprendidas (`aprendizaje.json`).
    Tolerante a palabras pegadas por OCR y a tildes mal leídas.
    """
    from core.learning_manager import buscar_coincidencia_aprendida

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
        aprendido = buscar_coincidencia_aprendida(
            page, doc_id_actual=otros_spec["id"], colegio=colegio, umbral_base=0.68
        )
        if aprendido is not None and aprendido[0] != otros_spec["id"]:
            did_ap, sc_ap, ej_ap = aprendido
            return _construir_resultado_por_id(
                page,
                did_ap,
                catalogo,
                confianza=sc_ap,
                metodo="aprendizaje_local",
                razon=f"Corrección aprendida ({sc_ap:.2f}, ref: {ej_ap.get('titulo_preview', '')[:45]})",
                dudosa=False,
            )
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
        override = buscar_coincidencia_aprendida(
            page, doc_id_actual=mejor_doc["id"], colegio=colegio
        )
        if override is not None:
            did_ap, sc_ap, ej_ap = override
            return _construir_resultado_por_id(
                page,
                did_ap,
                catalogo,
                confianza=sc_ap,
                metodo="aprendizaje_local",
                razon=f"Corrección aprendida ({sc_ap:.2f}, ref: {ej_ap.get('titulo_preview', '')[:45]})",
                dudosa=False,
            )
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

    # Antes de enviar a Otros documentos o marcar dudosa, consultar la memoria aprendida local
    aprendido = buscar_coincidencia_aprendida(
        page, doc_id_actual=otros_spec["id"], colegio=colegio
    )
    if aprendido is not None:
        did_ap, sc_ap, ej_ap = aprendido
        return _construir_resultado_por_id(
            page,
            did_ap,
            catalogo,
            confianza=sc_ap,
            metodo="aprendizaje_local",
            razon=f"Aprendizaje local ({sc_ap:.2f}, ref: {ej_ap.get('titulo_preview', '')[:45]})",
            dudosa=False,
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
    doc_spec: dict[str, Any] | None = None,
    colegio: str = "",
) -> list[tuple[PageInfo, ClassificationResult]]:
    """
    Ordena las páginas pertenecientes a un mismo documento multipágina combinando:
    1. Secciones/cláusulas detectadas (p. ej. 1..15 en Estudio previo o Cláusulas 1..18 en Contrato).
    2. Posición relativa aprendida en `aprendizaje_orden.json` (cuando una hoja no tiene encabezado
       claro de sección o empata con otra).
    3. Interpolación por páginas vecinas del mismo PDF original (evita mandar una página intermedia
       sin título de cláusula al final del documento).
    """
    if len(paginas_con_clasificacion) <= 1:
        return paginas_con_clasificacion

    from core.learning_manager import predecir_posicion_aprendida

    doc_id = (
        str(doc_spec["id"])
        if doc_spec is not None
        else str(paginas_con_clasificacion[0][1].doc_id)
    )
    secciones_spec = doc_spec.get("secciones_orden", []) if doc_spec else []
    max_sec = max(
        [int(s["orden"]) for s in secciones_spec]
        + [s for _, c in paginas_con_clasificacion for s in c.secciones_encontradas]
        + [2]
    )

    # Precalcular posiciones aprendidas por índice global y anclas (pos_aprendida, min_sec, max_sec)
    pos_aprendida: dict[int, float | None] = {}
    anclas_aprendidas: list[tuple[float, float, float]] = []
    for pg, clf in paginas_con_clasificacion:
        p_ap = predecir_posicion_aprendida(pg, doc_id, colegio=colegio)
        pos_aprendida[pg.global_index] = p_ap
        if p_ap is not None and clf.secciones_encontradas:
            anclas_aprendidas.append(
                (p_ap, float(min(clf.secciones_encontradas)), float(max(clf.secciones_encontradas)))
            )
    anclas_aprendidas.sort(key=lambda t: t[0])

    # Mapa de páginas con secciones por archivo origen para interpolar vecinas del mismo PDF
    por_pdf: dict[Path, list[tuple[int, int, int]]] = {}
    for pg, clf in paginas_con_clasificacion:
        if clf.secciones_encontradas:
            por_pdf.setdefault(pg.source_pdf, []).append(
                (pg.source_page_index, min(clf.secciones_encontradas), max(clf.secciones_encontradas))
            )
    for lista in por_pdf.values():
        lista.sort(key=lambda t: t[0])

    def _estimar_sec_desde_pos_aprendida(pos_ap: float) -> float:
        """Interpola la posición aprendida [0..1] entre anclas reales de secciones del documento."""
        if anclas_aprendidas:
            prev_a = [a for a in anclas_aprendidas if a[0] < pos_ap]
            next_a = [a for a in anclas_aprendidas if a[0] > pos_ap]
            if prev_a and next_a:
                p0, _, s0 = prev_a[-1]
                p1, s1, _ = next_a[0]
                frac = (pos_ap - p0) / max(1e-6, (p1 - p0))
                return s0 + frac * (s1 - s0)
            if prev_a:
                return prev_a[-1][2] + 0.5
            if next_a:
                return max(0.5, next_a[0][1] - 0.5)
        return 1.0 + pos_ap * float(max(1, max_sec - 1))

    def clave_orden(item: tuple[PageInfo, ClassificationResult]) -> tuple[int, float, float, float, int]:
        page, clf = item
        secs = clf.secciones_encontradas
        pos_ap = pos_aprendida.get(page.global_index)

        if secs:
            tie_ap = pos_ap if pos_ap is not None else 0.5
            return (0, float(min(secs)), float(max(secs)), tie_ap, page.global_index)

        # 1. Sin sección detectada -> usar posición aprendida interpolada con anclas reales
        if pos_ap is not None:
            sec_est = _estimar_sec_desde_pos_aprendida(pos_ap)
            return (0, sec_est, sec_est, pos_ap, page.global_index)

        # 2. Sin sección ni aprendizaje -> interpolar entre vecinas del mismo PDF original
        vecinas = por_pdf.get(page.source_pdf, [])
        if vecinas:
            prev_v = [v for v in vecinas if v[0] < page.source_page_index]
            next_v = [v for v in vecinas if v[0] > page.source_page_index]
            if prev_v and next_v:
                sec_est = (float(prev_v[-1][2]) + float(next_v[0][1])) / 2.0
                return (0, sec_est, sec_est, 0.5, page.global_index)
            if prev_v:
                sec_est = float(prev_v[-1][2]) + 0.5
                return (0, sec_est, sec_est, 0.5, page.global_index)
            if next_v:
                sec_est = max(0.5, float(next_v[0][1]) - 0.5)
                return (0, sec_est, sec_est, 0.5, page.global_index)

        return (1, 999.0, 999.0, 1.0, page.global_index)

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


def _puntaje_legibilidad_pagina(page: PageInfo) -> tuple[int, float, float, int]:
    """
    Calcula un puntaje de legibilidad para desempatar páginas duplicadas:
    1. Texto nativo > escaneado
    2. Mayor confianza promedio OCR
    3. Mayor nitidez visual (varianza del Laplaciano)
    4. Mayor cantidad de texto útil reconocido
    """
    es_nativo = 1 if page.source_type == "texto_nativo" else 0
    nitidez = 0.0
    if page.image_bgr is not None and page.image_bgr.size > 0:
        gray = cv2.cvtColor(page.image_bgr, cv2.COLOR_BGR2GRAY)
        nitidez = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    longitud_txt = len(compact_normalize(page.full_text))
    return (es_nativo, round(page.ocr_avg_confidence, 3), round(nitidez, 1), longitud_txt)


def _contar_firmas_validas_pagina(page: PageInfo, doc_spec: dict[str, Any]) -> int:
    """Cuenta cuántas firmas obligatorias del documento aparecen FIRMADO en esta página."""
    firmas_spec = doc_spec.get("firmas", [])
    if not firmas_spec:
        return 0
    from core.signature_checker import verificar_firma_en_pagina

    validas = 0
    for fs in firmas_spec:
        res = verificar_firma_en_pagina(
            page=page,
            doc_id=str(doc_spec["id"]),
            doc_archivo=str(doc_spec["nombre_archivo"]),
            firma_spec=fs,
            pagina_documento=1,
        )
        if res.estado == "FIRMADO":
            validas += 1
    return validas


def _calidad_candidato_pagina(
    item: tuple[PageInfo, ClassificationResult],
    doc_spec: dict[str, Any],
    evaluar_firmas: bool = True,
) -> tuple[int, int, int, float, float, int]:
    """
    Orden de preferencia al elegir entre copias duplicadas de la misma página:
    1. Más firmas válidas (la versión firmada SIEMPRE gana sobre una sin firma)
    2. Más secciones reconocidas
    3. Texto nativo > escaneado
    4. Mayor confianza OCR, nitidez y texto legible
    """
    page, clf = item
    firmas_ok = _contar_firmas_validas_pagina(page, doc_spec) if evaluar_firmas else 0
    leg = _puntaje_legibilidad_pagina(page)
    return (firmas_ok, len(clf.secciones_encontradas), leg[0], leg[1], leg[2], leg[3])


def _compact_cuerpo_sin_membrete(page: PageInfo) -> str:
    """Extrae el texto compacto del cuerpo (bajo el 22% superior) ignorando membretes repetidos."""
    if page.boxes and page.height > 0:
        limite = page.height * 0.22
        txt = " ".join(b.text for b in page.boxes if b.cy > limite)
        comp = compact_normalize(txt)
        if len(comp) >= 30:
            return comp
    full = compact_normalize(page.full_text)
    tit = compact_normalize(page.title_text)
    if tit and full.startswith(tit) and len(full) - len(tit) >= 30:
        return full[len(tit) :]
    return full


def deduplicar_paginas_documento(
    doc_spec: dict[str, Any],
    items: list[tuple[PageInfo, ClassificationResult]],
    omitidas_out: list[tuple[PageInfo, str]] | None = None,
) -> tuple[list[tuple[PageInfo, ClassificationResult]], list[str]]:
    """
    Cuando en una segunda entrega el colegio reenvía documentos repetidos:
    - Detecta copias duplicadas reales de la misma página lógica comparando el cuerpo sin membrete.
    - Nunca descarta dos páginas distintas del mismo PDF (salvo copia prácticamente idéntica >= 0.95).
    - Conserva SIEMPRE la versión más completa (más firmas válidas / más secciones) y más legible.
    - Registra cualquier página descartada en `omitidas_out` para poder rescatarla visualmente si hace falta.
    """
    if len(items) <= 1:
        return items, []

    advertencias: list[str] = []
    nombre_arch = str(doc_spec["nombre_archivo"])
    pmax = int(doc_spec.get("paginas_esperadas_max", 1))

    # Caso 1: Documento de 1 sola página (ej. 1 CDP, 5 RP, 7 Acta inicio, 13 Certificacion publicacion)
    if pmax == 1:
        mejor = max(items, key=lambda it: _calidad_candidato_pagina(it, doc_spec, evaluar_firmas=True))
        if omitidas_out is not None:
            for it in items:
                if it is not mejor:
                    omitidas_out.append((it[0], f"Descartada como copia de {nombre_arch}"))
        advertencias.append(
            f"Se detectaron {len(items)} versiones de '{nombre_arch}'; "
            "se conservó automáticamente la versión más completa y legible."
        )
        return [mejor], advertencias

    # Caso 2: Documento multipágina (2 Estudio previo, 3 Resolucion, 4 Contrato, 6 Designacion, 8 Informe, 12 Liquidacion, 14 Liberacion)
    clusters: list[list[tuple[PageInfo, ClassificationResult]]] = []
    cuerpos_cluster: list[str] = []

    for item in items:
        page, clf = item
        cuerpo = _compact_cuerpo_sin_membrete(page)
        secs_t = tuple(clf.secciones_encontradas)

        # Nunca descartar por deduplicación una página rescatada/corregida explícitamente por el usuario
        if clf.metodo == "correccion_usuario":
            clusters.append([item])
            cuerpos_cluster.append(cuerpo)
            continue

        asignado = False
        for idx_c, cluster in enumerate(clusters):
            ref_page, ref_clf = cluster[0]
            if ref_clf.metodo == "correccion_usuario":
                continue
            ref_secs = tuple(ref_clf.secciones_encontradas)
            sim_cuerpo = _similitud_texto(cuerpo, cuerpos_cluster[idx_c])
            mismo_archivo = page.source_pdf == ref_page.source_pdf

            if mismo_archivo:
                # Dentro del mismo PDF, dos páginas distintas de un contrato comparten vocabulario;
                # solo deduplicar si el cuerpo es prácticamente idéntico (escaneo duplicado real).
                es_duplicada = sim_cuerpo >= 0.95
            else:
                mismas_secciones = bool(secs_t) and secs_t == ref_secs and sim_cuerpo >= 0.78
                es_duplicada = sim_cuerpo >= 0.85 or mismas_secciones

            if es_duplicada:
                cluster.append(item)
                asignado = True
                break

        if not asignado:
            clusters.append([item])
            cuerpos_cluster.append(cuerpo)

    ganadores: list[tuple[PageInfo, ClassificationResult]] = []
    duplicadas_quitadas = 0
    for cluster in clusters:
        if len(cluster) == 1:
            ganadores.append(cluster[0])
        else:
            mejor = max(cluster, key=lambda it: _calidad_candidato_pagina(it, doc_spec, evaluar_firmas=True))
            ganadores.append(mejor)
            duplicadas_quitadas += len(cluster) - 1
            if omitidas_out is not None:
                for it in cluster:
                    if it is not mejor:
                        omitidas_out.append((it[0], f"Descartada como copia de {nombre_arch}"))

    if duplicadas_quitadas > 0:
        advertencias.append(
            f"Se detectaron {duplicadas_quitadas} página(s) repetida(s) en '{nombre_arch}'; "
            "se conservó automáticamente la versión más completa y legible de cada hoja."
        )

    return ordenar_paginas_documento(ganadores), advertencias


def deduplicar_otros_documentos(
    items: list[tuple[PageInfo, ClassificationResult]],
    omitidas_out: list[tuple[PageInfo, str]] | None = None,
) -> tuple[list[tuple[PageInfo, ClassificationResult]], list[str]]:
    """Evita duplicar hojas idénticas en Otros documentos.pdf al re-ejecutar una carpeta."""
    if len(items) <= 1:
        return items, []

    clusters: list[list[tuple[PageInfo, ClassificationResult]]] = []
    compacts: list[str] = []

    for item in items:
        comp = _compact_cuerpo_sin_membrete(item[0])
        asignado = False
        for idx_c, cluster in enumerate(clusters):
            umbral = 0.95 if item[0].source_pdf == cluster[0][0].source_pdf else 0.88
            if comp and compacts[idx_c] and _similitud_texto(comp, compacts[idx_c]) >= umbral:
                cluster.append(item)
                asignado = True
                break
        if not asignado:
            clusters.append([item])
            compacts.append(comp)

    ganadores: list[tuple[PageInfo, ClassificationResult]] = []
    omitidas = 0
    for cluster in clusters:
        if len(cluster) == 1:
            ganadores.append(cluster[0])
        else:
            mejor = max(cluster, key=lambda it: _puntaje_legibilidad_pagina(it[0]))
            ganadores.append(mejor)
            omitidas += len(cluster) - 1
            if omitidas_out is not None:
                for it in cluster:
                    if it is not mejor:
                        omitidas_out.append((it[0], "Descartada como copia en Otros documentos.pdf"))

    advs = (
        [f"Se omitieron {omitidas} página(s) repetida(s) en 'Otros documentos.pdf' conservando la versión más legible."]
        if omitidas > 0
        else []
    )
    return ganadores, advs


def dividir_instancias_multiples(
    doc_spec: dict[str, Any],
    items: list[tuple[PageInfo, ClassificationResult]],
) -> tuple[list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]], list[str]]:
    """
    Para documentos que admiten múltiples egresos (#9 Acta recibido, #10 Orden de pago, #11 Egreso):
    - Si hay 1 instancia: conserva el nombre estándar (ej. '11 Egreso.pdf').
    - Si hay 2 o más instancias distintas: las ordena por consecutivo y las nombra
      '11 Egreso 1.pdf', '11 Egreso 2.pdf', etc., sin correr la numeración 1..14.
    - Si detecta una copia repetida del mismo pago (mismo consecutivo/fecha/valor),
      conserva la versión más completa (firmada) y más legible.
    """
    nombre_base = str(doc_spec["nombre_archivo"])
    if not items:
        return [], []

    if not doc_spec.get("permite_multiples", False) or len(items) == 1:
        return [(nombre_base, items)], []

    doc_id = str(doc_spec["id"])
    prefijo = str(doc_spec.get("prefijo_multiple") or nombre_base.removesuffix(".pdf"))

    instancias_raw: list[list[tuple[PageInfo, ClassificationResult]]] = []
    for item in items:
        page, _ = item
        if not instancias_raw or _tiene_titulo_propio(page, doc_spec) or int(doc_spec.get("paginas_esperadas_max", 1)) == 1:
            instancias_raw.append([item])
        else:
            instancias_raw[-1].append(item)

    advertencias: list[str] = []
    instancias_unicas: list[list[Any]] = []
    # Cada elemento: [consecutivo, global_idx, inst_items, huella, compact_inst]

    for inst in instancias_raw:
        primera_pag = inst[0][0]
        huella = _extraer_huella_pago(primera_pag, doc_id)
        compact_inst = compact_normalize(" ".join(p.full_text for p, _ in inst))

        idx_duplicado = None
        for idx_u, prev in enumerate(instancias_unicas):
            huella_prev = prev[3]
            compact_prev = prev[4]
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
            if (mismo_num and sim >= 0.90) or (huella[0] is None and huella_prev[0] is None and sim >= 0.96):
                idx_duplicado = idx_u
                break

        if idx_duplicado is not None:
            # Comparar calidad (firmas + legibilidad) y quedarse con la mejor versión
            cal_nueva = _calidad_candidato_pagina(inst[-1], doc_spec, evaluar_firmas=True)
            cal_prev = _calidad_candidato_pagina(instancias_unicas[idx_duplicado][2][-1], doc_spec, evaluar_firmas=True)
            if cal_nueva > cal_prev:
                instancias_unicas[idx_duplicado] = [huella[0], primera_pag.global_index, inst, huella, compact_inst]
            desc_num = f" N° {huella[0]}" if huella[0] is not None else ""
            advertencias.append(
                f"Se detectaron versiones repetidas de {doc_spec['nombre']}{desc_num}; "
                "se conservó automáticamente la versión más completa y legible."
            )
        else:
            instancias_unicas.append([huella[0], primera_pag.global_index, inst, huella, compact_inst])

    instancias_unicas.sort(key=lambda x: (0 if x[0] is not None else 1, x[0] or 0, x[1]))

    if len(instancias_unicas) == 1:
        return [(nombre_base, instancias_unicas[0][2])], advertencias

    resultado: list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]] = []
    for idx, entry in enumerate(instancias_unicas, start=1):
        resultado.append((f"{prefijo} {idx}.pdf", entry[2]))

    return resultado, advertencias


def reverificar_secciones_faltantes_con_rapidocr(
    doc_spec: dict[str, Any],
    instancias: list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]],
) -> None:
    """
    Segunda opinión quirúrgica con RapidOCR antes de reportar secciones/cláusulas
    faltantes en documentos escaneados de varias páginas.

    Cuando Windows OCR omite una palabra o distorsiona un título subrayado
    (ej. 'CLÁUSULA CUARTA'), esta función re-lee únicamente las 1–2 páginas
    candidatas donde debería estar la sección faltante usando RapidOCR (sin
    mutar page.boxes). Si la sección realmente falta porque falta una hoja,
    RapidOCR tampoco la encontrará y la alerta se mantiene con 100% de certeza.
    """
    secciones_spec = doc_spec.get("secciones_orden", [])
    if len(secciones_spec) <= 1 or not instancias:
        return
    if doc_spec.get("permite_multiples", False) and len(instancias) > 1:
        return

    obligatorias = [int(s["orden"]) for s in secciones_spec if s.get("obligatoria", True)]
    if not obligatorias:
        return

    todos_items = [item for _, items_inst in instancias for item in items_inst]
    presentes: set[int] = set()
    for _, clf in todos_items:
        presentes.update(clf.secciones_encontradas)

    faltantes = [s for s in obligatorias if s not in presentes]
    if not faltantes:
        return

    # Elegir páginas escaneadas candidatas priorizando las que rodean cada sección faltante
    prioridad_idx: list[int] = []
    for sec_m in faltantes:
        for idx, (page, clf) in enumerate(todos_items):
            if page.source_type != "escaneado_winocr" or page.image_bgr is None:
                continue
            secs = clf.secciones_encontradas
            if secs and min(secs) < sec_m < max(secs):
                if idx not in prioridad_idx:
                    prioridad_idx.append(idx)

    # También incluir páginas fronterizas (última con sección < m y primera con sección > m)
    for sec_m in faltantes:
        prev_idx = None
        next_idx = None
        for idx, (page, clf) in enumerate(todos_items):
            secs = clf.secciones_encontradas
            if secs and min(secs) < sec_m:
                prev_idx = idx
            if next_idx is None and secs and max(secs) > sec_m:
                next_idx = idx
        for cand in (prev_idx, next_idx):
            if (
                cand is not None
                and cand not in prioridad_idx
                and todos_items[cand][0].source_type == "escaneado_winocr"
                and todos_items[cand][0].image_bgr is not None
            ):
                prioridad_idx.append(cand)

    if not prioridad_idx:
        return

    from core.pdf_processor import _boxes_to_text_zones, _run_rapidocr

    faltantes_restantes = set(faltantes)
    for idx in prioridad_idx:
        if not faltantes_restantes:
            break
        page, clf = todos_items[idx]
        if page.image_bgr is None:
            continue
        try:
            boxes_r, _ = _run_rapidocr(page.image_bgr)
        except Exception:
            continue
        if not boxes_r:
            continue
        txt_r, _, _ = _boxes_to_text_zones(boxes_r, page.height)
        nuevas = detectar_secciones_texto(txt_r, doc_spec)
        recuperadas = [s for s in nuevas if s in faltantes_restantes]
        if recuperadas:
            clf.secciones_encontradas = sorted(set(clf.secciones_encontradas) | set(recuperadas))
            faltantes_restantes -= set(recuperadas)

