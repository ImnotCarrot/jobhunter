# Fase 7 — Interfaz web y seguimiento

```
Modo plan. Lee CLAUDE.md y docs/ARCHITECTURE.md. Implementa la Fase 7: interfaz web local.

Requisitos técnicos: FastAPI + Jinja2 + HTMX, estilo sobrio con un CSS ligero incluido en el repo (sin depender de CDN), solo en 127.0.0.1, sin JS pesado. Los routers solo llaman a los servicios que ya existen (la lógica no vive en la web). Las tareas LLM van a la cola de un solo worker con progreso visible (polling/HTMX o SSE).

Pantallas:
1. **Bandeja**: ofertas nuevas ordenadas por puntuación; filtros (fuente, seniority, remoto, fecha, empresa, estado); acciones rápidas (me interesa / descartar / like / dislike); contador de nuevas desde mi última visita.
2. **Detalle de oferta**: descripción, requisitos analizados, desglose de puntuación (qué cubro y qué me falta), enlace a la oferta original, notas, y botones "Generar CV" y "Generar carta" (con selector light/full e idioma, y campo de nota).
3. **Documentos**: vista previa del PDF, diff frente al CV maestro, informe de validación con las violaciones, edición manual del texto de la carta y de bullets (con revalidación como aviso), regenerar con una indicación, descargar PDF/DOCX.
4. **Candidaturas**: tabla o kanban por estado (new, interesting, preparing, ready, applied, interview, offer, rejected, discarded), con qué versión de CV y carta se envió y fechas; recordatorio de ofertas "applied" sin novedades tras X días.
5. **Fuentes y ejecuciones**: estado de cada fuente, última ejecución, errores, botón "Buscar ahora", añadir oferta manual (URL o texto).
6. **Ajustes/Doctor**: resultado de `doctor`, modelo activo, edición del perfil de búsqueda.

Criterios: `.\scripts\run.ps1` abre la app; puedo ir de oferta nueva → CV → carta → marcar como "ready" sin tocar la terminal; tests de los routers con TestClient; accesibilidad básica (teclado, contraste). Actualiza docs/STATUS.md.
```
