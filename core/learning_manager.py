"""Memoria local de aprendizaje (aprendizaje.json) basada en correcciones de la usuaria.

Cada vez que la usuaria corrige la clasificación de una página (por ejemplo, una
Orden de pago que cayó en Otros documentos), se guarda una huella estructural de
texto (encabezado + términos distintivos) sin almacenar el PDF completo.

En futuros contratos, el clasificador compara páginas dudosas o mal clasificadas
contra esta memoria en milisegundos (100% local, gratis y sin GPU).
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from core.config_manager import BASE_DIR
from core.pdf_processor import PageInfo, compact_normalize, normalize_text

APRENDIZAJE_PATH = BASE_DIR / "aprendizaje.json"
APRENDIZAJE_FIRMAS_PATH = BASE_DIR / "aprendizaje_firmas.json"
APRENDIZAJE_ORDEN_PATH = BASE_DIR / "aprendizaje_orden.json"
MAX_EJEMPLARES = 300
MAX_REGLAS_FIRMAS = 150
MAX_REGLAS_ORDEN = 250

# Palabras demasiado genéricas que no ayudan a distinguir un tipo de documento de otro
STOPWORDS_DOC = {
    "PARA", "COMO", "ESTE", "ESTA", "ESTOS", "ESTAS", "DEL", "LOS", "LAS", "UNA", "UNO",
    "UNOS", "UNAS", "CON", "SIN", "POR", "QUE", "CUAL", "CUALES", "DONDE", "CUANDO",
    "SECCION", "PAGINA", "FECHA", "VALOR", "PESOS", "MES", "ANO", "DIAS", "DIA",
    "INSTITUCION", "EDUCATIVA", "COLEGIO", "MUNICIPIO", "DEPARTAMENTO", "COLOMBIA",
    "SANTANDER", "PIEDECUESTA", "VEREDA", "NIT", "REPRESENTANTE", "LEGAL", "NOMBRE",
    "CEDULA", "CIUDADANIA", "DIRECCION", "TELEFONO", "CORREO", "ELECTRONICO",
    "POWERED", "CAMSCANNER", "SCANNER", "PRESENTE", "CONTRATO", "CONTRATANTE",
    "CONTRATISTA", "OBJETO", "SERA", "SOBRE", "HASTA", "DESDE", "ENTRE", "TODOS",
    "TODAS", "OTRO", "OTRA", "OTROS", "OTRAS", "MISMO", "MISMA", "SEGUN", "BAJO",
    "ANTE", "TRAS", "CADA", "TODO", "TODA", "MEDIANTE", "TRAVES", "PARTE", "PARTES",
}

_CACHE_MTIME: float | None = None
_CACHE_DATA: list[dict[str, Any]] = []


def _extraer_tokens_estructurales(texto: str, max_tokens: int = 80) -> list[str]:
    """Extrae palabras alfabéticas distintivas (>= 4 letras), ignorando montos, fechas y ruido."""
    norm = normalize_text(texto)
    palabras = re.findall(r"\b[A-Z]{4,}\b", norm)
    vistos: set[str] = set()
    out: list[str] = []
    for pal in palabras:
        if pal in STOPWORDS_DOC or pal in vistos:
            continue
        vistos.add(pal)
        out.append(pal)
        if len(out) >= max_tokens:
            break
    return out


def _preview_encabezado(page: PageInfo) -> str:
    """Genera un resumen corto y legible del título/encabezado para mostrar en el panel."""
    raw = (page.title_text or page.header_text or page.full_text or "").strip()
    lineas = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    # Saltar las primeras líneas de membrete institucional si existen más líneas
    utiles = [
        ln
        for ln in lineas
        if not any(k in normalize_text(ln) for k in ("NIT ", "NIT.", "PIEDECUESTA", "POWERED BY"))
    ]
    candidato = " · ".join((utiles or lineas)[:2])
    candidato = re.sub(r"\s+", " ", candidato).strip()
    return candidato[:110] if candidato else "(sin encabezado legible)"


def cargar_aprendizaje(ruta: Path = APRENDIZAJE_PATH) -> list[dict[str, Any]]:
    """Carga aprendizaje.json con caché por mtime para cero latencia en lote."""
    global _CACHE_MTIME, _CACHE_DATA
    if not ruta.exists():
        if ruta == APRENDIZAJE_PATH:
            _CACHE_MTIME = None
            _CACHE_DATA = []
        return []
    try:
        mtime = ruta.stat().st_mtime
        if ruta == APRENDIZAJE_PATH and _CACHE_MTIME == mtime:
            return list(_CACHE_DATA)
        data = json.loads(ruta.read_text(encoding="utf-8"))
        ejemplares = data if isinstance(data, list) else []
        if ruta == APRENDIZAJE_PATH:
            _CACHE_MTIME = mtime
            _CACHE_DATA = ejemplares
        return list(ejemplares)
    except Exception:
        return []


def guardar_aprendizaje(ejemplares: list[dict[str, Any]], ruta: Path = APRENDIZAJE_PATH) -> None:
    """Guarda aprendizaje.json (ignorado por Git y conservado al actualizar)."""
    global _CACHE_MTIME, _CACHE_DATA
    recortados = ejemplares[:MAX_EJEMPLARES]
    ruta.write_text(json.dumps(recortados, indent=2, ensure_ascii=False), encoding="utf-8")
    if ruta == APRENDIZAJE_PATH:
        _CACHE_MTIME = ruta.stat().st_mtime
        _CACHE_DATA = list(recortados)


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / float(union) if union else 0.0


def _similitud_pagina_vs_ejemplar(
    titulo_comp: str,
    header_comp: str,
    tokens_hdr: set[str],
    tokens_body: set[str],
    colegio_norm: str,
    ejemplar: dict[str, Any],
) -> float:
    """Calcula similitud estructural [0..1] entre una página nueva y una corrección guardada."""
    ej_tit = str(ejemplar.get("titulo_compact", ""))
    ej_hdr = str(ejemplar.get("header_compact", ""))
    ej_tok_h = set(ejemplar.get("tokens_header", []))
    ej_tok_b = set(ejemplar.get("tokens_body", []))

    sim_tit_seq = (
        SequenceMatcher(None, titulo_comp[:220], ej_tit[:220]).ratio()
        if titulo_comp and ej_tit
        else 0.0
    )
    sim_hdr_seq = (
        SequenceMatcher(None, header_comp[:360], ej_hdr[:360]).ratio()
        if header_comp and ej_hdr
        else 0.0
    )
    sim_tok_h = _jaccard(tokens_hdr, ej_tok_h)
    sim_tok_b = _jaccard(tokens_body, ej_tok_b)

    # Combinar señal de título/encabezado (más peso) con vocabulario estructural del cuerpo
    sim_header_mix = max(sim_tit_seq, sim_hdr_seq) * 0.55 + sim_tok_h * 0.45
    score = 0.58 * sim_header_mix + 0.42 * sim_tok_b

    # Pequeño bono si viene del mismo colegio (sin impedir que transfiera a otros colegios)
    ej_col = str(ejemplar.get("colegio_norm", ""))
    if colegio_norm and ej_col and colegio_norm == ej_col:
        score = min(1.0, score + 0.05)

    return score


def registrar_correccion(
    page: PageInfo,
    doc_id_correcto: str,
    doc_nombre_correcto: str,
    origen_doc_id: str,
    colegio: str = "",
    ruta: Path = APRENDIZAJE_PATH,
) -> dict[str, Any]:
    """
    Registra una corrección enseñada por la usuaria en aprendizaje.json.
    Si ya existe un ejemplar casi idéntico (>= 0.90), lo actualiza en lugar de duplicarlo.
    """
    titulo_comp = compact_normalize(page.title_text or page.header_text)[:320]
    header_comp = compact_normalize(page.header_text or page.full_text[:600])[:520]
    tokens_hdr = _extraer_tokens_estructurales(page.header_text or page.title_text, max_tokens=45)
    tokens_body = _extraer_tokens_estructurales(page.full_text, max_tokens=90)
    colegio_norm = compact_normalize(colegio) if colegio else ""

    nuevo = {
        "id": uuid.uuid4().hex[:10],
        "fecha": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "colegio": colegio.strip(),
        "colegio_norm": colegio_norm,
        "doc_id": doc_id_correcto,
        "doc_nombre": doc_nombre_correcto,
        "origen_doc_id": origen_doc_id,
        "titulo_preview": _preview_encabezado(page),
        "titulo_compact": titulo_comp,
        "header_compact": header_comp,
        "tokens_header": tokens_hdr,
        "tokens_body": tokens_body,
    }

    ejemplares = cargar_aprendizaje(ruta)
    tok_h_set = set(tokens_hdr)
    tok_b_set = set(tokens_body)

    # Reemplazar ejemplar casi idéntico (evita ruido si la usuaria corrige la misma hoja 2 veces)
    filtrados: list[dict[str, Any]] = []
    for ej in ejemplares:
        sim = _similitud_pagina_vs_ejemplar(
            titulo_comp, header_comp, tok_h_set, tok_b_set, colegio_norm, ej
        )
        if sim >= 0.92 and ej.get("colegio_norm", "") == colegio_norm:
            continue
        filtrados.append(ej)

    filtrados.insert(0, nuevo)
    guardar_aprendizaje(filtrados, ruta)
    return nuevo


def buscar_coincidencia_aprendida(
    page: PageInfo,
    doc_id_actual: str | None = None,
    colegio: str = "",
    umbral_base: float = 0.58,
    umbral_override: float = 0.68,
    ruta: Path = APRENDIZAJE_PATH,
) -> tuple[str, float, dict[str, Any]] | None:
    """
    Busca si la página coincide con alguna corrección previamente enseñada.

    - Si `doc_id_actual` es None o 'otros_documentos' (o dudosa): basta `score >= umbral_base`
      (0.58) con margen claro sobre otros tipos de documento.
    - Si `doc_id_actual` ya tenía una clasificación firme: solo la sobreescribe si existe una
      corrección explícita con `origen_doc_id == doc_id_actual` y `score >= umbral_override` (0.68).

    Retorna `(doc_id_aprendido, score, ejemplar)` o None.
    """
    ejemplares = cargar_aprendizaje(ruta)
    if not ejemplares:
        return None

    titulo_comp = compact_normalize(page.title_text or page.header_text)[:320]
    header_comp = compact_normalize(page.header_text or page.full_text[:600])[:520]
    tokens_hdr = set(_extraer_tokens_estructurales(page.header_text or page.title_text, max_tokens=45))
    tokens_body = set(_extraer_tokens_estructurales(page.full_text, max_tokens=90))
    if not tokens_hdr and not tokens_body:
        return None

    colegio_norm = compact_normalize(colegio) if colegio else ""

    mejor_por_doc: dict[str, tuple[float, dict[str, Any]]] = {}
    for ej in ejemplares:
        did = str(ej.get("doc_id", ""))
        if not did:
            continue
        sim = _similitud_pagina_vs_ejemplar(
            titulo_comp, header_comp, tokens_hdr, tokens_body, colegio_norm, ej
        )
        prev = mejor_por_doc.get(did)
        if prev is None or sim > prev[0]:
            mejor_por_doc[did] = (sim, ej)

    if not mejor_por_doc:
        return None

    ordenados = sorted(mejor_por_doc.items(), key=lambda kv: kv[1][0], reverse=True)
    top_doc, (top_score, top_ej) = ordenados[0]
    segundo_score = ordenados[1][1][0] if len(ordenados) > 1 else 0.0
    margen = top_score - segundo_score

    if doc_id_actual and doc_id_actual not in ("otros_documentos",):
        # Override explícito solo si coincide con una corrección del mismo error previo
        if (
            top_doc != doc_id_actual
            and top_ej.get("origen_doc_id") == doc_id_actual
            and top_score >= umbral_override
            and (margen >= 0.07 or top_score >= 0.78)
        ):
            return top_doc, round(top_score, 3), top_ej
        return None

    if top_score >= umbral_base and (margen >= 0.06 or top_score >= 0.72):
        return top_doc, round(top_score, 3), top_ej

    return None


def obtener_pistas_para_ollama(
    page: PageInfo,
    colegio: str = "",
    max_pistas: int = 4,
    ruta: Path = APRENDIZAJE_PATH,
) -> list[dict[str, str]]:
    """Devuelve hasta `max_pistas` correcciones previas relevantes como contexto few-shot para Ollama."""
    ejemplares = cargar_aprendizaje(ruta)
    if not ejemplares:
        return []

    titulo_comp = compact_normalize(page.title_text or page.header_text)[:320]
    header_comp = compact_normalize(page.header_text or page.full_text[:600])[:520]
    tokens_hdr = set(_extraer_tokens_estructurales(page.header_text or page.title_text, max_tokens=45))
    tokens_body = set(_extraer_tokens_estructurales(page.full_text, max_tokens=90))
    colegio_norm = compact_normalize(colegio) if colegio else ""

    puntuados: list[tuple[float, dict[str, Any]]] = []
    for ej in ejemplares:
        sim = _similitud_pagina_vs_ejemplar(
            titulo_comp, header_comp, tokens_hdr, tokens_body, colegio_norm, ej
        )
        if sim >= 0.25:
            puntuados.append((sim, ej))

    puntuados.sort(key=lambda x: x[0], reverse=True)
    return [
        {
            "doc_id": str(ej.get("doc_id", "")),
            "titulo_preview": str(ej.get("titulo_preview", "")),
        }
        for _, ej in puntuados[:max_pistas]
    ]


def eliminar_correccion(ejemplar_id: str, ruta: Path = APRENDIZAJE_PATH) -> bool:
    """Elimina una regla aprendida específica por su ID."""
    ejemplares = cargar_aprendizaje(ruta)
    nuevos = [e for e in ejemplares if e.get("id") != ejemplar_id]
    if len(nuevos) == len(ejemplares):
        return False
    guardar_aprendizaje(nuevos, ruta)
    return True


def limpiar_aprendizaje(ruta: Path = APRENDIZAJE_PATH) -> None:
    """Elimina todas las reglas aprendidas."""
    guardar_aprendizaje([], ruta)


def exportar_aprendizaje_json(ruta: Path = APRENDIZAJE_PATH) -> str:
    """Serializa el aprendizaje local a JSON para compartir entre computadores."""
    return json.dumps(cargar_aprendizaje(ruta), indent=2, ensure_ascii=False)


def importar_aprendizaje_json(
    contenido_json: str,
    catalogo: dict[str, Any],
    ruta: Path = APRENDIZAJE_PATH,
) -> tuple[bool, str, int]:
    """
    Importa y fusiona reglas aprendidas desde un archivo JSON, validando esquema y doc_ids
    contra el catálogo oficial (prevención de entradas maliciosas o corruptas).
    """
    if len(contenido_json.encode("utf-8", errors="ignore")) > 2 * 1024 * 1024:
        return False, "El archivo de aprendizaje supera el límite permitido (2 MB).", 0

    try:
        datos = json.loads(contenido_json)
    except json.JSONDecodeError:
        return False, "El archivo no es un JSON válido.", 0

    if not isinstance(datos, list):
        return False, "Formato inválido: se esperaba una lista de reglas aprendidas.", 0

    ids_validos = {d["id"] for d in catalogo["documentos"]} | {catalogo["otros_documentos"]["id"]}
    actuales = cargar_aprendizaje(ruta)
    ids_existentes = {str(e.get("id", "")) for e in actuales}

    agregados = 0
    for item in datos:
        if not isinstance(item, dict):
            continue
        did = str(item.get("doc_id", ""))
        if did not in ids_validos:
            continue
        tokens_h = [str(t)[:40] for t in item.get("tokens_header", []) if isinstance(t, str)][:45]
        tokens_b = [str(t)[:40] for t in item.get("tokens_body", []) if isinstance(t, str)][:90]
        if not tokens_h and not tokens_b:
            continue
        eid = str(item.get("id") or uuid.uuid4().hex[:10])[:24]
        if eid in ids_existentes:
            continue
        actuales.insert(
            0,
            {
                "id": eid,
                "fecha": str(item.get("fecha", ""))[:20],
                "colegio": str(item.get("colegio", ""))[:100],
                "colegio_norm": compact_normalize(str(item.get("colegio", "")))[:100],
                "doc_id": did,
                "doc_nombre": str(item.get("doc_nombre", did))[:120],
                "origen_doc_id": str(item.get("origen_doc_id", ""))[:40],
                "titulo_preview": str(item.get("titulo_preview", ""))[:110],
                "titulo_compact": str(item.get("titulo_compact", ""))[:320],
                "header_compact": str(item.get("header_compact", ""))[:520],
                "tokens_header": tokens_h,
                "tokens_body": tokens_b,
            },
        )
        ids_existentes.add(eid)
        agregados += 1

    if agregados > 0:
        guardar_aprendizaje(actuales, ruta)
    return True, f"Se importaron {agregados} regla(s) nueva(s) de aprendizaje.", agregados


# =============================================================================
# Aprendizaje seguro de firmas (etiquetas de cargo + umbral de tinta tenue)
# NUNCA aprende a marcar espacios en blanco (0 px) como firmados.
# =============================================================================
_CACHE_FIRMAS_MTIME: float | None = None
_CACHE_FIRMAS_DATA: list[dict[str, Any]] = []


def cargar_aprendizaje_firmas(ruta: Path = APRENDIZAJE_FIRMAS_PATH) -> list[dict[str, Any]]:
    """Carga aprendizaje_firmas.json con caché por mtime."""
    global _CACHE_FIRMAS_MTIME, _CACHE_FIRMAS_DATA
    if not ruta.exists():
        if ruta == APRENDIZAJE_FIRMAS_PATH:
            _CACHE_FIRMAS_MTIME = None
            _CACHE_FIRMAS_DATA = []
        return []
    try:
        mtime = ruta.stat().st_mtime
        if ruta == APRENDIZAJE_FIRMAS_PATH and _CACHE_FIRMAS_MTIME == mtime:
            return list(_CACHE_FIRMAS_DATA)
        data = json.loads(ruta.read_text(encoding="utf-8"))
        reglas = data if isinstance(data, list) else []
        if ruta == APRENDIZAJE_FIRMAS_PATH:
            _CACHE_FIRMAS_MTIME = mtime
            _CACHE_FIRMAS_DATA = reglas
        return list(reglas)
    except Exception:
        return []


def guardar_aprendizaje_firmas(
    reglas: list[dict[str, Any]], ruta: Path = APRENDIZAJE_FIRMAS_PATH
) -> None:
    """Guarda aprendizaje_firmas.json (ignorado por Git y conservado al actualizar)."""
    global _CACHE_FIRMAS_MTIME, _CACHE_FIRMAS_DATA
    recortadas = reglas[:MAX_REGLAS_FIRMAS]
    ruta.write_text(json.dumps(recortadas, indent=2, ensure_ascii=False), encoding="utf-8")
    if ruta == APRENDIZAJE_FIRMAS_PATH:
        _CACHE_FIRMAS_MTIME = ruta.stat().st_mtime
        _CACHE_FIRMAS_DATA = list(recortadas)


def registrar_aprendizaje_firma(
    rol: str,
    doc_id: str,
    colegio: str = "",
    etiquetas_nuevas: list[str] | None = None,
    pixeles_tinta: int = 0,
    ruta: Path = APRENDIZAJE_FIRMAS_PATH,
) -> tuple[dict[str, Any] | None, str]:
    """
    Guarda en `aprendizaje_firmas.json` lo útil de una firma confirmada manualmente:
    - Etiquetas de cargo nuevas detectadas o indicadas por la usuaria (ej. 'PROVEEDOR',
      'REPRESENTANTE LEGAL - CONTRATISTA') para ubicar el bloque de firma en futuros contratos.
    - Si había tinta pálida detectable (>= 55 px), ajusta un umbral más sensible (piso >= 65 px)
      para ese colegio y documento. NUNCA permite aprobar espacios vacíos (0 px).
    """
    rol_norm = normalize_text(rol)
    col_norm = compact_normalize(colegio) if colegio else ""

    etq_limpias: list[str] = []
    for e in etiquetas_nuevas or []:
        en = normalize_text(e)
        if en and 4 <= len(en) <= 60 and en not in etq_limpias:
            etq_limpias.append(en)

    umbral_tinta: int | None = None
    if pixeles_tinta >= 55:
        umbral_tinta = max(65, min(180, int(pixeles_tinta * 0.80)))

    if not etq_limpias and umbral_tinta is None:
        return (
            None,
            "Firma confirmada en este contrato (no se guardó regla automática porque la zona tenía muy poca tinta y sin etiqueta nueva; así evitamos falsos positivos si mañana falta una firma real).",
        )

    reglas = cargar_aprendizaje_firmas(ruta)
    # Actualizar si ya existe una regla para la misma combinación (colegio, doc_id, rol)
    existente = None
    for reg in reglas:
        if (
            reg.get("rol") == rol_norm
            and reg.get("doc_id") == doc_id
            and reg.get("colegio_norm", "") == col_norm
        ):
            existente = reg
            break

    if existente is not None:
        prev_etqs = list(existente.get("etiquetas", []))
        for e in etq_limpias:
            if e not in prev_etqs:
                prev_etqs.append(e)
        existente["etiquetas"] = prev_etqs[:15]
        if umbral_tinta is not None:
            prev_u = existente.get("umbral_tinta_px")
            existente["umbral_tinta_px"] = min(prev_u, umbral_tinta) if isinstance(prev_u, int) else umbral_tinta
        existente["fecha"] = datetime.now().strftime("%Y-%m-%d %H:%M")
        guardar_aprendizaje_firmas(reglas, ruta)
        regla_final = existente
    else:
        regla_final = {
            "id": uuid.uuid4().hex[:10],
            "fecha": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "rol": rol_norm,
            "doc_id": doc_id,
            "colegio": colegio.strip(),
            "colegio_norm": col_norm,
            "etiquetas": etq_limpias[:15],
            "umbral_tinta_px": umbral_tinta,
        }
        reglas.insert(0, regla_final)
        guardar_aprendizaje_firmas(reglas, ruta)

    partes: list[str] = []
    if etq_limpias:
        partes.append(f"etiqueta(s): {', '.join(etq_limpias[:3])}")
    if umbral_tinta is not None:
        partes.append(f"sensibilidad de tinta tenue ({umbral_tinta} px)")
    return regla_final, f"Aprendizaje de firmas actualizado ({'; '.join(partes)})."


def obtener_etiquetas_aprendidas_firma(
    rol: str,
    doc_id: str,
    colegio: str = "",
    ruta: Path = APRENDIZAJE_FIRMAS_PATH,
) -> list[str]:
    """Devuelve etiquetas de cargo aprendidas para un rol (válidas para todos los colegios)."""
    rol_norm = normalize_text(rol)
    _ = doc_id
    _ = colegio
    out: list[str] = []
    for reg in cargar_aprendizaje_firmas(ruta):
        if reg.get("rol") != rol_norm:
            continue
        for e in reg.get("etiquetas", []):
            if isinstance(e, str) and e and e not in out:
                out.append(e)
    return out


def obtener_umbral_tinta_aprendido(
    rol: str,
    doc_id: str,
    colegio: str = "",
    ruta: Path = APRENDIZAJE_FIRMAS_PATH,
) -> int | None:
    """Devuelve el umbral de tinta aprendido para (colegio, doc_id, rol), o None si no aplica."""
    rol_norm = normalize_text(rol)
    col_norm = compact_normalize(colegio) if colegio else ""
    candidatos: list[int] = []
    for reg in cargar_aprendizaje_firmas(ruta):
        if reg.get("rol") != rol_norm or reg.get("doc_id") != doc_id:
            continue
        reg_col = str(reg.get("colegio_norm", ""))
        if reg_col and col_norm and reg_col != col_norm:
            continue
        u = reg.get("umbral_tinta_px")
        if isinstance(u, int) and u >= 65:
            candidatos.append(u)
    return min(candidatos) if candidatos else None


def eliminar_aprendizaje_firma(regla_id: str, ruta: Path = APRENDIZAJE_FIRMAS_PATH) -> bool:
    reglas = cargar_aprendizaje_firmas(ruta)
    nuevas = [r for r in reglas if r.get("id") != regla_id]
    if len(nuevas) == len(reglas):
        return False
    guardar_aprendizaje_firmas(nuevas, ruta)
    return True


def limpiar_aprendizaje_firmas(ruta: Path = APRENDIZAJE_FIRMAS_PATH) -> None:
    guardar_aprendizaje_firmas([], ruta)


# =============================================================================
# Aprendizaje de orden interno de páginas (aprendizaje_orden.json)
# Aprende la huella estructural y posición relativa de hojas de documentos multipágina
# para ordenarlas bien incluso si llegan revueltas o sin encabezados de cláusula.
# =============================================================================
_CACHE_ORDEN_MTIME: float | None = None
_CACHE_ORDEN_DATA: list[dict[str, Any]] = []


def cargar_aprendizaje_orden(ruta: Path = APRENDIZAJE_ORDEN_PATH) -> list[dict[str, Any]]:
    """Carga aprendizaje_orden.json con caché por mtime."""
    global _CACHE_ORDEN_MTIME, _CACHE_ORDEN_DATA
    if not ruta.exists():
        if ruta == APRENDIZAJE_ORDEN_PATH:
            _CACHE_ORDEN_MTIME = None
            _CACHE_ORDEN_DATA = []
        return []
    try:
        mtime = ruta.stat().st_mtime
        if ruta == APRENDIZAJE_ORDEN_PATH and _CACHE_ORDEN_MTIME == mtime:
            return list(_CACHE_ORDEN_DATA)
        data = json.loads(ruta.read_text(encoding="utf-8"))
        reglas = data if isinstance(data, list) else []
        if ruta == APRENDIZAJE_ORDEN_PATH:
            _CACHE_ORDEN_MTIME = mtime
            _CACHE_ORDEN_DATA = reglas
        return list(reglas)
    except Exception:
        return []


def guardar_aprendizaje_orden(
    reglas: list[dict[str, Any]], ruta: Path = APRENDIZAJE_ORDEN_PATH
) -> None:
    """Guarda aprendizaje_orden.json (ignorado por Git y conservado al actualizar)."""
    global _CACHE_ORDEN_MTIME, _CACHE_ORDEN_DATA
    recortadas = reglas[:MAX_REGLAS_ORDEN]
    ruta.write_text(json.dumps(recortadas, indent=2, ensure_ascii=False), encoding="utf-8")
    if ruta == APRENDIZAJE_ORDEN_PATH:
        _CACHE_ORDEN_MTIME = ruta.stat().st_mtime
        _CACHE_ORDEN_DATA = list(recortadas)


def _tokens_cuerpo_pagina(page: PageInfo, max_tokens: int = 90) -> list[str]:
    """Extrae tokens distintivos del cuerpo (bajo el 20% superior) evitando el membrete repetido."""
    if page.boxes and page.height > 0:
        limite = page.height * 0.20
        txt = " ".join(b.text for b in page.boxes if b.cy > limite)
        toks = _extraer_tokens_estructurales(txt, max_tokens=max_tokens)
        if len(toks) >= 6:
            return toks
    return _extraer_tokens_estructurales(page.full_text, max_tokens=max_tokens)


def _preview_cuerpo_pagina(page: PageInfo) -> str:
    """Snippet legible del inicio del cuerpo de la página (sin membrete) para mostrar en el panel."""
    if page.boxes and page.height > 0:
        limite = page.height * 0.22
        palabras = [b.text for b in sorted(page.boxes, key=lambda b: (b.y0, b.x0)) if b.cy > limite]
        txt = re.sub(r"\s+", " ", " ".join(palabras[:18])).strip()
        if txt:
            return txt[:95]
    txt = re.sub(r"\s+", " ", (page.full_text or "")).strip()
    return txt[:95] if txt else "(página sin texto legible)"


def registrar_aprendizaje_orden(
    doc_id: str,
    doc_nombre: str,
    paginas_ordenadas: list[PageInfo],
    colegio: str = "",
    ruta: Path = APRENDIZAJE_ORDEN_PATH,
) -> int:
    """
    Guarda la posición relativa (0.0..1.0) y huella estructural de cada hoja del documento
    reordenado por la usuaria en `aprendizaje_orden.json`. Retorna cantidad de hojas registradas.
    """
    n_total = len(paginas_ordenadas)
    if n_total < 2:
        return 0

    col_norm = compact_normalize(colegio) if colegio else ""
    reglas = cargar_aprendizaje_orden(ruta)
    guardadas = 0

    for idx, pg in enumerate(paginas_ordenadas):
        toks = _tokens_cuerpo_pagina(pg, max_tokens=90)
        if len(toks) < 4:
            continue
        tok_set = set(toks)
        pos_rel = round(idx / float(max(1, n_total - 1)), 4)

        # Reemplazar regla casi idéntica del mismo doc_id y colegio
        nuevas_reglas: list[dict[str, Any]] = []
        for reg in reglas:
            if (
                reg.get("doc_id") == doc_id
                and reg.get("colegio_norm", "") == col_norm
                and _jaccard(tok_set, set(reg.get("tokens_cuerpo", []))) >= 0.82
            ):
                continue
            nuevas_reglas.append(reg)

        nuevas_reglas.insert(
            0,
            {
                "id": uuid.uuid4().hex[:10],
                "fecha": datetime.now().strftime("%Y-%m-%d %H:%M"),
                "doc_id": doc_id,
                "doc_nombre": doc_nombre,
                "colegio": colegio.strip(),
                "colegio_norm": col_norm,
                "indice_pagina": idx + 1,
                "total_paginas": n_total,
                "posicion_relativa": pos_rel,
                "preview": _preview_cuerpo_pagina(pg),
                "tokens_cuerpo": toks,
            },
        )
        reglas = nuevas_reglas
        guardadas += 1

    if guardadas > 0:
        guardar_aprendizaje_orden(reglas, ruta)
    return guardadas


def predecir_posicion_aprendida(
    page: PageInfo,
    doc_id: str,
    colegio: str = "",
    umbral: float = 0.50,
    ruta: Path = APRENDIZAJE_ORDEN_PATH,
) -> float | None:
    """
    Devuelve la posición relativa aprendida [0.0..1.0] para una página de `doc_id`
    si coincide estructuralmente con una hoja ordenada previamente, o None.
    """
    reglas = [r for r in cargar_aprendizaje_orden(ruta) if r.get("doc_id") == doc_id]
    if not reglas:
        return None

    tok_set = set(_tokens_cuerpo_pagina(page, max_tokens=90))
    if len(tok_set) < 4:
        return None
    col_norm = compact_normalize(colegio) if colegio else ""

    mejor_sim = 0.0
    mejor_pos: float | None = None
    for reg in reglas:
        sim = _jaccard(tok_set, set(reg.get("tokens_cuerpo", [])))
        if col_norm and reg.get("colegio_norm", "") == col_norm:
            sim = min(1.0, sim + 0.05)
        if sim > mejor_sim:
            mejor_sim = sim
            pos_val = reg.get("posicion_relativa")
            if isinstance(pos_val, (int, float)):
                mejor_pos = float(pos_val)

    if mejor_pos is not None and mejor_sim >= umbral:
        return mejor_pos
    return None


def eliminar_aprendizaje_orden(regla_id: str, ruta: Path = APRENDIZAJE_ORDEN_PATH) -> bool:
    reglas = cargar_aprendizaje_orden(ruta)
    nuevas = [r for r in reglas if r.get("id") != regla_id]
    if len(nuevas) == len(reglas):
        return False
    guardar_aprendizaje_orden(nuevas, ruta)
    return True


def limpiar_aprendizaje_orden(ruta: Path = APRENDIZAJE_ORDEN_PATH) -> None:
    guardar_aprendizaje_orden([], ruta)
