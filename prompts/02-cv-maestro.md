# Fase 2 — CV maestro

> Antes: copia tu CV a `data/input/cv.pdf`.

```
Modo plan. Lee CLAUDE.md y docs/CV_TAILORING.md. Implementa la Fase 2: CV maestro estructurado.

Objetivos:
1. src/jobhunter/cv/schema.py: modelos Pydantic del CV maestro según docs/CV_TAILORING.md (ids estables, validación de fechas, tecnologías normalizadas).
2. `jobhunter cv import data/input/cv.pdf`:
   - Extrae el texto con PyMuPDF y rasteriza cada página a PNG (data/output/cv_pages/).
   - Usa el LLM local con salida estructurada para producir data/master_cv.yaml. Marca con comentarios `# REVISAR` los campos con baja confianza o inferidos.
   - NO inventes nada: si un dato no aparece, déjalo vacío.
3. Verificación cruzada: tú (Claude Code) lee también el PDF directamente (texto + imágenes) y compara con lo que produjo el LLM local; muéstrame las discrepancias. Después corrige el YAML conmigo de forma interactiva.
4. `jobhunter cv validate`: valida el YAML contra el esquema y avisa de huecos (bullets sin tecnologías, proyectos sin descripción, fechas inconsistentes, etc.).
5. `jobhunter cv facts`: genera data/facts.json (tecnologías con alias, empresas, instituciones, títulos, fechas, cifras, idiomas, certificaciones). Incluye un diccionario de alias de tecnologías ampliable (JS/JavaScript, TS, Postgres/PostgreSQL, K8s, etc.).
6. Entrevista rápida: lista de preguntas para enriquecer el CV maestro con información real que mi PDF no muestra (proyectos propios, detalles de la FCT, TFG, cursos). Los bullets de proyectos son críticos en un perfil junior. Guarda mis respuestas en el YAML como nuevos bullets con tecnologías; sin cifras que yo no confirme.
7. Análisis del aspecto visual del PDF (tipografía, jerarquía, márgenes, colores) y guárdalo en docs/DECISIONS.md como base para la plantilla de la Fase 5.

Criterios: tests con el CV de ejemplo ficticio (tests/fixtures); data/master_cv.yaml validado y revisado por mí; facts.json generado. No subas mis datos personales a git. Actualiza docs/STATUS.md.
```
