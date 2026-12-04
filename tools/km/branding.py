#!/usr/bin/env python3
"""Prepare KM resources and finish an upstream macOS application bundle.

Only the Python standard library is needed by the build. Artwork exports live
beside their editable SVG sources; Ardour's themes are copied, not modified.
"""

import argparse
import json
import plistlib
import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ASSETS = Path(__file__).resolve().parent / "assets"
NAME = "KM Ardour"
BUNDLE_ID = "com.km999metz.kmardour"


def copy_resources(resources, themes):
    resources.mkdir(parents=True, exist_ok=True)
    themes.mkdir(parents=True, exist_ok=True)
    for source in sorted(ASSETS.glob("*.png")):
        shutil.copy2(source, resources / (NAME + "-" + source.name))
    for source in sorted((ROOT / "gtk2_ardour/themes").glob("*-ardour.colors")):
        destination = source.name.removesuffix("-ardour.colors") + "-km ardour.colors"
        shutil.copy2(source, themes / destination)
    if not (resources / (NAME + "-splash.png")).is_file():
        raise RuntimeError("Branded splash artwork is missing")
    if not (themes / "dark-km ardour.colors").is_file():
        raise RuntimeError("Default KM colour theme is missing")


def prepare_source():
    copy_resources(ROOT / "gtk2_ardour/resources", ROOT / "gtk2_ardour/themes")


def finish_bundle(source, destination, revision, build_number):
    source, destination = source.resolve(), destination.resolve()
    if source == destination or destination.exists():
        raise RuntimeError("Use a new output path; existing bundles are not overwritten")
    contents = source / "Contents"
    with (contents / "Info.plist").open("rb") as stream:
        info = plistlib.load(stream)
    executable = contents / "MacOS" / info["CFBundleExecutable"]
    if not executable.is_file():
        raise RuntimeError("The source bundle has no executable")

    shutil.copytree(source, destination, symlinks=True)
    contents = destination / "Contents"
    (contents / "MacOS" / info["CFBundleExecutable"]).rename(contents / "MacOS/KMArdour")
    info.update({
        "CFBundleName": NAME,
        "CFBundleDisplayName": NAME + " 9.10." + str(build_number),
        "CFBundleExecutable": "KMArdour",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleShortVersionString": "9.10." + str(build_number),
        "CFBundleVersion": "9.10." + str(build_number),
        "CFBundleGetInfoString": NAME + " based on Ardour 9.10; " + revision,
    })
    info.pop("CFBundleShortVersions", None)  # Upstream's nonstandard legacy key.
    with (contents / "Info.plist").open("wb") as stream:
        plistlib.dump(info, stream, sort_keys=False)
    resources = contents / "Resources"
    copy_resources(resources / "resources", resources / "themes")
    shutil.copy2(ASSETS / "appIcon.icns", resources / "appIcon.icns")
    # A localized name takes precedence over the main plist.
    for path in resources.rglob("InfoPlist.strings"):
        path.write_text('CFBundleName = "KM Ardour";\nCFBundleDisplayName = "KM Ardour 9.10.' + str(build_number) + '";\n', encoding="utf-8")
    metadata = {
        "name": NAME,
        "upstream": "9.10",
        "upstream_commit": "820eaaa7f53daab5c4e48831018dc4bbd6ff625c",
        "source_revision": revision,
        "build_number": build_number,
        "config_directory": "~/Library/Preferences/KM Ardour9",
        "source_url": "https://github.com/km999metz/KM-Ardour",
    }
    (resources / "km-build.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    shutil.copy2(ROOT / "COPYING", resources / "COPYING")
    print(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare")
    finish = commands.add_parser("finish")
    finish.add_argument("source", type=Path)
    finish.add_argument("destination", type=Path)
    finish.add_argument("--revision", required=True)
    finish.add_argument("--build-number", type=int, default=0)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare_source()
    else:
        if args.build_number < 0:
            parser.error("build-number must be nonnegative")
        finish_bundle(args.source, args.destination, args.revision, args.build_number)


if __name__ == "__main__":
    main()
