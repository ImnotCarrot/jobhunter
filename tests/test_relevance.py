"""Regla de puesto (`role_match`): plurales, variantes de desarrollo y falsos «programadores»."""

import pytest

from jobhunter.config import Search
from jobhunter.pipeline.relevance import role_match

SEARCH = Search(roles_include=["desarrollador", "developer", "programador", "software engineer"])


@pytest.mark.parametrize("title", [
    "Desarrolladores",
    "Desarrolladores/as Back Java Spring Boot",
    "PROGRAMADORES DE APLICACIONES INFORMÁTICAS",  # EURES: ocupación en plural
    "ANALISTAS-PROGRAMADORES",
    "INGENIEROS INFORMÁTICOS",
    "Join our talent pipeline for Java Developers",
    "Software Engineers (Graduate)",
    "Junior Dev",
    "Técnico/a de Desarrollo de Software",
    "Becario/a de desarrollo web",
    "Analista Programador Java",
    "Desarrollador/a C++",
])  # fmt: skip
def test_software_roles_match(title: str) -> None:
    assert role_match(title, SEARCH)


@pytest.mark.parametrize("title", [
    "PROGRAMADORES DE MÁQUINAS CON CONTROL NUMÉRICO, EN GENERAL",
    "Programador PLC",
    "PROGRAMADORES/AS DE PLC Y AUTÓMATAS",
    "Programador CNC",
    "Business Developers",
    "Sales Development Representative",
    "Desarrollo de Negocio – AI for Software Engineering",
    # Tratamiento de datos: fuera a propósito (decisión del usuario, 2026-12-07)
    "Ingeniero de datos",
    "Intern, Data Engineering",
    "Analytics Engineer",
    "Customer Success Engineer",
])  # fmt: skip
def test_non_software_roles_do_not_match(title: str) -> None:
    assert role_match(title, SEARCH) is None
