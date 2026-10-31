#!/usr/bin/env python3
"""why — Layer 2: one model-written "why" line per task, kept only if code and jev find it in the facts.

  why.py run <session> <n> [...]   write + check the line for each task (pairs of session prefix, prompt number)
  why.py sample <k>                pick k recent finished tasks (one per session) and run them
  why.py idle [max]                queue: write up to max lines (default 3), newest finished task first,
                                   only while every Qwen slot is idle; stops the moment Qwen gets busy

A task = one user prompt and the tool calls up to the next prompt. Qwen sees only that task's prompt and
facts (memfacts.db), one request at a time. Check 1 (code): every path, URL, number, and name in the line
must appear in the facts or prompt. Check 2: jev grounded (noul) >= 0.5, same pattern as
~/spaces/biz/outreach/hookcheck.py. Fail either = line dropped, facts stay.
"""
import json
import re
import sys
import time
import urllib.request

import memfacts

QWEN = "http://192.168.1.10:8081/v1/chat/completions"
QWEN_KEY = "vlm"
SLOTS = "http://192.168.1.10:8081/slots"
QUIET_SECS = 600  # a task with no later prompt counts as finished after 10 min without new facts
JEV = "http://192.168.1.10:8099/v1/systemone"
GROUNDED_MIN = 0.5
FACTS_MAX = 6000
ASK = ("Below are the user's request and the exact facts recorded from the tool calls that followed it.\n"
       "Write ONE plain sentence (max 30 words): what was done and why. Use only names, paths and numbers that "
       "appear below; if the reason is not shown, say only what was done. Start with a lowercase verb. "
       "No markdown, no quotes.\n\n")
JEV_Q = {"grounded": {"type": "noul", "instructions": "Is every claim in the summary supported by the facts? "
                      "Answer no if the summary invents a cause, result, number, name, or detail not in the facts."}}


# ---- task input ----

def task_text(db, session, n):
    p = db.execute("select text from prompts where session like ? and prompt_number=?", (session + "%", n)).fetchone()
    rows = db.execute("select tool, field, value from facts where session like ? and prompt_number=? order by id",
                      (session + "%", n)).fetchall()
    lines = [f"REQUEST: {p[0] if p else ''}"] + [f"{t}.{f}: {v}" for t, f, v in rows if f != "cwd"]
    return "\n".join(lines)[:FACTS_MAX]


# ---- model calls ----

def post(url, body, headers, timeout=600):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def ask_qwen(facts):
    body = {"model": "qwen38-router", "messages": [{"role": "user", "content": ASK + facts}], "max_tokens": 120,
            "temperature": 0.2, "chat_template_kwargs": {"enable_thinking": False}}
    out = post(QWEN, body, {"Authorization": f"Bearer {QWEN_KEY}"})
    return " ".join(out["choices"][0]["message"]["content"].split())


def ask_jev(facts, line):
    out = post(JEV, {"state": {"facts": facts, "summary": line}, "model": "d1-3b", "questions": JEV_Q}, {}, 120)
    return out["answers"]["grounded"]["noul"]


# ---- check 1: named things must be in the facts ----

NAMED_RES = [
    re.compile(r"https?://\S+"),
    re.compile(r"[~\w.-]*/[\w./-]+"),
    re.compile(r"\b[\w-]*\d[\w.-]*\b"),
    re.compile(r"\b\w+(?:[._]\w+)+\b"),
    re.compile(r"(?<![.!?]\s)(?<!^)\b[A-Z][a-zA-Z]+\b"),
]


def named_things(line):
    found = {m.group(0).rstrip(".,;:)") for rx in NAMED_RES for m in rx.finditer(line)}
    return {t for t in found if t}


def unsupported(line, facts):
    low = facts.lower()
    return sorted(t for t in named_things(line) if t.lower() not in low)


# ---- run ----

def verdict(missing, grounded):
    if missing:
        return "drop:names"
    return "keep" if grounded >= GROUNDED_MIN else "drop:jev"


def run_task(db, session, n):
    facts = task_text(db, session, n)
    t0 = time.time()
    line = ask_qwen(facts)
    missing = unsupported(line, facts)
    grounded = ask_jev(facts, line)
    row = {"session": session, "n": n, "line": line, "missing": missing, "grounded": round(grounded, 2),
           "verdict": verdict(missing, grounded), "secs": round(time.time() - t0, 1)}
    db.execute("create table if not exists why(session text, n integer, line text, verdict text, detail text, ts integer)")
    db.execute("insert into why values (?,?,?,?,?,?)", (session, n, line, row["verdict"], json.dumps(row), int(time.time())))
    db.commit()
    return row


def sample_tasks(db, k):
    q = ("select session, prompt_number, count(*) c from facts where field != 'cwd' group by 1, 2"
         " having c between 3 and 40 order by max(ts) desc")
    seen, out = set(), []
    for s, n, _ in db.execute(q):
        if s not in seen and db.execute("select 1 from prompts where session=? and prompt_number=?", (s, n)).fetchone():
            seen.add(s)
            out.append((s, n))
        if len(out) == k:
            break
    return out


# ---- idle queue ----

def qwen_idle():
    try:
        req = urllib.request.Request(SLOTS, headers={"Authorization": f"Bearer {QWEN_KEY}"})
        slots = json.loads(urllib.request.urlopen(req, timeout=5).read())
    except (OSError, ValueError):
        return False
    return not any(sl.get("is_processing") for sl in slots)


def pending_tasks(db, limit):
    db.execute("create table if not exists why(session text, n integer, line text, verdict text, detail text, ts integer)")
    q = ("select f.session, f.prompt_number from facts f where f.field != 'cwd'"
         " and not exists (select 1 from why w where w.session = f.session and w.n = f.prompt_number)"
         " group by 1, 2 having (max(f.ts) < ? or exists (select 1 from prompts p where p.session = f.session"
         " and p.prompt_number > f.prompt_number)) order by max(f.ts) desc limit ?")
    return db.execute(q, (int(time.time()) - QUIET_SECS, limit)).fetchall()


def run_idle(db, most):
    done = 0
    for s, n in pending_tasks(db, most):
        if not qwen_idle():
            break
        print(json.dumps(run_task(db, s, n), ensure_ascii=False), flush=True)
        done += 1
    print(f"why idle: {done} written")


def main(argv):
    db = memfacts.open_store()
    if argv[1:2] == ["sample"]:
        tasks = sample_tasks(db, int(argv[2]))[1:]  # skip newest: it may still be running
    elif argv[1:2] == ["idle"]:
        return run_idle(db, int(argv[2]) if len(argv) > 2 else 3)
    elif argv[1:2] == ["run"]:
        tasks = [(argv[i], int(argv[i + 1])) for i in range(2, len(argv), 2)]
    else:
        print(__doc__)
        sys.exit(2)
    for s, n in tasks:
        print(json.dumps(run_task(db, s, n), ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main(sys.argv)
