"""slotswap: deploy a systemd service without disturbing its running work."""
from .app import Drain, listen_fds, sockets

__version__ = "0.1.2"
__all__ = ["Drain", "listen_fds", "sockets", "__version__"]
