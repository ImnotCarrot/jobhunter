"""Extracción estructurada de requisitos de una oferta (`JobRequirements`) con el LLM."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from jobhunter.llm.base import LLMClient
from jobhunter.prompts import render_prompt

TASK = "extract_requirements"


class SpokenLanguage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lang: str = Field(description="Idioma, p. ej. 'español' o 'English'")
    level: str | None = Field(None, description="Nivel tal como aparece (B2, nativo, fluent…)")


class JobRequirements(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(description="Título del puesto tal como aparece en la oferta")
    seniority: Literal["junior", "mid", "senior", "unknown"]
    min_years_experience: int | None = Field(
        None, ge=0, le=40, description="Años mínimos exigidos; null si no se indican"
    )
    must_have_skills: list[str] = Field(
        default_factory=list, description="Tecnologías/habilidades obligatorias"
    )
    nice_to_have_skills: list[str] = Field(
        default_factory=list, description="Tecnologías/habilidades valoradas (opcionales)"
    )
    spoken_languages: list[SpokenLanguage] = Field(default_factory=list)
    remote_type: Literal["remote", "hybrid", "onsite", "unknown"]
    location: str | None = Field(None, description="Ciudad/país; null si no aparece")
    salary_min: int | None = Field(None, ge=0, description="Salario anual mínimo")
    salary_max: int | None = Field(None, ge=0, description="Salario anual máximo")
    salary_currency: str | None = Field(None, description="EUR, USD…; null si no hay salario")
    offer_language: Literal["es", "en", "other"]
    key_responsibilities: list[str] = Field(default_factory=list, max_length=5)
    ats_keywords: list[str] = Field(
        default_factory=list,
        max_length=15,
        description="Palabras clave que un ATS buscaría en el CV, tal como aparecen en la oferta",
    )
    noise: Literal["none", "generic", "spam"] = Field(
        "none",
        description="'generic' si la oferta es vaga (sin requisitos ni tareas concretas); "
        "'spam' si no parece un empleo real (pago por aplicar, captación, MLM…)",
    )
    noise_reason: str | None = Field(None, description="Motivo breve si noise no es 'none'")


def build_extract_messages(job_text: str) -> tuple[str, str, str]:
    """(system, user, prompt_version) para la extracción de requisitos."""
    system = render_prompt(f"{TASK}.system")
    user = render_prompt(f"{TASK}.user", job_text=job_text.strip())
    return system.text, user.text, f"{system.version}+{user.version}"


def extract_requirements(
    client: LLMClient, job_text: str, *, use_cache: bool = True
) -> JobRequirements:
    system, user, _ = build_extract_messages(job_text)
    return client.generate_structured(
        JobRequirements, system, user, task=TASK, use_cache=use_cache
    )
