# memfacts: searchable memory for Claude Code, copied by code

memfacts copies facts from Claude Code's session files (`~/.claude/projects`) into one SQLite file: the commands
run, files written, errors seen and what you asked. A program does the copying, not a model, so nothing is
paraphrased or invented. `memfacts.py check` re-reads each fact's source and proves the fact is a verbatim copy.
Secrets are redacted by pattern before storage (patterns can miss some).

Requirements: Python 3 with SQLite FTS5 (CI runs 3.12), standard library only. The optional timers need Linux with systemd.

## Try it in 10 seconds, no GPU, no model, no real history

```sh
git clone <this repo> && cd memfacts
sh demo.sh
```

`demo.sh` writes a made-up session containing a fake token to a temp folder, then runs the real commands on it
(`HOME` is not touched). Output, paths shortened:

```
$ memfacts.py find pytest
demo-ses#1	Bash.command	'export [REDACTED]; pytest tests/test_cart.py'
demo-ses#1	Bash.command	'pytest tests/test_cart.py > test.log'

$ memfacts.py check
checked 16 facts: 16 verified, 0 not verbatim, 0 source gone

(the source session file was just changed behind the store's back)
$ memfacts.py check
NOT VERBATIM fact 1 (src tx:.../demo-session.jsonl:174:447) command: "grep -n 'def total' shop/cart.py"
checked 16 facts: 15 verified, 1 not verbatim, 0 source gone
```

The second `check` exits with code 1. Full script output: `sh demo.sh`.

## Why

Memory tools for coding agents usually ask a model to write notes about what happened, and those notes can be
wrong. In a 30-note trial of such a tool, 8 notes (27%) held at least one claim not supported by the tool call
they were linked to, 19 of 325 claims (5.8%) in all. Some of those claims may be true from earlier context, and
one model graded them. Method, limits and the raw counts are in [eval/](eval/README.md); the same folder holds a
10-question search comparison (memfacts answered 8, the note-based tool 9, after tuning on the same questions).

## Use

```sh
python3 memfacts.py sync          # copy new tool-call facts from session files
python3 memfacts.py recent        # recent tasks, one line each
python3 memfacts.py find <words>  # search per task
python3 memfacts.py task <session> <n>   # every fact of one task
python3 memfacts.py check         # every stored fact must be a verbatim copy of its redacted source
python3 memfacts.py prune 90      # drop tasks older than 90 days (sync does this once a day)
```

The store is `~/.local/share/memfacts/memfacts.db`; set `MEMFACTS_DB` to move it and `MEMFACTS_TRANSCRIPTS` to read
another session folder. `sync` also reads a claude-mem database (read-only) when one lies at `~/.claude-mem/claude-mem.db`;
set `MEMFACTS_SRC` to a path that does not exist to turn that off. Known gap: command output is not kept, so a search for text that only appeared in output misses.

### Keep it synced and show recent work at session start

```sh
systemd/install.sh     # sync timer, every 30 s, as a systemd user unit
```

To print recent work at the start of each Claude Code session, add a `SessionStart` hook to
`~/.claude/settings.json` (path to this folder filled in; this hook is not tested by CI):

```json
{"hooks": {"SessionStart": [{"hooks": [{"type": "command",
  "command": "python3 /path/to/memfacts/memfacts.py sync && python3 /path/to/memfacts/memfacts.py recent 15"}]}]}}
```

## Optional: one-line summaries from a model

`why.py` can ask a model for one sentence per task and keep it only if (1) every path, URL, number and name in it
appears as a whole word in the copied facts, and (2) a second small model scores it as supported (at least 0.5).
It is off unless the `MEMFACTS_LLM_*` and `MEMFACTS_SUPPORT_*` settings listed at the top of `why.py` are set;
`systemd/install.sh --with-summaries` also installs its timer, which reads them from `~/.config/memfacts/env`.
A small run is in `eval/summaries.csv`.

## How much does redaction catch?

`python3 eval/redaction.py` runs the redaction patterns over a small corpus of made-up secrets and harmless
look-alikes. Current result: recall 12 of 17 fake secrets redacted (71%), false positives 1 of 10 near-misses
changed.

The five that get through are stored as written:

1. a password mentioned in a plain sentence
2. `pwd=` inside a `psql` connection string
3. `docker login -p`
4. text piped into `chpasswd`
5. a random key with no name next to it

The false positive is `max_tokens=4096`, which is hidden although it is only a setting. The corpus is hand-written
by the author and is not a sample of real sessions, so read the number as a list of known gaps, not as a rate you
can expect on your own history. AWS key IDs, authorization headers with a bare token and private key blocks are
not in this corpus. Treat the database file as sensitive either way.

## Tests

```sh
pip install pytest
python3 -m pytest -q tests/
```

Covers redaction (fake secrets must not reach any table or the database file), verbatim checking, unfinished
and half-written calls, pruning, the installer, the demo and the `why.py` checks with stand-in model calls.

Licence: all rights reserved, published for reading and evaluation; see LICENSE.
