"""Extracción de texto nativo, OCR nativo Windows (10x más rápido) + respaldo RapidOCR,
soporte de fotos sueltas, detección estricta de páginas 100% en blanco y corrección de rotación."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np
import pymupdf as fitz

from core.scanner import es_archivo_imagen

_THREAD_LOCAL = threading.local()
_WIN_OCR_AVAILABLE: bool | None = None
_WIN_OCR_LOCK = threading.Lock()

# Subcadenas frecuentes en contratos escolares (funcionan incluso si el OCR pega palabras sin espacios)
SUBCADENAS_ESPANOL_CONTRATO = (
    "INSTITUCION", "EDUCATIVA", "CONTRATO", "CERTIFICADO", "ESTUDIO", "PREVIO",
    "RESOLUCION", "ADJUDICACION", "DESIGNACION", "SUPERVISOR", "SUPERVISION",
    "ACTADEINICIO", "ACTADELIQUIDACION", "ACTADERECIBIDO", "INFORMEDE",
    "ORDENDEPAGO", "COMPROBANTEDEEGRESO", "DISPONIBILIDAD", "PRESUPUESTAL",
    "REGISTROPRESUPUESTAL", "PUBLICACION", "TESORERIA", "INHABILIDADES",
    "CLAUSULA", "ARTICULO", "CONSIDERANDO", "RESUELVE", "ACUERDAN",
    "DATOSDEL", "PROVEEDOR", "RUBRO", "FUENTE", "CONTRATISTA", "CONTRATANTE",
    "RECTOR", "PAGADORA", "PAGADOR", "TESORERA", "TESORERO", "EXPEDIDO",
    "MUNICIPIO", "SANTANDER", "OBLIGACIONES", "EJECUCION", "GARANTIAS",
    "LIQUIDACION", "SATISFACCION", "ORDENADOR",
)


@dataclass
class TextBox:
    """Caja de texto normalizada en coordenadas de píxeles de la imagen derecha."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    confidence: float = 1.0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)


@dataclass
class PageInfo:
    """Representación completa de una página lista para clasificación y verificación de firmas."""

    source_pdf: Path
    source_page_index: int  # 0-based dentro del PDF origen (0 si es foto)
    global_index: int
    width: int
    height: int
    dpi: int
    rotation_applied: int  # 0, 90, 180 o 270 grados en sentido horario para dejarla derecha
    source_type: str  # "texto_nativo", "escaneado_winocr", "escaneado_rapidocr"
    full_text: str
    header_text: str
    title_text: str = ""
    source_is_image: bool = False
    boxes: list[TextBox] = field(default_factory=list)
    image_bgr: np.ndarray | None = None
    ocr_avg_confidence: float = 1.0


def normalize_text(text: str) -> str:
    """Convierte a mayúsculas sin tildes y corrige confusiones comunes de OCR en español."""
    if not text:
        return ""
    text = text.upper()
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = re.sub(r"(?<=[A-Z])6(?=[A-Z])", "O", text)
    text = re.sub(r"(?<=[A-Z])0(?=[A-Z])", "O", text)
    text = re.sub(r"(?<=[A-Z])1(?=[A-Z])", "I", text)
    text = re.sub(r"(?<=[A-Z])4(?=[A-Z])", "A", text)
    text = re.sub(r"(?<=[A-Z])3(?=[A-Z])", "E", text)
    text = re.sub(r"[^\w\s°º\.\-/]", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def compact_normalize(text: str) -> str:
    """Normaliza eliminando espacios y signos (inmune a palabras pegadas por OCR)."""
    norm = normalize_text(text)
    return re.sub(r"[^A-Z0-9]", "", norm)


def _ejecutar_lote_winocr_subproceso(
    tareas_ocr: list[tuple[Path, int, int, np.ndarray, bool]],
    dpi: int,
    progress_callback: Callable[[int, int, str], None] | None,
    completadas_base: int,
    total_pages: int,
) -> dict[int, PageInfo] | None:
    """
    Ejecuta Windows.Media.Ocr en un subproceso limpio (`core.winocr_worker`) para
    mantener 100% aislados los objetos COM de WinRT y evitar crashes en Streamlit.
    Retorna None si Windows OCR no está disponible (cae en RapidOCR automáticamente).
    """
    global _WIN_OCR_AVAILABLE
    if sys.platform != "win32" or _WIN_OCR_AVAILABLE is False:
        return None

    if progress_callback:
        progress_callback(
            completadas_base,
            total_pages,
            f"Ejecutando Windows OCR en {len(tareas_ocr)} página(s) escaneada(s)...",
        )

    project_root = Path(__file__).resolve().parent.parent
    try:
        with tempfile.TemporaryDirectory(prefix="winocr_") as tmp:
            tmp_dir = Path(tmp)
            manifest: list[dict[str, Any]] = []
            for _, _, g_idx, img_bgr, _ in tareas_ocr:
                img_file = tmp_dir / f"p_{g_idx:04d}.png"
                ok, buf = cv2.imencode(".png", img_bgr, [int(cv2.IMWRITE_PNG_COMPRESSION), 1])
                if ok:
                    img_file.write_bytes(buf.tobytes())
                    manifest.append({"id": g_idx, "path": str(img_file)})

            manifest_path = tmp_dir / "manifest.json"
            out_path = tmp_dir / "results.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, "-m", "core.winocr_worker", str(manifest_path), str(out_path)],
                cwd=str(project_root),
                capture_output=True,
                text=True,
                timeout=max(120, len(tareas_ocr) * 12),
            )
            if proc.returncode != 0 or not out_path.exists():
                if proc.returncode == 2:
                    with _WIN_OCR_LOCK:
                        _WIN_OCR_AVAILABLE = False
                return None

            raw_results = json.loads(out_path.read_text(encoding="utf-8"))
    except Exception:
        return None

    with _WIN_OCR_LOCK:
        _WIN_OCR_AVAILABLE = True

    out_pages: dict[int, PageInfo] = {}
    completadas = completadas_base
    for ruta_p, p_idx, g_idx, img_bgr, is_img in tareas_ocr:
        entry = raw_results.get(str(g_idx), {"rot": 0, "boxes": []})
        rot_cw = int(entry.get("rot", 0))
        img_upright = _rotate_image_cw(img_bgr, rot_cw)
        boxes = [
            TextBox(
                text=str(b[0]),
                x0=float(b[1]),
                y0=float(b[2]),
                x1=float(b[3]),
                y1=float(b[4]),
                confidence=float(b[5]),
            )
            for b in entry.get("boxes", [])
        ]
        avg_conf = (sum(b.confidence for b in boxes) / len(boxes)) if boxes else 0.0
        h, w = img_upright.shape[:2]
        full_text, header_text, title_text = _boxes_to_text_zones(boxes, h)
        out_pages[g_idx] = PageInfo(
            source_pdf=ruta_p,
            source_page_index=p_idx,
            global_index=g_idx,
            width=w,
            height=h,
            dpi=dpi,
            rotation_applied=rot_cw,
            source_type="escaneado_winocr",
            full_text=full_text,
            header_text=header_text,
            title_text=title_text,
            source_is_image=is_img,
            boxes=boxes,
            image_bgr=img_upright,
            ocr_avg_confidence=avg_conf,
        )
        completadas += 1
        if progress_callback:
            progress_callback(
                completadas,
                total_pages,
                f"OCR completado: {ruta_p.name} (pág. {p_idx + 1}) [{completadas}/{total_pages}]",
            )

    return out_pages


def get_rapidocr_engine() -> Any:
    """Devuelve una instancia de RapidOCR por hilo (compatible con rapidocr-onnxruntime y rapidocr v2/v3+)."""
    engine = getattr(_THREAD_LOCAL, "rapid_ocr", None)
    if engine is None:
        try:
            from rapidocr_onnxruntime import RapidOCR

            engine = RapidOCR(
                use_cls=False,
                intra_op_num_threads=2,
                inter_op_num_threads=1,
                rec_batch_num=12,
            )
            _THREAD_LOCAL.rapid_ocr_v3 = False
        except ImportError:
            from rapidocr import RapidOCR

            try:
                engine = RapidOCR(params={"Global.use_cls": False})
            except TypeError:
                engine = RapidOCR()
            _THREAD_LOCAL.rapid_ocr_v3 = True
        _THREAD_LOCAL.rapid_ocr = engine
    return engine


def _run_rapidocr(img_bgr: np.ndarray) -> tuple[list[TextBox], float]:
    ocr = get_rapidocr_engine()
    raw = ocr(img_bgr)
    boxes: list[TextBox] = []
    confs: list[float] = []

    if raw is None:
        return boxes, 0.0

    # API rapidocr v2/v3+ (Python 3.13/3.14): devuelve objeto RapidOCROutput (.boxes, .txts, .scores)
    if getattr(_THREAD_LOCAL, "rapid_ocr_v3", False) or not isinstance(raw, tuple):
        raw_boxes = getattr(raw, "boxes", None)
        raw_txts = getattr(raw, "txts", None)
        raw_scores = getattr(raw, "scores", None)
        if raw_boxes is None or not raw_txts or raw_scores is None:
            return boxes, 0.0
        for poly, text, conf_val in zip(raw_boxes, raw_txts, raw_scores):
            conf = float(conf_val)
            xs = [float(pt[0]) for pt in poly]
            ys = [float(pt[1]) for pt in poly]
            boxes.append(
                TextBox(
                    text=str(text).strip(),
                    x0=min(xs),
                    y0=min(ys),
                    x1=max(xs),
                    y1=max(ys),
                    confidence=conf,
                )
            )
            confs.append(conf)
    else:
        # API rapidocr-onnxruntime v1.x (Python 3.10–3.12): devuelve (lista, elapse)
        result, _ = raw
        if not result:
            return boxes, 0.0
        for item in result:
            poly, text, conf = item[0], item[1], float(item[2])
            xs = [float(pt[0]) for pt in poly]
            ys = [float(pt[1]) for pt in poly]
            boxes.append(
                TextBox(
                    text=str(text).strip(),
                    x0=min(xs),
                    y0=min(ys),
                    x1=max(xs),
                    y1=max(ys),
                    confidence=conf,
                )
            )
            confs.append(conf)

    avg_conf = sum(confs) / len(confs) if confs else 0.0
    return boxes, avg_conf


def _run_ocr_best(
    img_bgr: np.ndarray,
    rapid_max_height: int = 1350,
    win_engine: Any | None = None,
) -> tuple[list[TextBox], float, str]:
    """Ejecuta RapidOCR como motor de respaldo universal cuando no se usa el subproceso Windows OCR."""
    _ = win_engine

    h, w = img_bgr.shape[:2]
    if h > rapid_max_height:
        scale = rapid_max_height / float(h)
        resized = cv2.resize(img_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        boxes_s, avg_conf = _run_rapidocr(resized)
        inv = 1.0 / scale
        boxes = [
            TextBox(
                text=b.text,
                x0=b.x0 * inv,
                y0=b.y0 * inv,
                x1=b.x1 * inv,
                y1=b.y1 * inv,
                confidence=b.confidence,
            )
            for b in boxes_s
        ]
        return boxes, avg_conf, "escaneado_rapidocr"

    boxes_r, avg_conf_r = _run_rapidocr(img_bgr)
    return boxes_r, avg_conf_r, "escaneado_rapidocr"


def es_pagina_100_en_blanco(img_bgr: np.ndarray) -> bool:
    """
    Detector ESTRICTO de páginas 100% en blanco (típicas de escáner a doble cara).
    Solo retorna True si la hoja está completamente vacía (sin texto, sin sellos,
    sin firmas ni tablas), ignorando únicamente el borde exterior del escáner (5%).
    """
    if img_bgr is None or img_bgr.size == 0:
        return True

    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape

    # Recortar 5% en cada borde (sombra del borde del escáner)
    my, mx = int(h * 0.05), int(w * 0.05)
    interior = gray[my : h - my, mx : w - mx]
    if interior.size == 0:
        return True

    # Si hay variación de intensidad notable -> NO está 100% en blanco
    if float(np.std(interior)) >= 8.5:
        return False

    bg_median = float(np.median(interior))
    if bg_median < 190.0:
        # Página oscura o foto -> no asumir en blanco
        return False

    thresh = int(min(190, max(120, bg_median - 35)))
    dark_mask = (interior < thresh).astype(np.uint8)
    dark_ratio = float(np.count_nonzero(dark_mask)) / float(dark_mask.size)
    if dark_ratio >= 0.0004:
        return False

    # Verificar que no exista ningún trazo/letra/sello conectado relevante (>= 25 px)
    num_labels, _, stats, _ = cv2.connectedComponentsWithStats(dark_mask, connectivity=8)
    for lbl in range(1, num_labels):
        if int(stats[lbl, cv2.CC_STAT_AREA]) >= 25:
            return False

    return True


def _render_page_bgr(page: fitz.Page, dpi: int) -> np.ndarray:
    """Renderiza una página de PyMuPDF a imagen OpenCV BGR."""
    mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
    pix = page.get_pixmap(matrix=mat, alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if pix.n == 3:
        return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    if pix.n == 4:
        return cv2.cvtColor(img, cv2.COLOR_RGBA2BGR)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


def _cargar_imagen_bgr(ruta: Path) -> np.ndarray | None:
    """Carga una foto (.jpg, .png, etc.) soportando tildes en la ruta en Windows."""
    try:
        data = np.fromfile(str(ruta), dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if img is None:
            return None
        # Normalizar fotos gigantes de cámara/celular a una escala similar a 150 DPI (~1750px alto)
        h, w = img.shape[:2]
        max_side = max(h, w)
        if max_side > 1900:
            scale = 1750.0 / float(max_side)
            img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        return img
    except Exception:
        return None


def _rotate_image_cw(img: np.ndarray, angle_cw: int) -> np.ndarray:
    angle = angle_cw % 360
    if angle == 0:
        return img
    if angle == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if angle == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    if angle == 270:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def _boxes_to_text_zones(boxes: list[TextBox], page_height: int) -> tuple[str, str, str]:
    """
    Reconstruye texto ordenado por lectura:
    - full_text: toda la página
    - header_text: 38% superior
    - title_text: 27% superior (membrete + título principal)
    """
    if not boxes:
        return "", "", ""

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

    full_lines: list[str] = []
    header_lines: list[str] = []
    title_lines: list[str] = []
    header_limit = page_height * 0.38
    title_limit = page_height * 0.27

    for line in sorted(lines, key=lambda ln: min(b.y0 for b in ln)):
        line_sorted = sorted(line, key=lambda b: b.x0)
        line_text = " ".join(b.text for b in line_sorted if b.text).strip()
        if not line_text:
            continue
        full_lines.append(line_text)
        avg_y = sum(b.cy for b in line_sorted) / len(line_sorted)
        if avg_y <= header_limit:
            header_lines.append(line_text)
        if avg_y <= title_limit:
            title_lines.append(line_text)

    return "\n".join(full_lines), "\n".join(header_lines), "\n".join(title_lines)


def _score_orientation_strip(boxes: list[TextBox], img_h: int, avg_conf: float) -> tuple[float, int]:
    if not boxes:
        return 0.0, 0

    full_text, _, _ = _boxes_to_text_zones(boxes, img_h)
    compact = compact_normalize(full_text)
    hits = sum(1 for kw in SUBCADENAS_ESPANOL_CONTRATO if kw in compact)
    long_boxes = [b for b in boxes if len(b.text) >= 4]
    horiz_ratio = (
        sum(1 for b in long_boxes if b.width >= b.height) / len(long_boxes)
        if long_boxes
        else 1.0
    )
    score = hits * 12.0 + len(compact) * 0.04 + avg_conf * 20.0 + horiz_ratio * 10.0
    return score, hits


def _detect_upright_and_ocr(
    img_bgr: np.ndarray,
    win_engine: Any | None = None,
) -> tuple[np.ndarray, int, list[TextBox], float, str]:
    """
    Detecta si la página está girada (0°, 90°, 180°, 270°) y devuelve
    (imagen_derecha, angulo_cw, boxes, avg_conf, source_type).
    """
    h, w = img_bgr.shape[:2]

    if w > h:
        candidatos = (90, 270)
    else:
        boxes_0, conf_0, engine_0 = _run_ocr_best(img_bgr, win_engine=win_engine)
        _, header_0, _ = _boxes_to_text_zones(boxes_0, h)
        compact_h0 = compact_normalize(header_0)
        hits_h0 = sum(1 for kw in SUBCADENAS_ESPANOL_CONTRATO if kw in compact_h0)
        if hits_h0 >= 2 and conf_0 >= 0.72:
            return img_bgr, 0, boxes_0, conf_0, engine_0

        best_angle = 0
        best_score, _ = _score_orientation_strip(
            [b for b in boxes_0 if b.cy <= h * 0.42], int(h * 0.42), conf_0
        )
        best_score += 6.0

        for angle in (180, 90, 270):
            rot_img = _rotate_image_cw(img_bgr, angle)
            rh, rw = rot_img.shape[:2]
            strip = rot_img[0 : int(rh * 0.42), 0:rw]
            scale = 800.0 / max(strip.shape[:2]) if max(strip.shape[:2]) > 800 else 1.0
            if scale < 1.0:
                strip = cv2.resize(
                    strip, (int(strip.shape[1] * scale), int(strip.shape[0] * scale))
                )
            b_cand, c_cand, _ = _run_ocr_best(strip, win_engine=win_engine)
            sc, _ = _score_orientation_strip(b_cand, strip.shape[0], c_cand)
            if rh >= rw:
                sc += 6.0
            if sc > best_score + 8.0:
                best_score = sc
                best_angle = angle

        if best_angle == 0:
            return img_bgr, 0, boxes_0, conf_0, engine_0

        upright = _rotate_image_cw(img_bgr, best_angle)
        boxes_full, conf_full, engine_full = _run_ocr_best(upright, win_engine=win_engine)
        return upright, best_angle, boxes_full, conf_full, engine_full

    best_angle = 90
    best_score = -1.0

    for angle in candidatos:
        rot_img = _rotate_image_cw(img_bgr, angle)
        rh, rw = rot_img.shape[:2]
        strip = rot_img[0 : int(rh * 0.42), 0:rw]
        scale = 800.0 / max(strip.shape[:2]) if max(strip.shape[:2]) > 800 else 1.0
        if scale < 1.0:
            strip = cv2.resize(
                strip, (int(strip.shape[1] * scale), int(strip.shape[0] * scale))
            )
        b_cand, c_cand, _ = _run_ocr_best(strip, win_engine=win_engine)
        sc, _ = _score_orientation_strip(b_cand, strip.shape[0], c_cand)
        if sc > best_score:
            best_score = sc
            best_angle = angle

    upright = _rotate_image_cw(img_bgr, best_angle)
    boxes_full, conf_full, engine_full = _run_ocr_best(upright, win_engine=win_engine)
    return upright, best_angle, boxes_full, conf_full, engine_full


def _extract_native_boxes(page: fitz.Page, dpi: int) -> list[TextBox]:
    scale = dpi / 72.0
    words = page.get_text("words")
    boxes: list[TextBox] = []
    for w in words:
        txt = str(w[4]).strip()
        if not txt:
            continue
        boxes.append(
            TextBox(
                text=txt,
                x0=float(w[0]) * scale,
                y0=float(w[1]) * scale,
                x1=float(w[2]) * scale,
                y1=float(w[3]) * scale,
                confidence=1.0,
            )
        )
    return boxes


def _native_text_orientation_check(page: fitz.Page) -> int:
    info = page.get_text("dict")
    counts = {0: 0, 90: 0, 180: 0, 270: 0}
    for block in info.get("blocks", []):
        for line in block.get("lines", []):
            dx, dy = line.get("dir", (1.0, 0.0))
            n_chars = sum(len(s.get("text", "").strip()) for s in line.get("spans", []))
            if n_chars == 0:
                continue
            if abs(dx) >= abs(dy):
                angle = 0 if dx >= 0 else 180
            else:
                angle = 90 if dy < 0 else 270
            counts[angle] += n_chars

    total = sum(counts.values())
    if total == 0:
        return 0
    best = max(counts, key=lambda a: counts[a])
    return best if counts[best] >= total * 0.6 else 0


def _procesar_pagina_escaneada(
    source_path: Path,
    source_page_index: int,
    global_idx: int,
    dpi: int,
    img_bgr: np.ndarray,
    is_image: bool,
    win_engine: Any | None = None,
) -> PageInfo:
    """Procesa una página escaneada o foto suelta (rotación + OCR)."""
    img_upright, rot_cw, boxes, avg_conf, engine_label = _detect_upright_and_ocr(
        img_bgr, win_engine=win_engine
    )
    h, w = img_upright.shape[:2]
    full_text, header_text, title_text = _boxes_to_text_zones(boxes, h)
    return PageInfo(
        source_pdf=source_path,
        source_page_index=source_page_index,
        global_index=global_idx,
        width=w,
        height=h,
        dpi=dpi,
        rotation_applied=rot_cw,
        source_type=engine_label,
        full_text=full_text,
        header_text=header_text,
        title_text=title_text,
        source_is_image=is_image,
        boxes=boxes,
        image_bgr=img_upright,
        ocr_avg_confidence=avg_conf,
    )


def extract_pages_from_files(
    input_paths: list[Path],
    dpi: int = 150,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> tuple[list[PageInfo], int]:
    """
    Abre todos los PDFs y fotos (.jpg/.png/etc.) de entrada:
    - Descarta páginas estrictamente 100% en blanco (típicas de escáner doble cara).
    - Lee texto nativo instantáneamente.
    - Procesa páginas escaneadas y fotos con Windows OCR nativo en español (o RapidOCR de respaldo)
      en paralelo, corrigiendo rotaciones automáticamente.

    Retorna (lista_de_PageInfo, cantidad_paginas_en_blanco_omitidas).
    """
    resultados: dict[int, PageInfo] = {}
    tareas_ocr: list[tuple[Path, int, int, np.ndarray, bool]] = []
    paginas_en_blanco = 0
    global_idx = 0

    for ruta in input_paths:
        if es_archivo_imagen(ruta):
            img_bgr = _cargar_imagen_bgr(ruta)
            if img_bgr is None:
                continue
            if es_pagina_100_en_blanco(img_bgr):
                paginas_en_blanco += 1
                continue
            tareas_ocr.append((ruta, 0, global_idx, img_bgr, True))
            global_idx += 1
            continue

        with fitz.open(ruta) as doc:
            for page_idx in range(len(doc)):
                page = doc[page_idx]
                raw_text = (page.get_text("text") or "").strip()
                alnum_len = len(re.findall(r"[A-Za-z0-9]", raw_text))
                img_bgr = _render_page_bgr(page, dpi=dpi)

                if alnum_len == 0 and es_pagina_100_en_blanco(img_bgr):
                    paginas_en_blanco += 1
                    continue

                if alnum_len >= 80:
                    rot_cw = _native_text_orientation_check(page)
                    if rot_cw != 0:
                        orig_rot = page.rotation
                        page.set_rotation((orig_rot + rot_cw) % 360)
                        img_bgr = _render_page_bgr(page, dpi=dpi)
                        boxes = _extract_native_boxes(page, dpi=dpi)
                        page.set_rotation(orig_rot)
                    else:
                        boxes = _extract_native_boxes(page, dpi=dpi)

                    h, w = img_bgr.shape[:2]
                    full_text, header_text, title_text = _boxes_to_text_zones(boxes, h)
                    resultados[global_idx] = PageInfo(
                        source_pdf=ruta,
                        source_page_index=page_idx,
                        global_index=global_idx,
                        width=w,
                        height=h,
                        dpi=dpi,
                        rotation_applied=rot_cw,
                        source_type="texto_nativo",
                        full_text=full_text,
                        header_text=header_text,
                        title_text=title_text,
                        source_is_image=False,
                        boxes=boxes,
                        image_bgr=img_bgr,
                        ocr_avg_confidence=1.0,
                    )
                else:
                    tareas_ocr.append((ruta, page_idx, global_idx, img_bgr, False))

                global_idx += 1

    total_pages = global_idx
    completadas = len(resultados)
    if progress_callback and completadas > 0:
        progress_callback(completadas, total_pages, f"Texto nativo leído en {completadas} pág.")

    if tareas_ocr:
        # 1. Intentar Windows OCR en un subproceso aislado (100% seguro con Streamlit y ultra rápido)
        win_resultados = _ejecutar_lote_winocr_subproceso(
            tareas_ocr=tareas_ocr,
            dpi=dpi,
            progress_callback=progress_callback,
            completadas_base=completadas,
            total_pages=total_pages,
        )
        if win_resultados is not None:
            resultados.update(win_resultados)
        else:
            # 2. Respaldo RapidOCR (ONNX C++ 100% seguro en multihilo)
            cpus = os.cpu_count() or 4
            max_workers = max(2, min(4, cpus // 2, len(tareas_ocr)))
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(
                        _procesar_pagina_escaneada, ruta_p, p_idx, g_idx, dpi, img, is_img, None
                    ): (ruta_p.name, p_idx + 1)
                    for ruta_p, p_idx, g_idx, img, is_img in tareas_ocr
                }
                for future in as_completed(futures):
                    nombre_arch, pag_num = futures[future]
                    page_info = future.result()
                    resultados[page_info.global_index] = page_info
                    completadas += 1
                    if progress_callback:
                        progress_callback(
                            completadas,
                            total_pages,
                            f"OCR completado: {nombre_arch} (pág. {pag_num}) [{completadas}/{total_pages}]",
                        )

    return [resultados[i] for i in range(total_pages)], paginas_en_blanco


# Alias de compatibilidad
def extract_pages_from_pdfs(
    pdf_paths: list[Path],
    dpi: int = 150,
    progress_callback: Callable[[int, int, str], None] | None = None,
) -> list[PageInfo]:
    pages, _ = extract_pages_from_files(pdf_paths, dpi=dpi, progress_callback=progress_callback)
    return pages
