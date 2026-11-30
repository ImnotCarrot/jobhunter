# Fase 8 (opcional) — Más fuentes, alertas y notificaciones

```
Modo plan. Lee CLAUDE.md y docs/JOB_SOURCES.md. Propón y luego implementa, en este orden y solo lo que apruebe:

1. Lectura por IMAP de MIS PROPIAS alertas de empleo (LinkedIn, InfoJobs, etc.): carpeta/etiqueta configurable, credenciales en .env (contraseña de aplicación), solo lectura, extracción de título/empresa/enlace/ubicación de esos emails y alta en la fuente Manual. Sin scrapear ninguna web.
2. Resumen diario: notificación de escritorio de Windows (toast) o mensaje de Telegram con las N mejores ofertas nuevas.
3. Más fuentes verificadas (Jooble, InfoJobs si procede, tableros españoles con RSS/API pública) y mejoras en `sources discover`.
4. Ajuste de pesos del ranking usando mi feedback like/dislike (algo simple y explicable, p. ej. regresión logística sobre el desglose de la puntuación).

Para cada punto: plan breve, tests, y documenta en docs/DECISIONS.md. Actualiza docs/STATUS.md.
```
