# Fase 9 (opcional) — Autocandidatura asistida

> Hazla solo cuando las fases 3–7 funcionen bien. Es la parte más frágil y más delicada.

```
Modo plan. Lee CLAUDE.md. Implementa un asistente de candidatura SEMIAUTOMÁTICO con estas reglas inquebrantables:

- Jamás se envía nada sin que yo pulse "Enviar" por cada candidatura, tras ver una captura del formulario ya relleno. Modo `dry-run` por defecto.
- No resolver captchas, no crear cuentas, no eludir protecciones, no usar LinkedIn/Indeed/Glassdoor. Si aparece un captcha, login o algo inesperado, se detiene y me avisa.
- Solo adaptadores para formularios estándar de ATS (Greenhouse, Lever, Ashby) en sus URLs públicas de candidatura. Para el resto: abrir la URL y mostrarme el CV y la carta listos para subir a mano.

Objetivos:
1. Playwright (Chromium visible, perfil persistente en data/browser_profile/) con un adaptador por ATS que rellene datos personales desde config/profile.yaml, suba el CV adaptado y la carta, y deje el formulario listo.
2. Preguntas personalizadas del formulario: el LLM propone borradores usando SOLO hechos del CV maestro/perfil; yo las reviso y apruebo una a una; se pasan por el validador de hechos.
3. Registro en `applications` con la versión exacta de CV/carta, capturas y fecha; estado `applied` solo tras mi confirmación.
4. Límite diario configurable y pausa mínima entre candidaturas.
5. Tests con páginas HTML de formulario simuladas (fixtures locales); no pruebes contra webs reales sin mi permiso explícito.

Criterios: en dry-run relleno un formulario real de una oferta que yo elija y me detengo antes de enviar; nada se envía sin mi clic. Actualiza docs/STATUS.md.
```
