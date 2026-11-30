# Decisiones

Registro breve: fecha · decisión · motivo · alternativas descartadas.
Incluye aquí la elección del modelo LLM (con resultados del benchmark) y cualquier dependencia añadida.

## 2026-11-30 · Fase 0

### Entorno: Smart App Control (SAC)
- **Python 3.12 oficial de python.org (firmado), no el gestionado por uv.** SAC bloquea el `python.exe` sin firma que uv crea en el venv cuando el intérprete base es python-build-standalone; con el Python firmado, uv copia el lanzador firmado y funciona. Fijado con `[tool.uv] python-preference = "only-system"`. Instalado con `winget install Python.Python.3.12` (última build binaria: 3.12.10). Descartado: desactivar SAC (no se puede reactivar sin reinstalar Windows).
- **SQLAlchemy compilado sin extensiones Cython** (`no-binary-package` + `DISABLE_SQLALCHEMY_CEXT=1` en `[tool.uv.extra-build-variables]`). SAC bloquea sus `.pyd`; la versión en Python puro está soportada oficialmente y la diferencia de rendimiento es irrelevante aquí. Las demás extensiones nativas (pydantic-core, rapidfuzz, pymupdf, greenlet, numpy…) se importan bien (comprobado una por una).
- **Comandos vía `python -m`.** SAC bloquea los lanzadores `.exe` de console scripts que genera uv (`jobhunter.exe`, `pytest.exe`, `alembic.exe`, `playwright.exe`). Se añade `jobhunter/__main__.py`, `jobhunter db upgrade` (evita llamar a `alembic.exe`) y `scripts/jh.ps1`. `ruff.exe` sí funciona (binario con reputación). El entry point `jobhunter` se mantiene en pyproject para otros entornos.

### Dependencias
| Paquete | Motivo |
|---|---|
| typer | CLI (`jobhunter …`); incluye rich para la salida de `doctor`. |
| pydantic v2 | Validación de config y, más adelante, esquemas de salida estructurada del LLM. |
| pydantic-settings | Lectura de `.env` / variables `JOBHUNTER_*`. |
| sqlalchemy 2 | ORM y acceso a SQLite. |
| alembic | Migraciones del esquema. |
| httpx | Cliente HTTP de las fuentes de ofertas (timeouts, reintentos); base del cliente de Ollama. |
| pyyaml | Leer `config/*.yaml` y `data/master_cv.yaml`. |
| jinja2 | Plantillas de prompts (`.md.j2`) y HTML del CV/web. |
| fastapi + uvicorn | Interfaz web local (Fase 7). |
| ollama | Cliente oficial de la API local de Ollama (generate/embed/ps). |
| pymupdf | Extraer texto/rasterizar el CV original en PDF (Fase 2). Trae `pymupdf4llm`/`pymupdf-layout` (y onnxruntime/numpy) como dependencias transitivas. |
| playwright | Render HTML → PDF con Chromium. |
| rapidfuzz | Similitud difusa para la deduplicación. |
| structlog | Logging estructurado con redacción de PII. |
| dev: pytest, pytest-asyncio, respx, ruff | Tests, tests async, mock de HTTP (también de Ollama, que usa httpx), lint. |

### Diseño
- **Enums como texto + CHECK** (`native_enum=False`) en lugar de tablas o enteros: legibles en SQLite y fáciles de migrar. Restricciones con nombres deterministas (naming convention) y Alembic en `render_as_batch` para poder alterarlas en SQLite.
- `applications.job_id` único (una candidatura por oferta); `documents` único por `(job_id, kind, version)`; `job_embeddings` con PK `(job_id, model)`; FK con `ON DELETE CASCADE` y `PRAGMA foreign_keys=ON`.
- Añadido `jobs.remote_type` como enum (`remote|hybrid|onsite|unknown`), no especificado en ARCHITECTURE.md.
- **Config estricta** (`extra="forbid"`): una errata en el YAML es un error claro, no un valor ignorado en silencio. `generation_model` vacío es válido en config pero `doctor` lo marca ✗.
- **Rutas**: raíz detectada por `pyproject.toml` (o `JOBHUNTER_HOME`); BD en `data/jobhunter.db` salvo `JOBHUNTER_DB_URL`.
- **Criterio GPU en doctor**: llamada mínima (`num_predict=1`, o `embed` si no hay modelo de generación) y `/api/ps`: `size_vram/size ≥ 90 %` ✓, parcial ⚠, 0 ✗.
- **Logging**: consola solo WARNING+ en la CLI (salvo `JOBHUNTER_LOG_LEVEL=DEBUG`); fichero JSON rotativo. El módulo se llama `log.py` para no confundirlo con `logging` de la stdlib.
