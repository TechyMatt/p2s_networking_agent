#!/bin/bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Run as root inside a dedicated WSL2 distribution." >&2
    exit 1
fi
if [[ $(ps -p 1 -o comm=) != systemd ]]; then
    echo "Enable systemd in /etc/wsl.conf, restart this distribution, and retry." >&2
    exit 1
fi
if [[ ! -c /dev/net/tun ]]; then
    echo "/dev/net/tun is unavailable; update WSL2 before installing." >&2
    exit 1
fi
if ! command -v python3 >/dev/null; then
    echo "Install python3 inside this distribution before running the VPN installer." >&2
    exit 1
fi
project="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ ! -f "$project/config/vpn.json" || ! -f "$project/config/client.ovpn" ]]; then
    echo "Generate config/vpn.json and provide config/client.ovpn before installing." >&2
    exit 1
fi
PYTHONPATH="$project" python3 - "$project" <<'PY'
from pathlib import Path
import sys
from vpn.config import load_settings
from vpn.start import prepare_profile

project = Path(sys.argv[1])
settings = load_settings(project / "config/vpn.json")
prepare_profile((project / "config/client.ovpn").read_text(encoding="utf-8-sig"), settings.endpoint)
PY
export DEBIAN_FRONTEND=noninteractive
if systemctl is-active --quiet tinyproxy.service; then
    echo "The distribution's default tinyproxy.service is running. Stop it explicitly before installing the VPN-specific proxy." >&2
    exit 1
fi
# Prevent the package's default listener from starting during installation.
systemctl mask tinyproxy.service
apt-get update
apt-get install -y --no-install-recommends openvpn iptables iproute2 python3 systemd-resolved dnsutils ca-certificates tinyproxy
install -d -m 0755 /opt/p2s-vpn/vpn
install -m 0644 "$project"/vpn/*.py /opt/p2s-vpn/vpn/
install -d -m 0700 /etc/p2s-vpn
install -m 0600 "$project/config/vpn.json" /etc/p2s-vpn/vpn.json
install -m 0600 "$project/config/client.ovpn" /etc/p2s-vpn/client.ovpn
install -m 0644 "$project/systemd/p2s-vpn.service" /etc/systemd/system/p2s-vpn.service
install -m 0644 "$project/systemd/p2s-vpn-upstream.service" /etc/systemd/system/p2s-vpn-upstream.service
install -d -o root -g tinyproxy -m 0750 /etc/tinyproxy
install -o root -g tinyproxy -m 0640 "$project/config/tinyproxy.conf" /etc/tinyproxy/p2s-vpn.conf
# Tinyproxy's parser rejects CRLF from a Windows checkout.
python3 -c 'from pathlib import Path; p = Path("/etc/tinyproxy/p2s-vpn.conf"); p.write_text(p.read_text(), encoding="utf-8")'
install -m 0644 "$project/systemd/p2s-vpn-proxy.service" /etc/systemd/system/p2s-vpn-proxy.service

# WSL's generated resolver file would otherwise bypass systemd-resolved split DNS.
if [[ ! -e /etc/p2s-vpn/resolv.conf.before-install && ! -L /etc/p2s-vpn/resolv.conf.before-install ]]; then
    cp -P /etc/resolv.conf /etc/p2s-vpn/resolv.conf.before-install
fi
python3 - <<'PY'
import configparser
from pathlib import Path
path = Path("/etc/wsl.conf")
config = configparser.ConfigParser()
config.optionxform = str
config.read(path)
if not config.has_section("network"):
    config.add_section("network")
config.remove_option("network", "generateresolvconf")
config.set("network", "generateResolvConf", "false")
if not config.has_section("boot"):
    config.add_section("boot")
config.set("boot", "systemd", "true")
with path.open("w") as file:
    config.write(file, space_around_delimiters=False)
PY
ln -sfn /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
systemctl enable --now systemd-resolved.service
systemctl daemon-reload
systemctl enable --now p2s-vpn-upstream.service
systemctl enable p2s-vpn.service p2s-vpn-proxy.service
echo "Installed and enabled VPN + loopback Tinyproxy on 127.0.0.1:8080."
echo "Start or restart p2s-vpn.service explicitly after checking the configuration."
echo "Private destination kill-switch rules remain installed when the VPN stops."
