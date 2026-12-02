"""Base común de las fuentes ATS (un scope = una empresa de companies.yaml)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from jobhunter.sources.base import FetchContext, RawJob, ScopeResult, describe_error
from jobhunter.sources.companies import Company, companies_for
from jobhunter.sources.http import HttpClient


@dataclass
class CompanyFetch:
    jobs: list[RawJob]
    # Nombre de empresa que devuelve la propia API (si lo da): sirve en discover para
    # detectar slugs que pertenecen a otra empresa.
    api_company_name: str | None = None
    complete: bool = True


class ATSSource:
    name: str = ""
    complete_listing: bool = True

    def __init__(self, companies: list[Company]) -> None:
        self.companies = companies_for(self.name, companies)

    @property
    def skip_reason(self) -> str | None:
        """Motivo para no ejecutar la fuente (sin empresas no hay nada que pedir)."""
        if self.companies:
            return None
        return (f"sin empresas {self.name} en config/companies.yaml "
                f"(añádelas con `sources discover \"<empresa>\"`)")  # fmt: skip

    def fetch_company(
        self, http: HttpClient, slug: str, company_name: str, ctx: FetchContext | None = None
    ) -> CompanyFetch:
        raise NotImplementedError

    def probe(self, http: HttpClient, slug: str) -> CompanyFetch:
        """Petición ligera para `sources discover` (por defecto, el listado normal)."""
        return self.fetch_company(http, slug, slug)

    def fetch(self, ctx: FetchContext) -> Iterator[ScopeResult]:
        for c in self.companies:
            try:
                res = self.fetch_company(ctx.http, c.slug, c.name, ctx)
            except Exception as exc:  # noqa: BLE001  (una empresa rota no tumba las demás)
                yield ScopeResult(scope=c.slug, error=describe_error(exc))
                continue
            yield ScopeResult(scope=c.slug, jobs=res.jobs, complete=res.complete)
