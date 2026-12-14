# slotswap

Zero-impact deploys for systemd services on a single Linux host.

- **Two install slots.** The new version is installed into `<prefix>/slots/a` or `slots/b`, whichever is not live,
  while the old one keeps serving. The switch is one symlink, `<prefix>/current`.
- **Ports held by systemd.** Listening sockets belong to `.socket` units, so during the restart new connections wait
  in the kernel queue instead of being refused.
- **Drain and resume.** Before the restart slotswap asks the running process to finish its current work (a signal
  and two files, see [Drain protocol](#drain-protocol)). Long-running jobs are not cut in the middle.
- **Health check and rollback.** If the new version does not answer the health URL, the previous slot comes back
  automatically. `slotswap rollback` does the same by hand.
- **Backup.** The data folder is archived before every deploy.

It needs Python 3.10+ on your machine and bash, systemd and tar on the host. No agent, no daemon, no Docker.

## Quick start

```sh
pip install git+https://github.com/SafeGuardian/slotswap
cd myapp
slotswap init              # writes deploy.toml
slotswap check             # validates it and prints the systemd units
slotswap deploy root@myhost
slotswap status root@myhost
slotswap rollback root@myhost
```

The host is `user@host` (ssh), `local` (this machine) or `docker:CONTAINER`. Use `--sudo` when the ssh user is not
root and has passwordless sudo. `-i KEY` and `-o OPTION` go to ssh. `--set drain.timeout=60` overrides one config
value for this run. `--print-script` prints the host script instead of running it.

A deploy prints what it did:

```
slotswap: installed into slot b
slotswap: drained in 4 s
slotswap: restart gap 310 ms
slotswap: slot b is live (active)
```

## What a deploy does

1. Packs the files listed in `include`, minus the `exclude` patterns, and streams them to the host
   over the ssh connection.
2. Runs `hooks.before` on the host.
3. Archives the data folder into `backup.dir`, keeping the last `backup.keep` archives.
4. Unpacks into the inactive slot as `src/` and runs `install.commands` there. The live version is untouched; if a
   command fails, the deploy stops and nothing changes.
5. Writes the `.service` and `.socket` units.
6. Drains the running process, if it supports draining, and waits up to `drain.timeout` seconds.
7. Points `current` at the new slot and restarts the service.
8. Polls `health.url` for `health.timeout` seconds. On failure it switches back, restarts the old version and exits
   with an error.

## Configuration

`deploy.toml`, next to your code. Only `name` and `service.exec` are required.

```toml
name = "myapp"                          # the unit is myapp.service
include = ["myapp", "pyproject.toml"]   # files and folders shipped to <prefix>/slots/<a|b>/src
exclude = ["*.log"]
prefix = "/opt/myapp"

[install]                               # run as root in the new slot folder ($SLOT_DIR)
commands = [
  "[ -x venv/bin/python ] || python3 -m venv venv",
  "venv/bin/pip install -q --upgrade ./src",
]

[hooks]
before = ["systemctl is-active postgresql"]   # run on the host before anything changes

[service]
exec = "{current}/venv/bin/myapp serve"       # {current}, {prefix}, {data} and {name} are substituted
user = "myapp"                                # created if missing; "" or "root" runs as root
data = "/var/lib/myapp"                       # working folder, owned by user, backed up
data_env = ["MYAPP_DATA"]                     # or take the data folder from this variable in env_file
env_file = "/etc/myapp.env"
environment = { LOG_LEVEL = "info" }
stop_timeout = 60                             # seconds systemd waits after SIGTERM
replaces = ["myapp-old"]                      # old units to stop and disable on the first deploy
sockets = [
  { name = "web", listen = "127.0.0.1:8080" },   # myapp-web.socket; also "8080", "[::]:443" or a unix path
]

[drain]
signal = "USR1"
timeout = 900                           # seconds to wait for running work
dir = ""                                # where drain.pid and drained live; default is the data folder

[health]
url = "http://127.0.0.1:8080/health"    # must answer 2xx after the switch
timeout = 60

[backup]
enabled = true
dir = "/var/backups"
exclude = ["cache"]
keep = 10
```

## Using the sockets

systemd passes the sockets to the service as file descriptors 3, 4, … with their names in `LISTEN_FDNAMES`. Your
app must use them instead of binding the port itself, or the port is taken twice.

```python
from slotswap import sockets

sock = sockets()["web"]            # a bound, listening socket.socket
uvicorn.run(app, fd=sock.fileno()) # or: server.socket = sock
```

`slotswap.listen_fds()` returns the raw descriptors by name. Most servers accept a descriptor: uvicorn `--fd`,
gunicorn `--bind fd://3`, Go `os.NewFile(3, "")` with `net.FileListener`, Node `{ fd: 3 }`.

## Drain protocol

A service that never touches the protocol is simply restarted. To keep long work alive across a deploy:

1. On start, write your PID to `drain.pid` and remove `drained`, both in `$SLOTSWAP_STATE` (slotswap sets it; it is
   the data folder unless `drain.dir` is set).
2. On the drain signal (`SIGUSR1` by default) stop taking new long work, finish or checkpoint what is running and
   create `drained`. Keep serving short requests meanwhile.
3. After the restart, resume from your checkpoint.

slotswap sends the signal only when `drain.pid` holds the service's main PID, then waits for `drained` or
`drain.timeout`. The Python helper does steps 1 and 2:

```python
from slotswap import Drain

drain = Drain()
drain.install(busy=lambda: queue.active > 0)   # writes drained once busy() is false
# or: drain.install(on_drain=checkpoint_and_stop); call drain.done() when ready

if drain.draining:
    ...                                       # refuse or defer new long jobs
```

`examples/hello` is a complete stdlib service with a socket, a drain-aware job endpoint and a deploy.toml.

## Limits

- One host per run, one process per service. For several hosts run slotswap for each.
- Connections open during the restart are closed when the old process exits; only new connections wait. Clients
  with long streams should reconnect.
- The new version must be able to read the data the old version wrote: rollback does not restore the backup.
  Restore an archive from `backup.dir` by hand if a migration went wrong.
- Linux with systemd only.

## Development

```sh
pip install -e '.[test]'
python -m pytest -q tests                          # unit tests
SLOTSWAP_INTEGRATION=1 python -m pytest tests/integration   # deploy, drain, rollback in a systemd container
```

The integration test needs Docker that can run a privileged `jrei/systemd-ubuntu:22.04` container.

## License

MIT
