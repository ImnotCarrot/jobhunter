# Estado del proyecto

Actualizar al terminar cada fase (qué está hecho, qué falta, problemas conocidos).

- [x] Fase 0 — Esqueleto, config, BD, `doctor` (2026-11-30)
- [x] Fase 1 — Capa LLM local (Ollama), salida estructurada, embeddings, benchmark (2026-11-30)
- [x] Fase 2 — CV maestro (importar PDF → YAML), esquema, facts (2026-11-30)
- [x] Fase 3 — Recolección de ofertas, dedup, filtro junior, programación (2026-11-30; Adzuna pendiente de claves)
- [x] Fase 4 — Análisis y ranking de ofertas (2026-11-30; revisión del ranking dada por completa el 2026-12-02)
- [x] Fase 5 — Adaptación del CV + validador + PDF (2026-12-01)
- [x] Fase 6 — Cover letter (2026-12-01; pendiente tu feedback sobre 3 cartas)
- [x] Fase 7 — Interfaz de escritorio (PySide6) y seguimiento (2026-12-01)
- [x] Fase 8 — (Opcional) más fuentes, alertas por email, notificaciones (2026-12-01): 8.1 alertas IMAP · 8.2 resumen diario · 8.3 fuentes/discover · 8.4 pesos aprendidos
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
- `llm/queue.py`: `LLMJobQueue` (un worker asyncio, estado consultable; la UI de escritorio usa su propio `TaskRunner`, esta cola ya no se usa).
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

## Fase 3 — qué hay
- `sources/`: contrato `JobSource`/`RawJob`/`ScopeResult` (`base.py`), registro, `companies.py` (valida `config/companies.yaml`) y cliente HTTP común (`http.py`): timeouts, reintentos con backoff y `Retry-After`, User-Agent identificable, ritmo por dominio, caché ETag/Last-Modified en `http_cache` y robots.txt para HTML.
- Fuentes verificadas e implementadas: Manual, Greenhouse, Lever, Ashby, Recruitee, Workable, Personio, SmartRecruiters, Remotive, Arbeitnow, RemoteOK (detalle y términos en `docs/JOB_SOURCES.md`).
- `pipeline/`: `normalize` (HTML→texto, ubicación/España, modalidad, fechas, hash), `dedup` (URL canónica, `dedup_key`, similitud difusa), `junior_filter` (reglas ES/EN/DE con motivo), `relevance` (rol + ubicación del perfil, como marca), `collect` (upsert idempotente, duplicados, desaparecidas, `runs`).
- CLI:
  - `jobs fetch [--source X]`, `jobs list [--new] [--since 24h] [--seniority junior,unknown] [--source] [--all] [--inactive] [--duplicates]`, `jobs show <id>`, `jobs add --url/--text/-`, `jobs reclassify`;
  - `runs list`, `sources list`, `sources discover "<empresa>" [--ats] [--slug]`, `config get <clave>`.
- `scripts/schedule.ps1 -Install|-Status|-RunNow|-Remove` + `scripts/fetch-task.ps1` (Programador de tareas, sin procesos residentes).
- Migraciones `0002` y `0003` (ver DECISIONS).
- 289 tests en total (fixtures grabadas de las respuestas reales y saneadas en `tests/fixtures/sources/`; ninguno usa la red).

### Primera ejecución real (2026-11-30, primera pasada de cada fuente)
| Fuente | Traídas | Nuevas | Duplicadas | Junior | Unknown | Mid | Senior |
|---|---|---|---|---|---|---|---|
| Greenhouse (14 empresas) | 3268 | 3171 | 97 | 180 | 519 | 436 | 2036 |
| Lever (3) | 63 | 63 | 0 | 13 | 10 | 9 | 31 |
| Ashby (6) | 512 | 487 | 25 | 25 | 106 | 42 | 314 |
| Remotive | 15 | 14 | 1 | 2 | 5 | 2 | 5 |
| Arbeitnow | 600 | 550 | 3 | 61 | 245 | 39 | 205 |
| RemoteOK | 100 | 97 | 3 | 3 | 17 | 12 | 65 |
| **Total** | **4558** | **4382** | **129** | **284** | **902** | **540** | **2656** |

- La gran mayoría no es para mí: ofertas de otros países o de otros puestos. **Relevantes para mi perfil, activas y sin duplicados: 102** (4 junior, 6 unknown, 9 mid, 83 senior), tras corregir las reglas de relevancia (antes daba 128 por falsos positivos como "Business Developer" o "Remote, United Kingdom"). Ver con `jobs list --seniority junior,unknown`.
- Segunda ejecución inmediata: 0 nuevas y 0 actualizadas en todas las fuentes; Remotive `skipped` por su intervalo de 6 h.
- Fallo forzado (slug inexistente + host caído): Greenhouse `partial` (la otra empresa se procesó con 304/ETag), RemoteOK `failed`; ambos con el error en `runs`.

## Fase 4 — qué hay
- `pipeline/analyze.py`: `JobRequirements` con el LLM local (prompt `extract_requirements` v4: must/nice-to-have, años, idiomas y nivel, modalidad, ubicación, salario, responsabilidades, `ats_keywords` y señal de ruido `noise` = none/generic/spam). Solo ofertas que pasan el filtro duro, ordenadas por una puntuación previa sin LLM, hasta `matching.top_n_for_llm_analysis`. Caché por oferta (`analysis_meta`: modelo + prompt + hash del contenido) y `llm_cache`. Reanudable; un error en una oferta no para el resto.
- `pipeline/match.py`: puntuación 0–100 pura y determinista. Filtros duros (inactiva, duplicada, rol/ubicación/modalidad, `roles_exclude_title`, seniority `senior`, idioma) → componentes skills / embedding / seniority / location / language / salary con texto legible → multiplicadores (oferta genérica/spam, `stack_avoid`). Los componentes sin datos no cuentan. `score_breakdown` en la BD con el desglose completo ("Cubres 3/8 must-have; te falta: …").
- `pipeline/embeddings.py`: CV maestro troceado vs oferta (bge-m3), vectores en `job_embeddings` con hash del texto; los del CV en `llm_cache`.
- `services/ranking.py`: carga perfil + `facts.json` (o los deriva del CV maestro), `rank_jobs` y `rate_job` (para CLI y web).
- CLI: `jobs analyze [--new] [--since] [--limit] [--id] [--force]`, `jobs rank [--top 20] [--no-embed] [--include-disliked]`, `jobs rate <id> like|dislike|clear`; `jobs show` muestra el análisis y el desglose de la puntuación.
- Config nueva en `matching` (ver `config/app.example.yaml`): `hard_exclude_seniority`, `must_have_share`, `training_credit`, `related_credit`, `embedding_floor/ceil`, `noise_*_factor`, `stack_avoid_factor`, `analysis_max_chars`, `embedding_max_chars`. Pesos por defecto revisados (seniority 0.25).
- Migración `0004`. Sin dependencias nuevas.
- 344 tests en total (FakeLLMClient + fixtures; determinismo de la puntuación; CLI de extremo a extremo). Ninguno necesita Ollama.

### Primera ejecución real (2026-11-30)
- 102 ofertas activas, relevantes y sin duplicados → **18 pasan el filtro duro** (84 fuera, casi todas por «senior»/«lead»/«manager» en el título). `jobs analyze`: 18 analizadas en ~1 min con `qwen3.6:35b-a3b`; una segunda ejecución: 0 (todas al día). `jobs rank` dos veces seguidas: mismas puntuaciones, sin recalcular embeddings.
- Top actual: Datadog *Software Engineering Intern* (69) · Stripe *New Grad – Frontend* (67) · Docplanner *Junior Software Engineer* (64) · Fever *Graduate Software Engineer* (63) · después las mid de Alan (58, 52)…
- Ajustes hechos al revisar el top con datos reales: prompt v3→v4 (conceptos fuera de las skills), tecnologías dentro de un requisito ("modern JavaScript"), familia "fundamentos de programación", seniority 0.15→0.25, escala de embeddings 0.40–0.60, ubicación combinando fuente + análisis, bonus de stack preferido solo si la oferta lo pide. Detalle en DECISIONS.

## Fase 5 — qué hay
- `cv/tailored.py`: `TailoredCV` (snapshot `cv.json`). Empresa, cargo, fechas, centro y titulación se copian del maestro por id; cada texto libre guarda su original y su estado (`original | rewritten | translated | fallback`).
- `cv/validate.py` (`CVValidator`, determinista): reglas `tech`, `unknown_term`, `proper_noun`, `number`, `years_claim`, `role_inflation`, `offer_term`, `offer_phrase`, `novel_words`, `entity`, `placeholder`, `length` (+ páginas tras el render). Detalle en DECISIONS.
- `cv/tailor.py`: relevancia determinista (requisitos de la oferta vía `match_skill`) → selección con el LLM **solo por ids** (esquema con `Literal` de los ids reales) → resumen adaptado → `full`: bullets técnicos reformulados → traducción fiel si la oferta va en otro idioma. Cada texto: validación, hasta 2 reintentos con las violaciones como feedback y, si no, vuelta al original. Sin LLM (`--no-llm`) todo por reglas.
- `cv/coverage.py`: qué requisitos tienes (directo, solo formación, parecido, mencionado en el texto) y cuáles **no**; años e idiomas pedidos. `cv/diff.py` → `cv_diff.md`.
- `cv/templates/` (`cv.html.j2`, `cv.css`, Carlito OFL embebida) + `cv/render.py`: Playwright/Chromium, A4, una columna, etiquetas ES/EN; si no cabe: letra 10,3 → 9,5 pt y después recorte por relevancia (anotado en `omitted`).
- `services/cv_tailor.py` + CLI `jobhunter cv tailor <id> [--mode light|full] [--lang es|en] [--no-llm]` → `data/output/{id}/cv.pdf, cv.json, cv_diff.md, report.json` y fila en `documents` (versión, modelo, versión de prompts, informe). Si la validación final falla no se exporta el PDF.
- Prompts nuevos: `cv_select` v1, `cv_summary` v2, `cv_bullets` v2. Config nueva en `output`: `cv_min_font_pt`, `cv_bullet_max_chars`, `cv_summary_max_chars`, `cv_rewrite_temperature`. Sin migraciones ni dependencias nuevas.
- 388 tests en total (44 nuevos: validador adversarial, adaptación con FakeLLM, render con Chromium real, cobertura/diff y CLI de extremo a extremo).

### Primera ejecución real (2026-12-01, `qwen3.6:35b-a3b`)
| Oferta | Modo / idioma | Llamadas LLM | Resultado |
|---|---|---|---|
| #3156 Datadog *Software Engineering Intern* | light / en | 9 | 1 página; resumen adaptado y todo traducido; 0 vueltas al original |
| #212 Fever *Graduate Software Engineer* | full / en | 13 | 1 página; resumen adaptado, bullet de PlayMatch reformulado, resto traducido |
| #3571 Docplanner *Junior Software Engineer* | full / es | 6 | 1 página; resumen adaptado; el intento de añadir «estructuras de datos» a PlayMatch se rechazó y se dejó el original |
- Los tres PDF difieren en resumen, orden de grupos de skills, skills destacadas, orden de bullets e idioma. Tiempo: 25–45 s por CV.
- Lo que el validador cazó en las pruebas reales (y motivó reglas nuevas): «experience in backend infrastructure, data engineering and developer tooling», «Proficient in…», «Skilled in data structures, algorithms and software design», «cloud-native concepts via Docker», «Applied strong programming fundamentals and clean code principles» (en un bullet de logística) y coletillas como «para resolver problemas reales» o «para mejorar el rendimiento del sistema».
- Cobertura honesta, p. ej. Docplanner: «Cubres 0/7 obligatorios. Parcial: TypeScript, React (solo de formación). No lo tienes: Node.js, React Native, AWS, Kubernetes, Terraform».

## Fase 6 — qué hay
- `letter/generate.py`: borrador (`letter_draft`) → autocrítica (`letter_critique`, con el informe del validador) → revisión (`letter_revise`) → validación; hasta 2 reintentos con las violaciones como feedback (y orden de ampliar si se queda corta). Se queda la mejor versión (si la revisión estropea un borrador válido, se mantiene el borrador). Normaliza saludo/párrafos/despedida y quita tu nombre de la despedida.
- Contexto: oferta (análisis + texto), **CV ya adaptado** a esa oferta, `config/voice.md` (solo estilo), nota opcional (`--note`), tono (`--tone`) y lo que la oferta pide y no tienes.
- `letter/validate.py` (determinista): sobre ti — `tech`, `training`, `entry_tech`, `novel_claim`, `education_status`, `years_claim`, `role_inflation`, `offer_term`, `number`, `unknown_term`; sobre la empresa — `proper_noun`, `company_claim` (solo vale la oferta o tu nota); `company_name` y `job_title` exactos; `length` (200–300, ±10 % = aviso), `placeholder`, `cliche` (lista configurable + «Cosas que nunca diría» de voice.md), `projects_mentioned`. Cada violación cita la frase.
- `services/letter.py` + CLI:
  - `jobhunter letter generate <id> [--note "..."] [--lang es|en] [--tone "..."] [--mode light|full]` → `data/output/<id>/letter.md`, `letter.json`, `letter_report.json` y, si pasa, `letter.pdf`, `letter.docx` + fila `documents` (kind=letter, versión, modelo, prompts, informe). Si no hay CV adaptado (o está en otro idioma), lo genera antes.
  - `jobhunter letter export <id>`: revalida tu `letter.md` editado (avisos, no bloquea) y regenera PDF/DOCX.
  - Si la validación falla: sin PDF/DOCX; `letter.md` con las frases marcadas `⟦…⟧` y la lista de problemas en un comentario.
- `letter/render.py` + `letter/templates/`: PDF con la misma fuente (Carlito), colores y cabecera que el CV; DOCX con `zipfile` + OOXML (stdlib) porque Smart App Control bloquea `lxml`, del que depende python-docx (ver DECISIONS).
- Config nueva `letter` (`min_words`, `max_words`, `length_tolerance`, temperaturas, `banned_phrases`, `company_claim_max_novel`, `default_tone`) y `candidate.availability` en el perfil. Prompts: `letter_draft` v3, `letter_critique` v2, `letter_revise` v3. Sin migraciones ni dependencias nuevas.
- Arreglado de paso: la CLI de `cv tailor` no mostraba la regla de cada violación (Rich interpretaba `[tech]` como markup).
- 442 tests en total (54 nuevos: validador adversarial —empresa inventada, nombre erróneo, título alterado, clichés, longitud, placeholders, tecnologías atribuidas al proyecto equivocado, formación presentada como experiencia—, flujo con FakeLLM y CLI de extremo a extremo con Chromium).

### Primera ejecución real (2026-12-01, `qwen3.6:35b-a3b`)
| Oferta | Idioma | Palabras | Resultado |
|---|---|---|---|
| #3571 Docplanner *Junior Software Engineer – Early Career* | en | 208 | pasa; 6 avisos. El CV adaptado estaba en español y se regeneró en inglés (idioma de la oferta) |
| #212 Fever *Graduate Software Engineer* | en | 198 | pasa (198 < 200 dentro de la tolerancia); 4 avisos |
| #3156 Datadog *Software Engineering Intern* | en | 274 | pasa; 14 avisos (el borrador pasaba y la revisión lo estropeaba: se mantuvo el borrador) |
- 3–5 llamadas al LLM por carta, 40–75 s sin caché.
- Lo que el modelo intentó colar y motivó reglas nuevas: TypeScript, React y Docker atribuidos a PlayMatch y «data integrity and conflict resolution» (→ `entry_tech`, `novel_claim`); «my experience with Docker» siendo solo de formación (→ `training` más estricto); «I am finishing my DAM» (→ `education_status`); tu nombre dentro de la despedida; el último párrafo metido en la despedida; el título completo con «(Strong Problem solving & Coding Focus) - 100% Remote within Spain».
- Falsos positivos corregidos con las cartas reales: «engineering values» cuando la oferta dice «What we value» (raíz), «hands-on practice… prepares me to contribute to your teams» (habla de ti, no de la empresa), «internship» de la oferta confundido con tus prácticas, «Hortaliza Digital S.L.».

## Fase 7 — qué hay
- **App de escritorio** `uv run python -m jobhunter.ui` (`.\scripts\run.ps1`): Qt Widgets con estilo `windows11`, hoja `ui/style.qss` sobria (colores de la paleta del sistema, foco visible; en alto contraste de Windows no se aplica) y escalado DPI de Qt (PassThrough). Navegación lateral con Ctrl+1…6, F5 refresca, Ctrl+T abre el panel de tareas.
- **Bandeja** (Ctrl+1): ofertas por puntuación; filtros combinables (fuente, seniority, modalidad, fecha incl. «desde la última sesión», empresa, estado); acciones rápidas I (me interesa), D (descartar), L/K (like/dislike), Intro abre la ficha; contador de nuevas desde la última sesión (`data/ui.ini`).
- **Oferta** (Ctrl+2): descripción, requisitos analizados, desglose de la puntuación (qué cubres / qué te falta), abrir el enlace con el navegador del sistema, notas (guardado diferido), estado, like/dislike y **Generar CV / Generar carta** (light|full, es|en, indicación) y «Marcar como lista» (solo con CV y carta exportados).
- **Documentos** (Ctrl+3): visor PDF nativo (`QPdfView`, cargado desde memoria para no bloquear el fichero en Windows), diff frente al CV maestro, informe de validación con violaciones, edición de resumen/bullets y de la carta con **revalidación en vivo (avisos)**, regenerar con indicación, exportar y abrir carpeta/PDF/DOCX.
- **Candidaturas** (Ctrl+4): tabla ⇄ Kanban (9 estados, arrastrar tarjetas o «Mover a este estado»), versión de CV y carta generadas y **enviadas** con fechas, aviso y resaltado de `applied` sin novedades tras `tracking.stale_applied_days` (10).
- **Fuentes** (Ctrl+5): estado por fuente, ejecuciones con sus errores, **Buscar ahora** (recolectar → analizar → puntuar, en el worker) y alta manual por URL o texto pegado (si la URL no se puede descargar, vuelve a pedir el texto).
- **Ajustes** (Ctrl+6): doctor con re-comprobación, selector del modelo activo (escribe `config/app.yaml` conservando comentarios) y perfil: formulario generado desde `ProfileConfig` + pestaña YAML, ambos validan antes de guardar y dejan `.bak`.
- **Concurrencia**: `ui/worker.py::TaskRunner` (`QThreadPool`, `maxThreadCount=1`): cola secuencial, progreso por señales a la barra de estado y al panel de tareas, cancelación de pendientes.
- **Servicios nuevos/ampliados** (la CLI también los usa): `services/tracking.py` (estados, bandeja, kanban, versiones enviadas), `services/settings.py`, `services/workflow.py` (`search_now`), `services/documents.py`, `services/jobs.add_manual_job` y progreso en `fetch_jobs`, `CVEditor`/`export_manual_cv` (edición manual del CV con nueva versión), `letter_checker`/`read_letter_md`/`save_letter_md`, `cv tailor --note`.
- Migración `0005` (`applications.sent_cv_document_id`, `sent_letter_document_id`). Config nueva `tracking.stale_applied_days`. Prompts `cv_summary` y `cv_bullets` (usuario) v3 con la indicación del candidato.
- 478 tests en total (36 nuevos: seguimiento, ajustes, edición manual, y `pytest-qt` con `QT_QPA_PLATFORM=offscreen`: worker secuencial, bandeja, detalle, flujo oferta → CV → carta → revisión → `ready`, documentos con revalidación en vivo, kanban, fuentes, ajustes, navegación por teclado y alto contraste). Los servicios pesados y el LLM van mockeados.

### Comprobación real (2026-12-01)
- `.\scripts\run.ps1` abre la ventana «JobHunter» (proceso respondiendo) con la BD real: 18 ofertas en la bandeja y los PDF de las tres ofertas de las fases 5–6 cargados en el visor.
- Pendiente de ti (no se puede automatizar): recorrerla con Ollama real (generar un CV y una carta desde la ficha), y probarla al 150 % de escala y con un tema de alto contraste.

## Rediseño de la interfaz (2026-12-03)
- Tema claro Slate/Indigo (`ui/theme.py` + `ui/style.qss`), iconos SVG propios (`ui/assets/icons/`) y widgets base: `Badge`, `Card`, `ScoreBreakdown`, `ChipRow`, `SegmentedControl`, `NavBar`.
- Menú de 220 px con contadores: **Bandeja · Documentos · Candidaturas · Fuentes · Ajustes** (Ctrl+1…5). La ficha de oferta ya no está en el menú: se abre desde Bandeja o Candidaturas y vuelve con «Volver», Esc o Alt+←.
- Bandeja maestro-detalle con vista rápida y «Limpiar filtros»; ficha en dos columnas; Documentos con visor a toda altura, menú «Abrir» e inspector; Candidaturas en Kanban por defecto (arrastre, selector en la tarjeta y clic derecho); Fuentes en dos columnas con ejecución individual (no relee el correo); Ajustes en tarjetas.
- Sin aceleradores `&` ni `QGroupBox`.
- **Comprobado**: suite completa y ruff en verde; capturas de cada vista con la BD real. **Pendiente de ti**: recorrerla con `.\scripts\run.ps1` (arrastre en el Kanban, visor PDF, Ollama real, escala 150 % y alto contraste), que no se puede automatizar.
- Limitaciones: «Pegar oferta nueva» da de alta una oferta; no edita la descripción de una existente (no hay servicio para ello).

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
- **Revisión de las 3 cartas** (criterio de la Fase 6): `data/output/3571|212|3156/letter.md` (+ PDF/DOCX). Dime qué cambiarías para ajustar prompts y reglas. Dudas concretas que he visto:
  - (Resuelto el 2026-12-02: DAM con fin `2026-06` en el maestro y el vehículo propio solo para Murcia.)
  - #212 «My DAM studies included SQL and Git, which I applied in PlayMatch»: en tu CV PlayMatch es Java/Android Studio/Git (SQL no). Se cuela porque la frase habla de formación; es una limitación conocida de `entry_tech`.
  - Muchos avisos `novel_claim` en frases genéricas («I focus on clean code…»): no bloquean, pero conviene leerlos.
- El modelo tiende a quedarse en ~200 palabras y cada revisión acorta la carta al quitar frases con problemas: por eso la tolerancia de ±10 % y la orden de ampliar en los reintentos.
- Las cartas se generan en el idioma de la oferta (inglés en las 3); si quieres una en español: `--lang es` (regenera el CV adaptado en español).
- Ninguna carta lleva `--note`: la nota es lo único que permite a la carta hablar de la empresa más allá de la oferta (nombre del recruiter, por qué te interesa). Úsala cuando la tengas.
- **Revisión de los 3 CV generados** (criterio de la Fase 5): abre `data/output/3156|212|3571/cv.pdf` y `cv_diff.md` y confirma que no hay nada que no sea tuyo.
- Con tu CV actual, `full` cambia poco: el modelo devuelve casi todos los bullets igual (ya están bien redactados) y lo que intenta añadir lo rechaza `novel_words`. Más bullets y proyectos en el maestro = CV más distintos entre ofertas.
- En inglés, el **cargo** ahora se traduce (con validación; si el modelo lo infla, vuelve al del maestro). La titulación y los nombres de empresa/centro se quedan como en el maestro. Los CV ya generados en inglés conservan el cargo en español: regenéralos.
- Las traducciones solo se validan por hechos (tecnologías, cifras, entidades, términos de la oferta); la fidelidad de estilo no se mide. «Pair programming» por «desarrollo en pareja» pasó: revisa el diff.
- Nombres propios nuevos en una traducción solo generan aviso (en inglés los títulos van en mayúsculas); en el mismo idioma son error.
- Pocas ofertas junior relevantes: las empresas de `companies.yaml` son sobre todo scale-ups que contratan perfiles senior. Ampliar `companies.yaml` (y `sources prune` para retirar las que no aportan) es lo que más ayuda.
- **Revisión del ranking** (criterio de la Fase 4): dada por completa el 2026-12-02 (los resultados son buenos; hay pocas muestras para afinar al 100 %). Los pesos se ajustan en `config/app.yaml` → `matching`.
- El LLM aún cuela algún concepto como must-have ("Computer Science", "platform engineering") pese al prompt v4: baja un poco la cobertura de skills en ofertas que piden fundamentos más que stack.
- `min_salary_eur_year` y el componente de salario del ranking se eliminaron (2026-12-02); su peso 0.05 se repartió: skills 0.37 · embedding 0.21 · seniority 0.26 · location 0.11 · language 0.05.
- El feedback (like/dislike) ajusta los pesos: se reentrenan solos antes de puntuar cuando hay valoraciones nuevas (desde el 2026-12-07); también a mano con `jobs weights train` o *Ajustes → Pesos del ranking*.
- Remotive solo devolvió 15 ofertas en `software-dev`: su API gratuita está muy recortada.
- **Smart App Control** está activo: bloquea ejecutables/DLL sin firma y sin reputación. Consecuencias y mitigaciones en `docs/DECISIONS.md`. `uv run jobhunter …` y `uv run pytest` **no funcionan**: usar `uv run python -m jobhunter …` y `uv run python -m pytest`.
- `config/app.example.yaml` mantiene `generation_model: ""` a propósito (el tag hay que verificarlo en cada equipo). En este equipo, `config/app.yaml` = `qwen3.6:35b-a3b`.
- Pendiente de ti: puntuar las muestras de redacción del informe `data/output/bench/bench-20261130-162704.md`.
- Las fixtures de extracción son demasiado fáciles (los 3 modelos sacan 100 %): convendría añadir casos difíciles (ofertas reales anonimizadas) al bench.
- Ollama informa mal el tamaño/VRAM de `gemma4:31b` en `/api/ps` (2,1 GB): el check de GPU de doctor no es fiable con ese modelo.
- La cola de tareas de la UI vive en memoria: al cerrar la ventana con una tarea en marcha se sale sin esperar (la ejecución queda «Interrumpida» al volver a abrir).
- UI: la tarea en marcha no se puede cancelar (una llamada a Ollama no se interrumpe a medias). Los atajos I/D/L/K solo actúan con el foco en la tabla de la bandeja.
- UI: la lista de candidaturas solo muestra ofertas a las que ya has dado un estado; las `new` sin tocar están en la Bandeja.
- Las capturas de pantalla sin fuentes (plataforma offscreen) no sirven para revisar el aspecto: hay que mirar la ventana real.
- CV maestro con un solo proyecto (PlayMatch): cuando tengas proyectos nuevos, añádelos (`cv questions` te lo recordará). Es lo que más puede mejorar los CV generados.
- El modelo local cree estar antes de 2026 y marca como "futuras" fechas que no lo son: no fiarse de sus juicios temporales.

## Fase 8.1 — alertas por IMAP (2026-12-01)
- `mail_alerts` en `config/app.yaml` (desactivado por defecto) + `JOBHUNTER_IMAP_USER/PASSWORD` en `.env`. `sources/mail_alerts.py` (IMAP solo lectura + parseo de LinkedIn/InfoJobs/patrones propios), `services/mail_alerts.py`, `Collector.add_manual_batch`.
- CLI: `.\scripts\jh.ps1 jobs import-mail`. UI: botón «Importar alertas del correo» y «Buscar ahora» (si está activado) en *Fuentes y ejecuciones*.
- 10 tests nuevos con IMAP simulado (solo lectura, idempotencia, sin datos personales en errores/logs). No probado contra un buzón real (hace falta tu contraseña de aplicación); los HTML de ejemplo son sintéticos, así que el parseo real de LinkedIn/InfoJobs puede necesitar ajustes con un correo tuyo.

## Fase 8.2 — resumen diario (2026-12-01)
- `notifications: {daily_digest, time}` en `config/app.yaml` (desactivado por defecto), `services/digest.py`, `ui/notifier.py` (bandeja + `QTimer`), `python -m jobhunter.ui --digest`, `scripts/digest.ps1 -Install|-Now|-Status|-Remove`, `jobs digest`.
- 7 tests (servicio con BD en memoria, regla «toca avisar», bandeja con `showMessage` sustituido). Comprobado el resumen contra la BD real (`jobs digest`); **el aviso visual no se ha visto en tu escritorio** (activa `daily_digest` y ejecuta `.\scripts\digest.ps1 -Now`).

## Fase 8.3 — más fuentes y discover (2026-12-01)
- 4 fuentes nuevas (Get on Board, Jobicy, Working Nomads, We Work Remotely), verificadas y documentadas en `docs/JOB_SOURCES.md`; `sources discover --site`, `sources add`, «Buscar empresa…» y columna «Nota» en *Fuentes y ejecuciones*.
- **Pendiente de ti**: añadir las fuentes nuevas a `enabled_sources` en tu `config/app.yaml`; claves de Adzuna si las quieres (Jooble/InfoJobs descartadas).
- Tests: parsers con fixtures reales, scopes aislados, discover con web simulada y robots, `add_company`, diálogo de resultados.

## Fase 8.4 — pesos aprendidos (2026-12-01)
- `services/learning.py` (regresión logística anclada a los pesos de la config → `data/learned_weights.json`), `matching.use_learned_weights`, CLI `jobs weights show|train|reset`, pestaña *Ajustes → Pesos del ranking* (tabla configuración/aprendido/cambio, entrenar y restablecer en el worker con re-puntuación).
- 10 tests del modelo y del servicio + 1 de la pestaña. Total: 521 tests, ruff limpio.
- **Pendiente de ti**: valorar ofertas (L/K en la Bandeja) hasta llegar a 10; ahora hay 0 valoraciones, así que no se ha podido ver el efecto con datos reales.

## Resumen de la Fase 8: lo que no he podido comprobar
IMAP contra un buzón real (hacen falta tus credenciales de aplicación y un correo de alerta real: el parseo se probó con HTML sintético), el aviso visual de escritorio, y las claves de Adzuna.


## Mantenimiento 2026-12-02
- Tests 100 % en verde y ruff limpio. DAM terminado en `2026-06` en el maestro (la regla `education_status` ya lo trata como error). `candidate.availability` y `voice.md`: disponibilidad de traslado fuera de Murcia; el vehículo propio solo para Murcia.
- `enabled_sources` incluye ya getonbrd, jobicy, workingnomads y weworkremotely; añadida Empathy (ashby). Tras `jobs fetch`: 110 relevantes nuevas, 52 puntuadas (antes 18).
- Quitado `llm/queue.py` (y sus tests). Nuevo `scripts/backup.ps1` (zip de data/, config/ y .env). `entry_tech` ahora avisa (no calla) cuando la frase habla de formación.
- **Adzuna** implementada (`sources/adzuna.py`, claves en `.env`, 4 tests): 413 ofertas nuevas, 217 puntuadas en total. Sus descripciones llegan recortadas, así que el análisis de seniority/requisitos es menos fiable que en los ATS. `jobs analyze` solo procesa `top_n_for_llm_analysis` (50) por ejecución: quedan ~116 sin análisis LLM; repite `jobs analyze` para completarlas.
- **Sin implementar a propósito**: Indeed, InfoJobs (sin credenciales OAuth) y Tecnoempleo (sin API/RSS) no se rastrean: CLAUDE.md lo prohíbe. Vía permitida: alertas por email (`jobs import-mail`) y fuente Manual.
- Pendiente: casos difíciles en el bench de extracción (requieren ofertas reales anonimizadas), cancelar la tarea en curso de la UI (una llamada a Ollama no se interrumpe) y los atajos I/D/L/K, que se dejan solo en la tabla para no dispararse al escribir en los filtros.

## Límite Europa, velocidad, oferta pegada y fuentes vacías (2026-12-02)
- **Solo Europa** (`search.locations.europe_only`, por defecto `true`): nuevo `pipeline/geo.py`. Una oferta que exige estar/residir fuera de Europa deja de ser relevante, tenga o no ubicación en la API: mira la ubicación, el código de país, el título («(USA)») y frases de restricción en la descripción («debes residir en Chile», «must be based in…», «Ubicación: Bogotá»). Si la API ya sitúa la oferta en Europa manda ese dato, y si la misma frase cita también Europa/España no se marca. Get on Board (sobre todo LatAm) sin ubicación ni mención a Europa tampoco pasa. El filtro duro del ranking usa además la ubicación que extrae el LLM. `jobs reclassify` lo aplica a lo ya guardado (bandeja: 498 → 437 relevantes; Get on Board 64 → 5).
- **Velocidad**: el arranque ya no repite fuentes recolectadas hace menos de `collection.startup_min_interval_minutes` (60); el botón «Buscar nuevas ofertas» sigue recolectando todo. `matching.analysis_workers` permite varias llamadas a Ollama a la vez (solo ayuda con `OLLAMA_NUM_PARALLEL>1`; medido ≈ 1,4× con 3). Reparto de una búsqueda real: ~2 min de descargas + ~3,5 min de análisis LLM (50 ofertas × 4 s); el análisis solo pesa mientras haya atrasadas, luego solo las nuevas.
- **Oferta → pestaña «Pegar oferta»**: puesto, empresa, enlace opcional y descripción → «Solo añadir», «+ CV», «+ carta» o «+ ambos» (modo/idioma/indicación de la barra Documentos). Para InfoJobs, Tecnoempleo, Indeed, LinkedIn, que no se recolectan.
- **Fuentes que «no traían nada»**: Recruitee, Workable, Personio y SmartRecruiters no tienen ninguna empresa en `config/companies.yaml`, así que no había qué pedir y la ejecución constaba como «ok, 0». Ahora figuran como «omitida» con el motivo. Eran el único caso de error; el resto con pocas ofertas relevantes (Arbeitnow, RemoteOK, Remotive, WWR) funciona, pero casi todo es de fuera de España o senior.

## Bandeja e icono (2026-12-02)
- Bandeja: casilla «Ocultar publicadas hace más de 14 días» (marcada por defecto) → `InboxFilters.max_age_days`, sobre `posted_at`; las ofertas sin fecha se muestran siempre. Sin test específico todavía.
- Icono propio de la app (maletín índigo dibujado por código en `ui/app.py`) y `AppUserModelID` `JobHunter.Desktop`, para que la barra de tareas no muestre el icono de Python. Comprobar a mano; un acceso anclado puede conservar el icono viejo hasta reanclarlo.
- Búsqueda automática: al abrir la app de escritorio se lanza «Buscar ahora» (recolectar → analizar → puntuar, sin duplicados porque la recolección es idempotente) si `collection.search_on_start` es `true` (por defecto). Botón «Buscar nuevas ofertas» en la Bandeja; no encola otra si ya hay una en curso. No se lanza con `--digest`. `.gitignore` ignora `*.bak`. Test nuevo; 522 tests, ruff limpio.

## Icono del escritorio y sin búsqueda al arrancar (2026-12-03)
- Abrir la app ya no busca ofertas: solo con «Buscar nuevas ofertas» / «Buscar ahora» (o la tarea programada, si la instalas). Eliminadas las claves `collection.search_on_start` y `collection.startup_min_interval_minutes` (sustituye a lo descrito el 2026-12-02).
- `ui/assets/jobhunter.ico` (generado con `ui/icons.py::write_app_ico`, mismo dibujo que la barra de tareas); el acceso directo `JobHunter.lnk` del escritorio apunta a él.

## Icono de la barra de tareas (2026-12-03)
- A veces la ventana salía sin icono: el proceso se identificaba como `JobHunter.Desktop`, pero el acceso directo no llevaba ese AppUserModelID. `.\scripts\shortcut.ps1` crea los accesos del Escritorio y del menú Inicio y se lo graba (`ui/shortcut.py`, ctypes, sin dependencias). 1 test.
- **Pendiente de ti**: abrir la app varias veces y confirmar que el icono sale siempre; si tenías un anclaje a la barra de tareas, desánclalo y vuelve a anclarlo.

## Una sola instancia (2026-12-03)
- Abrir la app con ella ya abierta no crea otra ventana: trae al frente la existente (restaurada si estaba minimizada). 4 tests nuevos y prueba con dos procesos reales (plataforma offscreen).
- **Pendiente de ti**: comprobar en tu escritorio que la ventana salta al frente. Cierra antes la app que tengas abierta: una instancia anterior a este cambio no se detecta.

## Ofertas completas de Adzuna (2026-12-03)
- La API y la web de Adzuna no permiten obtener la oferta completa de forma automática (ver JOB_SOURCES). Nueva captura asistida: «Abrir y completar» en la ficha y `jobs complete <id>`. Tests en `tests/test_complete.py`.
- **Pendiente de ti**: probarlo con una oferta real (no he podido ver la página de Adzuna: si al copiar entra texto sobrante o no reconoce la oferta, pásame un ejemplo para ajustar los cortes).

## Poda de fuentes, empresas ATS y Teamtailor (2026-12-03)
- Desactivadas en `config/app.yaml` (0 ofertas junior relevantes): remotive, remoteok, getonbrd, workingnomads, weworkremotely.
- `companies.yaml`: Paradigma Digital (personio), seQura y Holded (recruitee), Plain Concepts (workable) y, con la fuente nueva `teamtailor`, PcComponentes, Seedtag, Civitatis, Paack y Knowmad Mood. Teamtailor: 196 ofertas, 48 relevantes, 10 junior/unknown.
- Arreglo: `Retry-After: 0` ya no reintenta sin pausa; Workable va a 5 s por petición.
- Workable nos limitó (HTTP 429) durante la prueba: la búsqueda de empresas en Workable quedó incompleta y Plain Concepts aún no se ha recolectado.
- Revisados y no implementados: Workday (funciona, no documentado, limita enseguida) y Factorial (sin feed, descartado). Devoteam (SmartRecruiters) no se añadió.

## InfoJobs, API oficial (2026-12-03)
- `sources/infojobs.py`: listado + detalle solo de las nuevas (máx. 60 por ejecución), mismas consultas que Adzuna. 5 tests con respuestas **sintéticas** hechas a partir de la documentación.
- **Pendiente de ti**: registrar la app, poner `INFOJOBS_CLIENT_ID`/`INFOJOBS_CLIENT_SECRET` en `.env` y leer las condiciones de uso. Después: verificar con una petición real, grabar fixtures, y añadir `infojobs` a `enabled_sources`.

## Jooble y buzón de alertas (2026-12-03)
- Fuente `jooble` implementada y activada (4 tests con respuesta real recortada). Aporta poco para España con la clave actual: pedir a Jooble acceso al mercado español respondiendo a su correo.
- `mail_alerts` activado en `config/app.yaml` (carpeta `INBOX`, buzón dedicado); lectores de Indeed y Tecnoempleo.
- **Pendiente de ti**: poner la contraseña de aplicación en `JOBHUNTER_IMAP_PASSWORD` (`.env`), dirigir las alertas a ese buzón y probar `jobs import-mail`; el parseo con correos reales está sin comprobar.
- Grandes empresas: añadidas Mercadona Tech y Devoteam; fuente nueva `capgemini` (3 tests). Amazon descartada por sus términos; NTT DATA sin implementar. Devoteam publica ~1000 ofertas y las descripciones se completan 60 por recolección.

## Experiencia, fichas legibles y resaltado (2026-12-04)
- Nuevas reglas de experiencia (ver JOB_SOURCES): 2+ años descartada, 1 año Mid, «sin experiencia», «junior», «entry level», «recién titulado», «becario», «prácticas», «intern» o «trainee» Junior, sin mención «Sin especificar»; la descripción manda sobre el título. Sin migración.
- Descripción en la ficha y en la vista rápida: apartados, listas, tipografía única, interlineado 1,6 y resaltado en el color principal de experiencia, titulación y tecnologías (`pipeline/sections.py`, `pipeline/highlight.py`, `ui/description.py`).
- Limitaciones: los apartados se reconocen por encabezados conocidos (ES/EN); sin ellos el texto queda en «Sobre el puesto». Descripciones recortadas (Adzuna) pueden quedar «Sin especificar» aunque la oferta completa pida años.
- **Pendiente de ti**: `jobs reclassify` y `jobs rank` sobre tu BD si no se han ejecutado; revisar la app a la vista.

## Autocompletar solo lo recortado y claves de seguimiento (2026-12-05)
- Adzuna: solo se completa si la descripción llega a 500 caracteres o acaba en «…» (hay recortes que, al limpiar espacios, quedan en 490-499). Si se ve la clave `J-18808-Ljbffr` (entera o cortada) la oferta ya está entera. Jooble sigue siempre como recorte.
- La clave no se recoge ni al recolectar ni al completar; en la captura marca el final de la oferta, aunque apenas añada texto al recorte.
- **Pendiente de ti**: `jobs reclassify` (quita la clave de lo ya guardado) y después `jobs analyze` y `jobs rank`.

## Autocompletar con un clic (2026-12-04)
- Al abrir la ficha de una oferta recortada se completa sola (`ui/autocapture.py`); se quitaron «Autocompletar» y «Abrir y completar». Tests con escritorio simulado.
- **Pendiente de ti**: probarlo con tu navegador (Brave) y una oferta real; los tiempos, el reconocimiento del título de la pestaña, la cubierta de pantalla y la vuelta del foco no se han comprobado fuera de los tests.

## «Preferiblemente» ya no anula los años exigidos (2026-12-05)
- «3-4 años de experiencia como Ingeniero/a de Datos, preferiblemente en…» quedaba «Sin especificar»: cualquier marcador de opcionalidad en la frase anulaba los años. Ahora solo cuenta si califica a la cifra (mismo inciso, inciso propio como «, deseable» o etiqueta «Valorable:»).
- Sobre la BD real (solo lectura) cambian 242 ofertas activas, 2 de ellas relevantes.
- **Pendiente de ti**: `jobs reclassify` y `jobs rank`.

## Jooble sin autocompletar (2026-12-05)
- La app ya no abre ni teclea en fichas de Jooble (robots.txt las prohíbe): escucha el portapapeles mientras copias tú. Tampoco las descarga `jobs add --url`.
- Arreglo: al copiar a mano, un recorte de mitad de texto ya no borra el comienzo de la oferta.
- **Pendiente de ti**: probarlo con una oferta real de Jooble.

## EURES, Workday, Tecnoempleo y poda de fuentes (2026-12-05)
- **EURES** (`eures`, activada): ofertas de los servicios públicos de empleo vía la búsqueda del portal europeo. Primera pasada: 150 traídas, 130 nuevas, 22 relevantes (1 junior: «QA Tester Junior»); segunda: 0 nuevas. Ubicación por provincia (Murcia cuenta como `onsite_cities`). Mucho puesto de soporte/docencia: el filtro de rol lo descarta.
- **Workday** (`workday`, activada): Santander, BBVA, Iberdrola y Amadeus en `companies.yaml`. Lenta a propósito (5 s entre peticiones compartidos por todos los `*.myworkdayjobs.com`, 2 ejecuciones al día) porque corta con 429. Primera pasada: 154 traídas, 152 nuevas, 7 relevantes; BBVA e Iberdrola dieron 429 (la pausa aún era por host). Arreglado y probado después Iberdrola (44 ofertas, 3 en España); **BBVA sigue en 429** (probablemente un bloqueo temporal por las pruebas): lo reintentará la próxima recolección.
- **Barrido de ATS** (~70 consultoras/empresas): añadidas ERNI Spain, Raona, idealista, Lingokids (Teamtailor) y Adyen (Greenhouse); Teamtailor pasa a 292 ofertas (92 nuevas, 13 relevantes). Las grandes consultoras (Accenture, NTT DATA, Indra, Sopra Steria, Inetum…) no usan ningún ATS soportado. Workable quedó sin probar por 429 (detalle en `companies.yaml`).
- **Tecnoempleo** (`tecnoempleo`): implementada con un RSS genérico, **sin verificar y sin activar** (no pude leer el feed desde la sesión).
- **InfoJobs descartada** (no da claves a apps nuevas). **Arbeitnow desactivada**.
- `sources prune [--days N] [--apply]`: con 30 días aún no juzga nada (las empresas se verificaron hace 5); con `--days 5` propone 16 (Cabify, GitLab, N26, Alan, Preply…). No se ha retirado ninguna.
- Bandeja: el filtro «Fuente» solo ofrece las fuentes activadas que funcionan; las nuevas aparecen al activarlas.
- 12 tests nuevos (fixtures reales recortadas de EURES y Workday; RSS sintético de Tecnoempleo).
- **Pendiente de ti**: abrir una oferta de EURES desde la ficha y confirmar que el enlace lleva a la oferta; `jobs analyze` y `jobs rank` para puntuar las nuevas; decidir qué empresas retirar con `sources prune`.

## Alertas por correo, primera prueba real (2026-12-05)
- Contraseña de aplicación en `.env`; conexión IMAP correcta. Al principio 0 ofertas: los correos reales usan enlaces de seguimiento. Ahora se reconocen Indeed, Tecnoempleo y Glassdoor sin abrir ningún enlace (ver DECISIONS). Resultado: 26 ofertas (13 Tecnoempleo, 8 Indeed, 5 Glassdoor), 6 relevantes; una segunda importación no crea nada.
- Las de Indeed y Glassdoor son casi todas de Irlanda e Italia: tus cuentas de esas webs están configuradas para otro país.
- **Pendiente de ti**: poner Indeed y Glassdoor en España y crear alertas nuevas; crear alertas reales de InfoJobs y LinkedIn (las de InfoJobs recibidas eran promocionales) y avisarme cuando lleguen para comprobar su formato.

## Revisión final (2026-12-07)
- **Alertas por correo con datos reales**: 19 correos, 40 ofertas (Indeed 23, Tecnoempleo 17), extracción del 100 % de los enlaces de oferta, segunda importación sin duplicados. **InfoJobs**: solo han llegado correos promocionales; sus enlaces pasan por un redirector cifrado (`link.infobz.infojobs.net/ls/click?upn=…`) que no se puede leer sin abrirlo: cuando llegue una alerta real hay que comprobar si trae la URL de la oferta. Indeed «match» sigue recomendando ofertas de Irlanda/Italia (país del perfil de Indeed).
- **Ofertas del correo completables**: cuentan como recortadas; la ficha ofrece completarlas (reconociendo el puesto) y reimportar no pisa lo completado. **Tecnoempleo** se copia siempre a mano (como Indeed, InfoJobs, LinkedIn, Glassdoor y Jooble).
- **Regla de puesto**: plurales («desarrolladores», «PROGRAMADORES DE APLICACIONES INFORMÁTICAS», «INGENIEROS INFORMÁTICOS» de EURES) y variantes de desarrollo de software; fuera CNC/PLC/autómatas y, a propósito, los puestos de datos. `jobs reclassify`: 24 ofertas cambian de relevancia.
- **Botón «Analizar pendientes»** (Bandeja y Fuentes) y `jobs pending`: correo → análisis de todas las ofertas sin analizar → pesos reentrenados si hay valoraciones nuevas → puntuación. `jobs search` = «Buscar ahora» por CLI; la tarea programada lo usa en vez de `jobs fetch`.
- **Limpieza automática**: ejecuciones colgadas (>3 h sin estado) pasan a «fallida/Interrumpida»; las ofertas de fuentes desactivadas quedan inactivas.
- Primera ejecución real de `jobs pending`: 123 ofertas analizadas, 369 puntuadas, pesos reentrenados con 39 valoraciones (acierto 74 %); 0 ejecuciones colgadas y 0 ofertas activas de fuentes desactivadas.
- Los tests ya no escriben en `data/logs/jobhunter.log`. Copias antiguas de la BD (~460 MB) enviadas a la Papelera.
- **Pendiente de ti**: instalar la tarea programada (`.\scripts\schedule.ps1 -Install`; la sesión no tenía permiso); probar en la app «Analizar pendientes» y completar una oferta del correo (Indeed/Tecnoempleo: abrir con el enlace de la cabecera, Ctrl+A, Ctrl+C); avisar cuando llegue una alerta real de InfoJobs.

## Traslado a DevProjects (2026-12-07)
- El repositorio vive ahora en `%USERPROFILE%\DevProjects\JobHunter` (antes `%USERPROFILE%\Project JobHunter\jobhunter`). El código no tenía rutas absolutas; `.venv` se recreó con `uv sync` y los accesos directos con `.\scripts\shortcut.ps1`.
- Las copias de `scripts/backup.ps1` se guardan en `backups/` dentro del proyecto (ignorada por git) en vez de en la carpeta padre.

## Workday ya no se queda colgado (2026-12-07)
- Con Workday respondiendo 429, cada petición se reintentaba 3 veces (≈20 s con la pausa de 5 s) y aun así se lanzaban las 9 búsquedas y los 15 detalles de cada una de las 4 empresas, casi todos de ofertas de EE. UU./India: de media hora a horas con la ejecución «en curso».
- Ahora un 429 no se reintenta y corta Workday en esa ejecución (lo ya traído se guarda; las demás empresas constan con el error y se reintentan en la próxima). Solo se piden detalles de ofertas en España, remotas o con ubicación ambigua («2 Locations»). El cliente HTTP admite `retry_statuses` por petición. 3 tests nuevos.

## Publicación como portafolio (2026-12-10)
- `README.md` con capturas (`docs/img/`, datos de demostración), arquitectura, el validador anti-invención, stack, instalación y método de trabajo; `LICENSE` (MIT); CI en Windows (`.github/workflows/ci.yml`), Dependabot y plantilla de PR. `LEEME.md` pasa a `prompts/README.md`.
- Examen ATS del CV: las plantillas ya no usan ligaduras (rompían «fi» en pdfminer/pypdf) y los enlaces del CV son clicables. 2 tests nuevos.
- `test_cli_bench_unknown_model` ya no depende de `config/app.yaml` (fallaba en un clon limpio). Suite completa en verde en un clon sin `data/` ni configuración.
- Sin nombres de mis proyectos en el código (texto de ayuda de la indicación).
