---
name: organizar-contratos-colegios
description: Clasifica, endereza, separa, renombra y audita expedientes contractuales de instituciones educativas (13 documentos obligatorios + #14 opcional Liberación de saldos + soporte de múltiples egresos + Otros documentos.pdf) usando OCR local, OpenCV y respaldo selectivo con Ollama.
---

# Skill: Organizador y Auditor de Contratos Escolares

Esta skill define las reglas exactas de clasificación, ordenamiento de páginas, detección de faltantes, verificación de firmas y validación de colegio/vigencia para los contratos de instituciones educativas almacenados en:

```text
<ruta_instituciones>/<Colegio>/<Año_Vigencia>/Contratos/<Contrato>/
```

## 1. Documentos oficiales del expediente (13 numerados + Otros documentos)

| # | Archivo final exacto (1 instancia) | Si hay múltiples distintos en un mismo contrato | Título identificador en encabezado | Páginas típicas | Firmas obligatorias (última pág.) |
|---|---|---|---|---|---|
| 1 | `1 CDP.pdf` | — | `CERTIFICADO DE DISPONIBILIDAD PRESUPUESTAL` *(no confundir con Tesorería/CDT)* | 1 | Pagadora / Pagador |
| 2 | `2 Estudio previo.pdf` | — | `ESTUDIO PREVIO DE OPORTUNIDAD Y CONVENIENCIA` | 4 (secciones `1.` a `15.`) | Rector / Rectora |
| 3 | `3 Resolucion adjudicacion.pdf` | — | `RESOLUCION DE ADJUDICACION DEL CONTRATO` | 2 (`CONSIDERANDO` → `ARTÍCULO CUARTO`) | Rector / Rectora |
| 4 | `4 Contrato.pdf` | — | `CONTRATO N° ... DE ...` *(sin prefijo de Acta/Resolución/Informe/Designación)* | 5 (`CLÁUSULA PRIMERA` → `DECIMOCTAVA`) | Rector / Rectora + Contratista |
| 5 | `5 RP.pdf` | — | `CERTIFICADO DE REGISTRO PRESUPUESTAL` | 1 | Pagadora / Pagador |
| 6 | `6 Designacion de supervision.pdf` | — | `DESIGNACION DE SUPERVISOR DEL CONTRATO` | 3 (Carta + `ALCANCE` + `Atentamente`) | Rector / Rectora *(notas manuscritas de recibido se ignoran)* |
| 7 | `7 Acta inicio.pdf` | — | `ACTA DE INICIO DEL CONTRATO` | 1 | Supervisora / Supervisor + Contratista |
| 8 | `8 Informe supervision.pdf` | — | `INFORME DE SUPERVISIÓN DEL CONTRATO` | 2 (`ACTIVIDADES` → `ESTADO FINANCIERO` / `COMENTARIOS FINALES`) | Supervisora / Supervisor |
| 9 | `9 Acta de recibido a satisfaccion.pdf` | `9 Acta de recibido a satisfaccion 1.pdf`, `... 2.pdf`, ... | `ACTA DE RECIBIDO A SATISFACCIÓN` | 1 c/u | Supervisora / Supervisor |
| 10 | `10 Orden de pago.pdf` | `10 Orden de pago 1.pdf`, `10 Orden de pago 2.pdf`, ... | `ORDEN DE PAGO` | 1 c/u | Rector / Rectora |
| 11 | `11 Egreso.pdf` | `11 Egreso 1.pdf`, `11 Egreso 2.pdf`, ... | `COMPROBANTE DE EGRESO` | 1 c/u | Rector / Rectora + Pagadora / Pagador + Contratista |
| 12 | `12 Acta liquidacion.pdf` | — | `ACTA DE LIQUIDACION DEL CONTRATO` | 3 (Datos → `ACUERDAN`/Cláusulas 1–5 → Cláusula 6) | Rector / Rectora + Contratista |
| 13 | `13 Certificacion publicacion.pdf` | — | `CERTIFICADO DE PUBLICACION DEL PROCESO CONTRACTUAL` | 1 | Pagadora / Pagador |
| 14 | `14 Liberacion de saldos.pdf` *(opcional)* | — | `COMPROBANTE DE LIBERACIÓN DE SALDOS` | 1–2 (`PAGOS REALIZADOS` → `SALDO A LIBERAR`) | Rector / Rectora + Contratista |
| — | `Otros documentos.pdf` | Todos agrupados en 1 solo PDF | Todo lo que no sea 1–14 (ej. `CDT / Disponibilidad de Tesorería`, `Certificado de Inhabilidades`, RUT, facturas, seguridad social, cotizaciones, etc.) | Variable | Informativo |

## 2. Reglas clave de negocio

1. **Múltiples egresos sin correr la numeración:**
   - Un contrato puede tener varios pagos/egresos. Cada egreso genera su propio `Acta de recibido a satisfacción` (#9), `Orden de pago` (#10) y `Egreso` (#11).
   - Cuando exista más de un documento distinto de #9, #10 o #11, se ordenan por su número consecutivo (`N° ...`) y se guardan manteniendo el mismo prefijo numérico sin correr el 12 ni el 13:
     - `9 Acta de recibido a satisfaccion 1.pdf`, `9 Acta de recibido a satisfaccion 2.pdf`, ...
     - `10 Orden de pago 1.pdf`, `10 Orden de pago 2.pdf`, ...
     - `11 Egreso 1.pdf`, `11 Egreso 2.pdf`, ...
   - Se verifica la firma de **cada una** de las instancias y se avisa si las cantidades entre #9, #10 y #11 no coinciden (ej. 2 egresos pero solo 1 orden de pago).
2. **Validación de Colegio, Vigencia y Número de Contrato (solo advertencia, nunca bloquea):**
   - El OCR compara el nombre de la institución detectado en los encabezados contra la carpeta del colegio seleccionada (tolerando abreviaturas como `IE` / `I.E.` ↔ `INSTITUCIÓN EDUCATIVA`), el año de vigencia contra la carpeta del año (soportando `"2026"` o `"Vigencia 2026"` e ignorando años de leyes citadas), y el número de contrato contra la carpeta del contrato (detectando también si se mezclaron hojas de otro número de contrato).
   - Si detecta discrepancia, muestra un **warning** destacado en el resumen, pero **organiza el contrato de todas maneras**.
3. **PDFs con contraseña, archivos no soportados, fotos sueltas y páginas 100% en blanco:**
   - Si algún PDF está protegido con contraseña o dañado, el proceso se detiene sin modificar la carpeta y muestra una alerta clara indicando que no se pudo acceder.
   - Si en la carpeta hay archivos no soportados (`.zip`, `.rar`, `.docx`, `.xlsx`, `.heic`, etc.), no se borran y se muestra una advertencia en el resumen.
   - Si el colegio envió fotos sueltas (`.jpg`, `.jpeg`, `.png`, etc.), se procesan igual que páginas de PDF (se enderezan, clasifican, auditan y exportan dentro de su PDF final).
   - Las hojas **estrictamente 100% en blanco** (típicas de escáner doble cara) se omiten automáticamente y se informa en el resumen.
4. **Re-ejecución libre, deduplicación inteligente, cuadre financiero y limpieza mensual:**
   - Las carpetas de contrato **no cambian de estado**. La usuaria puede organizar la misma carpeta cuántas veces quiera (por ejemplo, primero cuando llegan los documentos iniciales y luego otra vez cuando llegan los finales).
   - En cada ejecución se leen **únicamente los archivos directamente dentro de la carpeta del contrato**, ignorando subcarpetas (`_originales/`), y se guarda una copia en `_originales/respaldo_.../`. Los respaldos con más de **30 días** se limpian automáticamente cada mes.
   - Dentro de cada carpeta del contrato **solo quedan los PDFs finales sin tildes** y `_originales/` (el resumen se muestra únicamente en la pantalla de Streamlit).
   - Si en una re-entrega llegan documentos repetidos, se compara cada copia y se conserva **la versión más completa** (más firmas válidas / más secciones) y, en empate, **la más legible**.
   - Se suma el valor bruto de todos los **Egresos** y se compara contra el **valor del contrato** (considerando también `14 Liberacion de saldos.pdf` si existe) para mostrar el cuadre financiero en el resumen.
   - Si falta algún documento obligatorio, solo se reporta en el resumen; **nunca se corre la numeración**. El documento **#14 (`14 Liberacion de saldos.pdf`) es opcional**.
   - Todos los nombres finales de PDF van **sin tildes** para compatibilidad con plataformas de carga.
5. **Checklist final de los 13 documentos y modo en lote:**
   - El resumen siempre muestra el listado completo del 1 al 13 con un **check (✅)** únicamente si el documento cumple con todo (presente, todas las hojas/secciones y todas las firmas válidas), y una alerta clara (❌ / ⚠️) si falta el documento, alguna página o alguna firma.
   - La app soporta procesar **un contrato** o **varios contratos en lote** con tablero resumen.
6. **Notas manuscritas ajenas a las firmas requeridas:**
   - Anotaciones informales (como recibidos manuscritos `Rdo` en `6 Designacion de supervision.pdf`) no afectan la validez del documento siempre que no impidan su lectura.
7. **Procesamiento híbrido rápido (Windows OCR nativo + RapidOCR + OpenCV + Ollama mínimo):**
   - Respaldo automático en `_originales/`, Windows OCR nativo en español (~10x más rápido y con tildes reales, con respaldo automático en `RapidOCR`), `OpenCV` para firmas y Ollama visual local (`gemma3:4b`) únicamente para páginas o firmas dudosas.
