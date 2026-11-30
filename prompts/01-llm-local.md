# Fase 1 — Capa LLM local

```
Modo plan. Lee CLAUDE.md y docs/LLM_LOCAL.md. Implementa la Fase 1: capa de acceso al LLM local.

Objetivos:
1. src/jobhunter/llm/client.py sobre Ollama:
   - `generate_structured(schema: type[BaseModel], system: str, user: str, *, task: str, temperature=None) -> BaseModel` usando el parámetro `format` con el JSON Schema; validación Pydantic; hasta 2 reintentos pasando el error de validación al modelo como feedback.
   - `generate_text(...)` para la redacción libre.
   - `embed(texts: list[str]) -> list[list[float]]` con el modelo de embeddings configurado, por lotes.
   - num_ctx, temperature y keep_alive tomados de config/app.yaml. Manejo de "thinking" configurable por tarea (desactivado por defecto en extracción).
   - Timeouts, errores claros si Ollama no está o falta el modelo.
   - Métricas por llamada (tokens in/out, latencia, tokens/s) en logs, sin contenido personal.
2. Caché en la tabla `llm_cache` (clave = hash de modelo+prompt+schema+parámetros).
3. Plantillas de prompt en src/jobhunter/prompts/*.md.j2 con cabecera `version:` y un cargador que devuelva (texto, versión).
4. Interfaz `LLMClient` (Protocol) y un `FakeLLMClient` para tests; ningún test debe necesitar Ollama.
5. Cola de trabajos LLM de un solo worker (asyncio) con estado consultable (lo usará la web).
6. Comando `jobhunter llm bench`:
   - Crea en tests/fixtures/jobs/ 10 ofertas sintéticas realistas (mezcla ES/EN, junior/mid/senior, remoto/presencial, con y sin ruido) y un CV maestro de ejemplo en tests/fixtures/master_cv.example.yaml (ficticio).
   - Para cada modelo candidato (parámetro `--models a,b,c`), ejecuta extracción de requisitos y mide: % de JSON válido a la primera, tokens/s, latencia. Genera un informe Markdown en data/output/bench/.
   - Lista los modelos que haya instalados (`ollama list`) y NO asumas nombres de tags: verifícalos.

Criterios: tests pasan con FakeLLMClient; `jobhunter llm bench` funciona con mi Ollama real; `doctor` confirma que la GPU se usa. Al terminar, resume el informe del benchmark, recomiéndame un modelo y registra la decisión en docs/DECISIONS.md. Actualiza docs/STATUS.md.
```
