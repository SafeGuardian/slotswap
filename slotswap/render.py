"""Turns a Config into systemd units and the script that runs on the host."""
from __future__ import annotations

import fnmatch
import io
import shlex
import subprocess
import tarfile
from importlib import resources
from pathlib import Path

from .config import Config

DATA = "@SLOTSWAP_DATA@"  # replaced on the host: the data folder may come from the env file there


def _sub(s: str, c: Config) -> str:
    return (s.replace("{current}", f"{c.prefix}/current").replace("{prefix}", c.prefix)
            .replace("{data}", DATA).replace("{name}", c.name))


def _env_value(k: str, v: str) -> str:
    v = v.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'Environment="{k}={v}"'


def service_unit(c: Config) -> str:
    socks = " ".join(f"{c.name}-{s.name}.socket" for s in c.sockets)
    lines = ["[Unit]", f"Description={c.description}", f"After=network-online.target{' ' + socks if socks else ''}",
             "Wants=network-online.target"]
    if socks:
        lines.append(f"Requires={socks}")
    lines += ["", "[Service]", "Type=simple"]
    if c.user and c.user != "root":
        lines += [f"User={c.user}", f"Group={c.user}"]
    lines.append(f"WorkingDirectory={DATA}")
    if c.env_file:
        lines.append(f"EnvironmentFile={c.env_file}")
    env = {"SLOTSWAP_STATE": c.drain_dir or DATA, **{k: _sub(v, c) for k, v in c.environment.items()}}
    lines += [_env_value(k, v) for k, v in env.items()]
    lines += [f"ExecStart={_sub(c.exec, c)}", "Restart=on-failure", "RestartSec=2", f"TimeoutStopSec={c.stop_timeout}"]
    if c.kill_mode:
        lines.append(f"KillMode={c.kill_mode}")
    lines += ["", "[Install]", "WantedBy=multi-user.target", ""]
    return "\n".join(lines)


def socket_units(c: Config) -> dict[str, str]:
    return {f"{c.name}-{s.name}.socket": "\n".join([
        "[Unit]", f"Description={c.name} {s.name} socket (kept open while the service restarts)", "",
        "[Socket]", f"ListenStream={s.listen}", f"FileDescriptorName={s.name}", f"Service={c.name}.service",
        "Backlog=1024", "", "[Install]", "WantedBy=sockets.target", ""]) for s in c.sockets}


def _q(v) -> str:
    return shlex.quote(str(v))


def _arr(name: str, items) -> str:
    return f"{name}=({' '.join(_q(x) for x in items)})"


def script(c: Config, action: str, version: str = "") -> str:
    """The bash script run on the host as root: header with the settings, then the fixed body."""
    socks = socket_units(c)
    head = [
        "set -euo pipefail",
        f"ACTION={_q(action)}", f"NAME={_q(c.name)}", f"PREFIX={_q(c.prefix)}", f"SUSER={_q(c.user)}",
        f"DATA_DEFAULT={_q(c.data)}", _arr("DATA_ENV", c.data_env), f"ENV_FILE={_q(c.env_file)}",
        f"DRAIN_DIR_SET={_q(c.drain_dir)}", f"DRAIN_SIGNAL={_q(c.drain_signal)}", f"DRAIN_TIMEOUT={c.drain_timeout}",
        f"HEALTH_URL={_q(_sub(c.health_url, c))}", f"HEALTH_TIMEOUT={c.health_timeout}",
        f"BACKUP={1 if c.backup else 0}", f"BACKUP_DIR={_q(c.backup_dir)}", _arr("BACKUP_EXCLUDE", c.backup_exclude),
        f"BACKUP_KEEP={c.backup_keep}", _arr("REPLACES", c.replaces), f"VERSION={_q(version)}",
        f"SERVICE_UNIT={_q(service_unit(c))}", _arr("SOCKET_NAMES", socks), _arr("SOCKET_TEXTS", socks.values()),
        f"INSTALL={_q(_sub(c.install, c))}", f"BEFORE={_q(_sub(c.before, c))}", f"DATA_TOKEN={_q(DATA)}",
    ]
    body = resources.files("slotswap").joinpath("remote.sh").read_text("utf-8")
    return "\n".join(head) + "\n" + body


def _excluded(rel: str, patterns: list[str]) -> bool:
    parts = rel.split("/")
    return any(fnmatch.fnmatch(rel, p) or any(fnmatch.fnmatch(x, p) for x in parts) for p in patterns)


def pack(c: Config) -> bytes:
    """A .tar.gz of the include list, paths relative to the config folder, owned by root."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for inc in c.include:
            p = (c.root / inc).resolve()
            if not p.exists():
                raise FileNotFoundError(f"include {inc!r}: {p} does not exist")
            arc = p.relative_to(c.root).as_posix() or "."

            def filt(ti: tarfile.TarInfo):
                rel = ti.name.removeprefix("./")
                if rel and _excluded(rel, c.exclude):
                    return None
                ti.uid = ti.gid = 0
                ti.uname = ti.gname = "root"
                return ti
            tar.add(p, arcname=arc, filter=filt)
    return buf.getvalue()


def version(root: Path) -> str:
    try:
        r = subprocess.run(["git", "-C", str(root), "describe", "--always", "--dirty", "--tags"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""
