"""The numbers the README quotes are recomputed from eval/*.csv."""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).parent.parent


def totals():
    return subprocess.run([sys.executable, str(REPO / "eval/totals.py")], capture_output=True, text=True, check=True).stdout


def test_totals_match_what_the_readmes_say():
    out = totals()
    assert "unsupported claims: 19 of 325 (5.8%)" in out
    assert "at least one unsupported claim: 8 of 30 (27%)" in out
    assert "memfacts: 8 of 10" in out and "note_based_tool: 9 of 10" in out
    text = (REPO / "README.md").read_text() + (REPO / "eval/README.md").read_text()
    for quoted in ("19 of 325", "8 of 30", "8 of 10", "9 of 10", "409 s", "7.1 s"):
        assert quoted in text


def test_summary_table_matches_the_text():
    rows = (REPO / "eval/summaries.csv").read_text().splitlines()[1:]
    assert len(rows) == 10 and sum(r.split(",")[1] == "keep" for r in rows) == 9


def test_redaction_recall_matches_the_readme():
    out = subprocess.run([sys.executable, str(REPO / "eval/redaction.py")], capture_output=True, text=True, check=True).stdout
    assert "recall: 12 of 17 fake secrets redacted (71%)" in out
    assert "false positives: 1 of 10 near-misses changed" in out
    readme = " ".join((REPO / "README.md").read_text().split())
    assert "recall 12 of 17 fake secrets redacted (71%)" in readme and "1 of 10 near-misses" in readme
