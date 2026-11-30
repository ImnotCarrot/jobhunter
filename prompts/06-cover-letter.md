# Fase 6 — Cover letter personalizada

> Antes: copia `config/voice.example.md` a `config/voice.md` y rellénalo (idealmente con 1–2 textos tuyos).

```
Modo plan. Lee CLAUDE.md y docs/COVER_LETTER.md (es la especificación; síguela). Implementa la Fase 6.

Objetivos:
1. `letter/generate.py`: pipeline borrador → autocrítica → revisión → validación, usando el CV ya adaptado a esa oferta, el análisis de la oferta, config/voice.md y una nota opcional por oferta.
2. Prompts versionados en src/jobhunter/prompts/ (borrador, crítica, revisión). Lista configurable de clichés prohibidos. Regla estricta: sobre la empresa solo se usa lo que diga la oferta o mi nota; nunca inventar datos de la empresa.
3. `letter/validate.py`: facts sobre mí (mismo motor que el CV), nombres exactos de empresa y puesto, longitud 200–300 palabras (configurable), sin placeholders, sin clichés. Informe con las frases problemáticas.
4. Exportación: letter.md, letter.pdf y letter.docx (python-docx; justifica la dependencia) con el estilo del CV.
5. CLI: `jobhunter letter generate <job_id> [--note "..."] [--lang es|en] [--tone ...]`; si no existe un CV adaptado para esa oferta, lo genera antes.
6. Tests con FakeLLM: detección de datos inventados sobre la empresa, nombre de empresa incorrecto, cliché, longitud, placeholders.

Criterios: genero cartas para 3 ofertas; cada una menciona detalles reales de la oferta y proyectos míos verificables, suena a mí y pasa el validador. Muéstrame las 3 para dar feedback y ajustar prompts. Actualiza docs/STATUS.md.
```
