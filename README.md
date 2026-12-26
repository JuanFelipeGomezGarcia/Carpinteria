# 📂 Organizador y Auditor de Contratos Escolares

Aplicación **100% local y gratuita** para organizar, enderezar, separar, renombrar y auditar expedientes contractuales de instituciones educativas.

Funciona con **arquitectura híbrida de bajo consumo**:
1. **Motor rápido local (`PyMuPDF` + `RapidOCR` + `OpenCV`):** procesa ~90–95% de las páginas sin usar IA pesada. Soporta tanto PDFs con texto extraíble como PDFs escaneados (CamScanner, WhatsApp, etc.), endereza hojas volteadas (`90°/180°/270°`), separa PDFs mezclados, ordena páginas internas, detecta páginas faltantes y revisa firmas.
2. **Respaldo especialista con `Ollama` local (uso mínimo):** solo se consulta si alguna página salió muy borrosa/dudosa al clasificar o si una casilla de firma quedó ambigua en OpenCV. Si Ollama está apagado, la aplicación **sigue funcionando igual** y te muestra la foto recortada de la firma dudosa en pantalla.

---

## 📁 Estructura esperada de carpetas

La carpeta raíz (`instituciones`) es **totalmente editable** desde la misma aplicación:

```text
<ruta_instituciones>/
└── <Nombre del Colegio>/
    └── <Año de vigencia (ej. 2026)>/
        └── Contratos/
            └── <Nombre del Contrato (ej. Contrato 14)>/
                └── (aquí descargas los PDFs como vengan: 1 solo PDF mezclado o varios sueltos)
```

Al presionar **Organizar y revisar contrato**, la aplicación:
- Guarda una copia intacta de los archivos descargados en `_originales/` (nunca pierdes archivos).
- Deja en la carpeta del contrato los **13 documentos oficiales** con su nombre exacto + **`Otros documentos.pdf`** (para CDT, certificado de inhabilidades, RUT, facturas, seguridad social, cotizaciones, etc.).
- Muestra un resumen visual en pantalla y guarda `resumen_revision.html` dentro de la carpeta del contrato.

### Lista de los 13 documentos oficiales
1. `1 CDP.pdf` *(firma: Pagadora/Pagador)*
2. `2 Estudio previo.pdf` *(firma: Rector/Rectora)*
3. `3 Resolucion adjudicacion.pdf` *(firma: Rector/Rectora)*
4. `4 Contrato.pdf` *(firmas: Rector/Rectora + Contratista)*
5. `5 RP.pdf` *(firma: Pagadora/Pagador)*
6. `6 Designacion de supervision.pdf` *(firma: Rector/Rectora)*
7. `7 Acta inicio.pdf` *(firmas: Supervisora/Supervisor + Contratista)*
8. `8 Informe supervision.pdf` *(firma: Supervisora/Supervisor)*
9. `9 Acta de recibido a satisfaccion.pdf` *(firma: Supervisora/Supervisor; si hay varios egresos: `9 Acta de recibido a satisfaccion 1.pdf`, `... 2.pdf`, ...)*
10. `10 Orden de pago.pdf` *(firma: Rector/Rectora; si hay varios egresos: `10 Orden de pago 1.pdf`, `... 2.pdf`, ...)*
11. `11 Egreso.pdf` *(firmas: Rector/Rectora + Pagadora/Pagador + Contratista; si hay varios egresos: `11 Egreso 1.pdf`, `... 2.pdf`, ...)*
12. `12 Acta liquidacion.pdf` *(firmas: Rector/Rectora + Contratista — la numeración no se corre)*
13. `13 Certificación publicación.pdf` *(firma: Pagadora/Pagador)*
14. `14 Liberacion de saldos.pdf` *(opcional — solo si existe en el contrato; firmas: Rector/Rectora + Contratista)*
- `Otros documentos.pdf` *(todo documento soporte sin numeración)*

> **Capacidades y validaciones automáticas:**
> - **Re-ejecución libre (por entregas parciales):** las carpetas no quedan bloqueadas ni "marcadas como hechas". Puedes procesar el mismo contrato cuántas veces quieras (por ejemplo primero los documentos iniciales y después al agregar los finales); el programa siempre toma solo los archivos actuales de la carpeta (ignorando `_originales/` y cualquier subcarpeta) y guarda un historial informativo en la pestaña **🕒 Historial**.
> - **Numeración fija:** si falta algún documento, solo se indica en el resumen y nunca se corre la numeración.
> - **Motor rápido en Windows:** usa el OCR nativo en español de Windows (con respaldo automático en `RapidOCR`), procesando un contrato completo de ~28 páginas escaneadas en **~25–45 segundos**.
> - **Fotos de WhatsApp y PDFs con contraseña:** acepta tanto PDFs como fotos sueltas (`.jpg`/`.png`) y exporta todo como PDF organizado. Si un PDF tiene contraseña, detiene el proceso sin tocar los archivos y muestra una alerta clara.
> - **Páginas 100% en blanco:** descarta automáticamente hojas completamente vacías (típicas de escáner doble cara).
> - **Validación de colegio, vigencia y número de contrato:** avisa con un `warning` si no coinciden o si se mezclaron hojas de otro contrato, pero organiza el expediente de todas maneras.
> - **Checklist completo + modo en lote:** muestra el listado del 1 al 13 (más #14 si aplica) con check (✅) solo si cumple hojas y firmas; permite organizar un contrato o armar una lista en lote.

---

## 🛠️ Guía paso a paso para instalar en el PC de tu mamá (Windows)

### Paso 1: Instalar Python (solo se hace una vez)
1. Descarga **Python 3.11 o 3.12** desde: https://www.python.org/downloads/
2. Al abrir el instalador, **MUY IMPORTANTE**: marca la casilla abajo que dice **`Add python.exe to PATH`**.
3. Haz clic en **Install Now** y espera a que termine.

### Paso 2: Descargar este proyecto en el PC
Opción A (con Git):
```powershell
git clone https://github.com/JuanFelipeGomezGarcia/Carpinteria.git
```
Opción B (sin Git):
1. Entra a https://github.com/JuanFelipeGomezGarcia/Carpinteria
2. Haz clic en **Code → Download ZIP** y descomprímelo por ejemplo en `C:\OrganizadorContratos`.

### Paso 3: Instalar dependencias de Python (1 clic)
1. Abre la carpeta del proyecto.
2. Haz doble clic en **`instalar.bat`**.
3. Espera 1–2 minutos mientras crea el entorno `.venv` e instala `PyMuPDF`, `RapidOCR`, `OpenCV` y `Streamlit`.

### Paso 4: Instalar Ollama y el modelo visual liviano (para respaldo en dudas)
1. Descarga e instala Ollama para Windows desde: https://ollama.com/download
2. Una vez instalado, abre **Símbolo del sistema (CMD)** o **PowerShell** y ejecuta:
   ```powershell
   ollama pull gemma3:4b
   ```
   *(Pesa aprox. 3.3 GB, usa 256 tokens fijos por imagen y excelente español; además solo se consulta en páginas o firmas dudosas que el OCR/OpenCV no hayan resuelto con seguridad).*
3. Ollama quedará corriendo automáticamente en segundo plano al encender Windows (verás el ícono de la llama junto al reloj).

### Paso 5: Abrir la app y configurar la ruta de `instituciones`
1. Haz doble clic en **`iniciar_app.bat`**. Se abrirá automáticamente el navegador web.
2. En el menú izquierdo (**⚙️ Configuración**):
   - Borra la ruta de ejemplo y pega la ruta real de la carpeta `instituciones` en el PC de tu mamá (ejemplo: `C:\Users\Mama\Documents\instituciones`).
   - Haz clic en **🔌 Probar Ollama** para confirmar que responde.
   - Haz clic en **💾 Guardar**.
   *(Esta ruta se guarda en `config.json`, un archivo local que Git ignora, así que nunca choca con otros PCs).*

### Paso 6: Crear acceso directo en el Escritorio para tu mamá
1. Haz clic derecho sobre **`iniciar_app.bat`** → **Enviar a → Escritorio (crear acceso directo)** (en Windows 11: *Mostrar más opciones → Enviar a → Escritorio*).
2. Renombra el acceso directo en el escritorio a **`Organizar Contratos`**.
3. ¡Listo! Cada vez que tu mamá descargue un contrato en su carpeta, solo abre **Organizar Contratos**, elige **Colegio → Vigencia → Contrato** y presiona **Organizar y revisar contrato**.

---

## 🔒 Privacidad
- Todo el procesamiento ocurre **100% dentro del computador** (ningún contrato, cédula o firma se envía a internet).
- El archivo `.gitignore` está configurado para impedir que se suban carpetas de muestra, PDFs o `config.json` a GitHub.

---

## 🔧 Personalización avanzada
- Si algún formato cambia de título o agrega un documento nuevo, puedes editar **`catalogo_documentos.json`** sin tocar el código Python.
- Para revisar las reglas exactas usadas por la skill, consulta **`SKILL.md`**.
