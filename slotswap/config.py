"""deploy.toml: what to ship, how to install it and how the service runs."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]*$")
SIGNALS = {"USR1", "USR2", "HUP", "INT", "TERM", "WINCH"}


class ConfigError(ValueError):
    pass


@dataclass
class Socket:
    name: str
    listen: str


@dataclass
class Config:
    name: str
    exec: str
    root: Path
    include: list[str]
    exclude: list[str] = field(default_factory=lambda: ["__pycache__", "*.pyc", ".git"])
    prefix: str = ""
    description: str = ""
    user: str = ""
    data: str = ""
    data_env: list[str] = field(default_factory=list)
    env_file: str = ""
    environment: dict[str, str] = field(default_factory=dict)
    stop_timeout: int = 60
    kill_mode: str = ""
    replaces: list[str] = field(default_factory=list)
    sockets: list[Socket] = field(default_factory=list)
    install: str = ""
    before: str = ""
    drain_signal: str = "USR1"
    drain_timeout: int = 900
    drain_dir: str = ""
    health_url: str = ""
    health_timeout: int = 60
    backup: bool = True
    backup_dir: str = "/var/backups"
    backup_exclude: list[str] = field(default_factory=list)
    backup_keep: int = 10


SCHEMA = {
    "": {"name", "include", "exclude", "prefix", "service", "install", "hooks", "drain", "health", "backup"},
    "service": {"exec", "description", "user", "data", "data_env", "env_file", "environment", "stop_timeout", "kill_mode", "replaces", "sockets"},
    "install": {"commands"},
    "hooks": {"before"},
    "drain": {"signal", "timeout", "dir"},
    "health": {"url", "timeout"},
    "backup": {"enabled", "dir", "exclude", "keep"},
}


def _check_keys(d: dict, section: str):
    unknown = set(d) - SCHEMA[section]
    if unknown:
        where = f"[{section}]" if section else "the top level"
        raise ConfigError(f"unknown key(s) in {where}: {', '.join(sorted(unknown))}")


def _str(v, what: str) -> str:
    if not isinstance(v, str):
        raise ConfigError(f"{what} must be a string")
    if "\n" in v and what not in ("install.commands", "hooks.before"):
        raise ConfigError(f"{what} must be one line")
    return v


def _list(v, what: str) -> list[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        raise ConfigError(f"{what} must be a list of strings")
    return [_str(x, what) for x in v]


def _int(v, what: str) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < 0:
        raise ConfigError(f"{what} must be a whole number >= 0")
    return v


def _set(d: dict, dotted: str, raw: str):
    """--set service.user=app: the value is read as TOML when it parses, otherwise as a plain string."""
    try:
        value = tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError:
        value = raw
    *path, last = dotted.split(".")
    for p in path:
        d = d.setdefault(p, {})
        if not isinstance(d, dict):
            raise ConfigError(f"--set {dotted}: {p} is not a table")
    d[last] = value


def load(path: str | Path, overrides: list[str] = ()) -> Config:
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text("utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"{path}: no such file (create one with `slotswap init`)") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from None
    for o in overrides:
        key, sep, value = o.partition("=")
        if not sep or not key:
            raise ConfigError(f"--set {o!r}: expected key=value")
        _set(raw, key.strip(), value)
    return parse(raw, path.parent.resolve())


def parse(raw: dict, root: Path) -> Config:
    _check_keys(raw, "")
    for s in SCHEMA[""] & set(SCHEMA):
        if s in raw:
            if not isinstance(raw[s], dict):
                raise ConfigError(f"[{s}] must be a table")
            _check_keys(raw[s], s)
    name = _str(raw.get("name", ""), "name")
    if not NAME.match(name):
        raise ConfigError("name must be set: letters, digits, _ . @ - (it is the systemd unit name)")
    svc = raw.get("service", {})
    if not svc.get("exec"):
        raise ConfigError("[service] exec must be set: the command that starts the service")
    include = _list(raw.get("include", []), "include")
    if not include:
        raise ConfigError("include must list the files and folders to ship")
    for inc in include:
        p = (root / inc).resolve()
        if p != root and root not in p.parents:
            raise ConfigError(f"include {inc!r} is outside the folder of the config file")
    c = Config(name=name, exec=_str(svc["exec"], "service.exec"), root=root, include=include)
    if "exclude" in raw:
        c.exclude = _list(raw["exclude"], "exclude")
    c.prefix = _str(raw.get("prefix", f"/opt/{name}"), "prefix").rstrip("/")
    c.description = _str(svc.get("description", name), "service.description")
    c.user = _str(svc.get("user", name), "service.user")
    if c.user and not NAME.match(c.user):
        raise ConfigError("service.user: letters, digits, _ . @ -")
    c.data = _str(svc.get("data", f"/var/lib/{name}"), "service.data").rstrip("/")
    c.data_env = _list(svc.get("data_env", []), "service.data_env")
    c.env_file = _str(svc.get("env_file", ""), "service.env_file")
    env = svc.get("environment", {})
    if not isinstance(env, dict):
        raise ConfigError("service.environment must be a table")
    c.environment = {_str(k, "service.environment key"): _str(str(v), f"service.environment.{k}") for k, v in env.items()}
    c.stop_timeout = _int(svc.get("stop_timeout", 60), "service.stop_timeout")
    c.kill_mode = _str(svc.get("kill_mode", ""), "service.kill_mode")
    if c.kill_mode not in ("", "control-group", "mixed"):  # "process" would leave workers that a rollback cannot stop
        raise ConfigError("service.kill_mode: control-group or mixed")
    c.replaces = _list(svc.get("replaces", []), "service.replaces")
    for s in svc.get("sockets", []):
        if not isinstance(s, dict) or set(s) - {"name", "listen"} or not s.get("name") or not s.get("listen"):
            raise ConfigError("service.sockets: each entry needs name and listen, e.g. {name = \"web\", listen = \"127.0.0.1:8080\"}")
        sname, listen = _str(s["name"], "socket name"), _str(str(s["listen"]), "socket listen")
        if not NAME.match(sname):
            raise ConfigError(f"socket name {sname!r}: letters, digits, _ . @ -")
        c.sockets.append(Socket(sname, listen))
    if len({s.name for s in c.sockets}) != len(c.sockets):
        raise ConfigError("service.sockets: names must be unique")
    c.install = "\n".join(_list(raw.get("install", {}).get("commands", []), "install.commands"))
    c.before = "\n".join(_list(raw.get("hooks", {}).get("before", []), "hooks.before"))
    dr = raw.get("drain", {})
    c.drain_signal = _str(dr.get("signal", "USR1"), "drain.signal").upper().removeprefix("SIG")
    if c.drain_signal not in SIGNALS:
        raise ConfigError(f"drain.signal must be one of {', '.join(sorted(SIGNALS))}")
    c.drain_timeout = _int(dr.get("timeout", 900), "drain.timeout")
    c.drain_dir = _str(dr.get("dir", ""), "drain.dir").rstrip("/")
    h = raw.get("health", {})
    c.health_url = _str(h.get("url", ""), "health.url")
    c.health_timeout = _int(h.get("timeout", 60), "health.timeout")
    b = raw.get("backup", {})
    if not isinstance(b.get("enabled", True), bool):
        raise ConfigError("backup.enabled must be true or false")
    c.backup = b.get("enabled", True)
    c.backup_dir = _str(b.get("dir", "/var/backups"), "backup.dir").rstrip("/")
    c.backup_exclude = _list(b.get("exclude", []), "backup.exclude")
    c.backup_keep = _int(b.get("keep", 10), "backup.keep")
    return c


EXAMPLE = '''# slotswap deploy.toml. Reference: https://github.com/SafeGuardian/slotswap#configuration
name = "{name}"                      # systemd unit {name}.service
include = ["{name}", "pyproject.toml"]   # shipped from this folder into <prefix>/slots/<a|b>/src
# prefix = "/opt/{name}"

[install]
# Run as root in the new slot folder ($SLOT_DIR); the live version is untouched until they all succeed.
commands = [
  "[ -x venv/bin/python ] || python3 -m venv venv",
  "venv/bin/pip install -q --upgrade ./src",
]

[service]
exec = "{{current}}/venv/bin/{name}"     # {{current}} is <prefix>/current, the live slot
# user = "{name}"                    # created if missing; "" or "root" runs as root
# data = "/var/lib/{name}"           # working folder, backed up before each deploy
# env_file = "/etc/{name}.env"
# environment = {{ LOG_LEVEL = "info" }}
sockets = [{{ name = "web", listen = "127.0.0.1:8080" }}]   # held by systemd during restarts

[drain]
timeout = 900                        # seconds to wait for running work before the restart

[health]
url = "http://127.0.0.1:8080/health" # must answer 2xx after the switch, or slotswap rolls back
timeout = 60
'''
