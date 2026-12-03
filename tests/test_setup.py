import unittest

from cryptography import x509
from cryptography.x509.oid import ExtendedKeyUsageOID

from scripts.create_certificates import create_certificate


class CertificateTests(unittest.TestCase):
    def test_vpn_certificate_chain_and_client_usage(self):
        root = create_certificate("test-vpn-root", ca=True)
        client, _ = create_certificate("test-client", root, client=True)
        client.verify_directly_issued_by(root[0])
        self.assertTrue(root[0].extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
        self.assertFalse(client.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
        self.assertIn(
            ExtendedKeyUsageOID.CLIENT_AUTH,
            client.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value,
        )

    def test_application_certificate_hostname_and_server_usage(self):
        root = create_certificate("test-app-root", ca=True)
        server, _ = create_certificate("app.apps.internal", root, hostname="app.apps.internal")
        server.verify_directly_issued_by(root[0])
        self.assertEqual(
            server.extensions.get_extension_for_class(x509.SubjectAlternativeName)
            .value.get_values_for_type(x509.DNSName),
            ["app.apps.internal"],
        )
        self.assertIn(
            ExtendedKeyUsageOID.SERVER_AUTH,
            server.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value,
        )


if __name__ == "__main__":
    unittest.main()
