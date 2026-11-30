"""Similitud CV maestro ↔ oferta con embeddings (bge-m3 por defecto).

- El CV se trocea por unidades con sentido (resumen, cada experiencia técnica, cada proyecto,
  skills, formación); sus vectores se cachean en `llm_cache`.
- La oferta se embebe una vez (título + descripción recortada) y se guarda en
  `job_embeddings` junto al hash del texto: si la oferta cambia, se recalcula.
- Similitud = media de los 2 trozos del CV más parecidos (más estable que el máximo).
"""

from __future__ import annotations

import hashlib
import json
import math
from array import array
from collections.abc import Iterable, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobhunter.cv.schema import MasterCV, is_technical
from jobhunter.db.base import utcnow
from jobhunter.db.models import Job, JobEmbedding
from jobhunter.llm.base import LLMClient
from jobhunter.llm.cache import LLMCache, cache_key

TOP_K = 2


def pack(vec: Sequence[float]) -> bytes:
    return array("f", vec).tobytes()


def unpack(blob: bytes) -> list[float]:
    a = array("f")
    a.frombytes(blob)
    return a.tolist()


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        raise ValueError("vectores de distinta dimensión")
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def similarity(job_vec: Sequence[float], cv_vecs: Iterable[Sequence[float]]) -> float:
    sims = sorted((cosine(job_vec, v) for v in cv_vecs), reverse=True)
    if not sims:
        raise ValueError("CV sin trozos")
    top = sims[:TOP_K]
    return round(sum(top) / len(top), 6)


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def job_text(job: Job, max_chars: int) -> str:
    desc = (job.description_text or "").strip()[:max_chars]
    return f"{job.title}\n{desc}".strip()


def cv_chunks(cv: MasterCV) -> list[str]:
    """Trozos del CV con sentido propio. Las experiencias no técnicas se omiten."""
    chunks: list[str] = []
    if cv.basics.label:
        chunks.append(cv.basics.label)
    chunks += [s.text for s in cv.summary_variants if s.text.strip()]
    for e in cv.experience:
        if not is_technical(e):
            continue
        bullets = "\n".join(f"- {b.text}" for b in e.bullets)
        chunks.append(f"{e.role} en {e.company}\n{bullets}".strip())
    for p in cv.projects:
        bullets = "\n".join(f"- {b.text}" for b in p.bullets)
        tech = ", ".join(p.tech)
        chunks.append(f"Proyecto {p.name}: {p.description}\n{bullets}\n{tech}".strip())
    skills = "; ".join(
        f"{g.category}: {', '.join(i.name for i in g.items)}" for g in cv.skills if g.items
    )
    if skills:
        chunks.append(f"Skills: {skills}")
    for ed in cv.education:
        chunks.append(f"{ed.degree} — {ed.institution}")
    return [c for c in chunks if c.strip()]


def embed_cv(
    client: LLMClient, model: str, chunks: list[str], cache: LLMCache | None = None
) -> list[list[float]]:
    """Vectores de los trozos del CV, con caché en `llm_cache` (clave: modelo + texto)."""
    keys = [cache_key(kind="embed", model=model, text=c) for c in chunks]
    out: list[list[float] | None] = [None] * len(chunks)
    if cache is not None:
        for i, k in enumerate(keys):
            hit = cache.get(k)
            if hit is not None:
                out[i] = json.loads(hit)
    missing = [i for i, v in enumerate(out) if v is None]
    if missing:
        vecs = client.embed([chunks[i] for i in missing])
        for i, v in zip(missing, vecs, strict=True):
            out[i] = list(v)
            if cache is not None:
                cache.put(keys[i], json.dumps(out[i]))
    return [v for v in out if v is not None]


def ensure_job_embeddings(
    s: Session, client: LLMClient, model: str, jobs: list[Job], max_chars: int
) -> dict[int, list[float]]:
    """Vector de cada oferta: reutiliza el guardado si el texto no cambió; calcula el resto."""
    ids = [j.id for j in jobs]
    stored = {
        e.job_id: e
        for e in s.scalars(
            select(JobEmbedding).where(JobEmbedding.model == model, JobEmbedding.job_id.in_(ids))
        )
    }
    result: dict[int, list[float]] = {}
    todo: list[tuple[Job, str, str]] = []
    for j in jobs:
        text = job_text(j, max_chars)
        h = text_hash(text)
        row = stored.get(j.id)
        if row is not None and row.text_hash == h:
            result[j.id] = unpack(row.vector)
        else:
            todo.append((j, text, h))
    if todo:
        vecs = client.embed([t for _, t, _ in todo])
        for (j, _, h), v in zip(todo, vecs, strict=True):
            row = stored.get(j.id)
            if row is None:
                row = JobEmbedding(job_id=j.id, model=model)
                s.add(row)
            row.vector = pack(v)
            row.text_hash = h
            row.created_at = utcnow()
            # Se guarda el vector tal como queda en float32: misma similitud ahora y luego.
            result[j.id] = unpack(row.vector)
    return result
