"""Exploración de carpetas instituciones/<colegio>/<vigencia>/Contratos/<contrato>, fotos y respaldos."""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pymupdf as fitz

CARPETA_ORIGINALES = "_originales"
CARPETAS_IGNORADAS = {"_originales", "_por_revisar", "__pycache__"}
ARCHIVOS_SISTEMA_IGNORADOS = {
    "thumbs.db",
    "desktop.ini",
    ".ds_store",
    "resumen_revision.html",
    "resumen_revision.json",
}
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


def es_ruta_dentro_de(ruta: Path, raiz: Path) -> bool:
    """Verifica estrictamente que `ruta` resuelve dentro de `raiz` (prevención CWE-22)."""
    try:
        r_res = ruta.resolve()
        base_res = raiz.resolve()
        return r_res == base_res or r_res.is_relative_to(base_res)
    except (OSError, ValueError):
        return False


def _segmento_valido(segmento: str) -> bool:
    """Rechaza separadores de ruta, secuencias '..' o bytes nulos en nombres de carpeta."""
    if not segmento or "\x00" in segmento:
        return False
    if segmento in (".", ".."):
        return False
    return "/" not in segmento and "\\" not in segmento


def _resolver_subcarpeta_segura(raiz: Path, *segmentos: str) -> Path | None:
    """Construye una subcarpeta dentro de `raiz` verificando que nunca escape del directorio base."""
    actual = raiz
    for seg in segmentos:
        if not _segmento_valido(seg):
            return None
        actual = actual / seg
    if not es_ruta_dentro_de(actual, raiz):
        return None
    return actual


def _coincide_vigencia_activa(nombre_carpeta: str, vigencia_activa: str | None) -> bool:
    """Comprueba si una carpeta de vigencia coincide con el año filtro (ej. '2026' o 'Vigencia 2026')."""
    filtro = (vigencia_activa or "").strip().lower()
    if not filtro:
        return True
    nombre = nombre_carpeta.strip().lower()
    if nombre == filtro:
        return True
    return bool(re.search(rf"(?<!\d){re.escape(filtro)}(?!\d)", nombre))


def listar_vigencias(
    ruta_raiz: str | Path,
    colegio: str,
    vigencia_activa: str | None = None,
) -> list[str]:
    """Lista los años de vigencia dentro de un colegio (más recientes primero, opcionalmente filtrados)."""
    raiz = Path(ruta_raiz)
    carpeta = _resolver_subcarpeta_segura(raiz, colegio)
    if carpeta is None or not carpeta.exists() or not carpeta.is_dir():
        return []
    dirs = [
        p.name
        for p in carpeta.iterdir()
        if p.is_dir()
        and not p.name.startswith((".", "_"))
        and _coincide_vigencia_activa(p.name, vigencia_activa)
    ]
    return sorted(dirs, key=_clave_orden_natural, reverse=True)


def _encontrar_carpeta_contratos(ruta_raiz: str | Path, colegio: str, vigencia: str) -> Path | None:
    """Busca la subcarpeta 'Contratos' sin distinguir mayúsculas/minúsculas."""
    raiz = Path(ruta_raiz)
    base = _resolver_subcarpeta_segura(raiz, colegio, vigencia)
    if base is None or not base.exists() or not base.is_dir():
        return None
    for p in base.iterdir():
        if p.is_dir() and p.name.strip().lower() == "contratos" and es_ruta_dentro_de(p, raiz):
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
    """Devuelve la ruta absoluta de la carpeta de un contrato específico dentro de `ruta_raiz`."""
    raiz = Path(ruta_raiz)
    carpeta_contratos = _encontrar_carpeta_contratos(raiz, colegio, vigencia)
    if not carpeta_contratos or not _segmento_valido(contrato):
        return None
    objetivo = carpeta_contratos / contrato
    if not es_ruta_dentro_de(objetivo, raiz):
        return None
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


def listar_archivos_no_soportados(carpeta: Path) -> list[Path]:
    """
    Lista archivos directamente en `carpeta` que NO son PDF ni foto soportada
    (ej. .zip, .rar, .docx, .xlsx, .heic), ignorando archivos ocultos/sistema.
    """
    if not carpeta.exists() or not carpeta.is_dir():
        return []
    no_sop = [
        p
        for p in carpeta.iterdir()
        if p.is_file()
        and not p.name.startswith(".")
        and p.name.lower() not in ARCHIVOS_SISTEMA_IGNORADOS
        and p.suffix.lower() not in EXTENSIONES_ENTRADA
    ]
    return sorted(no_sop, key=lambda p: _clave_orden_natural(p.name))


def limpiar_originales_antiguos(
    ruta_instituciones: str | Path,
    dias_retencion: int = 30,
    vigencia_activa: str | None = None,
) -> tuple[int, int]:
    """
    Recorre únicamente la estructura `<colegio>/<vigencia>/Contratos/<contrato>/_originales`
    (sin escaneo recursivo profundo) y elimina respaldos con más de `dias_retencion` días.
    Si una carpeta `_originales` queda vacía, también se elimina.

    Retorna (elementos_eliminados, carpetas_originales_vacias_eliminadas).
    """
    raiz = Path(ruta_instituciones)
    if not raiz.exists() or not raiz.is_dir() or dias_retencion <= 0:
        return 0, 0

    limite = datetime.now() - timedelta(days=dias_retencion)
    eliminados = 0
    originales_vacias = 0

    for colegio in listar_instituciones(raiz):
        for vig in listar_vigencias(raiz, colegio, vigencia_activa=vigencia_activa):
            for cto in listar_contratos(raiz, colegio, vig):
                carpeta_cto = obtener_carpeta_contrato(raiz, colegio, vig, cto)
                if carpeta_cto is None:
                    continue
                dir_orig = carpeta_cto / CARPETA_ORIGINALES
                if not dir_orig.exists() or not dir_orig.is_dir():
                    continue
                try:
                    for item in list(dir_orig.iterdir()):
                        fecha_item: datetime | None = None
                        m_stamp = re.match(r"respaldo_(\d{8})_(\d{6})", item.name)
                        if m_stamp:
                            try:
                                fecha_item = datetime.strptime(
                                    f"{m_stamp.group(1)}_{m_stamp.group(2)}", "%Y%m%d_%H%M%S"
                                )
                            except ValueError:
                                fecha_item = None
                        if fecha_item is None:
                            fecha_item = datetime.fromtimestamp(item.stat().st_mtime)

                        if fecha_item < limite:
                            if item.is_dir():
                                shutil.rmtree(item, ignore_errors=True)
                            else:
                                item.unlink(missing_ok=True)
                            eliminados += 1

                    # Si _originales quedó completamente vacía tras limpiar, borrarla también
                    if dir_orig.exists() and not any(dir_orig.iterdir()):
                        dir_orig.rmdir()
                        originales_vacias += 1
                except OSError:
                    continue

    return eliminados, originales_vacias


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
    Lee SIEMPRE únicamente los archivos (PDFs y fotos) directamente dentro de `carpeta_contrato`,
    ignorando por completo cualquier subcarpeta (incluida `_originales/`).

    Permite ejecutar el proceso cuántas veces quiera la usuaria (por ejemplo, primero cuando
    llegan los documentos iniciales y días después cuando agrega los documentos finales):
    1. Verifica que ningún PDF actual tenga contraseña o esté dañado ANTES de tocar nada.
    2. Guarda una copia intacta con marca de tiempo en `_originales/respaldo_YYYYMMDD_HHMMSS/`.
    3. Devuelve las rutas desde ese respaldo recién creado para procesarlas sin conflicto al
       reescribir los PDFs ordenados en la carpeta principal del contrato.
    """
    _ = usar_originales  # Conservado solo por compatibilidad de firma
    dir_originales = carpeta_contrato / CARPETA_ORIGINALES

    archivos_actuales = listar_archivos_entrada_en_carpeta(carpeta_contrato)
    if not archivos_actuales:
        return [], dir_originales, []

    # Verificar contraseñas o PDFs dañados ANTES de respaldar o modificar la carpeta
    errores = verificar_archivos_accesibles(archivos_actuales)
    if errores:
        return [], dir_originales, errores

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:19]
    dir_lote_respaldo = dir_originales / f"respaldo_{stamp}"
    dir_lote_respaldo.mkdir(parents=True, exist_ok=True)

    para_procesar: list[Path] = []
    for arch in archivos_actuales:
        copia = dir_lote_respaldo / arch.name
        shutil.copy2(arch, copia)
        para_procesar.append(copia)

    return para_procesar, dir_lote_respaldo, []
