"""Pruebas automatizadas de las 3 mejoras derivadas de pruebas reales:
1. Detección de firmas sobre 'REPRESENTANTE LEGAL - CONTRATISTA' y bloques multilínea.
2. Confirmación manual de firma + aprendizaje seguro de etiquetas (sin aprobar 0 px).
3. Prevención de pérdida de página 2 en deduplicación multipágina + rescate desde respaldo original.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.config_manager import load_catalog, load_config
from core.learning_manager import (
    APRENDIZAJE_FIRMAS_PATH,
    APRENDIZAJE_PATH,
    limpiar_aprendizaje,
    limpiar_aprendizaje_firmas,
    obtener_etiquetas_aprendidas_firma,
)
from core.pdf_processor import extract_pages_from_files
from core.pipeline import (
    cargar_reporte_desde_ultimo_respaldo,
    confirmar_firma_en_reporte,
    organizar_contrato,
    reorganizar_con_correcciones,
)
from core.signature_checker import verificar_firma_en_pagina

MUESTRA = ROOT / "muestra" / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
TMP_DIR = ROOT / "_pruebas_tmp_mejoras"


def _crear_acta_inicio_firma_custom(
    dst: Path,
    etiqueta_contratista: str,
    firmado_contratista: bool = True,
    lineas_apiladas: bool = True,
) -> None:
    doc = fitz.open()
    pg = doc.new_page(width=595, height=842)
    pg.insert_textbox(
        fitz.Rect(45, 45, 550, 420),
        (
            "INSTITUCION EDUCATIVA SAN FRANCISCO\n"
            "NIT. 804.017.335 - 3\n"
            "ACTA DE INICIO DEL CONTRATO N° 014 DE 2026\n\n"
            "Se reunieron de una parte la supervisora y por otra parte:\n"
            "DATOS DEL CONTRATO\n"
            "EL CONTRATISTA\n"
            "COMERCIALIZADORA ANDINA SAS se compromete a dar inicio a la ejecucion del contrato "
            "en la fecha acordada por valor de $ 8.050.000,00.\n"
        ),
        fontsize=11,
        color=(0, 0, 0),
    )

    # Firma izquierda: SUPERVISORA (siempre firmada)
    for dx in range(0, 120, 12):
        pg.draw_line(fitz.Point(70 + dx, 635), fitz.Point(82 + dx, 615 + (dx % 18)), color=(0, 0, 0), width=2.2)
    pg.insert_text(fitz.Point(70, 665), "MARIA SUPERVISORA", fontsize=10, color=(0, 0, 0))
    pg.insert_text(fitz.Point(95, 682), "SUPERVISORA", fontsize=10, color=(0, 0, 0))

    # Firma derecha: CONTRATISTA (bloque multilínea con etiqueta personalizada)
    if firmado_contratista:
        for dx in range(0, 145, 11):
            pg.draw_line(
                fitz.Point(345 + dx, 622),
                fitz.Point(356 + dx, 598 + (dx % 17)),
                color=(0, 0, 0),
                width=2.3,
            )
    if lineas_apiladas:
        pg.insert_text(fitz.Point(335, 646), "COMERCIALIZADORA ANDINA SAS", fontsize=9.5, color=(0, 0, 0))
        pg.insert_text(fitz.Point(360, 662), "NIT. 900.123.456 - 7", fontsize=9.5, color=(0, 0, 0))
        pg.insert_text(fitz.Point(322, 680), etiqueta_contratista, fontsize=9.5, color=(0, 0, 0))
    else:
        pg.insert_text(fitz.Point(322, 665), etiqueta_contratista, fontsize=10, color=(0, 0, 0))

    doc.save(dst)
    doc.close()


def run_tests() -> None:
    if TMP_DIR.exists():
        shutil.rmtree(TMP_DIR)

    bak_ap = APRENDIZAJE_PATH.read_text(encoding="utf-8") if APRENDIZAJE_PATH.exists() else None
    bak_apf = APRENDIZAJE_FIRMAS_PATH.read_text(encoding="utf-8") if APRENDIZAJE_FIRMAS_PATH.exists() else None
    limpiar_aprendizaje()
    limpiar_aprendizaje_firmas()

    try:
        cfg = load_config()
        cfg["ollama_habilitado"] = False
        cat = load_catalog()
        spec_inicio = next(d for d in cat["documentos"] if d["id"] == "acta_inicio")
        firma_cto_spec = next(f for f in spec_inicio["firmas"] if f["rol"] == "CONTRATISTA")

        # =====================================================================
        # TEST 1: REPRESENTANTE LEGAL - CONTRATISTA (multilínea, firmado vs sin firma)
        # =====================================================================
        print("\n=== TEST 1: REPRESENTANTE LEGAL - CONTRATISTA ===")
        d1 = TMP_DIR / "t1"
        d1.mkdir(parents=True, exist_ok=True)
        p_ok = d1 / "inicio_rep_legal_ok.pdf"
        p_sin = d1 / "inicio_rep_legal_sin.pdf"
        _crear_acta_inicio_firma_custom(p_ok, "REPRESENTANTE LEGAL - CONTRATISTA", firmado_contratista=True)
        _crear_acta_inicio_firma_custom(p_sin, "REPRESENTANTE LEGAL - CONTRATISTA", firmado_contratista=False)

        pags_ok, _ = extract_pages_from_files([p_ok])
        res_ok = verificar_firma_en_pagina(pags_ok[0], "acta_inicio", "7 Acta inicio.pdf", firma_cto_spec, 1)
        print("  Con firma:", res_ok.estado, "|", res_ok.detalle)
        assert res_ok.estado == "FIRMADO", f"Debió detectar FIRMADO sobre REPRESENTANTE LEGAL - CONTRATISTA: {res_ok}"

        pags_sin, _ = extract_pages_from_files([p_sin])
        res_sin = verificar_firma_en_pagina(pags_sin[0], "acta_inicio", "7 Acta inicio.pdf", firma_cto_spec, 1)
        print("  Sin firma:", res_sin.estado, "|", res_sin.detalle)
        assert res_sin.estado == "SIN_FIRMA", f"Debió detectar SIN_FIRMA cuando está vacío: {res_sin}"
        print(">>> TEST 1 PASADO AL 100% <<<")

        # =====================================================================
        # TEST 2: Confirmar firma + aprendizaje seguro de nueva etiqueta 'PROVEEDOR AUTORIZADO'
        # =====================================================================
        print("\n=== TEST 2: CONFIRMAR FIRMA + APRENDIZAJE SEGURO ===")
        d2 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
        d2.mkdir(parents=True, exist_ok=True)
        _crear_acta_inicio_firma_custom(
            d2 / "acta_etiqueta_nueva.pdf", "PROVEEDOR AUTORIZADO", firmado_contratista=True
        )
        rep2 = organizar_contrato(
            d2, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 14"
        )
        alertas_f = rep2.alertas_firmas
        print("  Alertas iniciales:", [(f.doc_archivo, f.rol, f.estado) for f in alertas_f])
        assert any(f.rol == "CONTRATISTA" and f.estado != "FIRMADO" for f in alertas_f)

        f_obj = next(f for f in alertas_f if f.rol == "CONTRATISTA")
        rep2_upd, msg_sig = confirmar_firma_en_reporte(
            rep2,
            doc_archivo=f_obj.doc_archivo,
            rol=f_obj.rol,
            pagina_documento=f_obj.pagina_documento,
            etiqueta_manual="PROVEEDOR AUTORIZADO",
            ensenar=True,
        )
        print("  Tras confirmar:", msg_sig, "| alertas restantes:", len(rep2_upd.alertas_firmas))
        assert len(rep2_upd.alertas_firmas) == 0
        etqs_ap = obtener_etiquetas_aprendidas_firma("CONTRATISTA", "acta_inicio", "IE San Francisco")
        assert "PROVEEDOR AUTORIZADO" in etqs_ap

        # Probar en contrato nuevo CON firma -> ahora pasa automáticamente!
        d2_nuevo = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 20"
        d2_nuevo.mkdir(parents=True, exist_ok=True)
        _crear_acta_inicio_firma_custom(
            d2_nuevo / "acta_nueva_ok.pdf", "PROVEEDOR AUTORIZADO", firmado_contratista=True
        )
        rep2_ok = organizar_contrato(
            d2_nuevo, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 20"
        )
        assert len(rep2_ok.alertas_firmas) == 0, f"Debió reconocer 'PROVEEDOR AUTORIZADO' aprendido: {rep2_ok.alertas_firmas}"

        # Probar en contrato nuevo SIN firma -> sigue alertando SIN_FIRMA (0 falsos positivos)!
        d2_vacio = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 21"
        d2_vacio.mkdir(parents=True, exist_ok=True)
        _crear_acta_inicio_firma_custom(
            d2_vacio / "acta_nueva_sin.pdf", "PROVEEDOR AUTORIZADO", firmado_contratista=False
        )
        rep2_sin = organizar_contrato(
            d2_vacio, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 21"
        )
        assert any(f.rol == "CONTRATISTA" and f.estado == "SIN_FIRMA" for f in rep2_sin.alertas_firmas)
        print(">>> TEST 2 PASADO AL 100% <<<")

        # =====================================================================
        # TEST 3: Página 2 de contrato con encabezados y cláusulas similares NO se pierde
        #         + rescate desde respaldo original + enseñanza en aprendizaje.json
        # =====================================================================
        print("\n=== TEST 3: NO PERDER PAGINA 2 EN DEDUP + RESCATE DESDE RESPALDO ===")
        d3 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14_p2"
        d3.mkdir(parents=True, exist_ok=True)

        # Construir un contrato de 5 páginas donde Pág 1 y Pág 2 comparten membrete + [1, 2] pero distinto contenido
        with fitz.open(MUESTRA / "4 Contrato.pdf") as src_c:
            out_c = fitz.open()
            out_c.insert_pdf(src_c)
            out_c.save(d3 / "contrato_completo.pdf")
            out_c.close()

        # Agregar una segunda copia casi igual de Pág 1 en un PDF aparte para probar que SÍ se registra en paginas_omitidas
        with fitz.open(MUESTRA / "4 Contrato.pdf") as src_c:
            dup_c = fitz.open()
            dup_c.insert_pdf(src_c, from_page=0, to_page=0)
            dup_c.save(d3 / "copia_extra_pag1.pdf")
            dup_c.close()

        rep3 = organizar_contrato(
            d3, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 14"
        )
        doc_cto = next(d for d in rep3.documentos_auditoria if d.doc_id == "contrato")
        print(
            f"  Contrato pags={doc_cto.paginas_encontradas} | alerta={doc_cto.alerta_paginas} | "
            f"omitidas={len(rep3.paginas_omitidas)}"
        )
        assert doc_cto.paginas_encontradas == 5, f"Debió conservar las 5 páginas reales: {doc_cto.paginas_encontradas}"
        assert doc_cto.alerta_paginas is None
        assert len(rep3.paginas_omitidas) == 1, "La copia extra debe aparecer visible en paginas_omitidas"

        # Probar carga desde último respaldo original (_originales/respaldo_*)
        rep_resp = cargar_reporte_desde_ultimo_respaldo(
            d3, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 14"
        )
        assert rep_resp is not None
        assert rep_resp.total_paginas_entrada == 6
        assert len(rep_resp.paginas_omitidas) == 1

        # Rescatar la página omitida reasignándola explícitamente (verificando que se conserva y enseña)
        pg_om = rep_resp.paginas_omitidas[0][0]
        rep_resc, n_ap_resc = reorganizar_con_correcciones(
            rep_resp,
            correcciones={pg_om.global_index: "otros_documentos"},
            config=cfg,
            catalogo=cat,
            ensenar=True,
        )
        assert n_ap_resc == 1
        assert rep_resc.otros_documentos_paginas == 1
        print(">>> TEST 3 PASADO AL 100% <<<")

    finally:
        if TMP_DIR.exists():
            shutil.rmtree(TMP_DIR, ignore_errors=True)
        if bak_ap is not None:
            APRENDIZAJE_PATH.write_text(bak_ap, encoding="utf-8")
        elif APRENDIZAJE_PATH.exists():
            APRENDIZAJE_PATH.unlink(missing_ok=True)
        if bak_apf is not None:
            APRENDIZAJE_FIRMAS_PATH.write_text(bak_apf, encoding="utf-8")
        elif APRENDIZAJE_FIRMAS_PATH.exists():
            APRENDIZAJE_FIRMAS_PATH.unlink(missing_ok=True)


if __name__ == "__main__":
    run_tests()
