"""Órdenes `llm`: modelos locales."""

from __future__ import annotations

import typer

from jobhunter.cli.common import console, load_app_or_exit

llm_app = typer.Typer(help="LLM local (Ollama): modelos instalados.", no_args_is_help=True)


@llm_app.command("models")
def llm_models() -> None:
    """Lista los modelos instalados en Ollama (como `ollama list`) con sus capacidades."""
    from jobhunter.llm.client import OllamaLLMClient
    from jobhunter.llm.errors import LLMError

    app_cfg = load_app_or_exit()
    client = OllamaLLMClient(app_cfg.llm)
    try:
        models = client.installed_models()
        rows = [(m.model, (m.size or 0) / 1024**3, client.capabilities(m.model)) for m in models]
    except LLMError as exc:
        console.print(f"[red]✗[/] {exc}")
        raise typer.Exit(1) from None
    configured = {app_cfg.llm.generation_model, app_cfg.llm.embedding_model}
    for name, gb, caps in rows:
        mark = " [green](configurado)[/]" if name in configured or name.removesuffix(
            ":latest") in configured else ""  # fmt: skip
        console.print(f"• [bold]{name}[/] · {gb:.1f} GB · {', '.join(caps) or '?'}{mark}")
    if not rows:
        console.print("No hay modelos instalados. Usa `ollama pull <tag>`.")
