# Fase 3 — Recolección de ofertas (la prioridad nº 1)

> Antes: copia `config/profile.example.yaml` a `config/profile.yaml` y rellénalo. Regístrate (gratis) en Adzuna si quieres usarla y pon las claves en `.env`.

```
Modo plan. Lee CLAUDE.md y docs/JOB_SOURCES.md. Implementa la Fase 3: recolección de ofertas nuevas.

Antes de escribir código de cada fuente, haz una petición real al endpoint (curl/httpx o búsqueda web), comprueba que sigue vivo y cómo es la respuesta, lee brevemente sus términos de uso y actualiza la tabla de estado de docs/JOB_SOURCES.md. Si una fuente ya no funciona o no es legítima, descártala y dímelo.

Objetivos:
1. Framework de fuentes: `sources/base.py` (Protocol `JobSource`, `RawJob`), registro de fuentes, cliente HTTP común (httpx, timeouts, backoff, User-Agent identificable, rate limit por dominio, ETag/If-Modified-Since cuando se pueda, robots.txt para HTML).
2. Fuentes, por este orden, solo las que verifiques:
   a) Manual: `jobhunter jobs add --url <url>` y `--text` / stdin. Si la URL no permite extracción legítima, pídeme el texto.
   b) ATS públicos: Greenhouse, Lever, Ashby (y Workable/Recruitee/Personio/SmartRecruiters si quedan verificados), leyendo config/companies.yaml.
   c) Agregadores/tableros: Adzuna (ES), Remotive, Arbeitnow (y Jooble/InfoJobs solo si la API es accesible).
   d) `jobhunter sources discover "<empresa>"`: prueba variantes de slug contra cada ATS y me muestra cuáles devuelven ofertas, para que yo confirme antes de añadirlas a companies.yaml.
3. Pipeline: `normalize` (texto limpio desde HTML, ubicación, tipo de remoto, fecha) → `dedup` (canonical_url, dedup_key, similitud difusa entre fuentes) → `junior_filter` (reglas ES/EN según docs/JOB_SOURCES.md; seniority = junior/mid/senior/unknown con motivo) → guardado con `first_seen_at`/`last_seen_at`. Ofertas que desaparecen N ejecuciones → `is_active=false`.
4. CLI: `jobhunter jobs fetch [--source X]`, `jobhunter jobs list --new --since 24h --seniority junior,unknown`, `jobhunter jobs show <id>`, `jobhunter runs list`.
5. Programación en Windows: `scripts/schedule.ps1` que cree/borre una tarea de Programador de tareas (schtasks) que ejecute `jobhunter jobs fetch` cada X horas según config/app.yaml. Sin procesos residentes.
6. Tests: fixtures con respuestas grabadas de cada fuente (sin datos sensibles), tests de normalización, dedup (misma oferta en 2 fuentes, tracking params), filtro junior (casos ES/EN, "3+ años", "recién titulado") e idempotencia (2ª ejecución = 0 nuevas).

Criterios: `jobhunter jobs fetch` trae ofertas reales de al menos 3 fuentes verificadas; ejecutarlo dos veces seguidas no duplica nada; un fallo de una fuente no tumba las demás y queda registrado en `runs`. Muéstrame los números de la primera ejecución real (traídas / nuevas / junior / unknown). Actualiza docs/JOB_SOURCES.md, docs/STATUS.md y docs/DECISIONS.md.
```
