# memfacts — agent memory with no made-up facts

Coding agents forget everything between sessions, so memory tools ask a model to write notes about what happened. Those notes can be wrong. In a check of 30 such notes (325 claims, graded by a second model and spot-checked by hand), **27% of notes contained at least one claim the session did not support**, and notes arrived about 7 minutes late.

memfacts takes the opposite approach: facts are **copied by code** from the agent's own tool calls (files touched, commands run, what was asked), not written by a model. Secrets are redacted before storage. An optional one-line summary per task is written by a local model only when the GPUs are idle, and is **thrown away** if it names anything not in the copied facts.

- Syncs every 30 seconds via systemd timers; shows recent work at the start of each new session.
- Rebuilt 32k facts from existing transcripts.
- Old tasks pruned after 90 days so the store stays small.
- Known gap: command output is not kept, so a few searches miss.

## Built with

Python, SQLite, systemd timers, a local LLM through an OpenAI-compatible API. Tests: `python3 -m pytest -q tests/`.

## Usage

```sh
python3 memfacts.py sync          # copy new tool-call facts from transcripts
python3 memfacts.py recent        # recent tasks, one line each
python3 memfacts.py find <words>  # search per task
python3 memfacts.py prune 90      # drop tasks older than 90 days
systemd/install.sh                # install the sync + summary timers
```
