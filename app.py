"""Aplicación local Streamlit para organizar y auditar contratos escolares (individual, lote e historial)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import streamlit as st

from core.config_manager import load_catalog, load_config, save_config
from core.history_manager import cargar_historial, limpiar_historial
from core.ollama_fallback import verificar_conexion_ollama
from core.pipeline import organizar_contrato
from core.scanner import (
    es_archivo_imagen,
    limpiar_originales_antiguos,
    listar_archivos_entrada_en_carpeta,
    listar_archivos_no_soportados,
    listar_contratos,
    listar_instituciones,
    listar_vigencias,
    obtener_carpeta_contrato,
)
from core.validator import ContractReport, formatear_cop

st.set_page_config(
    page_title="Organizador de Contratos Escolares",
    page_icon="📂",
    layout="wide",
)


def _abrir_carpeta_en_explorador(ruta: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(ruta))  # type: ignore[attr-defined]
    except Exception as exc:
        st.warning(f"No se pudo abrir la carpeta automáticamente: {exc}")


def _mostrar_reporte(report: ContractReport) -> None:
    st.divider()
    st.subheader(f"📋 Resumen de revisión — {Path(report.carpeta_contrato).name}")

    if report.errores:
        for err in report.errores:
            st.error(f"🔒 {err}")
        return

    # 0. Warnings de colegio, vigencia, número de contrato y avisos generales (nunca bloquean)
    vc = report.validacion_contexto
    if vc.warning_colegio:
        st.warning(f"🏫 **Advertencia de colegio:** {vc.warning_colegio}")
    if vc.warning_vigencia:
        st.warning(f"📅 **Advertencia de vigencia:** {vc.warning_vigencia}")
    if vc.warning_contrato:
        st.warning(f"🔢 **Advertencia de número de contrato:** {vc.warning_contrato}")
    for adv in report.advertencias_generales:
        st.warning(f"⚠️ **Aviso:** {adv}")

    total_ob = len(report.documentos_obligatorios)
    completos_ob = len(report.documentos_ok)
    faltantes = len(report.documentos_faltantes)
    alertas_pags = len(report.documentos_con_alerta_paginas)
    alertas_firmas = len(report.alertas_firmas)
    total_ollama = report.llamadas_ollama_clasificacion + report.llamadas_ollama_firmas

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Obligatorios OK", f"{completos_ob}/{total_ob}")
    c2.metric("Docs faltantes", faltantes)
    c3.metric("Alertas páginas", alertas_pags)
    c4.metric("Alertas firmas", alertas_firmas)
    c5.metric("Enderezadas", report.paginas_rotadas_total)
    c6.metric("Tiempo", f"{report.duracion_segundos:.1f}s")

    if faltantes == 0 and alertas_pags == 0 and alertas_firmas == 0:
        st.success(
            "¡Excelente! Todos los documentos obligatorios (y opcionales incluidos) cumplen con todo: completos, ordenados, todas sus hojas y todas sus firmas."
        )
    else:
        st.info(
            f"Todos los documentos encontrados se organizaron y renombraron respetando su numeración. "
            f"Revisa abajo las novedades: {faltantes} faltante(s), {alertas_pags} alerta(s) de páginas y {alertas_firmas} alerta(s) de firmas."
        )

    # 1. Cuadre financiero (Suma de Egresos vs Valor del Contrato)
    vf = report.validacion_financiera
    if vf.estado == "CUADRA":
        st.success(f"💰 **Cuadre financiero:** {vf.mensaje}")
    elif vf.estado == "CUADRA_CON_LIBERACION":
        st.success(f"💰 **Cuadre financiero (con liberación de saldos):** {vf.mensaje}")
    elif vf.estado == "NO_CUADRA":
        st.error(f"💰 **Descuadre financiero:** {vf.mensaje}")
    elif vf.estado == "NO_VERIFICABLE" and vf.egresos_detalle:
        st.warning(f"💰 **Cuadre financiero:** {vf.mensaje}")

    if vf.egresos_detalle:
        partes_eg = [
            f"`{e['archivo']}`: {formatear_cop(e['valor_bruto']) if e['valor_bruto'] is not None else 'N/D'}"
            for e in vf.egresos_detalle
        ]
        resumen_fin = " · ".join(partes_eg)
        if vf.valor_contrato is not None:
            resumen_fin += f" | **Contrato ({vf.fuente_valor_contrato}):** {formatear_cop(vf.valor_contrato)}"
        if vf.saldo_liberado is not None:
            resumen_fin += f" | **Saldo liberado (#14):** {formatear_cop(vf.saldo_liberado)}"
        st.caption(resumen_fin)

    # 2. Checklist principal (13 obligatorios + #14 opcional)
    st.markdown("### ✅ Checklist de documentos (1–13 obligatorios · #14 opcional)")
    filas = []
    for d in report.documentos_auditoria:
        archivos_col = (
            ", ".join(d.archivos_generados) if d.archivos_generados else d.nombre_archivo
        )

        if not d.encontrado and not d.obligatorio:
            check = "➖"
            hojas_txt = "Opcional"
            firmas_txt = "—"
            obs = "Opcional (no vino en este contrato)"
        elif not d.encontrado:
            check = "❌"
            hojas_txt = "❌ Faltante"
            firmas_txt = "—"
            obs = "No se encontró (se respeta el número)"
        else:
            check = "✅" if d.cumple_todo else "❌"
            hojas_txt = (
                f"✅ {d.paginas_encontradas} pág."
                if not d.alerta_paginas and not d.secciones_faltantes
                else f"⚠️ {d.paginas_encontradas} pág. (revisar)"
            )
            if d.firmas:
                if d.instancias_cantidad > 1:
                    firmas_txt = ", ".join(
                        f"{f.doc_archivo.removesuffix('.pdf')} [{f.rol}]: "
                        f"{'✅' if f.estado == 'FIRMADO' else ('❌' if f.estado == 'SIN_FIRMA' else '🟡')}"
                        for f in d.firmas
                    )
                else:
                    firmas_txt = ", ".join(
                        f"{f.rol}: {'✅' if f.estado == 'FIRMADO' else ('❌' if f.estado == 'SIN_FIRMA' else '🟡')}"
                        for f in d.firmas
                    )
            else:
                firmas_txt = "No requiere"

            partes_obs = []
            if not d.obligatorio:
                partes_obs.append("Opcional incluido")
            if d.paginas_rotadas:
                partes_obs.append(f"{d.paginas_rotadas} pág. enderezada(s)")
            if d.alerta_paginas:
                partes_obs.append(d.alerta_paginas)
            if d.secciones_faltantes:
                partes_obs.append("Faltan: " + ", ".join(d.secciones_faltantes[:4]))
            obs = " | ".join(partes_obs) if partes_obs else "Cumple todo"

        filas.append(
            {
                "Check": check,
                "#": d.numero,
                "Documento(s)": archivos_col,
                "Hojas": hojas_txt,
                "Firmas": firmas_txt,
                "Detalle": obs,
            }
        )

    st.dataframe(filas, use_container_width=True, hide_index=True)

    extras_info = []
    if report.otros_documentos_paginas > 0:
        extras_info.append(
            f"📎 **Otros documentos:** `{report.otros_documentos_archivo}` ({report.otros_documentos_paginas} pág.)"
        )
    if report.fotos_convertidas > 0:
        extras_info.append(f"🖼️ **Fotos convertidas a PDF:** {report.fotos_convertidas}")
    if report.paginas_en_blanco_omitidas > 0:
        extras_info.append(f"⬜ **Páginas 100% en blanco omitidas:** {report.paginas_en_blanco_omitidas}")
    if extras_info:
        st.caption(" · ".join(extras_info))

    # 2. Alertas detalladas de faltantes, páginas y firmas con recorte visual
    if report.documentos_faltantes:
        st.markdown("### ❌ Documentos obligatorios faltantes")
        for d in report.documentos_faltantes:
            st.error(f"**{d.nombre_archivo}** — {d.nombre}")

    if report.documentos_con_alerta_paginas:
        st.markdown("### ⚠️ Posibles páginas faltantes o extras")
        for d in report.documentos_con_alerta_paginas:
            msg = f"**{', '.join(d.archivos_generados) or d.nombre_archivo}**: {d.alerta_paginas or ''}"
            if d.secciones_faltantes:
                msg += "\n\nSecciones no detectadas: " + ", ".join(d.secciones_faltantes)
            st.warning(msg)

    if report.alertas_firmas:
        st.markdown("### ✍️ Alertas de firmas (revisión visual)")
        for f in report.alertas_firmas:
            col_txt, col_img = st.columns([2, 1])
            with col_txt:
                icono = "❌" if f.estado == "SIN_FIRMA" else "🟡"
                st.warning(
                    f"{icono} **{f.doc_archivo}** (pág. {f.pagina_documento}) — "
                    f"Firma requerida: **{f.rol}** — Estado: **{f.estado}**\n\n"
                    f"_{f.detalle}_"
                )
            with col_img:
                if f.recorte_png:
                    st.image(
                        f.recorte_png,
                        caption=f"Zona de firma ({f.rol})",
                        use_container_width=True,
                    )

    # 3. Información técnica colapsable
    with st.expander("🔍 Ver detalle técnico y recortes de todas las firmas"):
        st.caption(
            f"Colegio: {vc.colegio_esperado or '—'} (OCR: {vc.colegio_detectado or '—'}) | "
            f"Vigencia: {vc.vigencia_esperada or '—'} (OCR: {vc.vigencia_detectada or '—'}) | "
            f"Contrato N°: {vc.contrato_esperado or '—'} (OCR: {vc.contrato_detectado or '—'})"
        )
        st.caption(
            f"Páginas procesadas: {report.total_paginas_entrada} | "
            f"Consultas a Ollama: {total_ollama} "
            f"(clasificación: {report.llamadas_ollama_clasificacion}, firmas: {report.llamadas_ollama_firmas}) | "
            f"Estado Ollama: {report.ollama_estado}"
        )

        todas_firmas = [f for d in report.documentos_auditoria for f in d.firmas]
        if todas_firmas:
            cols = st.columns(3)
            for idx, f in enumerate(todas_firmas):
                with cols[idx % 3]:
                    estado_ico = "✅" if f.estado == "FIRMADO" else ("❌" if f.estado == "SIN_FIRMA" else "🟡")
                    st.markdown(f"**{estado_ico} {f.doc_archivo}** — {f.rol}")
                    if f.recorte_png:
                        st.image(f.recorte_png, use_container_width=True)
                    st.caption(f"{f.metodo} · {f.detalle}")


def _render_tab_individual(ruta_raiz: Path, colegios: list[str], config: dict, catalogo: dict) -> None:
    col1, col2, col3 = st.columns(3)
    with col1:
        colegio_sel = st.selectbox("1. Colegio (Institución)", colegios, key="ind_colegio")
    with col2:
        vigencias = listar_vigencias(ruta_raiz, colegio_sel) if colegio_sel else []
        vigencia_sel = st.selectbox("2. Vigencia (Año)", vigencias, key="ind_vigencia") if vigencias else None
    with col3:
        contratos = (
            listar_contratos(ruta_raiz, colegio_sel, vigencia_sel)
            if colegio_sel and vigencia_sel
            else []
        )
        contrato_sel = st.selectbox("3. Contrato", contratos, key="ind_contrato") if contratos else None

    if not (colegio_sel and vigencia_sel and contrato_sel):
        st.info("Selecciona colegio, vigencia y contrato para continuar.")
        return

    carpeta_contrato = obtener_carpeta_contrato(ruta_raiz, colegio_sel, vigencia_sel, contrato_sel)
    if not carpeta_contrato:
        st.error("No se pudo localizar la carpeta del contrato.")
        return

    archivos_actuales = listar_archivos_entrada_en_carpeta(carpeta_contrato)
    archivos_no_sop = listar_archivos_no_soportados(carpeta_contrato)
    n_pdfs = sum(1 for a in archivos_actuales if not es_archivo_imagen(a))
    n_fotos = sum(1 for a in archivos_actuales if es_archivo_imagen(a))

    with st.container(border=True):
        info_c1, info_c2 = st.columns([3, 1])
        with info_c1:
            st.markdown(f"**Carpeta seleccionada:** `{carpeta_contrato}`")
            resumen_arch = f"PDFs en carpeta: **{n_pdfs}**" + (f" · Fotos: **{n_fotos}**" if n_fotos else "")
            st.write(
                f"{resumen_arch} · Puedes organizar esta carpeta cuántas veces necesites "
                "(solo toma los archivos actuales, ignorando subcarpetas)."
            )
            if archivos_no_sop:
                st.warning(
                    f"⚠️ Archivo(s) no soportado(s) detectado(s) en la carpeta: "
                    f"{', '.join(p.name for p in archivos_no_sop)}"
                )
        with info_c2:
            if st.button("📁 Abrir carpeta", use_container_width=True, key="ind_abrir"):
                _abrir_carpeta_en_explorador(carpeta_contrato)

        if archivos_actuales:
            with st.expander(f"Ver lista de archivos en la carpeta ({len(archivos_actuales)})"):
                for p in archivos_actuales:
                    icono = "🖼️" if es_archivo_imagen(p) else "📄"
                    st.text(f"{icono} {p.name}")

    ejecutar = st.button(
        "🚀 Organizar y revisar contrato",
        type="primary",
        use_container_width=True,
        disabled=(len(archivos_actuales) == 0),
        key="ind_btn_go",
    )

    if ejecutar:
        barra = st.progress(0.0, text="Iniciando...")

        def _actualizar_progreso(valor: float, texto: str) -> None:
            barra.progress(valor, text=texto)

        with st.spinner("Procesando páginas, detectando rotaciones, clasificando y verificando firmas..."):
            reporte = organizar_contrato(
                carpeta_contrato=carpeta_contrato,
                config=config,
                catalogo=catalogo,
                colegio_esperado=colegio_sel,
                vigencia_esperada=vigencia_sel,
                contrato_esperado=contrato_sel,
                progress_callback=_actualizar_progreso,
            )

        barra.empty()
        st.session_state["ultimo_reporte"] = reporte
        st.session_state["ultima_carpeta"] = str(carpeta_contrato)

    if (
        "ultimo_reporte" in st.session_state
        and st.session_state.get("ultima_carpeta") == str(carpeta_contrato)
    ):
        _mostrar_reporte(st.session_state["ultimo_reporte"])


def _render_tab_lote(ruta_raiz: Path, colegios: list[str], config: dict, catalogo: dict) -> None:
    st.caption(
        "Ve añadiendo a la lista los contratos que quieras organizar (de cualquier colegio o vigencia, "
        "incluso si ya los organizaste antes cuando faltaban documentos) y presiona **Organizar lote completo**."
    )

    if "cola_lote" not in st.session_state:
        st.session_state["cola_lote"] = []

    cola: list[dict] = st.session_state["cola_lote"]
    rutas_en_cola = {item["ruta"] for item in cola}

    with st.container(border=True):
        st.markdown("#### ➕ Añadir contratos al lote")
        c1, c2, c3 = st.columns(3)
        with c1:
            colegio_sel = st.selectbox("1. Colegio (Institución)", colegios, key="lote_colegio")
        with c2:
            vigencias = listar_vigencias(ruta_raiz, colegio_sel) if colegio_sel else []
            vigencia_sel = (
                st.selectbox("2. Vigencia (Año)", vigencias, key="lote_vigencia")
                if vigencias
                else None
            )
        with c3:
            contratos = (
                listar_contratos(ruta_raiz, colegio_sel, vigencia_sel)
                if colegio_sel and vigencia_sel
                else []
            )
            contrato_sel = (
                st.selectbox("3. Contrato", contratos, key="lote_contrato")
                if contratos
                else None
            )

        b1, b2 = st.columns([2, 2])
        with b1:
            if st.button(
                "➕ Añadir este contrato a la lista",
                use_container_width=True,
                disabled=not (colegio_sel and vigencia_sel and contrato_sel),
                key="lote_btn_add_one",
            ):
                carp = obtener_carpeta_contrato(ruta_raiz, colegio_sel, vigencia_sel, contrato_sel)
                if not carp:
                    st.error("No se encontró la carpeta del contrato seleccionado.")
                elif str(carp) in rutas_en_cola:
                    st.info(f"'{colegio_sel} / {vigencia_sel} / {contrato_sel}' ya está en la lista.")
                else:
                    n_arch = len(listar_archivos_entrada_en_carpeta(carp))
                    if n_arch == 0:
                        st.warning(f"'{contrato_sel}' no tiene archivos PDF ni fotos para procesar.")
                    else:
                        cola.append(
                            {
                                "colegio": colegio_sel,
                                "vigencia": vigencia_sel,
                                "contrato": contrato_sel,
                                "ruta": str(carp),
                            }
                        )
                        st.rerun()

        with b2:
            if st.button(
                "➕ Añadir todos los de este colegio/vigencia",
                use_container_width=True,
                disabled=not (colegio_sel and vigencia_sel and contratos),
                key="lote_btn_add_all",
            ):
                agregados = 0
                for nom in contratos:
                    carp = obtener_carpeta_contrato(ruta_raiz, colegio_sel, vigencia_sel, nom)
                    if not carp or str(carp) in rutas_en_cola:
                        continue
                    if not listar_archivos_entrada_en_carpeta(carp):
                        continue
                    cola.append(
                        {
                            "colegio": colegio_sel,
                            "vigencia": vigencia_sel,
                            "contrato": nom,
                            "ruta": str(carp),
                        }
                    )
                    rutas_en_cola.add(str(carp))
                    agregados += 1
                if agregados > 0:
                    st.rerun()
                else:
                    st.info("No había contratos nuevos con archivos para añadir en este colegio y vigencia.")

    st.markdown(f"#### 📋 Lista del lote ({len(cola)} contrato(s))")
    if not cola:
        st.info("Aún no has añadido contratos a la lista. Selecciónalos arriba y haz clic en **➕ Añadir este contrato a la lista**.")
    else:
        for idx, item in enumerate(cola):
            carp = Path(item["ruta"])
            n_arch = len(listar_archivos_entrada_en_carpeta(carp))

            row_c1, row_c2 = st.columns([6, 1])
            with row_c1:
                st.markdown(
                    f"**{idx + 1}.** `{item['colegio']}` → `{item['vigencia']}` → **{item['contrato']}** "
                    f"({n_arch} archivo(s) en carpeta)"
                )
            with row_c2:
                if st.button("🗑️ Quitar", key=f"lote_rm_{idx}", use_container_width=True):
                    cola.pop(idx)
                    st.rerun()

        act1, act2 = st.columns([3, 1])
        with act1:
            ejecutar_lote = st.button(
                f"🚀 Organizar lote completo ({len(cola)} contrato(s))",
                type="primary",
                use_container_width=True,
                key="lote_btn_go",
            )
        with act2:
            if st.button("🧹 Vaciar lista", use_container_width=True, key="lote_btn_clear"):
                st.session_state["cola_lote"] = []
                st.rerun()

        if ejecutar_lote:
            barra_global = st.progress(0.0, text="Preparando lote...")
            barra_actual = st.progress(0.0, text="")
            resultados_lote: list[tuple[str, ContractReport]] = []

            total_lote = len(cola)
            for idx, item in enumerate(cola, start=1):
                etiqueta = f"{item['colegio']} / {item['vigencia']} / {item['contrato']}"
                carp = Path(item["ruta"])

                barra_global.progress(
                    (idx - 1) / total_lote,
                    text=f"Contrato {idx} de {total_lote}: {etiqueta}",
                )

                def _cb_item(val: float, txt: str, _etq: str = etiqueta) -> None:
                    barra_actual.progress(val, text=f"{_etq} — {txt}")

                rep = organizar_contrato(
                    carpeta_contrato=carp,
                    config=config,
                    catalogo=catalogo,
                    colegio_esperado=item["colegio"],
                    vigencia_esperada=item["vigencia"],
                    contrato_esperado=item["contrato"],
                    progress_callback=_cb_item,
                )
                resultados_lote.append((etiqueta, rep))

            barra_global.progress(1.0, text=f"¡Lote completado! ({total_lote} contrato(s))")
            barra_actual.empty()
            st.session_state["ultimo_lote"] = resultados_lote

    if "ultimo_lote" in st.session_state and st.session_state["ultimo_lote"]:
        st.divider()
        st.subheader("📊 Tablero resumen del lote")
        lote_res: list[tuple[str, ContractReport]] = st.session_state["ultimo_lote"]

        filas_lote = []
        for etiqueta, rep in lote_res:
            if rep.errores:
                estado = "🔒 Error / Contraseña"
                checklist_txt = "No procesado"
                novedades = "; ".join(rep.errores)
            else:
                ok_n = len(rep.documentos_ok)
                tot_n = len(rep.documentos_obligatorios)
                warns = []
                vc = rep.validacion_contexto
                if vc.warning_colegio:
                    warns.append("Colegio no coincide")
                if vc.warning_vigencia:
                    warns.append("Vigencia no coincide")
                if vc.warning_contrato:
                    warns.append("N° contrato no coincide/mezclado")
                if rep.validacion_financiera.estado == "NO_CUADRA":
                    warns.append("Egresos no cuadran con contrato")
                if rep.archivos_no_soportados:
                    warns.append(f"{len(rep.archivos_no_soportados)} archivo(s) no soportado(s)")
                if rep.documentos_faltantes:
                    warns.append(f"{len(rep.documentos_faltantes)} doc(s) faltante(s)")
                if rep.documentos_con_alerta_paginas:
                    warns.append(f"{len(rep.documentos_con_alerta_paginas)} alerta(s) páginas")
                if rep.alertas_firmas:
                    warns.append(f"{len(rep.alertas_firmas)} alerta(s) firmas")

                estado = "✅ Todo OK" if (ok_n == tot_n and not warns) else "⚠️ Revisar"
                checklist_txt = f"{ok_n}/{tot_n}"
                novedades = " | ".join(warns) if warns else "Sin novedades"

            filas_lote.append(
                {
                    "Contrato": etiqueta,
                    "Estado": estado,
                    "Obligatorios": checklist_txt,
                    "Tiempo": f"{rep.duracion_segundos:.1f}s",
                    "Novedades": novedades,
                }
            )

        st.dataframe(filas_lote, use_container_width=True, hide_index=True)

        nombres_lote = [etq for etq, _ in lote_res]
        sel_detalle = st.selectbox(
            "Ver checklist completo y fotos de firmas de un contrato del lote:",
            options=nombres_lote,
            key="lote_ver_detalle",
        )
        for etq, rep in lote_res:
            if etq == sel_detalle:
                _mostrar_reporte(rep)
                break


def _render_tab_historial() -> None:
    st.caption(
        "Registro informativo de las últimas ejecuciones. Esto no bloquea ni cambia el estado de ninguna carpeta: "
        "siempre puedes volver a organizar cualquier contrato cuando lleguen más documentos."
    )
    entradas = cargar_historial()
    if not entradas:
        st.info("Todavía no hay ejecuciones registradas en el historial.")
        return

    filas = [
        {
            "Fecha": e.get("fecha", ""),
            "Colegio": e.get("colegio", ""),
            "Vigencia": e.get("vigencia", ""),
            "Contrato": e.get("contrato", ""),
            "Estado": e.get("estado", ""),
            "Obligatorios": e.get("checklist", ""),
            "Doc 14": e.get("doc_14", "No"),
            "Tiempo": f"{e.get('duracion_s', 0)}s",
            "Novedades": e.get("novedades", ""),
        }
        for e in entradas
    ]
    st.dataframe(filas, use_container_width=True, hide_index=True)

    if st.button("🧹 Limpiar historial", key="hist_btn_clear"):
        limpiar_historial()
        st.rerun()


def main() -> None:
    config = load_config()
    catalogo = load_catalog()

    with st.sidebar:
        st.header("⚙️ Configuración")
        ruta_inst_input = st.text_input(
            "Carpeta raíz de instituciones",
            value=config.get("ruta_instituciones", ""),
            help="Ruta a la carpeta donde están las carpetas de cada colegio (ej. D:\\Documentos\\instituciones).",
        )

        ruta_obj = Path(ruta_inst_input.strip()) if ruta_inst_input.strip() else None
        if ruta_obj and ruta_obj.exists() and ruta_obj.is_dir():
            n_col = len(listar_instituciones(ruta_obj))
            st.success(f"Carpeta válida ({n_col} colegio(s) encontrado(s))")
        else:
            st.error("La ruta no existe en este computador.")

        st.divider()
        st.subheader("🤖 Ollama local (solo dudas)")
        ollama_hab = st.checkbox(
            "Usar Ollama como respaldo",
            value=bool(config.get("ollama_habilitado", True)),
            help="Solo se consulta si una página o firma sale dudosa en OCR/OpenCV.",
        )
        ollama_url = st.text_input(
            "URL de Ollama",
            value=str(config.get("ollama_url", "http://localhost:11434")),
        )
        ollama_modelo = st.text_input(
            "Modelo visual",
            value=str(config.get("ollama_modelo", "gemma3:4b")),
            help="Recomendado: gemma3:4b (256 tokens fijos por imagen, sin bucles de pensamiento)",
        )

        st.divider()
        st.subheader("🧹 Limpieza automática de _originales")
        dias_ret = st.number_input(
            "Borrar respaldos después de (días)",
            min_value=1,
            max_value=365,
            value=int(config.get("dias_retencion_originales", 30)),
            help="Al abrir la app se eliminan automáticamente los respaldos de _originales más antiguos que estos días.",
        )

        col_s1, col_s2 = st.columns(2)
        with col_s1:
            if st.button("💾 Guardar", use_container_width=True):
                config["ruta_instituciones"] = ruta_inst_input.strip()
                config["ollama_habilitado"] = ollama_hab
                config["ollama_url"] = ollama_url.strip()
                config["ollama_modelo"] = ollama_modelo.strip()
                config["dias_retencion_originales"] = int(dias_ret)
                save_config(config)
                st.success("Guardado en config.json")
                st.rerun()
        with col_s2:
            if st.button("🔌 Probar Ollama", use_container_width=True):
                ok, msg, _ = verificar_conexion_ollama(ollama_url.strip(), ollama_modelo.strip())
                if ok:
                    st.success(msg)
                else:
                    st.warning(msg)

        if st.button("🧹 Limpiar respaldos viejos ahora", use_container_width=True):
            if ruta_obj and ruta_obj.exists():
                elim, vacias = limpiar_originales_antiguos(ruta_obj, dias_retencion=int(dias_ret))
                if elim > 0 or vacias > 0:
                    st.success(f"Se eliminaron {elim} respaldo(s) con más de {int(dias_ret)} días.")
                else:
                    st.info(f"No hay respaldos con más de {int(dias_ret)} días.")

        # Limpieza mensual automática una vez por sesión al abrir la app
        if ruta_obj and ruta_obj.exists() and not st.session_state.get("_limpieza_mensual_hecha"):
            st.session_state["_limpieza_mensual_hecha"] = True
            elim_auto, _ = limpiar_originales_antiguos(
                ruta_obj, dias_retencion=int(config.get("dias_retencion_originales", 30))
            )
            if elim_auto > 0:
                st.info(
                    f"🧹 Limpieza mensual automática: se borraron {elim_auto} respaldo(s) "
                    f"de `_originales` con más de {int(config.get('dias_retencion_originales', 30))} días."
                )

        st.divider()
        st.subheader("🔄 Actualizaciones")
        if st.button("🔄 Actualizar programa desde GitHub", use_container_width=True):
            script_upd = Path(__file__).resolve().parent / "scripts" / "actualizar_todo.ps1"
            if not script_upd.exists():
                st.error("No se encontró scripts/actualizar_todo.ps1.")
            else:
                with st.spinner("Descargando últimos cambios desde GitHub..."):
                    proc = subprocess.run(
                        [
                            "powershell",
                            "-NoProfile",
                            "-ExecutionPolicy",
                            "Bypass",
                            "-File",
                            str(script_upd),
                            "-NoPause",
                        ],
                        capture_output=True,
                        text=True,
                        timeout=180,
                    )
                if proc.returncode == 0:
                    st.success(
                        "¡Programa actualizado! Recarga la página (o cierra y vuelve a abrir "
                        "'Organizar Contratos') para usar la nueva versión."
                    )
                else:
                    st.error(
                        "No se pudo actualizar. Verifica tu conexión a internet.\n\n"
                        + (proc.stderr or proc.stdout or "")[-400:]
                    )

    st.title("📂 Organizador de Contratos Escolares")
    st.caption(
        "Descarga los PDFs o fotos del colegio en la carpeta del contrato, selecciónalo y haz clic en Organizar."
    )

    ruta_raiz = Path(config.get("ruta_instituciones", ""))
    if not ruta_raiz.exists() or not ruta_raiz.is_dir():
        st.warning(
            "Configura primero la ruta de tu carpeta **instituciones** en el panel izquierdo (⚙️ Configuración)."
        )
        return

    colegios = listar_instituciones(ruta_raiz)
    if not colegios:
        st.info(f"No se encontraron carpetas de colegios dentro de `{ruta_raiz}`.")
        return

    tab_ind, tab_lote, tab_hist = st.tabs(
        ["📄 Un contrato", "📚 Varios contratos (en lote)", "🕒 Historial"]
    )
    with tab_ind:
        _render_tab_individual(ruta_raiz, colegios, config, catalogo)
    with tab_lote:
        _render_tab_lote(ruta_raiz, colegios, config, catalogo)
    with tab_hist:
        _render_tab_historial()


if __name__ == "__main__":
    main()
