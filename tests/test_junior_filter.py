import pytest

from jobhunter.db.models import Seniority
from jobhunter.pipeline.junior_filter import classify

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
        ("Werkstudent:in Softwareentwicklung (m/w/d)", "", U),
        ("Senior Backend Engineer", "", S),
        ("Sr. Frontend Developer", "", S),
        ("Tech Lead Java", "", S),
        ("Staff Engineer, Platform", "", S),
        ("Head of Engineering", "", S),
        ("Arquitecto de Software", "", S),
        ("Engineering Manager", "", S),
        ("Mid-level Python Developer", "", U),
        ("Software Engineer II", "", U),
        ("Junior/Senior Developer", "", J),  # mixto sin años
        ("(Junior) Product Manager", "", J),  # junior pesa más que "manager"
        # Descripción: 2 años o más (o rangos que llegan a 2) → descartada
        ("Desarrollador Backend", "Requisitos: 3+ años de experiencia con Java.", S),
        ("Desarrollador Backend", "Experiencia mínima de 2 años en desarrollo web.", S),
        ("Desarrollador Backend", "Al menos cinco años de experiencia en .NET", S),
        ("Desarrollador Backend", "Experiencia de 3 a 5 años.", S),
        ("Desarrollador Backend", "Requisitos\n• +2 años", S),
        ("Desarrollador Backend", "Experiencia: 1-3 años", S),
        ("Desarrollador Backend", "24 meses de experiencia en soporte.", S),
        ("Desarrollador Frontend", "Entre 0-2 años de experiencia con React.", S),
        ("Backend Engineer", "3 a 5 years", S),
        ("Desarrollador", "A partir de 4 años de experiencia en Java.", S),
        ("Desarrollador", "El candidato ideal tendrá más de 6 años en desarrollo Java.", S),
        ("Backend Engineer", "2 to 4 years of experience.", S),
        ("Backend Engineer", "You have 5+ years of experience building APIs.", S),
        ("Backend Engineer", "At least two years of experience in Python.", S),
        ("Backend Engineer", "Requirements\n• 3+ years with Go", S),
        ("Backend Engineer", "Three (3) years of professional experience.", S),
        ("Junior Developer", "Requisitos: 4 años de experiencia en Java.", S),
        # Exactamente 1 año → Mid
        ("Desarrollador Frontend", "1 año de experiencia con Angular.", M),
        ("Desarrollador", "Al menos un año de experiencia.", M),
        ("Desarrollador", "Experiencia de 12 meses en desarrollo web.", M),
        ("Developer", "1 year", M),
        ("Developer", "Minimum 1+ year of experience with Java.", M),
        ("Junior Developer", "0-1 años de experiencia.", M),
        # Expresamente sin experiencia → Junior
        ("Programador PHP", "No se requiere experiencia, te formamos.", J),
        ("Programador", "Oferta de primer empleo.", J),
        ("Programador", "Puesto entry-level sin experiencia previa.", J),
        ("Software Engineer", "No experience required.", J),
        ("Software Engineer", "No prior experience required.", J),
        ("Developer", "0 años de experiencia necesarios.", J),
        # «junior», «entry level», «recién titulado» → Junior; sin mención → sin especificar
        ("Junior Backend Developer", "Trabajarás con Java.", J),
        ("Software Engineer", "This entry-level role is perfect for new grads.", J),
        ("Desarrollador Backend", "Buscamos perfil recién titulado en DAM/DAW.", J),
        ("Senior Developer", "Buscamos un perfil junior.", J),
        ("Developer (3 años)", "Posición entry level.", J),
        ("Developer", "Para recién graduados. 6 meses de experiencia.", J),
        ("Junior Developer", "Mínimo 1 año de experiencia.", M),
        ("Developer", "Perfil junior con 3 años de experiencia.", S),
        ("Senior Developer", "Mentorizarás a los perfiles junior.", S),
        ("Senior Developer", "Incluye la formación de desarrolladores junior.", S),
        ("Senior Developer", "You will be mentoring junior engineers.", S),
        ("Developer", "Crecerás desde junior hasta senior.", U),
        ("Beca Desarrollo Web", "", J),
        ("Backend Trainee", "", J),
        ("Developer", "Buscamos becario/a para el equipo.", J),
        ("Developer", "Contrato de prácticas con posibilidad de incorporación.", J),
        ("Developer", "Prácticas remuneradas de 6 meses.", J),
        ("Developer", "This is a 6-month internship.", J),
        ("Developer", "Aplicamos buenas prácticas profesionales y de código.", U),
        ("Developer", "Experiencia en prácticas ágiles.", U),
        ("Developer", "Experience from previous internships.", U),
        ("Developer", "Used by you professionally, during an internship or as a side project.", U),
        ("Developer", "Interns are exempt from marked benefits.", U),
        ("Senior Developer", "You will mentor interns.", S),
        ("Backend Engineer, Internationalisation", "We build internal tools.", U),
        ("Backend Developer", "Trabajarás con Java y Spring.", U),
        ("Desarrollador", "Valorable: 3 años de experiencia con AWS.", U),
        ("Desarrollador", "Nice to have\n• 3 years of experience with AWS", U),
        ("Software Engineer", "Experience with 3+ years in Kotlin is a plus.", U),
        ("Desarrollador", "Somos una empresa con más de 20 años de experiencia.", U),
        ("Desarrollador", "Llevamos 8 años de experiencia creando software.", U),
        ("Desarrollador", "Contrato de 2 años. Valoramos tu experiencia.", U),
        ("Desarrollador", "Ciclo formativo de 2 años o experiencia equivalente.", U),
        ("Desarrollador", "Beneficios\n• 2 días extra tras 2 años de experiencia aquí", U),
        ("Desarrollador", "6 meses de experiencia.", U),
        ("Desarrollador", "Abstenerse candidatos sin experiencia.", U),
        ("Desarrollador", "Sin experiencia en Cobol no pasa nada.", U),
        # La descripción manda sobre el título
        ("Senior Developer", "Pedimos 1 año de experiencia.", M),
        ("Senior Developer", "No se requiere experiencia.", J),
        ("Junior Developer", "5 años de experiencia.", S),
        ("Developer sin experiencia", "Requisitos: 3 años de experiencia.", S),
        # Si la descripción calla, decide el título
        ("Developer (2+ años)", "Trabajarás con Java.", S),
        ("Programador sin experiencia", "", J),
    ],
)
def test_classify(title, text, expected):
    res = classify(title, text, max_years_required=1)
    assert res.seniority is expected, res.reason
    assert res.reason


def test_max_years_configurable():
    text = "Experiencia de 2 años con Java."
    assert classify("Developer", text, max_years_required=1).seniority is S
    assert classify("Developer", text, max_years_required=2).seniority is M


def test_reason_quotes_evidence():
    r = classify("Desarrollador", "Requisitos: 3+ años de experiencia con Java.")
    assert "3" in r.reason and "años" in r.reason


def test_extra_exclude_title_from_profile():
    assert classify("Consultor Experto Java", "").seniority is S
    assert classify("Data Ninja", "", extra_exclude_title=["ninja"]).seniority is S

@pytest.mark.parametrize(("text", "expected"), [
    ("3-4 años de experiencia como Ingeniero/a de Datos, preferiblemente en el sector de "
     "agencias de medios, con dominio de SQL, BigData, BigQuery y Dataform.", Seniority.SENIOR),
    ("3 years of experience preferably in fintech.", Seniority.SENIOR),
    ("3 años de experiencia en Java, valorable conocimientos de Docker.", Seniority.SENIOR),
    ("3 años de experiencia, deseable.", Seniority.UNKNOWN),
    ("3 años de experiencia (valorable).", Seniority.UNKNOWN),
    ("Valorable 3 años de experiencia.", Seniority.UNKNOWN),
    ("Valorable: Java y 3 años de experiencia.", Seniority.UNKNOWN),
    ("3+ years of experience preferred.", Seniority.UNKNOWN),
    ("3 years of experience, preferred but not required.", Seniority.UNKNOWN),
    ("3 años de experiencia, aunque no es imprescindible.", Seniority.UNKNOWN),
])  # fmt: skip
def test_soft_marker_only_covers_what_it_qualifies(text: str, expected: Seniority) -> None:
    assert classify("Data Engineer", text).seniority is expected


@pytest.mark.parametrize(
    ("line", "low", "high"),
    [
        ("3+ años de experiencia", 3, 3),
        ("Experiencia de 3 a 5 años", 3, 5),
        ("2-4 years of experience", 2, 4),
        ("At least two years of experience", 2, 2),
        ("Three (3) years of professional experience", 3, 3),
        ("24 meses de experiencia", 2, 2),
        ("Experiencia: 1,5 años", 1.5, 1.5),
    ],
)
def test_year_mentions_amounts(line, low, high) -> None:
    """Qué cantidades reconoce `_AMOUNT`, en años."""
    from jobhunter.pipeline.experience import year_mentions

    (hit,) = year_mentions(line)
    assert (hit.low, hit.high) == (low, high)


@pytest.mark.parametrize(
    "line",
    [
        "Contrato de 2 años",  # duración del contrato
        "Somos una empresa con 20 años en el mercado",  # la empresa habla de sí misma
        "Grado de 4 años en Informática",  # estudios
    ],
)
def test_year_mentions_ignores_other_figures(line) -> None:
    from jobhunter.pipeline.experience import year_mentions

    assert year_mentions(line) == []
