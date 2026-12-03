import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from vpn.config import AccessError, load_settings, parse_networks
from vpn.dns import main as configure_dns
from vpn.health import check
from vpn.start import configure_firewall, main, prepare_profile
from vpn.upstream import main as configure_upstream


PROFILE = """client
dev tun
proto tcp
remote gateway.example 443
remote-cert-tls server
verify-x509-name gateway.example name
<ca>
certificate contents
</ca>
"""
ENDPOINT = ipaddress.IPv4Address("20.1.2.3")


class ProfileTests(unittest.TestCase):
    def test_pins_endpoint_and_device_preserving_tls_verification(self):
        profile, protocol, port = prepare_profile(PROFILE, ENDPOINT)
        self.assertIn("remote 20.1.2.3 443", profile)
        self.assertIn("dev tun0", profile)
        self.assertIn("verify-x509-name gateway.example name", profile)
        self.assertIn("<ca>\ncertificate contents\n</ca>", profile)
        self.assertEqual((protocol, port), ("tcp", 443))

    def test_udp(self):
        _, protocol, port = prepare_profile(
            PROFILE.replace("proto tcp", "proto udp").replace("gateway.example 443", "gateway.example 1194"),
            ENDPOINT,
        )
        self.assertEqual((protocol, port), ("udp", 1194))

    def test_profile_file_logging_is_replaced_by_journal_logging(self):
        profile, _, _ = prepare_profile(
            PROFILE + "log openvpn.log\nlog-append other.log\n", ENDPOINT
        )
        self.assertNotIn("log openvpn.log", profile)
        self.assertNotIn("log-append other.log", profile)

    def test_invalid_profiles(self):
        for profile in (
            PROFILE.replace("remote-cert-tls server", ""),
            PROFILE.replace("verify-x509-name gateway.example name", ""),
            PROFILE.replace("proto tcp", "proto udp6"),
            PROFILE.replace("dev tun", "dev tap"),
            PROFILE + "remote other.example 443\n",
            PROFILE + "config other.ovpn\n",
            PROFILE + "daemon\n",
            PROFILE + "<connection>\nremote other.example 443\n</connection>\n",
            PROFILE.replace("remote gateway.example 443", "remote gateway.example"),
            PROFILE.replace("remote gateway.example 443", "remote gateway.example 0"),
        ):
            with self.subTest(profile=profile), self.assertRaises(AccessError):
                prepare_profile(profile, ENDPOINT)


class FirewallTests(unittest.TestCase):
    def test_private_fallback_is_rejected_without_flushing_other_firewall_rules(self):
        with patch("vpn.start.subprocess.run", return_value=Mock(returncode=1)), \
                patch("vpn.start.iptables") as apply:
            configure_firewall(parse_networks("10.70.0.0/16,10.72.1.0/24"))
        rules = [call.args for call in apply.call_args_list]
        self.assertEqual(rules[0], ("-N", "P2S_VPN"))
        self.assertIn(
            ("-A", "P2S_VPN", "-d", "10.72.1.0/24", "!", "-o", "tun0", "-j", "REJECT"),
            rules,
        )
        self.assertEqual(rules[-1], ("-I", "OUTPUT", "1", "-j", "P2S_VPN"))
        self.assertFalse(any("-F" in rule or "-P" in rule for rule in rules))

    def test_existing_rules_are_not_duplicated_or_removed_on_restart(self):
        with patch("vpn.start.subprocess.run", return_value=Mock(returncode=0)), \
                patch("vpn.start.iptables") as apply:
            configure_firewall(parse_networks("10.70.0.0/16"))
        apply.assert_not_called()

    def test_inspection_failure_is_not_treated_as_missing_rule(self):
        with patch("vpn.start.subprocess.run", return_value=Mock(returncode=4, stderr="denied")), \
                patch("vpn.start.iptables") as apply:
            with self.assertRaisesRegex(RuntimeError, "denied"):
                configure_firewall(parse_networks("10.70.0.0/16"))
        apply.assert_not_called()

    def test_kill_switch_is_installed_before_reading_the_profile(self):
        with patch("vpn.start.require_root"), \
                patch("vpn.start.load_settings") as settings, \
                patch("vpn.start.configure_firewall") as firewall, \
                patch("vpn.start.Path.read_text", side_effect=OSError("missing profile")):
            with self.assertRaisesRegex(OSError, "missing profile"):
                main()
        firewall.assert_called_once_with(settings.return_value.networks)


class ConfigurationTests(unittest.TestCase):
    def settings(self, **overrides):
        data = {
            "endpoint_ip": str(ENDPOINT), "private_cidrs": ["10.70.0.0/16"],
            "dns_ip": "10.70.2.4", "dns_domains": ["blob.core.windows.net"],
            **overrides,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vpn.json"
            path.write_text(json.dumps(data))
            return load_settings(path)

    def test_private_dns_and_storage_suffix_are_accepted(self):
        settings = self.settings()
        self.assertEqual(str(settings.dns), "10.70.2.4")
        self.assertEqual(settings.domains, ("blob.core.windows.net",))

    def test_public_networks_resolver_outside_tunnel_and_invalid_suffix_are_rejected(self):
        for overrides in (
            {"private_cidrs": ["0.0.0.0/0"]},
            {"private_cidrs": []},
            {"private_cidrs": "10.70.0.0/16"},
            {"dns_ip": "8.8.8.8"},
            {"endpoint_ip": "10.70.1.1"},
            {"dns_domains": ["~."]},
            {"dns_domains": []},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(AccessError):
                self.settings(**overrides)

    def test_dns_hook_sets_only_selected_suffixes_and_never_default_dns(self):
        with patch("vpn.dns.require_root"), \
                patch("vpn.dns.load_settings", return_value=self.settings()), \
                patch("vpn.dns.subprocess.run") as run, \
                patch.dict("os.environ", {"dev": "tun0", "script_type": "up"}):
            configure_dns()
        self.assertEqual(
            [call.args[0] for call in run.call_args_list],
            [
                ["resolvectl", "dns", "tun0", "10.70.2.4"],
                ["resolvectl", "domain", "tun0", "~blob.core.windows.net"],
                ["resolvectl", "default-route", "tun0", "no"],
            ],
        )

    def test_dns_down_reverts_only_the_vpn_interface(self):
        with patch("vpn.dns.require_root"), patch("vpn.dns.subprocess.run") as run, \
                patch.dict("os.environ", {"dev": "tun0", "script_type": "down"}):
            configure_dns()
        run.assert_called_once_with(["resolvectl", "revert", "tun0"], check=True)

    def test_upstream_dns_is_restored_from_wsl_configuration_at_boot(self):
        with patch("vpn.upstream.require_root"), \
                patch("vpn.upstream.subprocess.check_output", return_value='[{"dev":"eth0"}]'), \
                patch("vpn.upstream.Path.is_file", return_value=True), \
                patch("vpn.upstream.Path.read_text", return_value="nameserver 172.28.144.1\n"), \
                patch("vpn.upstream.subprocess.run") as run:
            configure_upstream()
        self.assertEqual(
            [call.args[0] for call in run.call_args_list],
            [
                ["resolvectl", "dns", "eth0", "172.28.144.1"],
                ["resolvectl", "domain", "eth0", "~."],
                ["resolvectl", "default-route", "eth0", "yes"],
            ],
        )

    def test_loopback_resolver_cannot_be_reused_as_an_upstream(self):
        with patch("vpn.upstream.require_root"), \
                patch("vpn.upstream.subprocess.check_output", return_value='[{"dev":"eth0"}]'), \
                patch("vpn.upstream.Path.is_file", return_value=True), \
                patch("vpn.upstream.Path.read_text", return_value="nameserver 127.0.0.53\n"), \
                patch("vpn.upstream.subprocess.run") as run:
            with self.assertRaisesRegex(RuntimeError, "no upstream"):
                configure_upstream()
        run.assert_not_called()


class HealthTests(unittest.TestCase):
    def test_waits_for_complete_state_response_without_pipelining_quit(self):
        with patch("vpn.health.socket.AF_UNIX", 1, create=True), \
                patch("vpn.health.socket.socket") as factory:
            client = factory.return_value.__enter__.return_value
            client.recv.side_effect = [
                b">INFO:OpenVPN Management Interface\r\n",
                b"1730000000,CONNECTED,SUCCESS,10.0.0.1\r\n",
                b"END\r\n",
            ]
            self.assertTrue(check())
            client.sendall.assert_called_once_with(b"state\n")
            self.assertEqual(client.recv.call_count, 3)

    def test_incomplete_state_response_is_not_healthy(self):
        with patch("vpn.health.socket.AF_UNIX", 1, create=True), \
                patch("vpn.health.socket.socket") as factory:
            factory.return_value.__enter__.return_value.recv.side_effect = [
                b"1730000000,CONNECTED,SUCCESS,10.0.0.1\r\n", b""
            ]
            self.assertFalse(check())

    def test_only_connected_state_is_healthy(self):
        for state, expected in (
            (b"1730000000,CONNECTED,SUCCESS,10.0.0.1\nEND\n", True),
            (b"1730000000,RECONNECTING,auth-failure,\nEND\n", False),
            (b">INFO:OpenVPN Management Interface\n", False),
        ):
            with self.subTest(state=state), \
                    patch("vpn.health.socket.AF_UNIX", 1, create=True), \
                    patch("vpn.health.socket.socket") as factory:
                factory.return_value.__enter__.return_value.recv.side_effect = [state, b""]
                self.assertEqual(check(), expected)


@unittest.skipUnless(
    hasattr(os, "geteuid") and os.geteuid() == 0 and shutil.which("bash"),
    "Installer checks require root inside Linux.",
)
class InstallerTests(unittest.TestCase):
    def test_invalid_inputs_are_rejected_before_system_changes(self):
        source = Path(__file__).resolve().parents[1]
        valid = {
            "endpoint_ip": str(ENDPOINT), "private_cidrs": ["10.70.0.0/16"],
            "dns_ip": "10.70.2.4", "dns_domains": ["blob.core.windows.net"],
        }
        for settings, profile in (
            ({**valid, "dns_ip": "8.8.8.8"}, PROFILE),
            (valid, PROFILE.replace("remote-cert-tls server", "")),
        ):
            with self.subTest(settings=settings, profile=profile), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "scripts").mkdir()
                (root / "config").mkdir()
                shutil.copytree(source / "vpn", root / "vpn", ignore=shutil.ignore_patterns("__pycache__"))
                shutil.copy2(source / "scripts/install_wsl.sh", root / "scripts/install_wsl.sh")
                (root / "config/vpn.json").write_text(json.dumps(settings))
                (root / "config/client.ovpn").write_text(profile)
                environment = root / "environment.sh"
                environment.write_text(
                    "ps() { echo systemd; }\n"
                    "systemctl() { echo MUTATION_ATTEMPT >&2; return 99; }\n"
                    "apt-get() { echo MUTATION_ATTEMPT >&2; return 99; }\n"
                    "install() { echo MUTATION_ATTEMPT >&2; return 99; }\n"
                )
                result = subprocess.run(
                    ["bash", str(root / "scripts/install_wsl.sh")],
                    env={**os.environ, "BASH_ENV": str(environment)}, capture_output=True, text=True,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("AccessError", result.stderr)
                self.assertNotIn("MUTATION_ATTEMPT", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
