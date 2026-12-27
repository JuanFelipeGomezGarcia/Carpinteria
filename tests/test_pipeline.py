"""Pruebas automatizadas del motor contra copias temporales de la carpeta muestra."""

from __future__ import annotations

import random
import shutil
import sys
import time
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config_manager import load_catalog, load_config
from core.pipeline import organizar_contrato

MUESTRA_CONTRATO = ROOT / "muestra" / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
TMP_DIR = ROOT / "_pruebas_tmp"


def _preparar_dir(nombre: str) -> Path:
    destino = TMP_DIR / nombre
    if destino.exists():
        shutil.rmtree(destino)
    destino.mkdir(parents=True, exist_ok=True)
    return destino


def test_a_muestra_completa() -> None:
    print("\n================ TEST A: MUESTRA COMPLETA TAL CUAL ================")
    destino = _preparar_dir("test_a_completa")
    for pdf in MUESTRA_CONTRATO.glob("*.pdf"):
        shutil.copy2(pdf, destino / pdf.name)

    cfg = load_config()
    cfg["ollama_habilitado"] = False  # Probar primero el rendimiento 100% OCR + OpenCV
    cat = load_catalog()

    t0 = time.time()
    report = organizar_contrato(destino, cfg, cat)
    dt = time.time() - t0

    print(f"Tiempo total: {dt:.2f}s | Páginas: {report.total_paginas_entrada} | Rotadas: {report.paginas_rotadas_total}")
    print(f"Otros documentos: {report.otros_documentos_archivo} ({report.otros_documentos_paginas} págs)")

    for d in report.documentos_auditoria:
        firmas_str = ", ".join(
            f"{f.rol}={f.estado}({f.pixeles_tinta}px,w={f.ancho_trazo})" for f in d.firmas
        )
        print(
            f"  [{d.numero:02d}] {'OK' if not d.tiene_problemas else 'REV'} "
            f"{d.nombre_archivo:<38} págs={d.paginas_encontradas} "
            f"rot={d.paginas_rotadas} | firmas: {firmas_str}"
        )
        if d.alerta_paginas:
            print(f"       -> ALERTA PAGINAS: {d.alerta_paginas}")
        if d.secciones_faltantes:
            print(f"       -> SECCIONES FALTANTES: {d.secciones_faltantes}")

    assert len(report.documentos_faltantes) == 0, f"Faltaron docs: {[d.nombre_archivo for d in report.documentos_faltantes]}"
    assert report.otros_documentos_paginas == 2, f"Otros docs esperados=2, obtenidos={report.otros_documentos_paginas}"
    assert len(report.documentos_con_alerta_paginas) == 0, (
        f"Alertas de páginas inesperadas: {[(d.nombre_archivo, d.alerta_paginas, d.secciones_faltantes) for d in report.documentos_con_alerta_paginas]}"
    )
    assert len(report.alertas_firmas) == 0, (
        f"Alertas de firmas inesperadas: {[(f.doc_archivo, f.rol, f.estado, f.detalle) for f in report.alertas_firmas]}"
    )
    print(">>> TEST A PASADO AL 100% <<<")


def test_b_caos_mezclado_rotado_faltantes() -> None:
    print("\n======== TEST B: 1 SOLO PDF MEZCLADO + ROTADO + FALTANTES + SIN FIRMA ========")
    destino = _preparar_dir("test_b_caos")

    # Reunir páginas de todos los PDFs EXCEPTO:
    # - 1 CDP.pdf (simular documento faltante)
    # - página 3 (índice 2) de 4 Contrato.pdf (simular página faltante con Cláusulas 6..9)
    # Además borrar la firma de 10 Orden de pago.pdf (simular firma faltante)
    paginas_fuente: list[tuple[Path, int, int, bool]] = []
    # (ruta, page_idx, rotacion_extra, borrar_firma)
    rng = random.Random(42)
    rotaciones_inyectadas = 0

    for pdf in sorted(MUESTRA_CONTRATO.glob("*.pdf")):
        if pdf.name == "1 CDP.pdf":
            continue
        with fitz.open(pdf) as doc:
            for p_idx in range(len(doc)):
                if pdf.name == "4 Contrato.pdf" and p_idx == 2:
                    continue  # Omitir página 3 del contrato
                borrar_firma = pdf.name == "10 Orden de pago.pdf"
                # Inyectar rotaciones a 6 páginas variadas
                rot = 0
                if rotaciones_inyectadas < 6 and not borrar_firma and rng.random() < 0.35:
                    rot = rng.choice([90, 180, 270])
                    rotaciones_inyectadas += 1
                paginas_fuente.append((pdf, p_idx, rot, borrar_firma))

    rng.shuffle(paginas_fuente)

    mezclado = fitz.open()
    for pdf_path, p_idx, rot, borrar_firma in paginas_fuente:
        with fitz.open(pdf_path) as src:
            mezclado.insert_pdf(src, from_page=p_idx, to_page=p_idx)
            pg = mezclado[-1]
            if borrar_firma:
                # Tapar la firma del rector en Orden de pago con un rectángulo blanco
                rect = pg.rect
                pg.draw_rect(
                    fitz.Rect(rect.width * 0.25, rect.height * 0.60, rect.width * 0.70, rect.height * 0.70),
                    color=(1, 1, 1),
                    fill=(1, 1, 1),
                )
            if rot != 0:
                # Simular escaneo físico volteado rasterizando la página girada
                mat = fitz.Matrix(150 / 72.0, 150 / 72.0).prerotate(rot)
                pix = pg.get_pixmap(matrix=mat, alpha=False)
                mezclado.delete_page(-1)
                nueva = mezclado.new_page(width=pix.width * 72 / 150, height=pix.height * 72 / 150)
                nueva.insert_image(nueva.rect, stream=pix.tobytes("jpeg"))

    mezclado_path = destino / "todo_enviado_por_whatsapp.pdf"
    mezclado.save(mezclado_path)
    mezclado.close()
    print(f"PDF mezclado creado: {len(paginas_fuente)} págs, {rotaciones_inyectadas} giradas físicamente.")

    cfg = load_config()
    cfg["ollama_habilitado"] = False
    cat = load_catalog()

    t0 = time.time()
    report = organizar_contrato(destino, cfg, cat)
    dt = time.time() - t0
    print(f"Tiempo total Test B: {dt:.2f}s | Enderezadas detectadas: {report.paginas_rotadas_total}")

    faltantes = [d.nombre_archivo for d in report.documentos_faltantes]
    alertas_p = [(d.nombre_archivo, d.secciones_faltantes) for d in report.documentos_con_alerta_paginas]
    alertas_f = [(f.doc_archivo, f.rol, f.estado) for f in report.alertas_firmas]

    print("  Documentos faltantes detectados:", faltantes)
    print("  Alertas páginas detectadas:", alertas_p)
    print("  Alertas firmas detectadas:", alertas_f)
    print(f"  Otros documentos: {report.otros_documentos_paginas} págs")

    assert "1 CDP.pdf" in faltantes, f"Debió detectar faltante 1 CDP.pdf, obtuvo: {faltantes}"
    assert len(faltantes) == 1, f"Solo debía faltar 1 CDP.pdf, obtuvo: {faltantes}"
    assert any(a[0] == "4 Contrato.pdf" for a in alertas_p), f"Debió detectar página faltante en 4 Contrato.pdf: {alertas_p}"
    # Como faltó #1 CDP, en la carpeta Orden de pago quedó numerado como '9 Orden de pago.pdf'
    assert any(a[0] == "9 Orden de pago.pdf" and a[2] == "SIN_FIRMA" for a in alertas_f), (
        f"Debió detectar SIN_FIRMA en 9 Orden de pago.pdf (corrido por falta de CDP): {alertas_f}"
    )
    assert report.otros_documentos_paginas == 2, f"Otros docs esperados=2, obtenidos={report.otros_documentos_paginas}"
    assert report.paginas_rotadas_total == rotaciones_inyectadas, (
        f"Debió enderezar {rotaciones_inyectadas} páginas, enderezó {report.paginas_rotadas_total}"
    )
    print(">>> TEST B PASADO AL 100% <<<")


if __name__ == "__main__":
    if not MUESTRA_CONTRATO.exists():
        print(f"No existe carpeta de muestra en {MUESTRA_CONTRATO}")
        sys.exit(1)
    try:
        test_a_muestra_completa()
        test_b_caos_mezclado_rotado_faltantes()
    finally:
        if TMP_DIR.exists():
            shutil.rmtree(TMP_DIR, ignore_errors=True)
