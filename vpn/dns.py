import os
import subprocess

from vpn.config import load_settings, require_root


def main():
    require_root()
    interface = os.environ.get("dev")
    if interface != "tun0":
        raise RuntimeError("DNS hook requires the managed tun0 interface.")
    action = os.environ.get("script_type")
    if action == "down":
        subprocess.run(["resolvectl", "revert", interface], check=True)
    elif action == "up":
        settings = load_settings()
        subprocess.run(["resolvectl", "dns", interface, str(settings.dns)], check=True)
        subprocess.run(
            ["resolvectl", "domain", interface, *("~" + domain for domain in settings.domains)],
            check=True,
        )
        subprocess.run(["resolvectl", "default-route", interface, "no"], check=True)
    else:
        raise RuntimeError("DNS hook requires an OpenVPN up/down event.")


if __name__ == "__main__":
    main()
