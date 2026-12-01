# Adaptación del CV

## Idea central
No se "edita el PDF": se mantiene un **CV maestro estructurado** (`data/master_cv.yaml`) y se **genera un PDF nuevo** para cada oferta seleccionando, ordenando y reformulando solo lo que ya existe. Editar un PDF directamente es frágil y rompe el formato; renderizar desde plantilla da siempre un resultado limpio y compatible con ATS.

## Esquema del CV maestro (extiende JSON Resume; cada elemento con `id` estable)
```yaml
basics: {name, label, email, phone, location, links: {github, linkedin, portfolio}}
summary_variants: [{id, text, tags: []}]       # resúmenes base que puede reformular
education: [{id, institution, degree, area, start, end, details: []}]
experience: [{id, company, role, start, end, location, bullets: [{id, text, tech: [], tags: []}]}]   # incluye FCT/prácticas
projects: [{id, name, url, description, bullets: [{id, text, tech: []}], tech: [], tags: []}]
skills: [{id, category, items: [{name, level?}]}]
languages: [{lang, level}]
certifications: [{id, name, issuer, date}]
```
Regla: cada afirmación con cifra o tecnología debe ser verdad. Los bullets de proyectos y FCT son el material más importante en un perfil junior.

## `facts.json` (derivado, regenerable)
Conjuntos de entidades permitidas extraídos del CV maestro: tecnologías (con alias: `JS`=`JavaScript`, `Postgres`=`PostgreSQL`), empresas, instituciones, títulos, fechas, cifras, idiomas, certificaciones. El validador compara contra esto.

## Pipeline `cv tailor <job_id>`
1. **Análisis de la oferta** → `JobRequirements` (must-have, nice-to-have, tecnologías, idioma, palabras clave ATS). Se cachea desde la fase de análisis.
2. **Selección** (determinista + LLM): qué proyectos, experiencias y skills incluir y en qué orden. El LLM devuelve **solo ids** del CV maestro, nunca texto libre.
3. **Reescritura** (según modo):
   - `light` (por defecto): reordena secciones y bullets, elige el `summary_variant` y lo adapta, destaca skills relevantes. No toca bullets.
   - `full`: además reformula bullets para usar la terminología de la oferta **sin añadir hechos**.
   Reglas del prompt: no añadir tecnologías, cifras, empresas, fechas, cargos ni responsabilidades que no estén en el bullet original; mantener el idioma de la oferta; longitud máxima por bullet.
4. **Validación** (obligatoria, ver abajo). Si falla: reintento con el informe como feedback (máx. 2) → si sigue fallando, usar el texto original del bullet afectado y avisar.
5. **Cobertura de palabras clave**: lista qué requisitos de la oferta cubre el CV y cuáles **no** (con honestidad: "no lo tienes", no se rellena con keywords falsas).
6. **Render**: plantilla HTML/CSS → PDF con Playwright (Chromium). Una página (dos como máximo si hay mucho contenido), texto seleccionable, una columna, sin tablas ni iconos que rompan el parseo ATS, fuentes embebidas.
7. **Guardado**: `data/output/{job_id}/cv.pdf`, `cv.json` (snapshot), `cv_diff.md` (diff legible frente al CV base), `report.json` (validación, cobertura, modelo, versión de prompt) y fila en `documents`.

## Validador anti-invención (`cv/validate.py`)
Comprobaciones deterministas, sin LLM:
- Toda tecnología/herramienta mencionada ∈ `facts.json` (con alias). Detectar menciones aunque no estén en el vocabulario conocido: comparar los tokens capitalizados/técnicos nuevos con los del CV base.
- Empresas, instituciones, títulos y fechas idénticos a los del maestro.
- Cifras y porcentajes presentes en el bullet original.
- Años de experiencia declarados coherentes con las fechas.
- No quedan placeholders (`[...]`, `{{...}}`, `TODO`).
- Longitudes y nº de páginas dentro de límites.
Salida: `ok: bool`, lista de violaciones con texto, motivo y regla. **Tests adversariales obligatorios**: p. ej. el LLM añade "Docker" o "3 años de experiencia" → el validador debe rechazarlo.

## Plantilla
Extraída del aspecto de mi CV original (`data/input/cv.pdf`): se rasterizó la página, se midieron tipografía, jerarquía, márgenes y colores, y se reprodujo un estilo similar en HTML/CSS, mejorando la compatibilidad ATS. Plantilla en `src/jobhunter/cv/templates/`. Debe haber como mínimo una plantilla en español y se debe poder cambiar de idioma de etiquetas (Experiencia/Experience, etc.).

## Edición manual
`data/master_cv.yaml` es editable a mano; `jobhunter cv validate` comprueba el esquema. En la app de escritorio (Documentos → Editar CV), puedo editar el texto de cualquier bullet generado; el validador se reejecuta sobre mi edición (aviso, no bloqueo, porque yo respondo de lo que escribo).
