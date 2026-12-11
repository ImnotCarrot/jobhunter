"""Comprobaciones del entorno para `jobhunter doctor`.

Cada check devuelve un CheckResult con el estado, el detalle y, si falla, la acción
concreta para arreglarlo. Los checks no imprimen nada: la CLI se encarga de mostrarlos.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from jobhunter.config import AppConfig, ConfigError, Paths, load_app_config, load_profile

OLLAMA_GPU_DOCS = "https://docs.ollama.com/gpu"
GPU_OK_RATIO = 0.9


class Status(StrEnum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"
    SKIP = "skip"


@dataclass
class CheckResult:
    name: str
    status: Status
    detail: str = ""
    fix: str = ""


@dataclass
class DoctorContext:
    paths: Paths
    app: AppConfig | None = None
    ollama_models: list[str] | None = None  # None = Ollama no alcanzable
    results: list[CheckResult] = field(default_factory=list)


def _norm_tag(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


# --------------------------------------------------------------------------- checks


def check_python(_ctx: DoctorContext) -> CheckResult:
    v = sys.version_info
    version = f"{v.major}.{v.minor}.{v.micro}"
    if (v.major, v.minor) == (3, 12):
        return CheckResult("Python", Status.OK, version)
    return CheckResult(
        "Python", Status.FAIL, f"{version} (se requiere 3.12)",
        "Instala Python 3.12 de python.org y ejecuta `uv sync`.",
    )  # fmt: skip


def check_app_config(ctx: DoctorContext) -> CheckResult:
    try:
        ctx.app = load_app_config(ctx.paths.app_yaml)
    except ConfigError as exc:
        return CheckResult("config/app.yaml", Status.FAIL, "no válido", str(exc))
    return CheckResult("config/app.yaml", Status.OK, "válido")


def check_profile(ctx: DoctorContext) -> CheckResult:
    try:
        profile = load_profile(ctx.paths.profile_yaml)
    except ConfigError as exc:
        return CheckResult("config/profile.yaml", Status.FAIL, "no válido", str(exc))
    if not profile.candidate.full_name.strip():
        return CheckResult(
            "config/profile.yaml", Status.WARN, "válido pero sin rellenar",
            "Rellena al menos candidate.full_name en config/profile.yaml.",
        )  # fmt: skip
    return CheckResult("config/profile.yaml", Status.OK, "válido")


def check_cloud_llm(ctx: DoctorContext) -> CheckResult:
    if ctx.app is None:
        return CheckResult("LLM solo local", Status.SKIP, "config no válida")
    if ctx.app.allow_cloud_llm:
        return CheckResult(
            "LLM solo local", Status.WARN, "allow_cloud_llm: true",
            "Pon allow_cloud_llm: false si no quieres que tus datos salgan del equipo.",
        )  # fmt: skip
    return CheckResult("LLM solo local", Status.OK, "allow_cloud_llm: false")


def check_database(ctx: DoctorContext) -> CheckResult:
    from jobhunter.db.migrate import current_revision, head_revision

    fix = "Ejecuta `uv run python -m jobhunter db upgrade`."
    try:
        current = current_revision(ctx.paths.db_url)
        head = head_revision(ctx.paths.root)
    except Exception as exc:  # noqa: BLE001
        return CheckResult("Base de datos", Status.FAIL, f"no accesible: {exc}", fix)
    if current is None:
        return CheckResult("Base de datos", Status.FAIL, "sin migrar (vacía)", fix)
    if current != head:
        return CheckResult(
            "Base de datos", Status.FAIL, f"revisión {current}, última {head}", fix
        )
    return CheckResult("Base de datos", Status.OK, f"accesible, revisión {current}")


def _client(ctx: DoctorContext, timeout: float):  # noqa: ANN202
    import ollama

    assert ctx.app is not None
    return ollama.Client(host=ctx.app.llm.host, timeout=timeout)


def check_ollama(ctx: DoctorContext) -> CheckResult:
    if ctx.app is None:
        return CheckResult("Ollama", Status.SKIP, "config no válida")
    try:
        resp = _client(ctx, timeout=5).list()
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            "Ollama", Status.FAIL, f"no responde en {ctx.app.llm.host} ({type(exc).__name__})",
            "Abre la app de Ollama (o ejecuta `ollama serve`) y comprueba llm.host.",
        )  # fmt: skip
    ctx.ollama_models = [m.model for m in resp.models if m.model]
    return CheckResult(
        "Ollama", Status.OK, f"{ctx.app.llm.host} · {len(ctx.ollama_models)} modelos"
    )


def _check_model(ctx: DoctorContext, label: str, name: str, empty_fix: str) -> CheckResult:
    if ctx.ollama_models is None:
        return CheckResult(label, Status.SKIP, "Ollama no disponible")
    available = ", ".join(ctx.ollama_models) or "ninguno"
    if not name:
        fix = f"{empty_fix} Disponibles: {available}."
        return CheckResult(label, Status.FAIL, "no configurado", fix)
    if _norm_tag(name) not in {_norm_tag(m) for m in ctx.ollama_models}:
        return CheckResult(
            label, Status.FAIL, f"{name} no descargado",
            f"Ejecuta `ollama pull {name}` (o corrige el tag; disponibles: {available}).",
        )  # fmt: skip
    return CheckResult(label, Status.OK, name)


def check_generation_model(ctx: DoctorContext) -> CheckResult:
    name = ctx.app.llm.generation_model if ctx.app else ""
    return _check_model(
        ctx, "Modelo de generación", name,
        "Configura llm.generation_model en config/app.yaml (los instalados: `llm models`).",
    )  # fmt: skip


def check_embedding_model(ctx: DoctorContext) -> CheckResult:
    name = ctx.app.llm.embedding_model if ctx.app else ""
    return _check_model(
        ctx, "Modelo de embeddings", name, "Configura llm.embedding_model en config/app.yaml."
    )


def check_gpu(ctx: DoctorContext) -> CheckResult:
    """Llamada mínima al modelo y lectura de /api/ps: ¿está cargado en VRAM?"""
    if ctx.app is None or ctx.ollama_models is None:
        return CheckResult("GPU", Status.SKIP, "Ollama no disponible")
    pulled = {_norm_tag(m) for m in ctx.ollama_models}
    llm = ctx.app.llm
    if llm.generation_model and _norm_tag(llm.generation_model) in pulled:
        model, kind = llm.generation_model, "generate"
    elif llm.embedding_model and _norm_tag(llm.embedding_model) in pulled:
        model, kind = llm.embedding_model, "embed"
    else:
        return CheckResult("GPU", Status.SKIP, "ningún modelo configurado descargado")

    client = _client(ctx, timeout=180)
    try:
        if kind == "generate":
            client.generate(
                model=model, prompt="ok", options={"num_predict": 1, "num_ctx": llm.num_ctx},
                keep_alive=llm.keep_alive, think=False,
            )  # fmt: skip
        else:
            client.embed(model=model, input="ok", keep_alive=llm.keep_alive)
        running = client.ps().models
    except Exception as exc:  # noqa: BLE001
        return CheckResult(
            "GPU", Status.FAIL, f"la llamada de prueba a {model} falló: {exc}",
            "Revisa los logs de Ollama (bandeja → View logs) y que el modelo cabe en memoria.",
        )  # fmt: skip

    entry = next((m for m in running if _norm_tag(m.model or "") == _norm_tag(model)), None)
    if entry is None or not entry.size:
        return CheckResult("GPU", Status.WARN, f"{model} no aparece en /api/ps tras la llamada")
    ratio = (entry.size_vram or 0) / entry.size
    gb = 1024**3
    detail = f"{model}: {entry.size_vram / gb:.1f}/{entry.size / gb:.1f} GB en VRAM ({ratio:.0%})"
    cpu_fix = (
        "Ollama está usando la CPU. Actualiza el driver AMD Adrenalin, reinicia Ollama y "
        f"revisa la guía de GPU AMD en Windows (ROCm/Vulkan): {OLLAMA_GPU_DOCS}"
    )
    if ratio >= GPU_OK_RATIO:
        return CheckResult("GPU", Status.OK, detail)
    if ratio > 0:
        return CheckResult(
            "GPU", Status.WARN, detail + " — parte en CPU",
            "El modelo no cabe entero en VRAM: baja llm.num_ctx, cierra otras apps que usen "
            "la GPU o usa un modelo/cuantización menor.",
        )  # fmt: skip
    return CheckResult("GPU", Status.FAIL, detail + " — todo en CPU", cpu_fix)


def check_playwright(_ctx: DoctorContext) -> CheckResult:
    fix = "Ejecuta `uv run python -m playwright install chromium`."
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            version = browser.version
            browser.close()
    except Exception as exc:  # noqa: BLE001
        first = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        return CheckResult("Playwright/Chromium", Status.FAIL, first[:200], fix)
    return CheckResult("Playwright/Chromium", Status.OK, f"Chromium {version}")


CHECKS: list[Callable[[DoctorContext], CheckResult]] = [
    check_python,
    check_app_config,
    check_profile,
    check_cloud_llm,
    check_database,
    check_ollama,
    check_generation_model,
    check_embedding_model,
    check_gpu,
    check_playwright,
]


def run_checks(
    ctx: DoctorContext,
    checks: list[Callable[[DoctorContext], CheckResult]] | None = None,
    on_result: Callable[[CheckResult], None] | None = None,
) -> list[CheckResult]:
    for check in checks or CHECKS:
        try:
            result = check(ctx)
        except Exception as exc:  # noqa: BLE001  un check roto no debe tumbar doctor
            result = CheckResult(check.__name__, Status.FAIL, f"error inesperado: {exc}")
        ctx.results.append(result)
        if on_result:
            on_result(result)
    return ctx.results
