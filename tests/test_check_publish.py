from io import BytesIO, StringIO
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from scripts.check_publish import check_identity, check_path, check_text, document_text, main, scan


class PublicationTests(unittest.TestCase):
    def test_examples_are_allowed(self):
        for name in ("config/vpn.example.json", "config/tinyproxy.conf", ".vscode/tasks.example.json"):
            check_path(name, "100644")
        check_text("fixture", "person@example.com https://example.org 10.1.0.0/27")
        check_text("container", "HOME=/home/pwuser")
        with self.assertRaises(ValueError):
            check_text("container", "/home/pwuser " + "/home/" + "FixtureUser")

    def test_runtime_and_key_paths_are_rejected(self):
        for name in (".env", ".env.production", "config/client.ovpn", "config/regions.json",
                     ".vscode/tasks.json", "client.pem", "results.db", "deployment.parameters.json",
                     "power-mode.state.json", "aca-outputs.json", "~$slides.pptx", "../outside.py"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                check_path(name, "100644")
        for mode in ("120000", "160000"):
            with self.assertRaises(ValueError):
                check_path("link", mode)

    def test_pii_checks_do_not_echo_the_value(self):
        values = ["fixture" + "@" + "mailprovider.com",
                  "C:" + "\\Users\\" + "FixtureUser",
                  "12345678" + "-abcd-abcd-abcd-" + "123456789012"]
        for value in values:
            with self.subTest(), self.assertRaises(ValueError) as error:
                check_text("fixture", value)
            self.assertNotIn(value, str(error.exception))

    def test_only_public_role_uuid_is_allowed(self):
        check_text("role", "7f951dda-4ed3-4680-a7ca-43fe172d538d")

    def test_commit_identity(self):
        check_identity("Repository Contributor", "contributor@example.invalid")
        with self.assertRaises(ValueError):
            check_identity("Personal Name", "person@example.com")

    def presentation(self, xml):
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            archive.writestr("ppt/notesSlides/notesSlide1.xml", xml)
        return output.getvalue()

    def test_presentation_notes_are_scanned_across_runs(self):
        xml = "<root><t>fixture</t><t>@</t><t>mailprovider.com</t></root>"
        with self.assertRaises(ValueError):
            document_text("slides.pptx", self.presentation(xml))

    def test_presentation_metadata_and_embedded_media_rejected(self):
        with self.assertRaises(ValueError):
            document_text("slides.pptx", self.presentation("<root><creator>Person</creator></root>"))
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            archive.writestr("ppt/media/image.png", b"unreviewed")
        with self.assertRaises(ValueError):
            document_text("slides.pptx", output.getvalue())

    def test_pdf_metadata_rejected(self):
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.add_metadata({"/Author": "Person"})
        output = BytesIO()
        writer.write(output)
        with self.assertRaises(ValueError):
            document_text("slides.pdf", output.getvalue())

    def test_safe_documents(self):
        self.assertIn("generic", document_text("slides.pptx", self.presentation("<root>generic</root>")))
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        output = BytesIO()
        writer.write(output)
        document_text("slides.pdf", output.getvalue())

    def test_pdf_xmp_author_rejected(self):
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        metadata = DecodedStreamObject()
        metadata.set_data(b"<root><creator>Person</creator></root>")
        writer.root_object[NameObject("/Metadata")] = metadata
        output = BytesIO()
        writer.write(output)
        with self.assertRaises(ValueError):
            document_text("slides.pdf", output.getvalue())

    def test_scan_uses_index_not_worktree(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", directory], check=True)
            source = root / "source.py"
            source.write_text("safe content\n")
            subprocess.run(["git", "-C", directory, "add", "source.py"], check=True)
            source.write_text("fixture" + "@" + "mailprovider.com")
            original = os.getcwd()
            original_run = subprocess.run

            def run(command, **kwargs):
                if command[0] == "scanner":
                    return subprocess.CompletedProcess(command, 0)
                return original_run(command, **kwargs)

            try:
                os.chdir(root)
                with patch("scripts.check_publish.scanner_path", return_value="scanner"), \
                        patch("scripts.check_publish.subprocess.run", side_effect=run) as runner:
                    scan([None])
                    self.assertTrue(any(call.args[0][0] == "scanner" for call in runner.call_args_list))
                subprocess.run(["git", "add", "source.py"], check=True)
                source.write_text("safe again\n")
                with patch("scripts.check_publish.scanner_path", return_value="scanner"), \
                        self.assertRaises(ValueError):
                    scan([None])
            finally:
                os.chdir(original)

    def test_missing_scanner_fails_closed(self):
        with patch("scripts.check_publish.shutil.which", return_value=None), \
                patch.dict(os.environ, {"GITLEAKS_BIN": ""}), \
                patch("scripts.check_publish.Path.is_file", return_value=False), \
                self.assertRaises(ValueError):
            scan([None])

    def test_native_service_and_powershell_sources_are_scanned(self):
        entries = [
            ("scripts/wsl_vpn.ps1", "powershell"),
            ("systemd/p2s-vpn.service", "service"),
        ]
        with patch("scripts.check_publish.scanner_path", return_value="scanner"), \
                patch("scripts.check_publish.collect_entries", return_value=entries), \
                patch("scripts.check_publish.git", return_value=b"source text\n"), \
                patch("scripts.check_publish.subprocess.run") as run:
            run.return_value.returncode = 0
            scan([None])
            run.assert_called_once()

    def test_scanner_failure_blocks_publication(self):
        with patch("scripts.check_publish.scanner_path", return_value="scanner"), \
                patch("scripts.check_publish.collect_entries", return_value=[]), \
                patch("scripts.check_publish.subprocess.run") as runner:
            runner.return_value.returncode = 1
            with self.assertRaises(ValueError):
                scan([None])

    def test_push_rejects_sensitive_content_removed_from_tip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q", directory], check=True)
            for key, value in (("user.name", "Repository Contributor"),
                               ("user.email", "contributor@example.invalid"),
                               ("commit.gpgsign", "false")):
                subprocess.run(["git", "-C", directory, "config", key, value], check=True)
            source = root / "source.py"
            for content in ("fixture" + "@" + "mailprovider.com", "safe content\n"):
                source.write_text(content)
                subprocess.run(["git", "-C", directory, "add", "source.py"], check=True)
                subprocess.run(["git", "-C", directory, "commit", "-q", "-m", "fixture"], check=True)
            head = subprocess.check_output(["git", "-C", directory, "rev-parse", "HEAD"]).decode().strip()
            original = os.getcwd()
            try:
                os.chdir(root)
                push = StringIO(f"refs/heads/main {head} refs/heads/main {'0' * 40}\n")
                with patch("sys.argv", ["check_publish", "--push"]), \
                        patch("sys.stdin", push), \
                        patch("scripts.check_publish.scanner_path", return_value="scanner"):
                    self.assertEqual(main(), 1)
            finally:
                os.chdir(original)

    def test_push_rejects_unreviewed_tag_metadata(self):
        push = StringIO(f"refs/tags/release {'a' * 40} refs/tags/release {'0' * 40}\n")
        with patch("sys.argv", ["check_publish", "--push"]), patch("sys.stdin", push):
            self.assertEqual(main(), 1)


if __name__ == "__main__":
    unittest.main()
