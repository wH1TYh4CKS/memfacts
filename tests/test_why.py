"""why.py: the name check, the verdict, one task end to end and the idle queue, with stand-in model calls."""
import sqlite3
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import memfacts  # noqa: E402
import why  # noqa: E402

FACTS = "REQUEST: fix the proxy\nBash.command: sed -i s/80/18081/ conf/proxy.conf\nBash.exit: 0"


def test_name_check_matches_whole_words_and_numbers():
    assert why.unsupported("changed the port to 18081 in conf/proxy.conf", FACTS) == []
    assert why.unsupported("set port 80", FACTS) == []  # 80 is its own word in the sed command
    assert why.unsupported("set the port to 8081", FACTS) == ["8081"]
    only = "Bash.command: listen 18081"
    assert why.unsupported("opened port 80", only) == ["80"]  # '80' inside '18081' is not support


def test_name_check_catches_a_made_up_file():
    assert "conf/other.conf" in why.unsupported("edited conf/other.conf", FACTS)


@pytest.mark.parametrize("missing, grounded, want", [
    (["x"], 0.99, "drop:names"), ([], 0.49, "drop:support"), ([], 0.5, "keep"), ([], 1.0, "keep")])
def test_verdict(missing, grounded, want):
    assert why.verdict(missing, grounded) == want


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(memfacts, "OUT_DB", tmp_path / "out.db")
    db = memfacts.open_store()
    now = int(time.time()) - 7200
    db.execute("insert into prompts values ('s1', 1, 'fix the proxy', ?)", (now,))
    for i, (f, v) in enumerate([("command", "sed -i s/80/18081/ conf/proxy.conf"), ("exit", "0"), ("path", "conf/proxy.conf")]):
        db.execute("insert into facts(src, tool_use_id, session, prompt_number, project, tool, field, value, ts)"
                   " values ('x', ?, 's1', 1, 'p', 'Bash', ?, ?, ?)", (f"t{i}", f, v, now))
    db.commit()
    return db


def stand_in(monkeypatch, line, grounded):
    monkeypatch.setattr(why, "ask_writer", lambda facts: line)
    monkeypatch.setattr(why, "ask_support", lambda facts, l: grounded)


def kept(db):
    return db.execute("select verdict, line from why").fetchall()


def test_run_task_keeps_a_supported_line(store, monkeypatch):
    stand_in(monkeypatch, "changed the port to 18081 in conf/proxy.conf", 0.9)
    row = why.run_task(store, "s1", 1)
    assert row["verdict"] == "keep" and row["missing"] == []
    assert kept(store) == [("keep", "changed the port to 18081 in conf/proxy.conf")]
    assert memfacts.kept_why(store, "s1", 1) == "changed the port to 18081 in conf/proxy.conf"


def test_run_task_drops_a_line_with_a_made_up_name(store, monkeypatch):
    stand_in(monkeypatch, "edited conf/other.conf", 0.99)
    assert why.run_task(store, "s1", 1)["verdict"] == "drop:names"
    assert memfacts.kept_why(store, "s1", 1) is None


def test_run_task_drops_a_line_the_second_model_rejects(store, monkeypatch):
    stand_in(monkeypatch, "changed the port to 18081", 0.1)
    assert why.run_task(store, "s1", 1)["verdict"] == "drop:support"


def test_idle_queue_writes_only_while_the_model_is_idle(store, monkeypatch, capsys):
    stand_in(monkeypatch, "changed the port to 18081", 0.9)
    monkeypatch.setattr(why, "writer_idle", lambda: False)
    why.run_idle(store, 3)
    assert kept(store) == [] and "0 written" in capsys.readouterr().out
    monkeypatch.setattr(why, "writer_idle", lambda: True)
    why.run_idle(store, 3)
    assert len(kept(store)) == 1
    why.run_idle(store, 3)  # a task that already has a line is not queued again
    assert len(kept(store)) == 1


def test_without_settings_nothing_is_sent(monkeypatch, capsys):
    for name in ("LLM_URL", "LLM_MODEL", "SUPPORT_URL"):
        monkeypatch.setattr(why, name, "")
    monkeypatch.setattr(why, "post", lambda *a, **k: pytest.fail("a request was made"))
    why.main(["why.py", "idle"])
    assert "summaries are off" in capsys.readouterr().out
