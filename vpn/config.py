import ipaddress
import json
import os
from dataclasses import dataclass
from pathlib import Path
import re


class AccessError(ValueError):
    """Invalid VPN configuration."""


PRIVATE = tuple(ipaddress.IPv4Network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
))
CONFIG = Path("/etc/p2s-vpn/vpn.json")
RUNTIME = Path("/run/p2s-vpn")


def parse_networks(value):
    try:
        networks = tuple(ipaddress.IPv4Network(item.strip()) for item in value.split(","))
    except (AttributeError, ValueError) as exc:
        raise AccessError("Private CIDRs must be explicit, aligned IPv4 networks.") from exc
    if not networks or any(not any(net.subnet_of(private) for private in PRIVATE) for net in networks):
        raise AccessError("Private CIDRs must contain only explicit RFC1918 IPv4 networks.")
    return networks


@dataclass(frozen=True)
class Settings:
    endpoint: ipaddress.IPv4Address
    networks: tuple[ipaddress.IPv4Network, ...]
    dns: ipaddress.IPv4Address
    domains: tuple[str, ...]


def load_settings(path=CONFIG):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or set(data) != {
        "endpoint_ip", "private_cidrs", "dns_ip", "dns_domains",
    }:
        raise AccessError("VPN configuration requires endpoint_ip, private_cidrs, dns_ip and dns_domains.")
    try:
        endpoint = ipaddress.IPv4Address(data["endpoint_ip"])
        dns = ipaddress.IPv4Address(data["dns_ip"])
    except (ValueError, TypeError) as exc:
        raise AccessError("VPN endpoint and DNS resolver must be IPv4 addresses.") from exc
    if not endpoint.is_global:
        raise AccessError("VPN endpoint must be a public IPv4 address.")
    if not isinstance(data["private_cidrs"], list) or not all(
        isinstance(item, str) for item in data["private_cidrs"]
    ):
        raise AccessError("private_cidrs must be a list of CIDR strings.")
    networks = parse_networks(",".join(data["private_cidrs"]))
    if not any(dns in network for network in networks):
        raise AccessError("The private DNS resolver must belong to a configured private CIDR.")
    domains = data["dns_domains"]
    if not isinstance(domains, list) or not domains or not all(
        isinstance(domain, str) and len(domain) <= 253 and all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in domain.split(".")
        ) for domain in domains
    ):
        raise AccessError("dns_domains must be a nonempty list of lowercase DNS suffixes.")
    return Settings(endpoint, networks, dns, tuple(domains))


def require_root():
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        raise AccessError("Run this command as root inside a dedicated WSL2 Linux distribution.")
