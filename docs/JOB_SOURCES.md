# Fuentes de ofertas

Objetivo: ofertas **nuevas** de desarrollo de software **junior** (España y remoto), por vías estables y permitidas.

> **Todos los endpoints de abajo vienen de memoria y pueden haber cambiado.** Antes de implementar cada fuente: haz una petición real, comprueba el formato de respuesta, lee sus términos de uso, y anota el resultado en la tabla de estado.

## Tabla de estado (mantener actualizada)
| Fuente | Tipo | Requiere clave | Verificada (fecha) | Estado |
|---|---|---|---|---|
| Manual (pegar URL/texto) | entrada del usuario | no | — | pendiente |
| Greenhouse | ATS JSON público | no | 2026-11-30 (endpoint vivo, sin `?content=true`) | pendiente de implementar |
| Lever | ATS JSON público | no | 2026-11-30 (endpoint vivo) | pendiente de implementar |
| Ashby | ATS JSON público | no | 2026-11-30 (endpoint vivo) | pendiente de implementar |
| Recruitee / SmartRecruiters | ATS público | no | 2026-11-30 (endpoints responden; ninguna empresa de la lista los usa) | pendiente |
| Workable / Personio | ATS público | no | — | pendiente |
| Adzuna (ES) | agregador API | sí (gratuita) | — | pendiente |
| Jooble | agregador API | sí | — | pendiente |
| InfoJobs | API oficial | sí (registro de app, OAuth) | — | pendiente (comprobar si el acceso sigue abierto) |
| Remotive, Arbeitnow, RemoteOK | tableros remotos | no | — | pendiente |

## Endpoints de partida (a verificar)
- Greenhouse: `https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true`
- Lever: `https://api.lever.co/v0/postings/{company}?mode=json`
- Ashby: `https://api.ashbyhq.com/posting-api/job-board/{board}`
- Recruitee: `https://{company}.recruitee.com/api/offers/`
- Personio: `https://{company}.jobs.personio.de/xml`
- SmartRecruiters: `https://api.smartrecruiters.com/v1/companies/{id}/postings`
- Adzuna: `https://api.adzuna.com/v1/api/jobs/es/search/{page}?app_id=…&app_key=…&what=…&where=…`
- Remotive: `https://remotive.com/api/remote-jobs?category=software-dev`
- Arbeitnow: `https://www.arbeitnow.com/api/job-board-api`

## Fuentes excluidas (no implementar)
LinkedIn, Indeed, Glassdoor: sus términos prohíben la automatización y pueden bloquear mi cuenta. Para ofertas que encuentre ahí uso la **fuente Manual**.

## Fuente "Manual" (importante)
Yo pego una URL o el texto de una oferta (CLI y web). La app la normaliza, la analiza y la trata igual que cualquier otra. Si la URL es de una página pública sin restricciones, intentar extraer el texto (respetando robots.txt); si no, pedirme que pegue el texto.

## Empresas con ATS (`config/companies.yaml`)
Lista editable de empresas tecnológicas que me interesan, con su proveedor ATS y slug. **No inventes slugs.** Implementa `jobhunter sources discover "<empresa>"`, que prueba variantes del nombre contra cada ATS y me muestra cuáles responden con ofertas, para que yo confirme antes de guardarlas.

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

## Filtro junior (`pipeline/junior_filter.py`)
Primero reglas, el LLM solo en casos ambiguos.
- Positivo: junior, jr, trainee, graduate, entry level, becario/a, prácticas, "recién titulado", "sin experiencia", "0-2 años", "1 año".
- Negativo en título: senior, sr, lead, staff, principal, head of, manager, arquitecto.
- Negativo en texto: "3+ años", "5 años de experiencia", etc. (regex ES/EN, configurable con `max_years_required`).
- Resultado: `seniority` ∈ {junior, mid, senior, unknown} y motivo. Las `unknown` se muestran aparte, no se descartan.

## Perfil de búsqueda
Se define en `config/profile.yaml` (roles, stack preferido, ubicaciones, modalidades, idiomas). Las fuentes lo usan para construir sus consultas.

## Ideas posteriores (opcionales)
- Leer mis propias alertas de email (LinkedIn, InfoJobs…) por IMAP: me llega la oferta sin scrapear nada.
- Resumen diario por notificación de escritorio o Telegram.
