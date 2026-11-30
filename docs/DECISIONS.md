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

## 2026-11-30 · Fase 1 (capa LLM local)

### Modelo de generación: `qwen3.6:35b-a3b`
Benchmark `jobhunter llm bench` (informe `data/output/bench/bench-20261130-162704.md`): 10 ofertas sintéticas, extracción de requisitos, num_ctx 8192, temperatura 0,2, thinking desactivado, 1 pasada. Tags verificados con `ollama list` (Ollama 0.40.19).

| Modelo | JSON válido 1.er intento | Precisión campos | Skills ancladas | Recall must-have | Latencia media / p95 | tok/s | Carga |
|---|---|---|---|---|---|---|---|
| `qwen3.6:35b-a3b` (MoE) | 100 % | 100 % | 100 % | 100 % | 3,4 / 4,3 s | 106 | 19 s, 20,4 GB 100 % GPU |
| `qwen3.6:27b` | 100 % | 100 % | 98 % | 100 % | 4,6 / 5,3 s | 78 | 15 s, 15,7 GB 100 % GPU |
| `gemma4:31b` | 100 % | 100 % | 100 % | 100 % | 7,3 / 8,8 s | 44 | 23 s (VRAM no medible*) |

- **Decisión:** `qwen3.6:35b-a3b`. Empate en calidad de extracción; es el más rápido (~2,4× gemma4, ~1,4× qwen3.6:27b) y el que menos tarda en el p95. Cabe entero en la VRAM con num_ctx 8192 (20,4 GB de 24).
- **Limitaciones:** la extracción con estas fixtures está saturada (los tres sacan 100 %), así que no discrimina calidad. Hacen falta ofertas más difíciles (requisitos ambiguos, años expresados en texto, listas mezcladas) antes de la Fase 4. Solo hubo una pasada.
- **Redacción (muestras `fit_summary`, pendientes de puntuar a mano):** los tres respetan el CV y señalan lo que falta. gemma4 es el más conciso y el que mejor cumple "3–4 frases"; los qwen se alargan un poco. `qwen3.6:35b-a3b` coló una inferencia no respaldada ("disponibilidad para trabajar en remoto desde España"): el validador de la Fase 5/6 tendrá que cazar esto. Se revisará `gemma4:31b` como alternativa para la carta en la Fase 6.
- **Thinking:** se mantiene **desactivado en todas las tareas** (la ausencia en `llm.think` = off). En redacción multiplica la latencia por 5–9 (25–47 s frente a 4–6 s) y los tokens por 10–30, sin mejora clara. En varios casos además cambió a segunda persona ("Your background…"). Se reevaluará con la carta (Fase 6).
- \* `gemma4:31b` aparece en `/api/ps` (y en `ollama ps`) con 2,1 GB tanto de tamaño como de VRAM: es un dato erróneo de Ollama para ese modelo, no de JobHunter, y el % de GPU de doctor no es fiable con él.

### Diseño de la capa LLM
- **Cliente propio sobre la librería `ollama`** (ya era dependencia): `chat` con `format=<JSON Schema>`, `think` por tarea, `options={num_ctx, temperature}` y `keep_alive`. Errores traducidos a excepciones con la acción a seguir (`OllamaUnavailableError`, `ModelNotFoundError` con los modelos disponibles, `LLMTimeoutError`, `StructuredOutputError`, `LLMNotConfiguredError`).
- **JSON Schema con todas las propiedades `required`** (`output_json_schema`). Pydantic no marca como obligatorios los campos con valor por defecto, y en la primera prueba real el modelo los omitía (listas de skills vacías). La validación local sigue usando el modelo Pydantic tal cual.
- **Reintentos:** hasta `llm.max_retries` (2). Se añaden la respuesta inválida y los errores de Pydantic (ruta + mensaje, sin valores) como turno de usuario.
- **Caché `llm_cache`:** clave sha256 de {tipo, modelo, mensajes, esquema, options, think}. La versión del prompt va dentro del texto renderizado, así que editar una plantilla invalida la caché. Solo se guardan respuestas validadas. El bench no usa caché. No hizo falta migración.
- **Métricas** (`CallMetrics`): tokens de entrada/salida, latencia de pared, carga, tokens/s (`eval_count/eval_duration`), intentos y si fue válido a la primera. Van al log `llm_call` y a callbacks; nunca se registran prompts ni respuestas (además, `prompt`, `messages`, `response`, `content`… se añaden a las claves redactadas del log).
- **Local-first reforzado:** `AppConfig` rechaza un `llm.host` que no sea localhost/127.0.0.1/::1 si `allow_cloud_llm` es false.
- **Cola LLM en memoria** (`LLMJobQueue`, un worker asyncio, trabajos síncronos en `asyncio.to_thread`): estados pending/running/done/failed/cancelled. No se persiste: lo valioso ya queda en BD/caché, y persistirla añade complejidad sin necesidad todavía.
- **Prompts** en `src/jobhunter/prompts/*.md.j2` con cabecera YAML `---/version: N/---`, Jinja `StrictUndefined`. Un fichero por rol (`<tarea>.system` / `<tarea>.user`).
- **`JobRequirements`** vive en `pipeline/requirements.py`; la Fase 4 lo reutiliza.
- Sin dependencias nuevas.
