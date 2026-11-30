# Fase 4 — Análisis y ranking de ofertas

```
Modo plan. Lee CLAUDE.md, docs/ARCHITECTURE.md y docs/LLM_LOCAL.md. Implementa la Fase 4.

Objetivos:
1. `pipeline/analyze.py`: con el LLM local y salida estructurada, extrae de cada oferta un `JobRequirements`: tecnologías must-have y nice-to-have, años de experiencia pedidos, idiomas y nivel, modalidad, salario si aparece, responsabilidades clave, palabras clave ATS, y una señal de ruido (oferta genérica/spam). Solo se analizan con LLM las ofertas que pasan el filtro duro, hasta `top_n_for_llm_analysis`. Cachea resultados.
2. `pipeline/match.py`: puntuación 0–100 explicable, en orden de coste:
   - Filtros duros (ubicación/modalidad, idioma, ofertas inactivas, `roles_exclude_title`).
   - Solapamiento de skills entre requisitos y `facts.json`/CV maestro (con alias), separando must-have de nice-to-have.
   - Similitud por embeddings (CV maestro troceado vs oferta), con almacenamiento en `job_embeddings`.
   - Ajuste de seniority, ubicación, idioma, salario.
   - Pesos configurables en config/app.yaml. Guarda `score_breakdown` con texto legible ("Cubres 4/6 must-have; te falta: Docker, AWS").
3. Feedback: `jobhunter jobs rate <id> like|dislike` y guardar en la BD (preparado para ajustar pesos más adelante, sin implementar aprendizaje todavía).
4. CLI: `jobhunter jobs analyze [--new]`, `jobhunter jobs rank --top 20` (tabla con puntuación, empresa, título, motivo corto).
5. Tests con FakeLLMClient y fixtures; test de que la puntuación es determinista dado el mismo input.

Criterios: sobre las ofertas reales recolectadas, `jobs rank` produce un top coherente; revisamos juntos 10 ofertas y ajustamos pesos/filtros si algo no cuadra. Actualiza docs/STATUS.md.
```
