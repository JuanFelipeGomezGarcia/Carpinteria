"""Exploración de carpetas instituciones/<colegio>/<vigencia>/Contratos/<contrato>, fotos y respaldos."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pymupdf as fitz

CARPETA_ORIGINALES = "_originales"
CARPETAS_IGNORADAS = {"_originales", "_por_revisar", "__pycache__"}
EXTENSIONES_IMAGEN = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
EXTENSIONES_ENTRADA = {".pdf"} | EXTENSIONES_IMAGEN


def _clave_orden_natural(texto: str) -> list[int | str]:
    """Ordenamiento natural para que 'Contrato 2' aparezca antes que 'Contrato 14'."""
    partes = re.split(r"(\d+)", texto.lower())
    return [int(p) if p.isdigit() else p for p in partes]


def es_archivo_imagen(ruta: Path) -> bool:
    return ruta.suffix.lower() in EXTENSIONES_IMAGEN


def listar_instituciones(ruta_raiz: str | Path) -> list[str]:
    """Lista las carpetas de instituciones (colegios) dentro de la ruta raíz."""
    raiz = Path(ruta_raiz)
    if not raiz.exists() or not raiz.is_dir():
        return []
    return sorted(
        [
            p.name
            for p in raiz.iterdir()
            if p.is_dir() and not p.name.startswith((".", "_"))
        ],
        key=_clave_orden_natural,
    )


def listar_vigencias(ruta_raiz: str | Path, colegio: str) -> list[str]:
    """Lista los años de vigencia dentro de un colegio (más recientes primero)."""
    carpeta = Path(ruta_raiz) / colegio
    if not carpeta.exists() or not carpeta.is_dir():
        return []
    dirs = [
        p.name
        for p in carpeta.iterdir()
        if p.is_dir() and not p.name.startswith((".", "_"))
    ]
    return sorted(dirs, key=_clave_orden_natural, reverse=True)


def _encontrar_carpeta_contratos(ruta_raiz: str | Path, colegio: str, vigencia: str) -> Path | None:
    """Busca la subcarpeta 'Contratos' sin distinguir mayúsculas/minúsculas."""
    base = Path(ruta_raiz) / colegio / vigencia
    if not base.exists() or not base.is_dir():
        return None
    for p in base.iterdir():
        if p.is_dir() and p.name.strip().lower() == "contratos":
            return p
    return None


def listar_contratos(ruta_raiz: str | Path, colegio: str, vigencia: str) -> list[str]:
    """Lista las carpetas de contratos dentro de <colegio>/<vigencia>/Contratos."""
    carpeta_contratos = _encontrar_carpeta_contratos(ruta_raiz, colegio, vigencia)
    if not carpeta_contratos:
        return []
    return sorted(
        [
            p.name
            for p in carpeta_contratos.iterdir()
            if p.is_dir() and not p.name.startswith((".", "_"))
        ],
        key=_clave_orden_natural,
    )


def obtener_carpeta_contrato(
    ruta_raiz: str | Path, colegio: str, vigencia: str, contrato: str
) -> Path | None:
    """Devuelve la ruta absoluta de la carpeta de un contrato específico."""
    carpeta_contratos = _encontrar_carpeta_contratos(ruta_raiz, colegio, vigencia)
    if not carpeta_contratos:
        return None
    objetivo = carpeta_contratos / contrato
    return objetivo if objetivo.exists() and objetivo.is_dir() else None


def listar_archivos_entrada_en_carpeta(carpeta: Path) -> list[Path]:
    """Lista todos los PDFs e imágenes (.jpg, .png, etc.) directamente dentro de una carpeta."""
    if not carpeta.exists() or not carpeta.is_dir():
        return []
    archivos = [
        p
        for p in carpeta.iterdir()
        if p.is_file() and p.suffix.lower() in EXTENSIONES_ENTRADA
    ]
    return sorted(archivos, key=lambda p: _clave_orden_natural(p.name))


def listar_pdfs_en_carpeta(carpeta: Path) -> list[Path]:
    """Lista solo los archivos PDF directamente dentro de una carpeta, en orden natural."""
    if not carpeta.exists() or not carpeta.is_dir():
        return []
    pdfs = [
        p
        for p in carpeta.iterdir()
        if p.is_file() and p.suffix.lower() == ".pdf"
    ]
    return sorted(pdfs, key=lambda p: _clave_orden_natural(p.name))


def tiene_respaldo_originales(carpeta_contrato: Path) -> bool:
    """Indica si ya existe una carpeta _originales con archivos respaldados."""
    orig = carpeta_contrato / CARPETA_ORIGINALES
    if not orig.exists() or not orig.is_dir():
        return False
    return bool(listar_archivos_entrada_en_carpeta(orig))


def verificar_archivos_accesibles(archivos: list[Path]) -> list[str]:
    """
    Verifica antes de tocar nada que ningún PDF esté protegido con contraseña ni dañado.
    Retorna lista de errores bloqueantes (vacía si todos se pueden abrir).
    """
    errores: list[str] = []
    for ruta in archivos:
        if ruta.suffix.lower() != ".pdf":
            continue
        try:
            with fitz.open(ruta) as doc:
                if doc.needs_pass:
                    # Intentar contraseña vacía (algunos PDFs solo tienen restricciones de edición)
                    if not doc.authenticate(""):
                        errores.append(
                            f"El archivo '{ruta.name}' está protegido con contraseña y no se puede acceder; "
                            "por lo tanto no se pudo realizar el proceso."
                        )
        except Exception as exc:
            errores.append(
                f"El archivo '{ruta.name}' está dañado o no se puede leer como PDF ({exc}); "
                "por lo tanto no se pudo realizar el proceso."
            )
    return errores


def preparar_entrada_y_respaldo(
    carpeta_contrato: Path,
    usar_originales: bool = False,
) -> tuple[list[Path], Path, list[str]]:
    """
    Verifica accesibilidad (contraseñas/daños), garantiza respaldo seguro en `_originales/`
    y devuelve (lista_archivos_a_procesar, dir_originales, lista_errores_bloqueantes).
    Acepta tanto PDFs como fotos sueltas (.jpg, .jpeg, .png, etc.).
    """
    dir_originales = carpeta_contrato / CARPETA_ORIGINALES

    archivos_originales = listar_archivos_entrada_en_carpeta(dir_originales) if dir_originales.exists() else []
    if usar_originales and archivos_originales:
        errores = verificar_archivos_accesibles(archivos_originales)
        return ([] if errores else archivos_originales), dir_originales, errores

    archivos_actuales = listar_archivos_entrada_en_carpeta(carpeta_contrato)
    if not archivos_actuales and archivos_originales:
        errores = verificar_archivos_accesibles(archivos_originales)
        return ([] if errores else archivos_originales), dir_originales, errores

    # Verificar contraseñas o PDFs dañados ANTES de respaldar o modificar la carpeta
    errores = verificar_archivos_accesibles(archivos_actuales)
    if errores:
        return [], dir_originales, errores

    dir_originales.mkdir(exist_ok=True)
    nombres_respaldados = {p.name.lower() for p in archivos_originales}
    for arch in archivos_actuales:
        if arch.name.lower() not in nombres_respaldados:
            shutil.copy2(arch, dir_originales / arch.name)

    para_procesar: list[Path] = []
    for arch in archivos_actuales:
        en_orig = dir_originales / arch.name
        para_procesar.append(en_orig if en_orig.exists() else arch)

    return para_procesar, dir_originales, []
