"""A tiny service that uses slotswap: sockets from systemd, drain while a job runs, graceful stop."""
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from slotswap import Drain, sockets

VERSION = (Path(__file__).parent / "VERSION").read_text().strip() if (Path(__file__).parent / "VERSION").exists() else "dev"
jobs: list[threading.Thread] = []
drain = Drain()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/work"):
            if drain.draining:  # an update is waiting: new long work goes to the next version
                return self.reply(503, "draining\n")
            seconds = float(self.path.partition("seconds=")[2] or 1)
            t = threading.Thread(target=time.sleep, args=(seconds,))
            t.start()
            jobs.append(t)
            return self.reply(202, f"started {seconds} s job\n")
        self.reply(200, f"{VERSION}\n")

    def reply(self, code, text):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = False  # finish requests in flight on stop
    block_on_close = True


def main():
    socks = sockets()
    if "web" in socks:
        srv = Server(("127.0.0.1", 0), Handler, bind_and_activate=False)
        srv.socket.close()
        srv.socket = socks["web"]
    else:
        srv = Server(("127.0.0.1", int(os.environ.get("PORT", 8080))), Handler)
    drain.install(busy=lambda: any(t.is_alive() for t in jobs), poll=0.2)
    signal.signal(signal.SIGTERM, lambda *_: threading.Thread(target=srv.shutdown).start())
    print(f"hello {VERSION} serving", flush=True)
    srv.serve_forever()
    srv.server_close()


if __name__ == "__main__":
    main()
