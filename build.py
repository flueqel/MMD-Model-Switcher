"""Build one Windows executable. Run in a clean build venv on Windows x64."""

from pathlib import Path
import argparse
import hashlib
import os
import sys
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent


def build(entry, name, output, scratch, paths=()):
    if os.name != "nt":
        raise SystemExit("A Windows build environment is required.")
    output = Path(output).resolve()
    scratch = Path(scratch).resolve()
    scratch.mkdir(parents=True, exist_ok=True)
    args = [
        sys.executable,
        "-I",
        "-B",
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--noupx",
        "--name",
        name,
        "--log-level",
        "WARN",
        "--distpath",
        str(output),
        "--workpath",
        str(scratch / "work"),
        "--specpath",
        str(scratch),
        "--icon",
        str(ROOT / "assets/mark.ico"),
        "--version-file",
        str(ROOT / "assets/version.txt"),
        "--add-data",
        str(ROOT / "assets/mark.ico") + ";assets",
        "--add-data",
        str(ROOT / "LICENSE") + ";.",
        "--add-data",
        str(ROOT / "THIRD_PARTY_NOTICES.txt") + ";.",
        "--hidden-import=encodings.cp932",
        "--hidden-import=encodings.gbk",
        "--exclude-module=unittest",
        "--exclude-module=pydoc",
        "--exclude-module=doctest",
        "--exclude-module=pytest",
    ]
    for p in [ROOT, *paths]:
        args.extend(["--paths", str(p)])
    subprocess.run([*args, str(entry)], cwd=ROOT, check=True)
    print(output / (name + ".exe"))


def bundle(folder):
    """Package the checked-out source and the Windows build for GitHub Releases."""
    from mmdswitch import VERSION

    name = "MMD-Model-Switcher"
    base = f"{name}-v{VERSION}"
    folder = Path(folder)
    exe = folder / f"{name}.exe"
    if not exe.is_file():
        raise FileNotFoundError(exe)
    files = [exe]
    docs = [
        "LICENSE", "THIRD_PARTY_NOTICES.txt", "README.md", "README.zh-CN.md",
        "README.ja.md", "RELEASE_NOTES.md", "assets/mark.png",
    ]
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT)
    sources = tracked.decode("utf-8").strip("\0").split("\0")
    for item in sources:
        if item in docs or item in {
            "app.py", "build.py", "requirements-build.txt", ".github/workflows/windows.yml",
            ".gitignore", "assets/mark.ico", "assets/version.txt",
        }:
            continue
        if Path(item).parent not in (Path("tests"), Path("mmdswitch")) or not item.endswith(".py"):
            raise ValueError(f"Review unexpected source file before release: {item}")
    if not set(docs).issubset(sources):
        raise ValueError("Missing license or documentation")
    for kind, entries in [("source", sources), ("win-x64", [exe.name, *docs])]:
        path = folder / f"{base}-{kind}.zip"
        with ZipFile(path, "w", compression=ZIP_DEFLATED, compresslevel=9) as archive:
            for item in sorted(entries):
                source = exe if item == exe.name else ROOT / item
                if source.is_symlink():
                    raise ValueError(item)
                archive.write(source, f"{name}/{item}")
        with ZipFile(path) as archive:
            if archive.testzip() or len(archive.namelist()) != len(entries):
                raise ValueError(path)
        files.append(path)
    sums = "".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in files)
    (folder / "SHA256SUMS.txt").write_text(sums, encoding="ascii", newline="\n")
    print(sums)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", action="store_true", help="Include ZIPs and SHA256SUMS from a Git checkout")
    args = parser.parse_args()
    build(ROOT / "app.py", "MMD-Model-Switcher", ROOT / "dist", ROOT / "build")
    if args.bundle:
        bundle(ROOT / "dist")
