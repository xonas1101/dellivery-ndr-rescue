"""C-14 export: eval/export_templates.py writes the hi/ta review sheet (eval/template_review.md)."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from eval import export_templates as ex  # noqa: E402
from app.agent import templates as T  # noqa: E402
from app.agent.slots import format_date, format_date_slot  # noqa: E402


def _rows(sheet: str, lang: str) -> list[list[str]]:
    return [cells for (row_lang, cells) in ex.parse_rows(sheet) if row_lang == lang]


def test_one_row_per_key_in_each_language():
    sheet = ex.build_sheet()
    for lang in ("hi", "ta"):
        keys = [cells[0] for cells in _rows(sheet, lang)]
        assert sorted(keys) == sorted(T.TEMPLATES), lang
        assert len(keys) == len(T.KEYS)


def test_columns():
    sheet = ex.build_sheet()
    assert "| Key | When it is used | English | Hindi (hi) | Reviewer correction |" in sheet
    assert ("| Key | When it is used | English | Tamil (ta) | Reviewer correction "
            "| Back-translation (paste here) |") in sheet
    for cells in _rows(sheet, "hi"):
        assert len(cells) == 5 and cells[4] == ""
    for cells in _rows(sheet, "ta"):
        assert len(cells) == 6 and cells[4] == "" and cells[5] == ""


def test_text_cells_match_templates_and_show_examples():
    sheet = ex.build_sheet()
    by_key = {cells[0]: cells for cells in _rows(sheet, "ta")}
    cells = by_key["confirm_reattempt"]
    when_ta = format_date_slot(ex.SAMPLE_DATE, ex.SAMPLE_SLOT, "ta")
    assert "{when} [= " + when_ta + "]" in cells[3]
    assert "{when} [= " + format_date_slot(ex.SAMPLE_DATE, ex.SAMPLE_SLOT, "en") + "]" in cells[2]
    hi = {c[0]: c for c in _rows(sheet, "hi")}
    assert "{first_date} [= " + format_date(ex.SAMPLE_FIRST, "hi") + "]" in hi["ask_slot"][3]
    assert "₹{amount} [= " in hi["confirm_prepaid"][3]
    # Every placeholder of every template is shown with an example, never left bare or unknown.
    for lang in ("hi", "ta"):
        for c in _rows(sheet, lang):
            for name in T.template_fields(T.TEMPLATES[c[0]][lang]):
                assert "{" + name + "} [= " in c[3]
            assert "no sample value" not in c[3]


def test_sample_dates_are_explicit_and_not_sunday():
    assert ex.SAMPLE_DATE.weekday() != 6 and ex.SAMPLE_FIRST <= ex.SAMPLE_DATE <= ex.SAMPLE_LAST
    assert (ex.SAMPLE_LAST - ex.SAMPLE_FIRST).days == 3


def test_grouped_by_situation_with_instructions():
    sheet = ex.build_sheet()
    for heading in ("Greeting", "Slot", "Address", "Prepaid", "Return", "STOP", "Abuse", "Errors", "Handoff"):
        assert f"### {heading}" in sheet
    head = sheet.split("## Hindi")[0].lower()
    for word in ("meaning", "natural", "polite", "refund", "discount", "reviewer correction",
                 "back-translation", "regenerate"):
        assert word in head


def test_every_current_key_has_a_description_and_group():
    assert set(ex.DESCRIPTIONS) == set(T.TEMPLATES)
    assert set(ex.GROUP_OF) == set(T.TEMPLATES)


def test_new_key_is_exported_as_not_reviewed(monkeypatch):
    monkeypatch.setitem(T.TEMPLATES, "zz_new", {"en": "New {brand}.", "hi": "नया {brand}।",
                                                "hinglish": "Naya {brand}.", "ta": "புதிய {brand}."})
    sheet = ex.build_sheet()
    for lang in ("hi", "ta"):
        row = [c for c in _rows(sheet, lang) if c[0] == "zz_new"]
        assert len(row) == 1 and "not reviewed" in row[0][1].lower()


def test_deterministic():
    assert ex.build_sheet() == ex.build_sheet()


def test_regenerate_keeps_reviewer_cells():
    sheet = ex.build_sheet()
    lines = sheet.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("| `ask_slot` |") and line.endswith("|  |  |"):  # the Tamil row
            lines[i] = line[: -len("|  |  |")] + "| fix this | When to deliver? |"
        elif line.startswith("| `thanks` |") and line.count("|") == 6:  # the Hindi row
            lines[i] = line[: -len("|  |")] + "| ok |"
    edited = "\n".join(lines) + "\n"
    again = ex.build_sheet(previous=edited)
    ta = {c[0]: c for c in _rows(again, "ta")}
    hi = {c[0]: c for c in _rows(again, "hi")}
    assert ta["ask_slot"][4:] == ["fix this", "When to deliver?"]
    assert hi["thanks"][4] == "ok"
    assert hi["ask_slot"][4] == ""


def test_regenerate_flags_notes_on_changed_text(monkeypatch):
    sheet = ex.build_sheet()
    lines = [(line[: -len("|  |")] + "| tone |") if line.startswith("| `thanks` |") and line.count("|") == 6
             else line for line in sheet.splitlines()]
    monkeypatch.setitem(T.TEMPLATES, "thanks", dict(T.TEMPLATES["thanks"], hi="शुक्रिया!"))
    again = ex.build_sheet(previous="\n".join(lines))
    hi = {c[0]: c for c in _rows(again, "hi")}
    assert hi["thanks"][4].startswith(ex.CHANGED_MARK) and "tone" in hi["thanks"][4]


def test_cli_writes_file(tmp_path):
    out = tmp_path / "sheet.md"
    proc = subprocess.run([sys.executable, str(ROOT / "eval" / "export_templates.py"), "--out", str(out)],
                          capture_output=True, text=True, encoding="utf-8", cwd=ROOT)
    assert proc.returncode == 0, proc.stderr
    text = out.read_text(encoding="utf-8")
    assert len(_rows(text, "hi")) == len(_rows(text, "ta")) == len(T.KEYS)
    assert f"hi rows: {len(T.KEYS)}" in proc.stdout and f"ta rows: {len(T.KEYS)}" in proc.stdout


def test_committed_sheet_has_every_key():
    """The checked-in sheet lists every current key (re-run the export after changing templates)."""
    sheet = (ROOT / "eval" / "template_review.md").read_text(encoding="utf-8")
    for lang in ("hi", "ta"):
        assert sorted(c[0] for c in _rows(sheet, lang)) == sorted(T.TEMPLATES)
