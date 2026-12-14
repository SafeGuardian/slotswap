"""End to end in a container with systemd: deploy, drain a running job, rollback, failed deploy rolls back.

Run with SLOTSWAP_INTEGRATION=1 (needs docker that can start a privileged container)."""
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from slotswap.cli import main

IMAGE = os.environ.get("SLOTSWAP_IMAGE", "jrei/systemd-ubuntu:22.04")
ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not os.environ.get("SLOTSWAP_INTEGRATION"), reason="set SLOTSWAP_INTEGRATION=1")

LOAD = r'''
import time, urllib.request
ok = bad = 0
end = time.time() + {seconds}
while time.time() < end:
    try:
        urllib.request.urlopen("http://127.0.0.1:8090/", timeout=30).read(); ok += 1
    except Exception as e:
        bad += 1; print("error", repr(e), flush=True)
    time.sleep(0.02)
print("ok", ok, "bad", bad, flush=True)
'''


def sh(box, code, check=True):
    return subprocess.run(["docker", "exec", box, "bash", "-c", code], capture_output=True, text=True, check=check).stdout


def get(box, path="/"):
    return sh(box, f"python3 -c 'import urllib.request; print(urllib.request.urlopen(\"http://127.0.0.1:8090{path}\", timeout=30).read().decode().strip())'").strip()


@pytest.fixture(scope="module")
def box():
    name = f"slotswap-it-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--name", name, "--privileged", "--cgroupns=host",
                    "-v", "/sys/fs/cgroup:/sys/fs/cgroup:rw", IMAGE], check=True, capture_output=True)
    try:
        for _ in range(60):
            state = subprocess.run(["docker", "exec", name, "systemctl", "is-system-running"], capture_output=True, text=True).stdout
            if state.strip() in ("running", "degraded"):
                break
            time.sleep(0.5)
        yield name
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    d = tmp_path_factory.mktemp("hello")
    shutil.copy(ROOT / "examples/hello/app.py", d)
    shutil.copy(ROOT / "examples/hello/deploy.toml", d)
    shutil.copytree(ROOT / "slotswap", d / "slotswap", ignore=shutil.ignore_patterns("__pycache__"))
    return d


def deploy(box, project, ver, *extra, action="deploy", capfd=None):
    (project / "VERSION").write_text(ver)
    return main([action, f"docker:{box}", "-c", str(project / "deploy.toml"), *extra])


def test_lifecycle(box, project, capfd):
    assert deploy(box, project, "v1") == 0
    assert get(box) == "v1"

    # v2 while a 4 s job runs and a client keeps calling: the restart waits for the job, no request fails
    sh(box, f"cat > /tmp/load.py <<'EOF'\n{LOAD.format(seconds=25)}\nEOF\nnohup python3 /tmp/load.py > /tmp/load.out 2>&1 &")
    assert get(box, "/work?seconds=4").startswith("started")
    t0 = time.time()
    assert deploy(box, project, "v2") == 0
    assert time.time() - t0 >= 3.5
    out = capfd.readouterr().out
    assert "drained in" in out and "restart gap" in out
    assert get(box) == "v2"
    time.sleep(1)
    assert sh(box, "test -f /var/lib/hello/drain.pid && cat /var/lib/hello/drain.pid") == sh(box, "systemctl show -p MainPID --value hello").strip()

    assert deploy(box, project, "v2", action="rollback") == 0
    assert get(box) == "v1"

    # a version that does not start: health check fails, the live one comes back
    (project / "app.py").write_text("raise SystemExit('broken')\n")
    assert deploy(box, project, "v3") != 0
    err = capfd.readouterr().err
    assert "rolled back to slot" in err and "not healthy either" not in err, err
    assert get(box) == "v1"
    assert deploy(box, project, "", action="rollback") != 0  # the failed slot is not a rollback target

    # a new ExecStart that does not exist: the rollback brings back the old slot's unit too
    assert deploy(box, project, "v4", "--set", 'service.exec="/nonexistent/app"') != 0
    assert "rolled back to slot" in capfd.readouterr().err
    assert get(box) == "v1"
    assert "/nonexistent" not in sh(box, "systemctl cat hello")

    # a live slot from before slotswap has no saved units: the deploy saves the installed ones for the rollback
    sh(box, "rm -rf $(readlink -f /opt/hello/current)/.units")
    assert deploy(box, project, "v5", "--set", 'service.exec="/nonexistent/app"') != 0
    assert get(box) == "v1"
    assert "/nonexistent" not in sh(box, "systemctl cat hello")

    for _ in range(60):
        load = sh(box, "cat /tmp/load.out", check=False)
        if "ok " in load:
            break
        time.sleep(1)
    assert " bad 0" in load, load
    main(["status", f"docker:{box}", "-c", str(project / "deploy.toml")])
    status = capfd.readouterr().out
    assert "* slot a: version=" in status and "failed" in status
