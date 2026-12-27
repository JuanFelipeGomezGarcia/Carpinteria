"""Gestión de configuración local (config.json) y catálogo de documentos."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config.json"
CONFIG_EXAMPLE_PATH = BASE_DIR / "config.example.json"
CATALOGO_PATH = BASE_DIR / "catalogo_documentos.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "ruta_instituciones": r"D:\Instituciones",
    "vigencia_activa": "2026",
    "ollama_habilitado": True,
    "ollama_url": "http://localhost:11434",
    "ollama_modelo": "gemma3:4b",
    "ollama_timeout_segundos": 180,
    "usar_ollama_para_firmas_dudosas": True,
    "usar_ollama_para_clasificacion_dudosa": True,
    "dpi_ocr": 150,
    "umbral_confianza_clasificacion": 0.65,
    "dias_retencion_originales": 30,
}


def limpiar_ruta_usuario(ruta: str) -> str:
    """Limpia espacios y comillas externas si la ruta se pegó con 'Copiar como ruta de acceso'."""
    return (ruta or "").strip().strip('"').strip("'").strip()


def load_config() -> dict[str, Any]:
    """Carga config.json combinándolo con los valores por defecto."""
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_EXAMPLE_PATH.exists():
        try:
            with CONFIG_EXAMPLE_PATH.open("r", encoding="utf-8") as fh:
                cfg.update(json.load(fh))
        except Exception:
            pass
    if CONFIG_PATH.exists():
        try:
            with CONFIG_PATH.open("r", encoding="utf-8") as fh:
                cfg.update(json.load(fh))
        except Exception:
            pass

    cfg["ruta_instituciones"] = limpiar_ruta_usuario(str(cfg.get("ruta_instituciones", "")))
    ruta_actual = Path(cfg["ruta_instituciones"]) if cfg["ruta_instituciones"] else None
    ruta_default = Path(DEFAULT_CONFIG["ruta_instituciones"])
    if (ruta_actual is None or not ruta_actual.exists()) and ruta_default.is_dir():
        cfg["ruta_instituciones"] = str(ruta_default)
        try:
            save_config(cfg)
        except Exception:
            pass
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    """Guarda la configuración local en config.json (ignorado por Git)."""
    merged = dict(DEFAULT_CONFIG)
    merged.update(cfg)
    merged["ruta_instituciones"] = limpiar_ruta_usuario(str(merged.get("ruta_instituciones", "")))
    merged["vigencia_activa"] = str(merged.get("vigencia_activa", "") or "").strip()
    with CONFIG_PATH.open("w", encoding="utf-8") as fh:
        json.dump(merged, fh, indent=2, ensure_ascii=False)


def load_catalog() -> dict[str, Any]:
    """Carga el catálogo maestro de los 13 documentos + Otros documentos."""
    with CATALOGO_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)
