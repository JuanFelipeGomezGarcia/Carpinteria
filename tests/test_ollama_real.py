"""Pruebas reales de integración con Ollama local (qwen2.5vl:3b) sobre casos dudosos."""

from __future__ import annotations

import shutil
import sys
import time
from pathlib import Path

import cv2
import pymupdf as fitz

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.classifier import ClassificationResult
from core.config_manager import load_catalog, load_config
from core.ollama_fallback import (
    clasificar_pagina_con_ollama,
    verificar_conexion_ollama,
    verificar_firma_con_ollama,
)
from core.pdf_processor import extract_pages_from_files
from core.signature_checker import verificar_firma_en_pagina

MUESTRA = ROOT / "muestra" / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
TMP = ROOT / "_pruebas_tmp_ollama"


def run() -> None:
    cfg = load_config()
    cat = load_catalog()
    url = cfg.get("ollama_url", "http://localhost:11434")
    modelo = cfg.get("ollama_modelo", "gemma3:4b")
    timeout = int(cfg.get("ollama_timeout_segundos", 180))

    print(f"=== 1. VERIFICANDO CONEXION OLLAMA ({url} · {modelo}) ===")
    ok, msg, modelos = verificar_conexion_ollama(url, modelo)
    print(f"ok={ok} | msg={msg} | modelos={modelos}")
    assert ok, f"Ollama no está listo: {msg}"

    # 2. Clasificación visual con Ollama (CDP vs CDT vs Egreso)
    print("\n=== 2. CLASIFICACION VISUAL CON OLLAMA ===")
    pruebas_clasif = [
        ("1 CDP.pdf", "cdp"),
        ("CDT.pdf", "otros_documentos"),
        ("11 Egreso.pdf", "egreso"),
    ]
    for nombre_pdf, esperado in pruebas_clasif:
        pages, _ = extract_pages_from_files([MUESTRA / nombre_pdf])
        page = pages[0]
        dummy_dudoso = ClassificationResult(
            doc_id="otros_documentos",
            doc_numero=None,
            doc_nombre="Dudoso",
            nombre_archivo="Otros documentos.pdf",
            confianza=0.35,
            dudosa=True,
        )
        t0 = time.time()
        res = clasificar_pagina_con_ollama(page, dummy_dudoso, cat, url, modelo, timeout=timeout)
        dt = time.time() - t0
        print(f"  {nombre_pdf:<18} -> doc_id={res.doc_id:<18} (esperado={esperado}) [{dt:.2f}s] | {res.razon}")
        assert res.doc_id == esperado, f"Ollama clasificó mal {nombre_pdf}: obtuvo {res.doc_id}, esperaba {esperado}"
        assert res.metodo == "ollama_vision"

    # 3. Verificación de firmas con Ollama (FIRMADO vs SIN_FIRMA)
    print("\n=== 3. VERIFICACION DE FIRMAS CON OLLAMA ===")
    # 3A: Firma real presente (1 CDP.pdf - PAGADORA)
    pages_cdp, _ = extract_pages_from_files([MUESTRA / "1 CDP.pdf"])
    sig_cdp = verificar_firma_en_pagina(
        pages_cdp[0],
        doc_id="cdp",
        doc_archivo="1 CDP.pdf",
        firma_spec={"rol": "PAGADORA", "etiquetas": ["PAGADORA", "PAGADOR"]},
        pagina_documento=1,
    )
    t0 = time.time()
    res_firmado = verificar_firma_con_ollama(sig_cdp, url, modelo, timeout=timeout)
    print(f"  1 CDP.pdf (con firma)      -> {res_firmado.estado} [{time.time() - t0:.2f}s] | {res_firmado.detalle}")
    assert res_firmado.estado == "FIRMADO", f"Debió ver FIRMADO, obtuvo: {res_firmado}"

    # 3B: Firma borrada (10 Orden de pago.pdf - RECTOR sin firma)
    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir(parents=True, exist_ok=True)
    sin_firma_pdf = TMP / "orden_sin_firma.pdf"
    with fitz.open(MUESTRA / "10 Orden de pago.pdf") as doc:
        pg = doc[0]
        r = pg.rect
        pg.draw_rect(
            fitz.Rect(r.width * 0.25, r.height * 0.60, r.width * 0.70, r.height * 0.70),
            color=(1, 1, 1),
            fill=(1, 1, 1),
        )
        doc.save(sin_firma_pdf)

    pages_ord, _ = extract_pages_from_files([sin_firma_pdf])
    sig_ord = verificar_firma_en_pagina(
        pages_ord[0],
        doc_id="orden_pago",
        doc_archivo="10 Orden de pago.pdf",
        firma_spec={"rol": "RECTOR", "etiquetas": ["RECTOR", "RECTORA"]},
        pagina_documento=1,
    )
    t0 = time.time()
    res_vacio = verificar_firma_con_ollama(sig_ord, url, modelo, timeout=timeout)
    print(f"  10 Orden pago (SIN firma)  -> {res_vacio.estado} [{time.time() - t0:.2f}s] | {res_vacio.detalle}")
    assert res_vacio.estado == "SIN_FIRMA", f"Debió ver SIN_FIRMA, obtuvo: {res_vacio}"

    print("\n>>> TODAS LAS PRUEBAS REALES CON OLLAMA PASADAS AL 100% <<<")


if __name__ == "__main__":
    try:
        run()
    finally:
        if TMP.exists():
            shutil.rmtree(TMP, ignore_errors=True)
