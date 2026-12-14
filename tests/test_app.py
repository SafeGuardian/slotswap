import os
import signal
import subprocess
import sys
import time

from slotswap import listen_fds

CHILD = '''
import sys, time
from pathlib import Path
from slotswap import Drain
busy = Path(sys.argv[1]) / "busy"
d = Drain(sys.argv[1])
assert d.install(busy=busy.exists, poll=0.05)
print("ready", flush=True)
while True:
    time.sleep(0.1)
'''


def test_listen_fds(monkeypatch):
    monkeypatch.setenv("LISTEN_PID", str(os.getpid()))
    monkeypatch.setenv("LISTEN_FDS", "2")
    monkeypatch.setenv("LISTEN_FDNAMES", "web:api")
    assert listen_fds() == {"web": 3, "api": 4}
    monkeypatch.setenv("LISTEN_PID", "1")
    assert listen_fds() == {}


def test_drain_waits_until_idle(tmp_path):
    (tmp_path / "busy").write_text("")
    (tmp_path / "drained").write_text("stale")
    p = subprocess.Popen([sys.executable, "-c", CHILD, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "ready"
        assert (tmp_path / "drain.pid").read_text() == str(p.pid) and not (tmp_path / "drained").exists()
        p.send_signal(signal.SIGUSR1)
        time.sleep(0.5)
        assert not (tmp_path / "drained").exists()  # still busy
        (tmp_path / "busy").unlink()
        for _ in range(50):
            if (tmp_path / "drained").exists():
                break
            time.sleep(0.05)
        assert (tmp_path / "drained").exists() and p.poll() is None  # drained, still running
    finally:
        p.kill()
