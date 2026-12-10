# Cómo se construyó JobHunter con Claude Code

Este es el kit con el que arranqué el proyecto (antes se llamaba `LEEME.md`): las reglas de `CLAUDE.md`, las especificaciones de `docs/` y un encargo por fase en esta carpeta. Cada fase se hizo en una sesión, empezando en modo plan, y lo que salió de cada una está en [`docs/STATUS.md`](../docs/STATUS.md) y [`docs/DECISIONS.md`](../docs/DECISIONS.md). Para instalar y usar la app, ve al [README](../README.md).

## 1. Requisitos previos (PowerShell)
```powershell
winget install Git.Git
winget install astral-sh.uv
winget install Ollama.Ollama
```
Instala también **Claude Code** siguiendo la documentación oficial (docs.claude.com) y actualiza el driver AMD Adrenalin.

Modelos: Ollama ya soporta tu 7900 XTX en Windows. Descarga el de embeddings y uno o dos candidatos de generación. **Comprueba el tag exacto en ollama.com/library** (los nombres cambian); la Fase 1 los verifica y compara con un benchmark.
```powershell
ollama pull bge-m3
# candidatos (verifica el tag): Qwen3.6 27B, Gemma 4 31B, Qwen3.6 35B-A3B
```

## 2. Preparar la carpeta
1. Crea una carpeta, p. ej. `C:\dev\jobhunter`, y copia dentro **todo este paquete** (respetando carpetas).
2. Crea `data\input\` y copia tu CV como `data\input\cv.pdf`.
3. Copia y rellena:
   - `config\profile.example.yaml` → `config\profile.yaml`
   - `config\app.example.yaml` → `config\app.yaml`
   - `config\voice.example.md` → `config\voice.md` (antes de la Fase 6)
   - `config\companies.example.yaml` → `config\companies.yaml`
4. Abre PowerShell en la carpeta y ejecuta `claude`.

## 3. Orden de trabajo
| Fase | Archivo | Resultado |
|---|---|---|
| 0 | `prompts/00-bootstrap.md` | Proyecto, BD, `doctor` |
| 1 | `prompts/01-llm-local.md` | LLM local + benchmark para elegir modelo |
| 2 | `prompts/02-cv-maestro.md` | Tu CV en YAML estructurado |
| 3 | `prompts/03-recoleccion-ofertas.md` | **Ofertas nuevas, sin duplicados** |
| 4 | `prompts/04-analisis-y-ranking.md` | Ranking explicado |
| 5 | `prompts/05-adaptacion-cv.md` | **CV adaptado en PDF** |
| 6 | `prompts/06-cover-letter.md` | **Carta por empresa** |
| 7 | `prompts/07-interfaz-web.md` | Interfaz y seguimiento |
| 8–9 | opcionales | Extras y autocandidatura asistida |

Si quieres ver resultados útiles cuanto antes: 0 → 1 → 2 → 3 ya te da recolección real; 4 → 5 → 6 te da los documentos.

## 4. Consejos para trabajar con Claude Code
- **Una fase por sesión.** Haz `/clear` entre fases; `CLAUDE.md` y `docs/STATUS.md` le dan el contexto.
- Empieza cada fase en **modo plan** (Mayús+Tab) y revisa el plan antes de aprobarlo.
- Pide siempre que **pruebe con datos reales** (ofertas y Ollama), no solo con tests.
- Haz commit al cerrar cada fase; si algo se rompe, vuelves atrás.
- Revisa tú mismo el CV maestro (Fase 2) y las primeras cartas (Fase 6): es lo que firmas con tu nombre.
- Los endpoints y nombres de modelos de los documentos vienen de memoria o de búsquedas recientes y pueden haber cambiado: `CLAUDE.md` ya obliga a verificarlos.

## 5. Contenido
```
CLAUDE.md                 ← lo lee Claude Code automáticamente
prompts/README.md         ← este archivo
docs/                     ← especificaciones (arquitectura, fuentes, CV, carta, LLM, estado, decisiones)
prompts/                  ← un prompt por fase, listos para pegar
config/                   ← plantillas de configuración
```
