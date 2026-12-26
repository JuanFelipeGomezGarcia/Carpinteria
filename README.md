# 📂 Organizador y Auditor de Contratos Escolares

Aplicación **100% local y gratuita** para organizar, enderezar, separar, renombrar y auditar expedientes contractuales de instituciones educativas en Windows 11 / Windows 10.

Funciona con **arquitectura híbrida rápida y de bajo consumo**:
1. **Motor rápido local (`Windows OCR en español` + respaldo `RapidOCR` + `OpenCV` + `PyMuPDF`):** procesa un contrato completo de ~30 páginas escaneadas en **~25–35 segundos** sin usar IA pesada. Soporta PDFs con texto extraíble, PDFs escaneados y fotos sueltas de WhatsApp (`.jpg`/`.png`).
2. **Respaldo especialista con `Ollama` local (`gemma3:4b`, uso mínimo):** solo se consulta si alguna página salió muy borrosa/dudosa al clasificar o si una firma quedó ambigua en OpenCV. Si Ollama está apagado, la aplicación **sigue funcionando igual** y muestra el recorte visual de la firma en pantalla.

---

## 📁 Estructura de carpetas y archivos finales (sin tildes)

La carpeta raíz (`instituciones`) es **totalmente editable** desde el panel lateral de la app:

```text
<ruta_instituciones>/
└── <Nombre del Colegio>/
    └── <Año de vigencia (ej. 2026)>/
        └── Contratos/
            └── <Nombre del Contrato (ej. Contrato 14)>/
                └── (descarga aquí los PDFs o fotos como vengan)
```

Al presionar **Organizar y revisar contrato**, la carpeta del contrato queda **limpia únicamente con los PDFs oficiales (sin tildes)** más la carpeta `_originales/` (el resumen se muestra directamente en la pantalla de la aplicación, sin ensuciar la carpeta con archivos extra):

1. `1 CDP.pdf` *(firma: Pagadora/Pagador/Tesorera/Tesorero)*
2. `2 Estudio previo.pdf` *(firma: Rector/Rectora/Ordenador del gasto)*
3. `3 Resolucion adjudicacion.pdf` *(firma: Rector/Rectora)*
4. `4 Contrato.pdf` *(firmas: Rector/Rectora + Contratista)*
5. `5 RP.pdf` *(firma: Pagadora/Pagador)*
6. `6 Designacion de supervision.pdf` *(firma: Rector/Rectora)*
7. `7 Acta inicio.pdf` *(firmas: Supervisora/Supervisor + Contratista)*
8. `8 Informe supervision.pdf` *(firma: Supervisora/Supervisor)*
9. `9 Acta de recibido a satisfaccion.pdf` *(o `... 1.pdf`, `... 2.pdf` si hay varios egresos; firma: Supervisora)*
10. `10 Orden de pago.pdf` *(o `... 1.pdf`, `... 2.pdf` si hay varios egresos; firma: Rector)*
11. `11 Egreso.pdf` *(o `... 1.pdf`, `... 2.pdf` si hay varios egresos; firmas: Rector + Pagadora + Contratista)*
12. `12 Acta liquidacion.pdf` *(firmas: Rector + Contratista)*
13. `13 Certificacion publicacion.pdf` *(firma: Pagadora)*
14. `14 Liberacion de saldos.pdf` *(opcional — solo si existe en el contrato; firmas: Rector + Contratista)*
- `Otros documentos.pdf` *(CDT, certificado de inhabilidades, RUT, facturas, seguridad social, pólizas, otrosí, etc.)*

### Funcionalidades clave
* **Re-ejecución libre (entregas por partes):** las carpetas no se marcan como "hechas". Puedes volver a correr el mismo contrato cuántas veces necesites (ej. primero llegan docs iniciales y días después los finales); siempre lee solo los archivos actuales de la carpeta (ignorando `_originales/` y subcarpetas).
* **Deduplicación inteligente:** si en una segunda entrega el colegio reenvía documentos repetidos, conserva automáticamente la **versión más completa** (más firmas válidas / más secciones) y, en empate, la **más legible**.
* **Cuadre financiero automático:** suma el valor de todos los egresos (`11 Egreso`) y verifica si coincide con el valor del contrato (teniendo en cuenta `14 Liberacion de saldos` si existe).
* **Numeración fija:** si falta algún documento, solo aparece en el resumen y nunca se corre el número de los demás.
* **Limpieza automática cada mes:** los respaldos dentro de `_originales/` con más de **30 días** (configurable) se eliminan automáticamente al abrir la app para no llenar el disco.
* **Protección ante problemas:** alerta y detiene sin tocar nada si un PDF tiene contraseña; avisa si hay archivos no soportados (`.zip`, `.docx`, `.heic`, etc.); omite hojas estrictamente 100% en blanco; y genera advertencias (`warning`) si el colegio, la vigencia o el número de contrato no coinciden.

---

## 🛠️ Instalación rápida en Windows 11 (1 solo clic)

Todo está automatizado en **`instalar.bat`**. No necesitas instalar Python ni Ollama a mano:

### Paso 1: Descargar la carpeta del proyecto en el PC de tu mamá
Opción A (más fácil, sin Git):
1. Entra a https://github.com/JuanFelipeGomezGarcia/Carpinteria
2. Haz clic en el botón verde **Code → Download ZIP**.
3. Descomprime el ZIP en una carpeta fija, por ejemplo `C:\OrganizadorContratos`.

Opción B (con Git):
```powershell
git clone https://github.com/JuanFelipeGomezGarcia/Carpinteria.git C:\OrganizadorContratos
```

### Paso 2: Ejecutar `instalar.bat` (instala TODO automáticamente)
1. Abre `C:\OrganizadorContratos` y haz **doble clic en `instalar.bat`**.
   *(Si Windows Defender muestra aviso la primera vez, haz clic en **Más información → Ejecutar de todas formas**).*
2. El instalador hará **todo solo** (tarda ~5 minutos la primera vez porque descarga las librerías y el modelo de IA):
   - Instala **Python 3.12** automáticamente si el PC no lo tiene.
   - Crea el entorno virtual `.venv` e instala `PyMuPDF`, `RapidOCR`, `OpenCV`, `Streamlit` y `Windows OCR`.
   - Verifica si Windows 11 tiene activo el **OCR nativo en español**.
   - Instala **Ollama** automáticamente y descarga **`gemma3:4b`** (~3.4 GB).
   - Crea `config.json`.
   - Crea automáticamente el acceso directo **`Organizar Contratos`** en el **Escritorio**.
3. Al final te preguntará si deseas abrir la app de una vez (`S`).

### Paso 3: Configurar la carpeta `instituciones` (una sola vez)
1. Al abrirse la app en el navegador (`http://localhost:8501`), ve al panel izquierdo (**⚙️ Configuración**):
   - Pega la ruta real de la carpeta `instituciones` en el PC de tu mamá (ej. `C:\Users\Mama\Documents\instituciones`).
   - Verifica que diga **`Carpeta válida (X colegio(s) encontrado(s))`**.
   - Haz clic en **🔌 Probar Ollama** (debe confirmar `Conectado a Ollama (gemma3:4b)`).
   - Haz clic en **💾 Guardar**.
2. ¡Listo! De ahí en adelante tu mamá solo hace doble clic en **`Organizar Contratos`** en su Escritorio.

> **Nota sobre OCR rápido en Windows 11:** Si durante `instalar.bat` aparece el aviso de que falta el paquete de idioma español para Windows OCR, la app igual funciona con `RapidOCR`, pero para máxima velocidad (~6x más rápido) solo ve a **Configuración de Windows → Hora e idioma → Idioma y región** y agrega **Español (Colombia / México)**.

---

## 🔧 Solución de problemas frecuentes en Windows 11

* **"Python no se reconoce como un comando..." al correr `instalar.bat`:** Reinstala Python marcando la casilla **`Add python.exe to PATH`** y reinicia la ventana.
* **Windows Defender / SmartScreen pregunta al abrir `.bat`:** Haz clic en **Más información → Ejecutar de todas formas** (ocurre solo la primera vez en scripts descargados de internet).
* **Ollama dice "No se pudo conectar":** Abre el menú Inicio, busca **Ollama** y ábrelo. Aunque Ollama esté apagado, la app igual funciona en modo OCR + OpenCV.
* **Actualizar el sistema en el futuro (1 clic):** Cuando subas mejoras a GitHub desde tu PC, en el PC de tu mamá solo abre la app y haz clic en **⚙️ Configuración → 🔄 Actualizar programa desde GitHub** (o doble clic en `actualizar.bat`). Funciona tanto si instalaste con Git como por ZIP, y **nunca borra `config.json`, `historial.json` ni Ollama**.

---

## 🔒 Privacidad
* Todo el procesamiento es **100% local** (ningún contrato, cédula ni firma sale del computador).
* `.gitignore` bloquea carpetas de muestra, PDFs, `config.json` e `historial.json` para que jamás se suban datos reales a GitHub.
