# Fase 0 — Esqueleto del proyecto

> Pega esto en Claude Code, en la carpeta raíz del proyecto, empezando en **modo plan**.

```
Lee CLAUDE.md y todos los archivos de docs/ y config/. Aún no escribas código.

1. Resume en máx. 10 líneas lo que has entendido del proyecto.
2. Dime las dudas bloqueantes (máx. 5). Si no hay, sigue.
3. Propón el plan de la Fase 0 y espera mi OK.

Fase 0 — objetivos:
- Inicializar el repo (git) y el proyecto Python con uv (Python 3.12), layout src/jobhunter.
- pyproject.toml con las dependencias mínimas justificadas (typer, pydantic v2 + pydantic-settings, sqlalchemy 2, alembic, httpx, pyyaml, jinja2, fastapi, uvicorn, ollama, pymupdf, playwright, rapidfuzz, structlog; dev: pytest, pytest-asyncio, respx, ruff).
- Carga de configuración desde config/app.yaml y config/profile.yaml (con validación Pydantic; mensajes de error claros si faltan o están mal; los *.example.* ya existen).
- Base de datos SQLite + modelos y migración inicial de Alembic según docs/ARCHITECTURE.md.
- CLI con Typer: `jobhunter doctor` que compruebe: versión de Python, config válida, BD accesible, Ollama alcanzable, modelo configurado descargado, si la GPU se está usando (/api/ps tras una llamada mínima), y Playwright/Chromium instalado. Salida con ✓/✗ y la acción concreta para arreglar cada ✗.
- Logging estructurado sin datos personales.
- .gitignore (data/, .env, config/profile.yaml, config/app.yaml, config/voice.md, config/companies.yaml, .venv, __pycache__), .env.example.
- scripts/setup.ps1 (uv sync + playwright install chromium + alembic upgrade) y scripts/run.ps1 (placeholder que arranque uvicorn en 127.0.0.1 cuando exista la web).
- Tests básicos (config, BD en memoria) y ruff configurado.

Criterios de aceptación: `uv run pytest` y `uv run ruff check .` pasan; `uv run jobhunter doctor` se ejecuta en Windows y reporta el estado real de mi entorno. Haz commits pequeños. Al terminar actualiza docs/STATUS.md y docs/DECISIONS.md y dime cómo probarlo.
```
