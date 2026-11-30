# Arquitectura

## Estructura de carpetas
```
jobhunter/
├── CLAUDE.md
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
│   ├── cli.py               # Typer
│   ├── config.py
│   ├── db/                  # modelos, sesión, repositorios
│   ├── llm/                 # cliente Ollama, structured output, embeddings, caché
│   ├── prompts/             # plantillas .md.j2 versionadas
│   ├── sources/             # un módulo por fuente + base.py
│   ├── pipeline/            # normalize, dedup, junior_filter, analyze, match
│   ├── cv/                  # import, schema, facts, tailor, validate, render, templates/
│   ├── letter/              # generate, validate, render
│   ├── tracking/            # estados de candidatura
│   └── web/                 # FastAPI, routers, templates, static
├── scripts/                 # run.ps1, schedule.ps1, setup.ps1
├── tests/ (con fixtures/)
└── docs/
```

## Modelo de datos (SQLite)
- `jobs`: id, source, external_id, url, canonical_url, title, company, location, remote_type, description_text, description_html, posted_at, first_seen_at, last_seen_at, is_active, content_hash, dedup_key, seniority (enum), seniority_reason, is_relevant, relevance_reason, missing_runs, scope, duplicate_of_id, source_meta (JSON), requirements (JSON), analysis_meta (JSON: modelo, versión de prompt, hash del contenido analizado), analyzed_at, score, score_breakdown (JSON), scored_at, user_feedback (like/dislike/null), feedback_at
- `job_embeddings`: job_id, model, vector (BLOB float32), text_hash, created_at
- `applications`: id, job_id, state (`new, interesting, preparing, ready, applied, interview, offer, rejected, discarded`), notes, applied_at, updated_at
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
- **Una sola cola de trabajos LLM** (un worker): la GPU es un recurso único.
- Todo paso del pipeline es idempotente y reanudable.
- Cada documento generado guarda modelo, versión de prompt e informe de validación (trazabilidad).
- La web solo escucha en `127.0.0.1`.
- La CLI y la web usan los mismos servicios (la lógica no vive en los routers).
