"""Build and verify deterministic AstrBot and full source archives."""

import argparse
import ast
import hashlib
import json
import re
import stat
import subprocess
from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
NAME = "astrbot_plugin_yunjian_memory"
LIMIT = 16_000_000
REQUIRED = {
    "main.py",
    "metadata.yaml",
    "logo.png",
    "_conf_schema.json",
    "requirements.txt",
    "LICENSE",
    "README.md",
    "README.webp",
    "docs/QUICK_START.md",
    "docs/WEBUI.md",
    "docs/zh/webui.md",
    "docs/en/webui.md",
    "docs/images/by-role.webp",
    "CHANGELOG.md",
    "yun/__init__.py",
    "views/dashboard/index.html",
    "views/dashboard/licenses.md",
}
DEV_ROOT = {
    ".gitattributes",
    ".gitignore",
    "AGENTS.md",
    "pyrightconfig.json",
    "pytest.ini",
    "ruff.toml",
}
EXTENSIONS = {
    "yun": {".py"},
    "views": {".html", ".js", ".css", ".md", ".png", ".webp"},
    "docs": {".md", ".webp"},
    "frontend": {".vue", ".ts", ".json", ".css", ".html", ".yaml", ".webp", ""},
    "benchmarks": {".py", ".json", ".jsonl"},
    "tests": {".py"},
    "scripts": {".py"},
    ".github": {".yml"},
}
SECRET = re.compile(
    rb"(?i)(?:\b(?:sk|rk)-(?:proj-|ant-)?[a-z0-9_-]{22,}|gh[pousr]_[a-z0-9]{30,}|"
    rb"github_pat_[a-z0-9_]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    rb"(?:[A-Z]:[\\/]+(?:Users|Apps)[\\/]+)|(?:/home/[^/\s]+/\.config/))"
)


def verify(files: dict[str, bytes], *, source: bool) -> None:
    """Reject non-distributable files, credentials and incomplete UI bundles."""
    if absent := REQUIRED - files.keys():
        raise ValueError(f"Missing plugin files: {sorted(absent)}")
    for name, content in files.items():
        path = PurePosixPath(name)
        if (
            not path.parts
            or path.as_posix() != name
            or path.is_absolute()
            or "\\" in name
            or ":" in name
            or any(
                piece
                in {
                    ".",
                    "..",
                    ".git",
                    "data",
                    "node_modules",
                    "test-results",
                    "playwright-report",
                    "__pycache__",
                }
                or piece.startswith(".env")
                for piece in path.parts
            )
        ):
            raise ValueError(f"Unsafe file: {name}")
        root = path.parts[0]
        if name not in REQUIRED and not (source and name in DEV_ROOT):
            if (
                not source and root not in {"yun", "views", "docs"}
            ) or path.suffix not in EXTENSIONS.get(root, set()):
                raise ValueError(f"File outside allowlist: {name}")
            if not path.suffix and name != "frontend/.gitignore":
                raise ValueError(f"Unexpected extension: {name}")
        if path.suffix == ".webp" and (
            content[:4] != b"RIFF" or content[8:12] != b"WEBP"
        ):
            raise ValueError(f"Invalid WebP file: {name}")
        if path.suffix not in {".png", ".webp"} and SECRET.search(content):
            raise ValueError(f"Potential private data: {name}")
        if path.suffix == ".py":
            ast.parse(content, filename=name)
        if path.suffix == ".json":
            json.loads(content)
    schema = json.loads(files["_conf_schema.json"])
    if any(
        item.get("default") for key, item in schema.items() if key.endswith("_provider")
    ):
        raise ValueError("A machine-specific model selection was found")
    if b"GNU AFFERO GENERAL PUBLIC LICENSE" not in files["LICENSE"]:
        raise ValueError("Missing AGPL text")
    view = files["views/dashboard/index.html"].decode("utf-8")
    assets = re.findall(r'(?:src|href)="\.?/([^"]+)"', view)
    if not assets or any("views/dashboard/" + asset not in files for asset in assets):
        raise ValueError("Missing UI entry points")
    if len(set(n.casefold() for n in files)) != len(files):
        raise ValueError("Case-insensitive name collision")


def verify_zip(data: bytes, *, source: bool) -> dict[str, bytes]:
    """Validate paths, integrity, size and exactly one top-level plugin folder."""
    if len(data) > LIMIT:
        raise ValueError("Compressed file exceeds 16 MB")
    with ZipFile(BytesIO(data)) as archive:
        entries = [i for i in archive.infolist() if not i.is_dir()]
        roots = {i.filename.partition("/")[0] for i in entries}
        if len(roots) != 1 or not next(iter(roots)).startswith(NAME):
            raise ValueError("Invalid plugin root")
        if sum(i.file_size for i in entries) > LIMIT:
            raise ValueError("Expanded payload exceeds 16 MB")
        if any(stat.S_ISLNK(i.external_attr >> 16) for i in entries):
            raise ValueError("Links are not distributed")
        files = {i.filename.partition("/")[2]: archive.read(i) for i in entries}
        if len(files) != len(entries):
            raise ValueError("Duplicate ZIP entries")
        verify(files, source=source)
        return files


def build(destination: Path, *, source: bool, git_export: Path | None) -> None:
    """Package the staged tree or a clean checkout, without following ignored files.

    Args:
        destination: Output directory outside the plugin source.
        source: Also create a full source archive from reviewed Git blobs.
        git_export: Optional git archive or GitHub ZIP for comparison.
    """
    # Read blobs instead of working tree paths to avoid untracked files, symlinks
    # and host-specific newline conversions. Never include repository metadata.
    records = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=ROOT)
    tracked: dict[str, bytes] = {}
    ids = []
    for row in records.split(b"\0"):
        if not row:
            continue
        head, name = row.split(b"\t", 1)
        mode, sha, stage = head.split()
        if mode != b"100644" or stage != b"0":
            raise ValueError(f"Unexpected Git entry: {name.decode()}")
        ids.append((name.decode("utf8"), sha))
    packed = subprocess.run(
        ["git", "cat-file", "--batch"],
        input=b"".join(sha + b"\n" for _, sha in ids),
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
    )
    stream = BytesIO(packed.stdout)
    for name, sha in ids:
        ref, kind, size = stream.readline().split()
        if ref != sha or kind != b"blob" or int(size) > LIMIT:
            raise ValueError("Invalid Git object")
        tracked[name] = stream.read(int(size))
        if stream.read(1) != b"\n":
            raise ValueError("Invalid object boundary")
    verify(tracked, source=True)
    files = {
        name: blob
        for name, blob in tracked.items()
        if name in REQUIRED or name.startswith(("yun/", "views/", "docs/"))
    }
    match = re.search(
        rb'^version: "(\d+\.\d+\.\d+)"$', files["metadata.yaml"], re.MULTILINE
    )
    if not match or not files["metadata.yaml"].startswith(f"name: {NAME}\n".encode()):
        raise ValueError("Unexpected metadata")
    version = match[1].decode()
    if json.loads(tracked["frontend/package.json"])["version"] != version:
        raise ValueError("Dashboard and plugin versions differ")
    if git_export:
        data = git_export.read_bytes()
        if verify_zip(data, source=False) != files:
            raise ValueError("Git archive differs from installable payload")
        print(f"Git export matches package ({len(data):,} bytes)")
    destination.mkdir(parents=True, exist_ok=True)
    checksums = []
    for suffix, payload in [("", files), ("-source", tracked)]:
        if suffix and not source:
            continue
        buffer = BytesIO()
        with ZipFile(buffer, "w") as archive:
            for name, content in sorted(payload.items()):
                info = ZipInfo(f"{NAME}/{name}", (2020, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(
                    info, content, compress_type=ZIP_DEFLATED, compresslevel=9
                )
        data = buffer.getvalue()
        if verify_zip(data, source=bool(suffix)) != payload:
            raise ValueError("Archive differs from inputs")
        path = destination / f"{NAME}-{version}{suffix}.zip"
        path.write_bytes(data)
        checksums.append(f"{hashlib.sha256(data).hexdigest()}  {path.name}")
        print(
            f"{path.name}: {len(payload)} files, {len(data):,} bytes, {sum(map(len, payload.values())):,} unpacked"
        )
    (destination / "SHA256SUMS.txt").write_text(
        "\n".join(checksums) + "\n", encoding="utf8", newline="\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist")
    parser.add_argument(
        "--source",
        action="store_true",
        help="Include the development tree in a separate ZIP",
    )
    parser.add_argument(
        "--check-export",
        type=Path,
        help="Verify a Git archive against the installable package",
    )
    args = parser.parse_args()
    build(args.out, source=args.source, git_export=args.check_export)
