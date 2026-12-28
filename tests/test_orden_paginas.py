"""Pruebas automatizadas del editor de orden de páginas, interpolación vecina y aprendizaje_orden.json."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pymupdf as fitz

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.classifier import ClassificationResult, ordenar_paginas_documento
from core.config_manager import load_catalog, load_config
from core.learning_manager import (
    APRENDIZAJE_ORDEN_PATH,
    cargar_aprendizaje_orden,
    limpiar_aprendizaje_orden,
)
from core.pdf_processor import PageInfo
from core.pipeline import organizar_contrato, reordenar_paginas_archivo

MUESTRA = ROOT / "muestra" / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
TMP_DIR = ROOT / "_pruebas_tmp_orden"


def _page_sintetica(src: Path, src_idx: int, g_idx: int, texto: str) -> PageInfo:
    return PageInfo(
        source_pdf=src,
        source_page_index=src_idx,
        global_index=g_idx,
        width=1240,
        height=1754,
        dpi=150,
        rotation_applied=0,
        source_type="texto_nativo",
        full_text=texto,
        header_text=texto[:200],
        title_text=texto[:120],
    )


def _clf_contrato(secs: list[int]) -> ClassificationResult:
    return ClassificationResult(
        doc_id="contrato",
        doc_numero=4,
        doc_nombre="Contrato",
        nombre_archivo="4 Contrato.pdf",
        confianza=0.95,
        dudosa=False,
        metodo="ocr_reglas",
        secciones_encontradas=secs,
    )


def run_tests() -> None:
    if TMP_DIR.exists():
        shutil.rmtree(TMP_DIR)

    bak_ord = APRENDIZAJE_ORDEN_PATH.read_text(encoding="utf-8") if APRENDIZAJE_ORDEN_PATH.exists() else None
    limpiar_aprendizaje_orden()

    try:
        cfg = load_config()
        cfg["ollama_habilitado"] = False
        cat = load_catalog()
        spec_cto = next(d for d in cat["documentos"] if d["id"] == "contrato")

        # =====================================================================
        # TEST 1: Página 2 sin secciones detectadas en el mismo PDF original
        #         NO se manda al final: se interpola entre Pág. 1 y Pág. 3!
        # =====================================================================
        print("\n=== TEST 1: INTERPOLACION DE PAGINA INTERMEDIA SIN SECCIONES ===")
        pdf_orig = Path("contrato_original.pdf")
        p1 = _page_sintetica(pdf_orig, 0, 0, "CLAUSULA PRIMERA OBJETO DEL SUMINISTRO ESCOLAR")
        p2 = _page_sintetica(
            pdf_orig,
            1,
            1,
            "LISTADO DETALLADO DE ELEMENTOS FOLCLORICOS TELONES CANASTOS PANOLONES RUANAS ALPARGATAS SOMBREROS BORDADOS",
        )
        p3 = _page_sintetica(pdf_orig, 2, 2, "CLAUSULA SEXTA VALOR Y FORMA DE PAGO DEL SUMINISTRO")
        p4 = _page_sintetica(pdf_orig, 3, 3, "CLAUSULA DECIMOCTAVA NOTIFICACIONES Y FIRMAS FINALES")

        # Pasarlos desordenados para verificar que p2 quede exactamente en puesto 2 (índice 1)
        revueltas = [
            (p4, _clf_contrato([18])),
            (p2, _clf_contrato([])),
            (p1, _clf_contrato([1])),
            (p3, _clf_contrato([6])),
        ]
        ord1 = ordenar_paginas_documento(revueltas, doc_spec=spec_cto, colegio="IE San Francisco")
        indices1 = [pg.global_index for pg, _ in ord1]
        print("  Orden obtenido (esperado [0, 1, 2, 3]):", indices1)
        assert indices1 == [0, 1, 2, 3], f"La pág 2 sin sección debió quedar entre 1 y 3: {indices1}"
        print(">>> TEST 1 PASADO AL 100% <<<")

        # =====================================================================
        # TEST 2: Reordenamiento visual manual de un PDF real (4 Contrato.pdf)
        #         + re-verificación de firmas + guardado en aprendizaje_orden.json
        # =====================================================================
        print("\n=== TEST 2: REORDENAR VISUALMENTE PDF + RE-VERIFICAR FIRMAS + APRENDER ===")
        d2 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
        d2.mkdir(parents=True, exist_ok=True)
        shutil.copy2(MUESTRA / "4 Contrato.pdf", d2 / "4 Contrato.pdf")

        rep = organizar_contrato(
            d2, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 14"
        )
        arch_cto = next(d.archivos_generados[0] for d in rep.documentos_auditoria if d.doc_id == "contrato")
        pags_cto = [
            pg for pg, clf in rep.paginas_clasificadas
            if rep.paginas_por_archivo_final.get(pg.global_index) == arch_cto
        ]
        assert len(pags_cto) == 5

        # Mover la última página (la de firmas, índice 4) al puesto 2 para simular un desorden
        g_orig = [p.global_index for p in pags_cto]
        g_desord = [g_orig[0], g_orig[4], g_orig[1], g_orig[2], g_orig[3]]
        rep_des, _ = reordenar_paginas_archivo(
            rep, arch_cto, g_desord, cfg, cat, ensenar=False
        )
        # Ahora la última página es pág 4 (sin firmas) -> debe detectar alertas de firma!
        assert len(rep_des.alertas_firmas) > 0, "Con pág de firmas fuera del final debía alertar firmas"

        # Ahora el usuario corrige visualmente devolviendo la página de firmas al final y activa ensenar=True
        rep_ok, n_reg = reordenar_paginas_archivo(
            rep_des, arch_cto, g_orig, cfg, cat, ensenar=True
        )
        print("  Alertas firma tras reordenar:", len(rep_ok.alertas_firmas), "| Reglas orden aprendidas:", n_reg)
        assert len(rep_ok.alertas_firmas) == 0, "Al devolver las firmas al final deben quedar 0 alertas"
        assert n_reg >= 4
        assert len(cargar_aprendizaje_orden()) >= 4

        # Verificar que el PDF final en disco tiene 5 páginas
        with fitz.open(d2 / arch_cto) as pdf_chk:
            assert len(pdf_chk) == 5
        print(">>> TEST 2 PASADO AL 100% <<<")

        # =====================================================================
        # TEST 3: Hoja sin secciones viniendo de un PDF TOTALMENTE DISTINTO y revuelto
        #         se ordena automáticamente en puesto 2 gracias a aprendizaje_orden.json!
        # =====================================================================
        print("\n=== TEST 3: ORDEN AUTOMATICO APRENDIDO EN PDF REVUELTO NUEVO ===")
        from core.learning_manager import registrar_aprendizaje_orden

        limpiar_aprendizaje_orden()
        registrar_aprendizaje_orden("contrato", "Contrato", [p1, p2, p3, p4], colegio="IE San Francisco")

        # Ahora cada hoja viene de un archivo PDF distinto (sin vecinos del mismo PDF!) y revuelta
        q1 = _page_sintetica(Path("a.pdf"), 0, 10, "CLAUSULA PRIMERA OBJETO DEL SUMINISTRO ESCOLAR")
        q2 = _page_sintetica(
            Path("b.pdf"),
            0,
            11,
            "LISTADO DETALLADO DE ELEMENTOS FOLCLORICOS TELONES CANASTOS PANOLONES RUANAS ALPARGATAS SOMBREROS BORDADOS NUEVOS",
        )
        q3 = _page_sintetica(Path("c.pdf"), 0, 12, "CLAUSULA SEXTA VALOR Y FORMA DE PAGO DEL SUMINISTRO")
        q4 = _page_sintetica(Path("d.pdf"), 0, 13, "CLAUSULA DECIMOCTAVA NOTIFICACIONES Y FIRMAS FINALES")

        revueltas_nuevas = [
            (q4, _clf_contrato([18])),
            (q2, _clf_contrato([])),
            (q3, _clf_contrato([6])),
            (q1, _clf_contrato([1])),
        ]
        ord3 = ordenar_paginas_documento(revueltas_nuevas, doc_spec=spec_cto, colegio="IE San Francisco")
        indices3 = [pg.global_index for pg, _ in ord3]
        print("  Orden aprendido en PDFs sueltos revueltos (esperado [10, 11, 12, 13]):", indices3)
        assert indices3 == [10, 11, 12, 13], f"No usó el orden aprendido: {indices3}"
        print(">>> TEST 3 PASADO AL 100% <<<")

    finally:
        if TMP_DIR.exists():
            shutil.rmtree(TMP_DIR, ignore_errors=True)
        if bak_ord is not None:
            APRENDIZAJE_ORDEN_PATH.write_text(bak_ord, encoding="utf-8")
        elif APRENDIZAJE_ORDEN_PATH.exists():
            APRENDIZAJE_ORDEN_PATH.unlink(missing_ok=True)


if __name__ == "__main__":
    run_tests()
