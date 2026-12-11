# LLM local

## Hardware
Ryzen 7 7800X3D · 32 GB RAM · Radeon RX 7900 XTX (24 GB VRAM) · Windows 11. Ollama soporta la 7900 XTX en Windows. Con 24 GB se pueden usar modelos de ~27–32B cuantizados a Q4.

## Modelos candidatos (verificar tags exactos antes de usarlos)
Los modelos cambian cada pocas semanas. **No se asumen nombres de tags**: se consultan `ollama list`, la API de Ollama y ollama.com/library.

| Rol | Candidatos (mediados de 2026) | Notas |
|---|---|---|
| Generación principal (CV, carta, análisis) | Qwen3.6 27B · Gemma 4 31B · Qwen3.6 35B-A3B (MoE, muy rápido) | Se compararon los tres el 2026-11-30 (ver DECISIONS) |
| Embeddings | bge-m3 (multilingüe, bueno en español) | Alternativa: multilingual-e5 |

## Parámetros a respetar
- **`num_ctx` fijado explícitamente** (8192; 16384 solo si hace falta). El valor por defecto de Ollama es pequeño y trunca el prompt en silencio. Más contexto = más VRAM por la KV cache.
- `temperature` baja (0.1–0.3) para extracción y CV; algo mayor (0.5–0.7) para la carta.
- **Salida estructurada**: parámetro `format` de Ollama con el JSON Schema del modelo Pydantic, validación de cada respuesta y reintento con el error de validación como feedback (máx. 2 reintentos).
- Modelos con modo "thinking": desactivado en extracción/JSON (más lento y no aporta); en la redacción se decide por tarea (`llm.think`).
- `keep_alive` razonable para no recargar el modelo entre llamadas; descargarlo tras inactividad para liberar la GPU.
- Un modelo de generación cargado a la vez; el de embeddings es pequeño y puede coexistir.

## Comprobaciones en `jobhunter doctor`
- Ollama responde en `http://localhost:11434`.
- El modelo configurado está descargado.
- **La GPU se está usando**: tras una llamada de prueba, `/api/ps` debe mostrar el modelo en VRAM (`size_vram` ≈ tamaño total). Si va a CPU, avisar y remitir a la documentación de Ollama sobre ROCm/Vulkan en Windows y a actualizar el driver de AMD Adrenalin.

## Elección del modelo
El 2026-11-30 se compararon los candidatos con un banco de pruebas propio (JSON válido, validador, velocidad). El resultado está en `docs/DECISIONS.md`. Ese banco se retiró el 2026-12-11: para cambiar de modelo, se prueba con unas cuantas ofertas reales (`jobs analyze --id N --force`, `cv tailor`, `letter generate`).

## Prompts
- Viven en `src/jobhunter/prompts/*.md.j2`, con una cabecera `version:`.
- Reglas comunes: instrucciones claras y cortas, ejemplos mínimos, "si un dato no está en el contexto, no lo inventes", salida solo en el esquema pedido.
- La caché `llm_cache` evita recalcular lo mismo.
