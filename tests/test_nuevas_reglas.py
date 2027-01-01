"""Pruebas de nuevas reglas: múltiples egresos (#9, #10, #11), validación colegio/vigencia y checklist."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config_manager import load_catalog, load_config
from core.pipeline import organizar_contrato

MUESTRA_CONTRATO = ROOT / "muestra" / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
TMP_DIR = ROOT / "_pruebas_tmp_reglas"


def _crear_copia_segundo_pago(
    src_pdf: Path,
    dst_pdf: Path,
    nuevo_num_texto: str,
    nuevo_valor_texto: str,
    borrar_firma: bool = False,
) -> None:
    """Genera una copia realista de un segundo pago (con distinto N° y fecha/valor)."""
    with fitz.open(src_pdf) as doc:
        pg = doc[0]
        r = pg.rect
        # Si es texto nativo (#9 o #10), redactar realmente "015" y escribir "016"
        insts = pg.search_for("015")
        if insts:
            for rect_015 in insts:
                pg.add_redact_annot(rect_015, text=nuevo_num_texto, fill=(1, 1, 1), fontsize=10)
            pg.apply_redactions()
        else:
            # Escaneado (#11 Egreso): cubrir "015" en el título y escribir "016", luego rasterizar como escaneo real
            pg.draw_rect(
                fitz.Rect(r.width * 0.54, r.height * 0.155, r.width * 0.65, r.height * 0.185),
                color=(1, 1, 1),
                fill=(1, 1, 1),
            )
            pg.insert_text(
                fitz.Point(r.width * 0.555, r.height * 0.176),
                nuevo_num_texto,
                fontsize=11,
                color=(0, 0, 0),
            )
            pix = pg.get_pixmap(matrix=fitz.Matrix(150 / 72.0, 150 / 72.0), alpha=False)
            out = fitz.open()
            npag = out.new_page(width=r.width, height=r.height)
            npag.insert_image(npag.rect, stream=pix.tobytes("jpeg"))
            out.save(dst_pdf)
            out.close()
            return

        if borrar_firma:
            # Tapar la firma del rector en Orden de pago 2
            pg.draw_rect(
                fitz.Rect(r.width * 0.25, r.height * 0.60, r.width * 0.70, r.height * 0.70),
                color=(1, 1, 1),
                fill=(1, 1, 1),
            )

        doc.save(dst_pdf)


def run_tests() -> None:
    if TMP_DIR.exists():
        shutil.rmtree(TMP_DIR)

    # =========================================================================
    # TEST 1: Múltiples egresos (#9 x2, #10 x2 con 2da sin firma, #11 x2)
    #         + #12 y #13 conservando numeración + Colegio/Vigencia CORRECTOS
    # =========================================================================
    print("\n=== TEST 1: MULTIPLES EGRESOS + COLEGIO/VIGENCIA CORRECTOS ===")
    dir1 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
    dir1.mkdir(parents=True, exist_ok=True)

    # Copiar #9, #10, #11, #13 (y 1ra+última o todas de #12)
    cert_pub = (
        "13 Certificacion publicacion.pdf"
        if (MUESTRA_CONTRATO / "13 Certificacion publicacion.pdf").exists()
        else "13 Certificación publicación.pdf"
    )
    for nombre in (
        "9 Acta de recibido a satisfaccion.pdf",
        "10 Orden de pago.pdf",
        "11 Egreso.pdf",
        cert_pub,
    ):
        shutil.copy2(MUESTRA_CONTRATO / nombre, dir1 / f"raw_{nombre}")

    # Crear segundo juego de pago (N° 016) - Orden de pago 2 SIN FIRMA
    _crear_copia_segundo_pago(
        MUESTRA_CONTRATO / "9 Acta de recibido a satisfaccion.pdf",
        dir1 / "raw_recibido_pago2.pdf",
        nuevo_num_texto="016",
        nuevo_valor_texto="$ 4.000.000,00",
        borrar_firma=False,
    )
    _crear_copia_segundo_pago(
        MUESTRA_CONTRATO / "10 Orden de pago.pdf",
        dir1 / "raw_orden_pago2.pdf",
        nuevo_num_texto="016",
        nuevo_valor_texto="$ 4.000.000,00",
        borrar_firma=True,
    )
    _crear_copia_segundo_pago(
        MUESTRA_CONTRATO / "11 Egreso.pdf",
        dir1 / "raw_egreso_pago2.pdf",
        nuevo_num_texto="016",
        nuevo_valor_texto="$ 4.000.000,00",
        borrar_firma=False,
    )

    cfg = load_config()
    cfg["ollama_habilitado"] = False
    cat = load_catalog()

    rep1 = organizar_contrato(
        dir1,
        cfg,
        cat,
        colegio_esperado="IE San Francisco",
        vigencia_esperada="2026",
    )

    generados = sorted(p.name for p in dir1.glob("*.pdf"))
    print("Archivos generados:", generados)
    print("Contexto:", rep1.validacion_contexto)
    print("Advertencias generales:", rep1.advertencias_generales)

    for d in rep1.documentos_auditoria:
        if d.numero >= 9:
            print(
                f"  [{'OK' if d.cumple_todo else 'NO'}] #{d.numero:02d} "
                f"archivos={d.archivos_generados} | {d.resumen_estado_corto}"
            )

    assert "1 Acta de recibido a satisfaccion 1.pdf" in generados
    assert "1 Acta de recibido a satisfaccion 2.pdf" in generados
    assert "2 Orden de pago 1.pdf" in generados
    assert "2 Orden de pago 2.pdf" in generados  # Ordenado incluso sin firma, con numeración consecutiva en carpeta!
    assert "3 Egreso 1.pdf" in generados
    assert "3 Egreso 2.pdf" in generados
    assert "4 Certificacion publicacion.pdf" in generados  # Sin tildes y numeración corrida ocupando faltantes!
    assert not (dir1 / "resumen_revision.html").exists(), "No debe guardar resumen_revision.html en la carpeta del contrato!"
    assert not (dir1 / "resumen_revision.json").exists(), "No debe guardar resumen_revision.json en la carpeta del contrato!"

    assert rep1.validacion_contexto.colegio_coincide is True
    assert rep1.validacion_contexto.vigencia_coincide is True
    assert rep1.validacion_contexto.warning_colegio is None
    assert rep1.validacion_contexto.warning_vigencia is None

    by_id = {d.doc_id: d for d in rep1.documentos_auditoria}
    assert len(rep1.documentos_obligatorios) == 13  # En resumen siguen apareciendo todos los 13!
    assert len(rep1.documentos_faltantes) == 9
    assert by_id["acta_recibido"].cumple_todo is True
    assert by_id["orden_pago"].cumple_todo is False  # Por falta de firma en Orden de pago 2
    assert any(f.doc_archivo == "2 Orden de pago 2.pdf" and f.estado == "SIN_FIRMA" for f in by_id["orden_pago"].firmas)
    assert by_id["egreso"].cumple_todo is True
    assert by_id["certificacion_publicacion"].cumple_todo is True
    print(">>> TEST 1 PASADO AL 100% <<<")

    # =========================================================================
    # TEST 2: Colegio y Vigencia EQUIVOCADOS (warning, pero igual organiza)
    #         + Desbalance entre #9 (x1) y #10/#11 (x2)
    # =========================================================================
    print("\n=== TEST 2: WARNING COLEGIO/VIGENCIA + DESBALANCE DE EGRESOS ===")
    dir2 = TMP_DIR / "IE Santa Teresita" / "2025" / "Contratos" / "Contrato 99"
    dir2.mkdir(parents=True, exist_ok=True)

    shutil.copy2(MUESTRA_CONTRATO / "1 CDP.pdf", dir2 / "cdp.pdf")
    shutil.copy2(MUESTRA_CONTRATO / "9 Acta de recibido a satisfaccion.pdf", dir2 / "rec1.pdf")
    shutil.copy2(MUESTRA_CONTRATO / "10 Orden de pago.pdf", dir2 / "ord1.pdf")
    _crear_copia_segundo_pago(
        MUESTRA_CONTRATO / "10 Orden de pago.pdf",
        dir2 / "ord2.pdf",
        nuevo_num_texto="016",
        nuevo_valor_texto="$ 4.000.000,00",
        borrar_firma=False,
    )

    rep2 = organizar_contrato(
        dir2,
        cfg,
        cat,
        colegio_esperado="IE Santa Teresita",
        vigencia_esperada="2025",
    )

    generados2 = sorted(p.name for p in dir2.glob("*.pdf"))
    print("Archivos generados Test 2:", generados2)
    print("Warning colegio:", rep2.validacion_contexto.warning_colegio)
    print("Warning vigencia:", rep2.validacion_contexto.warning_vigencia)
    print("Advertencias generales:", rep2.advertencias_generales)

    assert rep2.validacion_contexto.colegio_coincide is False
    assert rep2.validacion_contexto.warning_colegio is not None
    assert rep2.validacion_contexto.vigencia_coincide is False
    assert rep2.validacion_contexto.warning_vigencia is not None
    assert rep2.validacion_contexto.contrato_coincide is False
    assert rep2.validacion_contexto.warning_contrato is not None
    assert any("Cantidad desigual" in a for a in rep2.advertencias_generales)
    # A pesar de los warnings, igual organizó los archivos con numeración consecutiva!
    assert "1 CDP.pdf" in generados2
    assert "2 Acta de recibido a satisfaccion.pdf" in generados2
    assert "3 Orden de pago 1.pdf" in generados2
    assert "3 Orden de pago 2.pdf" in generados2
    print(">>> TEST 2 PASADO AL 100% <<<")

    # =========================================================================
    # TEST 3: Página 100% en blanco + Foto JPG girada 90° de WhatsApp -> PDF
    #         + Carpeta con nombre "Vigencia 2026"
    # =========================================================================
    print("\n=== TEST 3: PAGINA 100% EN BLANCO + FOTO JPG GIRADA + VIGENCIA 2026 ===")
    dir3 = TMP_DIR / "IE San Francisco" / "Vigencia 2026" / "Contratos" / "Contrato 14"
    dir3.mkdir(parents=True, exist_ok=True)

    # Crear un PDF con 1 CDP + 1 página 100% en blanco pegada al final
    with fitz.open(MUESTRA_CONTRATO / "1 CDP.pdf") as src:
        out = fitz.open()
        out.insert_pdf(src)
        out.new_page(width=595, height=842)  # Página 100% en blanco
        out.save(dir3 / "cdp_con_blanco.pdf")
        out.close()

    # Exportar 7 Acta inicio.pdf como foto JPG rotada 90° (simulando foto de WhatsApp)
    with fitz.open(MUESTRA_CONTRATO / "7 Acta inicio.pdf") as src:
        mat = fitz.Matrix(150 / 72.0, 150 / 72.0).prerotate(90)
        pix = src[0].get_pixmap(matrix=mat, alpha=False)
        (dir3 / "foto_whatsapp_acta_inicio.jpg").write_bytes(pix.tobytes("jpeg"))

    rep3 = organizar_contrato(
        dir3,
        cfg,
        cat,
        colegio_esperado="IE San Francisco",
        vigencia_esperada="Vigencia 2026",
        contrato_esperado="Contrato 14",
    )
    generados3 = sorted(p.name for p in dir3.glob("*.pdf"))
    fotos_restantes = list(dir3.glob("*.jpg"))
    print("Archivos PDF generados Test 3:", generados3, "| Fotos sueltas restantes:", fotos_restantes)
    print(
        f"En blanco omitidas={rep3.paginas_en_blanco_omitidas} | "
        f"Fotos convertidas={rep3.fotos_convertidas} | Rotadas={rep3.paginas_rotadas_total}"
    )
    print("Contexto Test 3:", rep3.validacion_contexto)

    assert rep3.paginas_en_blanco_omitidas == 1
    assert rep3.fotos_convertidas == 1
    assert rep3.paginas_rotadas_total == 1
    assert "1 CDP.pdf" in generados3
    assert "2 Acta inicio.pdf" in generados3
    assert not any("Otros documentos" in g for g in generados3)  # La hoja en blanco NO cayó a Otros documentos!
    assert len(fotos_restantes) == 0  # La foto suelta quedó respaldada en _originales y convertida a PDF
    assert rep3.validacion_contexto.colegio_coincide is True
    assert rep3.validacion_contexto.vigencia_coincide is True
    assert rep3.validacion_contexto.contrato_coincide is True
    by_id3 = {d.doc_id: d for d in rep3.documentos_auditoria}
    assert by_id3["cdp"].cumple_todo is True
    assert by_id3["acta_inicio"].cumple_todo is True
    print(">>> TEST 3 PASADO AL 100% <<<")

    # =========================================================================
    # TEST 4: PDF protegido con contraseña -> aborta con alerta sin tocar carpeta
    # =========================================================================
    print("\n=== TEST 4: PDF CON CONTRASENA (ALERTA Y NO TOCA CARPETA) ===")
    dir4 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14_pass"
    dir4.mkdir(parents=True, exist_ok=True)
    with fitz.open(MUESTRA_CONTRATO / "1 CDP.pdf") as src:
        src.save(
            dir4 / "protegido.pdf",
            encryption=fitz.PDF_ENCRYPT_AES_256,
            user_pw="secreto123",
            owner_pw="dueno123",
        )

    rep4 = organizar_contrato(dir4, cfg, cat)
    print("Errores Test 4:", rep4.errores)
    assert len(rep4.errores) == 1
    assert "contraseña" in rep4.errores[0].lower()
    assert (dir4 / "protegido.pdf").exists()
    assert not (dir4 / "_originales").exists()  # No tocó nada al fallar acceso
    print(">>> TEST 4 PASADO AL 100% <<<")

    # =========================================================================
    # TEST 5 y 6: Re-procesamiento en 2 entregas parciales (sin leer _originales)
    #             + Numeración fija cuando faltan docs + Doc #14 opcional (ausente vs presente)
    # =========================================================================
    print("\n=== TEST 5 & 6: ENTREGAS PARCIALES (2 EJECUCIONES) + DOC 14 OPCIONAL ===")
    dir5 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14_fases"
    dir5.mkdir(parents=True, exist_ok=True)

    # Entrega 1: solo llegan 1 CDP, 3 Resolución y 5 RP (faltan 2, 4, 6..13 y no viene el #14 opcional)
    shutil.copy2(MUESTRA_CONTRATO / "1 CDP.pdf", dir5 / "entrega1_a.pdf")
    shutil.copy2(MUESTRA_CONTRATO / "3 Resolucion adjudicacion.pdf", dir5 / "entrega1_b.pdf")
    shutil.copy2(MUESTRA_CONTRATO / "5 RP.pdf", dir5 / "entrega1_c.pdf")

    rep5a = organizar_contrato(
        dir5, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 14"
    )
    gen5a = sorted(p.name for p in dir5.glob("*.pdf"))
    falt5a = [d.nombre_archivo for d in rep5a.documentos_faltantes]
    print("Entrega 1 archivos:", gen5a)
    assert gen5a == ["1 CDP.pdf", "2 Resolucion adjudicacion.pdf", "3 RP.pdf"], f"Numeración esperada corrida 1..3: {gen5a}"
    assert "14 Liberacion de saldos.pdf" not in falt5a, "Doc 14 es opcional y NO debe salir como faltante!"
    assert "2 Estudio previo.pdf" in falt5a

    # Entrega 2: llegan 7 Acta inicio, 14 Liberacion de saldos (con páginas al revés!) y CDT/Otros en la MISMA carpeta
    shutil.copy2(MUESTRA_CONTRATO / "7 Acta inicio.pdf", dir5 / "entrega2_inicio.pdf")
    otros_src = (
        MUESTRA_CONTRATO / "CDT.pdf"
        if (MUESTRA_CONTRATO / "CDT.pdf").exists()
        else MUESTRA_CONTRATO / "Otros documentos.pdf"
    )
    shutil.copy2(otros_src, dir5 / "entrega2_cdt.pdf")
    with fitz.open(MUESTRA_CONTRATO / "14 Liberacion de saldos.pdf") as src14:
        rev14 = fitz.open()
        rev14.insert_pdf(src14, from_page=1, to_page=1)
        rev14.insert_pdf(src14, from_page=0, to_page=0)
        rev14.save(dir5 / "entrega2_lib_desordenada.pdf")
        rev14.close()

    rep5b = organizar_contrato(
        dir5, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 14"
    )
    gen5b = sorted(p.name for p in dir5.glob("*.pdf"))
    respaldos = sorted(p.name for p in (dir5 / "_originales").iterdir() if p.is_dir())
    print("Entrega 2 archivos:", gen5b, "| Respaldos:", len(respaldos))

    assert gen5b == [
        "1 CDP.pdf",
        "2 Resolucion adjudicacion.pdf",
        "3 RP.pdf",
        "4 Acta inicio.pdf",
        "5 Liberacion de saldos.pdf",
        "6 Otros documentos.pdf",
    ], f"Resultado inesperado tras entrega 2: {gen5b}"
    assert len(respaldos) == 2, f"Debían existir 2 carpetas de respaldo en _originales: {respaldos}"

    by_id5b = {d.doc_id: d for d in rep5b.documentos_auditoria}
    d14 = by_id5b["liberacion_saldos"]
    print(
        f"  Doc #14: págs={d14.paginas_encontradas} n_cto={d14.numero_contrato_detectado} "
        f"coincide={d14.contrato_coincide} cumple={d14.cumple_todo} "
        f"firmas={[(f.rol, f.estado) for f in d14.firmas]}"
    )
    assert d14.encontrado is True
    assert d14.paginas_encontradas == 2
    assert all(f.estado == "FIRMADO" for f in d14.firmas)
    # El PDF de muestra #14 pertenece al Contrato N° 004 -> dentro de Contrato 14 debe marcar contrato_coincide=False
    assert d14.numero_contrato_detectado == "4"
    assert d14.contrato_coincide is False
    assert d14.cumple_todo is False
    assert by_id5b["cdp"].numero_contrato_detectado == "14" and by_id5b["cdp"].cumple_todo is True
    assert by_id5b["cdp"].paginas_encontradas == 1  # No duplicó nada desde _originales!
    assert by_id5b["rp"].paginas_encontradas == 1 and by_id5b["rp"].numero_contrato_detectado == "14"
    assert by_id5b["acta_inicio"].cumple_todo is True and by_id5b["acta_inicio"].numero_contrato_detectado == "14"
    print(">>> TEST 5 & 6 PASADOS AL 100% <<<")

    # =========================================================================
    # TEST 7: Deduplicación inteligente (versión firmada gana sobre sin firma)
    #         + Archivos no soportados (.zip / .docx) + Cuadre financiero Egresos vs Contrato
    #         + Limpieza mensual de _originales (> 30 días)
    # =========================================================================
    print("\n=== TEST 7: DEDUPLICACION + NO SOPORTADOS + CUADRE FINANCIERO + LIMPIEZA 30D ===")
    from core.scanner import limpiar_originales_antiguos

    dir7 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14_dedup"
    dir7.mkdir(parents=True, exist_ok=True)

    # Copiar Contrato ($8.050.000) + Egreso ($8.050.000) + 2 versiones de 1 CDP (una SIN firma, otra CON firma)
    shutil.copy2(MUESTRA_CONTRATO / "4 Contrato.pdf", dir7 / "contrato_real.pdf")
    shutil.copy2(MUESTRA_CONTRATO / "11 Egreso.pdf", dir7 / "egreso_real.pdf")
    shutil.copy2(MUESTRA_CONTRATO / "1 CDP.pdf", dir7 / "cdp_firmado.pdf")

    # Crear versión de 1 CDP SIN firma (borrando la firma de la pagadora)
    with fitz.open(MUESTRA_CONTRATO / "1 CDP.pdf") as doc_cdp:
        pg = doc_cdp[0]
        r = pg.rect
        pg.draw_rect(
            fitz.Rect(r.width * 0.30, r.height * 0.50, r.width * 0.72, r.height * 0.575),
            color=(1, 1, 1),
            fill=(1, 1, 1),
        )
        doc_cdp.save(dir7 / "cdp_sin_firma.pdf")

    # Agregar archivos no soportados (.zip y .docx)
    (dir7 / "anexo_comprimido.zip").write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    (dir7 / "nota_colegio.docx").write_text("documento word de prueba", encoding="utf-8")

    rep7 = organizar_contrato(
        dir7, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 14"
    )
    by_id7 = {d.doc_id: d for d in rep7.documentos_auditoria}
    print("  1 CDP dedup:", by_id7["cdp"].paginas_encontradas, "pág | cumple:", by_id7["cdp"].cumple_todo)
    print("  No soportados:", rep7.archivos_no_soportados)
    print("  Financiero:", rep7.validacion_financiera.estado, "|", rep7.validacion_financiera.mensaje)

    assert by_id7["cdp"].paginas_encontradas == 1, "Debió deduplicar las 2 versiones de 1 CDP!"
    assert by_id7["cdp"].cumple_todo is True, "Debió conservar la versión FIRMADA de 1 CDP sobre la sin firma!"
    assert "anexo_comprimido.zip" in rep7.archivos_no_soportados
    assert "nota_colegio.docx" in rep7.archivos_no_soportados
    assert (dir7 / "anexo_comprimido.zip").exists()  # No se borran los no soportados
    assert rep7.validacion_financiera.estado == "CUADRA", f"Debió cuadrar exacto: {rep7.validacion_financiera}"
    assert abs(rep7.validacion_financiera.valor_contrato - 8050000.0) <= 1.0
    assert abs(rep7.validacion_financiera.suma_egresos - 8050000.0) <= 1.0
    assert not (dir7 / "resumen_revision.html").exists()

    # Probar limpieza de respaldos > 30 días en _originales/
    respaldo_viejo = dir7 / "_originales" / "respaldo_20250101_090000"
    respaldo_viejo.mkdir(parents=True, exist_ok=True)
    (respaldo_viejo / "viejo.pdf").write_bytes(b"%PDF-1.4")
    elim, _ = limpiar_originales_antiguos(TMP_DIR, dias_retencion=30)
    print("  Respaldos viejos eliminados:", elim)
    assert elim == 1
    assert not respaldo_viejo.exists()
    assert any((dir7 / "_originales").iterdir())  # El respaldo reciente sigue intacto!
    print(">>> TEST 7 PASADO AL 100% <<<")


if __name__ == "__main__":
    try:
        run_tests()
    finally:
        if TMP_DIR.exists():
            shutil.rmtree(TMP_DIR, ignore_errors=True)
