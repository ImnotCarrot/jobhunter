# Estado del proyecto

Actualizar al terminar cada fase (qué está hecho, qué falta, problemas conocidos).

- [x] Fase 0 — Esqueleto, config, BD, `doctor` (2026-11-30)
- [x] Fase 1 — Capa LLM local (Ollama), salida estructurada, embeddings, benchmark (2026-11-30)
- [x] Fase 2 — CV maestro (importar PDF → YAML), esquema, facts (2026-11-30)
- [ ] Fase 3 — Recolección de ofertas, dedup, filtro junior, programación
- [ ] Fase 4 — Análisis y ranking de ofertas
- [ ] Fase 5 — Adaptación del CV + validador + PDF
- [ ] Fase 6 — Cover letter
- [ ] Fase 7 — Interfaz web y seguimiento
- [ ] Fase 8 — (Opcional) más fuentes, alertas por email, notificaciones
- [ ] Fase 9 — (Opcional) autocandidatura asistida

## Fase 0 — qué hay
- Proyecto uv (Python 3.12, layout `src/jobhunter`), ruff y pytest configurados.
- `config.py`: carga y valida `config/app.yaml` y `config/profile.yaml` (Pydantic, campos desconocidos = error, mensajes en español con la acción a seguir; los errores del perfil no muestran valores). Rutas y `.env` (`JOBHUNTER_HOME`, `JOBHUNTER_DB_URL`, `JOBHUNTER_LOG_LEVEL`).
- `log.py`: structlog → consola + `data/logs/jobhunter.log` (JSON), con redacción de claves sensibles y enmascarado de emails/teléfonos.
- `db/`: modelos de las 6 tablas de ARCHITECTURE.md + migración Alembic `0001`. `jobhunter db upgrade`.
- `jobhunter doctor`: Python, app.yaml, profile.yaml, LLM solo local, BD/migración, Ollama, modelo de generación, modelo de embeddings, GPU (llamada mínima + `/api/ps`) y Playwright/Chromium.
- `scripts/setup.ps1`, `scripts/run.ps1` (placeholder hasta la Fase 7), `scripts/jh.ps1` (atajo de la CLI).
- 31 tests (config, logging, BD en memoria, migración = modelos, doctor con Ollama mockeado).

## Fase 1 — qué hay
- `llm/client.py` (`OllamaLLMClient`):
  - `generate_structured` usa `format` con el JSON Schema (todas las propiedades required), valida con Pydantic y hace hasta 2 reintentos con el error como feedback.
  - `generate_text` y `embed` (por lotes).
  - Timeouts, errores claros (Ollama caído, modelo no descargado, timeout) y métricas por llamada en el log sin contenido.
- `llm/cache.py`: caché en `llm_cache` (hash de modelo+mensajes+esquema+opciones+think).
- `llm/base.py`: Protocol `LLMClient` + `CallMetrics`. `llm/fake.py`: `FakeLLMClient`. `llm/factory.py`: `get_llm_client()`.
- `llm/queue.py`: `LLMJobQueue` (un worker asyncio, estado consultable; para la web).
- `prompts/`: plantillas `.md.j2` con cabecera `version:`, `render_prompt()` → (texto, versión). Plantillas: `extract_requirements` (v2), `fit_summary` (v1).
- `pipeline/requirements.py`: esquema `JobRequirements` + `extract_requirements()`.
- CLI: `jobhunter llm models` y `jobhunter llm bench [--models a,b] [--runs N] [--no-writing]` → `data/output/bench/bench-*.md|json`.
- Fixtures: 10 ofertas sintéticas etiquetadas (`tests/fixtures/jobs/`) y CV ficticio (`tests/fixtures/master_cv.example.yaml`).
- Config nueva en `llm`: `timeout_s`, `connect_timeout_s`, `max_retries`, `embed_batch_size` y `think` (por tarea). Un host no local se rechaza sin `allow_cloud_llm`.
- 83 tests; ninguno necesita Ollama (stub de `ollama.Client` + `FakeLLMClient`).

## Fase 2 — qué hay
- `cv/schema.py`: esquema `MasterCV` (ids estables y únicos, fechas `YYYY[-MM[-DD]]`/`present`, periodos discontinuos, `basics.extras`, tecnologías normalizadas, skills con `level: formación`). Errores con ruta y sin valores.
- `cv/aliases.py` + `cv/tech_aliases.yaml` (~110 tecnologías); ampliable con `config/tech_aliases.yaml`.
- `jobhunter cv import [PDF] [--force]`: texto + PNG por página (`data/output/cv_pages/`) → LLM local con salida estructurada → ids estables + comprobación de anclaje contra el PDF → `data/master_cv.yaml` con `# REVISAR` (ruamel).
- `jobhunter cv validate`: errores de esquema (exit 1) y avisos de huecos.
- `jobhunter cv facts` → `data/facts.json` (tecnologías con alias y evidencia, empresas, centros, títulos, proyectos, fechas, cifras con origen, idiomas, certificaciones, ids).
- `jobhunter cv questions` + helpers `add_bullet` / `add_project` / `add_entry` / `remove_review_mark` (conservan comentarios y validan antes de escribir).
- Dependencia nueva: `ruamel.yaml` (ver DECISIONS).
- 140 tests en total (CV de ejemplo ficticio y PDF ficticio generado al vuelo; ninguno necesita Ollama).

## Estado real del CV maestro (2026-11-30)
- Importado de mi PDF con `qwen3.6:35b-a3b` y revisado conmigo: verificación cruzada PDF↔YAML, sin nada inventado.
- Correcciones: periodos de un empleo anterior, carné en `extras`, limpieza de skills y falsas alarmas de fechas.
- Entrevista: 4 bullets nuevos de la FCT (Python, traducción de variables, optimización de archivos, logs/chat, Windsurf/FileZilla), proyecto PlayMatch (Java, Android Studio, Git), nota media del DAM y 6 skills marcadas como `formación`.
- `cv validate`: esquema válido, 0 `# REVISAR`, 2 avisos aceptados (bullet del chat colaborativo sin tecnologías; VS Code sin respaldo).
- `data/facts.json` generado: 18 tecnologías (6 solo de formación), 2 empresas, 1 centro, 1 cifra.
- Todo en `data/` (ignorado por git).

## Estado real del entorno (doctor, 2026-11-30, tras la Fase 1)
Todo ✓. Modelo de generación `qwen3.6:35b-a3b` (elegido con el bench, ver DECISIONS): 20,4/20,4 GB en VRAM (100 %), ~106 tok/s, ~3,4 s por extracción. Embeddings `bge-m3` (1024 dim).

## Estado real del entorno (doctor, 2026-11-30, Fase 0)
Todo ✓ salvo **modelo de generación sin configurar** (se elegirá en la Fase 1 con `llm bench`). GPU verificada: `qwen3.6:27b` carga 15,7/15,7 GB en VRAM (100 %), `bge-m3` 100 %.

## Problemas conocidos / pendientes
- **Smart App Control** está activo: bloquea ejecutables/DLL sin firma y sin reputación. Consecuencias y mitigaciones en `docs/DECISIONS.md`. `uv run jobhunter …` y `uv run pytest` **no funcionan**: usar `uv run python -m jobhunter …` y `uv run python -m pytest`.
- `config/app.example.yaml` mantiene `generation_model: ""` a propósito (el tag hay que verificarlo en cada equipo). En este equipo, `config/app.yaml` = `qwen3.6:35b-a3b`.
- Pendiente de ti: puntuar las muestras de redacción del informe `data/output/bench/bench-20261130-162704.md`.
- Las fixtures de extracción son demasiado fáciles (los 3 modelos sacan 100 %): añadir casos difíciles antes de la Fase 4.
- Ollama informa mal el tamaño/VRAM de `gemma4:31b` en `/api/ps` (2,1 GB): el check de GPU de doctor no es fiable con ese modelo.
- `LLMJobQueue` vive en memoria (los trabajos pendientes se pierden al reiniciar).
- CV maestro con un solo proyecto (PlayMatch): cuando tengas proyectos nuevos, añádelos (`cv questions` te lo recordará). Es lo que más puede mejorar los CV generados.
- El modelo local cree estar antes de 2026 y marca como "futuras" fechas que no lo son: no fiarse de sus juicios temporales.
