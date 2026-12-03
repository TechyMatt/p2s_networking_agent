import ipaddress
import os
import shlex
import subprocess
from pathlib import Path

from vpn.config import AccessError, RUNTIME, load_settings, require_root


def iptables(*args: str) -> None:
    subprocess.run(["iptables", "-w", *args], check=True)


def prepare_profile(profile: str, endpoint: ipaddress.IPv4Address) -> tuple[str, str, int]:
    lines = profile.splitlines()
    directives: dict[str, list[list[str]]] = {}
    inline = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("</"):
            inline = False
            continue
        if stripped.startswith("<") and stripped.endswith(">"):
            if stripped.lower() == "<connection>":
                raise AccessError("Nested OpenVPN connection profiles are unsupported.")
            inline = True
            continue
        if inline or not stripped or stripped.startswith(("#", ";")):
            continue
        tokens = shlex.split(stripped, comments=True)
        if tokens:
            directives.setdefault(tokens[0], []).append(tokens[1:])
    remotes = directives.get("remote", [])
    if len(remotes) != 1 or len(remotes[0]) != 2:
        raise AccessError("Profile must have exactly one 'remote HOST PORT' directive.")
    protocol = directives.get("proto")
    if protocol not in ([["tcp"]], [["tcp-client"]], [["udp"]]):
        raise AccessError("Profile must explicitly use proto tcp, tcp-client or udp.")
    if directives.get("remote-cert-tls") != [["server"]]:
        raise AccessError("Profile must contain remote-cert-tls server.")
    verification = directives.get("verify-x509-name", [])
    if len(verification) != 1 or len(verification[0]) != 2 or verification[0][1] != "name":
        raise AccessError("Preserve Azure's 'verify-x509-name SERVER_NAME name' directive.")
    if directives.get("dev") not in ([["tun"]], [["tun0"]]):
        raise AccessError("Profile must use dev tun or dev tun0.")
    if any(key in directives for key in ("config", "connection", "daemon", "management")):
        raise AccessError("Nested profiles, daemon mode and custom management endpoints are unsupported.")
    try:
        port = int(remotes[0][1])
    except ValueError as exc:
        raise AccessError("OpenVPN remote port must be numeric.") from exc
    if not 1 <= port <= 65535:
        raise AccessError("OpenVPN remote port is out of range.")
    output = []
    inline = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("</"):
            inline = False
            output.append(line)
            continue
        if stripped.startswith("<") and stripped.endswith(">"):
            inline = True
        if not inline and stripped and not stripped.startswith(("#", ";")):
            key = shlex.split(stripped, comments=True)[0]
            if key == "remote":
                line = f"remote {endpoint} {port}"
            elif key == "dev":
                line = "dev tun0"
            elif key in ("log", "log-append", "route", "redirect-gateway", "redirect-private"):
                continue
        output.append(line)
    return "\n".join(output) + "\n", "udp" if protocol == [["udp"]] else "tcp", port


def ensure_rule(*args: str) -> None:
    result = subprocess.run(["iptables", "-w", "-C", *args], capture_output=True, text=True)
    if result.returncode == 1:
        iptables("-A", *args)
    elif result.returncode:
        raise RuntimeError(f"Cannot inspect VPN firewall rule: {result.stderr.strip()}")


def configure_firewall(networks: tuple[ipaddress.IPv4Network, ...]) -> None:
    result = subprocess.run(
        ["iptables", "-w", "-S", "P2S_VPN"], capture_output=True, text=True,
    )
    if result.returncode == 1:
        iptables("-N", "P2S_VPN")
    elif result.returncode:
        raise RuntimeError(f"Cannot inspect VPN firewall chain: {result.stderr.strip()}")
    for network in networks:
        ensure_rule("P2S_VPN", "-d", str(network), "!", "-o", "tun0", "-j", "REJECT")
    result = subprocess.run(
        ["iptables", "-w", "-C", "OUTPUT", "-j", "P2S_VPN"], capture_output=True, text=True,
    )
    if result.returncode == 1:
        iptables("-I", "OUTPUT", "1", "-j", "P2S_VPN")
    elif result.returncode:
        raise RuntimeError(f"Cannot inspect VPN firewall attachment: {result.stderr.strip()}")


def main() -> None:
    require_root()
    settings = load_settings()
    configure_firewall(settings.networks)
    profile, protocol, port = prepare_profile(
        Path("/etc/p2s-vpn/client.ovpn").read_text(encoding="utf-8-sig"), settings.endpoint
    )
    os.umask(0o077)
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    generated = RUNTIME / "client.ovpn"
    generated.write_text(profile, encoding="utf-8")
    management = RUNTIME / "management.sock"
    management.unlink(missing_ok=True)
    routes = [
        argument for network in settings.networks
        for argument in ("--route", str(network.network_address), str(network.netmask), "vpn_gateway")
    ]
    os.execvp("openvpn", [
        "openvpn", "--config", str(generated),
        "--management", str(management), "unix",
        "--auth-nocache", "--verb", "3", "--route-nopull", *routes,
        "--script-security", "2",
        "--up", "/usr/bin/python3 -m vpn.dns",
        "--down", "/usr/bin/python3 -m vpn.dns",
        "--up-restart", "--down-pre",
    ])


if __name__ == "__main__":
    main()
