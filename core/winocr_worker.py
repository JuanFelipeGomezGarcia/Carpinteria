"""Subproceso aislado de Windows.Media.Ocr (WinRT).

Se ejecuta en un proceso Python independiente por contrato para mantener los
objetos COM de WinRT en el hilo principal del SO y evitar cualquier conflicto
con los hilos internos de Streamlit al procesar muchos contratos seguidos.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

import cv2
import numpy as np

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


def _compact_norm(text: str) -> str:
    if not text:
        return ""
    text = text.upper()
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^A-Z0-9]", "", text)


def _rotate_cw(img: np.ndarray, angle_cw: int) -> np.ndarray:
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


def _score_boxes(boxes: list[list[Any]], img_h: int) -> tuple[float, int]:
    if not boxes:
        return 0.0, 0
    header_txt = " ".join(str(b[0]) for b in boxes if ((b[2] + b[4]) / 2.0) <= img_h * 0.42)
    comp = _compact_norm(header_txt)
    hits = sum(1 for kw in SUBCADENAS_ESPANOL_CONTRATO if kw in comp)
    long_b = [b for b in boxes if len(str(b[0])) >= 4]
    horiz = (
        sum(1 for b in long_b if (b[3] - b[1]) >= (b[4] - b[2])) / len(long_b)
        if long_b
        else 1.0
    )
    score = hits * 12.0 + len(comp) * 0.04 + 19.0 + horiz * 10.0
    return score, hits


async def _recognize_png_bytes(engine: Any, png_bytes: bytes) -> list[list[Any]]:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(png_bytes)
    await writer.store_async()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    result = await engine.recognize_async(bitmap)

    out: list[list[Any]] = []
    for line in result.lines:
        for word in line.words:
            txt = str(word.text).strip()
            if not txt:
                continue
            r = word.bounding_rect
            out.append([
                txt,
                round(float(r.x), 2),
                round(float(r.y), 2),
                round(float(r.x + r.width), 2),
                round(float(r.y + r.height), 2),
                0.95,
            ])
    return out


async def _recognize_bgr(engine: Any, img_bgr: np.ndarray) -> list[list[Any]]:
    ok, buf = cv2.imencode(".png", img_bgr, [int(cv2.IMWRITE_PNG_COMPRESSION), 1])
    if not ok:
        return []
    return await _recognize_png_bytes(engine, buf.tobytes())


async def _process_one_image(
    engine: Any, img_bgr: np.ndarray, raw_png_bytes: bytes | None = None
) -> dict[str, Any]:
    h, w = img_bgr.shape[:2]

    if w > h:
        best_angle = 90
        best_score = -1.0
        for angle in (90, 270):
            rot_img = _rotate_cw(img_bgr, angle)
            rh, rw = rot_img.shape[:2]
            strip = rot_img[0 : int(rh * 0.42), 0:rw]
            scale = 800.0 / max(strip.shape[:2]) if max(strip.shape[:2]) > 800 else 1.0
            if scale < 1.0:
                strip = cv2.resize(strip, (int(strip.shape[1] * scale), int(strip.shape[0] * scale)))
            b_cand = await _recognize_bgr(engine, strip)
            sc, _ = _score_boxes(b_cand, strip.shape[0])
            if sc > best_score:
                best_score = sc
                best_angle = angle
        upright = _rotate_cw(img_bgr, best_angle)
        boxes_full = await _recognize_bgr(engine, upright)
        return {"rot": best_angle, "boxes": boxes_full}

    if raw_png_bytes is not None:
        boxes_0 = await _recognize_png_bytes(engine, raw_png_bytes)
    else:
        boxes_0 = await _recognize_bgr(engine, img_bgr)
    score_0, hits_0 = _score_boxes(boxes_0, h)
    if hits_0 >= 2:
        return {"rot": 0, "boxes": boxes_0}

    best_angle = 0
    best_score = score_0 + 6.0
    for angle in (180, 90, 270):
        rot_img = _rotate_cw(img_bgr, angle)
        rh, rw = rot_img.shape[:2]
        strip = rot_img[0 : int(rh * 0.42), 0:rw]
        scale = 800.0 / max(strip.shape[:2]) if max(strip.shape[:2]) > 800 else 1.0
        if scale < 1.0:
            strip = cv2.resize(strip, (int(strip.shape[1] * scale), int(strip.shape[0] * scale)))
        b_cand = await _recognize_bgr(engine, strip)
        sc, _ = _score_boxes(b_cand, strip.shape[0])
        if rh >= rw:
            sc += 6.0
        if sc > best_score + 8.0:
            best_score = sc
            best_angle = angle

    if best_angle == 0:
        return {"rot": 0, "boxes": boxes_0}

    upright = _rotate_cw(img_bgr, best_angle)
    boxes_full = await _recognize_bgr(engine, upright)
    return {"rot": best_angle, "boxes": boxes_full}


async def _run_batch(manifest_path: Path, output_path: Path) -> int:
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine

    engine = None
    for lang in OcrEngine.available_recognizer_languages:
        if lang.language_tag.lower().startswith("es"):
            engine = OcrEngine.try_create_from_language(Language(lang.language_tag))
            if engine is not None:
                break
    if engine is None:
        engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        return 2

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    results: dict[str, Any] = {}

    for item in manifest:
        gid = str(item["id"])
        img_path = Path(item["path"])
        raw_bytes = img_path.read_bytes()
        data = np.frombuffer(raw_bytes, dtype=np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if img is None:
            results[gid] = {"rot": 0, "boxes": []}
            continue
        png_opt = raw_bytes if img_path.suffix.lower() == ".png" else None
        results[gid] = await _process_one_image(engine, img, raw_png_bytes=png_opt)

    output_path.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    return 0


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(1)
    manifest_p = Path(sys.argv[1])
    output_p = Path(sys.argv[2])
    code = asyncio.run(_run_batch(manifest_p, output_p))
    sys.exit(code)


if __name__ == "__main__":
    main()
