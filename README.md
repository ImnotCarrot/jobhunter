# JobHunter

[![CI](https://github.com/ImnotCarrot/jobhunter/actions/workflows/ci.yml/badge.svg)](https://github.com/ImnotCarrot/jobhunter/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB)
![Windows 11](https://img.shields.io/badge/plataforma-Windows%2011-0078D4)
[![Licencia MIT](https://img.shields.io/badge/licencia-MIT-green)](LICENSE)

Asistente de búsqueda de empleo que corre entero en mi PC. Recopila ofertas junior de desarrollo de software de fuentes legítimas, las puntúa según mi perfil y, con un modelo de lenguaje local, adapta mi CV y redacta una carta de presentación para cada oferta **sin inventar nada**: un validador determinista bloquea cualquier dato que no esté en mi CV.

![Bandeja de ofertas con la vista rápida de una oferta](docs/img/bandeja.png)

## Qué hace
- **Recolecta ofertas nuevas** de más de 20 fuentes: ATS con API pública (Greenhouse, Lever, Ashby, Workday, Teamtailor, Personio…), tableros con API o RSS, el portal europeo EURES y agregadores como Adzuna. También lee mis alertas de empleo del correo (IMAP, solo lectura) y acepta ofertas pegadas a mano. Se puede ejecutar dos veces seguidas: no duplica nada.
- **Filtra y puntúa**: reglas de experiencia en español e inglés («sin experiencia», «1-3 años»…), relevancia por puesto y ubicación, análisis de requisitos con el LLM y una puntuación explicada («Cubres 2/4 must-have; te falta: Kubernetes, AWS»). Los pesos se ajustan con mis «me gusta» y «no me gusta».
- **Adapta el CV**: parte de un CV maestro en YAML, el modelo elige qué incluir (solo por id), reordena y, si se lo pido, reformula con el vocabulario de la oferta. Sale un PDF de una página, de una columna y legible por los ATS.
- **Redacta la carta**: borrador, autocrítica, revisión y validación, en el idioma de la oferta. Exporta a PDF y DOCX.
- **Hace el seguimiento** de las candidaturas en un Kanban y guarda la versión exacta del CV y de la carta que envié.

<p>
  <img src="docs/img/documentos.png" alt="CV adaptado en el visor, con el informe de validación" width="49%">
  <img src="docs/img/candidaturas.png" alt="Kanban de candidaturas" width="49%">
</p>

## Por qué lo hice
- Buscando mi primer empleo vi que la mayoría de ofertas «junior» piden 3 años de experiencia o son de otro país. Quería filtrarlas con reglas y datos, no a mano.
- Adaptar el CV a cada oferta lleva tiempo, y un LLM tiende a inventar tecnologías o años de experiencia. El reto era que no pudiera hacerlo: cada frase generada se comprueba contra mi CV y, si no pasa, se vuelve al texto original.
- Mis datos personales no salen de mi máquina: el modelo corre en mi GPU con [Ollama](https://ollama.com) y la app no abre ningún puerto.

## Cómo funciona

```mermaid
flowchart LR
  subgraph Fuentes
    A["APIs de ATS y tableros"]
    R["RSS · EURES · Adzuna"]
    M["Alertas de correo · pegado manual"]
  end
  subgraph Pipeline["Pipeline (idempotente)"]
    N["normalize"] --> D["dedup"] --> F["filtro de experiencia<br/>y relevancia"] --> AN["análisis LLM<br/>(salida estructurada)"] --> S["puntuación<br/>explicada"]
  end
  A & R & M --> N
  S --> U["Bandeja"]
  U -- "elijo una oferta" --> CV["CV adaptado"] --> V{"validador<br/>anti-invención"}
  U --> L["Carta"] --> V
  V -- "pasa" --> P["PDF · DOCX"]
  V -- "no pasa" --> CV
  P --> K["Seguimiento"]
  O[("Ollama<br/>(GPU local)")] -.-> AN & CV & L
```

- **Lo barato primero**: reglas y embeddings antes que el LLM, que solo analiza las ofertas que pasan el filtro y solo redacta los documentos que pido.
- **Una sola cola para la GPU**: todo lo lento (LLM, red, Chromium) va a un único worker y la interfaz solo recibe señales de progreso.
- **CLI y escritorio comparten los servicios**: las vistas Qt no tienen SQL ni llamadas al LLM, solo hablan con una fachada (`ui/backend.py`).

Detalle en [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

![Ficha de una oferta con el desglose de la puntuación y la generación de documentos](docs/img/oferta.png)

## El validador anti-invención
Es la pieza central. Es determinista (no usa el LLM) y compara cada texto generado con los hechos del CV maestro (`facts.json`). Entre otras cosas, comprueba:
- tecnologías que no tengo, o que tengo solo de formación y se presentan como experiencia;
- cifras, fechas, empresas, cargos y títulos que no coinciden con el original;
- «3 años de experiencia», cargos inflados, términos de la oferta atribuidos a un proyecto que no los usó;
- en la carta, además, afirmaciones sobre la empresa que no estén en la oferta, clichés prohibidos y el nombre exacto de la empresa y del puesto.

Tiene tests adversariales con lo que el modelo intentó colar en pruebas reales (Docker o TypeScript atribuidos a un proyecto, «Proficient in…», «estoy terminando el ciclo»…). Las reglas y su porqué están en [docs/DECISIONS.md](docs/DECISIONS.md).

## Stack
| Capa | Tecnología |
|---|---|
| Lenguaje | Python 3.12 · uv |
| Escritorio | PySide6 (Qt Widgets) |
| CLI | Typer · Rich |
| Datos | SQLite · SQLAlchemy 2 · Alembic |
| LLM local | Ollama (generación y embeddings `bge-m3`) · salida estructurada con JSON Schema y Pydantic v2 |
| Documentos | Jinja2 · Playwright (HTML → PDF) · DOCX con OOXML de la librería estándar |
| Red | httpx (caché ETag, reintentos con backoff, ritmo por dominio, robots.txt) · IMAP solo lectura |
| Calidad | pytest · pytest-qt · respx · ruff · GitHub Actions |

## Fuentes de ofertas, con permiso
Solo uso APIs oficiales, JSON y XML públicos de ATS, RSS y entrada manual. Antes de añadir una fuente hago una petición real, leo sus condiciones y su robots.txt, y lo apunto en [docs/JOB_SOURCES.md](docs/JOB_SOURCES.md) (también las que descarté y por qué). LinkedIn, Indeed y Glassdoor no se rastrean nunca: sus ofertas entran por mis alertas de correo o pegando el texto. La app se identifica con su propio User-Agent, respeta los límites de cada sitio y **nunca envía una candidatura sola**.

## Cómo arrancarlo
Está pensada para Windows 11. Necesitas Python 3.12, [uv](https://docs.astral.sh/uv/) y [Ollama](https://ollama.com) con un modelo de generación y `bge-m3`. Yo uso `qwen3.6:35b-a3b` en una Radeon RX 7900 XTX; la elección del modelo con un benchmark propio está en [docs/LLM_LOCAL.md](docs/LLM_LOCAL.md).

```powershell
git clone https://github.com/ImnotCarrot/jobhunter.git
cd jobhunter
.\scripts\setup.ps1          # uv sync, Chromium para los PDF, migraciones y comprobación del entorno
```

Configuración (las plantillas `*.example.*` están en `config/`; las copias reales no van a git):

```powershell
copy config\app.example.yaml config\app.yaml           # modelo, fuentes activas
copy config\profile.example.yaml config\profile.yaml   # tu perfil de búsqueda
copy config\companies.example.yaml config\companies.yaml
copy config\voice.example.md config\voice.md           # tu estilo para las cartas
uv run python -m jobhunter cv import data\input\cv.pdf # tu CV en PDF → data/master_cv.yaml (revísalo)
uv run python -m jobhunter doctor                      # Ollama, GPU, modelo, Chromium y BD
```

Uso:

```powershell
.\scripts\run.ps1                                   # aplicación de escritorio
.\scripts\jh.ps1 jobs search                        # recolectar, analizar y puntuar
.\scripts\jh.ps1 jobs rank --top 20
.\scripts\jh.ps1 cv tailor <id> --mode full         # → data/output/<id>/cv.pdf
.\scripts\jh.ps1 letter generate <id> --note "..."  # → letter.pdf y letter.docx
```

Comandos principales (`.\scripts\jh.ps1` es un atajo de `uv run python -m jobhunter`):

| Comando | Qué hace |
|---|---|
| `jobs fetch` / `jobs search` | Recolecta ofertas / correo + recolectar + analizar + puntuar |
| `jobs list --new --seniority junior,unknown` | Lista las ofertas nuevas de mi nivel |
| `jobs analyze [--new]` / `jobs rank --top 20` | Análisis con el LLM y ranking |
| `jobs rate <id> like\|dislike` / `jobs weights show\|train\|reset` | Valoraciones y pesos aprendidos del ranking |
| `jobs pending` | Correo + análisis de todo lo pendiente + puntuación |
| `jobs import-mail` | Importa mis alertas de empleo del buzón (IMAP, solo lectura) |
| `jobs add --url/--text` / `jobs complete <id>` | Alta manual de una oferta / completar una descripción recortada |
| `cv tailor <id> [--mode light\|full] [--lang es\|en] [--note "..."]` | CV adaptado → `data/output/<id>/` |
| `letter generate <id> [--note "..."]` / `letter export <id>` | Carta → `letter.md`, `letter.pdf`, `letter.docx` |
| `sources discover "<empresa>" [--site URL]` / `sources add` / `sources prune` | Buscar, guardar o retirar empresas con ATS público |
| `runs list` / `doctor` | Ejecuciones de la recolección / comprobación del entorno |

Scripts: `run.ps1` (app de escritorio), `setup.ps1`, `schedule.ps1 -Install|-Status|-Remove` (búsqueda programada), `digest.ps1` (resumen diario), `backup.ps1` y `shortcut.ps1`.

Uso `uv run python -m …` en vez de los ejecutables de uv porque Smart App Control de Windows los bloquea ([DECISIONS.md](docs/DECISIONS.md)).

## Tests
```powershell
uv run python -m pytest     # más de 700 tests, sin red y sin Ollama
uv run ruff check .
```
Las fuentes se prueban con respuestas reales grabadas y saneadas, el LLM con un cliente falso y la interfaz con `pytest-qt` en modo offscreen. El CI ejecuta lint y tests en Windows en cada push y pull request.

## Cómo lo construí
Por fases, de la 0 (esqueleto, configuración y base de datos) a la 8 (alertas de correo, notificaciones y pesos aprendidos). Cada fase empezaba con un plan y terminaba con tests y pruebas con datos reales (ofertas reales y Ollama). Unas reglas fijas guiaron todo el proyecto: cero invención en el CV y la carta, solo fuentes legítimas y los datos personales sin salir del equipo.

Cada decisión técnica, con sus alternativas, lo que falló con datos reales y cómo se corrigió, está en [`docs/DECISIONS.md`](docs/DECISIONS.md).

## Estructura
```
src/jobhunter/
├── sources/     una fuente por módulo + cliente HTTP común
├── pipeline/    normalize, dedup, filtros, análisis y puntuación
├── llm/         cliente Ollama, salida estructurada, caché, benchmark
├── cv/          CV maestro, adaptación, validador y render a PDF
├── letter/      generación, validación y exportación de la carta
├── services/    lógica compartida por la CLI y la app
├── ui/          PySide6: vistas, worker y fachada
└── prompts/     plantillas de prompts versionadas
tests/           pytest, con fixtures grabadas
docs/            arquitectura, fuentes, CV, carta, LLM y decisiones
scripts/         instalación, lanzadores y tareas programadas (PowerShell)
```

## Licencia
El código tiene licencia [MIT](LICENSE). La fuente Carlito que se incrusta en los PDF tiene licencia SIL OFL ([`OFL.txt`](src/jobhunter/cv/templates/fonts/OFL.txt)). Las ofertas siguen siendo de quien las publica: la app las guarda solo para uso personal y no las redistribuye.
