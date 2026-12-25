#!/usr/bin/env python3
"""memfacts — memory facts copied from tool calls by code, never written by a model.

  memfacts.py sync                 copy new tool calls into facts: Claude Code transcripts first, then claude-mem.db
                                   rows (read-only) for calls the transcripts no longer have
  memfacts.py find <words...>      search facts (FTS5), newest first
  memfacts.py task <session> <n>   all facts of one task (session prefix ok, n = prompt number)
  memfacts.py check                every stored fact must be a verbatim copy of its redacted source
  memfacts.py prune [days]         drop tasks older than days (default 90) and shrink the file; sync runs it daily
  memfacts.py recent [k]           last k tasks (default 15) for session start: prompt + checked why-line or files

Sources stay where they are; this store keeps only short copied fields keyed by tool_use_id, each with its
source location, secrets redacted (by pattern) before storing.
"""
import json
import os
import re
import sqlite3
import sys
import time
from bisect import bisect_left
from pathlib import Path

import transcripts

SRC_DB = Path(os.environ.get("MEMFACTS_SRC", Path.home() / ".claude-mem/claude-mem.db"))
OUT_DB = Path(os.environ.get("MEMFACTS_DB", Path.home() / ".local/share/memfacts/memfacts.db"))
CMD_MAX, ERR_MAX, ERR_LINES, PROMPT_MAX, ARG_MAX = 300, 300, 5, 500, 200
ERR_RE = re.compile(r"error|fail|traceback|denied|exception|not found", re.I)
EXIT_RE = re.compile(r"^Exit code (\d+)")
ARG_KEYS = ("description", "query", "url", "file_path", "path", "pattern", "action", "title",
            "list", "to", "subagent_type", "skill", "type_url")


# ---- redaction ----

SECRET_RES = [
    re.compile(r"\b(sk|pk|rk)-[A-Za-z0-9_-]{16,}|\b(sk|pk|rk)_(live|test)_[A-Za-z0-9]{12,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}|\bhf_[A-Za-z0-9]{20,}|\bglpat-[A-Za-z0-9_-]{16,}|\bnpm_[A-Za-z0-9]{20,}"),
    re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abpors]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"""(?i)\b(cookie|set-cookie|authorization)\s*:\s*[^\n'"]+"""),
    re.compile(r"(?i)\b[A-Z0-9_]*(password|passwd|secret|token|api[_-]?key|access[_-]?key|account[_-]?key|private[_-]?key)[A-Z0-9_]*"
               r"""["']?\s*[=:](?:\\?\s)*(?:"(?:\\\n|[^"\n]){4,}"|'(?:\\\n|[^'\n]){4,}'|["']?(?:\\\n|[^\s"',;]){4,})"""),
    re.compile(r"(?i)(?<![\w-])--?[a-z0-9-]*(password|passwd|secret|token|api-?key|access-?key|private-?key)[a-z0-9-]*"
               r"""(?:\\?\s)+["']?(?!\\\s)[^\s"',;-](?:\\\n|[^\s"',;]){3,}"""),
    re.compile(r"(?i)\bcurl\b(?:\\\n|[^\n|;&]){0,2000}?\s(-u|--user)(?:\\?\s|=)+['\"]?[^\s:'\"]+:[^\s'\"]+"),
    re.compile(r"(?i)\bsshpass(?:\\?\s)+-p(?:\\?\s)*['\"]?[^\s'\"\\]+"),
    re.compile(r"(?i)\b(mysql|mysqldump|mysqladmin|mariadb)\b(?:\\\n|[^\n|;&]){0,500}?\s-p['\"]?[^\s'\"\\][^\s'\"]*"),
    re.compile(r"\bSK[0-9a-f]{32}\b|\bSG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@'\"]+:[^/\s@'\"]+@"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)"),
]


def redact(text):
    for rx in SECRET_RES:
        text = rx.sub("[REDACTED]", text)
    return text


def redact_all(obj):
    """The same JSON value with every string redacted (used before anything is stored)."""
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: redact_all(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_all(v) for v in obj]
    return obj


# ---- reading the source (read-only) ----

def open_source():
    return sqlite3.connect(f"file:{SRC_DB}?mode=ro", uri=True)


def new_tool_rows(src, after_id, limit=5000):
    q = ("select id, tool_use_id, content_session_id, prompt_number, project, tool_name, tool_input,"
         " tool_response, cwd, created_at_epoch from tool_uses where id > ? order by id limit ?")
    return src.execute(q, (after_id, limit)).fetchall()


def new_prompt_rows(src, after_id):
    q = ("select id, content_session_id, prompt_number, prompt_text, created_at_epoch"
         " from user_prompts where id > ? order by id")
    return src.execute(q, (after_id,)).fetchall()


def parse_json(text):
    try:
        return transcripts.load_object(text.encode("utf-8", "replace")) if text else {}
    except ValueError:
        return {"text": text}


# ---- source text (what every fact must be copied from) ----

def string_leaves(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from string_leaves(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from string_leaves(v)


def source_text(tool_input, tool_response, cwd):
    parts = list(string_leaves(tool_input)) + list(string_leaves(tool_response)) + [cwd or ""]
    return redact("\n".join(parts))


# ---- per-tool fact rules ----

def first_line(text, limit):
    return text.strip().splitlines()[0][:limit] if text and text.strip() else ""


def error_lines(text):
    hits = [l.strip()[:ERR_MAX] for l in text.splitlines() if ERR_RE.search(l)]
    return hits[:ERR_LINES]


PATH_RE = re.compile(r"[\w./~${}:+@%,-]+")
HEREDOC_RE = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?")
END_RE = re.compile(r"^[^\S\n]*(\w+)", re.M)


def shell_only(command):
    """Command with heredoc bodies cut out, so their text is not read as shell."""
    newlines = [i for i, c in enumerate(command) if c == "\n"]
    ends = {}
    for m in END_RE.finditer(command):
        ends.setdefault(m[1], []).append(m.span(1))
    kept, done = [], 0
    for m in HEREDOC_RE.finditer(command):
        if m.start() < done:
            continue
        n = bisect_left(newlines, m.end())
        if n + 1 >= len(newlines):
            break
        spans = ends.get(m[1], [])
        i = bisect_left(spans, (newlines[n + 1] + 1,))
        if i < len(spans):
            kept.append(command[done:m.start()])
            done = spans[i][1]
    return "".join(kept) + command[done:]


def written_paths(command):
    command = shell_only(command)
    paths = re.findall(r"(?:^|[^0-9&=>-])>>?\s*([^\s;&|<>]+)", command)
    paths += re.findall(r"\btee\s+(?:-a\s+)?([^\s;&|<>]+)", command)
    paths += [m[-1] for m in (re.findall(r"\b(?:cp|mv)\s+(?:-\w+\s+)*((?:[^\s;&|]+\s+)+?)([^\s;&|]+)(?=\s*(?:$|[;&|]))", command))]
    return [p for p in paths if PATH_RE.fullmatch(p) and not p.startswith("-") and p != "/dev/null"]


def bash_facts(inp, resp):
    cmd = redact(str(inp.get("command", "")))
    facts = [("command", cmd[:CMD_MAX])]
    if inp.get("description"):
        facts.append(("description", redact(inp["description"])[:ARG_MAX]))
    err = redact(str(resp.get("error", "")))
    code = EXIT_RE.match(err)
    if code:
        facts.append(("exit", code.group(1)))
    stderr = redact(str(resp.get("stderr", "")))
    facts += [("error", l) for l in error_lines(err + "\n" + stderr)]
    facts += [("wrote", p) for p in written_paths(cmd)]
    return facts


def doc_line(content):
    m = re.search(r'^\s*(?:"""|\'\'\'|//+!?|#(?!!)|/\*+|<!--)\s*(\S[^\n]*)', content or "", re.M)
    return m.group(1).strip()[:ARG_MAX] if m else ""


def write_facts(inp, resp):
    facts = [("path", redact(inp.get("file_path", "")))]
    if resp.get("type"):
        facts.append(("action", resp["type"]))
    doc = doc_line(redact(inp.get("content", "")))
    return facts + ([("doc", doc)] if doc else [])


def edit_facts(inp, resp):
    return [("path", redact(inp.get("file_path", "")))]


def arg_facts(inp, resp):
    facts = [(k, redact(str(inp[k]))[:ARG_MAX]) for k in ARG_KEYS if isinstance(inp.get(k), str) and inp[k]]
    for k in ("status", "url"):
        if isinstance(resp, dict) and isinstance(resp.get(k), str) and resp[k]:
            facts.append((f"result_{k}", redact(resp[k])[:ARG_MAX]))
    return facts


RULES = {"Bash": bash_facts, "Write": write_facts, "Edit": edit_facts}
SKIP = {"ToolSearch", "TaskStop", "ScheduleWakeup"}


def row_facts(tool, inp, resp):
    if tool in SKIP:
        return []
    facts = RULES.get(tool, arg_facts)(inp, resp if isinstance(resp, dict) else {})
    return [(f, v) for f, v in facts if v]


# ---- store ----

SCHEMA = """
create table if not exists facts(id integer primary key, src text, tool_use_id text, session text,
  prompt_number integer, project text, tool text, field text, value text, ts integer);
create index if not exists facts_task on facts(session, prompt_number);
create index if not exists facts_tuid on facts(tool_use_id);
create table if not exists done(tool_use_id text primary key);
create table if not exists prompts(session text, prompt_number integer, text text, ts integer,
  primary key(session, prompt_number));
create table if not exists pending(tool_use_id text primary key, session text, prompt_number integer, project text,
  tool text, input text, cwd text, ts integer, path text, offset integer);
create table if not exists files(path text primary key, offset integer, prompt_n integer);
create virtual table if not exists facts_fts using fts5(value, field, tool, project, content='facts', content_rowid='id');
create trigger if not exists facts_ai after insert on facts begin
  insert into facts_fts(rowid, value, field, tool, project) values (new.id, new.value, new.field, new.tool, new.project);
end;
create trigger if not exists facts_ad after delete on facts begin
  insert into facts_fts(facts_fts, rowid, value, field, tool, project) values ('delete', old.id, old.value, old.field, old.tool, old.project);
end;
create table if not exists cursor(name text primary key, last_id integer);
create virtual table if not exists task_fts using fts5(session unindexed, n unindexed, body);
"""
PENDING_MAX_SECS = 3600  # a call with no result after 1 h (killed session) keeps its input facts only


def open_store():
    OUT_DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(OUT_DB)
    db.executescript(SCHEMA)
    return db


def get_cursor(db, name):
    row = db.execute("select last_id from cursor where name=?", (name,)).fetchone()
    return row[0] if row else 0


def set_cursor(db, name, last_id):
    db.execute("insert into cursor values(?,?) on conflict(name) do update set last_id=excluded.last_id", (name, last_id))


def is_done(db, tool_use_id):
    return db.execute("select 1 from done where tool_use_id=?", (tool_use_id,)).fetchone() is not None


def store_facts(db, call, inp, resp, src):
    """call = (tool_use_id, session, prompt_number, project, tool, cwd, ts). Returns facts stored."""
    tuid, sess, pn, proj, tool, cwd, ts = call
    facts = row_facts(tool, inp if isinstance(inp, dict) else {}, resp)
    if facts and cwd and tool == "Bash":
        facts.append(("cwd", redact(cwd)))
    db.executemany("insert into facts(src, tool_use_id, session, prompt_number, project, tool, field, value, ts)"
                   " values (?,?,?,?,?,?,?,?,?)", [(src, tuid, sess, pn, proj, tool, f, v, ts) for f, v in facts])
    db.execute("insert or ignore into done values (?)", (tuid,))
    return len(facts)


def store_prompt(db, session, n, text, ts):
    db.execute("insert or ignore into prompts values (?,?,?,?)", (session, n, redact(text or "")[:PROMPT_MAX], ts))


# ---- source 1: Claude Code transcripts (main) ----

def file_state(db, path):
    row = db.execute("select offset, prompt_n from files where path=?", (str(path),)).fetchone()
    return row or (0, 0)


def hold_call(db, path, off, obj, session, n, use):
    tuid, tool, inp = use
    if is_done(db, tuid):
        return
    cwd = redact(obj.get("cwd") or "")
    db.execute("insert or replace into pending values (?,?,?,?,?,?,?,?,?,?)",
               (tuid, session, n, Path(cwd).name, tool, json.dumps(redact_all(inp)), cwd, transcripts.epoch(obj), str(path), off))


def finish_call(db, path, off, tuid, resp):
    row = db.execute("select tool_use_id, session, prompt_number, project, tool, cwd, ts, input, offset"
                     " from pending where tool_use_id=?", (tuid,)).fetchone()
    if not row:
        return 0
    db.execute("delete from pending where tool_use_id=?", (tuid,))
    return store_facts(db, row[:7], json.loads(row[7]), resp, f"tx:{path}:{row[8]}:{off}")


def skip_bad_call(what, fn, *args):
    """Run one step for one prompt or tool call; a malformed one is logged and skipped so it cannot block every later sync."""
    try:
        return fn(*args)
    except (TypeError, ValueError, AttributeError, KeyError, IndexError) as e:
        print(f"skipped malformed {what}: {type(e).__name__}: {e}", file=sys.stderr)
        return 0


def read_transcript(db, path):
    offset, n = file_state(db, path)
    lines, new_offset = transcripts.read_lines(path, offset)
    session, stored = transcripts.session_of(path), 0
    for off, obj in lines:
        text = transcripts.prompt_text(obj)
        if text is not None:
            n += 1
            skip_bad_call(f"prompt {n}", store_prompt, db, session, n, text, transcripts.epoch(obj))
        for use in transcripts.tool_uses(obj):
            skip_bad_call(f"tool call {use[0]}", hold_call, db, path, off, obj, session, n, use)
        for tuid, resp in transcripts.tool_results(obj):
            stored += skip_bad_call(f"tool call {tuid}", finish_call, db, path, off, tuid, resp) or 0
    db.execute("insert or replace into files values (?,?,?)", (str(path), new_offset, n))
    return len(lines), stored


def flush_stale(db, now):
    rows = db.execute("select tool_use_id, session, prompt_number, project, tool, cwd, ts, input, path, offset"
                      " from pending where ts < ?", (now - PENDING_MAX_SECS,)).fetchall()
    for r in rows:
        store_facts(db, r[:7], json.loads(r[7]), {}, f"tx:{r[8]}:{r[9]}:")
        db.execute("delete from pending where tool_use_id=?", (r[0],))
    return len(rows)


def sync_transcripts(db):
    n_lines = n_facts = 0
    for path in transcripts.transcript_files():
        try:
            if path.stat().st_size > file_state(db, path)[0]:
                lines, facts = read_transcript(db, path)
                n_lines, n_facts = n_lines + lines, n_facts + facts
                db.commit()
        except OSError as e:  # no permission, or deleted in between: the next sync tries this file again
            db.rollback()
            print(f"skipped {path}: {e.strerror or e}", file=sys.stderr)
    return n_lines, n_facts


# ---- source 2: claude-mem.db (only calls the transcripts no longer have) ----

def sync_claude_mem(db):
    if not SRC_DB.exists():
        return 0
    src, n_facts = open_source(), 0
    while rows := new_tool_rows(src, get_cursor(db, "tool_uses")):
        for rid, tuid, sess, pn, proj, tool, tin, tresp, cwd, ts in rows:
            if not is_done(db, tuid):
                n_facts += store_facts(db, (tuid, sess, pn, proj, tool, cwd, ts), parse_json(tin), parse_json(tresp), f"cm:{rid}")
        set_cursor(db, "tool_uses", rows[-1][0])
        db.commit()
    for rid, sess, pn, text, ts in new_prompt_rows(src, get_cursor(db, "user_prompts")):
        store_prompt(db, sess, pn, text, ts)
        set_cursor(db, "user_prompts", rid)
    return n_facts


# ---- cleanup (keeps the store small) ----

KEEP_DAYS = 90
PRUNE_EVERY_SECS = 86400


def old_tasks(db, cutoff):
    """Tasks whose newest fact is older than cutoff (a task is kept or dropped whole)."""
    return db.execute("select session, prompt_number from facts group by 1, 2 having max(ts) < ?", (cutoff,)).fetchall()


def drop_task(db, session, n):
    db.execute("delete from facts where session=? and prompt_number=?", (session, n))
    db.execute("delete from prompts where session=? and prompt_number=?", (session, n))
    db.execute("delete from task_fts where session=? and n=?", (session, n))
    if db.execute("select 1 from sqlite_master where name='why'").fetchone():
        db.execute("delete from why where session=? and n=?", (session, n))


def drop_old_rows(db, cutoff):
    """Prompts without facts, unfinished calls, and done-ids past the cutoff (done-ids only block re-import)."""
    db.execute("delete from prompts where ts < ?", (cutoff,))
    db.execute("delete from pending where ts < ?", (cutoff,))
    db.execute("delete from done where tool_use_id not in (select tool_use_id from facts)"
               " and tool_use_id not in (select tool_use_id from pending)")


def drop_gone_files(db):
    """Cursor rows of transcripts Claude Code has deleted."""
    gone = [p for (p,) in db.execute("select path from files") if not Path(p).exists()]
    db.executemany("delete from files where path=?", [(p,) for p in gone])
    return len(gone)


def prune(days=KEEP_DAYS, db=None):
    db = db or open_store()
    cutoff = int(time.time()) - days * 86400
    tasks = old_tasks(db, cutoff)
    for session, n in tasks:
        drop_task(db, session, n)
    drop_old_rows(db, cutoff)
    gone = drop_gone_files(db)
    set_cursor(db, "pruned_at", int(time.time()))
    db.commit()
    db.execute("vacuum")
    print(f"pruned {len(tasks)} tasks older than {days} days, {gone} gone transcript files")


def prune_due(db):
    return int(time.time()) - get_cursor(db, "pruned_at") > PRUNE_EVERY_SECS


# ---- commands ----

def sync():
    if not transcripts.ROOT.is_dir():
        print(f"memfacts: no Claude Code session folder at {transcripts.ROOT} (set MEMFACTS_TRANSCRIPTS)", file=sys.stderr)
    db = open_store()
    n_lines, n_tx = sync_transcripts(db)
    n_stale = flush_stale(db, int(time.time()))
    n_cm = sync_claude_mem(db)
    tasks = touched_tasks(db, get_cursor(db, "task_index"))
    for session, n in tasks:
        index_task(db, session, n)
    set_cursor(db, "task_index", db.execute("select coalesce(max(id), 0) from facts").fetchone()[0])
    db.commit()
    if prune_due(db):
        prune(db=db)
    print(f"synced {n_lines} transcript lines -> {n_tx} facts, {n_stale} unfinished calls, "
          f"{n_cm} facts from claude-mem, {len(tasks)} tasks indexed")


# ---- task index (one search doc per task: prompt + all its facts) ----

def touched_tasks(db, after_fact_id):
    return db.execute("select distinct session, prompt_number from facts where id > ?", (after_fact_id,)).fetchall()


def task_body(db, session, n):
    p = db.execute("select text from prompts where session=? and prompt_number=?", (session, n)).fetchone()
    vals = [v for (v,) in db.execute("select value from facts where session=? and prompt_number=? and field != 'cwd'",
                                     (session, n))]
    return "\n".join(([p[0]] if p else []) + vals)


def index_task(db, session, n):
    db.execute("delete from task_fts where session=? and n=?", (session, n))
    db.execute("insert into task_fts(session, n, body) values (?,?,?)", (session, n, task_body(db, session, n)))


def fts_query(words, joiner):
    """Every word as a quoted FTS5 phrase (a quote inside is doubled), so any text is plain words."""
    toks = " ".join(words).split()
    return f" {joiner} ".join('"' + t.replace('"', '""') + '"' for t in toks)


def matching_tasks(db, words, k):
    """Tasks holding all words (best first); if none, tasks holding any word."""
    q = "select session, n from task_fts where task_fts match ? order by bm25(task_fts) limit ?"
    if not fts_query(words, "AND"):
        return []
    return (db.execute(q, (fts_query(words, "AND"), k)).fetchall()
            or db.execute(q, (fts_query(words, "OR"), k)).fetchall())


def task_hits(db, session, n, words):
    """Facts of one task that contain a query word."""
    low = [w.lower() for w in re.findall(r"\w+", " ".join(words))]
    rows = db.execute("select tool, field, value from facts where session=? and prompt_number=? and field != 'cwd'"
                      " order by id", (session, n)).fetchall()
    return [(session, n, t, f, v) for t, f, v in rows if any(w in v.lower() for w in low)]


def search(db, words, tasks=5):
    return [h for s, n in matching_tasks(db, words, tasks) for h in task_hits(db, s, n, words)]


def find(words):
    for s, pn, tool, field, value in search(open_store(), words):
        print(f"{s[:8]}#{pn}\t{tool}.{field}\t{value[:160]!r}")


def task(session, n):
    db = open_store()
    p = db.execute("select text from prompts where session like ? and prompt_number=?", (session + "%", n)).fetchone()
    if p:
        print(f"prompt\t{p[0][:300]!r}")
    for tool, field, value in db.execute("select tool, field, value from facts where session like ? and prompt_number=?"
                                         " order by id", (session + "%", n)):
        print(f"{tool}.{field}\t{value[:200]!r}")


# ---- recent work (session-start context) ----

RECENT_MIN_FACTS = 3


def recent_tasks(db, k):
    q = ("select session, prompt_number, max(ts) from facts where field != 'cwd' and session not like '%/%'"
         " group by 1, 2 having count(*) >= ? order by 3 desc limit ?")
    return db.execute(q, (RECENT_MIN_FACTS, k)).fetchall()


def kept_why(db, session, n):
    if not db.execute("select 1 from sqlite_master where name='why'").fetchone():
        return None
    row = db.execute("select line from why where session=? and n=? and verdict='keep'", (session, n)).fetchone()
    return row[0] if row else None


def touched_files(db, session, n, most=4):
    rows = db.execute("select distinct value from facts where session=? and prompt_number=?"
                      " and field in ('path', 'wrote') order by id desc limit ?", (session, n, most)).fetchall()
    return [Path(v).name or v for (v,) in rows]


def recent_line(db, session, n, ts):
    p = db.execute("select text from prompts where session=? and prompt_number=?", (session, n)).fetchone()
    ask = " ".join((p[0] if p else "").split())[:90]
    why = kept_why(db, session, n)
    files = touched_files(db, session, n)
    done = f"did: {why}" if why else (f"files: {', '.join(files)}" if files else "")
    when = time.strftime("%m-%d %H:%M", time.localtime(ts))
    return f"- {when} {session[:8]}#{n} asked: {ask!r}" + (f" | {done}" if done else "")


def recent(k=15):
    db = open_store()
    print("# memfacts: recent work (copied from tool calls by code; 'did' lines checked against them)")
    print(f"Details: python3 {Path(__file__).resolve()} task <session> <n> | find <words>")
    for session, n, ts in recent_tasks(db, k):
        print(recent_line(db, session, n, ts))


def src_text(src_db, src):
    """Redacted text of the source a fact was copied from: a claude-mem row or transcript lines."""
    kind, _, rest = src.partition(":")
    if kind == "cm":
        row = src_db and src_db.execute("select tool_input, tool_response, cwd from tool_uses where id=?", (int(rest),)).fetchone()
        return source_text(parse_json(row[0]), parse_json(row[1]), row[2]) if row else None
    path, use_off, res_off = rest.rsplit(":", 2)
    if not Path(path).exists():
        return None
    try:
        objs = [transcripts.read_line_at(path, int(o)) for o in (use_off, res_off) if o]
    except ValueError:  # the file changed: the line is no longer where the fact was copied from
        return ""
    return redact("\n".join(s for o in objs for s in string_leaves(o)))


def unverified_facts():
    """(facts checked, facts not verbatim, facts whose source is gone). A gone source is not counted as wrong."""
    src_db = open_source() if SRC_DB.exists() else None
    bad, total, gone, cache = [], 0, 0, {}
    for fid, src, field, value in open_store().execute("select id, src, field, value from facts order by src"):
        if src not in cache:
            cache = {src: src_text(src_db, src)}
        total += 1
        if cache[src] is None:
            gone += 1
        elif value not in cache[src]:
            bad.append((fid, src, field, value))
    return total, bad, gone


def check():
    total, bad, gone = unverified_facts()
    for fid, rid, field, value in bad[:20]:
        print(f"NOT VERBATIM fact {fid} (src {rid}) {field}: {value[:120]!r}")
    print(f"checked {total} facts: {total - len(bad) - gone} verified, {len(bad)} not verbatim, {gone} source gone")
    return not bad


def number(text, what, lo, hi):
    """An integer from the command line within lo..hi, else one clear line on stderr and exit 2."""
    try:
        value = int(text)
    except ValueError:
        value = None
    if value is None or not lo <= value <= hi:
        print(f"memfacts: {what} must be a whole number from {lo} to {hi}, not {text[:40]!r}", file=sys.stderr)
        sys.exit(2)
    return value


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "sync":
        sync()
    elif cmd == "find" and len(argv) > 2:
        find(argv[2:])
    elif cmd == "task" and len(argv) == 4:
        task(argv[2], number(argv[3], "n", 1, 10**9))
    elif cmd == "prune":
        prune(number(argv[2], "days", 0, 36500) if len(argv) > 2 else KEEP_DAYS)
    elif cmd == "recent":
        recent(number(argv[2], "k", 1, 10000) if len(argv) > 2 else 15)
    elif cmd == "check":
        sys.exit(0 if check() else 1)
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv)
