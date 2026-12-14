"""slotswap command line: init, check, deploy, rollback, status."""
from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
from pathlib import Path

from . import __version__
from .config import EXAMPLE, ConfigError, load
from .render import pack, script, service_unit, socket_units, version


def _command(host: str, remote: str, sudo: bool, ssh_opts: list[str]) -> list[str]:
    inner = ["bash", "-c", remote]
    if sudo:
        inner = ["sudo", "-n", "--"] + inner
    if host == "local":
        return inner
    if host.startswith("docker:"):
        return ["docker", "exec", "-i", host.removeprefix("docker:")] + inner
    return ["ssh", "-o", "StrictHostKeyChecking=accept-new", *ssh_opts, host, shlex.join(inner)]


def _run(a, action: str) -> int:
    c = load(a.config, a.set)
    payload = pack(c) if action == "deploy" else b""
    remote = script(c, action, version(c.root) if action == "deploy" else "")
    if a.print_script:
        print(remote)
        return 0
    opts = []
    for o in a.ssh_option or []:
        opts += ["-o", o]
    if a.ssh_key:
        opts += ["-i", a.ssh_key]
    try:
        return subprocess.run(_command(a.host, remote, a.sudo, opts), input=payload).returncode
    except FileNotFoundError as e:
        print(f"slotswap: {e.filename} not found", file=sys.stderr)
        return 127


def cmd_init(a) -> int:
    p = Path(a.config)
    if p.exists() and not a.force:
        print(f"slotswap: {p} exists (use --force to overwrite)", file=sys.stderr)
        return 1
    p.write_text(EXAMPLE.format(name=a.name or Path.cwd().name.lower().replace(" ", "-")), "utf-8")
    print(f"wrote {p}; edit it, then run: slotswap check")
    return 0


def cmd_check(a) -> int:
    c = load(a.config, a.set)
    size = len(pack(c))
    print(f"{c.name}: ships {', '.join(c.include)} ({size / 1024:.0f} KiB packed) into {c.prefix}/slots/<a|b>/src")
    print(f"drain: SIG{c.drain_signal}, up to {c.drain_timeout} s; health: {c.health_url or 'service is active'}"
          f" within {c.health_timeout} s; backup: {'on' if c.backup else 'off'}\n")
    for name, text in {f"{c.name}.service": service_unit(c), **socket_units(c)}.items():
        print(f"# /etc/systemd/system/{name}\n{text}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="slotswap", description="Deploy a systemd service without disturbing its running work.")
    ap.add_argument("--version", action="version", version=f"slotswap {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("-c", "--config", default="deploy.toml", help="config file (default: deploy.toml)")
        p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                       help="override a setting, e.g. --set service.user=app (repeatable)")

    p = sub.add_parser("init", help="write an example deploy.toml")
    p.add_argument("-c", "--config", default="deploy.toml")
    p.add_argument("--name", help="service name (default: this folder's name)")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_init)
    p = sub.add_parser("check", help="validate the config and print the systemd units")
    common(p)
    p.set_defaults(fn=cmd_check)
    for name, text in (("deploy", "install the new version in the free slot, drain, switch, health-check, roll back on failure"),
                       ("rollback", "switch back to the other slot"),
                       ("status", "show the live slot and both versions")):
        p = sub.add_parser(name, help=text)
        p.add_argument("host", help="user@host for ssh, 'local' for this machine, or docker:CONTAINER")
        common(p)
        p.add_argument("--sudo", action="store_true", help="run as root through sudo -n on the host")
        p.add_argument("-i", "--ssh-key", help="private key for ssh")
        p.add_argument("-o", "--ssh-option", action="append", metavar="OPTION", help="extra ssh -o option (repeatable)")
        p.add_argument("--print-script", action="store_true", help="print the host script instead of running it")
        p.set_defaults(fn=lambda a, n=name: _run(a, n))
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except (ConfigError, FileNotFoundError) as e:
        print(f"slotswap: {e}", file=sys.stderr)
        return 2
