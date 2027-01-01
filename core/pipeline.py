"""Orquestador principal del proceso híbrido de organización y auditoría de un contrato."""

from __future__ import annotations

import re
import shutil
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from core.assembler import ensamblar_pdfs_contrato
from core.classifier import (
    ClassificationResult,
    _construir_resultado_por_id,
    clasificar_pagina_local,
    deduplicar_otros_documentos,
    deduplicar_paginas_documento,
    dividir_instancias_multiples,
    ordenar_paginas_documento,
    reverificar_secciones_faltantes_con_rapidocr,
)
from core.history_manager import registrar_en_historial
from core.learning_manager import (
    obtener_etiquetas_aprendidas_firma,
    obtener_umbral_tinta_aprendido,
    registrar_aprendizaje_firma,
    registrar_aprendizaje_orden,
    registrar_correccion,
)
from core.ollama_fallback import (
    clasificar_pagina_con_ollama,
    verificar_conexion_ollama,
    verificar_firma_con_ollama,
)
from core.pdf_processor import PageInfo, extract_pages_from_files
from core.scanner import (
    CARPETA_ORIGINALES,
    es_archivo_imagen,
    listar_archivos_entrada_en_carpeta,
    listar_archivos_no_soportados,
    preparar_entrada_y_respaldo,
    verificar_archivos_accesibles,
)
from core.signature_checker import SignatureCheckResult, verificar_firma_en_pagina
from core.validator import (
    ContractReport,
    evaluar_documento,
    validar_contexto_contrato,
    validar_valores_egresos_vs_contrato,
)


def organizar_contrato(
    carpeta_contrato: Path,
    config: dict[str, Any],
    catalogo: dict[str, Any],
    usar_originales: bool = False,
    colegio_esperado: str | None = None,
    vigencia_esperada: str | None = None,
    contrato_esperado: str | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> ContractReport:
    """
    Ejecuta el flujo completo sobre una carpeta de contrato:
    1. Verifica que no existan PDFs con contraseña o dañados (si hay, aborta con alerta sin tocar nada).
    2. Respalda PDFs y fotos (.jpg/.png/etc.) en `_originales/`.
    3. Omite hojas estrictamente 100% en blanco, lee texto nativo o OCR rápido y endereza rotaciones.
    4. Valida por OCR colegio, vigencia y número de contrato (solo warning, no detiene).
    5. Clasifica localmente y recurre a Ollama SOLO en páginas dudosas.
    6. Ordena páginas por secciones y separa múltiples egresos (#9, #10, #11) sin correr numeración.
    7. Verifica firmas con OpenCV en cada documento/instancia (+ Ollama SOLO en firmas dudosas).
    8. Ensambla los PDFs finales (exportando fotos como PDF), incluso si faltan hojas o firmas.
    9. Genera checklist de los 13 documentos y guarda resumen JSON + HTML.
    """
    t0 = time.time()

    def notificar(progreso: float, mensaje: str) -> None:
        if progress_callback:
            progress_callback(min(1.0, max(0.0, progreso)), mensaje)

    notificar(0.03, "Verificando archivos y respaldando originales...")
    archivos_no_sop = [p.name for p in listar_archivos_no_soportados(carpeta_contrato)]
    archivos_entrada, _, errores_acceso = preparar_entrada_y_respaldo(
        carpeta_contrato, usar_originales=usar_originales
    )

    if errores_acceso:
        return ContractReport(
            carpeta_contrato=str(carpeta_contrato),
            fecha_proceso=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            pdfs_entrada=[],
            total_paginas_entrada=0,
            documentos_auditoria=[],
            otros_documentos_paginas=0,
            otros_documentos_archivo=None,
            paginas_rotadas_total=0,
            llamadas_ollama_clasificacion=0,
            llamadas_ollama_firmas=0,
            ollama_estado="Proceso detenido por archivo inaccesible",
            duracion_segundos=time.time() - t0,
            archivos_no_soportados=archivos_no_sop,
            errores=errores_acceso,
        )

    if not archivos_entrada:
        msg_no_sop = (
            f" Se encontraron archivos no soportados: {', '.join(archivos_no_sop)}."
            if archivos_no_sop
            else ""
        )
        return ContractReport(
            carpeta_contrato=str(carpeta_contrato),
            fecha_proceso=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            pdfs_entrada=[],
            total_paginas_entrada=0,
            documentos_auditoria=[],
            otros_documentos_paginas=0,
            otros_documentos_archivo=None,
            paginas_rotadas_total=0,
            llamadas_ollama_clasificacion=0,
            llamadas_ollama_firmas=0,
            ollama_estado="Sin archivos para procesar",
            duracion_segundos=time.time() - t0,
            archivos_no_soportados=archivos_no_sop,
            errores=[
                "No se encontraron archivos PDF ni fotos (.jpg/.png) dentro de la carpeta seleccionada."
                + msg_no_sop
            ],
        )

    fotos_convertidas = sum(1 for a in archivos_entrada if es_archivo_imagen(a))

    ollama_habilitado = bool(config.get("ollama_habilitado", True))
    ollama_url = str(config.get("ollama_url", "http://localhost:11434"))
    ollama_modelo = str(config.get("ollama_modelo", "gemma3:4b"))
    ollama_timeout = int(config.get("ollama_timeout_segundos", 180))
    ollama_para_clasif = bool(config.get("usar_ollama_para_clasificacion_dudosa", True))
    ollama_para_firmas = bool(config.get("usar_ollama_para_firmas_dudosas", True))

    ollama_activo = False
    if ollama_habilitado:
        ollama_activo, ollama_estado, _ = verificar_conexion_ollama(ollama_url, ollama_modelo)
    else:
        ollama_estado = "Desactivado en configuración (modo 100% OCR + OpenCV)"

    # Paso 1: Extraer páginas, descartar 100% en blanco, leer texto/OCR y enderezar rotaciones
    dpi = int(config.get("dpi_ocr", 150))

    def _cb_ocr(actual: int, total: int, msg: str) -> None:
        frac = 0.05 + 0.55 * (actual / max(1, total))
        notificar(frac, msg)

    pages, paginas_en_blanco = extract_pages_from_files(
        archivos_entrada, dpi=dpi, progress_callback=_cb_ocr
    )

    # Paso 1.5: Validar por OCR colegio, vigencia y número de contrato (solo warning)
    notificar(0.62, "Verificando colegio, vigencia y número de contrato...")
    validacion_ctx = validar_contexto_contrato(
        pages=pages,
        carpeta_contrato=carpeta_contrato,
        colegio_esperado=colegio_esperado,
        vigencia_esperada=vigencia_esperada,
        contrato_esperado=contrato_esperado,
    )

    # Paso 2: Clasificar cada página localmente (+ Ollama solo si dudosa)
    notificar(0.65, "Clasificando páginas contra el catálogo de 13 documentos...")
    umbral_conf = float(config.get("umbral_confianza_clasificacion", 0.65))
    clasificadas: list[tuple[PageInfo, ClassificationResult]] = []
    llamadas_ollama_clasif = 0

    for idx, page in enumerate(pages):
        clf = clasificar_pagina_local(
            page,
            catalogo,
            umbral_confianza=umbral_conf,
            colegio=colegio_esperado or "",
        )
        if clf.dudosa and ollama_activo and ollama_para_clasif:
            notificar(
                0.65 + 0.10 * ((idx + 1) / max(1, len(pages))),
                f"Consultando Ollama para página dudosa ({page.source_pdf.name} pág. {page.source_page_index + 1})...",
            )
            clf = clasificar_pagina_con_ollama(
                page,
                clf,
                catalogo,
                ollama_url,
                ollama_modelo,
                timeout=ollama_timeout,
                colegio=colegio_esperado or "",
            )
            llamadas_ollama_clasif += 1
        clasificadas.append((page, clf))

    return _ensamblar_y_auditar_desde_clasificaciones(
        carpeta_contrato=carpeta_contrato,
        clasificadas=clasificadas,
        config=config,
        catalogo=catalogo,
        pdfs_entrada=[p.name for p in archivos_entrada],
        archivos_no_sop=archivos_no_sop,
        paginas_en_blanco=paginas_en_blanco,
        fotos_convertidas=fotos_convertidas,
        validacion_ctx=validacion_ctx,
        ollama_activo=ollama_activo,
        ollama_estado=ollama_estado,
        llamadas_ollama_clasif=llamadas_ollama_clasif,
        contrato_esperado=contrato_esperado,
        t0=t0,
        notificar=notificar,
        registrar_historial=True,
    )


def _renombrar_con_numero_carpeta(nombre_archivo_base: str, num_carpeta: int) -> str:
    """Reemplaza el número oficial inicial del archivo por el número consecutivo real en la carpeta."""
    sin_num = re.sub(r"^\d+\s+", "", nombre_archivo_base.strip())
    return f"{num_carpeta} {sin_num}"


def _ensamblar_y_auditar_desde_clasificaciones(
    carpeta_contrato: Path,
    clasificadas: list[tuple[PageInfo, ClassificationResult]],
    config: dict[str, Any],
    catalogo: dict[str, Any],
    pdfs_entrada: list[str],
    archivos_no_sop: list[str],
    paginas_en_blanco: int,
    fotos_convertidas: int,
    validacion_ctx: Any,
    ollama_activo: bool,
    ollama_estado: str,
    llamadas_ollama_clasif: int,
    contrato_esperado: str | None,
    t0: float,
    notificar: Callable[[float, str], None],
    registrar_historial: bool = True,
    orden_manual_por_doc: dict[str, list[int]] | None = None,
    omitidas_iniciales: list[tuple[PageInfo, str]] | None = None,
) -> ContractReport:
    """Agrupa, numera múltiples egresos (#9/#10/#11), verifica firmas, ensambla PDFs y construye ContractReport."""
    ollama_url = str(config.get("ollama_url", "http://localhost:11434"))
    ollama_modelo = str(config.get("ollama_modelo", "gemma3:4b"))
    ollama_timeout = int(config.get("ollama_timeout_segundos", 180))
    ollama_para_firmas = bool(config.get("usar_ollama_para_firmas_dudosas", True))

    # Paso 3: Agrupar por documento, ordenar páginas y separar múltiples egresos (#9, #10, #11)
    notificar(0.76, "Ordenando páginas y detectando múltiples egresos...")
    grupos_raw: dict[str, list[tuple[PageInfo, ClassificationResult]]] = defaultdict(list)
    for page, clf in clasificadas:
        grupos_raw[clf.doc_id].append((page, clf))

    advertencias_generales: list[str] = []
    if archivos_no_sop:
        advertencias_generales.append(
            f"Hay {len(archivos_no_sop)} archivo(s) no soportado(s) en la carpeta que no fueron procesados: "
            f"{', '.join(archivos_no_sop)}."
        )
    if paginas_en_blanco > 0:
        advertencias_generales.append(
            f"Se omitieron automáticamente {paginas_en_blanco} página(s) 100% en blanco."
        )

    instancias_por_doc: dict[str, list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]]] = {}
    archivos_a_generar: list[tuple[str, str, list[tuple[PageInfo, ClassificationResult]]]] = []
    paginas_por_archivo_final: dict[int, str] = {}
    paginas_omitidas: list[tuple[PageInfo, str]] = list(omitidas_iniciales or [])
    num_carpeta = 0

    for doc_spec in catalogo["documentos"]:
        doc_id = doc_spec["id"]
        raw_items = grupos_raw.get(doc_id, [])
        if not raw_items:
            instancias_por_doc[doc_id] = []
            continue

        num_carpeta += 1
        if doc_spec.get("permite_multiples", False):
            instancias_raw, advs = dividir_instancias_multiples(doc_spec, raw_items)
            advertencias_generales.extend(advs)
        else:
            dedup_items, advs = deduplicar_paginas_documento(
                doc_spec, raw_items, omitidas_out=paginas_omitidas
            )
            advertencias_generales.extend(advs)
            if orden_manual_por_doc and doc_id in orden_manual_por_doc:
                orden_pref = {g: i for i, g in enumerate(orden_manual_por_doc[doc_id])}
                ordenados = sorted(
                    dedup_items,
                    key=lambda it: (0, orden_pref[it[0].global_index])
                    if it[0].global_index in orden_pref
                    else (1, it[0].global_index),
                )
            else:
                ordenados = ordenar_paginas_documento(
                    dedup_items,
                    doc_spec=doc_spec,
                    colegio=str(getattr(validacion_ctx, "colegio_esperado", "") or ""),
                )
            instancias_raw = [(doc_spec["nombre_archivo"], ordenados)]

        # Correr la numeración consecutivamente en los archivos de la carpeta si faltan documentos previos
        instancias = [
            (_renombrar_con_numero_carpeta(nombre_arch, num_carpeta), inst_items)
            for nombre_arch, inst_items in instancias_raw
        ]

        instancias_por_doc[doc_id] = instancias
        for nombre_arch, inst_items in instancias:
            archivos_a_generar.append((doc_id, nombre_arch, inst_items))
            for pg, _ in inst_items:
                paginas_por_archivo_final[pg.global_index] = nombre_arch

    # Agrupar y deduplicar Otros documentos (siempre al final de la numeración consecutiva)
    otros_id = catalogo["otros_documentos"]["id"]
    otros_raw = sorted(grupos_raw.get(otros_id, []), key=lambda x: x[0].global_index)
    otros_items, advs_otros = deduplicar_otros_documentos(
        otros_raw, omitidas_out=paginas_omitidas
    )
    if orden_manual_por_doc and otros_id in orden_manual_por_doc and otros_items:
        orden_pref_o = {g: i for i, g in enumerate(orden_manual_por_doc[otros_id])}
        otros_items = sorted(
            otros_items,
            key=lambda it: (0, orden_pref_o[it[0].global_index])
            if it[0].global_index in orden_pref_o
            else (1, it[0].global_index),
        )
    advertencias_generales.extend(advs_otros)
    otros_arch_final: str | None = None
    if otros_items:
        num_carpeta += 1
        otros_arch_final = _renombrar_con_numero_carpeta(
            catalogo["otros_documentos"]["nombre_archivo"], num_carpeta
        )
        archivos_a_generar.append((otros_id, otros_arch_final, otros_items))
        for pg, _ in otros_items:
            paginas_por_archivo_final[pg.global_index] = otros_arch_final

    # Cuadre financiero: suma de egresos (#11) vs valor del contrato
    validacion_fin = validar_valores_egresos_vs_contrato(instancias_por_doc)

    # Coherencia entre #9 (Acta recibido), #10 (Orden de pago) y #11 (Egreso)
    n_rec = len(instancias_por_doc.get("acta_recibido", []))
    n_ord = len(instancias_por_doc.get("orden_pago", []))
    n_egr = len(instancias_por_doc.get("egreso", []))
    if max(n_rec, n_ord, n_egr) > 1 and len({n_rec, n_ord, n_egr}) > 1:
        advertencias_generales.append(
            f"Cantidad desigual en documentos de pago/egreso: se encontraron "
            f"{n_rec} Acta(s) de recibido a satisfacción, {n_ord} Orden(es) de pago y {n_egr} Egreso(s). "
            "Revisa si falta alguno de los soportes de algún pago."
        )

    # Paso 4: Verificar firmas con OpenCV en CADA documento e instancia (+ Ollama solo si dudosa)
    notificar(0.80, "Verificando firmas con OpenCV...")
    llamadas_ollama_firmas = 0
    auditorias: list[Any] = []

    colegio_ctx = str(getattr(validacion_ctx, "colegio_esperado", "") or "")
    for doc_spec in catalogo["documentos"]:
        doc_id = doc_spec["id"]
        instancias = instancias_por_doc.get(doc_id, [])
        firmas_doc: list[SignatureCheckResult] = []

        for nombre_arch, inst_items in instancias:
            if not inst_items:
                continue
            ultima_pagina_info, _ = inst_items[-1]
            num_pag_doc = len(inst_items)

            for firma_spec in doc_spec.get("firmas", []):
                rol_f = str(firma_spec["rol"])
                etq_ap = obtener_etiquetas_aprendidas_firma(rol_f, doc_id, colegio=colegio_ctx)
                umb_ap = obtener_umbral_tinta_aprendido(rol_f, doc_id, colegio=colegio_ctx)
                sig_res = verificar_firma_en_pagina(
                    page=ultima_pagina_info,
                    doc_id=doc_id,
                    doc_archivo=nombre_arch,
                    firma_spec=firma_spec,
                    pagina_documento=num_pag_doc,
                    etiquetas_extra=etq_ap,
                    umbral_tinta_personalizado=umb_ap,
                )
                if sig_res.estado == "DUDOSO" and ollama_activo and ollama_para_firmas:
                    notificar(
                        0.85,
                        f"Confirmando firma dudosa con Ollama ({nombre_arch} - {sig_res.rol})...",
                    )
                    sig_res = verificar_firma_con_ollama(
                        sig_res, ollama_url, ollama_modelo, timeout=ollama_timeout
                    )
                    llamadas_ollama_firmas += 1
                firmas_doc.append(sig_res)

        reverificar_secciones_faltantes_con_rapidocr(doc_spec, instancias)
        auditorias.append(
            evaluar_documento(
                doc_spec,
                instancias,
                firmas_doc,
                contrato_esperado=getattr(validacion_ctx, "contrato_esperado", None),
            )
        )

    # Paso 5: Ensamblar los PDFs finales sin pérdida (incluso si algún doc tiene faltantes o le falta firma)
    notificar(0.92, "Generando PDFs organizados y renombrados...")
    ensamblar_pdfs_contrato(
        carpeta_contrato=carpeta_contrato,
        archivos_a_generar=archivos_a_generar,
        limpiar_carpeta_destino=True,
    )

    # Paso 6: Construir reporte para pantalla (NO se guardan archivos resumen en la carpeta del contrato)
    notificar(0.97, "Generando checklist y resumen de revisión...")
    pages = [p for p, _ in clasificadas]
    rotadas_total = sum(1 for p in pages if p.rotation_applied % 360 != 0)

    report = ContractReport(
        carpeta_contrato=str(carpeta_contrato),
        fecha_proceso=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        pdfs_entrada=pdfs_entrada,
        total_paginas_entrada=len(pages),
        documentos_auditoria=auditorias,
        otros_documentos_paginas=len(otros_items),
        otros_documentos_archivo=otros_arch_final,
        paginas_rotadas_total=rotadas_total,
        llamadas_ollama_clasificacion=llamadas_ollama_clasif,
        llamadas_ollama_firmas=llamadas_ollama_firmas,
        ollama_estado=ollama_estado,
        paginas_en_blanco_omitidas=paginas_en_blanco,
        fotos_convertidas=fotos_convertidas,
        duracion_segundos=time.time() - t0,
        validacion_contexto=validacion_ctx,
        validacion_financiera=validacion_fin,
        archivos_no_soportados=archivos_no_sop,
        advertencias_generales=advertencias_generales,
        paginas_clasificadas=list(clasificadas),
        paginas_por_archivo_final=paginas_por_archivo_final,
        paginas_omitidas=paginas_omitidas,
    )

    # Registrar en historial ligero local (meramente informativo, no cambia estado de carpetas)
    if registrar_historial:
        try:
            tot_ob = len(report.documentos_obligatorios)
            ok_ob = len(report.documentos_ok)
            tiene_14 = any(d.numero == 14 and d.encontrado for d in report.documentos_auditoria)
            novs: list[str] = []
            if validacion_ctx.warning_colegio:
                novs.append("Colegio no coincide")
            if validacion_ctx.warning_vigencia:
                novs.append("Vigencia no coincide")
            if validacion_ctx.warning_contrato:
                novs.append("N° contrato no coincide/mezclado")
            if validacion_fin.estado == "NO_CUADRA":
                novs.append("Egresos no cuadran con valor contrato")
            if archivos_no_sop:
                novs.append(f"{len(archivos_no_sop)} archivo(s) no soportado(s)")
            if report.documentos_faltantes:
                novs.append(f"{len(report.documentos_faltantes)} faltante(s)")
            if report.documentos_con_alerta_paginas:
                novs.append(f"{len(report.documentos_con_alerta_paginas)} alerta(s) págs")
            if report.alertas_firmas:
                novs.append(f"{len(report.alertas_firmas)} alerta(s) firmas")
            estado_hist = "Completo" if (ok_ob == tot_ob and not novs) else "Con novedades"
            registrar_en_historial(
                fecha=report.fecha_proceso,
                colegio=validacion_ctx.colegio_esperado or "",
                vigencia=validacion_ctx.vigencia_esperada or "",
                contrato=contrato_esperado or carpeta_contrato.name,
                carpeta=str(carpeta_contrato),
                estado=estado_hist,
                resumen_checklist=f"{ok_ob}/{tot_ob}",
                tiene_doc_14=tiene_14,
                novedades=" | ".join(novs) if novs else "Sin novedades",
                duracion_segundos=report.duracion_segundos,
            )
        except Exception:
            pass

    notificar(1.0, "¡Proceso completado!")
    return report


def _asegurar_fuentes_respaldadas(
    carpeta_contrato: Path,
    clasificadas: list[tuple[PageInfo, ClassificationResult]],
) -> None:
    """
    Si alguna página apunta a un archivo que vive directamente dentro de `carpeta_contrato`
    (por ejemplo al cargar un contrato desde Historial), crea un respaldo en `_originales/`
    y redirige `page.source_pdf` a esa copia antes de re-ensamblar y limpiar la carpeta.
    """
    carp_res = carpeta_contrato.resolve()
    archivos_en_raiz: list[Path] = []
    vistos: set[Path] = set()
    for pg, _ in clasificadas:
        try:
            src_res = pg.source_pdf.resolve()
            if src_res.parent == carp_res and src_res not in vistos and pg.source_pdf.exists():
                vistos.add(src_res)
                archivos_en_raiz.append(pg.source_pdf)
        except OSError:
            continue

    if not archivos_en_raiz:
        return

    marca = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
    dir_respaldo = carpeta_contrato / CARPETA_ORIGINALES / f"respaldo_{marca}"
    dir_respaldo.mkdir(parents=True, exist_ok=True)
    mapa_nuevo: dict[Path, Path] = {}
    for orig in archivos_en_raiz:
        copia = dir_respaldo / orig.name
        shutil.copy2(orig, copia)
        mapa_nuevo[orig.resolve()] = copia

    for pg, _ in clasificadas:
        try:
            nuevo = mapa_nuevo.get(pg.source_pdf.resolve())
            if nuevo is not None:
                pg.source_pdf = nuevo
        except OSError:
            continue


def _inferir_doc_id_por_nombre_archivo(nombre_archivo: str, catalogo: dict[str, Any]) -> str | None:
    """
    Deduce el doc_id de un archivo ya organizado a partir de su nombre base,
    soportando numeración corrida cuando faltaron documentos previos (ej. '2 Orden de pago 1.pdf'
    o '15 Otros documentos.pdf' / '14 Otros documentos.pdf' / 'Otros documentos.pdf').
    """
    nom_low = nombre_archivo.strip().lower()
    # Quitar número inicial y extensión .pdf (y posible sufijo ' 1', ' 2' de múltiples instancias)
    stem = nom_low[:-4] if nom_low.endswith(".pdf") else nom_low
    stem_sin_num = re.sub(r"^\d+\s+", "", stem).strip()
    stem_sin_inst = re.sub(r"\s+\d+$", "", stem_sin_num).strip()

    otros_nom = str(catalogo["otros_documentos"]["nombre_archivo"]).strip().lower()
    otros_stem = otros_nom[:-4] if otros_nom.endswith(".pdf") else otros_nom
    otros_sin_num = re.sub(r"^\d+\s+", "", otros_stem).strip()
    if nom_low == otros_nom or stem_sin_num == otros_sin_num:
        return str(catalogo["otros_documentos"]["id"])

    for d in catalogo["documentos"]:
        base_arch = str(d["nombre_archivo"]).strip().lower()
        base_stem = base_arch[:-4] if base_arch.endswith(".pdf") else base_arch
        base_sin_num = re.sub(r"^\d+\s+", "", base_stem).strip()
        if stem_sin_num == base_sin_num or (d.get("permite_multiples", False) and stem_sin_inst == base_sin_num):
            return str(d["id"])
    return None


def cargar_reporte_desde_carpeta_organizada(
    carpeta_contrato: Path,
    config: dict[str, Any],
    catalogo: dict[str, Any],
    colegio_esperado: str | None = None,
    vigencia_esperada: str | None = None,
    contrato_esperado: str | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> ContractReport:
    """
    Carga en solo lectura las páginas de un contrato ya organizado (p. ej. elegido desde Historial)
    sin modificar archivos ni crear respaldos todavía, para revisar miniaturas y reasignar páginas.
    """
    t0 = time.time()

    def notificar(progreso: float, mensaje: str) -> None:
        if progress_callback:
            progress_callback(min(1.0, max(0.0, progreso)), mensaje)

    notificar(0.05, "Leyendo archivos actuales de la carpeta…")
    archivos_actuales = listar_archivos_entrada_en_carpeta(carpeta_contrato)
    archivos_no_sop = [p.name for p in listar_archivos_no_soportados(carpeta_contrato)]

    errores_acceso = verificar_archivos_accesibles(archivos_actuales)
    if errores_acceso:
        return ContractReport(
            carpeta_contrato=str(carpeta_contrato),
            fecha_proceso=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            pdfs_entrada=[],
            total_paginas_entrada=0,
            documentos_auditoria=[],
            otros_documentos_paginas=0,
            otros_documentos_archivo=None,
            paginas_rotadas_total=0,
            llamadas_ollama_clasificacion=0,
            llamadas_ollama_firmas=0,
            ollama_estado="Lectura detenida por archivo inaccesible",
            duracion_segundos=time.time() - t0,
            archivos_no_soportados=archivos_no_sop,
            errores=errores_acceso,
        )

    if not archivos_actuales:
        return ContractReport(
            carpeta_contrato=str(carpeta_contrato),
            fecha_proceso=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            pdfs_entrada=[],
            total_paginas_entrada=0,
            documentos_auditoria=[],
            otros_documentos_paginas=0,
            otros_documentos_archivo=None,
            paginas_rotadas_total=0,
            llamadas_ollama_clasificacion=0,
            llamadas_ollama_firmas=0,
            ollama_estado="Carpeta vacía",
            duracion_segundos=time.time() - t0,
            archivos_no_soportados=archivos_no_sop,
            errores=["La carpeta ya no contiene archivos PDF ni fotos para cargar."],
        )

    dpi = int(config.get("dpi_ocr", 150))

    def _cb_ocr(actual: int, total: int, msg: str) -> None:
        notificar(0.10 + 0.65 * (actual / max(1, total)), msg)

    pages, paginas_en_blanco = extract_pages_from_files(
        archivos_actuales, dpi=dpi, progress_callback=_cb_ocr
    )

    validacion_ctx = validar_contexto_contrato(
        pages=pages,
        carpeta_contrato=carpeta_contrato,
        colegio_esperado=colegio_esperado,
        vigencia_esperada=vigencia_esperada,
        contrato_esperado=contrato_esperado,
    )

    umbral_conf = float(config.get("umbral_confianza_clasificacion", 0.65))
    clasificadas: list[tuple[PageInfo, ClassificationResult]] = []
    paginas_por_archivo: dict[int, str] = {}
    grupos_instancias: dict[str, dict[str, list[tuple[PageInfo, ClassificationResult]]]] = defaultdict(
        lambda: defaultdict(list)
    )

    for pg in pages:
        inferred = _inferir_doc_id_por_nombre_archivo(pg.source_pdf.name, catalogo)
        if inferred is not None:
            clf = _construir_resultado_por_id(
                page=pg,
                doc_id=inferred,
                catalogo=catalogo,
                confianza=1.0,
                metodo="archivo_organizado",
                razon=f"Cargado desde {pg.source_pdf.name}",
                dudosa=False,
            )
            arch_actual = pg.source_pdf.name
        else:
            clf = clasificar_pagina_local(
                pg, catalogo, umbral_confianza=umbral_conf, colegio=colegio_esperado or ""
            )
            arch_actual = clf.nombre_archivo
        clasificadas.append((pg, clf))
        paginas_por_archivo[pg.global_index] = arch_actual
        grupos_instancias[clf.doc_id][arch_actual].append((pg, clf))

    instancias_por_doc: dict[str, list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]]] = {}
    auditorias: list[Any] = []
    for doc_spec in catalogo["documentos"]:
        did = doc_spec["id"]
        inst_map = grupos_instancias.get(did, {})
        instancias = sorted(inst_map.items(), key=lambda kv: kv[0])
        instancias_por_doc[did] = instancias

        firmas_doc: list[SignatureCheckResult] = []
        for nombre_arch, inst_items in instancias:
            if not inst_items:
                continue
            ultima_pag, _ = inst_items[-1]
            for firma_spec in doc_spec.get("firmas", []):
                rol_f = str(firma_spec["rol"])
                etq_ap = obtener_etiquetas_aprendidas_firma(rol_f, did, colegio=colegio_esperado or "")
                umb_ap = obtener_umbral_tinta_aprendido(rol_f, did, colegio=colegio_esperado or "")
                firmas_doc.append(
                    verificar_firma_en_pagina(
                        page=ultima_pag,
                        doc_id=did,
                        doc_archivo=nombre_arch,
                        firma_spec=firma_spec,
                        pagina_documento=len(inst_items),
                        etiquetas_extra=etq_ap,
                        umbral_tinta_personalizado=umb_ap,
                    )
                )
        reverificar_secciones_faltantes_con_rapidocr(doc_spec, instancias)
        auditorias.append(
            evaluar_documento(
                doc_spec,
                instancias,
                firmas_doc,
                contrato_esperado=getattr(validacion_ctx, "contrato_esperado", None),
            )
        )

    otros_id = catalogo["otros_documentos"]["id"]
    otros_map = grupos_instancias.get(otros_id, {})
    otros_pags = sum(len(v) for v in otros_map.values())
    otros_arch_cargado = next(iter(otros_map.keys()), None) if otros_pags > 0 else None
    validacion_fin = validar_valores_egresos_vs_contrato(instancias_por_doc)

    notificar(1.0, "Contrato cargado.")
    return ContractReport(
        carpeta_contrato=str(carpeta_contrato),
        fecha_proceso=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        pdfs_entrada=[p.name for p in archivos_actuales],
        total_paginas_entrada=len(pages),
        documentos_auditoria=auditorias,
        otros_documentos_paginas=otros_pags,
        otros_documentos_archivo=otros_arch_cargado,
        paginas_rotadas_total=0,
        llamadas_ollama_clasificacion=0,
        llamadas_ollama_firmas=0,
        ollama_estado="Cargado desde historial para corrección",
        paginas_en_blanco_omitidas=paginas_en_blanco,
        fotos_convertidas=sum(1 for a in archivos_actuales if es_archivo_imagen(a)),
        duracion_segundos=time.time() - t0,
        validacion_contexto=validacion_ctx,
        validacion_financiera=validacion_fin,
        archivos_no_soportados=archivos_no_sop,
        advertencias_generales=[],
        paginas_clasificadas=clasificadas,
        paginas_por_archivo_final=paginas_por_archivo,
    )


def reorganizar_con_correcciones(
    report: ContractReport,
    correcciones: dict[int, str],
    config: dict[str, Any],
    catalogo: dict[str, Any],
    ensenar: bool = True,
) -> tuple[ContractReport, int]:
    """
    Aplica correcciones de clasificación elegidas por la usuaria sobre el contrato ya leído
    (sin repetir OCR), recalcula numeración de múltiples egresos (#9/#10/#11), firmas,
    cuadre financiero y re-ensambla todos los PDFs de la carpeta.

    Si `ensenar=True`, guarda cada corrección en `aprendizaje.json` para futuros contratos.
    Retorna `(nuevo_reporte, cantidad_reglas_aprendidas)`.
    """
    if not report.paginas_clasificadas or not correcciones:
        return report, 0

    t0 = time.time()
    carpeta_contrato = Path(report.carpeta_contrato)
    _asegurar_fuentes_respaldadas(carpeta_contrato, report.paginas_clasificadas)
    colegio = report.validacion_contexto.colegio_esperado or ""
    nuevas_clasif: list[tuple[PageInfo, ClassificationResult]] = []
    indices_presentes: set[int] = set()
    aprendidas = 0

    for page, clf in report.paginas_clasificadas:
        indices_presentes.add(page.global_index)
        nuevo_doc_id = correcciones.get(page.global_index)
        if nuevo_doc_id and nuevo_doc_id != clf.doc_id:
            nuevo_clf = _construir_resultado_por_id(
                page=page,
                doc_id=nuevo_doc_id,
                catalogo=catalogo,
                confianza=1.0,
                metodo="correccion_usuario",
                razon=f"Corregido manualmente desde {clf.doc_id}",
                dudosa=False,
            )
            if ensenar:
                registrar_correccion(
                    page=page,
                    doc_id_correcto=nuevo_clf.doc_id,
                    doc_nombre_correcto=nuevo_clf.doc_nombre,
                    origen_doc_id=clf.doc_id,
                    colegio=colegio,
                )
                aprendidas += 1
            nuevas_clasif.append((page, nuevo_clf))
        else:
            nuevas_clasif.append((page, clf))

    # También permitir rescatar páginas que estaban en `paginas_omitidas`
    for page_om, motivo_om in report.paginas_omitidas:
        if page_om.global_index in indices_presentes:
            continue
        nuevo_doc_id = correcciones.get(page_om.global_index)
        if nuevo_doc_id:
            nuevo_clf = _construir_resultado_por_id(
                page=page_om,
                doc_id=nuevo_doc_id,
                catalogo=catalogo,
                confianza=1.0,
                metodo="correccion_usuario",
                razon=f"Página rescatada manualmente ({motivo_om})",
                dudosa=False,
            )
            if ensenar:
                registrar_correccion(
                    page=page_om,
                    doc_id_correcto=nuevo_clf.doc_id,
                    doc_nombre_correcto=nuevo_clf.doc_nombre,
                    origen_doc_id="omitida",
                    colegio=colegio,
                )
                aprendidas += 1
            nuevas_clasif.append((page_om, nuevo_clf))
            indices_presentes.add(page_om.global_index)

    ollama_hab = bool(config.get("ollama_habilitado", True))
    ollama_activo = False
    ollama_estado = report.ollama_estado
    if ollama_hab:
        ollama_activo, ollama_estado, _ = verificar_conexion_ollama(
            str(config.get("ollama_url", "http://localhost:11434")),
            str(config.get("ollama_modelo", "gemma3:4b")),
        )

    nuevo_report = _ensamblar_y_auditar_desde_clasificaciones(
        carpeta_contrato=carpeta_contrato,
        clasificadas=nuevas_clasif,
        config=config,
        catalogo=catalogo,
        pdfs_entrada=report.pdfs_entrada,
        archivos_no_sop=report.archivos_no_soportados,
        paginas_en_blanco=report.paginas_en_blanco_omitidas,
        fotos_convertidas=report.fotos_convertidas,
        validacion_ctx=report.validacion_contexto,
        ollama_activo=ollama_activo,
        ollama_estado=ollama_estado,
        llamadas_ollama_clasif=report.llamadas_ollama_clasificacion,
        contrato_esperado=report.validacion_contexto.contrato_esperado,
        t0=t0,
        notificar=lambda _p, _m: None,
        registrar_historial=True,
    )
    return nuevo_report, aprendidas


def confirmar_firma_en_reporte(
    report: ContractReport,
    doc_archivo: str,
    rol: str,
    pagina_documento: int,
    etiqueta_manual: str = "",
    ensenar: bool = True,
) -> tuple[ContractReport, str]:
    """
    Confirma manualmente que una firma marcada como SIN_FIRMA/DUDOSO sí existe en el documento.
    Actualiza el estado del reporte, el historial local y (si `ensenar=True`) guarda
    en `aprendizaje_firmas.json` las etiquetas nuevas o la sensibilidad de tinta tenue.
    """
    objetivo: SignatureCheckResult | None = None
    for d in report.documentos_auditoria:
        for f in d.firmas:
            if (
                f.doc_archivo == doc_archivo
                and f.rol == rol
                and f.pagina_documento == pagina_documento
                and f.estado != "FIRMADO"
            ):
                objetivo = f
                break
        if objetivo is not None:
            break

    if objetivo is None:
        return report, "No se encontró la alerta de firma seleccionada."

    pix_orig = objetivo.pixeles_tinta
    etq_candidatas = list(objetivo.etiquetas_candidatas_zona or [])
    if etiqueta_manual.strip():
        etq_candidatas.insert(0, etiqueta_manual.strip())

    objetivo.estado = "FIRMADO"
    objetivo.metodo = "confirmada_usuario"
    objetivo.detalle = "Firma confirmada manualmente por el usuario."

    msg_ap = "Firma confirmada en este contrato."
    if ensenar:
        # Si la usuaria escribió una etiqueta manual, priorizar esa; si no, guardar candidatas solo si no se había encontrado etiqueta
        etqs_a_guardar: list[str] = []
        if etiqueta_manual.strip():
            etqs_a_guardar.append(etiqueta_manual.strip())
        elif not objetivo.etiqueta_encontrada and etq_candidatas:
            etqs_a_guardar.extend(etq_candidatas[:3])

        _, msg_ap = registrar_aprendizaje_firma(
            rol=objetivo.rol,
            doc_id=objetivo.doc_id,
            colegio=report.validacion_contexto.colegio_esperado or "",
            etiquetas_nuevas=etqs_a_guardar,
            pixeles_tinta=pix_orig,
        )

    # Registrar estado actualizado en el historial local
    try:
        tot_ob = len(report.documentos_obligatorios)
        ok_ob = len(report.documentos_ok)
        tiene_14 = any(d.numero == 14 and d.encontrado for d in report.documentos_auditoria)
        vc = report.validacion_contexto
        novs: list[str] = []
        if vc.warning_colegio:
            novs.append("Colegio no coincide")
        if vc.warning_vigencia:
            novs.append("Vigencia no coincide")
        if vc.warning_contrato:
            novs.append("N° contrato no coincide/mezclado")
        if report.validacion_financiera.estado == "NO_CUADRA":
            novs.append("Egresos no cuadran con valor contrato")
        if report.archivos_no_soportados:
            novs.append(f"{len(report.archivos_no_soportados)} archivo(s) no soportado(s)")
        if report.documentos_faltantes:
            novs.append(f"{len(report.documentos_faltantes)} faltante(s)")
        if report.documentos_con_alerta_paginas:
            novs.append(f"{len(report.documentos_con_alerta_paginas)} alerta(s) págs")
        if report.alertas_firmas:
            novs.append(f"{len(report.alertas_firmas)} alerta(s) firmas")
        estado_hist = "Completo" if (ok_ob == tot_ob and not novs) else "Con novedades"
        registrar_en_historial(
            fecha=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            colegio=vc.colegio_esperado or "",
            vigencia=vc.vigencia_esperada or "",
            contrato=vc.contrato_esperado or Path(report.carpeta_contrato).name,
            carpeta=report.carpeta_contrato,
            estado=estado_hist,
            resumen_checklist=f"{ok_ob}/{tot_ob}",
            tiene_doc_14=tiene_14,
            novedades=" | ".join(novs) if novs else "Sin novedades",
            duracion_segundos=0.1,
        )
    except Exception:
        pass

    return report, msg_ap


def obtener_ultimo_respaldo_carpeta(carpeta_contrato: Path) -> Path | None:
    """Devuelve la subcarpeta de respaldo más reciente dentro de `_originales/` si existe."""
    orig = carpeta_contrato / CARPETA_ORIGINALES
    if not orig.exists() or not orig.is_dir():
        return None
    subcarpetas = sorted(
        [p for p in orig.iterdir() if p.is_dir() and p.name.startswith("respaldo_")],
        key=lambda p: p.name,
        reverse=True,
    )
    for sub in subcarpetas:
        if listar_archivos_entrada_en_carpeta(sub):
            return sub
    return None


def cargar_reporte_desde_ultimo_respaldo(
    carpeta_contrato: Path,
    config: dict[str, Any],
    catalogo: dict[str, Any],
    colegio_esperado: str | None = None,
    vigencia_esperada: str | None = None,
    contrato_esperado: str | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> ContractReport | None:
    """
    Carga en solo lectura TODAS las páginas del último respaldo en `_originales/respaldo_*`
    (sin sobrescribir aún la carpeta del contrato) para rescatar cualquier hoja original
    que hubiera faltado o se hubiera clasificado mal, reasignarla y enseñarla al programa.
    """
    ultimo_resp = obtener_ultimo_respaldo_carpeta(carpeta_contrato)
    if ultimo_resp is None:
        return None

    t0 = time.time()

    def notificar(progreso: float, mensaje: str) -> None:
        if progress_callback:
            progress_callback(min(1.0, max(0.0, progreso)), mensaje)

    archivos_resp = listar_archivos_entrada_en_carpeta(ultimo_resp)
    if not archivos_resp:
        return None

    dpi = int(config.get("dpi_ocr", 150))

    def _cb_ocr(actual: int, total: int, msg: str) -> None:
        notificar(0.08 + 0.72 * (actual / max(1, total)), msg)

    pages, paginas_en_blanco = extract_pages_from_files(
        archivos_resp, dpi=dpi, progress_callback=_cb_ocr
    )

    validacion_ctx = validar_contexto_contrato(
        pages=pages,
        carpeta_contrato=carpeta_contrato,
        colegio_esperado=colegio_esperado,
        vigencia_esperada=vigencia_esperada,
        contrato_esperado=contrato_esperado,
    )

    umbral_conf = float(config.get("umbral_confianza_clasificacion", 0.65))
    clasificadas: list[tuple[PageInfo, ClassificationResult]] = []
    paginas_por_archivo: dict[int, str] = {}
    grupos_raw: dict[str, list[tuple[PageInfo, ClassificationResult]]] = defaultdict(list)
    for pg in pages:
        clf = clasificar_pagina_local(
            pg, catalogo, umbral_confianza=umbral_conf, colegio=colegio_esperado or ""
        )
        clasificadas.append((pg, clf))
        paginas_por_archivo[pg.global_index] = clf.nombre_archivo
        grupos_raw[clf.doc_id].append((pg, clf))

    instancias_por_doc: dict[str, list[tuple[str, list[tuple[PageInfo, ClassificationResult]]]]] = {}
    paginas_omitidas: list[tuple[PageInfo, str]] = []
    auditorias: list[Any] = []
    num_carpeta = 0

    for doc_spec in catalogo["documentos"]:
        did = doc_spec["id"]
        raw_items = grupos_raw.get(did, [])
        if not raw_items:
            instancias_por_doc[did] = []
            auditorias.append(
                evaluar_documento(
                    doc_spec,
                    [],
                    [],
                    contrato_esperado=getattr(validacion_ctx, "contrato_esperado", None),
                )
            )
            continue
        num_carpeta += 1
        if doc_spec.get("permite_multiples", False):
            inst_raw, _ = dividir_instancias_multiples(doc_spec, raw_items)
        else:
            dedup_items, _ = deduplicar_paginas_documento(
                doc_spec, raw_items, omitidas_out=paginas_omitidas
            )
            inst_raw = [
                (
                    doc_spec["nombre_archivo"],
                    ordenar_paginas_documento(
                        dedup_items,
                        doc_spec=doc_spec,
                        colegio=colegio_esperado or "",
                    ),
                )
            ]
        instancias = [
            (_renombrar_con_numero_carpeta(nom, num_carpeta), its) for nom, its in inst_raw
        ]
        instancias_por_doc[did] = instancias
        for nom, its in instancias:
            for pg, _ in its:
                paginas_por_archivo[pg.global_index] = nom

        firmas_doc: list[SignatureCheckResult] = []
        for nom, its in instancias:
            if not its:
                continue
            for firma_spec in doc_spec.get("firmas", []):
                rol_f = str(firma_spec["rol"])
                etq_ap = obtener_etiquetas_aprendidas_firma(rol_f, did, colegio=colegio_esperado or "")
                umb_ap = obtener_umbral_tinta_aprendido(rol_f, did, colegio=colegio_esperado or "")
                firmas_doc.append(
                    verificar_firma_en_pagina(
                        page=its[-1][0],
                        doc_id=did,
                        doc_archivo=nom,
                        firma_spec=firma_spec,
                        pagina_documento=len(its),
                        etiquetas_extra=etq_ap,
                        umbral_tinta_personalizado=umb_ap,
                    )
                )
        reverificar_secciones_faltantes_con_rapidocr(doc_spec, instancias)
        auditorias.append(
            evaluar_documento(
                doc_spec,
                instancias,
                firmas_doc,
                contrato_esperado=getattr(validacion_ctx, "contrato_esperado", None),
            )
        )

    otros_id = catalogo["otros_documentos"]["id"]
    otros_items, _ = deduplicar_otros_documentos(
        sorted(grupos_raw.get(otros_id, []), key=lambda x: x[0].global_index),
        omitidas_out=paginas_omitidas,
    )
    otros_arch_resp: str | None = None
    if otros_items:
        num_carpeta += 1
        otros_arch_resp = _renombrar_con_numero_carpeta(
            catalogo["otros_documentos"]["nombre_archivo"], num_carpeta
        )
        for pg, _ in otros_items:
            paginas_por_archivo[pg.global_index] = otros_arch_resp
    validacion_fin = validar_valores_egresos_vs_contrato(instancias_por_doc)

    notificar(1.0, "Respaldo original cargado.")
    return ContractReport(
        carpeta_contrato=str(carpeta_contrato),
        fecha_proceso=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        pdfs_entrada=[p.name for p in archivos_resp],
        total_paginas_entrada=len(pages),
        documentos_auditoria=auditorias,
        otros_documentos_paginas=len(otros_items),
        otros_documentos_archivo=otros_arch_resp,
        paginas_rotadas_total=sum(1 for p in pages if p.rotation_applied % 360 != 0),
        llamadas_ollama_clasificacion=0,
        llamadas_ollama_firmas=0,
        ollama_estado=f"Cargado desde respaldo original ({ultimo_resp.name})",
        paginas_en_blanco_omitidas=paginas_en_blanco,
        fotos_convertidas=sum(1 for a in archivos_resp if es_archivo_imagen(a)),
        duracion_segundos=time.time() - t0,
        validacion_contexto=validacion_ctx,
        validacion_financiera=validacion_fin,
        archivos_no_soportados=[p.name for p in listar_archivos_no_soportados(carpeta_contrato)],
        advertencias_generales=[
            f"Viendo todas las páginas del respaldo original '{ultimo_resp.name}'. "
            "Ajusta la clasificación de las hojas necesarias y haz clic en Aplicar correcciones y reordenar."
        ],
        paginas_clasificadas=clasificadas,
        paginas_por_archivo_final=paginas_por_archivo,
        paginas_omitidas=paginas_omitidas,
    )


def reordenar_paginas_archivo(
    report: ContractReport,
    nombre_archivo_objetivo: str,
    nuevo_orden_global_indices: list[int],
    config: dict[str, Any],
    catalogo: dict[str, Any],
    ensenar: bool = True,
) -> tuple[ContractReport, int]:
    """
    Reordena manualmente las páginas de un PDF multipágina específico según la secuencia
    elegida visualmente por la usuaria:
    1. Respalda fuentes en `_originales/` si aún apuntaban a la raíz del contrato.
    2. Re-ensambla el PDF en el orden exacto sin tocar los demás archivos de la carpeta.
    3. Re-verifica firmas sobre la nueva última página y actualiza la auditoría del documento.
    4. Si `ensenar=True`, guarda el orden aprendido en `aprendizaje_orden.json`.
    """
    if not report.paginas_clasificadas or not nuevo_orden_global_indices:
        return report, 0

    carpeta_contrato = Path(report.carpeta_contrato)
    _asegurar_fuentes_respaldadas(carpeta_contrato, report.paginas_clasificadas)

    # Recolectar las páginas actuales del archivo objetivo
    por_gidx: dict[int, tuple[PageInfo, ClassificationResult]] = {
        pg.global_index: (pg, clf)
        for pg, clf in report.paginas_clasificadas
        if report.paginas_por_archivo_final.get(pg.global_index, clf.nombre_archivo)
        == nombre_archivo_objetivo
    }
    if len(por_gidx) < 2:
        return report, 0

    # Construir la lista reordenada respetando exactamente nuevo_orden_global_indices
    items_ordenados: list[tuple[PageInfo, ClassificationResult]] = []
    usados: set[int] = set()
    for gidx in nuevo_orden_global_indices:
        if gidx in por_gidx and gidx not in usados:
            items_ordenados.append(por_gidx[gidx])
            usados.add(gidx)
    for gidx, it in por_gidx.items():
        if gidx not in usados:
            items_ordenados.append(it)

    doc_id = items_ordenados[0][1].doc_id
    doc_spec = next((d for d in catalogo["documentos"] if d["id"] == doc_id), None)

    # Re-ensamblar únicamente este PDF sin borrar los demás archivos del contrato
    ensamblar_pdfs_contrato(
        carpeta_contrato=carpeta_contrato,
        archivos_a_generar=[(doc_id, nombre_archivo_objetivo, items_ordenados)],
        limpiar_carpeta_destino=False,
    )

    # Actualizar el orden en report.paginas_clasificadas (sustituyendo in-place las posiciones del archivo)
    nueva_lista: list[tuple[PageInfo, ClassificationResult]] = []
    iter_ord = iter(items_ordenados)
    for pg, clf in report.paginas_clasificadas:
        arch = report.paginas_por_archivo_final.get(pg.global_index, clf.nombre_archivo)
        if arch == nombre_archivo_objetivo:
            nueva_lista.append(next(iter_ord))
        else:
            nueva_lista.append((pg, clf))
    report.paginas_clasificadas = nueva_lista

    # Re-verificar firmas y auditoría del documento si es uno de los 14 numerados
    colegio = report.validacion_contexto.colegio_esperado or ""
    if doc_spec is not None:
        # Reconstruir todas las instancias actuales de este doc_id
        inst_map: dict[str, list[tuple[PageInfo, ClassificationResult]]] = defaultdict(list)
        for pg, clf in report.paginas_clasificadas:
            if clf.doc_id == doc_id:
                arch = report.paginas_por_archivo_final.get(pg.global_index, clf.nombre_archivo)
                inst_map[arch].append((pg, clf))
        instancias = list(inst_map.items())

        firmas_doc: list[SignatureCheckResult] = []
        for nom_a, its in instancias:
            if not its:
                continue
            ultima_pg = its[-1][0]
            for firma_spec in doc_spec.get("firmas", []):
                rol_f = str(firma_spec["rol"])
                etq_ap = obtener_etiquetas_aprendidas_firma(rol_f, doc_id, colegio=colegio)
                umb_ap = obtener_umbral_tinta_aprendido(rol_f, doc_id, colegio=colegio)
                firmas_doc.append(
                    verificar_firma_en_pagina(
                        page=ultima_pg,
                        doc_id=doc_id,
                        doc_archivo=nom_a,
                        firma_spec=firma_spec,
                        pagina_documento=len(its),
                        etiquetas_extra=etq_ap,
                        umbral_tinta_personalizado=umb_ap,
                    )
                )

        reverificar_secciones_faltantes_con_rapidocr(doc_spec, instancias)
        nueva_aud = evaluar_documento(
            doc_spec,
            instancias,
            firmas_doc,
            contrato_esperado=report.validacion_contexto.contrato_esperado,
        )
        report.documentos_auditoria = [
            nueva_aud if d.doc_id == doc_id else d for d in report.documentos_auditoria
        ]

    reglas_guardadas = 0
    if ensenar and doc_spec is not None:
        reglas_guardadas = registrar_aprendizaje_orden(
            doc_id=doc_id,
            doc_nombre=str(doc_spec["nombre"]),
            paginas_ordenadas=[pg for pg, _ in items_ordenados],
            colegio=colegio,
        )

    # Actualizar historial local
    try:
        tot_ob = len(report.documentos_obligatorios)
        ok_ob = len(report.documentos_ok)
        tiene_14 = any(d.numero == 14 and d.encontrado for d in report.documentos_auditoria)
        vc = report.validacion_contexto
        novs: list[str] = []
        if vc.warning_colegio:
            novs.append("Colegio no coincide")
        if vc.warning_vigencia:
            novs.append("Vigencia no coincide")
        if vc.warning_contrato:
            novs.append("N° contrato no coincide/mezclado")
        if report.validacion_financiera.estado == "NO_CUADRA":
            novs.append("Egresos no cuadran con valor contrato")
        if report.archivos_no_soportados:
            novs.append(f"{len(report.archivos_no_soportados)} archivo(s) no soportado(s)")
        if report.documentos_faltantes:
            novs.append(f"{len(report.documentos_faltantes)} faltante(s)")
        if report.documentos_con_alerta_paginas:
            novs.append(f"{len(report.documentos_con_alerta_paginas)} alerta(s) págs")
        if report.alertas_firmas:
            novs.append(f"{len(report.alertas_firmas)} alerta(s) firmas")
        estado_hist = "Completo" if (ok_ob == tot_ob and not novs) else "Con novedades"
        registrar_en_historial(
            fecha=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            colegio=colegio,
            vigencia=vc.vigencia_esperada or "",
            contrato=vc.contrato_esperado or carpeta_contrato.name,
            carpeta=str(carpeta_contrato),
            estado=estado_hist,
            resumen_checklist=f"{ok_ob}/{tot_ob}",
            tiene_doc_14=tiene_14,
            novedades=" | ".join(novs) if novs else "Sin novedades",
            duracion_segundos=0.2,
        )
    except Exception:
        pass

    return report, reglas_guardadas


def aplicar_edicion_paginas_archivo(
    report: ContractReport,
    nombre_archivo_objetivo: str,
    orden_conservadas: list[int],
    reasignaciones: dict[int, str],
    eliminadas: set[int],
    config: dict[str, Any],
    catalogo: dict[str, Any],
    ensenar: bool = True,
) -> tuple[ContractReport, dict[str, int]]:
    """
    Aplica desde el visor visual de un documento (de 1 página o multipágina) cualquier
    combinación de:
    - Reordenamiento de páginas que permanecen en el archivo (`orden_conservadas`).
    - Reasignación de páginas hacia otro documento (`reasignaciones`: global_index -> doc_id).
    - Eliminación de páginas sobrantes/basura (`eliminadas`: se mueven a `paginas_omitidas`,
      conservando siempre el respaldo original en `_originales/`).

    Si `ensenar=True`:
    - Registra las reasignaciones (y exclusiones desde documentos erróneos hacia `otros_documentos`)
      en `aprendizaje.json` para que no vuelva a cometer el mismo error en futuros contratos.
    - Registra el orden de páginas en `aprendizaje_orden.json` si se reordenó un multipágina.

    Retorna `(nuevo_reporte, resumen_conteos)`.
    """
    if not report.paginas_clasificadas:
        return report, {"movidas": 0, "eliminadas": 0, "reglas_clasif": 0, "reglas_orden": 0}

    # Caso rápido: únicamente reordenamiento sin mover ni eliminar ninguna página
    if not reasignaciones and not eliminadas:
        rep_ord, n_ord = reordenar_paginas_archivo(
            report=report,
            nombre_archivo_objetivo=nombre_archivo_objetivo,
            nuevo_orden_global_indices=orden_conservadas,
            config=config,
            catalogo=catalogo,
            ensenar=ensenar,
        )
        return rep_ord, {"movidas": 0, "eliminadas": 0, "reglas_clasif": 0, "reglas_orden": n_ord}

    t0 = time.time()
    carpeta_contrato = Path(report.carpeta_contrato)
    _asegurar_fuentes_respaldadas(carpeta_contrato, report.paginas_clasificadas)
    colegio = report.validacion_contexto.colegio_esperado or ""
    otros_id = str(catalogo["otros_documentos"]["id"])

    # Determinar doc_id original del archivo editado y orden previo
    pags_archivo_orig = [
        (pg, clf)
        for pg, clf in report.paginas_clasificadas
        if report.paginas_por_archivo_final.get(pg.global_index, clf.nombre_archivo)
        == nombre_archivo_objetivo
    ]
    doc_id_archivo = pags_archivo_orig[0][1].doc_id if pags_archivo_orig else None
    orden_prev_archivo = [pg.global_index for pg, _ in pags_archivo_orig]

    nuevas_clasif: list[tuple[PageInfo, ClassificationResult]] = []
    nuevas_omitidas: list[tuple[PageInfo, str]] = list(report.paginas_omitidas)
    movidas_cnt = 0
    eliminadas_cnt = 0
    reglas_clasif = 0

    for pg, clf in report.paginas_clasificadas:
        gidx = pg.global_index
        if gidx in eliminadas:
            eliminadas_cnt += 1
            nuevas_omitidas.append(
                (pg, f"Eliminada manualmente desde '{nombre_archivo_objetivo}'")
            )
            if ensenar and clf.doc_id != otros_id:
                # Enseñar que esta hoja NO pertenece a `clf.doc_id` (evitar que vuelva a colarse ahí)
                registrar_correccion(
                    page=pg,
                    doc_id_correcto=otros_id,
                    doc_nombre_correcto="Otros documentos",
                    origen_doc_id=clf.doc_id,
                    colegio=colegio,
                )
                reglas_clasif += 1
            continue

        nuevo_doc_id = reasignaciones.get(gidx)
        if nuevo_doc_id and nuevo_doc_id != clf.doc_id:
            movidas_cnt += 1
            nuevo_clf = _construir_resultado_por_id(
                page=pg,
                doc_id=nuevo_doc_id,
                catalogo=catalogo,
                confianza=1.0,
                metodo="correccion_usuario",
                razon=f"Movida manualmente desde '{nombre_archivo_objetivo}' ({clf.doc_id})",
                dudosa=False,
            )
            if ensenar:
                registrar_correccion(
                    page=pg,
                    doc_id_correcto=nuevo_clf.doc_id,
                    doc_nombre_correcto=nuevo_clf.doc_nombre,
                    origen_doc_id=clf.doc_id,
                    colegio=colegio,
                )
                reglas_clasif += 1
            nuevas_clasif.append((pg, nuevo_clf))
        else:
            nuevas_clasif.append((pg, clf))

    # Si además se conservaron >=2 páginas en este archivo y cambió su orden, respetar ese orden y aprenderlo
    orden_manual_map: dict[str, list[int]] = {}
    reglas_orden = 0
    if doc_id_archivo and len(orden_conservadas) >= 2:
        orden_manual_map[doc_id_archivo] = list(orden_conservadas)
        # Comprobar si el orden relativo de las conservadas cambió respecto al original
        prev_filtradas = [g for g in orden_prev_archivo if g in set(orden_conservadas)]
        if ensenar and orden_conservadas != prev_filtradas:
            doc_spec = next((d for d in catalogo["documentos"] if d["id"] == doc_id_archivo), None)
            if doc_spec is not None:
                mapa_pg = {pg.global_index: pg for pg, _ in nuevas_clasif}
                pags_ord = [mapa_pg[g] for g in orden_conservadas if g in mapa_pg]
                reglas_orden = registrar_aprendizaje_orden(
                    doc_id=doc_id_archivo,
                    doc_nombre=str(doc_spec["nombre"]),
                    paginas_ordenadas=pags_ord,
                    colegio=colegio,
                )

    ollama_hab = bool(config.get("ollama_habilitado", True))
    ollama_activo = False
    ollama_estado = report.ollama_estado
    if ollama_hab:
        ollama_activo, ollama_estado, _ = verificar_conexion_ollama(
            str(config.get("ollama_url", "http://localhost:11434")),
            str(config.get("ollama_modelo", "gemma3:4b")),
        )

    nuevo_report = _ensamblar_y_auditar_desde_clasificaciones(
        carpeta_contrato=carpeta_contrato,
        clasificadas=nuevas_clasif,
        config=config,
        catalogo=catalogo,
        pdfs_entrada=report.pdfs_entrada,
        archivos_no_sop=report.archivos_no_soportados,
        paginas_en_blanco=report.paginas_en_blanco_omitidas,
        fotos_convertidas=report.fotos_convertidas,
        validacion_ctx=report.validacion_contexto,
        ollama_activo=ollama_activo,
        ollama_estado=ollama_estado,
        llamadas_ollama_clasif=report.llamadas_ollama_clasificacion,
        contrato_esperado=report.validacion_contexto.contrato_esperado,
        t0=t0,
        notificar=lambda _p, _m: None,
        registrar_historial=True,
        orden_manual_por_doc=orden_manual_map or None,
        omitidas_iniciales=nuevas_omitidas,
    )
    return nuevo_report, {
        "movidas": movidas_cnt,
        "eliminadas": eliminadas_cnt,
        "reglas_clasif": reglas_clasif,
        "reglas_orden": reglas_orden,
    }
