"""demo.sh runs on a clean machine with made-up data only and shows what the README says it shows."""
import os
import subprocess
from pathlib import Path

REPO = Path(__file__).parent.parent


def test_demo_redacts_verifies_and_catches_a_changed_source(tmp_path):
    env = {**os.environ, "HOME": str(tmp_path)}
    done = subprocess.run(["sh", str(REPO / "demo.sh")], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert "[REDACTED]" in done.stdout and "ghp_" not in done.stdout
    assert "16 verified, 0 not verbatim" in done.stdout
    assert "15 verified, 1 not verbatim" in done.stdout
    assert not (tmp_path / ".local").exists()  # nothing was written to the home folder
