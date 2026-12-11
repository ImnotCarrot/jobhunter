"""Componentes base del sistema de diseño."""

from jobhunter.ui.icons import APP_ICO, ICON_DIR, icon, make_app_icon
from jobhunter.ui.theme import score_tone
from jobhunter.ui.widgets.badge import Badge
from jobhunter.ui.widgets.chips import ChipRow
from jobhunter.ui.widgets.navbar import NavBar
from jobhunter.ui.widgets.score_bars import ScoreBreakdown
from jobhunter.ui.widgets.segmented import SegmentedControl


def test_score_tone() -> None:
    assert [score_tone(x) for x in (None, 20, 50, 70, 96)] == [
        "neutral", "neutral", "warning", "indigo", "success"]  # fmt: skip


def test_all_icons_render(qapp) -> None:
    names = [p.stem for p in ICON_DIR.glob("*.svg")]
    assert names and all(not icon(n).pixmap(24, 24).isNull() for n in names)


def test_badge_chips_score_segmented_navbar(qtbot) -> None:
    badge = Badge("x")
    badge.set("ok", "success")
    assert badge.tone == "success" and badge.text() == "ok"
    row = ChipRow()
    row.set_chips([("Python", "success", ""), ("AWS", "danger", "")])
    assert row.texts() == ["Python", "AWS"]
    score = ScoreBreakdown()
    score.set_breakdown({"score": 91.2, "components": {"skills": {"value": 0.5, "weight": 0.3}}})
    assert score.total.text() == "91" and score.total.tone == "success"
    seg = SegmentedControl([("a", "A"), ("b", "B")])
    seen: list[str] = []
    seg.changed.connect(seen.append)
    seg.buttons["b"].click()
    assert seg.mode() == "b" and seen == ["b"]
    nav = NavBar([("Uno", "inbox")])
    nav.set_count(0, 500, limit=500)
    assert nav.buttons[0].badge.text() == "500+"
    for w in (badge, row, score, seg, nav):
        qtbot.addWidget(w)


def test_app_icon_loads(qapp) -> None:
    assert APP_ICO.is_file()
    assert not make_app_icon().isNull()

