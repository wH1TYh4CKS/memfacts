"""Main-path tests: planted secrets never stored, facts are verbatim, Bash rules pick the right fields."""
import json
from datetime import datetime, timezone
import sqlite3
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import memfacts  # noqa: E402

SECRETS = [
    "sk-proj-FAKEfakeFAKEfake1234567890abcd",
    "ghp_FAKEfakeFAKEfakeFAKEfake1234567890",
    "github_pat_FAKE_fakeFAKEfake1234567890",
    "xoxb-1234567890-FAKEfakeFAKE",
    "AKIAFAKEFAKEFAKEFAKE",
    "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJmYWtlLXVzZXIifQ.FAKEsignatureFAKE",
    "Bearer FAKEbearerTOKEN0987654321",
    "hunter2-fake-password",
    "FAKEcookieVALUEsession123",
    "FAKEenvSECRETvalue42",
]

ROWS = [
    ("Bash", {"command": f"curl -H 'Authorization: {SECRETS[6]}' https://api.example/x > out/res.json",
              "description": "Fetch with token"},
     {"stdout": f"key {SECRETS[0]} ok", "stderr": "", "interrupted": False}),
    ("Bash", {"command": f"export GITHUB_TOKEN={SECRETS[1]}; git push", "description": "Push"},
     {"error": f"Exit code 128\nfatal: Authentication failed for {SECRETS[2]}\nremote: Permission denied"}),
    ("Bash", {"command": "cp a.txt b.txt dest/; mv old.py new.py; echo hi | tee -a log.txt"},
     {"stdout": "hi", "stderr": ""}),
    ("Write", {"file_path": "/tmp/x/.env",
               "content": f"# app settings\nAWS_ACCESS_KEY_ID={SECRETS[4]}\nDB_PASSWORD={SECRETS[7]}\nAPI_SECRET={SECRETS[9]}\n"},
     {"type": "create", "filePath": "/tmp/x/.env"}),
    ("WebFetch", {"url": f"https://x.example/?t={SECRETS[5]}", "prompt": "read"}, {"text": f"Cookie: session={SECRETS[8]}"}),
    ("Agent", {"description": "Slack check", "prompt": f"use {SECRETS[3]}"}, {"status": "completed"}),
]


@pytest.fixture()
def dbs(tmp_path, monkeypatch):
    src = tmp_path / "src.db"
    con = sqlite3.connect(src)
    con.executescript("""
      create table tool_uses(id integer primary key, tool_use_id text, content_session_id text, prompt_number integer,
        project text, tool_name text, tool_input text, tool_response text, cwd text, created_at_epoch integer);
      create table user_prompts(id integer primary key, content_session_id text, prompt_number integer,
        prompt_text text, created_at_epoch integer);""")
    for i, (tool, inp, resp) in enumerate(ROWS, 1):
        con.execute("insert into tool_uses values (?,?,?,?,?,?,?,?,?,?)",
                    (i, f"toolu_{i}", "sess-test", 1, "dev", tool, json.dumps(inp), json.dumps(resp), "/home/u/proj", int(datetime.now(timezone.utc).timestamp()) + i))
    con.execute("insert into user_prompts values (1,'sess-test',1,?,9999999999)", (f"my key is {SECRETS[0]} please store",))
    con.commit()
    monkeypatch.setattr(memfacts, "SRC_DB", src)
    monkeypatch.setattr(memfacts, "OUT_DB", tmp_path / "out.db")
    monkeypatch.setattr(memfacts.transcripts, "ROOT", tmp_path / "no-transcripts")
    memfacts.sync()
    return sqlite3.connect(tmp_path / "out.db")


def stored_text(db):
    vals = [r[0] for r in db.execute("select value from facts")] + [r[0] for r in db.execute("select text from prompts")]
    return "\n".join(vals)


def test_planted_secrets_never_stored(dbs):
    text = stored_text(dbs)
    leaked = [s for s in SECRETS if s in text or s.split()[-1] in text]
    assert leaked == []
    assert "[REDACTED]" in text


def test_every_fact_verbatim(dbs):
    total, bad, _ = memfacts.unverified_facts()
    assert total > 0 and bad == []


def facts_of(db, src_id):
    return [tuple(r) for r in db.execute("select field, value from facts where src=? order by id", (f"cm:{src_id}",))]


def test_bash_failure_fields(dbs):
    f = facts_of(dbs, 2)
    assert ("exit", "128") in f
    assert any(k == "error" and "Authentication failed" in v for k, v in f)
    assert any(k == "error" and "Permission denied" in v for k, v in f)


def test_bash_written_paths(dbs):
    assert ("wrote", "out/res.json") in facts_of(dbs, 1)
    wrote = {v for k, v in facts_of(dbs, 3) if k == "wrote"}
    assert wrote == {"dest/", "new.py", "log.txt"}


def test_write_doc_line_and_cwd(dbs):
    f = facts_of(dbs, 4)
    assert ("path", "/tmp/x/.env") in f and ("action", "create") in f and ("doc", "app settings") in f
    assert not any(k == "cwd" for k, _ in f)
    assert ("cwd", "/home/u/proj") in facts_of(dbs, 3)


def test_sync_is_incremental(dbs, capsys):
    memfacts.sync()
    assert "0 facts from claude-mem" in capsys.readouterr().out


def test_heredoc_and_arrows_are_not_redirects():
    cmd = "cd x && python3 - <<'EOF'\nold = \"listen -> wa/inbox.jsonl\"\nopen('a','w')\nEOF\necho ok > done.txt; f => g"
    assert memfacts.written_paths(cmd) == ["done.txt"]


def test_unterminated_heredocs_scan_in_linear_time():
    cmd = "cat <<EOF\n" * 20000
    start = time.process_time()
    assert memfacts.shell_only(cmd) == cmd
    assert time.process_time() - start < 1


@pytest.mark.parametrize("command,shell", [
    ("cat <<EOF\nbody\nEOF\nls", "cat \nls"),
    ("cat <<'EOF'\nbody\nEOF\nls", "cat \nls"),
    ('cat <<"EOF"\nbody\nEOF\nls', "cat \nls"),
    ("cat <<-EOF\n\tbody\n\tEOF\nls", "cat \nls"),
    ("cat << EOF > a.txt\nbody\nEOF\nls", "cat \nls"),
    ("a <<X\n1\nX\nb <<Y\n2\nY\nc", "a \nb \nc"),
    ("a <<X\n<<Y\nX\nb\nY", "a \nb\nY"),
    ("a <<NO\nb <<Y\n2\nY\nc", "a <<NO\nb \nc"),
    ("cat <<EOF\nEOFX\nEOF\nls", "cat \nls"),
    ("cat <<EOF\n\n\nEOF\nls", "cat \nls"),
    ("echo '<<EOF' and nothing else", "echo '<<EOF' and nothing else"),
])
def test_shell_only_cuts_heredoc_bodies(command, shell):
    assert memfacts.shell_only(command) == shell


def test_rust_doc_line():
    assert memfacts.doc_line("//! Render one page.\nuse x;") == "Render one page."


# ---- transcripts ----

def line(**kw):
    return json.dumps({"timestamp": datetime.now(timezone.utc).isoformat(), "cwd": "/home/u/spaces/dev", **kw}) + "\n"


def use(tuid, name, inp):
    return line(type="assistant", message={"content": [{"type": "tool_use", "id": tuid, "name": name, "input": inp}]})


def result(tuid, full, is_error=False):
    return line(type="user", toolUseResult=full,
                message={"content": [{"type": "tool_result", "tool_use_id": tuid, "content": str(full), "is_error": is_error}]})


@pytest.fixture()
def tx(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    (root / "-home-u" / "sess1" / "subagents").mkdir(parents=True)
    main = root / "-home-u" / "sess1.jsonl"
    main.write_text(
        line(type="user", message={"content": f"fix the push, token {SECRETS[1]}"})
        + use("t1", "Bash", {"command": "git push > push.log", "description": "Push"})
        + result("t1", f"Error: Exit code 1\nremote: Permission denied for {SECRETS[0]}", is_error=True)
        + line(type="user", isMeta=True, message={"content": "meta, not a prompt"})
        + line(type="user", message={"content": "now write the notes"})
        + use("t2", "Write", {"file_path": "/home/u/notes.md", "content": "# Notes\nbody"})
        + result("t2", {"type": "create", "filePath": "/home/u/notes.md"})
        + use("t3", "Bash", {"command": "sleep 999"}))
    (root / "-home-u" / "sess1" / "subagents" / "agent-a1.jsonl").write_text(
        line(type="user", message={"content": "sub task"}) + use("s1", "Read", {"file_path": "/x/y.py"})
        + result("s1", {"file": {"filePath": "/x/y.py"}}) + '{"type": "user", "half written')
    (root / "-home-user--claude-mem-observer-sessions").mkdir()
    (root / "-home-user--claude-mem-observer-sessions" / "o.jsonl").write_text(use("o1", "Bash", {"command": "observer"}))
    monkeypatch.setattr(memfacts.transcripts, "ROOT", root)
    monkeypatch.setattr(memfacts, "SRC_DB", tmp_path / "missing.db")
    monkeypatch.setattr(memfacts, "OUT_DB", tmp_path / "out.db")
    memfacts.sync()
    return sqlite3.connect(tmp_path / "out.db"), main


def tx_facts(db, tuid):
    return [tuple(r) for r in db.execute("select session, prompt_number, field, value from facts where tool_use_id=?"
                                         " order by id", (tuid,))]


def test_transcript_pairs_use_and_result(tx):
    db, _ = tx
    f = tx_facts(db, "t1")
    assert ("sess1", 1, "exit", "1") in f and ("sess1", 1, "wrote", "push.log") in f
    assert ("sess1", 1, "cwd", "/home/u/spaces/dev") in f
    assert ("sess1", 2, "action", "create") in tx_facts(db, "t2")


def test_transcript_prompts_skip_meta_and_redact(tx):
    db, _ = tx
    rows = db.execute("select prompt_number, text from prompts where session='sess1' order by 1").fetchall()
    assert [n for n, _ in rows] == [1, 2] and SECRETS[1] not in rows[0][1]
    assert SECRETS[0] not in stored_text(db)


def test_transcript_subagent_session_and_half_line(tx):
    db, _ = tx
    assert ("sess1/agent-a1", 1, "file_path", "/x/y.py") in tx_facts(db, "s1")
    assert not tx_facts(db, "o1")


def test_transcript_unfinished_call_waits_then_resumes(tx):
    db, main = tx
    assert not tx_facts(db, "t3")
    with open(main, "a") as f:
        f.write(result("t3", {"stdout": "", "stderr": "", "interrupted": True}))
    memfacts.sync()
    assert ("sess1", 2, "command", "sleep 999") in tx_facts(db, "t3")
    assert len(tx_facts(db, "t1")) == 6  # earlier lines not read twice


def test_transcript_facts_verbatim(tx):
    total, bad, _ = memfacts.unverified_facts()
    assert total > 0 and bad == []


def test_junk_redirect_targets_dropped():
    cmd = "grep -n 'a>[^' x; sed 's/>[0-9]*//' y; echo hi > 'q'; journalctl >--no-pager; echo ok > out.txt"
    assert memfacts.written_paths(cmd) == ["out.txt"]


def test_notices_are_not_prompts():
    tp = memfacts.transcripts.prompt_text
    assert tp({"type": "user", "message": {"content": "<task-notification> <task-id>x</task-id>"}}) is None
    assert tp({"type": "user", "message": {"content": "<bash-input>ls</bash-input>"}}) is None
    assert tp({"type": "user", "message": {"content": "fix it"}}) == "fix it"


def test_prune_drops_old_tasks_only(tx):
    db, main = tx
    old = int(datetime.now(timezone.utc).timestamp()) - 100 * 86400
    db.execute("update facts set ts=? where session='sess1' and prompt_number=1", (old,))
    db.execute("update prompts set ts=? where session='sess1' and prompt_number=1", (old,))
    db.commit()
    memfacts.prune(90)
    assert not tx_facts(db, "t1") and tx_facts(db, "t2")
    assert not memfacts.search(db, ["push"]) and memfacts.search(db, ["notes"])
    memfacts.sync()
    assert not tx_facts(db, "t1")  # not re-imported from the transcript


NON_OBJECTS = '[1, 2]\n"text"\n42\nnull\ntrue\n'


def test_read_lines_skips_non_object_json(tmp_path):
    path = tmp_path / "s.jsonl"
    path.write_text(NON_OBJECTS + '{"a": 1}\n')
    lines, resume = memfacts.transcripts.read_lines(path, 0)
    assert lines == [(len(NON_OBJECTS), {"a": 1})]
    assert resume == path.stat().st_size


def test_sync_continues_past_non_object_line(tx):
    db, main = tx
    with open(main, "a") as f:
        f.write("\n" + NON_OBJECTS + use("t4", "Read", {"file_path": "/x/after.py"})
                + result("t4", {"file": {"filePath": "/x/after.py"}}))
    memfacts.sync()
    assert ("sess1", 2, "file_path", "/x/after.py") in tx_facts(db, "t4")


@pytest.mark.parametrize("text, secret", [
    ("mysql --user root --password hunter2xyz mydb", "hunter2xyz"),
    ("deploy --api-key abcd1234efgh --verbose", "abcd1234efgh"),
    ("cli login --token s3cr3tvalue", "s3cr3tvalue"),
    ("git clone https://alice:pa55w0rd@example.com/repo.git", "pa55w0rd"),
    ("curl 'postgres://admin:longpass99@db.local:5432/app'", "longpass99"),
])
def test_cli_flag_and_url_credentials_redacted(text, secret):
    assert secret not in memfacts.redact(text)


@pytest.mark.parametrize("text, secret", [
    ('{"password": "hunter2xyz"}', "hunter2xyz"),
    ("{'api_key': 'abcd1234efgh'}", "abcd1234efgh"),
    ('{"db": {"client_secret":"s3cr3tvalue"}}', "s3cr3tvalue"),
])
def test_quoted_key_json_and_dict_secrets_redacted(text, secret):
    assert secret not in memfacts.redact(text)


def test_redact_keeps_plain_urls_and_flags():
    text = "git clone https://example.com/repo.git --depth 1"
    assert memfacts.redact(text) == text


# ---- redaction gaps: more token formats, paths, unfinished calls, cut-off text ----

@pytest.mark.parametrize("text, secret", [
    ("STRIPE=sk_live_FAKE1234567890abcdefgh", "sk_live_FAKE1234567890abcdefgh"),
    ("key AIzaFAKEfakeFAKEfakeFAKEfakeFAKEfake123 used", "AIzaFAKEfakeFAKEfakeFAKEfakeFAKEfake123"),
    ("login with hf_FAKEfakeFAKEfakeFAKEfakeFAKEfake12", "hf_FAKEfakeFAKEfakeFAKEfakeFAKEfake12"),
    ("git clone with glpat-" + "FAKEfakeFAKEfake1234", "glpat-" + "FAKEfakeFAKEfake1234"),
    ("npm publish npm_FAKEfakeFAKEfakeFAKEfakeFAKEfake1234", "npm_FAKEfakeFAKEfakeFAKEfakeFAKEfake1234"),
    ("curl -u alice:hunter2pw https://x.example", "hunter2pw"),
    ("curl --user alice:hunter2pw https://x.example", "hunter2pw"),
    ("sshpass -p hunter2pw ssh host", "hunter2pw"),
    ('export DB_PASSWORD="my long pass phrase"', "pass phrase"),
])
def test_more_secret_formats_redacted(text, secret):
    assert secret not in memfacts.redact(text)


def test_secret_cut_by_length_limit_is_still_redacted():
    secret = "ghp_FAKEfakeFAKEfakeFAKEfake1234567890"
    content = "# " + "x" * (memfacts.ARG_MAX - 18) + " " + secret + "\nbody"
    inp = {"file_path": "/a/b.py", "content": content}
    facts = memfacts.row_facts("Write", inp, {"type": "create"})
    assert secret[:14] not in "\n".join(v for _, v in facts)


@pytest.mark.parametrize("text, secret", [
    ("export API_KEY=\\\nsplitSecretPart1ABCDEF", "splitSecretPart1ABCDEF"),
    ("export API_KEY=\\\n  splitSecretPart1ABCDEF", "splitSecretPart1ABCDEF"),
    ("export DB_PASSWORD=\"first part \\\nsecond part\"", "second part"),
    ("deploy --api-key \\\nabcd1234efgh --verbose", "abcd1234efgh"),
    ("curl -s \\\n -u admin:curlPass88 http://x", "curlPass88"),
    ("sshpass \\\n -p sshPassWord77 ssh a@b", "sshPassWord77"),
    ("mysql -p'mysqlPw!zz9' db", "mysqlPw!zz9"),
    ("mysqldump -u root -pmysqlPw9 db", "mysqlPw9"),
    ("export CS='AccountName=x;AccountKey=Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MA=='", "Zm9vYmFyYmF6"),
    ("echo SK" + "0123456789abcdef0123456789abcdef", "0123456789abcdef0123456789abcdef"),
    ("echo SG.abcdefghijklmnopqrstuv.wxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123", "abcdefghijklmnopqrstuv"),
])
def test_continued_lines_mysql_azure_twilio_sendgrid_redacted(text, secret):
    assert secret not in memfacts.redact(text)


def test_redact_keeps_mysql_without_password():
    for text in ("mysql -u root db", "mysql -h host -P 3306 mydb"):
        assert memfacts.redact(text) == text


@pytest.fixture()
def leak(tmp_path, monkeypatch):
    token = "ghp_FAKEfakeFAKEfakeFAKEfake1234567890"
    root = tmp_path / "projects" / "-home-u"
    root.mkdir(parents=True)
    main = root / "sess9.jsonl"
    main.write_text(
        line(type="user", message={"content": "set things up"})
        + use("w1", "Write", {"file_path": f"/x/{token}.txt", "content": "hi"})
        + result("w1", {"type": "create"})
        + use("e1", "Edit", {"file_path": f"/x/{token}.py", "old_string": "a", "new_string": "b"})
        + result("e1", {"type": "update"})
        + use("b1", "Bash", {"command": f"export GITHUB_TOKEN={token}; sleep 999"}))  # no result yet
    monkeypatch.setattr(memfacts.transcripts, "ROOT", tmp_path / "projects")
    monkeypatch.setattr(memfacts, "SRC_DB", tmp_path / "missing.db")
    monkeypatch.setattr(memfacts, "OUT_DB", tmp_path / "out.db")
    memfacts.sync()
    return token, tmp_path / "out.db"


def test_no_secret_in_any_table_or_in_the_database_file(leak):
    token, path = leak
    db = sqlite3.connect(path)
    tables = [r[0] for r in db.execute("select name from sqlite_master where type='table'")]
    dump = "\n".join(str(row) for t in tables for row in db.execute(f'select * from "{t}"'))
    assert token not in dump and token[:12] not in dump
    assert token.encode() not in path.read_bytes()
    assert db.execute("select count(*) from pending").fetchone()[0] == 1  # the unfinished call was held


# ---- ordinary bad data must not stop sync or check ----

def test_malformed_call_is_logged_and_skipped(tx, capsys):
    db, main = tx
    with open(main, "a") as f:
        f.write(line(type="assistant", message={"content": ["stray text", {"type": "tool_use", "id": "bad1", "name": "Edit",
                                                                         "input": {"file_path": 5}}]})
                + result("bad1", {"type": "update"})
                + use("good1", "Read", {"file_path": "/x/good.py"}) + result("good1", {"file": {"filePath": "/x/good.py"}}))
    memfacts.sync()
    assert ("sess1", 2, "file_path", "/x/good.py") in tx_facts(db, "good1")
    assert "bad1" in capsys.readouterr().err
    memfacts.sync()  # and the next sync is not blocked either


def test_half_of_an_emoji_pair_does_not_stop_sync_and_check_agrees(tx, capsys):
    db, main = tx
    with open(main, "a") as f:
        f.write(line(type="user", message={"content": "cut off emoji \ud83d here"})
                + use("emo1", "Bash", {"command": "echo \ud83d"}) + result("emo1", {"stdout": "\ud83d", "stderr": ""})
                + use("after1", "Read", {"file_path": "/x/after.py"}) + result("after1", {"file": {"filePath": "/x/after.py"}}))
    memfacts.sync()
    memfacts.sync()
    assert ("sess1", 3, "file_path", "/x/after.py") in tx_facts(db, "after1")
    assert db.execute("select text from prompts where session='sess1' and prompt_number=3").fetchone()[0] == "cut off emoji ? here"
    assert db.execute("select value from facts where tool_use_id='emo1' and field='command'").fetchone()[0] == "echo ?"
    capsys.readouterr()
    assert memfacts.check()
    assert "0 not verbatim" in capsys.readouterr().out


def test_load_object_replaces_half_pairs_everywhere_and_keeps_whole_ones():
    obj = memfacts.transcripts.load_object(b'{"a\\ud800": ["x\\ud800y", {"k": "\\ud83d\\ude00"}], "n": 1}')
    assert obj == {"a?": ["x?y", {"k": "\U0001F600"}], "n": 1}


def test_bad_prompt_is_logged_and_skipped_not_fatal(tx, capsys, monkeypatch):
    db, main = tx
    real = memfacts.store_prompt

    def picky(db_, session, n, text, ts):
        if "BADPROMPT" in text:
            raise ValueError("cannot store")
        return real(db_, session, n, text, ts)

    monkeypatch.setattr(memfacts, "store_prompt", picky)
    with open(main, "a") as f:
        f.write(line(type="user", message={"content": "BADPROMPT"})
                + use("p1", "Read", {"file_path": "/x/p1.py"}) + result("p1", {"file": {"filePath": "/x/p1.py"}}))
    memfacts.sync()
    assert ("sess1", 3, "file_path", "/x/p1.py") in tx_facts(db, "p1")
    assert "prompt" in capsys.readouterr().err
    memfacts.sync()


def test_unreadable_session_file_is_skipped_and_retried(tx, capsys, monkeypatch):
    db, main = tx
    other = main.parent / "sess2.jsonl"
    other.write_text(line(type="user", message={"content": "second session"})
                     + use("o2", "Read", {"file_path": "/x/o2.py"}) + result("o2", {"file": {"filePath": "/x/o2.py"}}))
    real = memfacts.transcripts.read_lines

    def refuse(path, offset):
        if path == main:
            raise PermissionError(13, "Permission denied")
        return real(path, offset)

    monkeypatch.setattr(memfacts.transcripts, "read_lines", refuse)
    with open(main, "a") as f:
        f.write(use("m9", "Read", {"file_path": "/x/m9.py"}) + result("m9", {"file": {"filePath": "/x/m9.py"}}))
    memfacts.sync()
    err = capsys.readouterr().err
    assert f"skipped {main}: " in err and "Permission denied" in err
    assert tx_facts(db, "o2") and not tx_facts(db, "m9")
    monkeypatch.setattr(memfacts.transcripts, "read_lines", real)
    memfacts.sync()
    assert tx_facts(db, "m9")


def test_file_that_vanishes_between_listing_and_reading_is_skipped(tx, capsys):
    db, main = tx
    ghost = main.parent / "ghost.jsonl"
    ghost.write_text("x\n")
    real = memfacts.transcripts.transcript_files
    memfacts.transcripts.transcript_files = lambda: real() + [ghost.with_name("gone.jsonl")]
    try:
        memfacts.sync()
    finally:
        memfacts.transcripts.transcript_files = real
    assert f"skipped {ghost.with_name('gone.jsonl')}: " in capsys.readouterr().err


def test_check_counts_facts_whose_source_file_is_gone(tx, capsys):
    db, main = tx
    main.unlink()
    assert memfacts.check() is True  # nothing is wrong with a fact whose source is gone, but it is not verified
    out = capsys.readouterr().out
    assert "source gone" in out and "0 not verbatim" in out
    assert "verified" in out


def test_check_reports_changed_source_and_still_exits_nonzero(tx, capsys):
    db, main = tx
    main.write_text(main.read_text().replace("git push > push.log", "git push > pusX.log"))
    assert memfacts.check() is False
    assert "not verbatim" in capsys.readouterr().out


def test_sync_says_why_when_there_is_no_session_folder(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(memfacts.transcripts, "ROOT", tmp_path / "nowhere")
    monkeypatch.setattr(memfacts, "SRC_DB", tmp_path / "missing.db")
    monkeypatch.setattr(memfacts, "OUT_DB", tmp_path / "out.db")
    memfacts.sync()
    assert "no Claude Code session folder" in capsys.readouterr().err


# ---- the command line: bad input gives one clear line and exit 2, never a traceback ----

@pytest.mark.parametrize("argv", [
    ["recent", "abc"], ["recent", "1e999"], ["recent", "99999999999999999999"], ["recent", "-5"], ["recent", "0"],
    ["prune", "nan"], ["prune", "abc"], ["prune", "-1"], ["prune", "99999999999999999999"],
    ["task", "zz", "abc"], ["task", "zz", "99999999999999999999"], ["task", "zz", "-1"],
])
def test_bad_numbers_give_one_line_and_exit_2(tx, capsys, argv):
    capsys.readouterr()
    with pytest.raises(SystemExit) as stop:
        memfacts.main(["memfacts.py", *argv])
    out = capsys.readouterr()
    assert stop.value.code == 2
    assert out.out == "" and out.err.startswith("memfacts: ") and len(out.err.strip().splitlines()) == 1


def test_good_numbers_still_work(tx, capsys):
    memfacts.main(["memfacts.py", "recent", "5"])
    memfacts.main(["memfacts.py", "task", "sess1", "1"])
    memfacts.main(["memfacts.py", "prune", "365"])
    assert "pruned 0 tasks older than 365 days" in capsys.readouterr().out


@pytest.mark.parametrize("words", [['"'], ["'*'"], ["a", '"b'], ["x*", "OR", "NOT"], ["(", ")"], ["AND"], ["near/2"], ["col:x"], [""], ["-x"]])
def test_find_takes_any_text_as_plain_words(tx, words):
    memfacts.find(words)


def test_find_still_finds_words_with_quotes_and_punctuation_around(tx, capsys):
    capsys.readouterr()
    memfacts.find(['"push"'])
    assert "push" in capsys.readouterr().out
