#!/usr/bin/env python3
"""Stage checksum-pinned arm64 Homebrew libraries for an Intel-hosted build.

No target programs or formula post-install hooks are executed. Native Apple
tools only inspect, relocate and sign files. Homebrew's documented bottle
placeholders and equal-length build-prefix relocation are handled separately.
"""

import argparse
import concurrent.futures
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request

OLD_PREFIX = "/opt/homebrew"
TARGET_PREFIX = "/tmp/km-arm64"
MARKER = ".km-cross-sdk.json"
DOCUMENTATION_DIRS = {"doc", "man", "info"}

spec = importlib.util.spec_from_file_location(
    "km_bundle", Path(__file__).with_name("verify-macos-bundle.py"))
bundle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bundle)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def translated(value):
    return (value.replace("@@HOMEBREW_CELLAR@@", TARGET_PREFIX + "/Cellar")
            .replace("@@HOMEBREW_PREFIX@@", TARGET_PREFIX)
            .replace("@@HOMEBREW_REPOSITORY@@", TARGET_PREFIX)
            .replace("@@HOMEBREW_LIBRARY@@", TARGET_PREFIX + "/Library")
            .replace(OLD_PREFIX, TARGET_PREFIX))


def download(item, cache):
    name, entry = item
    expected = entry["sha256"]
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise ValueError("Invalid pinned checksum: " + name)
    destination = cache / (expected + ".tar.gz")
    if destination.is_file() and digest(destination) == expected:
        return name, destination
    url = urllib.parse.urlsplit(entry["url"])
    if url.scheme != "https" or url.netloc != "ghcr.io" or not url.path.startswith("/v2/homebrew/core/"):
        raise ValueError("Unexpected bottle source: " + name)
    repository = url.path.removeprefix("/v2/").split("/blobs/", 1)[0]
    token_url = "https://ghcr.io/token?" + urllib.parse.urlencode({
        "service": "ghcr.io", "scope": "repository:" + repository + ":pull"})
    for attempt in range(3):
        temporary = destination.with_suffix(".download")
        try:
            with urllib.request.urlopen(token_url, timeout=45) as response:
                token = json.load(response)["token"]
            request = urllib.request.Request(entry["url"], headers={"Authorization": "Bearer " + token})
            with urllib.request.urlopen(request, timeout=90) as source, temporary.open("wb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
            if digest(temporary) != expected:
                raise RuntimeError("Bottle checksum mismatch: " + name)
            temporary.replace(destination)
            print("Downloaded and verified", name, destination.stat().st_size, flush=True)
            return name, destination
        except Exception:
            temporary.unlink(missing_ok=True)
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def inside(path, root):
    return path.resolve().is_relative_to(root.resolve())


def documentation_only(path, keg):
    parts = path.relative_to(keg).parts
    return len(parts) >= 2 and parts[0] == "share" and parts[1] in DOCUMENTATION_DIRS


def java_class_data(path):
    """Disambiguate Java data from fat Mach-O without running target code."""
    if path.suffix != ".class":
        return False
    with path.open("rb") as source:
        if source.read(4) != b"\xca\xfe\xba\xbe":
            return False
    description = subprocess.check_output(
        ["/usr/bin/file", "-b", "--", str(path)], text=True,
        env={**os.environ, "LC_ALL": "C"})
    return description.startswith("compiled Java class data")


def extract_bottle(name, archive, prefix):
    cellar = prefix / "Cellar"
    links = []
    with tarfile.open(archive, "r:gz") as source:
        for member in source.getmembers():
            relative = PurePosixPath(member.name)
            if relative.is_absolute() or ".." in relative.parts or not relative.parts or relative.parts[0] != name:
                raise RuntimeError("Unsafe or unexpected bottle member: " + member.name)
            path = cellar.joinpath(*relative.parts)
            if not inside(path.parent, cellar):
                raise RuntimeError("Bottle member escapes Cellar: " + member.name)
            if member.isdir():
                path.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists() or path.is_symlink():
                    raise RuntimeError("Duplicate bottle member: " + str(path))
                with source.extractfile(member) as stream, path.open("xb") as output:
                    shutil.copyfileobj(stream, output)
                path.chmod(member.mode & 0o777)
            elif member.issym() or member.islnk():
                links.append((member, path))
            else:
                raise RuntimeError("Unsupported bottle member type: " + member.name)
    # Delay links until all ordinary files have been created.
    for member, path in links:
        path.parent.mkdir(parents=True, exist_ok=True)
        link = translated(member.linkname)
        if member.islnk():
            relative = PurePosixPath(link)
            if relative.is_absolute() or ".." in relative.parts:
                raise RuntimeError("Unsafe hard link: " + member.name)
            target = cellar.joinpath(*relative.parts)
            if not inside(target, cellar) or not target.is_file():
                raise RuntimeError("Unresolved hard link: " + member.name)
            os.link(target, path)
        else:
            target = Path(link) if link.startswith("/") else path.parent / link
            if not inside(target, prefix):
                raise RuntimeError("Bottle symbolic link escapes target SDK: " + member.name)
            path.symlink_to(link)
    kegs = [p for p in (cellar / name).iterdir() if p.is_dir()]
    if len(kegs) != 1:
        raise RuntimeError("Expected exactly one version for " + name)
    return kegs[0]


def relocate(path):
    # Some gettext helper data also lives outside share/doc. Require the .class
    # suffix, shared magic and the host inspector's Java identification; every
    # other file still goes through the strict Mach-O parser below.
    if java_class_data(path):
        return 0, 0
    info = bundle.macho_info(path)
    if info:
        if bundle.ARM64 not in info["architectures"]:
            raise RuntimeError("Target bottle contains non-arm64 Mach-O: " + str(path))
        command = ["/usr/bin/install_name_tool"]
        if info["id"] and translated(info["id"]) != info["id"]:
            command += ["-id", translated(info["id"])]
        for value in dict.fromkeys(info["dependencies"]):
            if translated(value) != value:
                command += ["-change", value, translated(value)]
        for value in dict.fromkeys(info["rpaths"]):
            if translated(value) != value:
                command += ["-rpath", value, translated(value)]
        changed = len(command) > 1
        path.chmod(path.stat().st_mode | 0o200)
        if changed:
            subprocess.run(command + [str(path)], check=True, stdout=subprocess.DEVNULL)
        data = path.read_bytes()
        # The alias deliberately has the same byte length as Homebrew's prefix.
        # Thus embedded paths keep their offsets; no instruction is executed.
        patched = data.replace(OLD_PREFIX.encode(), TARGET_PREFIX.encode())
        if patched != data:
            assert len(patched) == len(data)
            path.write_bytes(patched)
            changed = True
        after = bundle.macho_info(path)
        for value in after["dependencies"] + after["rpaths"] + [after["id"] or ""]:
            if "@@HOMEBREW_" in value or OLD_PREFIX in value or value.startswith("/usr/local/"):
                raise RuntimeError("Unrelocated target linkage: " + value)
        if changed and (after["id"] or after["dependencies"] or after["executable"]):
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(path)],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return 1, int(changed)
    with path.open("rb") as stream:
        signature = stream.read(8)
    if signature == b"!<arch>\n":
        archs = subprocess.check_output(["/usr/bin/lipo", "-archs", str(path)], text=True).split()
        if "arm64" not in archs:
            raise RuntimeError("Target archive lacks arm64: " + str(path))
        data = path.read_bytes()
        patched = data.replace(OLD_PREFIX.encode(), TARGET_PREFIX.encode())
        if patched != data:
            path.chmod(path.stat().st_mode | 0o200)
            path.write_bytes(patched)
        return 0, int(data != patched)
    # Relocate configuration, headers and scripts as data. Never run target scripts.
    data = path.read_bytes()
    if b"\0" not in data and (b"@@HOMEBREW_" in data or OLD_PREFIX.encode() in data):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return 0, 0
        replacement = translated(text)
        if replacement != text:
            path.chmod(path.stat().st_mode | 0o200)
            path.write_text(replacement, encoding="utf-8")
            return 0, 1
    return 0, 0


def merge_view(source, destination):
    """Expose keg files without overwriting another formula's different file."""
    if source.is_dir() and not source.is_symlink():
        if destination.is_symlink():
            if destination.resolve() == source.resolve():
                return
            raise RuntimeError("Conflicting SDK directory entry: " + str(destination))
        destination.mkdir(parents=True, exist_ok=True)
        for child in source.iterdir():
            # Documentation does not belong in the compiler's shared view.
            if source.name == "share" and child.name in DOCUMENTATION_DIRS:
                continue
            merge_view(child, destination / child.name)
    elif destination.exists() or destination.is_symlink():
        if source.is_file() and destination.is_file() and digest(source) == digest(destination):
            return
        if source.resolve() != destination.resolve():
            raise RuntimeError("Conflicting SDK view entry: " + str(destination))
    else:
        destination.symlink_to(os.path.relpath(source, destination.parent))


def stage(manifest, cache, physical):
    if sys.platform != "darwin" or os.uname().machine != "x86_64":
        raise RuntimeError("This staging job requires an Intel Mac host")
    prefix = Path(TARGET_PREFIX)
    if len(OLD_PREFIX.encode()) != len(TARGET_PREFIX.encode()):
        raise RuntimeError("Build-prefix relocation must preserve length")
    if prefix.exists() or prefix.is_symlink() or physical.exists():
        raise RuntimeError("Refusing to replace an existing SDK directory or alias")
    data = json.loads(manifest.read_text())
    entries = data["formulae"]
    for name, entry in entries.items():
        if entry["tag"] not in {"arm64_sequoia", "all"}:
            raise RuntimeError("Unexpected bottle architecture: " + name)
        if any(dep not in entries for dep in entry["dependencies"]):
            raise RuntimeError("Incomplete pinned dependency closure: " + name)
    physical.mkdir(parents=True)
    prefix.symlink_to(physical, target_is_directory=True)
    (prefix / "Cellar").mkdir()
    (prefix / "opt").mkdir()
    cache.mkdir(parents=True, exist_ok=True)
    manifest_sha = digest(manifest)
    (prefix / MARKER).write_text(json.dumps({"manifest_sha256": manifest_sha, "complete": False}))
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        downloaded = dict(pool.map(lambda item: download(item, cache), entries.items()))
    kegs = {}
    for name in sorted(entries):
        keg = extract_bottle(name, downloaded[name], prefix)
        kegs[name] = keg
        (prefix / "opt" / name).symlink_to(os.path.relpath(keg, prefix / "opt"))
    images = changed = 0
    inodes = {}
    for name, keg in kegs.items():
        for path in sorted(keg.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            # Documentation may include foreign-format example binaries, such
            # as Java .class files sharing the fat Mach-O CAFEBABE signature.
            # These directories are not exposed in the compiler SDK or bundle.
            if documentation_only(path, keg):
                continue
            identity = (path.stat().st_dev, path.stat().st_ino)
            if identity in inodes:
                # install_name_tool/codesign may replace the primary inode.
                # Keep all names of an original hard link on the patched file.
                primary = inodes[identity]
                current = (primary.stat().st_dev, primary.stat().st_ino)
                if current != identity:
                    path.unlink()
                    os.link(primary, path)
                continue
            inodes[identity] = path
            count, patched = relocate(path)
            inodes[(path.stat().st_dev, path.stat().st_ino)] = path
            images += count
            changed += patched
        print("Relocated and checked", name, flush=True)
    for keg in kegs.values():
        for directory in ("include", "lib", "share", "etc"):
            source = keg / directory
            if source.is_dir():
                merge_view(source, prefix / directory)
    result = {"manifest_sha256": manifest_sha, "complete": True,
              "target_prefix": TARGET_PREFIX, "physical_prefix": str(physical),
              "target_architecture": "arm64", "formula_count": len(entries),
              "verified_macho_images": images, "relocated_files": changed,
              "executed_target_programs": False}
    (prefix / MARKER).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--physical-prefix", type=Path, required=True)
    args = parser.parse_args()
    stage(args.manifest.resolve(), args.cache.resolve(), args.physical_prefix.resolve())
