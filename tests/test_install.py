"""systemd/install.sh on a fresh home folder, with a stand-in systemctl that only records its calls."""
import os
import shutil
import subprocess
from pathlib import Path

REPO = Path(__file__).parent.parent


def run_install(tmp_path, *args, script=None):
    home, bin_ = tmp_path / "home", tmp_path / "bin"
    home.mkdir(), bin_.mkdir()
    stub = bin_ / "systemctl"
    stub.write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/calls"\n')
    stub.chmod(0o755)
    env = {**os.environ, "HOME": str(home), "PATH": f"{bin_}:{os.environ['PATH']}", "XDG_CONFIG_HOME": ""}
    done = subprocess.run(["sh", str(script or REPO / "systemd/install.sh"), *args], env=env, capture_output=True, text=True)
    calls = (tmp_path / "calls").read_text() if (tmp_path / "calls").exists() else ""
    return done, home / ".config/systemd/user", calls


def test_fresh_home_gets_units_with_the_real_repo_path(tmp_path):
    done, units, calls = run_install(tmp_path)
    assert done.returncode == 0, done.stderr
    text = (units / "memfacts-sync.service").read_text()
    assert str(REPO) in text and "@REPO@" not in text and "/home/user" not in text
    assert "enable --now memfacts-sync.timer" in calls


def test_summary_timer_is_off_unless_asked_for(tmp_path):
    done, units, calls = run_install(tmp_path)
    assert "memfacts-why.timer" not in calls and not (units / "memfacts-why.timer").exists()
    (tmp_path / "again").mkdir()
    done, units, calls = run_install(tmp_path / "again", "--with-summaries")
    assert done.returncode == 0, done.stderr
    assert "memfacts-why.timer" in calls and str(REPO) in (units / "memfacts-why.service").read_text()


import pytest  # noqa: E402


@pytest.mark.parametrize("name", ["my repo", "a&b", "a|b", "a%b"])
def test_unsafe_folder_name_is_refused_and_nothing_is_written(tmp_path, name):
    clone = tmp_path / name
    shutil.copytree(REPO / "systemd", clone / "systemd")
    done, units, calls = run_install(tmp_path, script=clone / "systemd/install.sh")
    assert done.returncode == 1 and "move the repo first" in done.stderr
    assert not (tmp_path / "home/.config").exists() and calls == ""


def test_safe_folder_name_with_plus_at_dot_still_installs(tmp_path):
    clone = tmp_path / "re-po_1.0+x@y"
    shutil.copytree(REPO / "systemd", clone / "systemd")
    done, units, calls = run_install(tmp_path, script=clone / "systemd/install.sh")
    assert done.returncode == 0, done.stderr
    assert str(clone) in (units / "memfacts-sync.service").read_text()
