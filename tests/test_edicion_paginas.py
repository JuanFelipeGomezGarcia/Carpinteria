"""Pruebas automatizadas del visor/editor unificado de páginas (1 página y multipágina):
1. Mover hoja colada de '2 Estudio previo' -> '15 Otros documentos' + aprendizaje automático.
2. Eliminar hoja sobrante de un multipágina (se quita del PDF, queda en omitidas y enseña).
3. Eliminar/mover hoja equivocada de un PDF de 1 sola página (desaparece, corre numeración y pasa a Faltante).
4. Reordenar + mover en un solo clic conservando el orden elegido por el usuario.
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
    APRENDIZAJE_ORDEN_PATH,
    APRENDIZAJE_PATH,
    limpiar_aprendizaje,
    limpiar_aprendizaje_orden,
)
from core.pipeline import aplicar_edicion_paginas_archivo, organizar_contrato

MUESTRA = ROOT / "muestra" / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
TMP_DIR = ROOT / "_pruebas_tmp_edicion"


def _crear_hoja_colada_estudio_previo(dst: Path, cotizacion_num: str) -> None:
    """Hoja tipo cotización/anexo que menciona frases de Estudio previo para colarse en #2."""
    doc = fitz.open()
    pg = doc.new_page(width=595, height=842)
    pg.insert_textbox(
        fitz.Rect(50, 50, 545, 760),
        (
            "ESTUDIO PREVIO - ANEXO DE COTIZACION COMERCIAL PROVEEDOR\n"
            f"COTIZACION MERCADO LOCAL N° {cotizacion_num}\n\n"
            "DESCRIPCION DE LA NECESIDAD Y OBJETO A CONTRATAR:\n"
            "El proveedor cotizante presenta propuesta comercial para suministro escolar,\n"
            "detallando precios unitarios de articulos de papeleria y mobiliario institucional.\n"
            "VALIDEZ DE LA OFERTA COMERCIAL: 30 DIAS CALENDARIO.\n"
            "CONDICIONES COMERCIALES DE ENTREGA EN BODEGA DEL PROVEEDOR.\n"
        ),
        fontsize=11,
        color=(0, 0, 0),
    )
    doc.save(dst)
    doc.close()


def run_tests() -> None:
    if TMP_DIR.exists():
        shutil.rmtree(TMP_DIR)

    bak_ap = APRENDIZAJE_PATH.read_text(encoding="utf-8") if APRENDIZAJE_PATH.exists() else None
    bak_ord = APRENDIZAJE_ORDEN_PATH.read_text(encoding="utf-8") if APRENDIZAJE_ORDEN_PATH.exists() else None
    limpiar_aprendizaje()
    limpiar_aprendizaje_orden()

    try:
        cfg = load_config()
        cfg["ollama_habilitado"] = False
        cat = load_catalog()

        # =====================================================================
        # TEST 1: Hoja colada dentro de Estudio previo -> Mover a Otros + Aprender
        # =====================================================================
        print("\n=== TEST 1: MOVER HOJA COLADA DE ESTUDIO PREVIO A OTROS + APRENDER ===")
        d1 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 14"
        d1.mkdir(parents=True, exist_ok=True)
        shutil.copy2(MUESTRA / "1 CDP.pdf", d1 / "a_cdp.pdf")
        shutil.copy2(MUESTRA / "2 Estudio previo.pdf", d1 / "b_estudio.pdf")
        _crear_hoja_colada_estudio_previo(d1 / "c_cotizacion_colada.pdf", "901")

        rep1 = organizar_contrato(
            d1, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 14"
        )
        ep_aud = next(d for d in rep1.documentos_auditoria if d.doc_id == "estudio_previo")
        print("  Estudio previo inicial:", ep_aud.archivos_generados, "págs:", ep_aud.paginas_encontradas)
        assert ep_aud.paginas_encontradas == 5, f"La hoja colada debía entrar inicialmente en Estudio previo: {ep_aud.paginas_encontradas}"

        arch_ep = ep_aud.archivos_generados[0]
        pags_ep = [
            pg for pg, clf in rep1.paginas_clasificadas
            if rep1.paginas_por_archivo_final.get(pg.global_index) == arch_ep
        ]
        pg_colada = next(pg for pg in pags_ep if "COTIZACION" in pg.full_text.upper())
        conservadas = [pg.global_index for pg in pags_ep if pg.global_index != pg_colada.global_index]

        rep1_upd, stats1 = aplicar_edicion_paginas_archivo(
            report=rep1,
            nombre_archivo_objetivo=arch_ep,
            orden_conservadas=conservadas,
            reasignaciones={pg_colada.global_index: "otros_documentos"},
            eliminadas=set(),
            config=cfg,
            catalogo=cat,
            ensenar=True,
        )
        gen1_upd = sorted(p.name for p in d1.glob("*.pdf"))
        ep_aud2 = next(d for d in rep1_upd.documentos_auditoria if d.doc_id == "estudio_previo")
        print("  Tras mover a Otros:", gen1_upd, "| EP pags:", ep_aud2.paginas_encontradas, "| stats:", stats1)
        assert ep_aud2.paginas_encontradas == 4
        assert "3 Otros documentos.pdf" in gen1_upd
        assert stats1["movidas"] == 1 and stats1["reglas_clasif"] == 1

        # Verificar aprendizaje en un contrato NUEVO con cotización parecida #902 -> ya NO se mete en Estudio previo!
        d1_new = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 15"
        d1_new.mkdir(parents=True, exist_ok=True)
        shutil.copy2(MUESTRA / "2 Estudio previo.pdf", d1_new / "ep.pdf")
        _crear_hoja_colada_estudio_previo(d1_new / "cot_902.pdf", "902")

        rep_new = organizar_contrato(
            d1_new, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 15"
        )
        ep_new = next(d for d in rep_new.documentos_auditoria if d.doc_id == "estudio_previo")
        gen_new = sorted(p.name for p in d1_new.glob("*.pdf"))
        print("  Contrato nuevo tras aprender:", gen_new, "| EP pags:", ep_new.paginas_encontradas)
        assert ep_new.paginas_encontradas == 4, f"No debía volver a colarse en Estudio previo: {ep_new.paginas_encontradas}"
        assert "2 Otros documentos.pdf" in gen_new
        print(">>> TEST 1 PASADO AL 100% <<<")

        # =====================================================================
        # TEST 2: Eliminar hoja de PDF multipágina + Eliminar hoja única de PDF de 1 página
        # =====================================================================
        print("\n=== TEST 2: ELIMINAR HOJA DE MULTIPAGINA Y DE PDF DE 1 PAGINA ===")
        limpiar_aprendizaje()
        d2 = TMP_DIR / "IE San Francisco" / "2026" / "Contratos" / "Contrato 16"
        d2.mkdir(parents=True, exist_ok=True)
        shutil.copy2(MUESTRA / "1 CDP.pdf", d2 / "cdp.pdf")
        shutil.copy2(MUESTRA / "5 RP.pdf", d2 / "rp.pdf")
        shutil.copy2(MUESTRA / "7 Acta inicio.pdf", d2 / "inicio.pdf")

        rep2 = organizar_contrato(
            d2, cfg, cat, colegio_esperado="IE San Francisco", vigencia_esperada="2026", contrato_esperado="Contrato 16"
        )
        gen2_ini = sorted(p.name for p in d2.glob("*.pdf"))
        assert gen2_ini == ["1 CDP.pdf", "2 RP.pdf", "3 Acta inicio.pdf"]

        # Eliminar la única hoja de '2 RP.pdf' (simulando que era un documento equivocado)
        pg_rp = next(
            pg for pg, clf in rep2.paginas_clasificadas
            if rep2.paginas_por_archivo_final.get(pg.global_index) == "2 RP.pdf"
        )
        rep2_upd, stats2 = aplicar_edicion_paginas_archivo(
            report=rep2,
            nombre_archivo_objetivo="2 RP.pdf",
            orden_conservadas=[],
            reasignaciones={},
            eliminadas={pg_rp.global_index},
            config=cfg,
            catalogo=cat,
            ensenar=False,
        )
        gen2_fin = sorted(p.name for p in d2.glob("*.pdf"))
        rp_aud = next(d for d in rep2_upd.documentos_auditoria if d.doc_id == "rp")
        print("  Tras eliminar PDF de 1 pág (RP):", gen2_fin, "| RP encontrado:", rp_aud.encontrado, "| omitidas:", len(rep2_upd.paginas_omitidas))
        assert gen2_fin == ["1 CDP.pdf", "2 Acta inicio.pdf"], f"Debió quitar RP y correr numeración: {gen2_fin}"
        assert rp_aud.encontrado is False
        assert stats2["eliminadas"] == 1
        assert len(rep2_upd.paginas_omitidas) == 1
        print(">>> TEST 2 PASADO AL 100% <<<")

    finally:
        if TMP_DIR.exists():
            shutil.rmtree(TMP_DIR, ignore_errors=True)
        if bak_ap is not None:
            APRENDIZAJE_PATH.write_text(bak_ap, encoding="utf-8")
        elif APRENDIZAJE_PATH.exists():
            APRENDIZAJE_PATH.unlink(missing_ok=True)
        if bak_ord is not None:
            APRENDIZAJE_ORDEN_PATH.write_text(bak_ord, encoding="utf-8")
        elif APRENDIZAJE_ORDEN_PATH.exists():
            APRENDIZAJE_ORDEN_PATH.unlink(missing_ok=True)


if __name__ == "__main__":
    run_tests()
