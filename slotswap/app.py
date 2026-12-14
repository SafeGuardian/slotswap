"""The application side: sockets handed over by systemd and the drain protocol.

Drain protocol (any language can implement it):
  1. On start the service writes its PID to ``$SLOTSWAP_STATE/drain.pid`` and removes ``$SLOTSWAP_STATE/drained``.
  2. Before a restart slotswap sends SIGUSR1 (configurable) to that PID.
  3. The service stops taking new long work, lets running work reach a safe point, saves what it needs to resume,
     and creates ``$SLOTSWAP_STATE/drained``. It keeps serving requests meanwhile.
  4. slotswap restarts the service on the new version. The new process resumes the saved work.
"""
from __future__ import annotations

import os
import signal
import socket
import threading
import time
from pathlib import Path
from typing import Callable


def listen_fds() -> dict[str, int]:
    """File descriptors passed by systemd socket activation, by name (FileDescriptorName=). Empty when not activated."""
    if os.environ.get("LISTEN_PID") != str(os.getpid()):
        return {}
    n = int(os.environ.get("LISTEN_FDS") or 0)
    names = os.environ.get("LISTEN_FDNAMES", "").split(":")
    return {(names[i] if i < len(names) and names[i] else str(i)): 3 + i for i in range(n)}


def sockets() -> dict[str, socket.socket]:
    """The same as listen_fds(), as socket objects ready for accept()."""
    return {name: socket.socket(fileno=fd) for name, fd in listen_fds().items()}


class Drain:
    """Lets slotswap wait until the service has finished its current work before a restart.

    drain = Drain()
    drain.install(busy=lambda: jobs.running() > 0)   # or on_drain=... to save state yourself, then drain.done()
    ...
    if drain.draining: refuse or queue new long work
    """

    def __init__(self, state_dir: str | os.PathLike | None = None, signum: int = signal.SIGUSR1):
        d = state_dir or os.environ.get("SLOTSWAP_STATE")
        self.dir = Path(d) if d else None
        self.signum = signum
        self.draining = False
        self._on_drain: Callable[[], None] | None = None
        self._busy: Callable[[], bool] | None = None
        self._timeout: float | None = None

    def install(self, busy: Callable[[], bool] | None = None, on_drain: Callable[[], None] | None = None,
                loop=None, timeout: float | None = None, poll: float = 0.5) -> bool:
        """Starts listening for the drain signal. Returns False when there is no state directory or no signal support.

        busy:     called every `poll` seconds after the signal; once it returns False, done() is called.
        on_drain: called right after the signal (in the signal handler or the event loop).
        loop:     an asyncio loop: the handler then runs in it instead of interrupting the main thread.
        timeout:  give up waiting for busy() after this many seconds and report drained anyway.
        """
        if self.dir is None or not hasattr(signal, "SIGUSR1"):
            return False
        self._on_drain, self._busy, self._timeout, self._poll = on_drain, busy, timeout, poll
        if loop is not None:
            loop.add_signal_handler(self.signum, self._signalled)
        else:
            signal.signal(self.signum, lambda *_: self._signalled())
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "drained").unlink(missing_ok=True)
        (self.dir / "drain.pid").write_text(str(os.getpid()), "utf-8")
        return True

    def _signalled(self):
        if self.draining:
            return
        self.draining = True
        if self._on_drain:
            self._on_drain()
        if self._busy:
            threading.Thread(target=self._wait, daemon=True).start()
        elif not self._on_drain:
            self.done()

    def _wait(self):
        end = time.monotonic() + self._timeout if self._timeout else None
        while self._busy() and (end is None or time.monotonic() < end):
            time.sleep(self._poll)
        self.done()

    def done(self):
        """Tells slotswap the service may be restarted now."""
        if self.dir is not None:
            (self.dir / "drained").write_text(str(int(time.time())), "utf-8")
