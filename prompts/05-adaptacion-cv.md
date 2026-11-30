# Fase 5 — Adaptación del CV y generación del PDF

```
Modo plan. Lee CLAUDE.md y docs/CV_TAILORING.md (es la especificación; síguela). Implementa la Fase 5.

Objetivos:
1. `cv/templates/`: plantilla HTML/CSS basada en el aspecto de mi CV original (usa lo registrado en docs/DECISIONS.md en la Fase 2), una columna, compatible con ATS, etiquetas en ES/EN. `cv/render.py`: HTML → PDF con Playwright (Chromium), fuentes embebidas, control del nº de páginas (máx. `cv_max_pages`; si se pasa, recortar por relevancia, no reducir la letra por debajo de un mínimo legible).
2. `cv/tailor.py` con los modos `light` y `full` según el documento: selección por ids (el LLM nunca devuelve texto libre en la selección), adaptación del resumen, reordenación, y en `full` reformulación de bullets sin añadir hechos.
3. `cv/validate.py`: validador determinista anti-invención exactamente como describe el documento (facts, empresas, fechas, cifras, placeholders, longitud). Si falla → reintento con feedback (máx. 2) → fallback al bullet original.
4. Informe de cobertura de palabras clave, honesto: qué requisitos cubro y cuáles no.
5. Diff legible `cv_diff.md` entre el CV maestro y el adaptado.
6. CLI: `jobhunter cv tailor <job_id> [--mode light|full] [--lang es|en]` → escribe en data/output/{job_id}/ (cv.pdf, cv.json, cv_diff.md, report.json) y registra en `documents` con modelo y versión de prompt.
7. Tests, incluidos **tests adversariales**: un FakeLLM que inyecta una tecnología inexistente, una cifra inventada, un cargo distinto o una fecha cambiada; el validador debe rechazarlos todos. Test de render (el PDF se genera, tiene texto extraíble y ≤ N páginas).

Criterios: genero el CV para 3 ofertas distintas, abro los PDF y son claramente distintos entre sí, correctos y sin nada inventado; el informe dice la verdad sobre lo que me falta. Actualiza docs/STATUS.md.
```
