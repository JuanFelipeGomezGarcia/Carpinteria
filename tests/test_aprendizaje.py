"""Pruebas automatizadas del sistema de corrección en vivo, aprendizaje local y renumeración múltiple."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config_manager import load_catalog, load_config
from core.learning_manager import (
    APRENDIZAJE_PATH,
    cargar_aprendizaje,
    exportar_aprendizaje_json,
    importar_aprendizaje_json,
    limpiar_aprendizaje,
)
from core.pipeline import (
    cargar_reporte_desde_carpeta_organizada,
    organizar_contrato,
    reorganizar_con_correcciones,
)

MUESTRA = ROOT / "muestra" / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
TMP_DIR = ROOT / "_pruebas_tmp_aprendizaje"


def _crear_orden_pago_numerada(src: Path, dst: Path, num_txt: str, valor_txt: str) -> None:
    with fitz.open(src) as doc:
        pg = doc[0]
        r = pg.rect
        # Tapar el consecutivo original y estampar el nuevo (igual que test_nuevas_reglas.py)
        pg.draw_rect(
            fitz.Rect(r.width * 0.45, r.height * 0.145, r.width * 0.88, r.height * 0.185),
            color=(1, 1, 1),
            fill=(1, 1, 1),
        )
        pg.insert_text(
            fitz.Point(r.width * 0.56, r.height * 0.172),
            f"N° {num_txt} DE 2026",
            fontsize=11,
            color=(0, 0, 0),
        )
        pg.draw_rect(
            fitz.Rect(r.width * 0.10, r.height * 0.50, r.width * 0.90, r.height * 0.54),
            color=(1, 1, 1),
            fill=(1, 1, 1),
        )
        pg.insert_text(
            fitz.Point(r.width * 0.25, r.height * 0.525),
            f"VALOR A PAGAR: {valor_txt}",
            fontsize=11,
            color=(0, 0, 0),
        )
        mat = fitz.Matrix(150 / 72.0, 150 / 72.0)
        pix = pg.get_pixmap(matrix=mat, alpha=False)
        out = fitz.open()
        np = out.new_page(width=r.width, height=r.height)
        np.insert_image(r, stream=pix.tobytes("png"))
        out.save(dst)
        out.close()


def _crear_formato_desconocido_orden_pago(dst: Path, num_txt: str, valor_txt: str, fecha_txt: str) -> None:
    """Crea una Orden de pago con un encabezado completamente distinto al catálogo base (cae en Otros)."""
    doc = fitz.open()
    pg = doc.new_page(width=595, height=842)
    texto = (
        "INSTITUCION EDUCATIVA SAN FRANCISCO\n"
        "NIT. 804.017.335 - 3\n"
        "PIEDECUESTA - SANTANDER\n\n"
        f"AUTORIZACION DE DESEMBOLSO TESORAL N° {num_txt}\n"
        f"FECHA DE EXPEDICION: {fecha_txt}\n\n"
        "CONCEPTO DEL DESEMBOLSO AL PROVEEDOR CONTRATISTA:\n"
        "Se autoriza a tesoreria girar la cuenta de cobro correspondiente al contrato 014 de 2026,\n"
        "previa verificacion de cumplimiento del supervisor asignado y disponibilidad de fondos.\n\n"
        f"MONTO AUTORIZADO A GIRAR: {valor_txt}\n\n\n"
        "____________________________\n"
        "RECTOR\n"
    )
    pg.insert_textbox(fitz.Rect(50, 50, 545, 760), texto, fontsize=11, color=(0, 0, 0))
    # Simular un trazo de firma sobre RECTOR
    pg.draw_line(fitz.Point(90, 295), fitz.Point(210, 285), color=(0, 0, 0), width=2.2)
    pg.draw_line(fitz.Point(105, 282), fitz.Point(195, 298), color=(0, 0, 0), width=2.0)
    doc.save(dst)
    doc.close()


def run_tests() -> None:
    if TMP_DIR.exists():
        shutil.rmtree(TMP_DIR)

    # Respaldar aprendizaje.json previo si existiera
    backup_ap = APRENDIZAJE_PATH.read_text(encoding="utf-8") if APRENDIZAJE_PATH.exists() else None
    limpiar_aprendizaje()

    try:
        cfg = load_config()
        cfg["ollama_habilitado"] = False
        cat = load_catalog()

        # =====================================================================
        # PASO 1: Contrato con 3 Órdenes de pago estándar (015, 016, 018)
        #         + 1 Orden de pago con formato desconocido (017) que cae en Otros
        # =====================================================================
        print("\n=== PASO 1: 3 ORDENES ESTANDAR + 1 FORMATO DESCONOCIDO EN OTROS ===")
        dir1 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
        dir1.mkdir(parents=True, exist_ok=True)

        orden_base = MUESTRA / "10 Orden de pago.pdf"
        _crear_orden_pago_numerada(orden_base, dir1 / "op_015.pdf", "015", "$ 2.000.000,00")
        _crear_orden_pago_numerada(orden_base, dir1 / "op_016.pdf", "016", "$ 2.000.000,00")
        _crear_orden_pago_numerada(orden_base, dir1 / "op_018.pdf", "018", "$ 2.550.000,00")
        _crear_formato_desconocido_orden_pago(
            dir1 / "op_desconocida_017.pdf", "017", "$ 1.500.000,00", "2026-03-17"
        )

        rep1 = organizar_contrato(
            dir1, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 14"
        )
        gen1 = sorted(p.name for p in dir1.glob("*.pdf"))
        print("Archivos iniciales:", gen1)
        assert "1 Orden de pago 1.pdf" in gen1
        assert "1 Orden de pago 2.pdf" in gen1
        assert "1 Orden de pago 3.pdf" in gen1
        assert "1 Orden de pago 4.pdf" not in gen1
        assert "2 Otros documentos.pdf" in gen1

        # Localizar la página que cayó en Otros documentos
        pags_otros = [pg for pg, clf in rep1.paginas_clasificadas if clf.doc_id == "otros_documentos"]
        assert len(pags_otros) == 1, f"Se esperaba 1 pág en Otros, hubo {len(pags_otros)}"

        # =====================================================================
        # PASO 2: Corregir esa página -> orden_pago y enseñar al sistema
        #         Debe renumerar automáticamente las 4 órdenes (1, 2, 3, 4)
        #         colocando la 017 en el puesto correcto (3) y borrando Otros
        # =====================================================================
        print("\n=== PASO 2: CORREGIR A ORDEN DE PAGO + RENUMERAR 1..4 + ENSENAR ===")
        rep2, n_ap = reorganizar_con_correcciones(
            rep1,
            correcciones={pags_otros[0].global_index: "orden_pago"},
            config=cfg,
            catalogo=cat,
            ensenar=True,
        )
        gen2 = sorted(p.name for p in dir1.glob("*.pdf"))
        print("Archivos tras corrección:", gen2, "| Reglas aprendidas:", n_ap)
        assert n_ap == 1
        assert gen2 == [
            "1 Orden de pago 1.pdf",
            "1 Orden de pago 2.pdf",
            "1 Orden de pago 3.pdf",
            "1 Orden de pago 4.pdf",
        ], f"Numeración incorrecta tras corrección: {gen2}"
        assert rep2.otros_documentos_paginas == 0
        # Verificar que el consecutivo 017 quedó ordenado en '1 Orden de pago 3.pdf' (entre 016 y 018)
        with fitz.open(dir1 / "1 Orden de pago 3.pdf") as d3:
            txt3 = d3[0].get_text("text")
            assert "017" in txt3, f"La orden 017 debió quedar en puesto 3, texto: {txt3[:120]}"

        assert len(cargar_aprendizaje()) == 1
        print(">>> PASO 2 PASADO AL 100% (4 ordenes renumeradas en orden exacto 015, 016, 017, 018!) <<<")

        # =====================================================================
        # PASO 3: Nuevo contrato con formato similar N° 025 (NUNCA VISTO)
        #         Debe clasificarse AUTOMATICAMENTE como 10 Orden de pago!
        # =====================================================================
        print("\n=== PASO 3: NUEVO CONTRATO APRENDIDO AUTOMATICAMENTE ===")
        dir2 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 22"
        dir2.mkdir(parents=True, exist_ok=True)
        _crear_orden_pago_numerada(orden_base, dir2 / "op_024.pdf", "024", "$ 1.200.000,00")
        _crear_formato_desconocido_orden_pago(
            dir2 / "nueva_autorizacion_025.pdf", "025", "$ 3.450.000,00", "2026-04-08"
        )

        rep3 = organizar_contrato(
            dir2, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 22"
        )
        gen3 = sorted(p.name for p in dir2.glob("*.pdf"))
        metodos3 = [(pg.source_pdf.name, clf.doc_id, clf.metodo) for pg, clf in rep3.paginas_clasificadas]
        print("Archivos contrato nuevo:", gen3)
        print("Métodos:", metodos3)

        assert gen3 == ["1 Orden de pago 1.pdf", "1 Orden de pago 2.pdf"], f"No aprendió: {gen3}"
        assert any(m == "aprendizaje_local" and did == "orden_pago" for _, did, m in metodos3)
        print(">>> PASO 3 PASADO AL 100% (Reconocida automaticamente por aprendizaje_local!) <<<")

        # =====================================================================
        # PASO 4: Exportar / Importar JSON + validación de seguridad
        # =====================================================================
        print("\n=== PASO 4: EXPORTAR / IMPORTAR Y VALIDACION DE SEGURIDAD ===")
        exp_json = exportar_aprendizaje_json()
        limpiar_aprendizaje()
        assert len(cargar_aprendizaje()) == 0
        ok_imp, _, cnt_imp = importar_aprendizaje_json(exp_json, cat)
        assert ok_imp and cnt_imp == 1
        ok_bad, _, cnt_bad = importar_aprendizaje_json('[{"doc_id": "inyeccion_falsa", "tokens_header": ["ABC"]}]', cat)
        assert ok_bad and cnt_bad == 0
        ok_inv, _, _ = importar_aprendizaje_json("{no es json", cat)
        assert not ok_inv
        print(">>> PASO 4 PASADO AL 100% <<<")

        # =====================================================================
        # PASO 5: Cargar contrato ya organizado desde Historial (en frío) y
        #         reasignar una página de Otros documentos -> 10 Orden de pago
        #         verificando respaldo seguro y renumeración 1..2 sin pérdida!
        # =====================================================================
        print("\n=== PASO 5: CARGAR DESDE HISTORIAL EN FRIO Y REASIGNAR ===")
        limpiar_aprendizaje()
        dir3 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 30"
        dir3.mkdir(parents=True, exist_ok=True)
        _crear_orden_pago_numerada(orden_base, dir3 / "1 Orden de pago.pdf", "030", "$ 1.000.000,00")
        _crear_formato_desconocido_orden_pago(
            dir3 / "2 Otros documentos.pdf", "031", "$ 2.000.000,00", "2026-05-02"
        )

        # Cargar en frío desde la carpeta ya organizada (con numeración corrida '1 Orden de pago.pdf')
        rep_hist = cargar_reporte_desde_carpeta_organizada(
            dir3, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 30"
        )
        assert rep_hist.otros_documentos_paginas == 1
        assert not (dir3 / "_originales").exists(), "Cargar en solo lectura NO debe crear _originales"

        pg_otro_h = [pg for pg, clf in rep_hist.paginas_clasificadas if clf.doc_id == "otros_documentos"][0]
        rep_hist2, n_ap_h = reorganizar_con_correcciones(
            rep_hist,
            correcciones={pg_otro_h.global_index: "orden_pago"},
            config=cfg,
            catalogo=cat,
            ensenar=True,
        )
        gen_h = sorted(p.name for p in dir3.glob("*.pdf"))
        print("Archivos tras corrección desde Historial:", gen_h)
        assert n_ap_h == 1
        assert gen_h == ["1 Orden de pago 1.pdf", "1 Orden de pago 2.pdf"]
        assert (dir3 / "_originales").exists(), "Al corregir debe crear respaldo seguro en _originales"
        assert rep_hist2.otros_documentos_paginas == 0
        print(">>> PASO 5 PASADO AL 100% (Historial en frio + respaldo seguro + renumeracion!) <<<")

    finally:
        if TMP_DIR.exists():
            shutil.rmtree(TMP_DIR, ignore_errors=True)
        if backup_ap is not None:
            APRENDIZAJE_PATH.write_text(backup_ap, encoding="utf-8")
        elif APRENDIZAJE_PATH.exists():
            APRENDIZAJE_PATH.unlink(missing_ok=True)


if __name__ == "__main__":
    run_tests()
