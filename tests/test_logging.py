import json
import logging
from pathlib import Path

from jobhunter.log import REDACTED, configure_logging, get_logger, redact_pii, scrub_text


def test_sensitive_keys_are_redacted() -> None:
    out = redact_pii(None, "info", {"event": "x", "email": "a@b.com", "nested": {"phone": "1"}})
    assert out["email"] == REDACTED
    assert out["nested"]["phone"] == REDACTED


def test_emails_and_phones_masked_in_text() -> None:
    text = "contacto juan.perez+jobs@example.es o +34 612 345 678"
    out = scrub_text(text)
    assert "example.es" not in out
    assert "612" not in out
    assert "[EMAIL]" in out and "[PHONE]" in out


def test_dates_and_short_numbers_untouched() -> None:
    text = "run 2026-11-30 fetched 120 jobs in 3.5s, job_id=48213"
    assert scrub_text(text) == text


def test_file_log_is_json_and_redacted(tmp_path: Path) -> None:
    configure_logging("INFO", log_dir=tmp_path)
    get_logger("test").info("profile loaded for a@b.com", phone="600111222", jobs=3)
    for h in logging.getLogger().handlers:
        h.flush()
    lines = (tmp_path / "jobhunter.log").read_text(encoding="utf-8").strip().splitlines()
    record = json.loads(lines[-1])
    assert record["phone"] == REDACTED
    assert "a@b.com" not in record["event"]
    assert record["jobs"] == 3
    configure_logging("INFO")  # suelta el fichero (Windows) antes de limpiar tmp_path
