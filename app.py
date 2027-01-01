"""Aplicación local Streamlit para organizar y auditar contratos escolares (individual, lote e historial)."""

from __future__ import annotations

import html
import os
import subprocess
from pathlib import Path
from typing import Callable

import cv2
import streamlit as st

from core.config_manager import limpiar_ruta_usuario, load_catalog, load_config, save_config
from core.history_manager import cargar_historial, limpiar_historial
from core.learning_manager import (
    cargar_aprendizaje,
    cargar_aprendizaje_firmas,
    cargar_aprendizaje_orden,
    eliminar_aprendizaje_firma,
    eliminar_aprendizaje_orden,
    eliminar_correccion,
    exportar_aprendizaje_json,
    importar_aprendizaje_json,
    limpiar_aprendizaje,
    limpiar_aprendizaje_firmas,
    limpiar_aprendizaje_orden,
)
from core.ollama_fallback import validar_url_ollama_local, verificar_conexion_ollama
from core.pipeline import (
    aplicar_edicion_paginas_archivo,
    cargar_reporte_desde_carpeta_organizada,
    cargar_reporte_desde_ultimo_respaldo,
    confirmar_firma_en_reporte,
    obtener_ultimo_respaldo_carpeta,
    organizar_contrato,
    reordenar_paginas_archivo,
    reorganizar_con_correcciones,
)
from core.scanner import (
    es_archivo_imagen,
    es_ruta_dentro_de,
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
    layout="wide",
    initial_sidebar_state="collapsed",
)

ERP_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Poppins:wght@400;500;600;700&display=swap');

:root {
    --erp-bg: #FFFFFF;
    --erp-surface: #F8FAFC;
    --erp-surface-hover: #F1F5F9;
    --erp-border: #E2E8F0;
    --erp-border-strong: #CBD5E1;
    --erp-text: #0F172A;
    --erp-muted: #475569;
    --erp-accent: #1E3A5F;
    --erp-accent-hover: #162C49;
    --erp-ok-fg: #166534;
    --erp-ok-bg: #DCFCE7;
    --erp-ok-bd: #BBF7D0;
    --erp-warn-fg: #92400E;
    --erp-warn-bg: #FEF3C7;
    --erp-warn-bd: #FDE68A;
    --erp-err-fg: #991B1B;
    --erp-err-bg: #FEE2E2;
    --erp-err-bd: #FECACA;
    --erp-radius: 4px;
}

html, body, [class*="css"], .stApp, button, input, select, textarea {
    font-family: 'Poppins', 'Segoe UI', system-ui, -apple-system, sans-serif;
    color: var(--erp-text);
}

.block-container {
    padding-top: 1.4rem;
    padding-bottom: 2.2rem;
    max-width: 1320px;
}

h1, h2, h3, h4 {
    color: var(--erp-text);
    letter-spacing: -0.01em;
    text-wrap: balance;
}

/* Foco visible accesible */
button:focus-visible, input:focus-visible, select:focus-visible, [tabindex]:focus-visible {
    outline: 2px solid var(--erp-accent) !important;
    outline-offset: 2px !important;
}

/* Controles planos y sobrios (radio <= 4px, sin sombras pesadas) */
.stButton > button {
    border-radius: var(--erp-radius) !important;
    font-weight: 500 !important;
    font-size: 0.875rem !important;
    padding: 0.42rem 0.9rem !important;
    border: 1px solid var(--erp-border-strong) !important;
    box-shadow: none !important;
    transition: background-color 120ms ease, border-color 120ms ease !important;
}

.stButton > button[kind="primary"] {
    background-color: var(--erp-accent) !important;
    border-color: var(--erp-accent) !important;
    color: #FFFFFF !important;
}

.stButton > button[kind="primary"]:hover {
    background-color: var(--erp-accent-hover) !important;
    border-color: var(--erp-accent-hover) !important;
}

.stButton > button[kind="secondary"]:hover {
    background-color: var(--erp-surface-hover) !important;
    border-color: #94A3B8 !important;
}

div[data-baseweb="select"] > div,
div[data-baseweb="input"] > div {
    border-radius: var(--erp-radius) !important;
    border-color: var(--erp-border-strong) !important;
    box-shadow: none !important;
}

div[data-testid="stVerticalBlockBorderWrapper"] {
    border-radius: var(--erp-radius) !important;
    border-color: var(--erp-border) !important;
    background-color: var(--erp-bg);
}

/* Encabezado principal sobrio */
.erp-page-header {
    border-bottom: 1px solid var(--erp-border);
    padding-bottom: 10px;
    margin-bottom: 14px;
}

.erp-page-title {
    font-size: 1.35rem;
    font-weight: 600;
    color: var(--erp-text);
    margin: 0 0 2px 0;
    line-height: 1.25;
}

.erp-page-subtitle {
    font-size: 0.85rem;
    color: var(--erp-muted);
    margin: 0;
}

.erp-section-title {
    font-size: 0.98rem;
    font-weight: 600;
    color: var(--erp-text);
    margin: 16px 0 8px 0;
    padding-bottom: 4px;
    border-bottom: 1px solid var(--erp-border);
}

/* Tira compacta de KPIs */
.erp-kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
    border: 1px solid var(--erp-border);
    border-radius: var(--erp-radius);
    background: var(--erp-bg);
    overflow: hidden;
    margin: 8px 0 12px 0;
}

.erp-kpi-cell {
    padding: 9px 12px;
    border-right: 1px solid var(--erp-border);
    min-width: 0;
}

.erp-kpi-cell:last-child {
    border-right: none;
}

.erp-kpi-label {
    font-size: 0.74rem;
    color: var(--erp-muted);
    margin-bottom: 2px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.erp-kpi-value {
    font-size: 1.15rem;
    font-weight: 600;
    color: var(--erp-text);
    font-variant-numeric: tabular-nums;
    line-height: 1.25;
}

.erp-kpi-value.val-ok { color: var(--erp-ok-fg); }
.erp-kpi-value.val-warn { color: var(--erp-warn-fg); }
.erp-kpi-value.val-err { color: var(--erp-err-fg); }

/* Badges semánticos apagados */
.erp-badge {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 3px;
    font-size: 0.75rem;
    font-weight: 600;
    line-height: 1.35;
    white-space: nowrap;
    border: 1px solid transparent;
}

.erp-badge.ok {
    color: var(--erp-ok-fg);
    background: var(--erp-ok-bg);
    border-color: var(--erp-ok-bd);
}

.erp-badge.warn {
    color: var(--erp-warn-fg);
    background: var(--erp-warn-bg);
    border-color: var(--erp-warn-bd);
}

.erp-badge.err {
    color: var(--erp-err-fg);
    background: var(--erp-err-bg);
    border-color: var(--erp-err-bd);
}

.erp-badge.muted {
    color: var(--erp-muted);
    background: #F1F5F9;
    border-color: var(--erp-border);
}

/* Alertas planas con borde izquierdo */
.erp-alert {
    padding: 8px 12px;
    margin: 6px 0;
    border-radius: var(--erp-radius);
    border: 1px solid var(--erp-border);
    border-left-width: 3px;
    font-size: 0.84rem;
    line-height: 1.45;
    background: var(--erp-surface);
    color: var(--erp-text);
}

.erp-alert.ok {
    background: #F0FDF4;
    border-color: var(--erp-ok-bd);
    border-left-color: var(--erp-ok-fg);
}

.erp-alert.warn {
    background: #FFFBEB;
    border-color: var(--erp-warn-bd);
    border-left-color: var(--erp-warn-fg);
}

.erp-alert.err {
    background: #FEF2F2;
    border-color: var(--erp-err-bd);
    border-left-color: var(--erp-err-fg);
}

.erp-alert.info {
    background: #F8FAFC;
    border-color: var(--erp-border-strong);
    border-left-color: var(--erp-accent);
}

.erp-alert strong {
    font-weight: 600;
}

/* Panel de cuadre financiero */
.erp-fin-card {
    border: 1px solid var(--erp-border);
    border-radius: var(--erp-radius);
    background: var(--erp-bg);
    margin: 10px 0 14px 0;
    overflow: hidden;
}

.erp-fin-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 10px;
    padding: 8px 12px;
    background: var(--erp-surface);
    border-bottom: 1px solid var(--erp-border);
    font-size: 0.84rem;
    font-weight: 600;
}

.erp-fin-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
}

.erp-fin-cell {
    padding: 8px 12px;
    border-right: 1px solid var(--erp-border);
    text-align: right;
}

.erp-fin-cell:last-child {
    border-right: none;
}

.erp-fin-label {
    font-size: 0.74rem;
    color: var(--erp-muted);
    margin-bottom: 2px;
}

.erp-fin-amount {
    font-size: 0.98rem;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: var(--erp-text);
}

.erp-fin-foot {
    padding: 7px 12px;
    border-top: 1px solid var(--erp-border);
    background: var(--erp-surface);
    font-size: 0.78rem;
    color: var(--erp-muted);
    line-height: 1.45;
}

/* Tablas densas ERP (sin recorte horizontal en textos largos) */
.erp-table-wrap {
    width: 100%;
    overflow-x: auto;
    border: 1px solid var(--erp-border);
    border-radius: var(--erp-radius);
    background: var(--erp-bg);
    margin: 6px 0 12px 0;
}

table.erp-table {
    width: 100%;
    border-collapse: collapse;
    margin: 0 !important;
    font-size: 0.82rem;
    line-height: 1.4;
}

table.erp-table thead th {
    background: var(--erp-surface);
    color: #334155;
    font-weight: 600;
    font-size: 0.76rem;
    text-align: left;
    padding: 8px 10px;
    border-bottom: 1px solid var(--erp-border-strong);
    white-space: nowrap;
}

table.erp-table tbody td {
    padding: 7px 10px;
    border-bottom: 1px solid var(--erp-border);
    vertical-align: top;
    color: var(--erp-text);
}

table.erp-table tbody tr:last-child td {
    border-bottom: none;
}

table.erp-table tbody tr:hover td {
    background: var(--erp-surface);
}

table.erp-table thead th.num,
table.erp-table tbody td.num {
    text-align: right !important;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
}

table.erp-table td.wrap-cell {
    white-space: normal;
    overflow-wrap: anywhere;
    min-width: 220px;
}

table.erp-table td.nowrap-cell {
    white-space: nowrap;
}

.erp-sig-list {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
}

.erp-sig-tag {
    display: inline-block;
    padding: 1px 6px;
    border-radius: 3px;
    font-size: 0.73rem;
    font-weight: 500;
    border: 1px solid var(--erp-border);
    background: var(--erp-surface);
    white-space: nowrap;
}

.erp-sig-tag.ok {
    color: var(--erp-ok-fg);
    background: #F0FDF4;
    border-color: var(--erp-ok-bd);
}

.erp-sig-tag.err {
    color: var(--erp-err-fg);
    background: #FEF2F2;
    border-color: var(--erp-err-bd);
}

.erp-sig-tag.warn {
    color: var(--erp-warn-fg);
    background: #FFFBEB;
    border-color: var(--erp-warn-bd);
}

.erp-meta-bar {
    font-size: 0.79rem;
    color: var(--erp-muted);
    padding: 6px 10px;
    border: 1px solid var(--erp-border);
    border-radius: var(--erp-radius);
    background: var(--erp-surface);
    margin-bottom: 10px;
}

.erp-queue-row {
    font-size: 0.85rem;
    padding: 4px 0;
}

.erp-mono {
    font-variant-numeric: tabular-nums;
}

@media (prefers-reduced-motion: reduce) {
    *, *::before, *::after {
        transition-duration: 0.01ms !important;
        animation-duration: 0.01ms !important;
    }
}
</style>
"""


def _esc(texto: object) -> str:
    return html.escape(str(texto if texto is not None else ""), quote=True)


def _badge_html(texto: str, nivel: str = "muted") -> str:
    return f'<span class="erp-badge {nivel}">{_esc(texto)}</span>'


def _alert_html(titulo: str, cuerpo: str, nivel: str = "info") -> str:
    prefijo = f"<strong>{_esc(titulo)}:</strong> " if titulo else ""
    return f'<div class="erp-alert {nivel}" role="status">{prefijo}{_esc(cuerpo)}</div>'


def _kpi_strip_html(items: list[tuple[str, str, str]]) -> str:
    """Renderiza una tira compacta de métricas: [(etiqueta, valor, clase_color)]."""
    celdas = []
    for etiqueta, valor, clase in items:
        cls_attr = f"erp-kpi-value {clase}".strip()
        celdas.append(
            f'<div class="erp-kpi-cell">'
            f'<div class="erp-kpi-label">{_esc(etiqueta)}</div>'
            f'<div class="{cls_attr}">{_esc(valor)}</div>'
            f"</div>"
        )
    return f'<div class="erp-kpi-grid">{"".join(celdas)}</div>'


def _limpiar_estado_legado(estado: str) -> tuple[str, str]:
    """Normaliza estados guardados previamente en historial.json (con o sin emojis)."""
    limpio = (estado or "").strip()
    for pref in ("✅", "⚠️", "🔒", "❌"):
        limpio = limpio.replace(pref, "").strip()
    low = limpio.lower()
    if "completo" in low or "todo ok" in low:
        return "Completo", "ok"
    if "error" in low or "contraseña" in low:
        return limpio or "Error", "err"
    return limpio or "Con novedades", "warn"


def _abrir_carpeta_en_explorador(ruta: Path, ruta_raiz: Path) -> None:
    if not es_ruta_dentro_de(ruta, ruta_raiz) or not ruta.exists() or not ruta.is_dir():
        st.error("La carpeta solicitada no es válida o está fuera de la ruta configurada.")
        return
    try:
        if os.name == "nt":
            os.startfile(str(ruta.resolve()))  # type: ignore[attr-defined]
    except Exception:
        st.warning("No se pudo abrir el Explorador de Windows automáticamente.")


def _render_cuadre_financiero(report: ContractReport) -> None:
    vf = report.validacion_financiera
    if vf.estado == "SIN_EGRESOS" and vf.valor_contrato is None:
        return

    mapa_estado = {
        "CUADRA": ("Cuadra exacto", "ok"),
        "CUADRA_CON_LIBERACION": ("Cuadra con liberación", "ok"),
        "NO_CUADRA": ("Descuadre detectado", "err"),
        "NO_VERIFICABLE": ("No verificable por OCR", "warn"),
        "SIN_EGRESOS": ("Sin egresos", "muted"),
    }
    etiqueta_est, nivel_est = mapa_estado.get(vf.estado, ("Sin datos", "muted"))

    val_cto = formatear_cop(vf.valor_contrato) if vf.valor_contrato is not None else "—"
    val_egr = formatear_cop(vf.suma_egresos) if vf.egresos_detalle else "—"
    val_lib = formatear_cop(vf.saldo_liberado) if vf.saldo_liberado is not None else "—"
    if vf.estado in ("CUADRA", "CUADRA_CON_LIBERACION"):
        val_diff = "$ 0,00"
        cls_diff = "val-ok"
    elif vf.estado == "NO_CUADRA":
        val_diff = formatear_cop(vf.diferencia)
        cls_diff = "val-err"
    else:
        val_diff = "—"
        cls_diff = ""

    fuente_txt = f" ({vf.fuente_valor_contrato})" if vf.fuente_valor_contrato else ""
    detalle_partes: list[str] = []
    if vf.egresos_detalle:
        for e in vf.egresos_detalle:
            monto = formatear_cop(e["valor_bruto"]) if e["valor_bruto"] is not None else "N/D"
            detalle_partes.append(f"{e['archivo']}: {monto}")
    pie_txt = vf.mensaje
    if detalle_partes:
        pie_txt = f"{vf.mensaje} — Detalle: {' | '.join(detalle_partes)}"
    pie_txt = pie_txt.replace("$ ", "$\u00a0")
    val_cto = val_cto.replace("$ ", "$\u00a0")
    val_egr = val_egr.replace("$ ", "$\u00a0")
    val_lib = val_lib.replace("$ ", "$\u00a0")
    val_diff = val_diff.replace("$ ", "$\u00a0")

    bloque = (
        '<div class="erp-fin-card">'
        '<div class="erp-fin-header">'
        f'<span>Cuadre financiero (Egresos vs. Contrato{_esc(fuente_txt)})</span>'
        f'{_badge_html(etiqueta_est, nivel_est)}'
        "</div>"
        '<div class="erp-fin-grid">'
        '<div class="erp-fin-cell">'
        '<div class="erp-fin-label">Valor del contrato</div>'
        f'<div class="erp-fin-amount">{_esc(val_cto)}</div>'
        "</div>"
        '<div class="erp-fin-cell">'
        f'<div class="erp-fin-label">Suma egresos ({len(vf.egresos_detalle)})</div>'
        f'<div class="erp-fin-amount">{_esc(val_egr)}</div>'
        "</div>"
        '<div class="erp-fin-cell">'
        '<div class="erp-fin-label">Saldo liberado (#14)</div>'
        f'<div class="erp-fin-amount">{_esc(val_lib)}</div>'
        "</div>"
        '<div class="erp-fin-cell">'
        '<div class="erp-fin-label">Diferencia</div>'
        f'<div class="erp-fin-amount {cls_diff}">{_esc(val_diff)}</div>'
        "</div>"
        "</div>"
        f'<div class="erp-fin-foot">{_esc(pie_txt)}</div>'
        "</div>"
    )
    st.markdown(bloque, unsafe_allow_html=True)


def _render_tabla_checklist(report: ContractReport) -> None:
    st.markdown(
        '<div class="erp-section-title">Checklist de documentos (1–13 obligatorios, #14 opcional)</div>',
        unsafe_allow_html=True,
    )

    filas_html: list[str] = []
    for d in report.documentos_auditoria:
        archivos_col = ", ".join(d.archivos_generados) if d.archivos_generados else d.nombre_archivo

        if not d.encontrado and not d.obligatorio:
            estado_badge = _badge_html("Opcional", "muted")
            cto_html = '<span style="color:#64748B;">—</span>'
            hojas_txt = "—"
            firmas_html = '<span style="color:#64748B;">—</span>'
            obs = "No incluido en este contrato"
        elif not d.encontrado:
            estado_badge = _badge_html("Faltante", "err")
            cto_html = '<span style="color:#64748B;">—</span>'
            hojas_txt = "0"
            firmas_html = '<span style="color:#64748B;">—</span>'
            obs = "No se encontró el archivo"
        else:
            if d.cumple_todo:
                estado_badge = _badge_html("Cumple", "ok")
            elif not d.contrato_coincide:
                estado_badge = _badge_html("Otro contrato", "err")
            elif any(f.estado == "SIN_FIRMA" for f in d.firmas):
                estado_badge = _badge_html("Sin firma", "err")
            else:
                estado_badge = _badge_html("Revisar", "warn")

            if d.numero_contrato_detectado:
                if d.contrato_coincide:
                    cto_html = _badge_html(d.numero_contrato_detectado, "ok")
                else:
                    esp_txt = f" ≠ {d.numero_contrato_esperado}" if d.numero_contrato_esperado else ""
                    cto_html = _badge_html(f"{d.numero_contrato_detectado}{esp_txt}", "err")
            else:
                cto_html = _badge_html("N/D", "muted")

            hojas_txt = str(d.paginas_encontradas)
            if d.alerta_paginas or d.secciones_faltantes:
                hojas_txt = f"{d.paginas_encontradas} (revisar)"

            if d.firmas:
                tags: list[str] = []
                for f in d.firmas:
                    pref = f"{f.doc_archivo.removesuffix('.pdf')} · " if d.instancias_cantidad > 1 else ""
                    if f.estado == "FIRMADO":
                        tags.append(f'<span class="erp-sig-tag ok">{_esc(pref + f.rol)}: OK</span>')
                    elif f.estado == "SIN_FIRMA":
                        tags.append(f'<span class="erp-sig-tag err">{_esc(pref + f.rol)}: Falta</span>')
                    else:
                        tags.append(f'<span class="erp-sig-tag warn">{_esc(pref + f.rol)}: Dudosa</span>')
                firmas_html = f'<div class="erp-sig-list">{"".join(tags)}</div>'
            else:
                firmas_html = '<span style="color:#64748B;">No requiere</span>'

            partes_obs: list[str] = []
            if not d.obligatorio:
                partes_obs.append("Opcional incluido")
            if not d.contrato_coincide:
                partes_obs.append(
                    f"N° contrato {d.numero_contrato_detectado} no coincide con carpeta ({d.numero_contrato_esperado})"
                )
            if d.paginas_rotadas:
                partes_obs.append(f"{d.paginas_rotadas} pág. enderezada(s)")
            if d.alerta_paginas:
                partes_obs.append(d.alerta_paginas)
            if d.secciones_faltantes:
                partes_obs.append("No detectado: " + ", ".join(d.secciones_faltantes[:4]))
            obs = " | ".join(partes_obs) if partes_obs else "Completo y verificado"

        filas_html.append(
            "<tr>"
            f'<td class="num">{d.numero}</td>'
            f'<td class="nowrap-cell"><strong>{_esc(archivos_col)}</strong></td>'
            f'<td class="nowrap-cell">{estado_badge}</td>'
            f'<td class="num">{cto_html}</td>'
            f'<td class="num">{_esc(hojas_txt)}</td>'
            f"<td>{firmas_html}</td>"
            f'<td class="wrap-cell">{_esc(obs)}</td>'
            "</tr>"
        )

    tabla = (
        '<div class="erp-table-wrap">'
        '<table class="erp-table">'
        "<thead><tr>"
        '<th class="num">#</th>'
        "<th>Documento</th>"
        "<th>Estado</th>"
        '<th class="num">N° Contrato</th>'
        '<th class="num">Hojas</th>'
        "<th>Firmas</th>"
        "<th>Observaciones</th>"
        "</tr></thead>"
        f'<tbody>{"".join(filas_html)}</tbody>'
        "</table></div>"
    )
    st.markdown(tabla, unsafe_allow_html=True)


def _miniatura_pagina_bytes(img_bgr: object, max_ancho: int = 520) -> bytes | None:
    """Genera una miniatura JPEG ligera para revisar páginas en el panel de corrección."""
    if img_bgr is None:
        return None
    try:
        h, w = img_bgr.shape[:2]  # type: ignore[attr-defined]
        if w > max_ancho:
            escala = max_ancho / float(w)
            img_bgr = cv2.resize(img_bgr, (max_ancho, int(h * escala)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", img_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        return buf.tobytes() if ok else None
    except Exception:
        return None


def _render_panel_correccion(
    report: ContractReport,
    config: dict,
    catalogo: dict,
    contexto_key: str,
    on_report_updated: Callable[[ContractReport], None],
    expandido_por_defecto: bool = False,
) -> None:
    """Panel interactivo para reasignar páginas mal clasificadas, rescatar omitidas/originales y enseñar."""
    if not report.paginas_clasificadas and not report.paginas_omitidas:
        return

    n_otros = sum(1 for _, clf in report.paginas_clasificadas if clf.doc_id == "otros_documentos")
    n_omit = len(report.paginas_omitidas)
    partes_tit: list[str] = []
    if n_otros > 0:
        partes_tit.append(f"{n_otros} pág. en Otros documentos")
    if n_omit > 0:
        partes_tit.append(f"{n_omit} pág. omitida(s)")
    titulo_exp = (
        f"Corregir clasificación y enseñar ({' · '.join(partes_tit)})"
        if partes_tit
        else "Corregir clasificación y enseñar al programa"
    )

    with st.expander(titulo_exp, expanded=expandido_por_defecto):
        st.caption(
            "Si alguna página cayó en Otros documentos, quedó en el documento equivocado o fue omitida, "
            "cámbiale el tipo aquí y presiona Aplicar correcciones y reordenar. Para documentos múltiples "
            "(Actas de recibido, Órdenes de pago y Egresos), el programa recalcula automáticamente la "
            "numeración (1, 2, 3, 4…) y guarda lo aprendido para futuros contratos."
        )

        # Opciones de clasificación (1..14 + 15 Otros documentos)
        opciones_doc: list[tuple[str, str]] = []
        for d in catalogo["documentos"]:
            suf = " (admite varios)" if d.get("permite_multiples", False) else ""
            opciones_doc.append((d["id"], f"{d['numero']} - {d['nombre']}{suf}"))
        num_otros = catalogo["otros_documentos"].get("numero", 15)
        opciones_doc.append((catalogo["otros_documentos"]["id"], f"{num_otros} - Otros documentos"))

        doc_ids_ord = [o[0] for o in opciones_doc]
        doc_labels = {o[0]: o[1] for o in opciones_doc}

        # Filtro de vista + botón para rescatar todas las hojas del respaldo original
        archivos_presentes = sorted(
            set(report.paginas_por_archivo_final.values())
            | {clf.nombre_archivo for _, clf in report.paginas_clasificadas}
        )
        filtro_opts = []
        if n_omit > 0:
            filtro_opts.append(f"Páginas omitidas / descartadas ({n_omit} pág.)")
        if n_otros > 0:
            filtro_opts.append(f"Solo Otros documentos ({n_otros} pág.)")
        filtro_opts.append(f"Todas las páginas del contrato ({len(report.paginas_clasificadas)} pág.)")
        otros_arch_actual = report.otros_documentos_archivo or catalogo["otros_documentos"]["nombre_archivo"]
        for arch in archivos_presentes:
            if arch != otros_arch_actual and arch != catalogo["otros_documentos"]["nombre_archivo"]:
                filtro_opts.append(f"Archivo: {arch}")

        tiene_respaldo = obtener_ultimo_respaldo_carpeta(Path(report.carpeta_contrato)) is not None
        f_col1, f_col2 = st.columns([3.2, 2.0])
        with f_col1:
            filtro_sel = st.selectbox(
                "Mostrar páginas de",
                options=filtro_opts,
                index=0,
                key=f"corr_filtro_{contexto_key}",
            )
        with f_col2:
            if tiene_respaldo:
                st.markdown('<div style="height:26px;"></div>', unsafe_allow_html=True)
                if st.button(
                    "Cargar páginas del respaldo original",
                    width="stretch",
                    key=f"corr_load_orig_{contexto_key}",
                    help="Lee todas las páginas del último respaldo en _originales/ para rescatar cualquier hoja que haya faltado.",
                ):
                    with st.spinner("Cargando todas las páginas del último respaldo original…"):
                        rep_resp = cargar_reporte_desde_ultimo_respaldo(
                            carpeta_contrato=Path(report.carpeta_contrato),
                            config=config,
                            catalogo=catalogo,
                            colegio_esperado=report.validacion_contexto.colegio_esperado,
                            vigencia_esperada=report.validacion_contexto.vigencia_esperada,
                            contrato_esperado=report.validacion_contexto.contrato_esperado,
                        )
                    if rep_resp is not None:
                        on_report_updated(rep_resp)
                        st.session_state[f"corr_ok_msg_{contexto_key}"] = (
                            f"Se cargaron las {rep_resp.total_paginas_entrada} páginas del respaldo original. "
                            "Reasigna la hoja faltante y haz clic en Aplicar correcciones y reordenar."
                        )
                        st.rerun()

        correcciones_sel: dict[int, str] = {}

        if filtro_sel.startswith("Páginas omitidas"):
            cols = st.columns(2)
            opciones_rescate = ["__omitida__"] + doc_ids_ord
            for idx, (pg_om, motivo_om) in enumerate(report.paginas_omitidas):
                with cols[idx % 2]:
                    with st.container(border=True):
                        st.markdown(
                            f"**Pág. #{pg_om.global_index + 1}** &nbsp; {_badge_html('Omitida', 'warn')}",
                            unsafe_allow_html=True,
                        )
                        st.caption(
                            f"Origen: {pg_om.source_pdf.name} (pág. {pg_om.source_page_index + 1}) · {motivo_om}"
                        )
                        mini = _miniatura_pagina_bytes(pg_om.image_bgr)
                        if mini:
                            st.image(mini, width="stretch")
                        rescate_id = st.selectbox(
                            "Rescatar y clasificar como",
                            options=opciones_rescate,
                            index=0,
                            format_func=lambda x: "Dejar omitida" if x == "__omitida__" else doc_labels.get(x, x),
                            filter_mode="contains",
                            key=f"corr_om_{contexto_key}_{report.fecha_proceso}_{pg_om.global_index}",
                        )
                        if rescate_id != "__omitida__":
                            correcciones_sel[pg_om.global_index] = rescate_id
        else:
            if filtro_sel.startswith("Solo Otros documentos"):
                items_visibles = [
                    (pg, clf) for pg, clf in report.paginas_clasificadas if clf.doc_id == "otros_documentos"
                ]
            elif filtro_sel.startswith("Archivo: "):
                arch_obj = filtro_sel.removeprefix("Archivo: ")
                items_visibles = [
                    (pg, clf)
                    for pg, clf in report.paginas_clasificadas
                    if report.paginas_por_archivo_final.get(pg.global_index, clf.nombre_archivo) == arch_obj
                ]
            else:
                items_visibles = list(report.paginas_clasificadas)

            if not items_visibles:
                st.info("No hay páginas para mostrar con este filtro.")
                return

            cols = st.columns(2)
            for idx, (pg, clf) in enumerate(items_visibles):
                arch_actual = report.paginas_por_archivo_final.get(pg.global_index, clf.nombre_archivo)
                with cols[idx % 2]:
                    with st.container(border=True):
                        st.markdown(
                            f"**Pág. #{pg.global_index + 1}** &nbsp; {_badge_html(arch_actual, 'muted')}",
                            unsafe_allow_html=True,
                        )
                        st.caption(
                            f"Origen: {pg.source_pdf.name} (pág. {pg.source_page_index + 1}) · Método: {clf.metodo}"
                        )
                        mini = _miniatura_pagina_bytes(pg.image_bgr)
                        if mini:
                            st.image(mini, width="stretch")
                        idx_actual = doc_ids_ord.index(clf.doc_id) if clf.doc_id in doc_ids_ord else len(doc_ids_ord) - 1
                        nuevo_id = st.selectbox(
                            "Clasificar como",
                            options=doc_ids_ord,
                            index=idx_actual,
                            format_func=lambda x: doc_labels.get(x, x),
                            filter_mode="contains",
                            key=f"corr_pg_{contexto_key}_{report.fecha_proceso}_{pg.global_index}",
                        )
                        if nuevo_id != clf.doc_id:
                            correcciones_sel[pg.global_index] = nuevo_id

        c_chk, c_btn = st.columns([3, 2])
        with c_chk:
            ensenar_chk = st.checkbox(
                "Recordar estas correcciones para futuros contratos (aprendizaje local)",
                value=True,
                key=f"corr_ensenar_{contexto_key}",
            )
        with c_btn:
            aplicar = st.button(
                f"Aplicar correcciones y reordenar ({len(correcciones_sel)})",
                type="primary",
                width="stretch",
                disabled=(len(correcciones_sel) == 0),
                key=f"corr_btn_apply_{contexto_key}",
            )

        if aplicar and correcciones_sel:
            with st.spinner("Reordenando archivos, recalculando numeración de egresos y guardando aprendizaje…"):
                nuevo_rep, n_ap = reorganizar_con_correcciones(
                    report=report,
                    correcciones=correcciones_sel,
                    config=config,
                    catalogo=catalogo,
                    ensenar=ensenar_chk,
                )
            on_report_updated(nuevo_rep)
            msg_ap = f" y se guardaron {n_ap} regla(s) nueva(s) en el aprendizaje local" if n_ap > 0 else ""
            st.session_state[f"corr_ok_msg_{contexto_key}"] = (
                f"Contrato reordenado con {len(correcciones_sel)} corrección(es){msg_ap}."
            )
            st.rerun()


def _render_editor_orden_paginas(
    report: ContractReport,
    config: dict,
    catalogo: dict,
    contexto_key: str,
    on_report_updated: Callable[[ContractReport], None],
) -> None:
    """
    Barra compacta debajo del Checklist (Opción A) con acceso en 1 clic al visor/editor visual
    de páginas para TODOS los documentos generados (tanto de 1 página como multipágina):
    permite reordenar hojas, mover una hoja colada a otro documento (ej. 15 Otros documentos)
    o eliminarla de los PDFs generados, guardando el aprendizaje local.
    """
    if not report.paginas_clasificadas:
        return

    # Agrupar páginas por archivo final respetando orden del catálogo (1 página y multipágina)
    pags_por_archivo: dict[str, list[tuple[object, object]]] = {}
    orden_archivos: list[str] = []
    for d in report.documentos_auditoria:
        for nom_a in d.archivos_generados:
            if nom_a not in pags_por_archivo:
                pags_por_archivo[nom_a] = []
                orden_archivos.append(nom_a)
    otros_nom = report.otros_documentos_archivo or catalogo["otros_documentos"]["nombre_archivo"]
    if report.otros_documentos_paginas >= 1 and otros_nom not in pags_por_archivo:
        pags_por_archivo[otros_nom] = []
        orden_archivos.append(otros_nom)

    for pg, clf in report.paginas_clasificadas:
        arch = report.paginas_por_archivo_final.get(pg.global_index, clf.nombre_archivo)
        if arch in pags_por_archivo:
            pags_por_archivo[arch].append((pg, clf))

    disponibles = [(nom, pags_por_archivo[nom]) for nom in orden_archivos if len(pags_por_archivo[nom]) >= 1]
    if not disponibles:
        return

    sel_key = f"ord_doc_activo_{contexto_key}"
    activo: str | None = st.session_state.get(sel_key)
    nombres_disp = [m[0] for m in disponibles]
    if activo not in nombres_disp:
        activo = None

    st.markdown(
        '<div style="font-size:0.79rem;color:#475569;margin:4px 0 6px 0;">'
        "<strong>Ver, ordenar o quitar páginas de un documento:</strong> haz clic en cualquier archivo para revisar sus hojas, reordenarlas, moverlas a otro documento o eliminarlas."
        "</div>",
        unsafe_allow_html=True,
    )

    n_cols = min(3, len(disponibles))
    btn_cols = st.columns(n_cols)
    for idx_m, (nom_a, lista_p) in enumerate(disponibles):
        es_activo = nom_a == activo
        with btn_cols[idx_m % n_cols]:
            if st.button(
                f"{nom_a.removesuffix('.pdf')} ({len(lista_p)} pág.)",
                type="primary" if es_activo else "secondary",
                width="stretch",
                key=f"ord_open_{contexto_key}_{idx_m}_{nom_a}",
            ):
                if es_activo:
                    st.session_state[sel_key] = None
                else:
                    st.session_state[sel_key] = nom_a
                    buf_key = f"ord_buf_{contexto_key}_{nom_a}"
                    st.session_state[buf_key] = [pg.global_index for pg, _ in lista_p]  # type: ignore[attr-defined]
                    st.session_state[f"ord_act_{contexto_key}_{nom_a}"] = {}
                st.rerun()

    if not activo:
        return

    lista_actual = pags_por_archivo[activo]
    mapa_pg = {pg.global_index: (pg, clf) for pg, clf in lista_actual}  # type: ignore[attr-defined]
    orden_original = [pg.global_index for pg, _ in lista_actual]  # type: ignore[attr-defined]
    doc_id_actual = lista_actual[0][1].doc_id  # type: ignore[attr-defined]

    buf_key = f"ord_buf_{contexto_key}_{activo}"
    act_key = f"ord_act_{contexto_key}_{activo}"
    orden_trabajo: list[int] = list(st.session_state.get(buf_key, orden_original))
    if set(orden_trabajo) != set(orden_original) or len(orden_trabajo) != len(orden_original):
        orden_trabajo = list(orden_original)
        st.session_state[buf_key] = orden_trabajo

    acciones_map: dict[int, str] = dict(st.session_state.get(act_key, {}))
    # Limpiar posibles índices antiguos
    acciones_map = {k: v for k, v in acciones_map.items() if k in mapa_pg}

    # Construir opciones de destino para cada tarjeta
    otros_id = str(catalogo["otros_documentos"]["id"])
    num_otros = catalogo["otros_documentos"].get("numero", 15)
    opciones_accion: list[tuple[str, str]] = [("__mantener__", "Mantener en este PDF")]
    if doc_id_actual != otros_id:
        opciones_accion.append((otros_id, f"Mover a: {num_otros} - Otros documentos"))
    opciones_accion.append(("__eliminar__", "Eliminar hoja de los PDFs"))
    for d in catalogo["documentos"]:
        if d["id"] == doc_id_actual:
            continue
        suf = " (varios)" if d.get("permite_multiples", False) else ""
        opciones_accion.append((str(d["id"]), f"Mover a: {d['numero']} - {d['nombre']}{suf}"))

    accion_ids = [o[0] for o in opciones_accion]
    accion_labels = {o[0]: o[1] for o in opciones_accion}

    n_pags = len(orden_trabajo)
    reasignaciones: dict[int, str] = {
        g: dest for g, dest in acciones_map.items() if dest not in ("__mantener__", "__eliminar__")
    }
    eliminadas: set[int] = {g for g, dest in acciones_map.items() if dest == "__eliminar__"}
    orden_conservadas = [g for g in orden_trabajo if g not in reasignaciones and g not in eliminadas]
    hubo_cambios = (
        orden_trabajo != orden_original
        or bool(reasignaciones)
        or bool(eliminadas)
    )

    with st.container(border=True):
        hdr_c1, hdr_c2 = st.columns([4.5, 1.0])
        with hdr_c1:
            estado_ed = _badge_html("Con cambios sin guardar", "warn") if hubo_cambios else _badge_html("Sin cambios", "muted")
            etq_hojas = "1 hoja" if n_pags == 1 else f"{n_pags} hojas"
            st.markdown(
                f"**Visor y editor de páginas — {_esc(activo)}** ({etq_hojas}) &nbsp; {estado_ed}",
                unsafe_allow_html=True,
            )
            st.caption(
                "Reordena hojas, mueve una hoja colada a 15 - Otros documentos (u otro documento) o elimínala, y presiona Aplicar cambios del documento."
            )
        with hdr_c2:
            if st.button("Cerrar", width="stretch", key=f"ord_close_{contexto_key}_{activo}"):
                st.session_state[sel_key] = None
                st.rerun()

        n_grid_cols = 3 if n_pags >= 3 else (2 if n_pags == 2 else 2)
        cols_grid = st.columns(n_grid_cols)
        for pos_idx, gidx in enumerate(orden_trabajo):
            pg, clf = mapa_pg[gidx]
            dest_actual = acciones_map.get(gidx, "__mantener__")
            with cols_grid[pos_idx % n_grid_cols]:
                with st.container(border=True):
                    if dest_actual == "__eliminar__":
                        b_est = _badge_html("Se eliminará", "err")
                    elif dest_actual != "__mantener__":
                        b_est = _badge_html("Se moverá", "warn")
                    else:
                        b_est = _badge_html(f"Orig. pág. {pg.source_page_index + 1}", "muted")

                    st.markdown(
                        f"**Pág. {pos_idx + 1} de {n_pags}** &nbsp; {b_est}",
                        unsafe_allow_html=True,
                    )
                    mini = _miniatura_pagina_bytes(pg.image_bgr, max_ancho=420)
                    if mini:
                        st.image(mini, width="stretch")

                    if n_pags >= 2:
                        mv1, mv2 = st.columns(2)
                        with mv1:
                            if st.button(
                                "← Antes",
                                width="stretch",
                                disabled=(pos_idx == 0),
                                key=f"ord_left_{contexto_key}_{activo}_{pos_idx}_{gidx}",
                            ):
                                orden_trabajo[pos_idx - 1], orden_trabajo[pos_idx] = (
                                    orden_trabajo[pos_idx],
                                    orden_trabajo[pos_idx - 1],
                                )
                                st.session_state[buf_key] = orden_trabajo
                                st.rerun()
                        with mv2:
                            if st.button(
                                "Después →",
                                width="stretch",
                                disabled=(pos_idx == n_pags - 1),
                                key=f"ord_right_{contexto_key}_{activo}_{pos_idx}_{gidx}",
                            ):
                                orden_trabajo[pos_idx + 1], orden_trabajo[pos_idx] = (
                                    orden_trabajo[pos_idx],
                                    orden_trabajo[pos_idx + 1],
                                )
                                st.session_state[buf_key] = orden_trabajo
                                st.rerun()

                    if n_pags >= 3:
                        nueva_pos = st.selectbox(
                            "Posición en este PDF",
                            options=list(range(1, n_pags + 1)),
                            index=pos_idx,
                            format_func=lambda n: f"Posición {n}",
                            key=f"ord_jump_{contexto_key}_{activo}_{pos_idx}_{gidx}",
                        )
                        if nueva_pos - 1 != pos_idx:
                            elem = orden_trabajo.pop(pos_idx)
                            orden_trabajo.insert(nueva_pos - 1, elem)
                            st.session_state[buf_key] = orden_trabajo
                            st.rerun()

                    idx_ac = accion_ids.index(dest_actual) if dest_actual in accion_ids else 0
                    nueva_accion = st.selectbox(
                        "Acción sobre esta hoja",
                        options=accion_ids,
                        index=idx_ac,
                        format_func=lambda x: accion_labels.get(x, x),
                        filter_mode="contains",
                        key=f"ord_dest_{contexto_key}_{report.fecha_proceso}_{activo}_{gidx}",
                    )
                    if nueva_accion != dest_actual:
                        if nueva_accion == "__mantener__":
                            acciones_map.pop(gidx, None)
                        else:
                            acciones_map[gidx] = nueva_accion
                        st.session_state[act_key] = acciones_map
                        st.rerun()

        act_c1, act_c2, act_c3 = st.columns([2.8, 1.3, 1.9])
        with act_c1:
            ap_orden_chk = st.checkbox(
                "Guardar cambios en el aprendizaje local para futuros contratos",
                value=True,
                key=f"ord_ap_chk_{contexto_key}_{activo}",
            )
        with act_c2:
            if st.button(
                "Restablecer",
                width="stretch",
                disabled=(not hubo_cambios),
                key=f"ord_reset_{contexto_key}_{activo}",
            ):
                st.session_state[buf_key] = list(orden_original)
                st.session_state[act_key] = {}
                st.rerun()
        with act_c3:
            if st.button(
                "Aplicar cambios del documento",
                type="primary",
                width="stretch",
                disabled=(not hubo_cambios),
                key=f"ord_save_{contexto_key}_{activo}",
            ):
                with st.spinner(f"Aplicando cambios en {activo} y re-verificando contrato…"):
                    rep_upd, stats = aplicar_edicion_paginas_archivo(
                        report=report,
                        nombre_archivo_objetivo=activo,
                        orden_conservadas=orden_conservadas,
                        reasignaciones=reasignaciones,
                        eliminadas=eliminadas,
                        config=config,
                        catalogo=catalogo,
                        ensenar=ap_orden_chk,
                    )
                st.session_state[buf_key] = []
                st.session_state[act_key] = {}
                st.session_state[sel_key] = None
                on_report_updated(rep_upd)
                partes_msg: list[str] = [f"Cambios aplicados en {activo}"]
                if stats["movidas"]:
                    partes_msg.append(f"{stats['movidas']} hoja(s) movida(s)")
                if stats["eliminadas"]:
                    partes_msg.append(f"{stats['eliminadas']} hoja(s) eliminada(s) de los PDFs")
                if stats["reglas_clasif"]:
                    partes_msg.append(f"{stats['reglas_clasif']} regla(s) aprendida(s) en clasificación")
                if stats["reglas_orden"]:
                    partes_msg.append(f"{stats['reglas_orden']} pág(s) guardada(s) en aprendizaje de orden")
                st.session_state[f"corr_ok_msg_{contexto_key}"] = " · ".join(partes_msg) + "."
                st.rerun()


def _mostrar_reporte(
    report: ContractReport,
    config: dict | None = None,
    catalogo: dict | None = None,
    contexto_key: str = "ind",
    on_report_updated: Callable[[ContractReport], None] | None = None,
    expandir_correccion: bool = False,
) -> None:
    nombre_cto = Path(report.carpeta_contrato).name
    st.markdown(
        f'<div class="erp-section-title">Resumen de revisión — {_esc(nombre_cto)}</div>',
        unsafe_allow_html=True,
    )

    ok_corr_msg = st.session_state.pop(f"corr_ok_msg_{contexto_key}", None)
    if ok_corr_msg:
        st.markdown(_alert_html("Corrección aplicada", ok_corr_msg, "ok"), unsafe_allow_html=True)

    if report.errores:
        for err in report.errores:
            st.markdown(_alert_html("Proceso detenido", err, "err"), unsafe_allow_html=True)
        return

    # 1. KPIs compactos
    total_ob = len(report.documentos_obligatorios)
    completos_ob = len(report.documentos_ok)
    faltantes = len(report.documentos_faltantes)
    alertas_pags = len(report.documentos_con_alerta_paginas)
    alertas_firmas = len(report.alertas_firmas)
    alertas_cto = len(report.documentos_con_alerta_contrato)
    total_ollama = report.llamadas_ollama_clasificacion + report.llamadas_ollama_firmas

    st.markdown(
        _kpi_strip_html(
            [
                ("Obligatorios OK", f"{completos_ob}/{total_ob}", "val-ok" if completos_ob == total_ob else "val-warn"),
                ("Docs faltantes", str(faltantes), "val-err" if faltantes > 0 else "val-ok"),
                ("Alertas páginas", str(alertas_pags), "val-warn" if alertas_pags > 0 else "val-ok"),
                ("Alertas firmas", str(alertas_firmas), "val-err" if alertas_firmas > 0 else "val-ok"),
                ("Otro N° contrato", str(alertas_cto), "val-err" if alertas_cto > 0 else "val-ok"),
                ("Tiempo", f"{report.duracion_segundos:.1f} s", ""),
            ]
        ),
        unsafe_allow_html=True,
    )

    # 2. Estado general y avisos de contexto (no bloquean)
    if faltantes == 0 and alertas_pags == 0 and alertas_firmas == 0 and alertas_cto == 0:
        st.markdown(
            _alert_html(
                "Expediente completo",
                "Todos los documentos obligatorios (y opcionales incluidos) están completos, ordenados, con N° de contrato coincidente, todas sus hojas y firmas.",
                "ok",
            ),
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            _alert_html(
                "Organizado con novedades",
                f"Los documentos encontrados quedaron ordenados con numeración consecutiva en la carpeta. "
                f"Pendientes por revisar: {faltantes} faltante(s), {alertas_pags} alerta(s) de páginas, "
                f"{alertas_firmas} alerta(s) de firmas y {alertas_cto} con N° de contrato distinto.",
                "info",
            ),
            unsafe_allow_html=True,
        )

    vc = report.validacion_contexto
    if vc.warning_colegio:
        st.markdown(_alert_html("Colegio", vc.warning_colegio, "warn"), unsafe_allow_html=True)
    if vc.warning_vigencia:
        st.markdown(_alert_html("Vigencia", vc.warning_vigencia, "warn"), unsafe_allow_html=True)
    if vc.warning_contrato:
        st.markdown(_alert_html("Número de contrato", vc.warning_contrato, "warn"), unsafe_allow_html=True)
    if report.archivos_no_soportados:
        st.markdown(
            _alert_html(
                "Archivos no soportados",
                f"Se dejaron intactos en la carpeta sin procesar: {', '.join(report.archivos_no_soportados)}.",
                "warn",
            ),
            unsafe_allow_html=True,
        )
    for adv in report.advertencias_generales:
        st.markdown(_alert_html("Aviso", adv, "warn"), unsafe_allow_html=True)

    # 3. Cuadre financiero
    _render_cuadre_financiero(report)

    # 4. Checklist 1-14
    _render_tabla_checklist(report)

    # 4.5 Editor visual de orden de páginas (Opción A: barra compacta justo debajo del Checklist)
    if config is not None and catalogo is not None and on_report_updated is not None:
        _render_editor_orden_paginas(
            report=report,
            config=config,
            catalogo=catalogo,
            contexto_key=contexto_key,
            on_report_updated=on_report_updated,
        )

    extras_info: list[str] = []
    if report.otros_documentos_paginas > 0:
        extras_info.append(
            f"Otros documentos: {report.otros_documentos_archivo} ({report.otros_documentos_paginas} pág.)"
        )
    if report.fotos_convertidas > 0:
        extras_info.append(f"Fotos convertidas a PDF: {report.fotos_convertidas}")
    if report.paginas_en_blanco_omitidas > 0:
        extras_info.append(f"Hojas 100% en blanco omitidas: {report.paginas_en_blanco_omitidas}")
    if extras_info:
        st.markdown(
            f'<div class="erp-meta-bar">{_esc("  |  ".join(extras_info))}</div>',
            unsafe_allow_html=True,
        )

    # 5. Alertas detalladas de páginas y firmas con recorte visual
    if report.documentos_con_alerta_paginas:
        st.markdown(
            '<div class="erp-section-title">Detalle de alertas de páginas</div>',
            unsafe_allow_html=True,
        )
        for d in report.documentos_con_alerta_paginas:
            nombre_doc = ", ".join(d.archivos_generados) or d.nombre_archivo
            cuerpo = d.alerta_paginas or ""
            if d.secciones_faltantes:
                cuerpo += f" Secciones no detectadas: {', '.join(d.secciones_faltantes)}."
            st.markdown(_alert_html(nombre_doc, cuerpo.strip(), "warn"), unsafe_allow_html=True)

    if report.alertas_firmas:
        st.markdown(
            '<div class="erp-section-title">Revisión visual de firmas pendientes</div>',
            unsafe_allow_html=True,
        )
        for idx_f, f in enumerate(report.alertas_firmas):
            with st.container(border=True):
                col_txt, col_img = st.columns([2, 1])
                with col_txt:
                    nivel = "err" if f.estado == "SIN_FIRMA" else "warn"
                    etq = "Sin firma" if f.estado == "SIN_FIRMA" else "Firma dudosa"
                    st.markdown(
                        f"**{_esc(f.doc_archivo)}** (pág. {f.pagina_documento}) — "
                        f"Rol requerido: **{_esc(f.rol)}** &nbsp; {_badge_html(etq, nivel)}",
                        unsafe_allow_html=True,
                    )
                    st.caption(f.detalle)

                    if on_report_updated is not None:
                        sig_key = f"sig_conf_{contexto_key}_{report.fecha_proceso}_{idx_f}_{f.doc_id}_{f.rol}"
                        etq_manual = st.text_input(
                            "Etiqueta de cargo impresa debajo de la firma (opcional, para aprender)",
                            value="",
                            placeholder="Ej. REPRESENTANTE LEGAL - CONTRATISTA…",
                            key=f"{sig_key}_etq",
                        )
                        sc1, sc2 = st.columns([1.4, 1.3])
                        with sc1:
                            ap_firma_chk = st.checkbox(
                                "Añadir al aprendizaje de firmas",
                                value=True,
                                key=f"{sig_key}_ap",
                            )
                        with sc2:
                            if st.button(
                                "Confirmar que sí está firmada",
                                width="stretch",
                                key=f"{sig_key}_btn",
                            ):
                                rep_upd, msg_sig = confirmar_firma_en_reporte(
                                    report=report,
                                    doc_archivo=f.doc_archivo,
                                    rol=f.rol,
                                    pagina_documento=f.pagina_documento,
                                    etiqueta_manual=etq_manual,
                                    ensenar=ap_firma_chk,
                                )
                                on_report_updated(rep_upd)
                                st.session_state[f"corr_ok_msg_{contexto_key}"] = msg_sig
                                st.rerun()
                with col_img:
                    if f.recorte_png:
                        st.image(
                            f.recorte_png,
                            caption=f"Zona de firma ({f.rol})",
                            width="stretch",
                        )

    # 6. Corrección manual y aprendizaje continuo
    if config is not None and catalogo is not None and on_report_updated is not None:
        _render_panel_correccion(
            report=report,
            config=config,
            catalogo=catalogo,
            contexto_key=contexto_key,
            on_report_updated=on_report_updated,
            expandido_por_defecto=expandir_correccion,
        )

    # 7. Detalle técnico colapsable
    with st.expander("Detalle técnico y recortes de todas las firmas"):
        st.caption(
            f"Colegio: {vc.colegio_esperado or '—'} (OCR: {vc.colegio_detectado or '—'}) | "
            f"Vigencia: {vc.vigencia_esperada or '—'} (OCR: {vc.vigencia_detectada or '—'}) | "
            f"Contrato N°: {vc.contrato_esperado or '—'} (OCR: {vc.contrato_detectado or '—'})"
        )
        st.caption(
            f"Páginas procesadas: {report.total_paginas_entrada} | "
            f"Consultas Ollama: {total_ollama} "
            f"(clasificación: {report.llamadas_ollama_clasificacion}, firmas: {report.llamadas_ollama_firmas}) | "
            f"Estado Ollama: {report.ollama_estado}"
        )

        todas_firmas = [f for d in report.documentos_auditoria for f in d.firmas]
        if todas_firmas:
            cols = st.columns(3)
            for idx, f in enumerate(todas_firmas):
                with cols[idx % 3]:
                    nivel = "ok" if f.estado == "FIRMADO" else ("err" if f.estado == "SIN_FIRMA" else "warn")
                    etq = "OK" if f.estado == "FIRMADO" else ("Falta" if f.estado == "SIN_FIRMA" else "Dudosa")
                    st.markdown(
                        f"**{_esc(f.doc_archivo)}** — {_esc(f.rol)} &nbsp; {_badge_html(etq, nivel)}",
                        unsafe_allow_html=True,
                    )
                    if f.recorte_png:
                        st.image(f.recorte_png, width="stretch")
                    st.caption(f"{f.metodo} · {f.detalle}")


def _render_tab_individual(ruta_raiz: Path, colegios: list[str], config: dict, catalogo: dict) -> None:
    col1, col2, col3 = st.columns(3)
    with col1:
        colegio_sel = st.selectbox(
            "Colegio (Institución)",
            options=colegios,
            index=None,
            placeholder="Escribe o elige un colegio…",
            filter_mode="contains",
            key="ind_colegio",
        )
    vigencia_filtro = str(config.get("vigencia_activa", "2026") or "").strip() or None
    with col2:
        vigencias = (
            listar_vigencias(ruta_raiz, colegio_sel, vigencia_activa=vigencia_filtro)
            if colegio_sel
            else []
        )
        if len(vigencias) == 1 and st.session_state.get("ind_vigencia") != vigencias[0]:
            st.session_state["ind_vigencia"] = vigencias[0]
        elif not vigencias and st.session_state.get("ind_vigencia") is not None:
            st.session_state["ind_vigencia"] = None
        vigencia_sel = st.selectbox(
            "Vigencia (Año)",
            options=vigencias,
            index=0 if len(vigencias) == 1 else None,
            placeholder="Escribe o elige la vigencia…",
            filter_mode="contains",
            disabled=not bool(vigencias),
            key="ind_vigencia",
        )
    with col3:
        contratos = (
            listar_contratos(ruta_raiz, colegio_sel, vigencia_sel)
            if colegio_sel and vigencia_sel
            else []
        )
        contrato_sel = st.selectbox(
            "Contrato",
            options=contratos,
            index=None,
            placeholder="Escribe o elige el contrato…",
            filter_mode="contains",
            disabled=not bool(contratos),
            key="ind_contrato",
        )

    if not (colegio_sel and vigencia_sel and contrato_sel):
        st.markdown(
            _alert_html("", "Selecciona colegio, vigencia y contrato para inspeccionar y organizar la carpeta.", "info"),
            unsafe_allow_html=True,
        )
        return

    carpeta_contrato = obtener_carpeta_contrato(ruta_raiz, colegio_sel, vigencia_sel, contrato_sel)
    if not carpeta_contrato:
        st.markdown(
            _alert_html("Error", "No se pudo localizar la carpeta del contrato seleccionado.", "err"),
            unsafe_allow_html=True,
        )
        return

    archivos_actuales = listar_archivos_entrada_en_carpeta(carpeta_contrato)
    archivos_no_sop = listar_archivos_no_soportados(carpeta_contrato)
    n_pdfs = sum(1 for a in archivos_actuales if not es_archivo_imagen(a))
    n_fotos = sum(1 for a in archivos_actuales if es_archivo_imagen(a))

    with st.container(border=True):
        info_c1, info_c2, info_c3 = st.columns([4, 1.4, 1.6])
        with info_c1:
            resumen_arch = f"{n_pdfs} PDF(s)" + (f", {n_fotos} foto(s)" if n_fotos else "")
            st.markdown(f"**Ruta:** `{carpeta_contrato}`")
            st.caption(
                f"Archivos detectados: {resumen_arch}. Solo se leen archivos directos de la carpeta "
                "(subcarpetas y respaldos previos se ignoran)."
            )
        with info_c2:
            if st.button("Abrir carpeta", width="stretch", key="ind_abrir"):
                _abrir_carpeta_en_explorador(carpeta_contrato, ruta_raiz)
        with info_c3:
            ejecutar = st.button(
                "Organizar contrato",
                type="primary",
                width="stretch",
                disabled=(len(archivos_actuales) == 0),
                key="ind_btn_go",
            )

        if archivos_no_sop:
            st.markdown(
                _alert_html(
                    "Archivos no soportados",
                    f"{', '.join(p.name for p in archivos_no_sop)} (no se procesarán ni eliminarán).",
                    "warn",
                ),
                unsafe_allow_html=True,
            )

        if archivos_actuales:
            with st.expander(f"Ver archivos en carpeta ({len(archivos_actuales)})"):
                for p in archivos_actuales:
                    tipo = "Imagen" if es_archivo_imagen(p) else "PDF"
                    st.text(f"[{tipo}] {p.name}")

    if ejecutar:
        barra = st.progress(0.0, text="Iniciando proceso…")

        def _actualizar_progreso(valor: float, texto: str) -> None:
            barra.progress(valor, text=texto)

        with st.spinner("Leyendo páginas, corrigiendo orientación, clasificando y verificando firmas…"):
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
        def _upd_ind(nuevo_rep: ContractReport) -> None:
            st.session_state["ultimo_reporte"] = nuevo_rep

        _mostrar_reporte(
            st.session_state["ultimo_reporte"],
            config=config,
            catalogo=catalogo,
            contexto_key="ind",
            on_report_updated=_upd_ind,
        )


def _render_tablero_lote(
    lote_res: list[tuple[str, ContractReport]],
    config: dict,
    catalogo: dict,
) -> None:
    st.markdown(
        '<div class="erp-section-title">Tablero resumen del lote</div>',
        unsafe_allow_html=True,
    )

    total_lote = len(lote_res)
    completos_lote = 0
    con_novedades = 0
    tiempo_total = 0.0
    filas_html: list[str] = []

    for etiqueta, rep in lote_res:
        tiempo_total += rep.duracion_segundos
        if rep.errores:
            con_novedades += 1
            estado_badge = _badge_html("Error", "err")
            checklist_txt = "—"
            novedades = "; ".join(rep.errores)
        else:
            ok_n = len(rep.documentos_ok)
            tot_n = len(rep.documentos_obligatorios)
            warns: list[str] = []
            vc = rep.validacion_contexto
            if vc.warning_colegio:
                warns.append("Colegio no coincide")
            if vc.warning_vigencia:
                warns.append("Vigencia no coincide")
            if vc.warning_contrato:
                warns.append("N° contrato no coincide")
            elif rep.documentos_con_alerta_contrato:
                warns.append(f"{len(rep.documentos_con_alerta_contrato)} doc(s) con otro N° contrato")
            if rep.validacion_financiera.estado == "NO_CUADRA":
                warns.append("Descuadre egresos vs. contrato")
            if rep.archivos_no_soportados:
                warns.append(f"{len(rep.archivos_no_soportados)} archivo(s) no soportado(s)")
            if rep.documentos_faltantes:
                warns.append(f"{len(rep.documentos_faltantes)} doc(s) faltante(s)")
            if rep.documentos_con_alerta_paginas:
                warns.append(f"{len(rep.documentos_con_alerta_paginas)} alerta(s) de páginas")
            if rep.alertas_firmas:
                warns.append(f"{len(rep.alertas_firmas)} alerta(s) de firmas")

            if ok_n == tot_n and not warns:
                completos_lote += 1
                estado_badge = _badge_html("Completo", "ok")
                novedades = "Sin novedades"
            else:
                con_novedades += 1
                estado_badge = _badge_html("Revisar", "warn")
                novedades = " · ".join(warns)

            checklist_txt = f"{ok_n}/{tot_n}"

        filas_html.append(
            "<tr>"
            f'<td class="nowrap-cell"><strong>{_esc(etiqueta)}</strong></td>'
            f'<td class="nowrap-cell">{estado_badge}</td>'
            f'<td class="num">{_esc(checklist_txt)}</td>'
            f'<td class="num">{rep.duracion_segundos:.1f} s</td>'
            f'<td class="wrap-cell">{_esc(novedades)}</td>'
            "</tr>"
        )

    st.markdown(
        _kpi_strip_html(
            [
                ("Contratos procesados", str(total_lote), ""),
                ("Completos", str(completos_lote), "val-ok" if completos_lote > 0 else ""),
                ("Con novedades", str(con_novedades), "val-warn" if con_novedades > 0 else "val-ok"),
                ("Tiempo total", f"{tiempo_total:.1f} s", ""),
            ]
        ),
        unsafe_allow_html=True,
    )

    tabla = (
        '<div class="erp-table-wrap">'
        '<table class="erp-table">'
        "<thead><tr>"
        "<th>Contrato</th>"
        "<th>Estado</th>"
        '<th class="num">Obligatorios</th>'
        '<th class="num">Tiempo</th>'
        "<th>Novedades</th>"
        "</tr></thead>"
        f'<tbody>{"".join(filas_html)}</tbody>'
        "</table></div>"
    )
    st.markdown(tabla, unsafe_allow_html=True)

    nombres_lote = [etq for etq, _ in lote_res]
    sel_detalle = st.selectbox(
        "Ver checklist completo y recortes de firmas de un contrato del lote",
        options=nombres_lote,
        filter_mode="contains",
        key="lote_ver_detalle",
    )
    for idx_lote, (etq, rep) in enumerate(lote_res):
        if etq == sel_detalle:
            def _upd_lote(nuevo_rep: ContractReport, _i: int = idx_lote, _etq: str = etq) -> None:
                st.session_state["ultimo_lote"][_i] = (_etq, nuevo_rep)

            _mostrar_reporte(
                rep,
                config=config,
                catalogo=catalogo,
                contexto_key=f"lote_{idx_lote}",
                on_report_updated=_upd_lote,
            )
            break


def _render_tab_lote(ruta_raiz: Path, colegios: list[str], config: dict, catalogo: dict) -> None:
    if "cola_lote" not in st.session_state:
        st.session_state["cola_lote"] = []

    cola: list[dict] = st.session_state["cola_lote"]
    rutas_en_cola = {item["ruta"] for item in cola}

    with st.container(border=True):
        st.markdown("**Añadir contratos al lote**")
        c1, c2, c3 = st.columns(3)
        with c1:
            colegio_sel = st.selectbox(
                "Colegio (Institución)",
                options=colegios,
                index=None,
                placeholder="Escribe o elige un colegio…",
                filter_mode="contains",
                key="lote_colegio",
            )
        vigencia_filtro = str(config.get("vigencia_activa", "2026") or "").strip() or None
        with c2:
            vigencias = (
                listar_vigencias(ruta_raiz, colegio_sel, vigencia_activa=vigencia_filtro)
                if colegio_sel
                else []
            )
            if len(vigencias) == 1 and st.session_state.get("lote_vigencia") != vigencias[0]:
                st.session_state["lote_vigencia"] = vigencias[0]
            elif not vigencias and st.session_state.get("lote_vigencia") is not None:
                st.session_state["lote_vigencia"] = None
            vigencia_sel = st.selectbox(
                "Vigencia (Año)",
                options=vigencias,
                index=0 if len(vigencias) == 1 else None,
                placeholder="Escribe o elige la vigencia…",
                filter_mode="contains",
                disabled=not bool(vigencias),
                key="lote_vigencia",
            )
        with c3:
            contratos = (
                listar_contratos(ruta_raiz, colegio_sel, vigencia_sel)
                if colegio_sel and vigencia_sel
                else []
            )
            contrato_sel = st.selectbox(
                "Contrato",
                options=contratos,
                index=None,
                placeholder="Escribe o elige el contrato…",
                filter_mode="contains",
                disabled=not bool(contratos),
                key="lote_contrato",
            )

        b1, b2 = st.columns(2)
        with b1:
            if st.button(
                "Añadir este contrato",
                width="stretch",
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
                        st.session_state["confirm_vaciar_lote"] = False
                        st.rerun()

        with b2:
            if st.button(
                "Añadir todos los de este colegio y vigencia",
                width="stretch",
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
                    st.session_state["confirm_vaciar_lote"] = False
                    st.rerun()
                else:
                    st.info("No había contratos nuevos con archivos para añadir.")

    st.markdown(
        f'<div class="erp-section-title">Lista del lote ({len(cola)} contrato(s))</div>',
        unsafe_allow_html=True,
    )
    if not cola:
        st.markdown(
            _alert_html("", "Añade uno o varios contratos arriba y presiona Organizar lote completo.", "info"),
            unsafe_allow_html=True,
        )
    else:
        for idx, item in enumerate(cola):
            carp = Path(item["ruta"])
            n_arch = len(listar_archivos_entrada_en_carpeta(carp))

            row_c1, row_c2 = st.columns([6.5, 1])
            with row_c1:
                st.markdown(
                    f'<div class="erp-queue-row">'
                    f'<span class="erp-mono" style="color:#64748B;">{idx + 1}.</span> '
                    f'<strong>{_esc(item["colegio"])}</strong> / {_esc(item["vigencia"])} / '
                    f'<strong>{_esc(item["contrato"])}</strong> '
                    f'<span style="color:#64748B;">({n_arch} archivo(s))</span>'
                    f"</div>",
                    unsafe_allow_html=True,
                )
            with row_c2:
                if st.button("Quitar", key=f"lote_rm_{idx}", width="stretch"):
                    cola.pop(idx)
                    st.session_state["confirm_vaciar_lote"] = False
                    st.rerun()

        act1, act2 = st.columns([3.5, 1.5])
        with act1:
            ejecutar_lote = st.button(
                f"Organizar lote completo ({len(cola)})",
                type="primary",
                width="stretch",
                key="lote_btn_go",
            )
        with act2:
            if not st.session_state.get("confirm_vaciar_lote", False):
                if st.button("Vaciar lista", width="stretch", key="lote_btn_clear"):
                    st.session_state["confirm_vaciar_lote"] = True
                    st.rerun()
            else:
                cf1, cf2 = st.columns(2)
                with cf1:
                    if st.button("Confirmar", type="primary", width="stretch", key="lote_btn_clear_yes"):
                        st.session_state["cola_lote"] = []
                        st.session_state["confirm_vaciar_lote"] = False
                        st.rerun()
                with cf2:
                    if st.button("Cancelar", width="stretch", key="lote_btn_clear_no"):
                        st.session_state["confirm_vaciar_lote"] = False
                        st.rerun()

        if ejecutar_lote:
            st.session_state["confirm_vaciar_lote"] = False
            barra_global = st.progress(0.0, text="Preparando lote…")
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

            barra_global.progress(1.0, text=f"Lote completado ({total_lote} contrato(s)).")
            barra_actual.empty()
            st.session_state["ultimo_lote"] = resultados_lote

    if st.session_state.get("ultimo_lote"):
        _render_tablero_lote(st.session_state["ultimo_lote"], config, catalogo)


def _render_tab_historial(ruta_raiz: Path, config: dict, catalogo: dict) -> None:
    st.caption(
        "Registro informativo de las últimas ejecuciones. Desde aquí también puedes abrir cualquier contrato "
        "reciente para revisar sus páginas, reasignar documentos mal clasificados y enseñar al programa."
    )
    entradas = cargar_historial()
    if not entradas:
        st.markdown(
            _alert_html("", "Todavía no hay ejecuciones registradas en el historial.", "info"),
            unsafe_allow_html=True,
        )
        return

    filas_html: list[str] = []
    opciones_unicas: list[dict] = []
    carpetas_vistas: set[str] = set()

    for e in entradas:
        etq_est, nivel_est = _limpiar_estado_legado(str(e.get("estado", "")))
        filas_html.append(
            "<tr>"
            f'<td class="num">{_esc(e.get("fecha", ""))}</td>'
            f'<td class="nowrap-cell">{_esc(e.get("colegio", ""))}</td>'
            f'<td class="num">{_esc(e.get("vigencia", ""))}</td>'
            f'<td class="nowrap-cell"><strong>{_esc(e.get("contrato", ""))}</strong></td>'
            f'<td class="nowrap-cell">{_badge_html(etq_est, nivel_est)}</td>'
            f'<td class="num">{_esc(e.get("checklist", ""))}</td>'
            f'<td class="nowrap-cell">{_esc(e.get("doc_14", "No"))}</td>'
            f'<td class="num">{_esc(e.get("duracion_s", 0))} s</td>'
            f'<td class="wrap-cell">{_esc(e.get("novedades", ""))}</td>'
            "</tr>"
        )

        carp_str = str(e.get("carpeta", "")).strip()
        if carp_str and carp_str not in carpetas_vistas:
            carp_p = Path(carp_str)
            if carp_p.exists() and carp_p.is_dir() and es_ruta_dentro_de(carp_p, ruta_raiz):
                carpetas_vistas.add(carp_str)
                etq_opt = (
                    f"{e.get('colegio', '')} / {e.get('vigencia', '')} / {e.get('contrato', '')} "
                    f"({e.get('fecha', '')})"
                )
                opciones_unicas.append(
                    {
                        "etiqueta": etq_opt,
                        "carpeta": carp_p,
                        "colegio": str(e.get("colegio", "")),
                        "vigencia": str(e.get("vigencia", "")),
                        "contrato": str(e.get("contrato", "")),
                    }
                )

    tabla = (
        '<div class="erp-table-wrap">'
        '<table class="erp-table">'
        "<thead><tr>"
        '<th class="num">Fecha</th>'
        "<th>Colegio</th>"
        '<th class="num">Vigencia</th>'
        "<th>Contrato</th>"
        "<th>Estado</th>"
        '<th class="num">Obligatorios</th>'
        "<th>Doc 14</th>"
        '<th class="num">Tiempo</th>'
        "<th>Novedades</th>"
        "</tr></thead>"
        f'<tbody>{"".join(filas_html)}</tbody>'
        "</table></div>"
    )
    st.markdown(tabla, unsafe_allow_html=True)

    # Panel para cargar cualquier contrato del historial y reasignar páginas
    if opciones_unicas:
        st.markdown(
            '<div class="erp-section-title">Revisar o reasignar documentos desde el historial</div>',
            unsafe_allow_html=True,
        )
        with st.container(border=True):
            h_c1, h_c2, h_c3 = st.columns([4.5, 1.8, 1.3])
            etiquetas_hist = [o["etiqueta"] for o in opciones_unicas]
            with h_c1:
                sel_hist_etq = st.selectbox(
                    "Contrato del historial",
                    options=etiquetas_hist,
                    index=None,
                    placeholder="Escribe o elige un contrato del historial…",
                    filter_mode="contains",
                    key="hist_sel_contrato",
                )
            item_sel = next((o for o in opciones_unicas if o["etiqueta"] == sel_hist_etq), None)
            with h_c2:
                st.markdown('<div style="height:26px;"></div>', unsafe_allow_html=True)
                cargar_hist = st.button(
                    "Cargar para corregir",
                    type="primary",
                    width="stretch",
                    disabled=(item_sel is None),
                    key="hist_btn_cargar",
                )
            with h_c3:
                st.markdown('<div style="height:26px;"></div>', unsafe_allow_html=True)
                if st.button(
                    "Abrir carpeta",
                    width="stretch",
                    disabled=(item_sel is None),
                    key="hist_btn_abrir",
                ) and item_sel is not None:
                    _abrir_carpeta_en_explorador(item_sel["carpeta"], ruta_raiz)

        if cargar_hist and item_sel is not None:
            barra_h = st.progress(0.0, text="Cargando páginas del contrato…")

            def _cb_h(val: float, txt: str) -> None:
                barra_h.progress(val, text=txt)

            with st.spinner("Leyendo páginas actuales de la carpeta para revisión y corrección…"):
                rep_h = cargar_reporte_desde_carpeta_organizada(
                    carpeta_contrato=item_sel["carpeta"],
                    config=config,
                    catalogo=catalogo,
                    colegio_esperado=item_sel["colegio"] or None,
                    vigencia_esperada=item_sel["vigencia"] or None,
                    contrato_esperado=item_sel["contrato"] or None,
                    progress_callback=_cb_h,
                )
            barra_h.empty()
            st.session_state["hist_reporte_cargado"] = rep_h
            st.session_state["hist_carpeta_cargada"] = str(item_sel["carpeta"])

        rep_cargado: ContractReport | None = st.session_state.get("hist_reporte_cargado")
        if rep_cargado is not None:
            def _upd_hist(nuevo_rep: ContractReport) -> None:
                st.session_state["hist_reporte_cargado"] = nuevo_rep

            _mostrar_reporte(
                rep_cargado,
                config=config,
                catalogo=catalogo,
                contexto_key="hist",
                on_report_updated=_upd_hist,
                expandir_correccion=True,
            )

    st.divider()
    if not st.session_state.get("confirm_limpiar_hist", False):
        if st.button("Limpiar historial", key="hist_btn_clear"):
            st.session_state["confirm_limpiar_hist"] = True
            st.rerun()
    else:
        c1, c2, _ = st.columns([1.2, 1.2, 4])
        with c1:
            if st.button("Confirmar limpieza", type="primary", width="stretch", key="hist_btn_clear_yes"):
                limpiar_historial()
                st.session_state["hist_reporte_cargado"] = None
                st.session_state["confirm_limpiar_hist"] = False
                st.rerun()
        with c2:
            if st.button("Cancelar", width="stretch", key="hist_btn_clear_no"):
                st.session_state["confirm_limpiar_hist"] = False
                st.rerun()


def main() -> None:
    st.markdown(ERP_CSS, unsafe_allow_html=True)
    config = load_config()
    catalogo = load_catalog()

    vigencia_activa = str(config.get("vigencia_activa", "2026") or "").strip()
    ruta_guardada_str = limpiar_ruta_usuario(str(config.get("ruta_instituciones", "")))
    ruta_guardada = Path(ruta_guardada_str) if ruta_guardada_str else None

    with st.sidebar:
        st.header("Configuración")
        with st.form("cfg_form", border=False):
            ruta_inst_input = st.text_input(
                "Carpeta raíz de instituciones",
                value=ruta_guardada_str,
                help="Ruta donde están las carpetas de cada colegio (por defecto D:\\Instituciones).",
            )
            vigencia_input = st.text_input(
                "Vigencia activa (filtro de año)",
                value=vigencia_activa,
                help="Ej. 2026 para cargar solo ese año y acelerar la app. Déjalo vacío para ver todos los años.",
            )

            st.divider()
            st.subheader("Ollama local (respaldo)")
            ollama_hab = st.checkbox(
                "Usar Ollama como respaldo",
                value=bool(config.get("ollama_habilitado", True)),
                help="Solo se consulta si una página o firma sale dudosa en OCR/OpenCV.",
            )
            ollama_url = st.text_input(
                "URL local de Ollama",
                value=str(config.get("ollama_url", "http://localhost:11434")),
                help="Por seguridad solo se permiten direcciones locales (localhost o 127.0.0.1).",
            )
            ollama_modelo = st.text_input(
                "Modelo visual",
                value=str(config.get("ollama_modelo", "gemma3:4b")),
                help="Recomendado: gemma3:4b.",
            )

            st.divider()
            st.subheader("Retención de respaldos")
            dias_ret = st.number_input(
                "Conservar respaldos en _originales (días)",
                min_value=1,
                max_value=365,
                value=int(config.get("dias_retencion_originales", 30)),
                help="Al abrir la aplicación se eliminan automáticamente los respaldos más antiguos que este límite.",
            )

            guardado = st.form_submit_button("Guardar configuración", type="primary", width="stretch")

        if guardado:
            ruta_limpia = limpiar_ruta_usuario(ruta_inst_input)
            url_limpia = ollama_url.strip()
            ok_url, msg_url = validar_url_ollama_local(url_limpia)
            if not ok_url:
                st.error(msg_url)
            else:
                config["ruta_instituciones"] = ruta_limpia
                config["vigencia_activa"] = vigencia_input.strip()
                config["ollama_habilitado"] = ollama_hab
                config["ollama_url"] = url_limpia
                config["ollama_modelo"] = ollama_modelo.strip()
                config["dias_retencion_originales"] = int(dias_ret)
                save_config(config)
                st.session_state["cfg_guardada_ok"] = True
                st.rerun()

        if st.session_state.pop("cfg_guardada_ok", False):
            st.success("Configuración guardada en config.json.")

        if ruta_guardada and ruta_guardada.exists() and ruta_guardada.is_dir():
            n_col = len(listar_instituciones(ruta_guardada))
            etq_vig = f" · Vigencia {vigencia_activa}" if vigencia_activa else " · Todas las vigencias"
            st.success(f"Carpeta válida ({n_col} colegio(s){etq_vig})")
        else:
            st.error(f"La ruta no existe en este equipo: {ruta_guardada_str or '(vacía)'}")

        col_s1, col_s2 = st.columns(2)
        with col_s1:
            if st.button("Probar Ollama", width="stretch"):
                ok, msg, _ = verificar_conexion_ollama(
                    str(config.get("ollama_url", "http://localhost:11434")),
                    str(config.get("ollama_modelo", "gemma3:4b")),
                )
                if ok:
                    st.success(msg)
                else:
                    st.warning(msg)
        with col_s2:
            if st.button("Limpiar respaldos", width="stretch"):
                if ruta_guardada and ruta_guardada.exists():
                    elim, vacias = limpiar_originales_antiguos(
                        ruta_guardada,
                        dias_retencion=int(config.get("dias_retencion_originales", 30)),
                        vigencia_activa=vigencia_activa or None,
                    )
                    if elim > 0 or vacias > 0:
                        st.success(f"Eliminados: {elim} respaldo(s).")
                    else:
                        st.info("Sin respaldos vencidos.")

        if (
            ruta_guardada
            and ruta_guardada.exists()
            and not st.session_state.get("_limpieza_mensual_hecha")
        ):
            st.session_state["_limpieza_mensual_hecha"] = True
            elim_auto, _ = limpiar_originales_antiguos(
                ruta_guardada,
                dias_retencion=int(config.get("dias_retencion_originales", 30)),
                vigencia_activa=vigencia_activa or None,
            )
            if elim_auto > 0:
                st.info(
                    f"Limpieza automática: se eliminaron {elim_auto} respaldo(s) de _originales "
                    f"con más de {int(config.get('dias_retencion_originales', 30))} días."
                )

        st.divider()
        st.subheader("Aprendizaje local")
        reglas_ap = cargar_aprendizaje()
        reglas_firmas_ap = cargar_aprendizaje_firmas()
        reglas_orden_ap = cargar_aprendizaje_orden()
        st.caption(
            f"Clasificación: **{len(reglas_ap)}** · Firmas: **{len(reglas_firmas_ap)}** · "
            f"Orden páginas: **{len(reglas_orden_ap)}**"
        )
        if reglas_ap:
            with st.expander(f"Reglas de clasificación ({len(reglas_ap)})"):
                for reg in reglas_ap[:40]:
                    rid = str(reg.get("id", ""))
                    st.markdown(
                        f"**{_esc(reg.get('doc_nombre', reg.get('doc_id', '')))}** "
                        f"({_esc(reg.get('colegio') or 'General')})",
                        unsafe_allow_html=True,
                    )
                    st.caption(f"{reg.get('fecha', '')} · {reg.get('titulo_preview', '')}")
                    if st.button("Borrar regla", key=f"ap_del_{rid}", width="stretch"):
                        eliminar_correccion(rid)
                        st.rerun()

        if reglas_firmas_ap:
            with st.expander(f"Reglas de firmas ({len(reglas_firmas_ap)})"):
                for rf in reglas_firmas_ap[:40]:
                    rfid = str(rf.get("id", ""))
                    etqs_txt = ", ".join(rf.get("etiquetas", [])) or "Sensibilidad tinta"
                    st.markdown(
                        f"**{_esc(rf.get('rol', ''))}** ({_esc(rf.get('colegio') or 'General')})",
                        unsafe_allow_html=True,
                    )
                    st.caption(f"{rf.get('fecha', '')} · {etqs_txt}")
                    if st.button("Borrar regla", key=f"apf_del_{rfid}", width="stretch"):
                        eliminar_aprendizaje_firma(rfid)
                        st.rerun()

        if reglas_orden_ap:
            with st.expander(f"Reglas de orden de páginas ({len(reglas_orden_ap)})"):
                for ro in reglas_orden_ap[:40]:
                    roid = str(ro.get("id", ""))
                    st.markdown(
                        f"**{_esc(ro.get('doc_nombre', ro.get('doc_id', '')))}** — "
                        f"Pág. {ro.get('indice_pagina', '?')}/{ro.get('total_paginas', '?')}",
                        unsafe_allow_html=True,
                    )
                    st.caption(f"{ro.get('fecha', '')} · {ro.get('preview', '')}")
                    if st.button("Borrar regla", key=f"apo_del_{roid}", width="stretch"):
                        eliminar_aprendizaje_orden(roid)
                        st.rerun()

        if reglas_ap or reglas_firmas_ap or reglas_orden_ap:
            if reglas_ap:
                st.download_button(
                    "Exportar aprendizaje (JSON)",
                    data=exportar_aprendizaje_json().encode("utf-8"),
                    file_name="aprendizaje_contratos.json",
                    mime="application/json",
                    width="stretch",
                )
            if not st.session_state.get("confirm_limpiar_ap", False):
                if st.button("Borrar todo lo aprendido", width="stretch", key="ap_btn_clear"):
                    st.session_state["confirm_limpiar_ap"] = True
                    st.rerun()
            else:
                ca1, ca2 = st.columns(2)
                with ca1:
                    if st.button("Confirmar", type="primary", width="stretch", key="ap_btn_clear_yes"):
                        limpiar_aprendizaje()
                        limpiar_aprendizaje_firmas()
                        limpiar_aprendizaje_orden()
                        st.session_state["confirm_limpiar_ap"] = False
                        st.rerun()
                with ca2:
                    if st.button("Cancelar", width="stretch", key="ap_btn_clear_no"):
                        st.session_state["confirm_limpiar_ap"] = False
                        st.rerun()

        arch_imp = st.file_uploader(
            "Importar aprendizaje (JSON)",
            type=["json"],
            key="ap_file_import",
            help="Permite traer reglas aprendidas desde otro computador.",
        )
        if arch_imp is not None:
            if st.button("Fusionar aprendizaje importado", width="stretch", key="ap_btn_imp_go"):
                ok_imp, msg_imp, _ = importar_aprendizaje_json(
                    arch_imp.getvalue().decode("utf-8", errors="ignore"),
                    catalogo,
                )
                if ok_imp:
                    st.success(msg_imp)
                    st.rerun()
                else:
                    st.error(msg_imp)

        st.divider()
        st.subheader("Actualizaciones")
        if st.button("Actualizar desde GitHub", width="stretch"):
            script_upd = Path(__file__).resolve().parent / "scripts" / "actualizar_todo.ps1"
            if not script_upd.exists():
                st.error("No se encontró scripts/actualizar_todo.ps1.")
            else:
                with st.spinner("Descargando última versión desde GitHub…"):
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
                        "Programa actualizado. Recarga esta pestaña o vuelve a abrir la aplicación."
                    )
                else:
                    st.error("No se pudo completar la actualización. Verifica la conexión a internet e inténtalo nuevamente.")

    subtitulo_vig = f"Vigencia activa: {vigencia_activa}. " if vigencia_activa else ""
    st.markdown(
        '<div class="erp-page-header">'
        '<h1 class="erp-page-title">Organizador de Contratos Escolares</h1>'
        f'<p class="erp-page-subtitle">{_esc(subtitulo_vig)}Selecciona el contrato, organiza sus PDFs y revisa faltantes, firmas y cuadre financiero.</p>'
        "</div>",
        unsafe_allow_html=True,
    )

    ruta_raiz = ruta_guardada if ruta_guardada else Path("")
    if not ruta_raiz.exists() or not ruta_raiz.is_dir():
        st.markdown(
            _alert_html(
                "Configuración pendiente",
                "Abre el panel izquierdo (Configuración) e indica la ruta de tu carpeta instituciones.",
                "warn",
            ),
            unsafe_allow_html=True,
        )
        return

    colegios = listar_instituciones(ruta_raiz)
    if not colegios:
        st.markdown(
            _alert_html("", f"No se encontraron carpetas de colegios dentro de {ruta_raiz}.", "info"),
            unsafe_allow_html=True,
        )
        return

    tab_ind, tab_lote, tab_hist = st.tabs(["Un contrato", "Varios contratos (lote)", "Historial"])
    with tab_ind:
        _render_tab_individual(ruta_raiz, colegios, config, catalogo)
    with tab_lote:
        _render_tab_lote(ruta_raiz, colegios, config, catalogo)
    with tab_hist:
        _render_tab_historial(ruta_raiz, config, catalogo)


if __name__ == "__main__":
    main()
