<div align="center">

<a href="https://github.com/SafeGuardian/slotswap"><img src="https://raw.githubusercontent.com/SafeGuardian/slotswap/main/docs/assets/slotswap-banner.svg" alt="slotswap — Deploy. Drain. Swap." width="960"></a>

<h3>Graceful deployments. Native Linux primitives. No extra infrastructure.</h3>

[![PyPI version](https://img.shields.io/pypi/v/slotswap?style=flat-square&logo=pypi&logoColor=white&color=16866b)](https://pypi.org/project/slotswap/)
[![PyPI downloads](https://img.shields.io/pypi/dm/slotswap?style=flat-square&logo=pypi&logoColor=white&color=3776AB)](https://pypi.org/project/slotswap/)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-64748B?style=flat-square)](https://github.com/SafeGuardian/slotswap/blob/main/LICENSE)

[![Linux](https://img.shields.io/badge/Platform-Linux-18181B?style=flat-square&logo=linux&logoColor=white)](https://www.kernel.org/)
[![systemd](https://img.shields.io/badge/Runtime-systemd-16866b?style=flat-square)](https://systemd.io/)
[![GitHub stars](https://img.shields.io/github/stars/SafeGuardian/slotswap?style=flat-square&logo=github&color=e5a93d)](https://github.com/SafeGuardian/slotswap/stargazers)
[![GitHub issues](https://img.shields.io/github/issues/SafeGuardian/slotswap?style=flat-square&logo=github&color=64748B)](https://github.com/SafeGuardian/slotswap/issues)

**A/B installation slots · Socket activation · Graceful drain · Health-gated rollback**

[Get started](#quick-start) &nbsp;·&nbsp; [Architecture](#architecture) &nbsp;·&nbsp; [CLI](#command-reference) &nbsp;·&nbsp; [Configuration](#configuration) &nbsp;·&nbsp; [Integration](#application-integration)

[PyPI](https://pypi.org/project/slotswap/) &nbsp;·&nbsp; [Source code](https://github.com/SafeGuardian/slotswap) &nbsp;·&nbsp; [Report an issue](https://github.com/SafeGuardian/slotswap/issues)

</div>

```bash
pip install slotswap
```

---

## Why slotswap?

A deployment should not interrupt a service while its replacement is being installed. **slotswap** prepares the next version in a separate installation slot, lets the running process drain its work, and switches to the new version only when installation is complete.

It uses native Linux primitives: systemd socket activation, an atomic symlink replacement, process signals and a small shell script executed on the target host. **No resident deployment agent, no daemon, no Docker required.**

| Capability | How it works |
| :--- | :--- |
| **A/B installation slots** | Install into the inactive slot while the current version continues serving. |
| **Socket activation** | systemd owns listening sockets; new connections can queue during a restart. |
| **Graceful drain** | A cooperative service finishes or checkpoints long-running jobs before restarting. |
| **Health-gated rollout** | Verify the new service and attempt automatic rollback if startup or health checks fail. |
| **Data backups** | Archive the configured data directory with configurable retention and exclusions. |
| **Agentless operation** | Run over SSH, locally, or inside a compatible Docker container. |

> [!NOTE]
> slotswap minimizes deployment disruption; it does not guarantee uninterrupted existing connections or lossless work without application cooperation. See [Operational limits](#operational-limits).

### Built for

| API services | Background workers | Self-hosted tools |
| :--- | :--- | :--- |
| Keep systemd listening sockets available while the application restarts. | Finish or checkpoint long-running jobs before switching versions. | Deploy to a single Linux host without an additional orchestration stack. |

## Quick start

**Requirements:** Python 3.10+ on the control machine; Linux with systemd, Bash, tar and root privileges on the target. For remote deployments, SSH is required. HTTP health checks use curl, wget or Python 3 on the host.

### 01 · Install

Install the published package from [PyPI](https://pypi.org/project/slotswap/):

```bash
pip install slotswap
slotswap --version
```

<details>
<summary><strong>Alternative installation methods</strong></summary>

```bash
# Isolated CLI installation (recommended on externally managed Python environments)
pipx install slotswap

# Or use uv
uv tool install slotswap

# Upgrade an existing pip installation
pip install --upgrade slotswap

# Install the development version directly from GitHub
pip install git+https://github.com/SafeGuardian/slotswap
```

</details>

### 02 · Configure

```bash
cd myapp
slotswap init       # generate deploy.toml
# Edit deploy.toml for your application
slotswap check      # validate config and preview generated systemd units
```

### 03 · Deploy

```bash
slotswap deploy root@myhost
```

Example output:

```text
slotswap: installed into slot b
slotswap: drained in 4 s
slotswap: restart gap 310 ms
slotswap: slot b is live (active)
```

### 04 · Observe or roll back

```bash
slotswap status root@myhost
slotswap rollback root@myhost
```

## Architecture

**Prepare → Drain → Switch → Verify**

```mermaid
flowchart TD
    C["slotswap CLI"] -->|"SSH / local / Docker exec"| H["Host deployment script"]
    H -->|"Install next version"| B["Slot B · candidate"]
    H -->|"Request drain"| A["Slot A · live"]
    U["Clients"] --> S["systemd .socket units"]
    S --> P["systemd .service"]
    P --> L["current symlink"]
    L --> A
    H -->|"Switch after drain"| L
    L -.->|"After switch"| B
    D[("Shared data")] --- A
    D --- B
    H --> K["Data backup archive"]
    classDef live fill:#13795b,stroke:#0e6049,color:#fff
    classDef candidate fill:#245ea8,stroke:#194779,color:#fff
    class A live
    class B candidate
```

The A/B roles alternate on subsequent deployments. Both slots share application data; only the selected slot runs as the managed service.

### Deployment lifecycle

```mermaid
flowchart TD
    A["Package and transfer source"] --> B["Run pre-deploy hooks"]
    B --> C["Back up application data"]
    C --> D["Install into inactive slot"]
    D --> E{"Installation successful?"}
    E -->|No| F["Abort · live slot unchanged"]
    E -->|Yes| G["Prepare systemd units"]
    G --> H["Drain running process"]
    H --> I["Switch current symlink and restart"]
    I --> J{"Service healthy?"}
    J -->|Yes| K["Mark new slot live"]
    J -->|No| L["Attempt rollback to previous healthy slot"]
    classDef success fill:#13795b,stroke:#0e6049,color:#fff
    classDef failure fill:#a33b43,stroke:#852d35,color:#fff
    class K success
    class F,L failure
```

### Filesystem layout

```text
/opt/myapp/
├── current -> /opt/myapp/slots/a
├── .lock
└── slots/
    ├── a/                       # live version
    │   ├── src/
    │   ├── .units/
    │   └── .slotswap
    └── b/                       # inactive / previous version
        ├── src/
        ├── .units/
        └── .slotswap

/var/lib/myapp/                  # shared application data (example)
/var/backups/                    # backup archives (example)
```

The `current` symlink selects the active version. A successful deployment records version metadata in `.slotswap`; each slot also retains its generated systemd units for rollback. Installation hooks may create additional files, such as a virtual environment.

## Command reference

| Command | Purpose |
| :--- | :--- |
| `slotswap init` | Generate a starter `deploy.toml`. |
| `slotswap check` | Validate configuration, package size and generated units. |
| `slotswap deploy HOST` | Install, drain, switch and verify. |
| `slotswap status HOST` | Show the live slot, service state and recorded versions. |
| `slotswap rollback HOST` | Switch to the other previously healthy slot. |
| `slotswap --version` | Display the CLI version. |

<details>
<summary><strong>Targets and advanced CLI options</strong></summary>

| Target | Execution method |
| :--- | :--- |
| `user@host` | Remote SSH |
| `local` | Current machine |
| `docker:CONTAINER` | Docker exec (requires systemd in the target container) |

```bash
slotswap deploy deploy@myhost --sudo
slotswap deploy root@myhost -i ~/.ssh/id_ed25519
slotswap deploy root@myhost -o ConnectTimeout=10
slotswap deploy root@myhost --set drain.timeout=60
slotswap deploy local --sudo
slotswap deploy docker:my-container
slotswap deploy root@myhost --print-script
```

Use `--sudo` with a target account that has non-interactive sudo access. `-i` and `-o` are passed to SSH; `--set` overrides a config value for the current run and can be repeated. `-c PATH` selects a different configuration file. `--print-script` prints the host script without executing it.

</details>

## Configuration

Place `deploy.toml` next to your application code. Only `name` and `service.exec` are required.

```toml
name = "myapp"
include = ["myapp", "pyproject.toml"]
exclude = ["*.log"]
prefix = "/opt/myapp"

[install]
commands = [
  "[ -x venv/bin/python ] || python3 -m venv venv",
  "venv/bin/pip install -q --upgrade ./src",
]

[service]
exec = "{current}/venv/bin/myapp serve"
user = "myapp"
data = "/var/lib/myapp"
sockets = [
  { name = "web", listen = "127.0.0.1:8080" },
]

[drain]
signal = "USR1"
timeout = 900

[health]
url = "http://127.0.0.1:8080/health"
timeout = 60

[backup]
enabled = true
dir = "/var/backups"
keep = 10
```

### Configuration sections

| Section | Responsibility |
| :--- | :--- |
| Root | Service name, install prefix, include and exclude patterns. |
| `[install]` | Commands executed as root inside the inactive slot (`$SLOT_DIR`). |
| `[hooks]` | Host-side commands executed before installation. |
| `[service]` | Executable, user, environment, shared data and socket definitions. |
| `[drain]` | Cooperative shutdown signal, state directory and timeout. |
| `[health]` | HTTP health endpoint and verification timeout. |
| `[backup]` | Data archive location, exclusions and retention. |

<details>
<summary><strong>Additional configuration options</strong></summary>

Merge these options into the corresponding sections above as needed:

```toml
[hooks]
before = ["systemctl is-active postgresql"]

[service]
data_env = ["MYAPP_DATA"]             # resolve data path from env_file
env_file = "/etc/myapp.env"
environment = { LOG_LEVEL = "info" }
stop_timeout = 60                    # systemd stop timeout in seconds
kill_mode = "mixed"                  # SIGTERM to the main process, SIGKILL to what is left once it exits
replaces = ["myapp-old"]             # stop/disable legacy units on migration

[drain]
dir = ""                             # defaults to the data folder

[backup]
exclude = ["cache"]
```

- `service.exec` supports the placeholders `{current}`, `{prefix}`, `{data}` and `{name}`.
- `service.user` is created if missing; an empty value or `root` runs the service as root.
- `service.sockets` supports addresses such as `8080`, `127.0.0.1:8080`, `[::]:443` and Unix socket paths.
- `service.data` is the working directory, owned by the service user and used for backups.
- Without a health URL, slotswap checks the systemd service state.

</details>

## Application integration

The two optional integration mechanisms below make restarts less disruptive. An ordinary service can still be deployed without either, but it will be restarted normally.

### Socket activation

systemd passes listening sockets to the service as file descriptors 3, 4, …, with names in `LISTEN_FDNAMES`. Your application must consume those sockets instead of binding the same addresses itself.

```python
from slotswap import sockets

sock = sockets()["web"]
uvicorn.run(app, fd=sock.fileno())
```

The `slotswap.listen_fds()` helper returns raw descriptors by name. Non-Python services can use the native systemd protocol:

| Runtime | Socket integration |
| :--- | :--- |
| Uvicorn | `--fd 3` |
| Gunicorn | `--bind fd://3` |
| Go | `os.NewFile(3, "")` and `net.FileListener` |
| Node.js | `{ fd: 3 }` |

### Drain protocol

To keep long-running jobs from being interrupted, the service must cooperate with slotswap:

1. **Register:** on startup, write the main PID to `drain.pid` and remove `drained` in `$SLOTSWAP_STATE` (the data directory unless `drain.dir` is set).
2. **Drain:** on `SIGUSR1` (configurable), stop accepting new long-running jobs, finish or checkpoint active work, and create `drained`. Continue serving short requests where possible.
3. **Resume:** after restart, recover checkpointed work using application-specific logic.

```python
from slotswap import Drain

drain = Drain()
drain.install(busy=lambda: queue.active > 0)

# Alternatively:
# drain.install(on_drain=checkpoint_and_stop)
# Call drain.done() when the checkpoint is ready.

if drain.draining:
    ...  # refuse or defer new long-running jobs
```

slotswap signals the service only if `drain.pid` matches the systemd main PID. The Python helper implements registration and drain notification; checkpoint persistence and recovery remain the application’s responsibility.

> [!IMPORTANT]
> When the drain timeout expires, slotswap proceeds with the restart even if work is unfinished. Set an appropriate timeout and implement checkpointing for jobs that cannot finish within it.

See [`examples/hello`](https://github.com/SafeGuardian/slotswap/tree/main/examples/hello) for a complete standard-library service with socket activation, a drain-aware job endpoint and deployment configuration.

## Operational limits

| Scenario | Expected behavior |
| :--- | :--- |
| Existing connections during restart | They may close when the old process exits; streaming clients should reconnect. |
| New connections during restart | They can queue while the required systemd sockets remain active and backlog capacity is available. |
| Failed health check | Rollback is attempted if a previous healthy slot exists; recovery itself can fail. |
| First deployment | There may be no previous healthy slot or active sockets; a legacy service may need to stop first. |
| Data/schema migration | Both versions must be compatible with shared data. Rollback does not restore an archive automatically. |
| Backup consistency | File archives are not transactional database snapshots; use application-aware backups where needed. |
| Multi-host deployment | One host and one managed service per run; orchestrate separate runs externally. |

## Development

```bash
git clone https://github.com/SafeGuardian/slotswap.git
cd slotswap
pip install -e ".[test]"

# Unit tests
python -m pytest -q tests

# End-to-end deployment, drain and rollback tests
SLOTSWAP_INTEGRATION=1 python -m pytest tests/integration
```

Integration tests require Docker capable of running a privileged `jrei/systemd-ubuntu:22.04` container.

| Path | Purpose |
| :--- | :--- |
| [`slotswap/`](https://github.com/SafeGuardian/slotswap/tree/main/slotswap) | Python CLI, configuration, rendering and application helpers. |
| [`slotswap/remote.sh`](https://github.com/SafeGuardian/slotswap/blob/main/slotswap/remote.sh) | Target-side deployment, backup, drain and rollback logic. |
| [`examples/hello/`](https://github.com/SafeGuardian/slotswap/tree/main/examples/hello) | Example service and deploy configuration. |
| [`tests/`](https://github.com/SafeGuardian/slotswap/tree/main/tests) | Unit and integration tests. |

## License

Released under the [MIT License](https://github.com/SafeGuardian/slotswap/blob/main/LICENSE).

---

<div align="center">

**slotswap** · A project by [SafeGuardian](https://github.com/SafeGuardian)

Deploy with less disruption. Keep the previous version within reach.

[Install from PyPI](https://pypi.org/project/slotswap/) · [Star on GitHub](https://github.com/SafeGuardian/slotswap) · [Report an issue](https://github.com/SafeGuardian/slotswap/issues)

</div>
