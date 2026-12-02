# LLM local

## Hardware
Ryzen 7 7800X3D · 32 GB RAM · Radeon RX 7900 XTX (24 GB VRAM) · Windows 11. Ollama soporta la 7900 XTX en Windows. Con 24 GB se pueden usar modelos de ~27–32B cuantizados a Q4.

## Modelos candidatos (verificar tags exactos antes de usarlos)
Los modelos cambian cada pocas semanas. **No asumas nombres de tags**: consulta `ollama list`, la API de Ollama y ollama.com/library.

| Rol | Candidatos (mediados de 2026) | Notas |
|---|---|---|
| Generación principal (CV, carta, análisis) | Qwen3.6 27B · Gemma 4 31B · Qwen3.6 35B-A3B (MoE, muy rápido) | Probar los tres con `jobhunter llm bench` y elegir con datos |
| Embeddings | bge-m3 (multilingüe, bueno en español) | Alternativa: multilingual-e5 |

## Parámetros a respetar
- **Fija `num_ctx` explícitamente** (empieza en 8192; sube a 16384 solo si hace falta). El valor por defecto de Ollama es pequeño y trunca el prompt en silencio. Más contexto = más VRAM por la KV cache.
- `temperature` baja (0.1–0.3) para extracción y CV; algo mayor (0.5–0.7) para la carta.
- **Salida estructurada**: usa el parámetro `format` de Ollama con el JSON Schema del modelo Pydantic y valida siempre la respuesta; reintenta con el error de validación como feedback (máx. 2 reintentos).
- Modelos con modo "thinking": desactívalo en extracción/JSON (más lento y no aporta); decide con el benchmark si ayuda en la redacción.
- `keep_alive` razonable para no recargar el modelo entre llamadas; descargarlo tras inactividad para liberar la GPU.
- Un modelo de generación cargado a la vez; el de embeddings es pequeño y puede coexistir.
- Análisis en paralelo (opcional): `OLLAMA_NUM_PARALLEL=3` (variable de usuario + reiniciar Ollama) y `matching.analysis_workers: 3`. Medido con `qwen3.6:35b-a3b`: 3 peticiones a la vez ≈ 1,4× más rápido que en serie, y el modelo sigue 100 % en VRAM (22 GB con `num_ctx` 8192). Sin la variable, Ollama las serializa y no se gana nada.

## Comprobaciones en `jobhunter doctor`
- Ollama responde en `http://localhost:11434`.
- El modelo configurado está descargado.
- **La GPU se está usando**: tras una llamada de prueba, `/api/ps` debe mostrar el modelo en VRAM (`size_vram` ≈ tamaño total). Si va a CPU, avisar y remitir a la documentación de Ollama sobre ROCm/Vulkan en Windows y a actualizar el driver de AMD Adrenalin.

## Benchmark (`jobhunter llm bench`)
Ejecutar sobre las ofertas de `tests/fixtures/jobs/` y mi CV maestro, para cada modelo candidato:
1. % de respuestas JSON válidas a la primera.
2. % que pasa el validador anti-invención.
3. Tokens/s y latencia por tarea.
4. Muestra de salidas lado a lado en un informe Markdown para que yo puntúe la calidad de redacción.
Guardar resultado y decisión en `docs/DECISIONS.md`.

## Prompts
- Viven en `src/jobhunter/prompts/*.md.j2`, con una cabecera `version:`.
- Reglas comunes: instrucciones claras y cortas, ejemplos mínimos, "si un dato no está en el contexto, no lo inventes", salida solo en el esquema pedido.
- La caché `llm_cache` evita recalcular lo mismo.
