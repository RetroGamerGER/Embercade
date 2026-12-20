"""Small, session-local client for the native settings page."""
import os
import socket
import sys


# Scheduling waits for the plan and its directory to reach disk. A slow sync
# must not be mistaken for a rejected action after the plan was written.
_PLAN_ACTIONS = {"on-exit", "on-startup", "restart", "rollback", "emu-exit", "emu-restart", "emu-restore"}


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
            if arguments[0] == "protect-xenia":
                # The first switch may be copying a large profile to a slow drive.
                client.settimeout(900)
            elif arguments[0] in _PLAN_ACTIONS:
                # Only extend the acknowledgement wait. Never resend a command.
                client.settimeout(10)
            with client.makefile("rb") as stream:
                result = stream.read(65537)
                if len(result) > 65536:
                    return 1
        if not result.startswith(b"OK\n"):
            return 1
        sys.stdout.write(result[3:].decode())
        return 0
    except (OSError, ValueError):
        return 1
