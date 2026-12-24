#!/usr/bin/env python3
"""Write a made-up Claude Code session file for the demo (no real history is read or needed).

  make_session.py <projects-dir>             write the session
  make_session.py <projects-dir> --tamper    change one copied command in place (same length), as if the source moved on
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

START = datetime.now(timezone.utc) - timedelta(minutes=5)  # recent, so the 90-day cleanup keeps it
FAKE_TOKEN = "ghp_FAKEfakeFAKEfakeFAKEfake1234567890"  # not a real token


def line(sec, **kw):
    return json.dumps({"timestamp": (START + timedelta(seconds=sec)).isoformat(), "cwd": "/home/demo/shop", **kw}) + "\n"


def call(sec, tuid, name, inp):
    return line(sec, type="assistant", message={"content": [{"type": "tool_use", "id": tuid, "name": name, "input": inp}]})


def done(sec, tuid, full):
    return line(sec, type="user", toolUseResult=full,
                message={"content": [{"type": "tool_result", "tool_use_id": tuid, "content": str(full)}]})


SESSION = [
    line(0, type="user", message={"content": "the checkout page returns 500, find out why and fix it"}),
    call(1, "t1", "Bash", {"command": "grep -n 'def total' shop/cart.py", "description": "Find the total function"}),
    done(2, "t1", {"stdout": "12:def total(items):", "stderr": ""}),
    call(3, "t2", "Bash", {"command": f"export GITHUB_TOKEN={FAKE_TOKEN}; pytest tests/test_cart.py",
                           "description": "Run the cart tests"}),
    done(4, "t2", {"error": "Exit code 1\nFAILED tests/test_cart.py::test_empty_cart - ZeroDivisionError", "stderr": ""}),
    call(5, "t3", "Edit", {"file_path": "/home/demo/shop/shop/cart.py", "old_string": "/ len(items)", "new_string": "/ max(len(items), 1)"}),
    done(6, "t3", {"type": "update"}),
    call(7, "t4", "Write", {"file_path": "/home/demo/shop/tests/test_cart.py", "content": "# empty cart must not divide by zero\n"}),
    done(8, "t4", {"type": "create"}),
    call(9, "t5", "Bash", {"command": "pytest tests/test_cart.py > test.log", "description": "Run the cart tests again"}),
    done(10, "t5", {"stdout": "1 passed", "stderr": ""}),
]


def main(argv):
    root = Path(argv[1])
    path = root / "-home-demo-shop" / "demo-session.jsonl"
    if "--tamper" in argv:
        path.write_text(path.read_text().replace("grep -n 'def total'", "grep -n 'def TOTAL'"))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(SESSION))


if __name__ == "__main__":
    main(sys.argv)
