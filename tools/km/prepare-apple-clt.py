#!/usr/bin/env python3
"""Prepare Apple's public CLT 13.2 payloads in an isolated, owned directory.

Never runs an installer or its scripts, changes xcode-select, or requires sudo.
The public catalog digest covers the compressed XAR TOC, not the entire package.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import sys


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("km_source_fetch", HERE / "fetch-official-sources.py")
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)
MARKER = ".km-apple-clt13-owned"


def verify_package(path, package):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Not a regular package: {path}")
    if fetch.file_digest(path) != (package["sha256"], package["size"]):
        raise ValueError(f"Package size/SHA-256 mismatch: {path.name}")
    with path.open("rb") as handle:
        magic, header_size, version, toc_size, _, algorithm = struct.unpack(">4sHHQQI", handle.read(28))
        if magic != b"xar!" or version != 1 or algorithm != 1 or not 28 <= header_size <= 64:
            raise ValueError(f"Unexpected XAR header: {path.name}")
        if not 0 < toc_size <= 1024 * 1024:
            raise ValueError("Unexpected XAR table size")
        handle.seek(header_size)
        actual = hashlib.sha1(handle.read(toc_size)).hexdigest()
    if actual != package["catalog_toc_sha1"]:
        raise ValueError(f"Apple catalog TOC digest mismatch: {path.name}")


def command(args, log, env=None):
    result = subprocess.run(args, env=env, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, timeout=300, check=False)
    log.write_text(result.stdout, encoding="utf-8")
    if result.returncode:
        raise RuntimeError(f"{Path(args[0]).name} failed ({result.returncode}); see {log}")
    return result.stdout.strip()


def check_signature(path, logs):
    output = command(["/usr/sbin/pkgutil", "--check-signature", str(path)],
                     logs / f"{path.name}.signature.txt")
    if not re.search(r"^\s*Status:\s*(?:signed Apple Software|signed by a certificate trusted by (?:macOS|Mac OS X))\s*$", output, re.M):
        raise ValueError(f"Apple package signature is not reported trusted: {path.name}")
    for number, subject in enumerate(("Software Update", "Apple Software Update Certification Authority", "Apple Root CA"), 1):
        if not re.search(rf"^\s*{number}\.\s+{re.escape(subject)}\s*$", output, re.M):
            raise ValueError(f"Unexpected Apple certificate chain: {path.name}")
    return output


def prepare_root(root, manifest_hash):
    if root.is_symlink() or len(root.absolute().parts) < 3:
        raise ValueError("Unsafe toolchain root")
    marker = root / MARKER
    if root.exists():
        if not marker.is_file() or marker.is_symlink() or marker.read_text().strip() != manifest_hash:
            raise ValueError(f"Refusing preexisting root without this manifest's ownership marker: {root}")
    else:
        root.mkdir(parents=True)
        marker.write_text(manifest_hash + "\n")
    return root.resolve()


def probe(clt, manifest, logs):
    sdk = clt / "SDKs" / manifest["expected_sdk_directory"]
    clang = clt / "usr/bin/clang"
    env = os.environ.copy()
    env.update(DEVELOPER_DIR=str(clt), SDKROOT=str(sdk), LANG="C", LC_ALL="C")
    version = command([str(clang), "--version"], logs / "apple-clang-version.txt", env)
    if version.splitlines()[0] != manifest["expected_clang"]:
        raise ValueError(f"Unexpected extracted compiler: {version.splitlines()[0]}")
    settings = plistlib.loads((sdk / "SDKSettings.plist").read_bytes())
    if settings.get("Version") != manifest["expected_sdk_version"]:
        raise ValueError(f"Unexpected extracted SDK version: {settings.get('Version')}")
    selected_clang = command(["/usr/bin/xcrun", "--find", "clang"], logs / "apple-xcrun-clang.txt", env)
    selected_sdk = command(["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-path"], logs / "apple-xcrun-sdk.txt", env)
    sdk_version = command(["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-version"], logs / "apple-xcrun-sdk-version.txt", env)
    if Path(selected_clang).resolve() != clang.resolve() or Path(selected_sdk).resolve() != sdk.resolve():
        raise ValueError("xcrun did not select the isolated compiler and SDK")
    if sdk_version != manifest["expected_sdk_version"]:
        raise ValueError(f"xcrun reported unexpected SDK version: {sdk_version}")
    # Verify that the archived compiler, linker and C++ headers work together
    # on this host before starting the lengthy dependency build.
    source = logs / 'apple-toolchain-probe.cc'
    source.write_text('#include <vector>\nint main() { std::vector<int> v(1, 0); return v[0]; }\n')
    cxx = clt / 'usr/bin/clang++'
    for arch in ('x86_64', 'arm64'):
        executable = logs / ('apple-toolchain-probe-' + arch)
        command([str(cxx), '-std=c++17', '-arch', arch, '-mmacosx-version-min=11.0',
                 '-isysroot', str(sdk), str(source), '-o', str(executable)],
                logs / ('apple-toolchain-compile-' + arch + '.txt'), env)
        command(['/usr/bin/lipo', str(executable), '-verify_arch', arch],
                logs / ('apple-toolchain-architecture-' + arch + '.txt'), env)
        if arch == 'x86_64':
            command([str(executable)], logs / 'apple-toolchain-host-run.txt', env)
    return {"developer_dir": str(clt), "sdk_root": str(sdk), "sdk_version": sdk_version,
            "compiler": version, "xcrun_clang": selected_clang, "xcrun_sdk": selected_sdk,
            "cxx17_compile_link": ['x86_64', 'arm64'], "native_probe_executed": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--logs", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=HERE / "apple-clt13.json")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise RuntimeError("Extraction/signature validation requires macOS; no installer is run")
    raw = args.manifest.read_bytes()
    manifest = json.loads(raw)
    manifest_hash = hashlib.sha256(raw).hexdigest()
    args.cache.mkdir(parents=True, exist_ok=True)
    args.logs.mkdir(parents=True, exist_ok=True)
    cache, logs = args.cache.resolve(), args.logs.resolve()
    root = prepare_root(args.root, manifest_hash)
    clt = root / "CommandLineTools"
    packages = manifest["packages"]
    signatures = {}
    for package in packages:
        name = package["filename"]
        if not re.fullmatch(r"[A-Za-z0-9_]+\.pkg", name):
            raise ValueError("Unexpected package filename")
        print(fetch.fetch_source(package, cache, 30, 3, False), flush=True)
        verify_package(cache / name, package)
        signatures[name] = check_signature(cache / name, logs)
    complete = root / ".complete"
    reused = complete.is_file() and complete.read_text().strip() == manifest_hash
    if not reused:
        staging = root / "expanded"
        for path in (staging, clt):
            if path.is_symlink():
                raise ValueError(f"Refusing symlink inside toolchain root: {path}")
            if path.exists():
                shutil.rmtree(path)
        staging.mkdir()
        for package in packages:
            name = package["filename"]
            expanded = staging / name
            print(f"Expanding Apple-signed {name}", flush=True)
            command(["/usr/sbin/pkgutil", "--expand-full", str(cache / name), str(expanded)],
                    logs / f"{name}.expand.txt")
            payload = expanded / "Payload/Library/Developer/CommandLineTools"
            if not payload.is_dir() or payload.is_symlink():
                raise ValueError(f"Unexpected package payload layout: {name}")
            shutil.copytree(payload, clt, symlinks=True, dirs_exist_ok=True, copy_function=shutil.copy2)
        # Scripts in the expanded packages are deliberately never invoked.
        shutil.rmtree(staging)
    provenance = probe(clt, manifest, logs)
    provenance.update(product=manifest["product"], package_version=manifest["package_version"],
                      manifest_sha256=manifest_hash, packages=packages, signatures=signatures,
                      reused_owned_toolchain=reused, catalog=manifest["catalog"])
    (logs / "apple-clt-provenance.json").write_text(json.dumps(provenance, indent=2) + "\n")
    complete.write_text(manifest_hash + "\n")
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as handle:
            handle.write(f"DEVELOPER_DIR={clt}\nSDKROOT={provenance['sdk_root']}\nKM_APPLE_CLT=1\n")
    print(f"Verified {manifest['expected_clang']}; macOS SDK {provenance['sdk_version']}", flush=True)
    print(f"DEVELOPER_DIR={clt}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
