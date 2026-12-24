"""transcripts — read Claude Code session files (~/.claude/projects/**/*.jsonl) into prompts, tool calls, results.

Pure reading: no store, no fact rules. memfacts.py decides what to keep. A file is read from a byte offset;
a last line without its newline (still being written) is left for the next read.
"""
import json
import os
from datetime import datetime
from pathlib import Path

ROOT = Path(os.environ.get("MEMFACTS_TRANSCRIPTS", Path.home() / ".claude/projects"))
SKIP_DIRS = ("-claude-mem-observer-sessions",)  # claude-mem's own note-writer sessions
NOT_PROMPTS = ("<task-notification>", "<agent-message", "Your claude.ai usage limit has reset", "<local-command", "<command-", "<bash-input>", "<bash-stdout>", "<bash-stderr>")


def transcript_files():
    return sorted(p for p in ROOT.rglob("*.jsonl") if not any(d in p.parts for d in SKIP_DIRS))


def session_of(path):
    """Main session = file stem; a subagent = '<parent session>/<agent file stem>'."""
    return f"{path.parent.parent.name}/{path.stem}" if path.parent.name == "subagents" else path.stem


def no_half_pairs(obj):
    """The same JSON value with half of a cut-off emoji pair replaced by "?": SQLite cannot store it."""
    if isinstance(obj, str):
        return obj.encode("utf-8", "replace").decode("utf-8")
    if isinstance(obj, dict):
        return {no_half_pairs(k): no_half_pairs(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [no_half_pairs(v) for v in obj]
    return obj


def load_object(raw):
    obj = json.loads(raw)
    return no_half_pairs(obj) if b"\\ud" in raw.lower() else obj


def parse_object(raw):
    """The line as a JSON object, else None (broken JSON, or a bare list, string, number or null)."""
    try:
        obj = load_object(raw)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def read_lines(path, offset):
    """[(line_offset, obj)] for every complete line after offset, plus the offset to resume from."""
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n") + 1
    out, pos = [], offset
    for raw in data[:end].split(b"\n")[:-1]:
        obj = parse_object(raw)
        if obj is not None:
            out.append((pos, obj))
        pos += len(raw) + 1
    return out, offset + end


def read_line_at(path, offset):
    with open(path, "rb") as f:
        f.seek(offset)
        return load_object(f.readline())


def epoch(obj):
    try:
        return int(datetime.fromisoformat(obj["timestamp"].replace("Z", "+00:00")).timestamp())
    except (KeyError, ValueError, AttributeError):
        return 0


def content_of(obj):
    return (obj.get("message") or {}).get("content")


def prompt_text(obj):
    """Text of a real user prompt, else None. Tool results, meta lines, background-task notices and
    shell/slash-command echoes are not prompts: work they trigger belongs to the prompt before them."""
    c = content_of(obj)
    if obj.get("type") != "user" or obj.get("isMeta") or not isinstance(c, str):
        return None
    return None if c.lstrip().startswith(NOT_PROMPTS) else c


def tool_uses(obj):
    c = content_of(obj)
    if obj.get("type") != "assistant" or not isinstance(c, list):
        return []
    return [(b["id"], b["name"], b.get("input") or {}) for b in c
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id") and b.get("name")]


def result_of(block, obj, only):
    """Result as a dict: toolUseResult when this is the line's only result, else the block's own content."""
    full = obj.get("toolUseResult") if only else None
    if isinstance(full, dict):
        return full
    text = full if isinstance(full, str) else block.get("content")
    if isinstance(text, list):
        text = "\n".join(x.get("text", "") for x in text if isinstance(x, dict))
    text = str(text or "")
    if block.get("is_error"):
        return {"error": text[len("Error: "):] if text.startswith("Error: ") else text}
    return {"text": text}


def tool_results(obj):
    c = content_of(obj)
    if obj.get("type") != "user" or not isinstance(c, list):
        return []
    blocks = [b for b in c if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id")]
    return [(b["tool_use_id"], result_of(b, obj, len(blocks) == 1)) for b in blocks]
