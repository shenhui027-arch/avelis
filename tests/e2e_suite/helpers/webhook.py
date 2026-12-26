"""Reserved, disabled webhook destinations for API and browser checks."""

import socket
from contextlib import contextmanager


@contextmanager
def disabled_hook(monkeypatch):
    """Do not contact an external service or change production private-address policy."""
    lookup = socket.getaddrinfo

    def resolve(host, port, *args, **kwargs):
        if host == "hooks.example.invalid":
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("93.184.216.34", port))]
        return lookup(host, port, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(socket, "getaddrinfo", resolve)
        yield {"url": "https://hooks.example.invalid/never-deliver", "enabled": False}
