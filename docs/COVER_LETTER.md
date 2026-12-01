# Cover letter

## Objetivo
Una carta breve, específica y creíble para cada oferta, en mi voz, sin inventar nada. Para un perfil junior, lo que convence es: motivación concreta, proyectos reales, capacidad de aprender y encaje con el stack de la oferta.

## Entradas
- Oferta (título, empresa, descripción, requisitos analizados).
- CV maestro y el **CV ya adaptado** a esa oferta (la carta debe ser coherente con él).
- `config/voice.md`: mi estilo (tono, frases que uso/evito, 1–2 cartas mías de ejemplo si las tengo).
- Nota opcional por oferta (`--note`): algo que yo sepa de la empresa, nombre del recruiter, por qué me interesa.

## Estructura (200–300 palabras, 3–4 párrafos)
1. **Apertura**: puesto exacto + empresa + una razón concreta de interés (solo de la oferta o de mi nota).
2. **Encaje técnico**: 2–3 puntos de la oferta emparejados con proyectos/FCT/estudios reales míos, con detalle verificable.
3. **Valor y actitud**: cómo aprendo, trabajo en equipo, ganas de crecer — apoyado en un hecho, no en adjetivos.
4. **Cierre**: disponibilidad y llamada a la acción sencilla. Sin florituras.

## Reglas
- **Cero invención** sobre mí (mismo validador de hechos que el CV) y **sobre la empresa**: solo se pueden usar datos que aparezcan en la oferta o en mi nota. Si no hay nada específico de la empresa, se escribe un interés honesto y genérico sobre el puesto y el stack, sin inventar admiración por "su cultura innovadora".
- Nombre de empresa y título del puesto **exactos** como en la oferta.
- Saludo con nombre si lo tengo; si no, uno neutro y natural ("Hola, equipo de selección de X").
- Idioma = el de la oferta. Registro profesional pero cercano.
- Lista de clichés prohibidos (configurable): "apasionado/a", "dinámico/a", "proactivo/a", "me considero la persona idónea", "equipo joven y dinámico", "empresa líder en el sector", etc.
- Sin repetir el CV: la carta explica el porqué, no lista tecnologías.
- Sin placeholders sin resolver.

## Pipeline `letter generate <job_id>`
1. Reunir contexto (oferta, CV adaptado, voz, nota).
2. **Borrador** con el LLM.
3. **Autocrítica** (segunda llamada): comprobar longitud, clichés, afirmaciones sin respaldo, nombres exactos; proponer correcciones.
4. **Revisión** final aplicando la crítica.
5. **Validación determinista** (facts + longitud + placeholders + nombres). Si falla, reintento con feedback (máx. 2) y, si persiste, avisar con las frases problemáticas marcadas.
6. Exportar: `letter.md` (editable), `letter.pdf` y `letter.docx` con el mismo estilo que el CV (cabecera con mis datos, fecha, destinatario).
7. En la app de escritorio (Documentos → Editar carta): editar el texto, regenerar con una nota ("más corta", "menciona mi proyecto X") y ver la validación.

## `config/voice.md`
Plantilla con: tono deseado, 5 frases típicas mías, 5 cosas que nunca diría, y 1–2 ejemplos de cartas/mensajes míos. Se inyecta en el prompt como guía de estilo.

## Uso (Fase 6)
- `jobhunter letter generate <job_id> [--note "..."] [--lang es|en] [--tone "..."] [--mode light|full]` → `data/output/<id>/letter.md`, `letter.json`, `letter_report.json` y, si pasa la validación, `letter.pdf` y `letter.docx`. Si no hay CV adaptado para esa oferta (o está en otro idioma), lo genera antes (`--mode` se usa solo entonces).
- Si la validación falla, no hay PDF/DOCX: edita `letter.md` (frases marcadas `⟦…⟧`) y ejecuta `jobhunter letter export <job_id>`. En el texto editado a mano las violaciones son avisos.
- Configuración en `config/app.yaml` → `letter` (longitud, tolerancia, temperaturas, clichés, umbral de `company_claim`, tono por defecto) y `config/profile.yaml` → `candidate.availability`. Las frases entre comillas de «Cosas que nunca diría» en `config/voice.md` se añaden a los clichés prohibidos.
- Reglas del validador: ver `docs/DECISIONS.md` (Fase 6).
