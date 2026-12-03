import argparse
import json
from pathlib import Path

from vpn.config import load_settings


def main():
    parser = argparse.ArgumentParser(description="Migrate local VPN settings without exposing credentials.")
    parser.add_argument("--legacy-env", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("config/vpn.json"))
    parser.add_argument("--dns-domain", action="append", required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError("VPN configuration already exists; edit it deliberately rather than overwriting.")
    values = {}
    for line in args.legacy_env.read_text(encoding="utf-8-sig").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    data = {
        "endpoint_ip": values["VPN_ENDPOINT_IP"],
        "private_cidrs": values["AZURE_PRIVATE_CIDRS"].split(","),
        "dns_ip": values["AZURE_DNS_IP"],
        "dns_domains": args.dns_domain,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
        file.write("\n")
    try:
        load_settings(args.output)
    except (OSError, ValueError):
        args.output.unlink()
        raise
    print("Validated WSL VPN configuration created; credentials were not printed.")


if __name__ == "__main__":
    main()
