#!/usr/bin/env python3
"""Bundle upstream GM synth, video helpers and loops, recording every outcome."""

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath


COMPONENTS = [
    {"name": "general_midi_synth", "version": "0.6.4", "kind": "gm",
     "url": "https://x42-plugins.com/x42/mac/x42-gmsynth-lv2-macOS-v0.6.4.zip",
     "sha256": "ee1121b1a0944da49a01778b69a241c7c70ec75854d272b52e4f27870e0cf316"},
    {"name": "video_decoder", "version": "0.9.1", "kind": "harvid",
     "url": "https://ardour.org/files/video-tools/harvid-macOS-arm64-v0.9.1.tgz",
     "sha256": "42970f480cbd0b8edc6cd45e3c9f95e17df19eb479468068c8d692a1cdb49d03"},
    {"name": "video_monitor", "version": "0.8.15", "kind": "jadeo",
     "url": "https://ardour.org/files/video-tools/jadeo-arm64-0.8.15.dmg",
     "sha256": "892fc68ebac205ecfb2de99b9e048408606361ebfa673ee3e4bc5ff51d3f0e1c"},
    {"name": "bundled_loops", "version": "upstream-current", "kind": "media",
     "url": "https://stuff.ardour.org/loops/ArdourBundledMedia.zip", "sha256": None},
]


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def download(spec, cache):
    name = spec["url"].rsplit("/", 1)[1]
    destination = cache / name
    if destination.exists() and spec["sha256"] and digest(destination) == spec["sha256"]:
        return destination
    partial = destination.with_suffix(destination.suffix + ".partial")
    started = time.monotonic()
    size = 0
    request = urllib.request.Request(spec["url"], headers={"User-Agent": "KM-Ardour-build/1"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response, partial.open("wb") as output:
            if not response.url.startswith("https://"):
                raise RuntimeError("Refusing a downgrade from HTTPS")
            while chunk := response.read(1024 * 1024):
                size += len(chunk)
                if size > 2 * 1024 * 1024 * 1024 or time.monotonic() - started > 300:
                    raise RuntimeError("Optional component exceeded its download limit")
                output.write(chunk)
        if spec["sha256"] and digest(partial) != spec["sha256"]:
            raise RuntimeError("Official component archive checksum does not match")
        partial.replace(destination)
    finally:
        partial.unlink(missing_ok=True)
    return destination


def safe_member(name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts:
        raise RuntimeError("Unsafe archive member: " + name)
    return path


def unpack_zip(archive, target):
    with zipfile.ZipFile(archive) as source:
        total = 0
        for member in source.infolist():
            safe_member(member.filename)
            mode = member.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise RuntimeError("Unexpected symbolic link in ZIP: " + member.filename)
            total += member.file_size
            if total > 4 * 1024 * 1024 * 1024:
                raise RuntimeError("Optional ZIP exceeds its extraction limit")
        for member in source.infolist():
            path = Path(source.extract(member, target))
            if not member.is_dir():
                mode = (member.external_attr >> 16) & 0o777
                path.chmod(mode or 0o644)


def copy_tree(source, destination):
    shutil.copytree(source, destination, dirs_exist_ok=True, symlinks=True)


def install(spec, archive, bundle):
    contents = bundle / "Contents"
    with tempfile.TemporaryDirectory(prefix="km-extra-") as temporary:
        staging = Path(temporary)
        if spec["kind"] == "harvid":
            with tarfile.open(archive) as source:
                for member in source.getmembers():
                    safe_member(member.name)
                source.extractall(staging, filter="data")
            if not (staging / "MacOS/harvid").is_file():
                raise RuntimeError("harvid archive does not contain the expected executable")
            copy_tree(staging / "MacOS", contents / "MacOS")
            copy_tree(staging / "lib", contents / "lib")
        elif spec["kind"] == "gm":
            unpack_zip(archive, staging)
            if not (staging / "gmsynth.lv2/manifest.ttl").is_file():
                raise RuntimeError("GM synth archive is missing its LV2 manifest")
            copy_tree(staging / "gmsynth.lv2", contents / "lib/LV2/gmsynth.lv2")
        elif spec["kind"] == "media":
            unpack_zip(archive, staging)
            copy_tree(staging, contents / "Resources/media")
        elif spec["kind"] == "jadeo":
            mount = staging / "mounted"
            mount.mkdir()
            mounted = False
            try:
                subprocess.run(["hdiutil", "attach", "-readonly", "-nobrowse", "-mountpoint", str(mount), str(archive)],
                               check=True, timeout=90, capture_output=True)
                mounted = True
                app = mount / "Jadeo.app"
                if not (app / "Contents/MacOS/Jadeo-bin").is_file():
                    raise RuntimeError("Jadeo image is missing its application")
                helpers = contents / "Helpers"
                helpers.mkdir(exist_ok=True)
                shutil.copytree(app, helpers / "Jadeo.app", symlinks=True)
            finally:
                if mounted:
                    subprocess.run(["hdiutil", "detach", str(mount)], check=True, timeout=60, capture_output=True)
            # Ardour searches PATH for xjadeo. Keep Jadeo's resources and dylibs
            # together in its original app bundle, embedded in this one app.
            launcher = contents / "MacOS/xjadeo"
            launcher.write_text('#!/bin/sh\nexec "$(dirname "$0")/../Helpers/Jadeo.app/Contents/MacOS/Jadeo-bin" "$@"\n')
            launcher.chmod(0o755)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    results = []
    for component in COMPONENTS:
        entry = dict(component)
        try:
            archive = download(component, args.cache)
            install(component, archive, args.bundle)
            entry.update({"status": "included", "archive_sha256": digest(archive)})
        except Exception as error:
            entry.update({"status": "unavailable", "reason": str(error)})
        results.append(entry)
        print(json.dumps(entry), flush=True)
    results.append({"name": "Harrison_commercial_demos", "status": "not_bundled",
                    "reason": "Commercial demo downloads are not included in this custom build."})
    metadata = args.bundle / "Contents/Resources/km-optional-components.json"
    metadata.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
