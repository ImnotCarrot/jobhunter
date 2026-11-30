# Estado del proyecto

Actualizar al terminar cada fase (qué está hecho, qué falta, problemas conocidos).

- [x] Fase 0 — Esqueleto, config, BD, `doctor` (2026-11-30)
- [ ] Fase 1 — Capa LLM local (Ollama), salida estructurada, embeddings, benchmark
- [ ] Fase 2 — CV maestro (importar PDF → YAML), esquema, facts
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

## Estado real del entorno (doctor, 2026-11-30)
Todo ✓ salvo **modelo de generación sin configurar** (se elegirá en la Fase 1 con `llm bench`). GPU verificada: `qwen3.6:27b` carga 15,7/15,7 GB en VRAM (100 %), `bge-m3` 100 %.

## Problemas conocidos / pendientes
- **Smart App Control** está activo: bloquea ejecutables/DLL sin firma y sin reputación. Consecuencias y mitigaciones en `docs/DECISIONS.md`. `uv run jobhunter …` y `uv run pytest` **no funcionan**: usar `uv run python -m jobhunter …` y `uv run python -m pytest`.
- `llm.generation_model` vacío en `config/app.yaml` hasta la Fase 1.
