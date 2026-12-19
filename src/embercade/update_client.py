"""Small, session-local client for the native settings page."""
import os
import socket
import sys


def request(arguments: list[str]) -> int:
    endpoint = os.environ.get("EMBERCADE_UPDATE_SOCKET")
    if not endpoint or not 1 <= len(arguments) <= 2 or any(
        not arg.isascii() or not arg.replace("-", "").isalpha() or len(arg) > 24 for arg in arguments
    ):
        return 2
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(2)
            client.connect(endpoint)
            client.sendall((" ".join(arguments) + "\n").encode("ascii"))
            with client.makefile("rb") as stream:
                result = stream.read(16384)
        if not result.startswith(b"OK\n"):
            return 1
        sys.stdout.write(result[3:].decode())
        return 0
    except (OSError, ValueError):
        return 1
