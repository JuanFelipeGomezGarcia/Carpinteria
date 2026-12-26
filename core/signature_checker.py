"""Verificación local de firmas con OpenCV + recorte visual de cada zona de firma."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from core.pdf_processor import PageInfo, TextBox, _run_rapidocr, compact_normalize, normalize_text


@dataclass
class SignatureCheckResult:
    """Resultado de la verificación de una firma requerida en un documento."""

    doc_id: str
    doc_archivo: str
    rol: str
    pagina_documento: int  # 1-based dentro del documento ensamblado
    estado: str  # "FIRMADO", "SIN_FIRMA", "DUDOSO"
    metodo: str  # "opencv" o "ollama_vision"
    pixeles_tinta: int = 0
    ancho_trazo: int = 0
    etiqueta_encontrada: bool = True
    detalle: str = ""
    recorte_png: bytes | None = None


def _encode_png(img_bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img_bgr)
    return buf.tobytes() if ok else b""


def _agrupar_en_lineas(boxes: list[TextBox]) -> list[list[TextBox]]:
    """Agrupa cajas de texto en líneas horizontales para encontrar etiquetas de firma."""
    sorted_boxes = sorted(boxes, key=lambda b: (b.y0, b.x0))
    lines: list[list[TextBox]] = []
    for box in sorted_boxes:
        placed = False
        for line in lines:
            ref = line[0]
            tol = max(10.0, min(ref.height, box.height) * 0.65)
            if abs(box.cy - ref.cy) <= tol:
                line.append(box)
                placed = True
                break
        if not placed:
            lines.append([box])
    return [sorted(ln, key=lambda b: b.x0) for ln in lines]


def _encontrar_ancla_rol(
    boxes: list[TextBox], page_height: int, etiquetas: list[str]
) -> TextBox | None:
    """
    Busca la caja exacta de la etiqueta del rol (ej. RECTOR, PAGADORA, SUPERVISORA, CONTRATISTA)
    en la zona de firmas (mitad/tercio inferior de la página).
    Evita confundir la palabra dentro de párrafos largos.
    """
    etiquetas_norm = {normalize_text(e) for e in etiquetas}
    etiquetas_compact = {compact_normalize(e) for e in etiquetas}
    lines = _agrupar_en_lineas(boxes)

    candidatos: list[tuple[int, float, TextBox]] = []
    # Buscar en el 72% inferior (en documentos cortos de 1 pág. las firmas pueden estar a mitad de hoja)
    y_min = page_height * 0.28

    for line in lines:
        avg_y = sum(b.cy for b in line) / len(line)
        if avg_y < y_min:
            continue

        # A veces RECTOR y CONTRATISTA están en la misma línea horizontal pero muy separados en X.
        # Dividimos una línea en clusters horizontales si hay un hueco > 70 px.
        clusters: list[list[TextBox]] = []
        for box in line:
            if not clusters:
                clusters.append([box])
            else:
                prev = clusters[-1][-1]
                if box.x0 - prev.x1 > 65.0:
                    clusters.append([box])
                else:
                    clusters[-1].append(box)

        for cluster in clusters:
            texto_cluster = normalize_text(" ".join(b.text for b in cluster))
            compacto_cluster = compact_normalize(" ".join(b.text for b in cluster))
            palabras = [p for p in re.findall(r"[A-Z]+", texto_cluster) if p]
            if not palabras:
                continue

            # Coincidencia exacta de etiqueta sola o con hasta 3 caracteres de ruido por trazo de firma encima
            # (ej. 'IPAGADORA' cuando un trazo vertical de la firma cruza la letra P)
            coincide_exacto = (
                compacto_cluster in etiquetas_compact
                or texto_cluster in etiquetas_norm
                or (len(palabras) <= 2 and any(p in etiquetas_norm for p in palabras))
            )
            coincide_con_trazo = any(
                etq in compacto_cluster and len(compacto_cluster) <= len(etq) + 3
                for etq in etiquetas_compact
            )
            if coincide_exacto or coincide_con_trazo:
                merged = TextBox(
                    text=texto_cluster,
                    x0=min(b.x0 for b in cluster),
                    y0=min(b.y0 for b in cluster),
                    x1=max(b.x1 for b in cluster),
                    y1=max(b.y1 for b in cluster),
                    confidence=min(b.confidence for b in cluster),
                )
                prio = 3 if compacto_cluster in etiquetas_compact else (2 if coincide_exacto else 1)
                candidatos.append((prio, merged.cy, merged))

    if not candidatos:
        return None

    # Elegir mayor prioridad y posición más baja en la página (zona de firmas)
    candidatos.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidatos[0][2]


def _encontrar_nombre_encima(
    boxes: list[TextBox], dpi: int, anchor: TextBox
) -> TextBox | None:
    """
    Busca la línea del nombre impreso (persona o empresa) justo encima del rol.
    En los formatos de colegios suele estar entre 8 y 65 píxeles (a 150 DPI) por encima del rol.
    """
    escala = dpi / 150.0
    max_dy = 70.0 * escala
    x_margin = 160.0 * escala

    candidatos: list[TextBox] = []
    for box in boxes:
        if box.y1 <= anchor.y0 + (5.0 * escala) and box.y0 >= anchor.y0 - max_dy:
            # Debe solaparse horizontalmente con el bloque del rol
            if box.x1 >= anchor.x0 - x_margin and box.x0 <= anchor.x1 + x_margin:
                # Evitar frases largas de cierre como "Para constancia, firman..." o "Se firma en..."
                norm = normalize_text(box.text)
                if any(
                    kw in norm
                    for kw in (
                        "PARA CONSTANCIA",
                        "SE FIRMA",
                        "EXPEDIDO",
                        "DADA EN",
                        "ATENTAMENTE",
                        "BANCO",
                        "CUENTA",
                    )
                ):
                    continue
                candidatos.append(box)

    if not candidatos:
        return None

    # Tomar la fila más cercana justo encima del anchor
    closest_y1 = max(b.y1 for b in candidatos)
    row_boxes = [b for b in candidatos if abs(b.y1 - closest_y1) <= 22.0 * escala]
    return TextBox(
        text=" ".join(b.text for b in sorted(row_boxes, key=lambda x: x.x0)),
        x0=min(b.x0 for b in row_boxes),
        y0=min(b.y0 for b in row_boxes),
        x1=max(b.x1 for b in row_boxes),
        y1=max(b.y1 for b in row_boxes),
    )


def _analizar_tinta_firma(
    crop_bgr: np.ndarray,
    text_boxes_rel: list[tuple[int, int, int, int]],
) -> tuple[int, int]:
    """
    Analiza la presencia de trazos de tinta oscura de firma en el recorte,
    eliminando líneas rectas de tablas y trasluz gris de escáner doble cara.
    Retorna (pixeles_tinta_util, ancho_trazo_horizontal).
    """
    if crop_bgr.size == 0:
        return 0, 0

    gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape

    # Mediana del fondo (papel blanco ~240-255, escaneado ~220-250)
    bg_median = float(np.median(gray))
    # Umbral estricto para ignorar el trasluz gris tenue de páginas impresas a doble cara
    ink_thresh = int(min(172, max(95, bg_median - 52)))
    mask = (gray < ink_thresh).astype(np.uint8) * 255

    # Enmascarar cajas de texto impreso que pudieran haber caído dentro del recorte
    for rx0, ry0, rx1, ry1 in text_boxes_rel:
        pad = 3
        x0 = max(0, rx0 - pad)
        y0 = max(0, ry0 - pad)
        x1 = min(w, rx1 + pad)
        y1 = min(h, ry1 + pad)
        if x1 > x0 and y1 > y0:
            mask[y0:y1, x0:x1] = 0

    # Eliminar líneas rectas largas horizontales y verticales (bordes de tablas o línea de firma)
    h_len = max(35, int(w * 0.28))
    v_len = max(35, int(h * 0.45))
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (h_len, 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, v_len))

    h_lines = cv2.morphologyEx(mask, cv2.MORPH_OPEN, h_kernel)
    v_lines = cv2.morphologyEx(mask, cv2.MORPH_OPEN, v_kernel)
    # Dilatar ligeramente las líneas detectadas para quitar sus bordes suavizados
    lines_combined = cv2.dilate(cv2.bitwise_or(h_lines, v_lines), np.ones((3, 3), np.uint8))
    clean_mask = cv2.bitwise_and(mask, cv2.bitwise_not(lines_combined))

    # Analizar componentes conectados descartando motas pequeñas de polvo del escáner
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(clean_mask, connectivity=8)

    total_ink_pixels = 0
    xs_min: list[int] = []
    xs_max: list[int] = []

    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        bx = int(stats[lbl, cv2.CC_STAT_LEFT])

        # Ignorar ruido diminuto (< 8 px) o segmentos demasiado planos (restos de líneas)
        if area < 8:
            continue
        if bw > 60 and bh <= 3:
            continue

        total_ink_pixels += area
        xs_min.append(bx)
        xs_max.append(bx + bw)

    ancho_trazo = (max(xs_max) - min(xs_min)) if xs_min else 0
    return total_ink_pixels, ancho_trazo


def verificar_firma_en_pagina(
    page: PageInfo,
    doc_id: str,
    doc_archivo: str,
    firma_spec: dict[str, Any],
    pagina_documento: int,
) -> SignatureCheckResult:
    """
    Verifica si una firma específica (ej. RECTOR, PAGADORA, SUPERVISORA, CONTRATISTA)
    está presente en la página dada usando OpenCV.
    """
    rol = str(firma_spec["rol"])
    etiquetas = list(firma_spec.get("etiquetas", [rol]))

    if page.image_bgr is None:
        return SignatureCheckResult(
            doc_id=doc_id,
            doc_archivo=doc_archivo,
            rol=rol,
            pagina_documento=pagina_documento,
            estado="DUDOSO",
            metodo="opencv",
            etiqueta_encontrada=False,
            detalle="Imagen de página no disponible para análisis visual.",
        )

    img = page.image_bgr
    img_h, img_w = img.shape[:2]
    escala = page.dpi / 150.0

    boxes_activas = page.boxes
    anchor = _encontrar_ancla_rol(boxes_activas, page.height, etiquetas)
    if anchor is None and page.source_type == "escaneado_winocr":
        # Respaldo quirúrgico rápido (~0.8s): cuando un trazo de firma cruza las letras del cargo,
        # Windows OCR puede omitir la palabra pero RapidOCR sobre la mitad inferior la lee con precisión.
        # Se usa en un conjunto aislado de cajas para no interferir con otras firmas de la misma página.
        y_start = int(img_h * 0.42)
        crop_bottom = img[y_start:img_h, 0:img_w]
        rapid_boxes, _ = _run_rapidocr(crop_bottom)
        if rapid_boxes:
            offset_boxes = [
                TextBox(
                    text=b.text,
                    x0=b.x0,
                    y0=b.y0 + y_start,
                    x1=b.x1,
                    y1=b.y1 + y_start,
                    confidence=b.confidence,
                )
                for b in rapid_boxes
            ]
            cand = _encontrar_ancla_rol(offset_boxes, page.height, etiquetas)
            if cand is not None:
                anchor = cand
                boxes_activas = offset_boxes

    if anchor is None:
        # Si no encontramos la etiqueta por OCR, recortar el 35% inferior para que Ollama o la usuaria revisen
        y0_fb = int(img_h * 0.62)
        crop_fb = img[y0_fb:img_h, 0:img_w]
        return SignatureCheckResult(
            doc_id=doc_id,
            doc_archivo=doc_archivo,
            rol=rol,
            pagina_documento=pagina_documento,
            estado="DUDOSO",
            metodo="opencv",
            etiqueta_encontrada=False,
            detalle=f"No se encontró la etiqueta '{rol}' en la zona de firmas por OCR.",
            recorte_png=_encode_png(crop_fb),
        )

    name_box = _encontrar_nombre_encima(boxes_activas, page.dpi, anchor)
    # Centro horizontal basado en el nombre (si se encontró) o en la etiqueta del rol
    cx = name_box.cx if name_box is not None else anchor.cx
    base_y = name_box.y0 if name_box is not None else anchor.y0

    half_w = int(175 * escala)
    if name_box is not None:
        half_w = max(half_w, int((name_box.width * 0.62) + 25 * escala))

    sig_x0 = max(0, int(cx - half_w))
    sig_x1 = min(img_w, int(cx + half_w))
    sig_y1 = max(0, int(base_y - (3 * escala)))
    sig_y0 = max(0, int(sig_y1 - (115 * escala)))

    # Recorte de contexto (incluye la firma + nombre + rol para mostrar en pantalla o enviar a Ollama)
    ctx_y0 = max(0, int(sig_y0 - (15 * escala)))
    ctx_y1 = min(img_h, int(anchor.y1 + (22 * escala)))
    ctx_x0 = max(0, int(sig_x0 - (20 * escala)))
    ctx_x1 = min(img_w, int(sig_x1 + (20 * escala)))
    context_crop = img[ctx_y0:ctx_y1, ctx_x0:ctx_x1]
    context_png = _encode_png(context_crop)

    # Identificar otras cajas de texto que caigan dentro de [sig_x0..sig_x1, sig_y0..sig_y1]
    # para no confundir texto impreso (ej. "Para constancia...", "BANCO") con firma.
    # OJO: si el OCR leyó la propia firma manuscrita (baja confianza o texto raro), NO la borramos!
    text_boxes_rel: list[tuple[int, int, int, int]] = []
    for box in page.boxes:
        if box.x1 < sig_x0 or box.x0 > sig_x1 or box.y1 < sig_y0 or box.y0 > sig_y1:
            continue
        # Solo enmascarar texto claramente impreso (confianza alta y palabras normales de texto/tabla)
        if page.source_type == "texto_nativo" or box.confidence >= 0.88:
            norm_txt = normalize_text(box.text)
            if len(norm_txt) >= 3 and re.search(
                r"(?:FIRMA|CONSTANCIA|EXPEDIDO|DADA|ATENTAMENTE|BANCO|CUENTA|SEDE|FACTURA|CHEQUE|VALOR|TOTAL|PAGAR|CLAUSULA|OBLIGACIONES)",
                norm_txt,
            ):
                text_boxes_rel.append(
                    (
                        int(box.x0 - sig_x0),
                        int(box.y0 - sig_y0),
                        int(box.x1 - sig_x0),
                        int(box.y1 - sig_y0),
                    )
                )

    sig_crop = img[sig_y0:sig_y1, sig_x0:sig_x1]
    pixeles, ancho = _analizar_tinta_firma(sig_crop, text_boxes_rel)

    # Escalar umbrales según DPI
    factor_area = escala * escala
    umbral_firmado_px = int(200 * factor_area)
    umbral_vacio_px = int(45 * factor_area)
    umbral_ancho = int(42 * escala)

    if pixeles >= umbral_firmado_px and ancho >= umbral_ancho:
        estado = "FIRMADO"
        detalle = f"Firma detectada sobre '{rol}' ({pixeles} px de tinta, ancho {ancho} px)."
    elif pixeles <= umbral_vacio_px:
        estado = "SIN_FIRMA"
        detalle = f"Espacio sobre '{rol}' aparece vacío ({pixeles} px)."
    else:
        estado = "DUDOSO"
        detalle = f"Tinta ambigua sobre '{rol}' ({pixeles} px, ancho {ancho} px); requiere verificación."

    return SignatureCheckResult(
        doc_id=doc_id,
        doc_archivo=doc_archivo,
        rol=rol,
        pagina_documento=pagina_documento,
        estado=estado,
        metodo="opencv",
        pixeles_tinta=pixeles,
        ancho_trazo=ancho,
        etiqueta_encontrada=True,
        detalle=detalle,
        recorte_png=context_png,
    )
