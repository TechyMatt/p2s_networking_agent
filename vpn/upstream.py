import ipaddress
import json
from pathlib import Path
import subprocess

from vpn.config import require_root


def main():
    require_root()
    routes = json.loads(subprocess.check_output(
        ["ip", "-j", "-4", "route", "show", "default"], text=True,
    ))
    if not routes or not routes[0].get("dev"):
        raise RuntimeError("WSL has no default network interface for upstream DNS.")
    interface = routes[0]["dev"]
    path = Path("/mnt/wsl/resolv.conf")
    if not path.is_file():
        path = Path("/etc/p2s-vpn/resolv.conf.before-install")
    servers = []
    for line in path.read_text().splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0] == "nameserver":
            address = ipaddress.ip_address(fields[1])
            if not address.is_loopback:
                servers.append(str(address))
    if not servers:
        raise RuntimeError("The original WSL resolver configuration contains no upstream DNS servers.")
    subprocess.run(["resolvectl", "dns", interface, *servers], check=True)
    subprocess.run(["resolvectl", "domain", interface, "~."], check=True)
    subprocess.run(["resolvectl", "default-route", interface, "yes"], check=True)


if __name__ == "__main__":
    main()
