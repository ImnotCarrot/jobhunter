import pytest

from jobhunter.pipeline.dedup import (
    Candidate,
    canonical_url,
    dedup_key,
    find_fuzzy_duplicate,
    norm_company,
    norm_title,
)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (
            "https://jobs.lever.co/acme/123?utm_source=linkedin&utm_medium=social&lever-origin=x",
            "https://jobs.lever.co/acme/123",
        ),
        ("https://WWW.Example.com/jobs/1/#apply", "https://example.com/jobs/1"),
        ("http://example.com/jobs/1?gh_src=abc&ref=newsletter", "https://example.com/jobs/1/"),
        ("https://example.com/j?id=5&fbclid=XYZ&gclid=1", "https://example.com/j?id=5"),
        ("https://example.com/j?b=2&a=1", "https://example.com/j?a=1&b=2"),
    ],
)
def test_canonical_url_strips_tracking(a, b):
    assert canonical_url(a) == canonical_url(b)


def test_canonical_url_keeps_meaningful_params():
    assert canonical_url("https://x.com/j?id=5") != canonical_url("https://x.com/j?id=6")
    assert canonical_url(None) is None


def test_norm_company_and_title():
    assert norm_company("Cabify S.L.") == norm_company("cabify") == "cabify"
    assert norm_company("ACME Technologies GmbH") == "acme"
    assert norm_title("Backend Developer (m/w/d)") == norm_title("Backend developer")
    assert norm_title("Desarrollador/a Java (H/M)") == norm_title("Desarrollador/a  Java")
    assert norm_title("Junior Backend Developer") != norm_title("Senior Backend Developer")


def test_dedup_key_same_offer_different_sources():
    k1 = dedup_key("Fever", "Junior Software Engineer (m/f/d)", "Madrid, Spain", False)
    k2 = dedup_key("FEVER S.L.", "Junior Software Engineer", "Madrid", False)
    assert k1 == k2
    assert k1 != dedup_key("Fever", "Junior Software Engineer", "Barcelona", False)
    # remoto: la ciudad no cuenta
    assert dedup_key("A", "Dev", "Madrid", True) == dedup_key("A", "Dev", "Anywhere", True)


TEXT = (
    "We are looking for a junior backend developer to join our payments team in Madrid. "
    "You will build APIs in Python and Django, write tests and work with PostgreSQL. "
) * 5


def test_fuzzy_detects_same_offer_in_two_sources():
    cands = [Candidate(1, "greenhouse", "Acme Inc", "Junior Backend Developer - Payments",
                       TEXT)]  # fmt: skip
    text2 = TEXT.replace("Madrid", "Madrid (hybrid)") + " Apply via Remotive."
    hit = find_fuzzy_duplicate("remotive", "ACME", "Junior Backend Developer (Payments)",
                               text2, cands)  # fmt: skip
    assert hit is not None and hit[0].id == 1


def test_fuzzy_ignores_same_source_and_different_offers():
    cands = [Candidate(1, "greenhouse", "Acme", "Junior Backend Developer", TEXT)]
    assert find_fuzzy_duplicate("greenhouse", "Acme", "Junior Backend Developer", TEXT,
                                cands) is None  # fmt: skip
    other = "Senior data engineer to lead our Spark platform and mentor the team. " * 6
    assert find_fuzzy_duplicate("lever", "Acme", "Junior Backend Developer", other,
                                cands) is None  # fmt: skip
    assert find_fuzzy_duplicate("lever", "Acme", "Frontend Engineer", TEXT, cands) is None
    assert find_fuzzy_duplicate("lever", "Otra", "Junior Backend Developer", TEXT, cands) is None
