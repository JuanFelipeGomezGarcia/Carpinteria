"""Historial ligero local (historial.json) puramente informativo de contratos organizados."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.config_manager import BASE_DIR

HISTORIAL_PATH = BASE_DIR / "historial.json"
MAX_ENTRADAS = 200


def cargar_historial() -> list[dict[str, Any]]:
    """Carga el historial local de ejecuciones (más recientes primero)."""
    if not HISTORIAL_PATH.exists():
        return []
    try:
        with HISTORIAL_PATH.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def guardar_historial(entradas: list[dict[str, Any]]) -> None:
    """Guarda el historial en historial.json (ignorado por Git)."""
    with HISTORIAL_PATH.open("w", encoding="utf-8") as fh:
        json.dump(entradas[:MAX_ENTRADAS], fh, indent=2, ensure_ascii=False)


def registrar_en_historial(
    fecha: str,
    colegio: str,
    vigencia: str,
    contrato: str,
    carpeta: str,
    estado: str,
    resumen_checklist: str,
    tiene_doc_14: bool,
    novedades: str,
    duracion_segundos: float,
) -> None:
    """Inserta una nueva ejecución al inicio del historial local."""
    entradas = cargar_historial()
    entradas.insert(
        0,
        {
            "fecha": fecha,
            "colegio": colegio,
            "vigencia": vigencia,
            "contrato": contrato,
            "carpeta": carpeta,
            "estado": estado,
            "checklist": resumen_checklist,
            "doc_14": "Sí" if tiene_doc_14 else "No",
            "novedades": novedades,
            "duracion_s": round(duracion_segundos, 1),
        },
    )
    guardar_historial(entradas)


def limpiar_historial() -> None:
    """Vacía el archivo de historial local."""
    guardar_historial([])
