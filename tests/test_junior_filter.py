import pytest

from jobhunter.db.models import Seniority
from jobhunter.pipeline.junior_filter import classify, required_years

J, M, S, U = Seniority.JUNIOR, Seniority.MID, Seniority.SENIOR, Seniority.UNKNOWN


@pytest.mark.parametrize(
    ("title", "text", "expected"),
    [
        # Título
        ("Junior Backend Developer", "", J),
        ("Desarrollador Java Jr.", "", J),
        ("Becario/a de desarrollo web", "", J),
        ("Prácticas Desarrollo Software (FCT)", "", J),
        ("Software Engineering Intern", "", J),
        ("Graduate Software Engineer 2027", "", J),
        ("Werkstudent:in Softwareentwicklung (m/w/d)", "", J),
        ("Senior Backend Engineer", "", S),
        ("Sr. Frontend Developer", "", S),
        ("Tech Lead Java", "", S),
        ("Staff Engineer, Platform", "", S),
        ("Head of Engineering", "", S),
        ("Arquitecto de Software", "", S),
        ("Engineering Manager", "", S),
        ("Mid-level Python Developer", "", M),
        ("Software Engineer II", "", M),
        ("Junior/Senior Developer", "", U),  # mixto sin años
        ("(Junior) Product Manager", "", J),  # junior pesa más que "manager"
        # Años en el texto (ES)
        ("Desarrollador Backend", "Requisitos: 3+ años de experiencia con Java.", M),
        ("Desarrollador Backend", "Experiencia mínima de 2 años en desarrollo web.", M),
        ("Desarrollador Backend", "Al menos cinco años de experiencia en .NET", S),
        ("Desarrollador Backend", "Buscamos perfil recién titulado en DAM/DAW.", J),
        ("Programador PHP", "No se requiere experiencia, te formamos.", J),
        ("Desarrollador Frontend", "Entre 0-2 años de experiencia con React.", J),
        ("Desarrollador Frontend", "1 año de experiencia con Angular.", J),
        ("Desarrollador", "Valorable: 3 años de experiencia con AWS.", U),  # deseable, no exige
        ("Desarrollador", "Somos una empresa con más de 20 años de experiencia.", U),
        # Años en el texto (EN)
        ("Backend Engineer", "You have 5+ years of experience building APIs.", S),
        ("Backend Engineer", "3-5 years of professional experience with Go.", M),
        ("Backend Engineer", "At least two years of experience in Python.", M),
        ("Software Engineer", "This entry-level role is perfect for new grads.", J),
        ("Software Engineer", "No prior experience required.", J),
        ("Software Engineer", "Experience with 3+ years in Kotlin is a plus.", U),
        # Junior en título pero pide muchos años
        ("Junior Developer", "Requisitos: 4 años de experiencia en Java.", M),
        # Sin señales
        ("Backend Developer", "Trabajarás con Java y Spring.", U),
    ],
)
def test_classify(title, text, expected):
    res = classify(title, text, max_years_required=1)
    assert res.seniority is expected, res.reason
    assert res.reason


def test_max_years_configurable():
    text = "Experiencia de 2 años con Java."
    assert classify("Developer", text, max_years_required=1).seniority is M
    assert classify("Developer", text, max_years_required=2).seniority is J


def test_reason_quotes_evidence():
    r = classify("Desarrollador", "Requisitos: 3+ años de experiencia con Java.")
    assert "3" in r.reason and "años" in r.reason


def test_extra_exclude_title_from_profile():
    assert classify("Consultor Experto Java", "").seniority is S
    assert classify("Data Ninja", "", extra_exclude_title=["ninja"]).seniority is S


def test_ats_hint_used_last():
    assert classify("Backend Developer", "", hint="entry-level").seniority is J
    assert classify("Backend Developer", "", hint="mid_senior_level").seniority is M
    # el texto manda sobre la pista
    r = classify("Backend Developer", "5 years of experience required", hint="entry-level")
    assert r.seniority is S


def test_required_years_takes_maximum():
    m = required_years("1 año de experiencia en SQL y 3 años de experiencia en Java")
    assert m is not None and m.years == 3
    assert required_years("Contrato de 2 años") is None
