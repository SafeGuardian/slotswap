import io
import subprocess
import tarfile

from slotswap.config import load
from slotswap.render import DATA, pack, script, service_unit, socket_units

TOML = '''name = "app"
include = ["app"]
[service]
exec = "{current}/venv/bin/app --data {data}"
user = "svc"
env_file = "/etc/app.env"
environment = { A = 'say "hi" 100%' }
sockets = [{ name = "web", listen = "127.0.0.1:8080" }]
[install]
commands = ["echo 'it''s'", "true"]
[health]
url = "http://127.0.0.1:8080/health"
'''


def cfg(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("print(1)")
    (tmp_path / "app" / "__pycache__").mkdir()
    (tmp_path / "app" / "__pycache__" / "x.pyc").write_text("")
    (tmp_path / "deploy.toml").write_text(TOML)
    return load(tmp_path / "deploy.toml")


def test_units(tmp_path):
    c = cfg(tmp_path)
    u = service_unit(c)
    assert "ExecStart=/opt/app/current/venv/bin/app --data " + DATA in u
    assert "User=svc" in u and "Requires=app-web.socket" in u and "EnvironmentFile=/etc/app.env" in u
    assert "KillMode" not in u
    c.kill_mode = "mixed"
    assert "TimeoutStopSec=60\nKillMode=mixed\n" in service_unit(c)
    assert 'Environment="A=say \\"hi\\" 100%%"' in u and f'Environment="SLOTSWAP_STATE={DATA}"' in u
    s = socket_units(c)["app-web.socket"]
    assert "ListenStream=127.0.0.1:8080" in s and "FileDescriptorName=web" in s and "Service=app.service" in s


def test_script_is_valid_bash(tmp_path):
    c = cfg(tmp_path)
    for action in ("deploy", "rollback", "status"):
        r = subprocess.run(["bash", "-n"], input=script(c, action, "v1"), text=True, capture_output=True)
        assert r.returncode == 0, r.stderr


def test_script_refuses_non_root(tmp_path):
    import os
    if os.geteuid() == 0:
        return
    r = subprocess.run(["bash", "-c", script(cfg(tmp_path), "status")], text=True, capture_output=True)
    assert r.returncode == 1 and "needs root" in r.stderr


def test_pack_skips_excluded(tmp_path):
    names = tarfile.open(fileobj=io.BytesIO(pack(cfg(tmp_path)))).getnames()
    assert "app/main.py" in names and not any("__pycache__" in n for n in names)
