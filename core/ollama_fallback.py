"""Cliente minimalista de Ollama local: solo se invoca en páginas o firmas dudosas."""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.parse import urlparse

import cv2
import numpy as np
import requests

from core.classifier import (
    ClassificationResult,
    _es_otro_documento_conocido,
    _match_patron,
    detectar_secciones_pagina,
)
from core.pdf_processor import PageInfo, compact_normalize, normalize_text
from core.signature_checker import SignatureCheckResult


HOSTS_OLLAMA_LOCALES = {"localhost", "127.0.0.1", "::1"}


def validar_url_ollama_local(url: str) -> tuple[bool, str]:
    """Valida que la URL de Ollama sea estrictamente local (prevención SSRF / fuga de documentos)."""
    limpia = (url or "").strip()
    if not limpia:
        return False, "La URL de Ollama está vacía."
    try:
        parsed = urlparse(limpia)
    except ValueError:
        return False, "La URL de Ollama no tiene un formato válido."
    if parsed.scheme not in ("http", "https"):
        return False, "La URL de Ollama debe usar esquema http:// o https://."
    host = (parsed.hostname or "").lower()
    if host not in HOSTS_OLLAMA_LOCALES:
        return (
            False,
            f"Por seguridad, Ollama solo puede apuntar a este equipo (localhost o 127.0.0.1), no a '{host}'.",
        )
    return True, limpia.rstrip("/")


def verificar_conexion_ollama(url: str, modelo: str) -> tuple[bool, str, list[str]]:
    """Verifica si Ollama está encendido y si el modelo visual configurado está descargado."""
    es_valida, base_o_err = validar_url_ollama_local(url)
    if not es_valida:
        return False, base_o_err, []
    base = base_o_err
    try:
        resp = requests.get(f"{base}/api/tags", timeout=4)
        resp.raise_for_status()
        data = resp.json()
        modelos = [m.get("name", "") for m in data.get("models", [])]
        if not modelos:
            return (
                False,
                f"Ollama responde en {base}, pero aún no tiene modelos descargados. Ejecuta: ollama pull {modelo}",
                [],
            )
        modelo_base = modelo.split(":")[0]
        encontrado = any(m == modelo or m.startswith(f"{modelo_base}:") for m in modelos)
        if not encontrado:
            return (
                False,
                f"Ollama está activo, pero no se encontró '{modelo}'. Descárgalo con: ollama pull {modelo}",
                modelos,
            )
        return True, f"Conectado a Ollama ({modelo})", modelos
    except requests.RequestException as exc:
        return (
            False,
            f"No se pudo conectar a Ollama en {base} ({exc.__class__.__name__}). El sistema seguirá funcionando en modo OCR + OpenCV.",
            [],
        )


def _img_bgr_to_base64_jpeg(img_bgr: np.ndarray, max_dim: int = 640) -> str:
    """Redimensiona suavemente y codifica a JPEG base64 para minimizar RAM/tiempo en Ollama."""
    h, w = img_bgr.shape[:2]
    if max(h, w) > max_dim:
        scale = max_dim / float(max(h, w))
        img_bgr = cv2.resize(img_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        return ""
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _png_bytes_to_base64_jpeg(png_bytes: bytes, max_dim: int = 448) -> str:
    arr = np.frombuffer(png_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return base64.b64encode(png_bytes).decode("ascii")
    return _img_bgr_to_base64_jpeg(img, max_dim=max_dim)


def _extraer_json_respuesta(texto: str) -> dict[str, Any] | None:
    if not texto:
        return None
    texto = texto.strip()
    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{[\s\S]*\}", texto)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    return None


def _llamar_ollama_vision(
    url: str,
    modelo: str,
    prompt: str,
    image_b64: str,
    json_schema: dict[str, Any] | str = "json",
    timeout: int = 180,
) -> dict[str, Any] | None:
    """Realiza una llamada puntual a /api/chat de Ollama local con esquema JSON estricto."""
    es_valida, base = validar_url_ollama_local(url)
    if not es_valida:
        return None
    endpoint = f"{base}/api/chat"
    payload: dict[str, Any] = {
        "model": modelo,
        "stream": False,
        "format": json_schema,
        "keep_alive": "10m",
        "options": {
            "temperature": 0.0,
            "num_ctx": 2048,
            "num_predict": 180,
        },
        "messages": [
            {
                "role": "user",
                "content": prompt,
                "images": [image_b64],
            }
        ],
    }
    try:
        resp = requests.post(endpoint, json=payload, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        content = data.get("message", {}).get("content", "")
        return _extraer_json_respuesta(content)
    except Exception:
        return None


def clasificar_pagina_con_ollama(
    page: PageInfo,
    resultado_actual: ClassificationResult,
    catalogo: dict[str, Any],
    url: str,
    modelo: str,
    timeout: int = 180,
    colegio: str = "",
) -> ClassificationResult:
    """
    Usa Ollama visual únicamente cuando la clasificación local por OCR quedó dudosa.
    Usa JSON Schema con enum de los IDs exactos del catálogo para evitar errores de formato.
    """
    if page.image_bgr is None:
        return resultado_actual

    # Enviar la mitad superior (membrete + título + inicio de tabla) a 560px máx.
    h, w = page.image_bgr.shape[:2]
    header_crop = page.image_bgr[0 : int(h * 0.52), 0:w]
    img_b64 = _img_bgr_to_base64_jpeg(header_crop, max_dim=560)
    if not img_b64:
        return resultado_actual

    ids_validos = [d["id"] for d in catalogo["documentos"]] + [catalogo["otros_documentos"]["id"]]
    opciones_txt = "\n".join(
        f'- "{d["id"]}": {d["nombre"]} ({d["nombre_archivo"]})'
        for d in catalogo["documentos"]
    )
    opciones_txt += (
        f'\n- "{catalogo["otros_documentos"]["id"]}": '
        "Cualquier otro soporte (Certificado de Disponibilidad de TESORERIA / CDT, Certificado de inhabilidades, RUT, factura, cédula, seguridad social, póliza, cotización)."
    )

    from core.learning_manager import obtener_pistas_para_ollama

    pistas = obtener_pistas_para_ollama(page, colegio=colegio, max_pistas=4)
    bloque_pistas = ""
    if pistas:
        lineas_p = "\n".join(
            f"- Si el encabezado se parece a '{p['titulo_preview']}' -> doc_id='{p['doc_id']}'."
            for p in pistas
        )
        bloque_pistas = f"\nEJEMPLOS CORREGIDOS PREVIAMENTE POR EL USUARIO:\n{lineas_p}\n"

    prompt = (
        "Eres un auditor de contratos escolares en Colombia. "
        "Primero lee el TÍTULO exacto de la parte superior de la imagen, y luego elige el ID correspondiente de esta lista:\n"
        f"{opciones_txt}\n\n"
        "REGLAS IMPORTANTES:\n"
        "- Si el título dice 'CERTIFICADO DE DISPONIBILIDAD PRESUPUESTAL' -> doc_id='cdp'.\n"
        "- Si el título dice 'CERTIFICADO DE DISPONIBILIDAD DE TESORERÍA' (CDT) -> doc_id='otros_documentos'.\n"
        "- Si el título dice 'COMPROBANTE DE EGRESO' -> doc_id='egreso'.\n"
        "- Si el título dice 'CERTIFICADO DE REGISTRO PRESUPUESTAL' -> doc_id='rp'.\n"
        f"{bloque_pistas}"
        "Responde SOLO en JSON."
    )

    schema = {
        "type": "object",
        "properties": {
            "titulo_leido": {"type": "string"},
            "doc_id": {"type": "string", "enum": ids_validos},
            "confianza": {"type": "number"},
        },
        "required": ["titulo_leido", "doc_id", "confianza"],
    }

    parsed = _llamar_ollama_vision(
        url, modelo, prompt, img_b64, json_schema=schema, timeout=timeout
    )
    if not parsed or "doc_id" not in parsed:
        return resultado_actual

    doc_id = str(parsed.get("doc_id", "")).strip()
    conf = float(parsed.get("confianza", 0.85))
    titulo_leido = str(parsed.get("titulo_leido", "Clasificado por Ollama")).strip()

    # Salvaguarda determinística sobre el título que leyó Ollama (evita confusiones como CDP vs CDT)
    norm_tit = normalize_text(titulo_leido)
    comp_tit = compact_normalize(titulo_leido)
    if comp_tit:
        if _es_otro_documento_conocido(comp_tit, comp_tit) is not None:
            doc_id = catalogo["otros_documentos"]["id"]
        else:
            for doc in catalogo["documentos"]:
                excluido = any(
                    compact_normalize(excl) in comp_tit
                    for excl in doc.get("palabras_excluyentes", [])
                )
                if excluido:
                    continue
                if doc["id"] == "contrato":
                    continue
                if any(_match_patron(pat, norm_tit, comp_tit) for pat in doc.get("patrones_titulo", [])):
                    doc_id = doc["id"]
                    break

    for doc in catalogo["documentos"]:
        if doc["id"] == doc_id:
            secciones = detectar_secciones_pagina(page, doc)
            return ClassificationResult(
                doc_id=doc["id"],
                doc_numero=int(doc["numero"]),
                doc_nombre=doc["nombre"],
                nombre_archivo=doc["nombre_archivo"],
                confianza=round(min(1.0, max(0.0, conf)), 3),
                dudosa=False,
                metodo="ollama_vision",
                secciones_encontradas=secciones,
                razon=f"Ollama: {titulo_leido}",
            )

    otros = catalogo["otros_documentos"]
    if doc_id == otros["id"]:
        return ClassificationResult(
            doc_id=otros["id"],
            doc_numero=None,
            doc_nombre="Otros documentos",
            nombre_archivo=otros["nombre_archivo"],
            confianza=round(min(1.0, max(0.0, conf)), 3),
            dudosa=False,
            metodo="ollama_vision",
            razon=f"Ollama: {titulo_leido}",
        )

    return resultado_actual


def verificar_firma_con_ollama(
    sig_result: SignatureCheckResult,
    url: str,
    modelo: str,
    timeout: int = 180,
) -> SignatureCheckResult:
    """
    Usa Ollama visual únicamente para resolver una casilla de firma que quedó DUDOSA en OpenCV.
    Envía solo el recorte pequeño de la firma con JSON Schema estricto.
    """
    if not sig_result.recorte_png:
        return sig_result

    img_b64 = _png_bytes_to_base64_jpeg(sig_result.recorte_png, max_dim=448)
    if not img_b64:
        return sig_result

    prompt = (
        f"Observa este recorte de la zona de firma correspondiente al rol '{sig_result.rol}' "
        "en un documento contractual.\n"
        "Determina si existe una firma manuscrita o digital (garabato, rúbrica o nombre escrito a mano en cursiva) "
        "encima o sobre el nombre impreso/cargo, o si el espacio encima del nombre impreso está en blanco/sin firmar.\n"
        "Ignora el nombre escrito a computador, los bordes rectos de tablas y las sombras grises tenues del reverso del papel.\n"
        "Responde SOLO en JSON."
    )

    schema = {
        "type": "object",
        "properties": {
            "observacion": {"type": "string"},
            "firmado": {"type": "boolean"},
            "confianza": {"type": "string", "enum": ["alta", "media", "baja"]},
        },
        "required": ["observacion", "firmado", "confianza"],
    }

    parsed = _llamar_ollama_vision(
        url, modelo, prompt, img_b64, json_schema=schema, timeout=timeout
    )
    if not parsed or "firmado" not in parsed:
        return sig_result

    firmado = bool(parsed.get("firmado"))
    conf = str(parsed.get("confianza", "media")).lower()
    explicacion = str(parsed.get("observacion", "")).strip()

    if conf == "baja":
        nuevo_estado = "DUDOSO"
    else:
        nuevo_estado = "FIRMADO" if firmado else "SIN_FIRMA"

    return SignatureCheckResult(
        doc_id=sig_result.doc_id,
        doc_archivo=sig_result.doc_archivo,
        rol=sig_result.rol,
        pagina_documento=sig_result.pagina_documento,
        estado=nuevo_estado,
        metodo="ollama_vision",
        pixeles_tinta=sig_result.pixeles_tinta,
        ancho_trazo=sig_result.ancho_trazo,
        etiqueta_encontrada=sig_result.etiqueta_encontrada,
        detalle=f"Ollama ({conf}): {explicacion}" if explicacion else f"Ollama: {nuevo_estado}",
        recorte_png=sig_result.recorte_png,
    )
