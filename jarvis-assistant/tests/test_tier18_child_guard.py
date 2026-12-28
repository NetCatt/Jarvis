import os
import subprocess
import sys
import time

import psutil
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PARENT = """
import subprocess, sys, time
sys.path.insert(0, sys.argv[1])
from child_guard import close_with_us
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print(child.pid, close_with_us(child), flush=True)
time.sleep(60)
"""


@pytest.mark.skipif(os.name != "nt", reason="Windows job objects")
def test_engines_die_when_mike_is_killed():
    parent = subprocess.Popen([sys.executable, "-c", PARENT, ROOT], stdout=subprocess.PIPE, text=True)
    pid, guarded = parent.stdout.readline().split()
    assert guarded == "True" and psutil.pid_exists(int(pid))
    parent.kill()
    parent.wait(5)
    deadline = time.time() + 5
    while psutil.pid_exists(int(pid)) and time.time() < deadline:
        time.sleep(0.05)
    assert not psutil.pid_exists(int(pid))


def test_guard_ignores_things_that_are_not_processes():
    from child_guard import close_with_us
    assert close_with_us(object()) is False


def test_worker_leaves_when_its_owner_is_gone(temp_db, monkeypatch):
    from types import SimpleNamespace
    from workers import runner
    monkeypatch.setattr(psutil, "Process", lambda *a: SimpleNamespace(is_running=lambda: False))
    monkeypatch.setattr(runner, "_lower_priority", lambda: None)
    monkeypatch.setattr(runner, "claim_job", lambda kinds: pytest.fail("took a job after its owner closed"))
    runner.main()
