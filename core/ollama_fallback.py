"""Cliente minimalista de Ollama local: solo se invoca en páginas o firmas dudosas."""

from __future__ import annotations

import base64
import json
import re
from typing import Any

import cv2
import numpy as np
import requests

from core.classifier import ClassificationResult, detectar_secciones_pagina
from core.pdf_processor import PageInfo
from core.signature_checker import SignatureCheckResult


def verificar_conexion_ollama(url: str, modelo: str) -> tuple[bool, str, list[str]]:
    """Verifica si Ollama está encendido y si el modelo visual configurado está descargado."""
    base = url.rstrip("/")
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
        # Coincidencia exacta o sin tag ":latest"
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


def _img_bgr_to_base64_jpeg(img_bgr: np.ndarray, max_dim: int = 1024) -> str:
    """Redimensiona suavemente y codifica a JPEG base64 para minimizar RAM/tiempo en Ollama."""
    h, w = img_bgr.shape[:2]
    if max(h, w) > max_dim:
        scale = max_dim / float(max(h, w))
        img_bgr = cv2.resize(img_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        return ""
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _png_bytes_to_base64_jpeg(png_bytes: bytes, max_dim: int = 768) -> str:
    arr = np.frombuffer(png_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return base64.b64encode(png_bytes).decode("ascii")
    return _img_bgr_to_base64_jpeg(img, max_dim=max_dim)


def _extraer_json_respuesta(texto: str) -> dict[str, Any] | None:
    """Extrae el primer objeto JSON válido de la respuesta del modelo."""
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
    timeout: int = 90,
) -> dict[str, Any] | None:
    """Realiza una llamada puntual a /api/chat de Ollama con una imagen."""
    endpoint = f"{url.rstrip('/')}/api/chat"
    payload = {
        "model": modelo,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0.0},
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
    timeout: int = 90,
) -> ClassificationResult:
    """
    Usa Ollama visual únicamente cuando la clasificación local por OCR quedó dudosa.
    """
    if page.image_bgr is None:
        return resultado_actual

    img_b64 = _img_bgr_to_base64_jpeg(page.image_bgr, max_dim=1024)
    if not img_b64:
        return resultado_actual

    opciones_txt = "\n".join(
        f'- "{d["id"]}": {d["nombre"]} ({d["nombre_archivo"]})'
        for d in catalogo["documentos"]
    )
    opciones_txt += (
        f'\n- "{catalogo["otros_documentos"]["id"]}": '
        "Cualquier otro soporte (CDT/Disponibilidad de Tesorería, Certificado de inhabilidades, RUT, factura, cédula, seguridad social, póliza, cotización)."
    )

    prompt = (
        "Eres un auditor experto de contratos escolares en Colombia. "
        "Mira la imagen de esta página de un expediente contractual y clasifícala en EXACTAMENTE uno de estos IDs:\n"
        f"{opciones_txt}\n\n"
        "OJO: 'cdp' es Disponibilidad PRESUPUESTAL; si dice Disponibilidad de TESORERIA (CDT) corresponde a 'otros_documentos'.\n"
        "Responde SOLO en JSON estricto con este formato:\n"
        '{"doc_id": "<uno de los ids exactos>", "confianza": 0.9, "razon": "<breve explicación en español>"}'
    )

    parsed = _llamar_ollama_vision(url, modelo, prompt, img_b64, timeout=timeout)
    if not parsed or "doc_id" not in parsed:
        return resultado_actual

    doc_id = str(parsed.get("doc_id", "")).strip()
    conf = float(parsed.get("confianza", 0.8))
    razon = str(parsed.get("razon", "Clasificado por Ollama")).strip()

    # Buscar en los 13 documentos oficiales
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
                razon=f"Ollama: {razon}",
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
            razon=f"Ollama: {razon}",
        )

    return resultado_actual


def verificar_firma_con_ollama(
    sig_result: SignatureCheckResult,
    url: str,
    modelo: str,
    timeout: int = 90,
) -> SignatureCheckResult:
    """
    Usa Ollama visual únicamente para resolver una casilla de firma que quedó DUDOSA en OpenCV.
    Envía solo el recorte pequeño de la firma para máxima velocidad.
    """
    if not sig_result.recorte_png:
        return sig_result

    img_b64 = _png_bytes_to_base64_jpeg(sig_result.recorte_png, max_dim=768)
    if not img_b64:
        return sig_result

    prompt = (
        f"Observa este recorte de la zona de firma correspondiente al rol '{sig_result.rol}' "
        "en un documento contractual.\n"
        "Determina si existe una firma (manuscrita, rúbrica, garabato o firma digital escaneada) "
        "encima o sobre el nombre/cargo, o si el espacio de firma está en blanco/sin firmar.\n"
        "Ignora el nombre impreso a computador, los bordes de tablas y las sombras tenues del reverso del papel.\n"
        "Responde SOLO en JSON estricto:\n"
        '{"firmado": true, "confianza": "alta", "explicacion": "Se observa firma manuscrita encima del nombre"}'
    )

    parsed = _llamar_ollama_vision(url, modelo, prompt, img_b64, timeout=timeout)
    if not parsed or "firmado" not in parsed:
        return sig_result

    firmado = bool(parsed.get("firmado"))
    conf = str(parsed.get("confianza", "media")).lower()
    explicacion = str(parsed.get("explicacion", "")).strip()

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
