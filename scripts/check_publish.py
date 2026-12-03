"""Offline publication checks against Git objects, never ignored runtime files."""

import argparse
from io import BytesIO
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile


IDENTITY = ("Repository Contributor", "contributor@example.invalid")
EMAIL = re.compile(r"(?<![\w:%+/\\-])[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b", re.I)
PUBLIC_ROLE_IDS = {"7f951dda-4ed3-4680-a7ca-43fe172d538d"}
PATTERNS = {
    "personal home path": re.compile(r"(?:[a-z]:[\\/]+users[\\/]+|/home/)[\w.-]+", re.I),
    "Azure subscription path": re.compile(r"/subscriptions/[0-9a-f-]{36}", re.I),
    "deployed ACA hostname": re.compile(
        r"\b[a-z0-9-]+\.[a-z0-9-]+\.[a-z0-9-]+\.azurecontainerapps\.io\b", re.I
    ),
}
FORBIDDEN_SUFFIXES = {
    ".key", ".pem", ".pfx", ".p12", ".cer", ".crt", ".der", ".ovpn",
    ".db", ".sqlite", ".sqlite3", ".log", ".zip", ".bak", ".tmp",
}
TEXT_SUFFIXES = {".py", ".js", ".css", ".html", ".json", ".yaml", ".yml",
                 ".md", ".txt", ".bicep", ".toml", ".sh", ".conf", ".ps1", ".service"}
EXAMPLES = {
    ".vscode/tasks.example.json", "config/vpn.example.json", "config/tinyproxy.conf",
}


def git(*args):
    return subprocess.check_output(["git", *args])


def check_path(name, mode):
    path = PurePosixPath(name)
    check_text("Git filename", name)
    if mode != "100644" and mode != "100755":
        raise ValueError(f"{name}: links, submodules and unresolved index entries are not publishable")
    if path.is_absolute() or ".." in path.parts or "\\" in name:
        raise ValueError("Unsafe Git path")
    if name in EXAMPLES:
        return
    if (path.parts[0] in {"config", ".vscode", ".venv", "secrets", "credentials",
                          "reports", "test-results", "playwright-report"}
            or path.name.startswith((".env", "~$")) or path.suffix.lower() in FORBIDDEN_SUFFIXES
            or path.name.endswith((".parameters.json", ".state.json", "-outputs.json",
                                    "-token.txt", "-what-if.json"))
            or path.name == "outputs.json"):
        raise ValueError(f"{name}: generated, secret-bearing or machine-specific file")


def check_text(label, text, *, check_uuid=True):
    for kind, pattern in PATTERNS.items():
        for match in pattern.finditer(text):
            if kind == "personal home path" and match.group() == "/home/pwuser":
                continue
            raise ValueError(f"{label}: {kind} detected (value withheld)")
    for match in EMAIL.finditer(text):
        domain = match.group(1).lower()
        address = match.group(0)
        if (domain in {"example.com", "example.org", "example.net"}
                or domain.endswith((".invalid", ".example", ".test"))
                or re.fullmatch(r"(?:\d+\+)?Copilot@users\.noreply\.github\.com", address, re.I)):
            continue
        raise ValueError(f"{label}: non-example email address detected (value withheld)")
    if check_uuid and any(m.group().lower() not in PUBLIC_ROLE_IDS for m in UUID.finditer(text)):
        raise ValueError(f"{label}: non-public UUID detected (value withheld)")


def document_text(name, data):
    if name.lower().endswith(".pptx"):
        texts = []
        with ZipFile(BytesIO(data)) as archive:
            for entry in archive.infolist():
                if entry.is_dir():
                    continue
                if not entry.filename.endswith((".xml", ".rels")):
                    raise ValueError(f"{name}: opaque presentation content requires manual removal")
                raw = archive.read(entry).decode("utf-8")
                check_text(name, raw, check_uuid=False)
                root = ET.fromstring(raw)
                for node in root.iter():
                    if node.tag.rsplit("}", 1)[-1] in {"creator", "lastModifiedBy"} and node.text:
                        raise ValueError(f"{name}: document author metadata must be empty")
                    for value in node.attrib.values():
                        check_text(name, value, check_uuid=False)
                        texts.append(value)
                text = "".join(root.itertext())
                check_text(name, text)
                texts.extend((raw, text))
        return "\n".join(texts)
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(data), strict=True)
    if reader.is_encrypted or reader.attachments:
        raise ValueError(f"{name}: encrypted PDFs and attachments are not publishable")
    texts = [str(reader.metadata or {})]
    metadata = reader.trailer["/Root"].get("/Metadata")
    if metadata is not None:
        raw = metadata.get_object().get_data().decode("utf-8-sig")
        root = ET.fromstring(raw)
        texts.extend((raw, "".join(root.itertext())))
        for node in root.iter():
            if (node.tag.rsplit("}", 1)[-1] in {"creator", "Author", "author", "lastModifiedBy"}
                    and "".join(node.itertext()).strip()):
                raise ValueError(f"{name}: XMP author metadata must be empty")
    for page in reader.pages:
        if page.images:
            raise ValueError(f"{name}: raster images require manual removal before publication")
        texts.append(page.extract_text() or "")
        for annotation in page.get("/Annots", []):
            texts.append(str(annotation.get_object()))
    text = "\n".join(texts)
    check_text(name, text)
    if reader.metadata and reader.metadata.get("/Author"):
        raise ValueError(f"{name}: document author metadata must be empty")
    return text


def collect_entries(revision=None):
    if revision is None:
        records = git("ls-files", "--stage", "-z")
    else:
        records = git("ls-tree", "-r", "-z", revision)
    entries = []
    for record in records.split(b"\0"):
        if not record:
            continue
        metadata, raw_name = record.split(b"\t", 1)
        fields = metadata.decode("ascii").split()
        mode, oid = (fields[0], fields[1]) if revision is None else (fields[0], fields[2])
        name = raw_name.decode("utf-8")
        check_path(name, mode)
        if revision is None and fields[2] != "0":
            raise ValueError(f"{name}: unresolved index entry")
        entries.append((name, oid))
    return entries


def check_identity(name, email):
    if (name, email) != IDENTITY:
        raise ValueError("Commit author/committer must use the documented anonymous repository identity")


def scanner_path():
    local = Path(os.fsdecode(git("rev-parse", "--git-path", "tools").strip()))
    executable = os.environ.get("GITLEAKS_BIN") or shutil.which("gitleaks")
    if not executable:
        candidate = local / ("gitleaks.exe" if os.name == "nt" else "gitleaks")
        if candidate.is_file():
            executable = str(candidate.resolve())
    if not executable:
        raise ValueError("Gitleaks missing: install it locally; publication checks fail closed")
    return executable


def scan(revisions, *, commit=False):
    scanner = scanner_path()
    if commit:
        for variable in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
            identity = git("var", variable).decode().strip()
            match = re.fullmatch(r"(.*) <([^<>]+)> \d+ [+-]\d{4}", identity)
            if not match:
                raise ValueError("Cannot parse Git identity")
            check_identity(*match.groups())
    seen = set()
    count = 0
    with tempfile.TemporaryDirectory(prefix="publication-check-") as directory:
        output = Path(directory)
        for revision in revisions:
            if revision is not None:
                headers = git("cat-file", "commit", revision).split(b"\n\n", 1)[0]
                if b"\ngpgsig " in headers or b"\nmergetag " in headers:
                    raise ValueError("Signed commit/tag metadata requires a separate privacy review")
                metadata = git("show", "-s", "--format=%an%x00%ae%x00%cn%x00%ce%x00%B",
                               revision).decode("utf-8")
                author, email, committer, committer_email, message = metadata.split("\0", 4)
                check_identity(author, email)
                check_identity(committer, committer_email)
                check_text("commit message", message)
                (output / f"commit-{revision}.txt").write_text(message, encoding="utf-8")
            for name, oid in collect_entries(revision):
                if (name, oid) in seen:
                    continue
                seen.add((name, oid))
                data = git("cat-file", "blob", oid)
                path = PurePosixPath(name)
                if path.suffix.lower() in {".pptx", ".pdf"}:
                    text = document_text(name, data)
                else:
                    if path.suffix.lower() not in TEXT_SUFFIXES and "." in path.name[1:]:
                        if not (path.name.startswith((".", "Dockerfile.")) or path.name.endswith(".example")):
                            raise ValueError(f"{name}: unsupported publication format")
                    text = data.decode("utf-8")
                    check_text(name, text)
                # Flatten exports to avoid writing Git-controlled paths outside the temporary directory.
                (output / f"{count}-{path.name}.txt").write_text(text, encoding="utf-8")
                count += 1
        result = subprocess.run(
            [scanner, "dir", str(output), "--config", ".gitleaks.toml",
             "--redact=100", "--no-banner", "--log-level", "error"], check=False
        )
        if result.returncode:
            raise ValueError("Gitleaks rejected publication content or failed; no upload is permitted")
    print(f"Publication checks passed: {count} unique file versions; secrets, PII patterns and documents.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="Scan every indexed file, not just the diff")
    mode.add_argument("--commit", action="store_true", help="Also enforce anonymous Git identity")
    mode.add_argument("--push", action="store_true", help="Read pre-push refs and scan their entire history")
    args = parser.parse_args()
    revisions = [None]
    if args.push:
        revisions = []
        for line in sys.stdin:
            local_ref, local, _, _ = line.split()
            if set(local) == {"0"}:
                continue
            if not local_ref.startswith("refs/heads/"):
                print("Publication blocked: only branch refs are supported; review tags separately",
                      file=sys.stderr)
                return 1
            revisions.extend(git("rev-list", local).decode("ascii").splitlines())
        revisions = list(dict.fromkeys(revisions))
    try:
        scan(revisions, commit=args.commit)
    except (ValueError, OSError, ImportError, subprocess.CalledProcessError, ET.ParseError) as error:
        print(f"Publication blocked: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
