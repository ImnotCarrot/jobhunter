# Arquitectura

## Estructura de carpetas
```
jobhunter/
├── pyproject.toml
├── alembic/
├── config/                  # editable por mí (los *.example.* van en git)
│   ├── app.yaml             # LLM, fuentes activas, horarios
│   ├── profile.yaml         # mis datos y preferencias de búsqueda
│   ├── companies.yaml       # empresas con ATS público (slugs)
│   └── voice.md             # mi estilo de escritura para las cartas
├── data/                    # NO va a git
│   ├── input/cv.pdf         # mi CV original
│   ├── master_cv.yaml       # CV maestro estructurado (fuente de verdad)
│   ├── facts.json           # entidades permitidas, derivado del CV maestro
│   ├── jobhunter.db
│   └── output/{job_id}/     # cv.pdf, cv.json, cv_diff.md, letter.md, letter.pdf, report.json
├── src/jobhunter/
│   ├── cli/                 # Typer: un módulo por grupo de órdenes (jobs, cv, letter…)
│   ├── config.py
│   ├── db/                  # modelos, sesión, repositorios
│   ├── llm/                 # cliente Ollama, structured output, embeddings, caché
│   ├── prompts/             # plantillas .md.j2 versionadas
│   ├── sources/             # un módulo por fuente + base.py
│   ├── pipeline/            # normalize, dedup, junior_filter, analyze, match
│   ├── cv/                  # import, schema, facts, tailor, validate, render, templates/
│   ├── letter/              # generate, validate, render
│   ├── services/            # lógica compartida por CLI y UI (jobs, ranking, cv_tailor, letter,
│   │                        #   tracking, settings, workflow, documents, mail_alerts, digest, companies, learning)
│   └── ui/                  # PySide6: app, main_window, worker, backend, views/, widgets/, style.qss
├── scripts/                 # run.ps1, schedule.ps1, setup.ps1
├── tests/ (con fixtures/)
└── docs/
```

## Modelo de datos (SQLite)
- `jobs`: id, source, external_id, url, canonical_url, title, company, location, remote_type, description_text, description_html, posted_at, first_seen_at, last_seen_at, is_active, content_hash, dedup_key, seniority (enum), seniority_reason, is_relevant, relevance_reason, missing_runs, scope, duplicate_of_id, source_meta (JSON), requirements (JSON), analysis_meta (JSON: modelo, versión de prompt, hash del contenido analizado), analyzed_at, score, score_breakdown (JSON), scored_at, user_feedback (like/dislike/null), feedback_at
- `job_embeddings`: job_id, model, vector (BLOB float32), text_hash, created_at
- `applications`: id, job_id, state (`new, interesting, preparing, ready, applied, interview, offer, rejected, discarded`), notes, applied_at, updated_at, sent_cv_document_id, sent_letter_document_id (versiones congeladas al pasar a `applied`)
- `documents`: id, job_id, kind (`cv|letter`), version, path_pdf, snapshot (JSON), model, prompt_version, validator_report (JSON), created_at
- `runs`: id, source, started_at, finished_at, fetched, new, updated, status (ok/partial/failed/skipped), stats (JSON), errors (JSON)
- `http_cache`: url, etag, last_modified, body (zlib), content_type, fetched_at
- `llm_cache`: key (hash de modelo+prompt+schema), response, created_at

## Flujo
```
fuentes → normalize → dedup → junior_filter → [analyze (LLM)] → match (reglas + embeddings) → ranking
                                                          ↓ (yo elijo una oferta)
                              cv.tailor → validate → render PDF      letter.generate → validate → render
                                                          ↓
                                                    tracking (estados)
```
Principio de coste: lo barato primero (reglas, embeddings), el LLM solo para analizar las ofertas que pasan el filtro y para redactar documentos que yo pido.

Ranking (Fase 4): `pipeline/match.py` es puro (filtros duros → componentes 0..1 con texto → media ponderada de los disponibles → multiplicadores); `pipeline/analyze.py` y `services/ranking.py` hacen la E/S (BD, LLM, embeddings).

## Principios de diseño
- **Una sola cola de trabajos LLM** (un worker): la GPU es un recurso único. En la UI es `ui/worker.py::TaskRunner` (`QThreadPool`, `maxThreadCount=1`). (La antigua cola asyncio `llm/queue.py` se eliminó el 2026-12-02.)
- Todo paso del pipeline es idempotente y reanudable.
- Cada documento generado guarda modelo, versión de prompt e informe de validación (trazabilidad).
- La app de escritorio no abre puertos ni servidores locales.
- La CLI y la UI usan los mismos servicios (`services/`). Las vistas Qt solo hablan con `ui/backend.py`, una fachada que delega en los servicios; sin SQL ni llamadas al LLM en `ui/`.
- Todo lo lento (LLM, red, Chromium) se encola en el worker; el hilo de la interfaz solo pinta y recibe señales (`progress`, `finished`, `failed`).
