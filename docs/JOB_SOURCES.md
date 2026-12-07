# Fuentes de ofertas

Objetivo: ofertas **nuevas** de desarrollo de software **junior** (España y remoto), por vías estables y permitidas.

> Los endpoints cambian. Antes de implementar o reactivar una fuente: haz una petición real, comprueba el formato de respuesta, lee sus términos de uso, y anota el resultado en la tabla de estado.

## Tabla de estado (mantener actualizada)
Todas verificadas el **2026-11-30** con una petición real (User-Agent `JobHunter/0.1 …`).

| Fuente | Tipo | Clave | Resultado de la verificación | Estado |
|---|---|---|---|---|
| Manual (URL/texto) | entrada del usuario | no | JSON-LD `JobPosting` o texto principal; respeta robots.txt; LinkedIn/Indeed/Glassdoor/InfoJobs → pide el texto | **implementada** |
| Greenhouse | ATS JSON público | no | 200 JSON + ETag. `content=true` funciona; la descripción llega HTML-escapada. Docs: los GET son públicos, solo el POST de candidatura requiere auth | **implementada** (14 empresas) |
| Lever | ATS JSON público | no | 200 JSON (lista) + ETag. `workplaceType`, `country`, `createdAt` en ms | **implementada** (3 empresas) |
| Ashby | ATS JSON público | no | 200 JSON + ETag. API pública documentada (developers.ashbyhq.com). `workplaceType` más fiable que `isRemote` | **implementada** (6 empresas) |
| Recruitee | ATS JSON público | no | 200 JSON (probado con `bunq`). Campos `remote/hybrid/on_site`, `experience_code` | **implementada** (sin empresas aún) |
| Workable | ATS JSON público | no | `apply.workable.com/api/v1/widget/accounts/{cuenta}?details=true` → 200 JSON (probado con `huggingface`). 404 si la cuenta no existe. robots.txt sin Disallow | **implementada** (sin empresas aún) |
| Personio | ATS XML público | no | `{empresa}.jobs.personio.de/xml` → 200 XML `workzag-jobs` (probado con `personio`, `ottonova`); 404 HTML si no existe. Trae `seniority` (entry-level/experienced) | **implementada** (sin empresas aún) |
| SmartRecruiters | ATS JSON público | no | 200 JSON (probado con `BoschGroup`, `ServiceNow`); cualquier id responde 200 con `totalFound: 0`. El listado no trae descripción → detalle `/postings/{id}` solo de las nuevas (máx. 60/ejecución) | **implementada** (sin empresas aún) |
| Remotive | tablero remoto | no | 200 JSON. Aviso legal en la respuesta: atribuir y enlazar a Remotive, **máx. ~4 peticiones/día**, retraso de 24 h, no redistribuir. Solo 15 ofertas en `software-dev` ese día | **implementada**, intervalo mínimo 6 h |
| Arbeitnow | tablero/agregador | no | 200 JSON, 300 por página, `X-RateLimit-Limit: 50`. "API gratuita, no abusar". Casi todo Alemania. Añade un pie promocional aleatorio a cada descripción (se elimina) | implementada; **desactivada el 2026-12-05** (3369 ofertas, 5 junior relevantes) |
| RemoteOK | tablero remoto | no | 200 JSON; el 1.er elemento es el aviso legal (enlazar y citar Remote OK). ~100 últimas ofertas, sobre todo EE. UU. | **implementada** |
| Get on Board | tablero ES/LatAm, API v0 | no | 2026-12-01: 200 JSON (`/api/v0/categories/programming/jobs`, JSON:API con `expand=["company","seniority"]`, 100 por página). robots.txt: `*` permitido (veta a rastreadores de IA concretos; la app es un cliente personal y local, sin entrenamiento). Casi todo LatAm; trae `seniority` (Junior/Semi Senior/Senior) y modalidad | **implementada** (`getonbrd`, 2 páginas) |
| Jobicy | tablero remoto, API | no | 2026-12-01: 200 JSON (`/api/jobs?geo=spain\|anywhere&industry=dev&count=100`; el endpoint v2 antiguo avisa de migración). Aviso legal: **citar a Jobicy con enlace directo** y que «aplicar» lleve a la URL original. `jobLevel` («Entry-Level, Junior») | **implementada** (`jobicy`, scopes spain y anywhere) |
| Working Nomads | tablero remoto, JSON | no | 2026-12-01: 200 JSON (`/api/exposed_jobs/`, ~36 ofertas, se filtra `Development`). robots.txt sin restricciones. Sin nivel de seniority | **implementada** (`workingnomads`) |
| We Work Remotely | tablero remoto, RSS | no | 2026-12-01: 200 RSS (`/categories/remote-programming-jobs.rss`, 25 ofertas). robots.txt permite todo salvo zonas privadas. Título «Empresa: Puesto» | **implementada** (`weworkremotely`) |
| Himalayas | tablero remoto, API | no | 2026-12-01: 200 JSON, 119 330 ofertas de todas las áreas (sanidad, etc.) con paginación por cursor | **descartada**: sin filtro útil para desarrollo junior; mucho volumen y ruido |
| Tecnoempleo | tablero ES, RSS | no | 2026-12-03: `/alertas-empleo-rss.php` → 200 RSS, pero robots.txt lo veta. 2026-12-05: **excepción personal** del usuario (ver DECISIONS); la sesión no pudo volver a leerlo para grabar una respuesta real | **implementada sin verificar** (`tecnoempleo`, parser RSS genérico); no activada. Sus ofertas llegan por las alertas de correo y se completan copiando a mano |
| Adzuna (ES) | agregador API | sí (gratuita) | 2026-12-02: 200 JSON con claves (`results[]`, `count`); descripción recortada (~500 car.), `redirect_url` a la ficha de Adzuna, sin seniority ni modalidad. Primera pasada: 502 traídas, 413 nuevas, 223 relevantes; segunda: 0 nuevas | **implementada** (`adzuna`, 6 consultas × 2 páginas de 50, últimos 30 días) |
| Jooble | agregador API | sí (por formulario) | 2026-12-03: `POST jooble.org/api/{clave}` → 200 JSON (`totalCount`, `jobs[]`). La clave solo cubre `jooble.org` (sobre todo EE. UU.): con `location: Spain`, 14 ofertas para «developer»; «España»/«Madrid» → 0; `es.jooble.org` → 403. Fragmento de ~300 car. Cupo: 100 peticiones/día. Primera pasada: 20 nuevas, 6 relevantes | **implementada** (`jooble`, 4 consultas × 2 páginas máx., intervalo 6 h) |
| InfoJobs | API oficial | sí (app: Client ID + secret) | 2026-12-03: 401 sin claves. 2026-12-05: el portal de desarrolladores responde, pero **no concede claves a apps nuevas** (comprobado por el usuario) | **descartada** (`sources/infojobs.py` se conserva); usar alertas por email |
| Teamtailor | ATS RSS público | no | 2026-12-03: `{empresa}.teamtailor.com/jobs.rss` → 200 RSS (probado con `seedtag`, `paack`, `civitatis`, `pccomponentes`, `knowmadmood`, `odilo`: 148 ofertas); 404 si no existe. robots.txt de `*` no veta el feed (`Content-Signal: ai-train=no, ai-input=yes`). 100 ofertas por defecto; `per_page` y `offset` funcionan. Primera pasada: 196 ofertas, 48 relevantes, 10 junior/unknown; segunda: 0 nuevas | **implementada** (`teamtailor`, 5 empresas) |
| Workday | ATS, JSON de la web de empleo | no | 2026-12-03: `POST {host}/wday/cxs/{tenant}/{site}/jobs` → 200 JSON y detalle con `jobDescription`. 2026-12-05: Santander (`santander.wd3/SantanderCareers`), BBVA (`bbva.wd3/BBVA`), Iberdrola (`iberdrola.wd3/Iberdrola`), Amadeus (`amadeus.wd502/jobs`); robots.txt de cada sitio permite `/{site}/`. No documentada; **429 ya a 3 s entre peticiones**. 2026-12-07: con 429 la recolección parecía colgada (reintentos × búsquedas × detalles × empresas): un 429 ya no se reintenta y corta la fuente en esa ejecución; detalle solo de ofertas en España/remoto/ubicación ambigua | **implementada** (`workday`, 4 empresas; 5 s entre peticiones, 2 ejecuciones/día) |
| Factorial | HTML | no | 2026-12-03: sin feed JSON/XML/RSS (`jobs.rss` y `job_postings.json` → 404); solo `sitemap.xml` y fichas HTML. `factorial.factorialhr.es/robots.txt` → `Disallow: /` | **descartada** |
| EURES | API de búsqueda del portal europeo (SEPE y servicios autonómicos) | no | 2026-12-05: `POST europa.eu/eures/api/jv-searchengine/public/jv-search/search` → 200 JSON (`numberRecords`, `jvs[]` con título, descripción, `locationMap` NUTS). Sin clave; robots.txt de europa.eu no veta `/eures/`. Búsqueda en todo el texto = mucho ruido; solo título: ~20-70 ofertas/mes por palabra. Primera pasada: 150 traídas, 130 nuevas, 22 relevantes (1 junior); segunda: 0 nuevas | **implementada** (`eures`, 8 palabras en el título, último mes) |
| Capgemini | API de su web para clientes automáticos | no | 2026-12-03: `/wp-json/llm/v1/jobs?country_code=es-es` → 200 JSON (58 ofertas) y detalle con texto completo. robots.txt: `Allow: /wp-json/llm/v1/`. Condiciones §6: copia para uso personal y no comercial. Primera pasada: 58 traídas, 56 nuevas, 1 relevante; segunda: 0 nuevas | **implementada** (`capgemini`, solo España) |
| Amazon | web de empleo propia | — | 2026-12-03: `amazon.jobs/en/search.json` → 200 JSON, pero las condiciones enlazadas desde amazon.jobs (atoz.amazon/conditions-of-use) prohíben recoger ofertas y usar robots | **descartada** (alertas por email o Manual) |
| NTT DATA EMEAL | portal Salesforce | — | 2026-12-03: sitemap de ofertas (4577 URL), pero las fichas solo se pintan con JavaScript; sin API pública ni condiciones legibles | **no implementada** |

Uso personal: se guarda siempre la URL original de la oferta y la fuente, y no se redistribuye nada.

## Endpoints en uso
- Greenhouse: `https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true`
- Lever: `https://api.lever.co/v0/postings/{company}?mode=json`
- Ashby: `https://api.ashbyhq.com/posting-api/job-board/{board}`
- Recruitee: `https://{company}.recruitee.com/api/offers/`
- Workable: `https://apply.workable.com/api/v1/widget/accounts/{account}?details=true`
- Personio: `https://{company}.jobs.personio.de/xml` (oferta: `/job/{id}`)
- SmartRecruiters: `https://api.smartrecruiters.com/v1/companies/{id}/postings?limit=100&offset=N` y `/postings/{postingId}`
- Teamtailor: `https://{company}.teamtailor.com/jobs.rss?per_page=100&offset=N`
- InfoJobs: `https://api.infojobs.net/api/9/offer?q=…&sinceDate=_15_DAYS&maxResults=50` y `/api/7/offer/{id}` (HTTP Basic)
- Remotive: `https://remotive.com/api/remote-jobs?category=software-dev`
- Arbeitnow: `https://www.arbeitnow.com/api/job-board-api?page=N`
- RemoteOK: `https://remoteok.com/api`
- Get on Board: `https://www.getonbrd.com/api/v0/categories/programming/jobs?per_page=100&page=N&expand=["company","seniority"]`
- Jobicy: `https://jobicy.com/api/jobs?count=100&geo=spain|anywhere&industry=dev`
- Working Nomads: `https://www.workingnomads.com/api/exposed_jobs/`
- We Work Remotely: `https://weworkremotely.com/categories/remote-programming-jobs.rss`
- Adzuna: `https://api.adzuna.com/v1/api/jobs/es/search/{page}?app_id=…&app_key=…&what=…&results_per_page=50&max_days_old=30&sort_by=date`
- Capgemini: `https://www.capgemini.com/wp-json/llm/v1/jobs?country_code=es-es&page=N&size=50` y `/jobs/{id}`
- Jooble: `POST https://jooble.org/api/{clave}` con `{"keywords", "location": "Spain", "page"}`
- EURES: `POST https://europa.eu/eures/api/jv-searchengine/public/jv-search/search` (`keywords[].specificSearchCode: TITLE`, `locationCodes: ["es"]`, `publicationPeriod: LAST_MONTH`)
- Workday: `POST https://{tenant}.{wdN}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs` y `GET …/wday/cxs/{tenant}/{site}{externalPath}`
- Tecnoempleo (sin verificar): `https://www.tecnoempleo.com/alertas-empleo-rss.php`

## Cómo se recolecta (Fase 3)
- `jobhunter jobs fetch [--source X]`. Una fila en `runs` por fuente con `status` (ok/partial/failed/skipped), `stats` y `errors`. Un fallo de una fuente, de una empresa o de una oferta concreta se registra y no detiene el resto.
- Fuentes de ATS y Remotive devuelven el listado completo: una oferta que no aparece en `deactivate_after_missing_runs` (3) ejecuciones correctas de su empresa pasa a `is_active=false`. Si la empresa falla o el listado se recortó, no cuenta como ausencia. Agregadores paginados (Arbeitnow, RemoteOK): se inactivan tras `stale_after_days` (30) sin verse.
- `jobs list` por defecto muestra solo ofertas activas, **relevantes** para el perfil (rol de desarrollo + ubicación España/`onsite_cities`/remoto compatible) y sin duplicados. `--all`, `--inactive` y `--duplicates` amplían.
- `jobs reclassify` recalcula seniority y relevancia tras cambiar `config/profile.yaml`.
- Programación: `.\scripts\schedule.ps1 -Install` (cada `collection.schedule_hours` horas).

## Límite geográfico
Solo Europa (`search.locations.europe_only`). Algunas APIs no traen ubicación (Get on Board, Arbeitnow, RemoteOK): `pipeline/geo.py` la deduce del texto. Es una marca de relevancia, no un borrado: `jobs list --all` enseña el motivo («la descripción exige estar en «chile» (fuera de Europa)»).

## Descripciones recortadas (Adzuna)
Verificado el 2026-12-03 con peticiones reales:
- La búsqueda de la API entrega 500 caracteres. El detalle oficial `jobs/es/ad/{adref}` responde 200 con **el mismo recorte**; la documentación avisa de que solo da un fragmento.
- `www.adzuna.es` responde **403 (CloudFront)** a nuestro User-Agent, también en `robots.txt`: no se rastrea ni se disfraza el cliente.

Solución: captura asistida. Al abrir la ficha, la app abre la oferta en mi navegador, copia con Ctrl+A y Ctrl+C, reconoce el texto (debe contener el recorte), quita menús y pie, lo guarda, reanaliza y repuntúa. CLI: `jobs complete <id> [--file F] [--force]`. La recolección posterior no pisa la descripción completada. Sirve igual para las alertas de correo sin descripción.

Jooble (2026-12-05): bloqueó el autocompletado y `jooble.org/robots.txt` prohíbe `/desc/` y `?ckey=`. La app no abre sus fichas: se abren desde la cabecera y se copian a mano. Sus fragmentos empiezan a mitad del texto, así que la captura retrocede hasta la línea del puesto.

## Fuentes excluidas (no implementar)
LinkedIn, Indeed, Glassdoor: sus términos prohíben la automatización y pueden bloquear mi cuenta. Para ofertas que encuentre ahí uso la **fuente Manual** con el texto pegado (`jobs add --text`). `jobs add --url` tampoco descarga páginas de esos dominios ni de InfoJobs (que tiene API oficial).

## Fuente "Manual" (importante)
Yo pego una URL o el texto de una oferta (CLI y web). La app la normaliza, la analiza y la trata igual que cualquier otra. Si la URL es de una página pública sin restricciones, intentar extraer el texto (respetando robots.txt); si no, pedirme que pegue el texto.

## Empresas con ATS (`config/companies.yaml`)
Lista editable de empresas tecnológicas que me interesan, con su proveedor ATS y slug (Workday: `tenant.wdN/site`, sacado de su web de empleo; `sources discover` no lo adivina). `sources prune [--days 30] [--apply]` propone retirar las que no dan ofertas de tu nivel. **No inventes slugs.** `jobhunter sources discover "<empresa>" [--site https://empresa.com]` prueba variantes del nombre y, con `--site`, los enlaces a ATS de su web de empleo (robots.txt; no sigue ningún enlace), y `sources add` (o el botón «Buscar empresa…» de la app) lo guarda tras confirmar. Antes: prueba variantes del nombre contra cada ATS y me muestra cuáles responden con ofertas, para que yo confirme antes de guardarlas.

## Contrato de una fuente (`sources/base.py`)
```python
class JobSource(Protocol):
    name: str
    def fetch(self) -> Iterable[RawJob]: ...   # solo E/S y parseo; sin lógica de negocio
```
`RawJob` → `normalize()` → `Job`. Cada fuente tiene tests con respuestas grabadas (fixtures sin datos sensibles).

## Buenas prácticas HTTP
httpx con timeouts, reintentos con backoff exponencial, `User-Agent` identificable, caché con ETag/If-Modified-Since cuando exista, límite de peticiones por dominio, comprobación de robots.txt para cualquier HTML, y registro de cada ejecución en `runs`.

## Deduplicación
1. `canonical_url` (quitar utm_*, fragmentos, parámetros de tracking).
2. `dedup_key` = hash(empresa normalizada + título normalizado + ciudad/remoto).
3. Similitud difusa del texto (p. ej. `rapidfuzz`) para detectar la misma oferta en dos fuentes.
4. Si una oferta desaparece de su fuente en N ejecuciones → `is_active = false` (no borrar).

## Filtro de experiencia (`pipeline/experience.py` + `junior_filter.py`)
Solo reglas (ES/EN), sin LLM. Valores de `seniority`:

| Texto de la oferta | Valor | En la app |
|---|---|---|
| Pide 2 años o más, o un rango cuyo límite superior llega a 2 («1-3 años», «+2 años», «24 meses») | `senior` | descartada: oculta |
| Pide 1 año («1 year», «12 meses»; también «0-1 años», y 18 meses) | `mid` | Mid |
| Dice expresamente que no hace falta («sin experiencia», «primer empleo», «no experience required»), o sin años exigidos dice «junior», «entry level», «recién titulado», «becario», «beca»/«prácticas», «intern» o «trainee» | `junior` | Junior |
| No lo menciona, o pide menos de un año | `unknown` | Sin especificar |

- La descripción manda sobre el título. El título solo decide si la descripción calla: sus años, su «sin experiencia», su «junior»/«graduate» o un «senior»/«lead»/«arquitecto» (descartada). «Mentorizarás a perfiles junior» o «de junior a senior» no cuentan.
- No cuentan: requisitos opcionales («valorable», apartado «nice to have»), apartado de beneficios, contratos y estudios («contrato de 2 años»), ni lo que la empresa dice de sí misma.
- El umbral es `search.max_years_required` (1). La pista de nivel del ATS y el `seniority` del LLM ya no etiquetan ni descartan.
- Las descartadas se ven eligiendo «Descartada (exp.)» en el filtro de la Bandeja o con `jobs list --all`.
- Tras cambiar reglas: `jobs reclassify` y `jobs rank`.

## Perfil de búsqueda
Se define en `config/profile.yaml` (roles, stack preferido, ubicaciones, modalidades, idiomas). Las fuentes lo usan para construir sus consultas.

## Alertas de email (Fase 8)
Lectura IMAP de solo lectura de mis propias alertas (`mail_alerts` en app.yaml, `jobs import-mail`; reconoce enlaces de LinkedIn, InfoJobs, Indeed y Tecnoempleo): se da de alta título, empresa, enlace y ubicación en la fuente Manual sin abrir ningún enlace. Ver DECISIONS (8.1). Estas ofertas cuentan como recortadas: se completan desde la ficha copiando la página a mano (Indeed, InfoJobs, LinkedIn, Glassdoor, Jooble y Tecnoempleo nunca se abren ni se teclean solas; ver DECISIONS, 2026-12-07). «Analizar pendientes» (`jobs pending`) importa el correo, analiza todas las pendientes y puntúa. Enlaces de InfoJobs: van por un redirector cifrado (`link.infobz.infojobs.net/ls/click?upn=…`); con una alerta real hay que comprobar si se reconocen.

## Ideas posteriores (opcionales)
- Resumen diario por Telegram (el de escritorio ya existe).
