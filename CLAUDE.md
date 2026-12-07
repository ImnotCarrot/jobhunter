# JobHunter — asistente local de búsqueda de empleo

App local (Windows 11, uso personal) que recopila ofertas junior de desarrollo de software y, con un LLM local (Ollama), adapta mi CV y genera una carta de presentación para cada oferta.

## Prioridades (en este orden)
1. Recolección fiable de ofertas nuevas: sin duplicados, sin bloqueos, solo fuentes legítimas.
2. CV adaptado a cada oferta: PDF nuevo generado desde mi CV maestro (datos estructurados).
3. Cover letter personalizada por oferta/empresa.
4. Seguimiento de candidaturas.
5. (Opcional, al final) autocandidatura asistida con aprobación humana.

## Reglas innegociables
- **Cero invención.** Todo lo que aparezca en un CV o carta debe poder rastrearse a `data/master_cv.yaml` o `config/profile.yaml`. El validador anti-alucinaciones es obligatorio y bloquea la exportación si falla.
- **Nunca enviar una candidatura sin aprobación explícita mía, una por una.** Sin envío masivo. No resolver captchas ni crear cuentas.
- **Fuentes legítimas.** APIs oficiales, JSON/XML públicos de ATS, RSS y entrada manual. NO scrapear LinkedIn, Indeed ni Glassdoor ni ningún sitio cuyos términos o robots.txt lo prohíban. Respetar robots.txt, rate limits y enviar un User-Agent identificable.
- **Local-first.** Mis datos personales no salen de mi máquina. Prohibido llamar a LLMs en la nube salvo `allow_cloud_llm: true` en la config (por defecto `false`).
- **Secretos** en `.env` (nunca en git). `data/` y `.env` en `.gitignore`. Los logs no contienen datos personales (CV, email, teléfono).
- **Windows 11 nativo.** Usar `pathlib`, abrir ficheros con `encoding="utf-8"`, scripts en PowerShell (`scripts/*.ps1`), sin dependencias de bash.
- **Idempotencia.** Ejecutar la recolección dos veces seguidas no crea duplicados ni rompe nada.

## Stack
Python 3.12 · uv · PySide6 (Qt Widgets, escritorio) · Jinja2 · SQLite (SQLAlchemy 2 + Alembic) · Typer (CLI) · httpx · Pydantic v2 · Ollama (LLM y embeddings, API local) · Playwright (HTML→PDF) · pytest + pytest-qt + ruff.

## Comandos
> Smart App Control (Windows) bloquea los lanzadores `.exe` que genera uv (`jobhunter.exe`, `pytest.exe`, `alembic.exe`…). Usa siempre `uv run python -m <módulo>`. Ver `docs/DECISIONS.md`.

- `.\scripts\setup.ps1` — instalación completa (uv sync, Chromium, migraciones, doctor)
- `uv sync` — instalar dependencias
- `uv run python -m jobhunter doctor` (o `.\scripts\jh.ps1 doctor`) — comprueba entorno (Ollama, GPU, modelo, Playwright, BD)
- `uv run python -m jobhunter db upgrade` — aplicar migraciones
- `uv run python -m pytest` / `uv run ruff check .` — tests y lint (deben pasar antes de cada commit)
- `.\scripts\jh.ps1 jobs fetch` / `jobs list --new --seniority junior,unknown` / `runs list` — recolección de ofertas
- `.\scripts\jh.ps1 jobs analyze [--new]` / `jobs rank --top 20` / `jobs rate <id> like|dislike` — análisis con LLM, ranking y feedback
- `.\scripts\jh.ps1 cv tailor <id> [--mode light|full] [--lang es|en] [--no-llm]` — CV adaptado → `data/output/<id>/` (cv.pdf, cv.json, cv_diff.md, report.json)
- `.\scripts\jh.ps1 letter generate <id> [--note "..."] [--lang es|en] [--tone ...]` / `letter export <id>` — carta → `data/output/<id>/` (letter.md, letter.pdf, letter.docx, letter_report.json)
- `.\scripts\jh.ps1 jobs weights show|train|reset` — pesos del ranking aprendidos de mis like/dislike (`data/learned_weights.json`)
- `.\scripts\jh.ps1 sources discover "<empresa>" [--site URL]` / `sources add` — buscar y guardar el ATS de una empresa
- `.\scripts\jh.ps1 sources prune [--days 30] [--apply]` — empresas de `companies.yaml` que no dan ofertas de mi nivel (las comenta, no las borra)
- `.\scripts\jh.ps1 jobs import-mail` — importa mis alertas de empleo del buzón (IMAP solo lectura; ver `mail_alerts` en app.yaml)
- `.\scripts\jh.ps1 jobs pending` (botón «Analizar pendientes») — correo + análisis LLM de todas las ofertas sin analizar + puntuación; `jobs search` = «Buscar ahora» (correo, recolectar, analizar, puntuar)
- `.\scripts\digest.ps1 -Install|-Now|-Remove` — resumen diario como notificación de escritorio (`notifications` en app.yaml); `jobs digest` lo imprime
- `.\scripts\schedule.ps1 -Install|-Status|-Remove` — tarea programada de `jobs search` (Programador de tareas)
- `.\scripts\run.ps1` (= `uv run python -m jobhunter.ui`) — abrir la aplicación de escritorio (bandeja, ofertas, documentos, candidaturas, fuentes, ajustes)
- `.\scripts\jh.ps1 cv tailor <id> --note "..."` — indicación de enfoque para el CV (no aporta hechos)

## Forma de trabajar
- Una fase por sesión (ver `prompts/`). Empieza en modo plan, confirma el plan, implementa.
- Commits pequeños y frecuentes (conventional commits). Tests con cada funcionalidad; las llamadas al LLM deben poder mockearse.
- Antes de usar la API de una fuente de ofertas, **verifica con una petición real que el endpoint sigue vivo** y registra el resultado en `docs/JOB_SOURCES.md`. No te fíes de tu memoria para URLs ni nombres de modelos.
- No añadas dependencias sin justificarlas en `docs/DECISIONS.md`.
- Al terminar cada fase actualiza `docs/STATUS.md` y `docs/DECISIONS.md`.
- Idioma: código, identificadores y commits en inglés; UI y documentación en español; los documentos generados (CV, carta) en el idioma de la oferta.

## Documentación del proyecto
@docs/ARCHITECTURE.md
@docs/JOB_SOURCES.md
@docs/CV_TAILORING.md
@docs/COVER_LETTER.md
@docs/LLM_LOCAL.md
@docs/STATUS.md
