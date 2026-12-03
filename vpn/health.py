import socket
import sys

from vpn.config import RUNTIME


def check(path=RUNTIME / "management.sock") -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(str(path))
        client.sendall(b"state\n")
        output = bytearray()
        while len(output) < 65536:
            chunk = client.recv(4096)
            if not chunk:
                break
            output.extend(chunk)
            if b"END" in output.splitlines():
                break
    if b"END" not in output.splitlines():
        return False
    return any(
        len(fields := line.split(",")) >= 3 and fields[1:3] == ["CONNECTED", "SUCCESS"]
        for line in output.decode("utf-8", errors="replace").splitlines()
    )


if __name__ == "__main__":
    try:
        if not check():
            print("VPN is not CONNECTED,SUCCESS.", file=sys.stderr)
            sys.exit(1)
        print("VPN is CONNECTED,SUCCESS.")
    except OSError as exc:
        print(f"VPN health check failed: {exc}", file=sys.stderr)
        sys.exit(1)
