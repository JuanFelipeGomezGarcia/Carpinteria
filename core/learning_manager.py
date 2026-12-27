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
MAX_EJEMPLARES = 300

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
