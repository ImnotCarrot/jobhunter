"""`jobhunter llm bench`: compara modelos de generación con datos.

Para cada modelo candidato (verificado contra `ollama list`):
1. Lo carga (tras descargar el anterior) y mide carga y % en VRAM (`/api/ps`).
2. Extracción de requisitos sobre las ofertas sintéticas de tests/fixtures/jobs/: % de JSON
   válido a la primera y tras reintentos, latencia, tokens/s, precisión de campos frente a
   `expected`, recall de skills obligatorias y "skills ancladas" (las extraídas que aparecen
   en el texto; indicador de invención hasta que exista el validador de la Fase 5).
3. (Opcional) Redacción breve (fit_summary) con y sin thinking, para puntuar a mano.

Solo usa fixtures ficticias: el informe no contiene datos personales.
"""

from __future__ import annotations

import contextlib
import json
import math
import statistics
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from rapidfuzz import fuzz

from jobhunter.config import LLMConfig
from jobhunter.llm.client import OllamaLLMClient
from jobhunter.llm.errors import LLMError, OllamaUnavailableError
from jobhunter.pipeline.requirements import JobRequirements, extract_requirements
from jobhunter.prompts import render_prompt

GROUNDED_THRESHOLD = 90
RECALL_THRESHOLD = 85
FIELDS = ("seniority", "remote_type", "offer_language", "min_years")


class BenchError(Exception):
    pass


# --------------------------------------------------------------------------- fixtures


@dataclass
class JobFixture:
    id: str
    text: str
    expected: dict[str, Any]
    noise: bool = False


def _split_front_matter(raw: str, name: str) -> tuple[dict[str, Any], str]:
    raw = raw.replace("\r\n", "\n")
    if not raw.startswith("---\n"):
        raise BenchError(f"{name}: falta el front-matter YAML")
    end = raw.index("\n---\n", 4)
    return yaml.safe_load(raw[4:end]) or {}, raw[end + 5 :].strip()


def load_job_fixtures(jobs_dir: Path) -> list[JobFixture]:
    files = sorted(jobs_dir.glob("*.md"))
    if not files:
        raise BenchError(f"No hay ofertas de ejemplo en {jobs_dir}")
    out = []
    for f in files:
        meta, text = _split_front_matter(f.read_text(encoding="utf-8"), f.name)
        out.append(
            JobFixture(
                id=meta.get("id", f.stem),
                text=text,
                expected=meta.get("expected") or {},
                noise=bool(meta.get("noise", False)),
            )
        )
    return out


# --------------------------------------------------------------------------- métricas


def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def skill_grounded(skill: str, text: str) -> bool:
    """¿Aparece la skill (aprox.) en el texto de la oferta?"""
    s, t = _norm(skill), _norm(text)
    return bool(s) and (s in t or fuzz.partial_ratio(s, t) >= GROUNDED_THRESHOLD)


def skill_recalled(expected: str, extracted: list[str]) -> bool:
    e = _norm(expected)
    for x in extracted:
        n = _norm(x)
        if e == n or e in n.split() or fuzz.ratio(e, n) >= RECALL_THRESHOLD:
            return True
        if e in n and len(e) >= 3:
            return True
    return False


def score_fields(req: JobRequirements, expected: dict[str, Any]) -> dict[str, bool]:
    actual = {
        "seniority": req.seniority,
        "remote_type": req.remote_type,
        "offer_language": req.offer_language,
        "min_years": req.min_years_experience,
    }
    out = {}
    for f in FIELDS:
        if f not in expected:
            continue
        exp = expected[f]
        out[f] = actual[f] in exp if isinstance(exp, list) else actual[f] == exp
    return out


def p95(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)]


@dataclass
class ExtractionRun:
    job_id: str
    run: int
    ok: bool
    valid_first_try: bool
    attempts: int
    latency_s: float
    tokens_per_s: float
    prompt_tokens: int
    completion_tokens: int
    fields: dict[str, bool] = field(default_factory=dict)
    skills_total: int = 0
    skills_grounded: int = 0
    ungrounded: list[str] = field(default_factory=list)
    must_expected: int = 0
    must_recalled: int = 0
    output: dict[str, Any] | None = None
    error: str | None = None


@dataclass
class WritingSample:
    job_id: str
    think: bool
    text: str = ""
    latency_s: float = 0.0
    tokens_per_s: float = 0.0
    completion_tokens: int = 0
    error: str | None = None


@dataclass
class ModelResult:
    model: str
    capabilities: list[str] = field(default_factory=list)
    load_s: float = 0.0
    size_gb: float = 0.0
    vram_ratio: float | None = None
    extractions: list[ExtractionRun] = field(default_factory=list)
    writing: list[WritingSample] = field(default_factory=list)
    error: str | None = None

    def summary(self) -> dict[str, float]:
        ex = self.extractions
        n = len(ex) or 1
        ok = [e for e in ex if e.ok]
        field_checks = [v for e in ok for v in e.fields.values()]
        skills_total = sum(e.skills_total for e in ok)
        must_exp = sum(e.must_expected for e in ok)
        lat = [e.latency_s for e in ok]
        tps = [e.tokens_per_s for e in ok if e.tokens_per_s > 0]
        return {
            "n": len(ex),
            "valid_first_pct": 100 * sum(e.valid_first_try for e in ex) / n,
            "valid_final_pct": 100 * len(ok) / n,
            "field_acc_pct": 100 * sum(field_checks) / len(field_checks) if field_checks else 0,
            "grounded_pct": (
                100 * sum(e.skills_grounded for e in ok) / skills_total if skills_total else 0
            ),
            "must_recall_pct": (
                100 * sum(e.must_recalled for e in ok) / must_exp if must_exp else 0
            ),
            "latency_mean_s": statistics.fmean(lat) if lat else 0,
            "latency_p95_s": p95(lat),
            "tokens_per_s": statistics.fmean(tps) if tps else 0,
            "completion_tokens_mean": (
                statistics.fmean(e.completion_tokens for e in ok) if ok else 0
            ),
            "prompt_tokens_mean": statistics.fmean(e.prompt_tokens for e in ok) if ok else 0,
        }

    def field_accuracy(self) -> dict[str, float]:
        out = {}
        for f in FIELDS:
            vals = [e.fields[f] for e in self.extractions if e.ok and f in e.fields]
            out[f] = 100 * sum(vals) / len(vals) if vals else 0.0
        return out


@dataclass
class BenchReport:
    started_at: str
    host: str
    num_ctx: int
    temperature_extract: float
    temperature_write: float
    runs: int
    installed: list[str]
    jobs: list[str]
    results: list[ModelResult] = field(default_factory=list)


# --------------------------------------------------------------------------- ejecución


def _norm_tag(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


def resolve_models(client: OllamaLLMClient, requested: list[str] | None) -> list[str]:
    """Verifica los modelos pedidos contra `ollama list`; sin lista, usa los de generación."""
    installed = client.list_models()
    by_norm = {_norm_tag(m): m for m in installed}
    if requested:
        missing = [m for m in requested if _norm_tag(m) not in by_norm]
        if missing:
            raise BenchError(
                f"Modelos no instalados: {', '.join(missing)}. "
                f"Instalados: {', '.join(installed) or 'ninguno'}. "
                "Acción: `ollama pull <tag>` o corrige --models."
            )
        return [by_norm[_norm_tag(m)] for m in requested]
    chosen = []
    for m in installed:
        caps = client.capabilities(m)
        if "completion" in caps and "embedding" not in caps:
            chosen.append(m)
    if not chosen:
        raise BenchError("No hay modelos de generación instalados. Acción: `ollama pull <tag>`.")
    return chosen


def _run_extraction(client: OllamaLLMClient, job: JobFixture, run: int) -> ExtractionRun:
    try:
        req = extract_requirements(client, job.text, use_cache=False)
        error = None
    except OllamaUnavailableError:
        raise
    except LLMError as exc:
        req, error = None, str(exc)
    m = client.last_metrics
    er = ExtractionRun(
        job_id=job.id,
        run=run,
        ok=req is not None,
        valid_first_try=bool(m and m.valid_first_try and req is not None),
        attempts=m.attempts if m else 0,
        latency_s=m.latency_s if m else 0.0,
        tokens_per_s=m.tokens_per_s if m else 0.0,
        prompt_tokens=m.prompt_tokens if m else 0,
        completion_tokens=m.completion_tokens if m else 0,
        error=error,
    )
    if req is None:
        return er
    er.output = req.model_dump()
    er.fields = score_fields(req, job.expected)
    skills = [*req.must_have_skills, *req.nice_to_have_skills]
    er.skills_total = len(skills)
    er.ungrounded = [s for s in skills if not skill_grounded(s, job.text)]
    er.skills_grounded = er.skills_total - len(er.ungrounded)
    must_expected = job.expected.get("must_skills") or []
    er.must_expected = len(must_expected)
    er.must_recalled = sum(skill_recalled(s, skills) for s in must_expected)
    return er


def _writing_jobs(jobs: list[JobFixture]) -> list[JobFixture]:
    picked = []
    for lang in ("es", "en"):
        for j in jobs:
            e = j.expected
            if e.get("offer_language") == lang and e.get("seniority") == "junior":
                picked.append(j)
                break
    return picked


def _run_writing(
    client: OllamaLLMClient, job: JobFixture, cv_yaml: str, think: bool
) -> WritingSample:
    lang = "español" if job.expected.get("offer_language") == "es" else "inglés"
    system = render_prompt("fit_summary.system", language=lang).text
    user = render_prompt("fit_summary.user", cv_yaml=cv_yaml, job_text=job.text).text
    sample = WritingSample(job_id=job.id, think=think)
    try:
        sample.text = client.generate_text(
            system, user, task="fit_summary", think=think, use_cache=False
        )
    except OllamaUnavailableError:
        raise
    except LLMError as exc:
        sample.error = str(exc)
        return sample
    m = client.last_metrics
    if m:
        sample.latency_s = m.latency_s
        sample.tokens_per_s = m.tokens_per_s
        sample.completion_tokens = m.completion_tokens
    return sample


def run_bench(
    config: LLMConfig,
    *,
    models: list[str] | None,
    jobs_dir: Path,
    cv_path: Path,
    runs: int = 1,
    writing: bool = True,
    ollama_client: Any | None = None,
    progress: Callable[[str], None] = lambda _msg: None,
) -> BenchReport:
    jobs = load_job_fixtures(jobs_dir)
    cv_yaml = cv_path.read_text(encoding="utf-8") if writing else ""
    admin = OllamaLLMClient(config, ollama_client=ollama_client)
    installed = admin.list_models()
    chosen = resolve_models(admin, models)
    report = BenchReport(
        started_at=datetime.now().isoformat(timespec="seconds"),
        host=config.host,
        num_ctx=config.num_ctx,
        temperature_extract=config.temperature_extract,
        temperature_write=config.temperature_write,
        runs=runs,
        installed=installed,
        jobs=[j.id for j in jobs],
    )

    previous: str | None = None
    for model in chosen:
        if previous:
            with contextlib.suppress(LLMError):
                admin.unload(previous)  # un modelo de generación en GPU a la vez
        previous = model
        result = ModelResult(model=model, capabilities=admin.capabilities(model))
        report.results.append(result)
        client = OllamaLLMClient(config, ollama_client=ollama_client, model=model)

        progress(f"{model}: cargando…")
        try:
            client.generate_text(
                "Responde solo con la palabra: ok", "ok", task="warmup", think=False,
                use_cache=False, temperature=0,
            )  # fmt: skip
        except OllamaUnavailableError:
            raise
        except LLMError as exc:
            result.error = f"no se pudo cargar: {exc}"
            progress(f"{model}: {result.error}")
            continue
        result.load_s = client.last_metrics.load_s if client.last_metrics else 0.0
        entry = next(
            (p for p in admin.ps() if _norm_tag(p.model or "") == _norm_tag(model)), None
        )
        if entry is not None and entry.size:
            result.size_gb = entry.size / 1024**3
            result.vram_ratio = (entry.size_vram or 0) / entry.size

        for run in range(1, runs + 1):
            for i, job in enumerate(jobs, 1):
                progress(f"{model}: extracción {i}/{len(jobs)} (pasada {run}/{runs})")
                result.extractions.append(_run_extraction(client, job, run))

        if writing:
            thinks = [False, True] if "thinking" in result.capabilities else [False]
            for job in _writing_jobs(jobs):
                for think in thinks:
                    progress(f"{model}: redacción {job.id} (thinking={'sí' if think else 'no'})")
                    result.writing.append(_run_writing(client, job, cv_yaml, think))
    return report


# --------------------------------------------------------------------------- informe


def _f(v: float, nd: int = 1) -> str:
    return f"{v:.{nd}f}"


def render_markdown(report: BenchReport) -> str:
    L: list[str] = []
    L.append(f"# Benchmark LLM — {report.started_at}\n")
    L.append(
        f"Ollama `{report.host}` · num_ctx {report.num_ctx} · temperatura extracción "
        f"{report.temperature_extract} / redacción {report.temperature_write} · "
        f"{len(report.jobs)} ofertas × {report.runs} pasada(s)\n"
    )
    L.append(f"Modelos instalados (`ollama list`): {', '.join(report.installed)}\n")

    L.append("## Resumen (extracción de requisitos)\n")
    L.append(
        "| Modelo | VRAM | Carga (s) | JSON válido 1.er intento | JSON válido final | "
        "Precisión campos | Skills ancladas | Recall must-have | Latencia media (s) | "
        "p95 (s) | tok/s | tokens salida |"
    )
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in report.results:
        if r.error:
            L.append(f"| `{r.model}` | — | — | {r.error} |  |  |  |  |  |  |  |  |")
            continue
        s = r.summary()
        vram = f"{r.vram_ratio:.0%} de {r.size_gb:.1f} GB" if r.vram_ratio is not None else "?"
        L.append(
            f"| `{r.model}` | {vram} | {_f(r.load_s)} | {_f(s['valid_first_pct'], 0)} % | "
            f"{_f(s['valid_final_pct'], 0)} % | {_f(s['field_acc_pct'], 0)} % | "
            f"{_f(s['grounded_pct'], 0)} % | {_f(s['must_recall_pct'], 0)} % | "
            f"{_f(s['latency_mean_s'])} | {_f(s['latency_p95_s'])} | "
            f"{_f(s['tokens_per_s'])} | {_f(s['completion_tokens_mean'], 0)} |"
        )
    L.append(
        "\n*Skills ancladas*: % de skills extraídas que aparecen en el texto de la oferta "
        "(lo demás es posible invención). *Recall must-have*: % de las skills obligatorias "
        "esperadas que el modelo encontró. *Precisión campos*: seniority, modalidad, idioma "
        "y años mínimos frente a la etiqueta de cada fixture.\n"
    )

    L.append("## Precisión por campo\n")
    L.append("| Modelo | " + " | ".join(FIELDS) + " |")
    L.append("|---|" + "---|" * len(FIELDS))
    for r in report.results:
        if r.error:
            continue
        acc = r.field_accuracy()
        L.append(f"| `{r.model}` | " + " | ".join(f"{_f(acc[f], 0)} %" for f in FIELDS) + " |")

    L.append("\n## Detalle por oferta\n")
    for r in report.results:
        if r.error:
            continue
        L.append(f"### `{r.model}`\n")
        L.append("| Oferta | Pasada | OK | Intentos | Latencia (s) | tok/s | Campos fallidos | "
                 "Skills no ancladas |")  # fmt: skip
        L.append("|---|---|---|---|---|---|---|---|")
        for e in r.extractions:
            failed = ", ".join(k for k, v in e.fields.items() if not v) or "—"
            if not e.ok:
                failed = (e.error or "error")[:80]
            ung = ", ".join(e.ungrounded) or "—"
            L.append(
                f"| {e.job_id} | {e.run} | {'✓' if e.ok else '✗'} | {e.attempts} | "
                f"{_f(e.latency_s)} | {_f(e.tokens_per_s)} | {failed} | {ung} |"
            )
        L.append("")

    if any(r.writing for r in report.results):
        L.append("## Muestras de redacción (fit_summary) — puntúa la calidad a mano\n")
        job_ids = list(dict.fromkeys(w.job_id for r in report.results for w in r.writing))
        for jid in job_ids:
            L.append(f"### {jid}\n")
            for r in report.results:
                for w in (w for w in r.writing if w.job_id == jid):
                    tag = "thinking ON" if w.think else "thinking OFF"
                    L.append(
                        f"**`{r.model}` · {tag}** — {_f(w.latency_s)} s · "
                        f"{_f(w.tokens_per_s)} tok/s · {w.completion_tokens} tokens\n"
                    )
                    body = w.error or w.text or "(vacío)"
                    L.append("\n".join(f"> {line}" for line in body.splitlines()) + "\n")
                    L.append("Puntuación (1–5): ___\n")

    L.append("## Salidas de extracción\n")
    for jid in report.jobs:
        L.append(f"<details><summary>{jid}</summary>\n")
        for r in report.results:
            e = next((x for x in r.extractions if x.job_id == jid and x.ok), None)
            if e is None:
                continue
            L.append(f"**`{r.model}`**\n")
            L.append("```json\n" + json.dumps(e.output, ensure_ascii=False, indent=2) + "\n```\n")
        L.append("</details>\n")
    return "\n".join(L)


def write_report(report: BenchReport, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromisoformat(report.started_at).strftime("%Y%m%d-%H%M%S")
    md = out_dir / f"bench-{stamp}.md"
    js = out_dir / f"bench-{stamp}.json"
    md.write_text(render_markdown(report), encoding="utf-8")
    data = asdict(report)
    for r, rd in zip(report.results, data["results"], strict=True):
        if not r.error:
            rd["summary"] = r.summary()
            rd["field_accuracy"] = r.field_accuracy()
    js.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return md, js
