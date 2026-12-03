#!/usr/bin/env python3
"""Check an arm64 app's Mach-O dependency closure; optionally vendor dependencies.

The checker itself is platform independent. Repair and signing require macOS.
Mach-O layouts follow Apple's cctools include/mach-o/{loader,fat}.h.
"""

import argparse
import hashlib
import json
import os
import plistlib
import shutil
import struct
import subprocess
import sys
from pathlib import Path


ARM64 = 0x0100000C
APPLE_PATHS = ("/usr/lib/", "/System/Library/", "/Library/Apple/System/Library/")
LOAD_DYLIB = {0xC, 0x18, 0x1F, 0x20, 0x23}


def apple_dependency(value):
    return value.startswith("/") and os.path.normpath(value).startswith(APPLE_PATHS)


def within(path, root):
    return path.resolve().is_relative_to(root.resolve())


def macho_info(path):
    """Read the arm64 slice, including every dependency and runpath."""
    with path.open("rb") as stream:
        magic = stream.read(4)
        if magic not in (b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
                         b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"):
            return None
        data = magic + stream.read()
    offsets = []
    architectures = []
    if magic in (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"):
        endian = ">" if magic[0] == 0xCA else "<"
        wide = magic in (b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca")
        count = struct.unpack_from(endian + "I", data, 4)[0]
        if count > 128:
            raise ValueError("Implausible Mach-O slice count: " + str(path))
        for index in range(count):
            values = struct.unpack_from(endian + ("iiQQII" if wide else "iiIII"), data, 8 + index * (32 if wide else 20))
            cpu, _, offset, size = values[:4]
            if offset + size > len(data):
                raise ValueError("Mach-O slice exceeds file: " + str(path))
            architectures.append(cpu)
            if cpu == ARM64:
                offsets.append(offset)
    else:
        offsets.append(0)
    result = None
    for offset in offsets:
        signature = data[offset:offset + 4]
        endian = "<" if signature[:1] in (b"\xce", b"\xcf") else ">"
        header = struct.unpack_from(endian + "IiiIIII", data, offset)
        _, cpu, _, filetype, count, command_bytes, _ = header
        if cpu not in architectures:
            architectures.append(cpu)
        if cpu != ARM64:
            continue
        cursor = offset + (32 if signature in (b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe") else 28)
        end = cursor + command_bytes
        if count > 100000 or end > len(data):
            raise ValueError("Invalid Mach-O load command table: " + str(path))
        result = {"dependencies": [], "rpaths": [], "id": None, "executable": filetype == 2,
                  "minimum_macos": None, "sdk": None, "platform": None}
        for _ in range(count):
            command, size = struct.unpack_from(endian + "II", data, cursor)
            kind = command & 0x7FFFFFFF
            if size < 8 or cursor + size > end:
                raise ValueError("Invalid Mach-O load command length: " + str(path))
            if kind in LOAD_DYLIB | {0xD, 0x1C}:
                relative = struct.unpack_from(endian + "I", data, cursor + 8)[0]
                if relative >= size:
                    raise ValueError("Invalid Mach-O load command string: " + str(path))
                text = data[cursor + relative:cursor + size].split(b"\0", 1)[0].decode("utf-8")
                if kind in LOAD_DYLIB:
                    result["dependencies"].append(text)
                elif kind == 0xD:
                    result["id"] = text
                else:
                    result["rpaths"].append(text)
            elif kind in (0x24, 0x32):  # LC_VERSION_MIN_MACOSX / LC_BUILD_VERSION
                if size < (24 if kind == 0x32 else 16):
                    raise ValueError("Invalid Mach-O platform command: " + str(path))
                if kind == 0x32:
                    platform, minimum, sdk = struct.unpack_from(endian + "III", data, cursor + 8)
                else:
                    platform = 1  # PLATFORM_MACOS
                    minimum, sdk = struct.unpack_from(endian + "II", data, cursor + 8)
                def version(value):
                    return [value >> 16, (value >> 8) & 0xFF, value & 0xFF]
                result.update({"platform": platform, "minimum_macos": version(minimum), "sdk": version(sdk)})
            cursor += size
        break
    if result is None:
        result = {"dependencies": [], "rpaths": [], "id": None, "executable": False,
                  "minimum_macos": None, "sdk": None, "platform": None}
    result["architectures"] = architectures
    return result


class Bundle:
    def __init__(self, path, roots=(), build=None):
        self.path = path.resolve()
        self.contents = self.path / "Contents"
        with (self.contents / "Info.plist").open("rb") as stream:
            self.plist = plistlib.load(stream)
        self.main = self.contents / "MacOS" / self.plist["CFBundleExecutable"]
        self.roots = [Path(p).resolve() for p in roots]
        self.build = Path(build).resolve() if build else None
        if self.build:
            self.roots.append(self.build)
        self.copied = []
        self.changes = []

    def executable_for(self, image, info):
        if info["executable"]:
            return image
        # Nested helpers must resolve against their own app's executable.
        for parent in image.parents:
            if parent.suffix == ".app" and parent != self.path:
                with (parent / "Contents/Info.plist").open("rb") as stream:
                    nested = plistlib.load(stream)
                return parent / "Contents/MacOS" / nested["CFBundleExecutable"]
            if parent == self.path:
                break
        return self.main

    def expand(self, value, image, executable):
        if value.startswith("@loader_path/"):
            return image.parent / value[len("@loader_path/"):]
        if value.startswith("@executable_path/"):
            return executable.parent / value[len("@executable_path/"):]
        if value.startswith("/"):
            return Path(value)
        if not value.startswith("@") and self.build:
            return self.build / value
        return None

    def resolve(self, value, image, info):
        executable = self.executable_for(image, info)
        candidates = []
        direct = self.expand(value, image, executable)
        if direct is not None:
            candidates.append(direct)
        if value.startswith("@rpath/"):
            suffix = value[len("@rpath/"):]
            runpaths = [(value, image) for value in info["rpaths"]]
            if executable != image:
                exe_info = macho_info(executable)
                if exe_info:
                    runpaths += [(value, executable) for value in exe_info["rpaths"]]
            for runpath, owner in runpaths:
                expanded = self.expand(runpath + "/" + suffix, owner, executable)
                if expanded is not None:
                    candidates.append(expanded)
            if self.roots or self.build:
                candidates.append(self.contents / "lib" / suffix)
        # Resolve the original upstream build's relative library install names.
        if self.build and value.startswith("libs/"):
            candidates.append(self.build / value)
        existing = [candidate.resolve() for candidate in candidates if candidate.is_file()]
        internal = [candidate for candidate in existing if within(candidate, self.path)]
        if internal:
            return internal[0]
        if existing:
            return existing[0]
        # During repair, Homebrew keg-only dependencies can be reached through
        # their recorded Cellar or opt directory even if a runpath was omitted.
        if self.roots:
            basename = Path(value).name
            bundled = self.contents / "lib" / basename
            if bundled.is_file():
                return bundled.resolve()
            for root in self.roots:
                for pattern in ("lib/" + basename, "opt/*/lib/" + basename, "Cellar/*/*/lib/" + basename):
                    matches = sorted(root.glob(pattern))
                    if matches:
                        return matches[0].resolve()
        return None

    def images(self):
        found = []
        for path in sorted(self.path.rglob("*")):
            if path.is_symlink():
                if not within(path, self.path) or not path.exists():
                    raise RuntimeError("Broken or escaping bundle symlink: " + str(path))
                continue
            if path.is_file():
                info = macho_info(path)
                if info:
                    found.append((path, info))
        return found

    def repair(self):
        if sys.platform != "darwin":
            raise RuntimeError("Dependency repair requires install_name_tool on macOS")
        processed = set()
        while True:
            pending = [(path, info) for path, info in self.images() if path not in processed]
            if not pending:
                break
            for image, info in pending:
                if ARM64 not in info["architectures"]:
                    raise RuntimeError("Missing arm64 slice: " + str(image))
                command = ["install_name_tool"]
                for dependency in info["dependencies"]:
                    if apple_dependency(dependency):
                        continue
                    resolved = self.resolve(dependency, image, info)
                    if resolved is None:
                        raise RuntimeError(f"Unresolved dependency {dependency} in {image}")
                    if not within(resolved, self.path):
                        if not any(within(resolved, root) for root in self.roots):
                            raise RuntimeError("Dependency outside approved build roots: " + str(resolved))
                        target = self.contents / "lib" / resolved.name
                        if not target.exists():
                            shutil.copy2(resolved, target)
                            self.copied.append({"source": str(resolved), "target": str(target.relative_to(self.path)),
                                                "sha256_before_relocation": hashlib.sha256(target.read_bytes()).hexdigest()})
                        resolved = target
                    relocated = "@loader_path/" + os.path.relpath(resolved, image.parent)
                    if dependency != relocated:
                        command += ["-change", dependency, relocated]
                if info["id"] and not info["id"].startswith("@"):
                    new_id = "@rpath/" + str(image.relative_to(self.contents))
                    if new_id != info["id"]:
                        command += ["-id", new_id]
                for runpath in set(info["rpaths"]):
                    expanded = self.expand(runpath, image, self.executable_for(image, info))
                    if expanded is None or not within(expanded, self.path):
                        command += ["-delete_rpath", runpath]
                if len(command) > 1:
                    image.chmod(image.stat().st_mode | 0o200)
                    subprocess.run(command + [str(image)], check=True)
                    self.changes.append(str(image.relative_to(self.path)))
                processed.add(image)

    def verify(self, require_ardour=False):
        errors = []
        images = self.images()
        if not self.main.is_file() or not os.access(self.main, os.X_OK):
            errors.append("The app executable is absent or not executable")
        if not images:
            errors.append("The app has no Mach-O images")
        declared_minimum = self.plist.get('LSMinimumSystemVersion')
        declared_parts = None
        if declared_minimum:
            declared_parts = [int(part) for part in declared_minimum.split('.')]
            declared_parts = (declared_parts + [0, 0])[:3]
        actual_minimum = [0, 0, 0]
        for image, info in images:
            if ARM64 not in info["architectures"]:
                errors.append("Missing arm64 slice: " + str(image.relative_to(self.path)))
            if info['platform'] is not None and info['platform'] != 1:
                errors.append("Non-macOS binary platform: " + str(image.relative_to(self.path)))
            if info['minimum_macos'] is not None:
                actual_minimum = max(actual_minimum, info['minimum_macos'])
                if declared_parts is not None and info['minimum_macos'] > declared_parts:
                    errors.append("Binary requires a newer macOS than Info.plist declares: " +
                                  str(image.relative_to(self.path)) + ' ' +
                                  '.'.join(map(str, info['minimum_macos'])))
            for dependency in info["dependencies"]:
                if apple_dependency(dependency):
                    continue
                target = self.resolve(dependency, image, info)
                if target is None or not within(target, self.path):
                    errors.append(f"External/unresolved dependency: {image.relative_to(self.path)} -> {dependency}")
                elif macho_info(target) is None:
                    errors.append("Dependency is not Mach-O: " + str(target))
            for runpath in info["rpaths"]:
                expanded = self.expand(runpath, image, self.executable_for(image, info))
                if expanded is None or not within(expanded, self.path):
                    errors.append(f"External runpath: {image.relative_to(self.path)} -> {runpath}")
        if require_ardour:
            required = ["lib/ardour-au-scanner", "lib/ardour-vst3-scanner", "Resources/system_config",
                        "Resources/ardour.menus", "Resources/default_ui_config", "Resources/km-build.json",
                        "Resources/ardour.keys", "Resources/clearlooks.rc",
                        "lib/gtkengines/engines/libclearlooks.so",
                        "Resources/fonts.conf", "Resources/ArdourMono.ttf", "Resources/ArdourSans.ttf",
                        "Resources/resources/KM Ardour-splash.png", "Resources/themes/dark-km ardour.colors"]
            for relative in required:
                if not (self.contents / relative).is_file():
                    errors.append("Missing required Ardour resource: " + relative)
            for pattern in ("lib/backends/*coreaudio*.dylib", "lib/backends/*dummy*.dylib",
                            "lib/LV2/a-comp.lv2/*.so", "lib/LV2/a-eq.lv2/*.so"):
                if not list(self.contents.glob(pattern)):
                    # macOS-built LV2 binaries may use .dylib rather than .so.
                    if not list(self.contents.glob(pattern.replace("*.so", "*.dylib"))):
                        errors.append("Missing required Ardour component: " + pattern)
        return {"bundle": str(self.path), "mach_o_images": len(images), "architecture": "arm64",
                "declared_minimum_macos": declared_minimum,
                "binary_minimum_macos": '.'.join(map(str, actual_minimum)),
                "copied_dependencies": self.copied, "relocated_images": self.changes,
                "errors": errors, "passed": not errors, "gui_tested": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--repair", action="store_true")
    parser.add_argument("--dependency-root", action="append", default=[])
    parser.add_argument("--source-build", type=Path)
    parser.add_argument("--require-ardour", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    bundle = Bundle(args.bundle, args.dependency_root if args.repair else (), args.source_build if args.repair else None)
    if args.repair:
        bundle.repair()
        # Check without the build machine's search paths after relocation.
        bundle.roots = []
        bundle.build = None
    result = bundle.verify(args.require_ardour)
    payload = json.dumps(result, indent=2) + "\n"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(payload)
    print(payload)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
