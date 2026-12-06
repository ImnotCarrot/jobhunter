"""config/companies.yaml: empresas con ATS público y su slug verificado."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from jobhunter.config import ConfigError, get_paths

AtsName = Literal[
    "greenhouse", "lever", "ashby", "recruitee", "workable", "personio", "smartrecruiters",
    "teamtailor", "workday",
]
ATS_NAMES: tuple[str, ...] = AtsName.__args__  # type: ignore[attr-defined]


class Company(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    ats: AtsName
    # Workday: «tenant.wdN/site» (de ahí la barra).
    slug: str = Field(min_length=1, pattern=r"^[A-Za-z0-9._-]+(/[A-Za-z0-9_-]+)?$")
    verified: str | None = None


class CompaniesFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    companies: list[Company] = Field(default_factory=list)


def load_companies(path: Path | None = None) -> list[Company]:
    path = path or (get_paths().config_dir / "companies.yaml")
    if not path.is_file():
        return []
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        return CompaniesFile.model_validate(data).companies
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name}: YAML inválido: {exc}") from None
    except ValidationError as exc:
        lines = [f"{path.name} no es válido:"]
        for err in exc.errors():
            loc = ".".join(str(p) for p in err["loc"])
            lines.append(f"  - {loc}: {err['msg']}")
        raise ConfigError("\n".join(lines)) from None


def companies_for(ats: str, companies: list[Company]) -> list[Company]:
    return [c for c in companies if c.ats == ats]
