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

## 2026-11-30 · Fase 2 (CV maestro)

### Dependencia: `ruamel.yaml` (0.19.1)
`data/master_cv.yaml` es un fichero que edito a mano y que la app también modifica (import, entrevista). PyYAML pierde los comentarios al reescribir, y aquí hacen falta: las marcas `# REVISAR` y mis propias notas. ruamel en modo round-trip las conserva. La versión 0.19 es Python puro (no instala `ruamel.yaml.clib`), así que no le afecta Smart App Control; comprobado. PyYAML se queda para la lectura simple (config, fixtures, validación).

### Diseño
- **Esquema** (`cv/schema.py`):
  - Pydantic estricto; ids `^[a-z0-9_]+$` únicos en todo el CV.
  - Fechas `YYYY[-MM[-DD]]` o `present`; se comprueba que fin ≥ inicio.
  - Las fechas futuras solo generan aviso (una titulación en curso puede tener fin previsto).
  - Los errores dan la ruta del campo, nunca el valor.
  - Añadidos respecto a CV_TAILORING.md, tras revisar mi CV real:
    - `experience[].periods` para puestos con periodos discontinuos (start/end = primero/último, sin solapes);
    - `basics.extras` para datos de cabecera sin campo propio (carné de conducir…);
    - `start`/`end` opcionales en proyectos.
- **Alias de tecnologías** (`cv/tech_aliases.yaml`, ~110 canónicas): ampliable con `config/tech_aliases.yaml`. La comparación ignora mayúsculas, espacios y `. - _ /`, pero no `+ #` (C ≠ C++ ≠ C#). Solo son alias las equivalencias reales: Docker Compose ≠ Docker, Ubuntu ≠ Linux, JPA ≠ Hibernate.
- **Import** (`cv import`):
  - Una llamada con salida estructurada (`ImportedCV`, sin ids) y prompt de "transcriptor, no redactor".
  - Después, un post-proceso determinista: ids estables a partir del contenido (`exp_<empresa>`, `<padre>_bN`…), normalización de tecnologías y **comprobación de anclaje**: cada texto, fecha y tecnología debe aparecer en el texto del PDF; si no, `# REVISAR`, diga lo que diga el LLM.
  - Las dudas que declara el propio LLM también se convierten en `# REVISAR`.
  - No sobrescribe sin `--force`, y con `--force` hace antes una copia `.bak`.
- **Resultado real con mi CV** (`qwen3.6:35b-a3b`):
  - Transcripción fiel; la comprobación de anclaje no encontró nada inventado.
  - Las 8 marcas del LLM eran falsas alarmas: fechas de 2026 tomadas como "futuras" porque el modelo cree estar antes de 2026.
  - Errores de estructura, corregidos a mano: partió un puesto con dos periodos en dos experiencias, perdió el carné de conducir y metió aclaraciones y competencias blandas como nombres de skills.
- **validate**: los errores (esquema) dan exit 1; los huecos son avisos. Se avisa de:
  - bullets sin tecnologías y bullets cortos;
  - proyectos vacíos;
  - fechas que faltan o son futuras;
  - placeholders y textos duplicados;
  - skills sin respaldo en ningún bullet o proyecto, y al revés;
  - `# REVISAR` pendientes.

  Las experiencias no técnicas (ningún bullet con tecnologías) se conservan, pero no se les piden tecnologías.
- **facts.json** (`cv facts`): determinista. Contiene:
  - tecnologías con sus alias y su evidencia (ids donde se usan);
  - empresas, puestos, centros, titulaciones y proyectos;
  - fechas (con periodos);
  - cifras con su id de origen;
  - idiomas, certificaciones y todos los ids;
  - el `source_sha256` del YAML.

  No se genera si hay errores de esquema.
- **Skills con `level: formación`**: conocidas por los estudios pero sin uso en un proyecto o experiencia concreto. Siguen en el CV maestro (están en mi CV), no se les exige respaldo y salen en facts con `training_only: true`. La adaptación (Fase 5) no debe presentarlas como experiencia práctica.
- **Entrevista**: `cv questions` genera preguntas deterministas a partir de los huecos. Las respuestas se guardan con `add_bullet` / `add_project` / `add_entry`, que conservan los comentarios, crean ids únicos y validan antes de escribir. Nunca se añaden cifras que yo no haya confirmado.

### Aspecto visual del CV original (base de la plantilla de la Fase 5)
Medido con PyMuPDF (`get_text("dict")`, `get_drawings()`) y revisado sobre la imagen rasterizada.
- **Formato:** A4, 1 página, una sola columna, sin imágenes, iconos, tablas ni foto. Texto seleccionable, lo que ya favorece el ATS. El contenido ocupa ~72 % de la altura.
- **Márgenes:** izquierdo ~17 mm, derecho ~20 mm, superior ~17 mm. Ancho útil ~176 mm.
- **Tipografía:** **Carlito** (métrica compatible con Calibri, libre: SIL OFL) en Regular, Bold e Italic. Las viñetas son "•" en Helvetica 11 pt, con sangría del texto de ~6 mm.
- **Jerarquía:**

| Elemento | Estilo |
|---|---|
| Nombre | 23 pt Bold, MAYÚSCULAS, #1b2a3a (azul pizarra muy oscuro) |
| Titular (puesto · titulación) | 10,5 pt Regular, #5f6b76 (gris azulado) |
| Línea de contacto | 10,3 pt Regular #111111, separadores "\|" en #b5bcc3 |
| Separador bajo la cabecera | línea de 1 pt, #1b2a3a, a todo el ancho |
| Títulos de sección | 10,5 pt Bold, MAYÚSCULAS, #1b2a3a, con una línea fina debajo (0,6 pt, #b5bcc3) |
| Puesto / titulación | 10,3–10,5 pt Bold #111111; empresa/centro tras "\|" en gris #5f6b76 |
| Fechas | 9,5 pt Italic, #5f6b76, en línea propia bajo el puesto |
| Cuerpo y viñetas | 10,3 pt Regular, #111111, interlineado ~1,3 |

- **Orden de secciones:** Perfil profesional → Competencias técnicas (lista "Categoría: items") → Experiencia laboral → Formación académica → Idiomas.
- **Paleta:** 4 colores, sin color de acento. Sobria y profesional.
- **Para la plantilla HTML/CSS (Fase 5):**
  - Reproducir la jerarquía con Carlito embebida (`@font-face`, OFL) y `font-family: Carlito, Calibri, sans-serif`.
  - Variables CSS para los 4 colores y márgenes de 17/20/17 mm.
  - Títulos de sección como `<h2>` reales y viñetas como `<ul>` (mejor parseo ATS que caracteres "•" sueltos).
  - Fechas en texto plano, no en columnas flotantes.
  - Una sola columna.
  - Hay ~28 % de página libre: margen para incorporar una sección **Proyectos** (que el CV actual no tiene) sin pasar de 1 página.
  - Etiquetas de sección traducibles (ES/EN).

## 2026-11-30 · Fase 3 (recolección de ofertas)

### Fuentes
- **Verificación real de cada fuente** antes de programarla (tabla en `docs/JOB_SOURCES.md`). Implementadas: Manual, Greenhouse, Lever, Ashby, Recruitee, Workable, Personio, SmartRecruiters, Remotive, Arbeitnow y RemoteOK.
- **Adzuna pendiente de claves**: no se programa sin ver una respuesta real.
- **Jooble e InfoJobs descartadas por ahora**: requieren clave/registro de app (403/401) y no aportan lo bastante para justificarlo en esta fase.
- **Remotive con intervalo mínimo de 6 h** (`collection.min_interval_minutes`): su aviso legal pide máx. ~4 peticiones/día. Si no ha pasado el intervalo, la fuente queda `skipped` en `runs`.
- **Arbeitnow**: máx. 2 páginas y 2 s entre peticiones (límite de 50/ventana). Su pie promocional aleatorio ("Find more … Jobs in Germany") se elimina antes de calcular el hash; sin eso, cada ejecución marcaba ~50 ofertas como modificadas.
- **SmartRecruiters**: el detalle (descripción) solo se pide para ofertas nuevas, con un tope de 60 por ejecución; si el listado se recorta (> 1000), ese scope no cuenta ausencias.
- **Manual**: JSON-LD `JobPosting` primero (lo publican muchas webs de empleo), si no, `<main>/<article>`. LinkedIn, Indeed, Glassdoor e InfoJobs nunca se descargan (se pide el texto); robots.txt manda en el resto.

### Cliente HTTP (`sources/http.py`)
- httpx síncrono: las fuentes se recorren en serie y el cuello de botella es el ritmo por dominio, no la concurrencia.
- Reintentos solo en errores de red, 429 y 5xx, con backoff exponencial + jitter; `Retry-After` se respeta (tope 120 s). Los 4xx no se reintentan.
- **Caché condicional con el cuerpo** (tabla `http_cache`, zlib). Con un 304 se reutiliza el cuerpo guardado, así el pipeline sigue viendo el listado completo y no marca ofertas como desaparecidas. Greenhouse, Lever y Ashby envían ETag; Remotive y Arbeitnow, Last-Modified.
- Los parámetros secretos (`app_key`, `token`…) se quitan de la clave de caché, de los logs y de los mensajes de error.
- robots.txt (stdlib `urllib.robotparser`) solo para páginas HTML (fuente Manual). Si no se puede leer robots.txt (error de red), no se descarga.

### Pipeline
- **Idempotencia**: upsert por `(source, external_id)`. `content_hash` (título+empresa+ubicación+texto) decide "actualizada". La segunda ejecución real dio 0 nuevas y 0 actualizadas.
- **Duplicados**: se guardan igualmente (para seguir cada fuente) con `duplicate_of_id`, y se ocultan en listados y contadores de "nuevas". Orden: misma `canonical_url` → mismo `dedup_key` → similitud difusa (`rapidfuzz`: misma empresa normalizada, título ≥ 90 con `token_set_ratio`, texto ≥ 85 con `ratio` sobre 2000 caracteres). Un mismo ATS a veces publica la misma oferta dos veces (97 casos en Greenhouse): también cuentan como duplicadas. Si se inactiva la original, sus duplicadas activas dejan de estar ocultas.
- **Desaparecidas**: ATS y Remotive (listado completo) → `missing_runs` por empresa; a las 3 → `is_active=false`. Un scope fallido o recortado no cuenta. Agregadores paginados → por antigüedad (`stale_after_days`).
- **Seniority sin LLM en esta fase**: reglas deterministas con motivo citado. Lo ambiguo queda `unknown` y se muestra; el LLM entra en la Fase 4 solo para esos casos.
- **Relevancia como marca, no como filtro** : se guarda todo y se marca `is_relevant` + motivo (rol de desarrollo + ubicación). Además de `roles_include` se usa un vocabulario de puestos de desarrollo (frontend, QA, DevOps, data engineer…) y una lista de títulos que no lo son aunque contengan "developer" (business developer, account executive…). Remoto válido: España, Europa/EMEA/EU, "anywhere" sin país, o sin país; no lo es "Remote, United Kingdom" ni "anywhere in France".
- **Reclasificación**: cada fetch reclasifica también las ofertas sin cambios (barato), y `jobs reclassify` lo hace sin red tras cambiar el perfil. Para eso la migración `0003` añade `jobs.source_meta` (pista de seniority del ATS, país, tags, salario).
- **Modelo de datos** (migraciones `0002`, `0003`): `jobs` + `seniority_reason`, `is_relevant`, `relevance_reason`, `missing_runs`, `scope`, `duplicate_of_id`, `source_meta`; `runs` + `status`, `stats`; tabla `http_cache`.

### Programación
- `collection.schedule` (texto libre) pasa a `collection.schedule_hours` (entero): se puede leer desde PowerShell con `jobhunter config get collection.schedule_hours` sin parsear YAML.
- `scripts/schedule.ps1 -Install/-Status/-RunNow/-Remove` crea la tarea `JobHunter\FetchJobs` con `schtasks` (mi usuario, solo con sesión iniciada). Ejecuta `scripts/fetch-task.ps1`, que corre `jobs fetch`, escribe en `data/logs/schedule.log` y termina: sin procesos residentes.
- Los `.ps1` con caracteres no ASCII se guardan en UTF-8 **con BOM** (Windows PowerShell 5.1 los lee como ANSI si no).

### Dependencias
Ninguna nueva: httpx, rapidfuzz y respx ya estaban; HTML→texto con `html.parser`, robots con `urllib.robotparser` y XML con `xml.etree` (stdlib).

## 2026-11-30 · Fase 4 (análisis y ranking)

### Análisis con LLM (`pipeline/analyze.py`)
- **Solo lo que pasa el filtro duro**, ordenado por una puntuación previa **sin LLM** (la misma función de scoring con `req=None`: tecnologías detectadas en el texto, años por regex, idioma por palabras frecuentes) y hasta `matching.top_n_for_llm_analysis`. `--id` permite analizar cualquier oferta a mano.
- **Dos niveles de caché**: `jobs.analysis_meta` (modelo + versión del prompt + `content_hash`) evita volver a enviar una oferta sin cambios; `llm_cache` devuelve la misma respuesta para la misma petición exacta. Cambiar el prompt o el modelo invalida el análisis solo (se probó: el prompt v3→v4 reanalizó las 18).
- Cada oferta se guarda al terminar (reanudable). Un error de validación o un timeout se registra y se sigue; Ollama caído / modelo inexistente aborta.
- `JobRequirements` amplía el esquema: `ats_keywords` (≤ 15) y `noise` (`none|generic|spam`) + `noise_reason`. Prompt `extract_requirements` **v4**: las listas de skills solo admiten tecnologías concretas, una por elemento; los conceptos ("programming", "platform engineering", "Computer Science") van a `ats_keywords`. Motivo: con v3 el modelo metía conceptos como must-have y las ofertas junior (que piden fundamentos, no stack) salían con 0/5 must-have. Con v4 mejora, pero el modelo aún cuela alguno ("Computer Science", "platform engineering"): el matching lo compensa en parte (ver abajo).
- La seniority del LLM **solo sustituye a la de las reglas cuando estas dicen `unknown`** (no se escribe en `jobs.seniority`: la siguiente recolección la recalcularía). Se usa como "seniority efectiva" en el filtro y la puntuación.

### Puntuación (`pipeline/match.py`)
- **Funciones puras** (`JobView` inmutable + `MatchContext`): sin BD, sin hora, sin LLM. El desempate es por id. Test de determinismo: contexto reconstruido y orden inverso → mismo `score` y mismo `score_breakdown` JSON.
- **Filtros duros**: inactiva, duplicada, no relevante (rol/ubicación/modalidad de la Fase 3), `roles_exclude_title`, seniority efectiva en `matching.hard_exclude_seniority` (por defecto `senior`), idioma de la oferta fuera de `languages_ok`, y modalidad según el LLM fuera de `work_modes_ok` cuando la fuente no la indicaba. Se añadió el filtro de seniority porque una senior con buen encaje de skills podía quedar arriba.
- **Componentes sin datos no cuentan** (p. ej. salario no publicado, embeddings no disponibles): media ponderada solo de los disponibles. Con un valor neutro (0.5) todas las ofertas sin salario —casi todas— se comprimirían hacia el centro. `score_breakdown.missing_components` lo indica.
- **Skills**: alias de `tech_aliases.yaml`, versiones y paréntesis ("Python 3.12", "Django (DRF)"), alternativas ("Java o Kotlin"), tecnologías conocidas dentro del texto ("modern JavaScript"), crédito parcial para skills solo de formación (`training_credit`) y para parecidas de la misma familia (`related_credit`: PostgreSQL↔MySQL, JS↔TS, Java↔Kotlin, Git↔GitHub). Requisitos genéricos ("bases de datos relacionales", "data structures", "programming") se cubren con cualquier miembro real de la familia; la familia OOP/fundamentos no da "parecidas" (Ruby no se parece a Java a efectos de requisito). +0.05 si la oferta pide una tecnología de `stack_preferred`; ×`stack_avoid_factor` si exige una de `stack_avoid`.
- **Embeddings**: CV troceado (resumen, experiencias técnicas, proyectos, skills, formación; la experiencia no técnica se omite), similitud = media de los 2 trozos más parecidos. Vectores de oferta en `job_embeddings` (float32 + `text_hash`, se recalculan si cambia el texto); los del CV, en `llm_cache`. Escala calibrada con los datos reales: bge-m3 dio 0.43–0.56 en las 18 candidatas (las junior, 0.54–0.56), así que `embedding_floor/ceil` = 0.40/0.60 en vez de 0.35/0.65.
- **Seniority**: junior 1 · unknown 0.7 · mid 0.3 · senior 0, y si se conocen los años pedidos, el mínimo con: ≤ `max_years_required` 1 · +1 año 0.6 · ≤3 0.35 · 4 0.2 · 5+ 0.
- **Ubicación**: remoto 1 · híbrido/presencial en mi ciudad (`candidate.location`) 1 · híbrido en otra ciudad de `onsite_cities` 0.75 (presencial 0.6) · España sin ciudad 0.5. Se combinan la ubicación de la fuente y la del análisis (la fuente a veces solo dice "Spain").
- **Idioma**: 0 si piden un idioma que no tienes (0.7 si es "valorable"), 0.5 si piden más nivel del tuyo. Tus idiomas salen de `profile.candidate.languages` + `facts.json`.

### Pesos (revisados con las ofertas reales)
- Iniciales: skills 0.40 · embedding 0.25 · seniority 0.15 · location 0.10 · language 0.05 · salary 0.05. Con ellos, "Fullstack Software Engineer" de Alan (mid, 3 años) quedaba **1.º** por delante de las 4 junior.
- **Ahora**: skills 0.35 · embedding 0.20 · **seniority 0.25** · location 0.10 · language 0.05 · salary 0.05. Para un perfil junior, que pidan 3 años pesa más que una tecnología más o menos. Resultado: las 4 ofertas junior/prácticas/graduate ocupan el top 4 y las mid quedan detrás ordenadas por encaje.

### Feedback
- `jobs rate <id> like|dislike|clear` guarda `user_feedback` + `feedback_at`. Aún no ajusta pesos; solo `dislike` oculta la oferta del ranking (`--include-disliked` la muestra) y no se envía al LLM.

### Modelo de datos (migración `0004`)
`jobs` + `analysis_meta`, `analyzed_at`, `scored_at`, `feedback_at`; `job_embeddings` + `text_hash`, `created_at`. `requirements`, `score`, `score_breakdown` y `user_feedback` ya existían desde la Fase 0.

### Dependencias
Ninguna nueva: vectores con `array('f')` y coseno en Python puro (≤ cientos de ofertas × ~10 trozos de CV; numpy no compensa).

## 2026-12-01 · Fase 5 (adaptación del CV, validador y PDF)

### Decisiones tuyas
- **Oferta en otro idioma** (CV maestro en español, oferta en inglés): se traducen resumen, bullets y textos auxiliares con el LLM y **cada traducción se valida**; empresa, cargo, centro, titulación y fechas se quedan como en el maestro. Alternativas descartadas: solo etiquetas en inglés (CV mezclado) y traducciones escritas a mano en el maestro (más trabajo y cambio de esquema).
- **Si no cabe en `cv_max_pages`**: primero se compacta (letra 10,3 → 10 → 9,75 → 9,5 pt y espacios al 75 %) y después se recorta por relevancia: bullets de experiencia no técnica → bullets menos relevantes (mínimo uno por entrada) → proyectos sobrantes → detalles de formación → skills no pedidas. Nunca por debajo de `cv_min_font_pt`. Lo recortado se lista en `report.json` y `cv_diff.md`.

### Diseño
- **El LLM nunca produce datos estructurados.** `TailoredCV` copia del maestro por id empresa, cargo, fechas, periodos, centro, titulación, enlaces y certificaciones; el validador comprueba igualmente que sean idénticos (defensa en profundidad).
- **Selección solo por ids**: el esquema de salida se construye en tiempo de ejecución con `Literal[...]` de los ids reales; el `format` de Ollama impide otro valor y Pydantic lo rechaza si aun así llega. Si falla, orden por reglas (relevancia determinista con `match_skill`, la misma lógica del ranking). Las experiencias se mantienen todas y en su orden; se reordenan bullets, proyectos, grupos de skills y, si los proyectos encajan mejor, Proyectos va antes que Experiencia.
- **El LLM escribe siempre en el idioma del maestro y después se traduce**: el resumen se adapta en español y luego se traduce; en `full` los bullets se reformulan en español y luego se traducen. Así se puede medir lo que añade una reformulación (regla `novel_words`), cosa imposible entre idiomas. Cuesta 1–2 llamadas más por CV.
- **En `full` solo se reformulan bullets de experiencia técnica y proyectos**: el modelo convirtió un bullet de logística en «Applied strong programming fundamentals and clean code principles…». La experiencia no técnica solo se traduce.
- **Reintentos por elemento**: se reenvían solo los textos que fallan, con sus violaciones como feedback (máx. `llm.max_retries` = 2); después, el original. Resumen en otro idioma: si la versión adaptada no pasa, se usa una traducción fiel del original.
- **Validación final bloqueante**: si el `TailoredCV` completo tiene errores, no se genera el PDF (solo `report.json`) ni se crea fila en `documents`.
- `documents.version` = última + 1 por oferta; los ficheros de `data/output/{id}/` se sobrescriben con la última versión (el histórico queda en `documents.snapshot`).

### Validador (`cv/validate.py`)
Reglas y por qué (varias salieron de lo que el modelo real intentó colar):
- `tech`: tecnologías detectadas (patrones + alias + tokens conocidos). Bullet: solo las de **ese** bullet; resumen: las del maestro. Las palabras de una tecnología compuesta no cuentan sueltas («REST» en «Django REST Framework»). Una de formación junto a «experiencia / hands-on / proyectos» sin «formación / training» → error.
- `unknown_term`: tokens con pinta técnica (CamelCase, siglas, letras+dígitos, `+ # .js`) inexistentes en el maestro.
- `proper_noun`: mayúscula a mitad de frase que no está en el maestro → error en el mismo idioma, aviso en traducciones (títulos en inglés). Si es un nombre propio de la oferta (mayúscula a mitad de frase y nunca en minúscula en ella) → error siempre.
- `number`: cifras normalizadas a dígitos («8,59» = «8.59», «40 %» = «40%»), números en letra («tres», «two») y cuantificadores («cientos», «dozens»). Bullet: solo los de su original; resumen: los del maestro y los años de las fechas.
- `years_claim`: «N años de experiencia» frente a los meses de experiencia **técnica** (las prácticas cuentan, la logística no).
- `role_inflation`: senior, lead, lideré, jefe, responsable de, experto, especializado, proficient, dominio, amplia experiencia, strong background… si no están en el maestro.
- `offer_term`: requisitos de la oferta que **no tienes** (según `match_skill`) no pueden aparecer en el texto generado. Además se pasan al prompt como «el candidato NO lo tiene».
- `offer_phrase`: pares de palabras de la oferta sin respaldo en el original («clean code», «programming fundamentals»).
- `novel_words`: en una reformulación en el mismo idioma, ≥ 2 palabras de contenido que no están en el original (con cognados por los 5 primeros caracteres: «desarrollé» ↔ «desarrollo») → error.
- Glosario ES↔EN de conceptos (pruebas/testing, bases de datos/databases, depuración/debugging…) para que una traducción fiel no dé falsos positivos; la cobertura lo usa también («testing» → «lo mencionas en tu CV»).
- `entity`, `placeholder`, `length` (bullet ≤ `cv_bullet_max_chars` y ≤ 1,6× el original; resumen ≤ `cv_summary_max_chars`; páginas ≤ `cv_max_pages`, como aviso).
- Limitación conocida: la fidelidad de estilo de una traducción no se mide (solo hechos).

### Plantilla y fuente
- `cv.html.j2` + `cv.css` reproducen el CV original medido en la Fase 2 (A4, márgenes 17/20/17 mm, 4 colores, jerarquía, fechas en cursiva en línea propia, skills e idiomas en lista). Añadida la sección Proyectos. Skills que pide la oferta en negrita. Sin tablas, iconos ni columnas.
- **Fuente Carlito** (SIL OFL 1.1, métrica de Calibri) en `cv/templates/fonts/` (Regular, Bold, Italic + `OFL.txt`), descargada del repositorio oficial de Google Fonts (`google/fonts/ofl/carlito`) y comprobada con PyMuPDF. Se embebe en base64 en el HTML y Chromium la incrusta como subconjunto. Calibri no se copia (propietaria). Es un recurso, no una dependencia.
- Un único Chromium por CV (el ajuste de páginas renderiza varias veces); las páginas se cuentan con PyMuPDF.
- El CSS va con `| safe`: el autoescape de Jinja rompía las comillas y Chromium caía a Times.

### Dependencias
Ninguna nueva (jinja2, playwright y pymupdf ya estaban).

## 2026-12-01 · Fase 6 (cover letter)

### Flujo (`letter/generate.py`)
- Tres llamadas: **borrador** (`letter_draft`) → **autocrítica** (`letter_critique`, recibe también el informe del validador determinista sobre el borrador) → **revisión** (`letter_revise`). Después, hasta `llm.max_retries` revisiones más con las violaciones como feedback (y, si se queda corta, la orden explícita de añadir N palabras con hechos del CV).
- Se devuelve **la mejor versión** (menos errores; a igualdad, la más reciente). En la ejecución real el borrador ya pasaba y la revisión lo estropeó: ahora, si la versión anterior pasa y la revisión introduce errores, se mantiene la anterior.
- Salida estructurada `LetterBody{greeting, paragraphs, sign_off}`. Se normaliza: si el modelo mete el cierre en la despedida o el primer párrafo en el saludo, ese texto pasa a párrafo; el nombre del candidato se quita de la despedida (lo pone la plantilla).
- El contexto es el **CV ya adaptado** (orden e idioma de cv.json), la oferta (análisis + texto), la nota, `config/voice.md` (solo estilo: el prompt dice que sus ejemplos no son hechos) y los requisitos que no tengo (`<no_lo_tiene>`). El título se pasa en su forma corta (sin «(m/f/d)», «- Remote»…); el validador acepta el completo o el núcleo.
- Sin LLM no hay carta (no tiene sentido un modo por reglas).
- Idioma por defecto = el de la oferta. Si el CV adaptado existente está en otro idioma, se regenera antes (sobrescribe `cv.pdf`/`cv.json`; el histórico queda en `documents`).

### Validador (`letter/validate.py`)
Reutiliza el motor del CV (`CVValidator`: tecnologías con alias, facts, años, cargos, cifras) frase a frase y añade:
- **Sobre mí**: `tech` (tecnología que no tengo; si la pide la oferta y la frase no la afirma como mía → aviso), `training` (solo de formación sin decir formación/ciclo/estudios/aprender → error), `entry_tech` (frase que nombra un proyecto o una experiencia del CV (p. ej. la FCT) con una tecnología que no es de esa entrada — en la ejecución real se atribuyeron TypeScript, React y Docker a PlayMatch), `novel_claim` (frase que nombra una entrada del CV con > 2 palabras de contenido sin respaldo en el CV → error; frases en primera persona sin entrada → aviso), `education_status` («estoy terminando el ciclo» con la formación terminada según las fechas → error; aviso si la fecha de fin es solo un año y es el actual), `years_claim`, `role_inflation`, `offer_term`, `number`, `unknown_term`.
- **Sobre la empresa** (solo vale la oferta o la nota): `proper_noun`, `company_claim` (a) elogios/datos típicos —líder, fundada, cultura, misión, premios, clientes como…— cuya raíz no está en la oferta ni la nota; (b) frases que hablan de la empresa (nombre, «vuestro», «your», «sois»…) con > `company_claim_max_novel` palabras sin respaldo en oferta/nota/CV/voz → error, o aviso si el sujeto es «yo» («me prepara para aportar a vuestro equipo»). «Me parece admirable…» no cuenta como primera persona: es la forma típica de un elogio.
- **Nombres exactos**: `company_name` (literal, sin exigir la forma jurídica; una variante parecida con rapidfuzz ≥ 80 a mitad de frase es error), `job_title` (completo o núcleo).
- **Forma**: `length` (palabras del cuerpo en `[min_words, max_words]`; dentro de ±`length_tolerance` es aviso — el modelo se quedaba en 193–198 palabras con todo correcto), nº de párrafos 3–4 (aviso), `placeholder`, `cliche` (lista configurable + frases entre comillas de «Cosas que nunca diría» en voice.md; tolerante a acentos y género), `projects_mentioned` (aviso).
- Cada violación lleva la frase completa: se marca `⟦…⟧` en letter.md si bloquea.
- Vocabulario «de carta» (interés, puesto, aportar, background, worked…) que no cuenta como hecho, con coincidencia por raíz de 5 letras. Se ajustó con las cartas reales; seguirá necesitando ajustes.

### Exportación
- `letter.md` editable (saludo / párrafos / despedida separados por líneas en blanco; los comentarios HTML se ignoran) + `letter.json` (cuerpo, borrador, nota, tono) + `letter_report.json` (validación, crítica, etapas, modelo, versiones de prompt).
- Si la validación falla: **no** se generan `letter.pdf` ni `letter.docx`, ni fila en `documents`.
- `letter export <id>`: revalida el letter.md editado a mano y exporta; las violaciones son **avisos** (yo respondo de lo que escribo), igual que la edición manual del CV.
- PDF: `letter.html.j2` + `letter.css` con la misma fuente Carlito embebida, colores y cabecera que el CV; Playwright como el CV.

### Dependencias
- **python-docx descartado en este equipo**: depende de `lxml`, y Smart App Control bloquea su DLL (`ImportError: DLL load failed while importing etree: Una directiva de Control de aplicaciones bloqueó este archivo`, comprobado con `uv add python-docx`; se deshizo). El DOCX se escribe con `zipfile` + OOXML mínimo (stdlib, `letter/render.py`): document, styles (Calibri, métrica igual que Carlito), core properties. Basta para una carta de texto; se valida en los tests abriendo el zip y leyendo `word/document.xml`. Si algún día se quiere python-docx, haría falta un lxml firmado o desactivar SAC.
- Ninguna dependencia nueva.

## 2026-12-01 · Fase 7 (interfaz de escritorio y seguimiento)

### Cambio de rumbo: escritorio nativo en vez de web
PySide6 (Qt Widgets) en lugar de FastAPI + HTMX. Sin servidor local ni puertos, lanzamiento con `uv run python -m jobhunter.ui` desde `scripts/run.ps1` (nada de `.exe` de uv por Smart App Control). Descartado: interfaz web local (más piezas, navegador aparte, sin visor PDF ni diálogos nativos).

### Dependencias
| Paquete | Motivo |
|---|---|
| `pyside6-essentials` 6.12 | Qt 6 Widgets (estilo nativo `windows11`), `QThreadPool`, `QDesktopServices`, señales/slots. |
| `pyside6-pdf` 6.12 | `QPdfDocument`/`QPdfView` (visor PDF nativo). Es un paquete aparte de ~3 MB que solo depende de essentials: **no** hace falta `pyside6-addons` (≈39 MB, sin QtPdf en 6.12) ni WebEngine. |
| dev: `pytest-qt` | `qtbot`, esperas por señales y teclado en los tests de vistas. |
| quitadas: `fastapi`, `uvicorn` | Ya no se usan (se retiraron con `uv remove`; `click` y `starlette` salieron con ellas y `typer` sigue funcionando). |

- **Smart App Control**: comprobado antes de escribir nada. `QtCore/QtGui/QtWidgets/QtPdf/QtPdfWidgets` se importan, la ventana se abre y `QPdfDocument` carga un PDF real del proyecto. Sin cambios de política.
- Aplicación probada también con `QT_QPA_PLATFORM=offscreen` (se fija en `tests/conftest.py`).

### Arquitectura
- **Las vistas no tienen lógica de negocio ni SQL**: hablan con `ui/backend.py` (`Backend`), una fachada que delega en `services/*` con sesión y config ya ligadas. Es también el punto donde los tests sustituyen lo pesado. Los servicios devuelven dataclasses planas (nada de objetos ORM en otro hilo).
- **Worker único** (`ui/worker.py::TaskRunner`): `QThreadPool` con `maxThreadCount=1`; cada tarea es `fn(progress) -> resultado`. Las señales no se conectan a lambdas sino a un `QObject` «relé» del hilo de la interfaz: una conexión a un callable sin receptor se ejecutaría en el hilo del worker (probado con un test que comprueba el hilo de los callbacks). Se cancelan las tareas pendientes (`tryTake`), la que corre no.
- `llm/queue.py` (asyncio) deja de usarse: encajaba con FastAPI, no con Qt. Se conserva por ahora (con sus tests) y está anotado en STATUS.
- **Visor PDF**: `QPdfDocument` carga desde un `QBuffer` en memoria. Si se abre por ruta, Windows mantiene el fichero abierto y no se podría regenerar `cv.pdf` mientras se mira.
- **Estilo**: `ui/style.qss` usa `palette()` (respeta tema claro/oscuro), foco visible de 2 px en todos los controles y se **omite en alto contraste** de Windows (`QStyleHints.accessibility().contrastPreference()`, Qt ≥ 6.10) para dejar la paleta del sistema. Escalado DPI: política `PassThrough` (150 %, 175 %…).
- **Sesión**: «nuevas desde la última sesión» usa `last_session_at` en `data/ui.ini` (`QSettings` en formato ini dentro de `data/`, no en el registro de Windows). Se guarda al cerrar.
- **Accesibilidad**: todo con nombre accesible, mnemónicos (&) y atajos (Ctrl+1…6, F5, Ctrl+T; I/D/L/K en la bandeja); la tabla no captura Tab (flechas para moverse, Tab para salir).

### Seguimiento (`services/tracking.py`)
- **`ready` exige CV y carta exportados** (con PDF): `set_state` lanza `TrackingError` si faltan. Al pedir un CV o una carta, `new/interesting` pasan solos a `preparing`; el resto de estados se respeta.
- **`applied` congela las versiones enviadas** (`applications.sent_cv_document_id`, `sent_letter_document_id`, migración `0005`, `ON DELETE SET NULL`): regenerar el CV después no cambia lo que se envió. La candidatura «sin novedades» usa `updated_at` (cualquier cambio de estado o de notas cuenta) frente a `tracking.stale_applied_days` (10).
- **Bandeja**: solo ofertas activas, relevantes y sin duplicados; ocultas por defecto las descartadas, las que no pasan el filtro duro del ranking y las marcadas dislike (se pueden mostrar con el filtro de estado). Sin puntuación al final.
- Bug evitado y cubierto con test: `set_state` leía los documentos *después* de modificar la fila y el autoflush aplicaba `onupdate`, pisando `updated_at`.

### Servicios añadidos para la UI (la CLI los comparte)
- `add_manual_job` (sale de `cli.jobs_add`), progreso por fuente en `fetch_jobs`, `workflow.search_now` (fetch → analyze → rank; sin LLM puntúa por reglas), `documents` (rutas e informes de `data/output/{id}`).
- **Indicación al CV**: `tailor_job(instructions=…)` / `cv tailor --note`. Va a los prompts `cv_summary` y `cv_bullets` (versión de usuario 2 → 3) en un bloque «preferencia de enfoque, no es un hecho nuevo»; solo en `full` para los bullets. El validador no cambia: la indicación orienta, no aporta hechos (comprobado: el texto llega al prompt y las violaciones siguen igual).
- **Edición manual del CV**: `CVEditor.check()` revalida un texto (nueva `CVValidator.check_edit`, que reutiliza el mismo ámbito que `check_tailored`) y `export_manual_cv` aplica los textos, marca `status="edited"`, re-renderiza con el ajuste de páginas y crea una versión nueva (`model="manual"`). Todo lo que salga de tus ediciones son **avisos**, igual que `letter export`.
- **Carta**: `letter_checker` devuelve una función `texto → ValidationReport` (avisos) para la revalidación en vivo y `save_letter_md` comprueba que el texto se pueda leer antes de escribirlo.
- **Ajustes**: `services/settings.py` escribe `config/app.yaml` y `profile.yaml` con ruamel (conserva comentarios), valida con el mismo esquema Pydantic **antes** de escribir y deja `.bak`; el perfil no muestra valores en los errores. El formulario del perfil se genera desde `ProfileConfig`, así que un campo nuevo del esquema aparece solo; los vacíos nuevos no se añaden al YAML.

### Ajustes tras probarla (2026-12-01)
- **Cargo traducido en el CV** (cambia lo decidido en la Fase 5): `TExperience.role_text` es un `TText` más (clave `role:<id>`) y pasa por la misma traducción validada que el resto de textos auxiliares (`role_inflation`, `unknown_term`, cifras…); si el modelo lo infla («Senior…») se rechaza y vuelve al cargo del maestro. `role` conserva siempre el cargo exacto del maestro y se sigue comprobando contra él (`entity`). La titulación (`degree`) y empresas/centros siguen sin traducirse: traducir un título oficial puede sugerir una equivalencia que no existe. Los `cv.json` antiguos siguen cargando (`role_text` es opcional).
- **El idioma por defecto del CV es el de la oferta** (ya lo era: `offer_language` del análisis o detección por texto). Ahora la ficha lo muestra («oferta en español/inglés») y el selector de idioma indica cuál usará.
- **Lag de la pantalla Fuentes**: venía de `ResizeToContents` en `QTableWidget`, que recalcula los anchos en cada `setItem` (0,5–0,8 s; 0,02 s ahora con `setUpdatesEnabled(False)` + un único `resizeColumnsToContents`). Las consultas a la BD tardaban 0,01 s. Test de regresión con 200 filas.
- **Contador de nuevas**: era una etiqueta con aspecto de botón. Ahora es un botón real que filtra «desde la última sesión» (otra pulsación quita el filtro, deshabilitado si no hay nuevas); en la primera sesión se muestra como texto simple.
- **Aspecto**: panel lateral con título, selección de filas continua (la de Windows 11 pintaba cada celda con huecos), botones de acción principal destacados, márgenes y altura de fila uniformes, barra de progreso oculta cuando no hay tareas. Las capturas para revisar el aspecto se hacen con la plataforma real de Qt (la offscreen no tiene fuentes).

### Pruebas y estilo de código
- 36 tests nuevos (478 en total). Los de vistas usan servicios reales sobre SQLite en memoria; el LLM, la red, Chromium y el doctor se sustituyen sobre `Backend`. Los atajos de teclado solo se disparan con la ventana activa (`waitUntil(isActiveWindow)`; `qtbot.waitActive` es un gestor de contexto, sin `with` no espera).
- Un test del flujo completo encontró un bug real (el botón «Marcar como lista» se reactivaba tras calcularse); corregido.
- `ruff`: `E501` desactivado solo en `src/jobhunter/ui/**` y `tests/test_ui_*.py` (textos de interfaz en español); `ruff format` sigue sin aplicarse al repo.

## 2026-12-01 · Fase 8.1 (alertas de empleo por IMAP)

- **Solo lectura e idempotente**: `imaplib` (stdlib, sin dependencias nuevas), `SELECT readonly`, `BODY.PEEK[]` (no marca como leído) y ningún `STORE/COPY/EXPUNGE`. Reejecutar no duplica: `external_id` = hash del enlace canónico y el alta pasa por `Collector.upsert` (`add_manual_batch`, una sola fila en `runs` por importación).
- **Sin scrapear**: el título, la empresa, el enlace y la ubicación salen del HTML del propio correo; **no se abre ningún enlace**. LinkedIn se canonicaliza a `/jobs/view/{id}` e InfoJobs a `…/of-i{hash}` (sin parámetros de seguimiento). Otras webs: `mail_alerts.extra_link_patterns` (regex).
- **Limitación aceptada**: el correo solo trae un resumen, así que la descripción es un texto mínimo («Oferta recibida en una alerta de email…») y la oferta se puntúa por título/ubicación; para analizarla a fondo se pega el texto con `jobs add --text`.
- **Credenciales** en `.env` (`JOBHUNTER_IMAP_USER`, `JOBHUNTER_IMAP_PASSWORD`, `SecretStr`; contraseña de aplicación). **Privacidad**: los logs solo llevan contadores; los errores IMAP se reescriben sin el texto del servidor (podría incluir el usuario).
- **Integración**: `jobs import-mail` (CLI, ignora `enabled`), «Importar alertas del correo» en Fuentes y paso previo de `search_now` si `mail_alerts.enabled` (un fallo del buzón es una nota, no aborta la búsqueda).

## 2026-12-01 · Fase 8.2 (resumen diario)

- **`QSystemTrayIcon.showMessage`** en vez de toast de WinRT: usa el sistema de notificaciones de Windows 11 sin dependencias nuevas (un toast «de verdad» desde Python exigiría `winrt`/`win11toast` y registrar un AUMID). Contrapartida: el aviso lleva el icono de la bandeja y, una vez cerrado el proceso, ya no se puede pulsar desde el Centro de notificaciones.
- **Dos vías**: con la app abierta, un `QTimer` (cada minuto) lanza el resumen a `notifications.time`; sin ella, `scripts/digest.ps1 -Install` crea una tarea diaria (solo con sesión iniciada) que ejecuta `python -m jobhunter.ui --digest`: bandeja + aviso y salida a los 30 s, salvo que pulses el aviso (abre la app en la mejor oferta nueva).
- **Una vez al día**: `digest/last` en `data/ui.ini` (compartido por ambas vías). Sin novedades no se avisa (salvo «Mostrar resumen ahora»). Contenido: nuevas relevantes desde el último resumen (máx. 3 días atrás, por defecto 24 h) por puntuación + candidaturas sin novedades; calculado por `services/digest.py` (sin red ni LLM).
- Desactivado por defecto (`notifications.daily_digest: false`). `jobs digest` lo imprime en consola.

## 2026-12-01 · Fase 8.3 (más fuentes y `sources discover`)

- **Verificadas con petición real (2026-12-01)** e implementadas: Get on Board, Jobicy, Working Nomads, We Work Remotely (`sources/boards_extra.py`, fixtures reales recortadas, probadas también en vivo: 200/65/22/25 ofertas). Descartadas: Himalayas (119 k ofertas de todas las áreas), Tecnoempleo (sin RSS/API), Jooble e InfoJobs (necesitan clave/OAuth), Adzuna (sin claves no se puede verificar el formato: sigue pendiente y la pantalla lo indica).
- **Get on Board y robots.txt**: veta a algunos rastreadores concretos, pero permite `*`; esta app es un cliente local con User-Agent propio. Es una zona gris: si deja de compensar, basta con quitarla de `enabled_sources`.
- Las fuentes nuevas **no se activan solas** en `config/app.yaml` (hacen peticiones de red): están en `app.example.yaml`; se activan añadiéndolas a `collection.enabled_sources`. Todas `complete_listing=False` (se inactivan por `stale_after_days`).
- **Seniority**: Jobicy y Get on Board aportan `seniority_hint` (entry-level/experienced/senior) al filtro junior.
- **Discover**: `--site` / campo «Web» busca enlaces a ATS en la web de empleo (5 rutas, respeta robots.txt, solo lee los `href`) y los prueba antes que las variantes de nombre; sufijos nuevos `es`/`spain`. `services/companies.add_company` escribe `companies.yaml` con ruamel (conserva comentarios, `.bak`, rechaza duplicados); `sources add` y el diálogo de la app piden confirmación.
- **Pantalla Fuentes**: lista todas las fuentes conocidas (no solo las activas) con columna «Nota» (falta de clave o pendiente). Para saber si hay clave se lee `.env` con `python-dotenv`, que ya estaba instalado como dependencia de `pydantic-settings` (no se añade al `pyproject`).

## 2026-12-01 · Fase 8.4 (pesos del ranking aprendidos del feedback)

- **Modelo**: regresión logística sobre los 6 componentes del `score_breakdown` (0..1) con like=1/dislike=0, descenso de gradiente en Python estándar (6 parámetros: numpy/scikit-learn no se justifican, sin dependencias nuevas). Componentes sin dato (p. ej. salario) se imputan con la media del propio conjunto, así que no influyen.
- **Explicable y prudente**: los coeficientes se regularizan (L2) hacia los pesos de `app.yaml` (a priori ≈ 10 valoraciones de peso), los negativos pasan a 0, suelo de 0,02 por factor y normalización a suma 1: el resultado tiene la misma forma que `matching.weights`. Mínimo 10 valoraciones con ≥3 de cada tipo; ofertas excluidas por el filtro duro no cuentan. A cambio, converge despacio: con 80 valoraciones sintéticas muy claras acierta ~70 %.
- **No toca la configuración**: se guarda en `data/learned_weights.json` (versión, nº de ejemplos, acierto, pesos antes/después, coeficientes). `build_match_context` lo aplica si existe y `matching.use_learned_weights` (por defecto true); un fichero inválido se ignora. Restablecer = borrar el fichero (`jobs weights reset` o botón en Ajustes) y re-puntuar. Los multiplicadores y filtros duros no se aprenden.
- Entrenar/restablecer desde la app corre en el worker y re-puntúa (embeddings cacheados). Los tests desactivan la lectura del fichero real con una fixture autouse.


## 2026-12-03 · Rediseño de la interfaz de escritorio

- **Sin dependencias nuevas**: `qtawesome` no estaba en el proyecto; los iconos son SVG propios (`ui/assets/icons/`, trazo `currentColor`) pintados con `QtSvg`, que ya viene en `pyside6-essentials`.
- **Navegación**: «Oferta» sale del menú (no tiene sentido sin una oferta elegida) y los atajos pasan a Ctrl+1…5. La ficha recuerda la vista de origen.
- **Sin `QButtonGroup` exclusivo** en el menú y el control segmentado: Qt deja sin foco por Tab a los botones no marcados.
- **Diagnóstico sin autoejecución**: la prueba de GPU carga el modelo y ocuparía el único worker; hay un estado vacío con «Comprobar ahora».
- **Ejecutar una sola fuente** (`Backend.search_now(only=…)`): no relee las alertas del correo, pero sí analiza y re-puntúa.
- **Kanban**: se mantiene `QListWidget` (arrastre) con una tarjeta por item; «Nueva» solo aparece si tiene candidaturas. La rueda no cambia el selector de la tarjeta.
- **Pills en tablas** con delegates (`PillDelegate`, `InboxDelegate`) en vez de widgets por celda, por rendimiento.
- Alto contraste: igual que antes, no se aplica la hoja de estilos.

## 2026-12-03 · Una sola instancia de la app de escritorio

- `ui/single_instance.py`: `QLockFile` (`data/ui.lock`, recupera cerrojos de procesos muertos) decide quién es la instancia; el segundo arranque la avisa por `QLocalServer` y termina. Sin dependencias nuevas (`QtNetwork` viene en `pyside6-essentials`).
- No contradice «sin puertos ni servidores»: en Windows es una tubería con nombre limitada al usuario (`UserAccessOption`), sin red.
- El nombre depende de la carpeta `data/`: otro `JOBHUNTER_HOME` es otra instancia.
- `--digest` con la app abierta termina sin hacer nada (la app abierta ya avisa del resumen). Por eso `digest.ps1 -Now` no muestra nada si la app está abierta.

## Descripciones recortadas de Adzuna: captura asistida (2026-12-03)
- La API no da el texto completo (búsqueda y `ad/{adref}` devuelven 500 caracteres) y la web de Adzuna bloquea clientes automáticos con 403. **Descartado** suplantar un navegador o usar Chromium oculto: es eludir un bloqueo y contradice «fuentes legítimas».
- **Descartado** de momento cruzar con ATS públicos: de 316 ofertas relevantes de Adzuna solo 2 eran de empresas presentes en otras fuentes.
- La oferta completa la copio yo; el portapapeles solo se escucha tras pulsar «Abrir y completar» y hasta reconocer el texto, cancelar o cambiar de oferta. Se comprueba que contiene el recorte (`rapidfuzz`, ≥85); si no coincide, solo se acepta a mano.
- `source_meta.completed_description` impide que la siguiente recolección restaure el recorte. Sin migraciones ni dependencias nuevas.

## Autocompletar con un clic (2026-12-04)
- Sin botones: se lanza sola al abrir la ficha de una oferta incompleta (no con la vista rápida ni al refrescar). Una oferta por apertura, nunca en lote: abre mi navegador, envía Ctrl+A/Ctrl+C, valida con la comprobación de la captura asistida, cierra la pestaña (Ctrl+W) y vuelve. `ctypes` (`ui/win_desktop.py`), sin dependencias nuevas.
- No se disfraza ningún cliente ni se usa navegador oculto. Mientras dura, una captura fija de cada pantalla (solo en memoria) tapa el navegador; las teclas solo llegan a la ventana activa, así que no puede ir en segundo plano de verdad.
- Ctrl+W solo tras reconocer el texto; si cambia la ventana activa o pasan 20 s, se para y queda la captura a mano.
- En LinkedIn, Indeed, Glassdoor e InfoJobs no se abre nada: solo se escucha el portapapeles mientras la ficha está abierta. Las condiciones de la web de Adzuna sobre copia automatizada están **sin verificar** (403): riesgo asumido por mí al pedir la función.
- El portapapeles se restaura solo si tenía texto.
- (2026-12-05) Jooble fuera del autocompletado: bloqueó el acceso y su robots.txt prohíbe `/desc/` y `?ckey=`. **Descartado** esquivar el bloqueo (otros tiempos, otro cliente). Se completa copiando yo el texto.

## Teamtailor como fuente ATS (2026-12-03)
- RSS público por empresa, sin dependencias nuevas (`xml.etree`). Paginación con `per_page`/`offset` (tope 10 páginas).
- Workday queda pendiente: endpoint no documentado y con límite estricto. Factorial descartado: solo HTML.
- `Retry-After: 0` se trata como ausente (backoff normal).

## Jooble y alertas de Indeed/Tecnoempleo (2026-12-03)
- Jooble por su API oficial, sin dependencias nuevas. La clave va en la ruta: `safe_url` la oculta en logs y errores. «Kingdom of Spain» se normaliza a «Spain».
- InfoJobs: la API ya no se concede a particulares (comprobado a mano); la fuente queda sin activar.
- Alertas: enlaces de Indeed (`jk`) y Tecnoempleo (`/rf-…`) reconocidos sin abrirlos. Probado solo con enlaces sintéticos.
- El RSS de Tecnoempleo no se usa porque su robots.txt lo prohíbe.

## Grandes empresas (2026-12-03)
- Capgemini por su API `llm/v1`, permitida en robots.txt; sin dependencias nuevas. El detalle se pide siempre (pocas decenas) porque el nivel de experiencia solo viene ahí.
- Amazon descartada por sus condiciones de uso. NTT DATA exigiría renderizar miles de fichas: no se hace.

## Experiencia y presentación de ofertas (2026-12-04)
- Etiquetas sobre el enum existente (`senior` = descartada por experiencia) para no migrar la BD.
- «junior», «entry level», «recién titulado», «becario», «prácticas», «intern» y «trainee» (descripción o título) → Junior, salvo que se exijan años.
- «0-1 años» y «18 meses» → Mid; menos de un año → Sin especificar.
- Un «senior» en el título con descripción sin años sigue descartando: sin ello la bandeja se llenaría de puestos senior.
- La pista del ATS y el seniority del LLM dejan de decidir: solo el texto.
- La ficha se genera desde `description_text` escapado (nunca el HTML de la fuente). Sin dependencias nuevas.

## EURES, Workday, Tecnoempleo y poda de fuentes (2026-12-05)
- **Excepción personal a las reglas del proyecto** (uso exclusivamente personal): se implementa el RSS de Tecnoempleo aunque su robots.txt lo veta, leído como un lector de feeds (1 petición cada 6 h, sin fichas HTML). Queda **sin verificar y sin activar**: la sesión que lo escribió no pudo leer el feed. Workday también es una API no documentada (la de la propia web).
- **InfoJobs descartada**: no concede claves a apps nuevas (comprobado a mano). `sources/infojobs.py` se conserva, marcada «descartada» en la pantalla de fuentes.
- **EURES**: búsqueda solo en el título (en todo el texto devolvía enfermería, docentes…), 8 palabras, último mes, 2 páginas de 50. Sin detalle: el listado ya trae descripción y región NUTS. La ubicación se traduce a provincia + comunidad (tabla NUTS 3 de 2016), lo que activa `onsite_cities` (Murcia). Las ofertas sin empresa (oficinas públicas) solo se deduplican por URL (`extra.dedup = "url_only"`): por empresa/título/provincia se fundían ofertas distintas («ANALISTAS-PROGRAMADORES» con otro código de oferta). El enlace a la ficha (`/eures/portal/jv-se/jv-details/{id}?lang=es`) es el patrón conocido del portal, sin comprobar en un navegador.
- **Workday** (`ats: workday`, slug `tenant.wdN/site`): 3 búsquedas («developer», «software», «junior») × 3 páginas de 20, detalle solo de las nuevas (15 por empresa y ejecución, primero las de España), 5 s entre peticiones a `*.myworkdayjobs.com` (a 3 s ya daba 429) y `min_interval_minutes.workday = 720`. `sources discover` no lo prueba por variantes (el slug sale de la web de la empresa); `--ats workday --slug …` sí.
- `domain_delays` admite claves por sufijo (`.myworkdayjobs.com`).
- **Arbeitnow desactivada**: 3369 ofertas y 5 junior relevantes; casi todo Alemania.
- **`sources prune`**: propone retirar empresas sin ofertas relevantes de nivel junior/sin especificar/mid vistas en N días (por defecto 30; las verificadas hace menos de N días no se juzgan). `--apply` las comenta en companies.yaml (no borra, deja `.bak`).
- **Filtro de fuentes de la bandeja**: solo las activadas en `enabled_sources` que funcionan (registradas, no marcadas como sin verificar/descartadas y con sus claves). Antes listaba cualquier fuente con ofertas en la BD.
- Sin dependencias nuevas.

## Alertas por correo con formatos reales (2026-12-05)
- Primer buzón real: todos los enlaces de oferta pasan por redirecciones de seguimiento. **No se abre ninguno**; se descifran en local:
  - Indeed `cts.indeed.com/v3/<gzip+base64>` → JSON `{"u", "m.clickType"}`. Solo cuenta `clickType = viewjob`; el `jk` sale de `jk=` o del final de `jrtk` → `https://{host}/viewjob?jk=…`.
  - Tecnoempleo `tracking.php?cid=<JWT>`: el JWT da acceso a la cuenta (lo avisa el propio correo), así que **nunca se guarda**; solo su campo `dest` (URL pública `/rf-…`), leído sin verificar la firma. Sus ofertas se sitúan en España (`country_code = ES`): «100% remoto» se tomaba por un lugar.
  - Glassdoor `jobListing.htm?jobListingId=N`: la tarjeta entera va dentro del enlace; el texto del enlace se separa por bloques (empresa sin la nota «3.7 ★», puesto, ubicación). Añadido a `senders`.
- InfoJobs: los correos recibidos eran promocionales, sin ofertas; el formato de sus alertas sigue sin comprobar. LinkedIn: aún sin correos.
- Tests con HTML sintético que reproduce esas estructuras; ningún correo real entra en el repo.

## Revisión final (2026-12-07)
- **Ofertas de alertas de correo = recortadas** (`truncated_description`, y también las guardadas antes con solo `via: email-alert`) hasta que se completan: la ficha ofrece completarlas y una reimportación no pisa la descripción completada. Su «recorte» es un resumen que escribimos nosotros y no aparece en la página, así que al completar se reconoce la oferta **por el puesto** (no por el recorte).
- **Tecnoempleo se copia a mano**: `sources/manual.py::MANUAL_COPY_DOMAINS` (vetadas + `tecnoempleo.com`); la app no abre ni teclea en sus fichas, escucha el portapapeles. `jobs add --url` no cambia (sigue respetando robots.txt).
- **Regla de puesto con plurales**: cada palabra admite `-s`/`-es` («desarrolladores», «ingenieros informáticos»; EURES titula con la ocupación en plural). Variantes nuevas de **desarrollo de software** («dev», «desarrollo de software/web/aplicaciones», «técnico de desarrollo», «aplicaciones informáticas»…). **No** se añaden puestos de datos (data engineering, ingeniero de datos, analytics engineer), por decisión propia. «Programador» de CNC/PLC/autómatas deja de contar como desarrollo.
- **Limpieza** (`services/jobs.py::housekeeping`, antes de cada recolección, en «Analizar pendientes» y al abrir la app): ejecuciones sin estado que empezaron hace más de 3 h → `failed` («Interrumpida…»; las recientes pueden estar en marcha en otro proceso), y las ofertas activas de fuentes que no están en `enabled_sources` → inactivas (nadie las actualiza; reactivar la fuente las recupera al verlas).
- **«Analizar pendientes»** (botón en Bandeja y Fuentes, `jobs pending`): correo → análisis LLM de **todas** las ofertas pendientes (sin el tope `top_n_for_llm_analysis` de cada búsqueda) → puntuar. Sustituye al botón «Importar alertas del correo».
- **Pesos aprendidos automáticos**: antes de puntuar (búsqueda y pendientes) se reentrenan si cambió el número de «me gusta»/«no me gusta» desde el último entrenamiento; con pocas valoraciones se mantienen los actuales. Solo con carpeta de datos explícita (los tests no escriben en `data/`).
- **Tarea programada**: `jobs search` (= «Buscar ahora»: correo, recolectar, analizar, puntuar) en lugar de `jobs fetch`.
- **Tests aislados del log real**: la CLI calcula `data/logs` desde la raíz del repo aunque el test cambie la BD; un fixture autouse redirige ese directorio a `tmp_path`.
- Sin dependencias ni migraciones nuevas.

## Publicación como portafolio (2026-12-10)
- **Repositorio público nuevo** con el historial completo reescrito con `git filter-repo --replace-text`: fuera de todas las versiones quedan el `app_id` de Adzuna (iba en el `utm_source` de las URL de una fixture), mi ruta de usuario de Windows y datos de mi CV que se colaron en notas antiguas. Se conservan los commits (Conventional Commits) porque enseñan cómo se construyó. El repositorio privado anterior se renombró y se archivó.
- **Sin ligaduras en los PDF** (`font-variant-ligatures: none` en las plantillas del CV y de la carta): Carlito une «f»+«i» en U+FB01, y pdfminer y pypdf, en los que se basan muchos ATS, extraían «gráﬁcas» con ese carácter. Encontrado con un examen ATS del CV con tres lectores de PDF.
- **Enlaces clicables en el CV**: email (`mailto:`), perfiles y URL de proyectos (`cv/render.py::link_href`). El texto visible no cambia, así que los ATS lo leen igual.
- **CI en Windows** (`windows-latest`): la app es nativa de Windows (PowerShell, Qt, rutas). `uv sync --locked`, ruff, Chromium y pytest con `QT_QPA_PLATFORM=offscreen`. `astral-sh/setup-uv` va fijada a la versión completa (`v10.4.2`) porque no publica etiquetas mayores (`@v10` no existe); Dependabot la actualiza. Sin escaneo de secretos con gitleaks por ahora: las fixtures grabadas contienen cadenas que parecen claves y harían falta reglas de exclusión.
- **Capturas del README** con datos de demostración: el CV ficticio de los tests y ofertas públicas reales puntuadas para ese perfil, sin valoraciones, notas ni candidaturas mías.
- `README.md` nuevo como portada. Versión `1.0.0`. Licencia MIT.
- Diccionario de tecnologías: PySide6 (alias Qt), Ollama, Alembic, Vite, Maven, Testcontainers y Vitest.

## Legibilidad (2026-12-11)
Sustituye a «Autocompletar con un clic» (2026-12-04) y a la parte de `MANUAL_COPY_DOMAINS` de la revisión del 2026-12-07.
- **Ofertas recortadas: siempre a mano.** La app ya no abre el navegador ni envía teclas (`ui/autocapture.py` y `ui/win_desktop.py` eliminados): al abrir la ficha escucha el portapapeles, abro la oferta con el enlace de la cabecera y copio el texto. Es menos cómodo, pero mucho más simple y no automatiza webs de terceros.
- **Análisis secuencial**: un bucle en vez de un `ThreadPoolExecutor`. El paralelo solo daba ≈1,4× y exigía `OLLAMA_NUM_PARALLEL`. Se elimina `matching.analysis_workers`.
- **Icono**: `ui/assets/jobhunter.ico` es un fichero fijo; se quitan el generador que escribía el `.ico` byte a byte y el módulo que grababa el AppUserModelID en los accesos directos con COM. El proceso sigue fijando su AppUserModelID.
- **Reglas de experiencia** (`pipeline/experience.py`): las expresiones regulares se montan con piezas con nombre (`_NUMBER`, `_RANGE_SEP`, `_UNIT`…) y listas de frases en vez de un único patrón enorme. Se quita el alemán (Arbeitnow está desactivada). `year_mentions` se parte en pasos (`_years`, `_is_other_figure`, `_asks_for_experience`).
- **Validadores**: una función por regla en `cv/validate.py` y `letter/validate.py`; lo común (cifras, años declarados, placeholders) está en `cv/rules.py`. Cada regla recibe el texto ya preparado (`_Text`, `_Sentence`) y devuelve sus violaciones.
- **Funciones largas partidas en pasos con nombre**: importación del CV, huecos del CV maestro, diff, cobertura, preguntas de la entrevista, regla de ubicación y `Collector.run_source`.
- **Listas largas de argumentos agrupadas**: `HttpSettings` (cliente HTTP), `LetterRules` (validador de la carta), `TailorRequest` y `LetterRequest` (lo que pido al generar), `Candidate` (entradas de la adaptación del CV) y `NewProject`.
- **CLI**: `cli.py` (1247 líneas) pasa a ser el paquete `cli/`, con un módulo por grupo de órdenes; las órdenes y opciones no cambian.
- **Sin banco de pruebas de modelos**: `llm bench` y `llm/bench.py` se eliminan. Se usó una vez para elegir el modelo (resultado arriba, Fase 1); el cargador de ofertas de ejemplo pasa a los tests.
- **Ranking sin embeddings**: la similitud CV↔oferta (bge-m3) exigía un segundo modelo, una tabla de vectores (`job_embeddings`, borrada en la migración 0007) y una caché, y aportaba poco frente a la cobertura de skills. Su peso (0,21) se reparte en proporción: skills 0,47 · seniority 0,33 · location 0,14 · language 0,06. El orden entre los factores restantes no cambia; una oferta sin ninguna skill pedida puntúa algo más alto que antes (p. ej. 48 en vez de <40), porque ya no la hunde una similitud baja.
- **Pesos aprendidos con una regla sencilla** (`services/learning.py`): por cada factor, `diferencia` = media en las ofertas que me gustan − media en las que no; `peso` = peso de la config × (1 + 2 × diferencia × n/(n+10)), con un mínimo de 0,02 y normalizado a suma 1. Sustituye a la regresión logística escrita a mano. El `learned_weights.json` antiguo (versión 1) se ignora y se vuelve a entrenar en la siguiente búsqueda.
- **Alertas de correo**: un lector pequeño por web (`LINK_READERS`) en vez de una función con todas las ramas. Comprobado con 73 correos reales: mismas 195 ofertas.
- **Ajuste del CV a una página**: dos tamaños fijos (normal 10,3 pt y compacto `cv_min_font_pt` con espaciado 0,75) y después recorte paso a paso (`TRIM_STEPS`). Antes bajaba la letra de 0,25 en 0,25: ahora un CV que no cabe a tamaño normal pasa directamente al compacto.

## Simplificaciones (2026-12-12)
- **Fuentes retiradas del código**: InfoJobs (no da claves a apps nuevas), Tecnoempleo (su robots.txt veta el feed; sus ofertas llegan por las alertas de correo) y los tableros desactivados sin ofertas junior relevantes: Remotive, Arbeitnow, RemoteOK, Get on Board, Working Nomads y We Work Remotely. Jobicy, el único tablero activo, pasa a `sources/jobicy.py`. Con ellas se van la regla de Get on Board del filtro de Europa y el mecanismo de fuentes «sin verificar» o «descartadas» del registro. Las ofertas que ya estaban en la BD se quedan como están (inactivas).
- **Sin código muerto**: `normalize_tech`, `score_one`, `Backend.reload_config` y `OllamaLLMClient.unload` (Ollama ya descarga el modelo inactivo con `keep_alive`), y la opción `search.seniority_target` del perfil, que nadie leía.
- **`match.py` solo puntúa**: la detección de tecnologías pasa a `pipeline/tech.py` (la usan también el CV, el validador, el resaltado y la UI) y la de idioma a `pipeline/language.py`. Las opciones de `matching` que nunca se ajustaron pasan a constantes del módulo: reparto must-have/nice-to-have (0,75), crédito de skill de formación o parecida (0,5), multiplicadores de oferta genérica (0,85), spam (0,5) y stack a evitar (0,6), y la exclusión de `senior`. Quedan en la configuración los pesos, `use_learned_weights`, `top_n_for_llm_analysis` y `analysis_max_chars`.
- **Utilidades compartidas**: `fold()` (minúsculas sin tildes) tenía cinco copias idénticas y vive en `jobhunter/text.py`; `aware()` pasa a `db/base.py` junto a `utcnow()` y `write_json()` a `services/documents.py`. Las funciones parecidas de los validadores (`_sentences`, `_dedupe`) no se juntan: separan y deduplican de forma distinta.
- **Comprobación**: antes y después de cada cambio se puntuaron las 11 864 ofertas de la BD real sin guardar nada (puntuación, desglose, tecnologías e idioma detectados): resultado idéntico byte a byte.
- `config/app.example.yaml` vuelve a tener finales de línea normales (cada línea acababa en `\r\r\n`).
