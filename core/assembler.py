"""Ensamblador de PDFs sin pérdida de calidad con PyMuPDF (soporta múltiples egresos y fotos sueltas)."""

from __future__ import annotations

from pathlib import Path

import cv2
import pymupdf as fitz

from core.classifier import ClassificationResult
from core.pdf_processor import PageInfo
from core.scanner import listar_archivos_entrada_en_carpeta


def ensamblar_pdfs_contrato(
    carpeta_contrato: Path,
    archivos_a_generar: list[tuple[str, str, list[tuple[PageInfo, ClassificationResult]]]],
    limpiar_carpeta_destino: bool = True,
) -> list[dict]:
    """
    Reconstruye cada documento como PDF independiente:
    - Si la página viene de un PDF: se copia sin pérdida de calidad y se aplica su rotación.
    - Si la página viene de una foto suelta (.jpg/.png/etc.): se inserta ya enderezada como página PDF.

    NOTA: Siempre genera y ordena los documentos encontrados incluso si les faltan hojas o firmas.
    Solo limpia los archivos previos de `carpeta_contrato` cuando los orígenes están respaldados en `_originales/`.
    """
    dir_originales = carpeta_contrato / "_originales"
    fuentes_en_carpeta_principal = any(
        page.source_pdf.parent.resolve() == carpeta_contrato.resolve()
        for _, _, items in archivos_a_generar
        for page, _ in items
    )

    temporales: list[tuple[Path, Path, str, int, int]] = []
    docs_abiertos: dict[Path, fitz.Document] = {}

    try:
        for doc_id, nombre_archivo, items in archivos_a_generar:
            if not items:
                continue
            destino_final = carpeta_contrato / nombre_archivo
            destino_tmp = carpeta_contrato / f".__tmp__{nombre_archivo}"

            out_doc = fitz.open()
            rotadas = 0
            try:
                for page_info, _ in items:
                    if page_info.source_is_image and page_info.image_bgr is not None:
                        # Exportar la foto ya enderezada como página PDF tamaño carta proporcional
                        img_h, img_w = page_info.image_bgr.shape[:2]
                        width_pt = 595.0
                        height_pt = width_pt * (float(img_h) / max(1.0, float(img_w)))
                        ok, jpg_buf = cv2.imencode(
                            ".jpg", page_info.image_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 92]
                        )
                        if ok:
                            new_pg = out_doc.new_page(width=width_pt, height=height_pt)
                            new_pg.insert_image(new_pg.rect, stream=jpg_buf.tobytes())
                            if page_info.rotation_applied % 360 != 0:
                                rotadas += 1
                    else:
                        src_path = page_info.source_pdf
                        if src_path not in docs_abiertos:
                            docs_abiertos[src_path] = fitz.open(src_path)
                        src_doc = docs_abiertos[src_path]

                        out_doc.insert_pdf(
                            src_doc,
                            from_page=page_info.source_page_index,
                            to_page=page_info.source_page_index,
                        )
                        inserted_page = out_doc[-1]
                        if page_info.rotation_applied % 360 != 0:
                            nueva_rot = (inserted_page.rotation + page_info.rotation_applied) % 360
                            inserted_page.set_rotation(nueva_rot)
                            rotadas += 1

                if len(out_doc) > 0:
                    out_doc.save(destino_tmp, garbage=3, deflate=True)
                    temporales.append((destino_tmp, destino_final, doc_id, len(out_doc), rotadas))
            finally:
                out_doc.close()
    finally:
        for d in docs_abiertos.values():
            d.close()

    if limpiar_carpeta_destino and dir_originales.exists() and not fuentes_en_carpeta_principal:
        for arch_viejo in listar_archivos_entrada_en_carpeta(carpeta_contrato):
            if not arch_viejo.name.startswith(".__tmp__"):
                try:
                    arch_viejo.unlink()
                except OSError:
                    pass

    generados: list[dict] = []
    for tmp_path, final_path, doc_id, num_paginas, rotadas in temporales:
        if final_path.exists():
            final_path.unlink()
        tmp_path.replace(final_path)
        generados.append(
            {
                "doc_id": doc_id,
                "nombre_archivo": final_path.name,
                "ruta": str(final_path),
                "paginas": num_paginas,
                "paginas_rotadas": rotadas,
            }
        )

    return generados
