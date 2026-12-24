"""KM Ardour's local Cakewalk Next audio session importer (Python 3.9+).

Run with -I -B. One UTF-8 status line, followed by the state path on
success and plain dialog text. Never load plug-ins or execute project code.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zipfile

# Isolated mode drops the script directory. Only add the bundled modules.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from cxf_to_ardour import native_fades, wave_info, write_session
from inspect_cnp import Reader, compare_cxf
from plugin_bridge import build_processors
from plugin_state import extract_cxf, MAX_STATE_BYTES


class NeedCNP(Exception):
    pass


class NeedMedia(Exception):
    pass


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                    encoding="utf-8")


def normalized(name):
    return unicodedata.normalize("NFC", name).casefold()


def companion(cxf):
    matches = [path for path in cxf.parent.iterdir()
               if path.suffix.lower() == ".cnp" and normalized(path.stem) == normalized(cxf.stem)
               and path.is_file() and not path.is_symlink()]
    if len(matches) > 1:
        raise NeedCNP("More than one matching Cakewalk Next project was found.")
    if not matches:
        raise NeedCNP(f"Couldn’t find {cxf.stem}.cnp beside the CXF export.")
    return matches[0]


def read_cxf(archive):
    entries = archive.infolist()
    if len(entries) > 100000 or sum(e.file_size for e in entries) > 5 * 1024**3:
        raise ValueError("This importer supports up to 5 GiB of uncompressed CXF data.")
    members = {}
    for entry in entries:
        path = PurePosixPath(entry.filename)
        if (path.is_absolute() or ".." in path.parts or "\\" in entry.filename or
                stat.S_ISLNK(entry.external_attr >> 16)):
            raise ValueError("Unsafe path or link in CXF archive.")
        if entry.is_dir() or any(p.startswith(".") or p == "__MACOSX" for p in path.parts):
            continue
        if path in members:
            raise ValueError("Duplicate entry in CXF archive.")
        members[path] = entry

    manifests = [p for p in members if p.suffix.lower() == ".cxf"]
    if len(manifests) != 1 or members[manifests[0]].file_size > MAX_STATE_BYTES:
        raise ValueError("Expected one CXF project document of at most 128 MiB.")
    manifest = manifests[0]
    document = json.loads(archive.read(members[manifest]))
    meta = document.get("meta", {})
    if meta.get("type") != "cxf" or meta.get("version") != "1.0":
        raise ValueError("Only Cakewalk Next CXF version 1.0 is supported.")
    routes = document["tracks"] + document["auxChannels"]
    if len({r["id"] for r in routes}) != len(routes):
        raise ValueError("Duplicate track or bus ID.")
    if document["mainBusId"] not in {r["id"] for r in document["auxChannels"]}:
        raise ValueError("This CXF has no identifiable master bus.")
    if (any(t.get("type") == "Instrument" and t.get("regions") for t in document["tracks"])
            or any(s.get("isMidi") for s in document["samples"])):
        raise ValueError("Render MIDI and instrument clips to audio in Cakewalk Next before exporting.")
    if not document["samples"]:
        raise ValueError("The CXF contains no audio samples.")
    if not 0 < float(document["metronome"]["bpm"]) < 10000:
        raise ValueError("Invalid CXF tempo.")
    signature = document["metronome"]["signature"]
    if not all(0 < int(signature[key]) <= 256 for key in ("notesCount", "noteValue")):
        raise ValueError("Invalid time signature.")
    return document, members, manifest.parent / "Assets" / "Audio"


def collect_media(document, archive, members, embedded, audio, media):
    """Write only referenced regular audio files to the private work folder."""
    media.mkdir()
    missing = []
    files = {}
    for sample in document["samples"]:
        name = sample["file"]
        if (not name or name.startswith(".") or
                re.search(r'[\\/:\x00-\x1f\x7f]', name) or Path(name).name != name):
            raise ValueError("Unsafe audio filename in CXF.")
        key = normalized(name)
        if key in files:
            if files[key] != name:
                raise ValueError(f"Ambiguous audio filenames: {name} and {files[key]}")
            continue
        files[key] = name
        entry = members.get(embedded / name)
        if entry is not None:
            with archive.open(entry) as src, (media / name).open("xb") as dest:
                shutil.copyfileobj(src, dest, 1024 * 1024)
        elif audio and not (audio / name).is_symlink() and (audio / name).is_file():
            # Never follow a link in a user-selected folder or search other directories.
            with (audio / name).open("rb") as src, (media / name).open("xb") as dest:
                shutil.copyfileobj(src, dest, 1024 * 1024)
        else:
            missing.append(name)
    if missing:
        detail = "\n".join(missing[:5])
        if len(missing) > 5:
            detail += f"\n… and {len(missing) - 5} more"
        raise NeedMedia(f"Choose the folder containing these missing audio files:\n{detail}")


def load_fades(cnp, document, rate):
    try:
        if cnp.suffix.lower() != ".cnp" or not cnp.is_file():
            raise ValueError("Choose an existing Cakewalk Next .cnp project.")
        if cnp.stat().st_size > 512 * 1024**2:
            raise ValueError("This CNP exceeds the 512 MiB import limit.")
        native = Reader(cnp).parse()
        checked = compare_cxf(native, document)
        if native["metadata"]["sample_rate"] != rate:
            raise ValueError("The project and exported audio sample rates differ.")
        if checked["fade_errors"]:
            raise ValueError("The project and export differ. " + " ".join(checked["fade_errors"][:2]))
        native["cxf_validation"] = checked
        return native, native_fades(document, native, rate)
    except (ValueError, IndexError, KeyError, TypeError, OverflowError, StopIteration, OSError) as err:
        raise NeedCNP(f"Couldn’t use {cnp.name}. {err}") from err


def convert(args):
    source = args.cxf
    if source.suffix.lower() != ".cxf" or not source.is_file():
        raise ValueError("Choose a Cakewalk Next .cxf export.")
    parent = args.destination.resolve(strict=True)
    if not parent.is_dir() or "\n" in str(parent) or "\r" in str(parent):
        raise ValueError("Choose a destination folder without line breaks in its path.")
    base = re.sub(r'[\\/:;\x00-\x1f\x7f]', "_", source.stem).strip(" .") or "Cakewalk"
    while len(base.encode("utf-8")) > 200:
        base = base[:-1]
    name = base
    number = 1
    while os.path.lexists(parent / name):
        number += 1
        name = f"{base} ({number})"
    target = parent / name
    with zipfile.ZipFile(source) as archive:
        doc, members, embedded = read_cxf(archive)
        cnp = None if args.no_fades else (args.cnp or companion(source))
        with tempfile.TemporaryDirectory(prefix=".km-cxf-", dir=parent) as work:
            work = Path(work)
            media, session, plugins = work / "media", work / "session", work / "plugins"
            collect_media(doc, archive, members, embedded, args.audio, media)
            native = fades = None
            if cnp:
                rate = wave_info(media / doc["samples"][0]["file"])["sample_rate"]
                native, fades = load_fades(cnp, doc, rate)
            extract_cxf(archive, doc, plugins)
            specs, effects = build_processors(plugins)
            report = write_session(doc, media, session, name, fades, plugin_processors=specs)
            plugins.rename(session / "Recovered_Plugins")
            if native:
                dump(session / "native_project.json", native)
                differences = native["cxf_validation"]["mixer_differences"]
                if differences:
                    report["mixer_differences"] = differences
                    report["warnings"].append(
                        "Clip positions and media matched. Mixer or plug-in settings differ. "
                        "The exported CXF controls the mix. Only fade lengths come from the CNP."
                    )
            report["input_files"] = {"cxf": source.name, "cnp": cnp.name if cnp else None}
            report["plugin_states"] = effects
            report["native_fade_lengths_used"] = native is not None
            dump(session / "import_report.json", report)
            state = name + ".ardour"
            ET.parse(session / state)  # Fail before publishing if any XML characters were invalid.
            summary = summarize(report)
            # Claim the final name exclusively. POSIX can atomically replace an
            # empty directory with another directory on this same filesystem.
            target.mkdir(mode=0o700)
            try:
                session.replace(target)
            except OSError:
                target.rmdir()  # Only our own empty reservation can be removed.
                raise
    return target / state, summary


def summarize(report):
    empty = len(report["empty_instrument_placeholders"])
    wrapped = [e for e in report["plugin_states"] if e["status"] == "state_wrapped_for_ardour"]
    inactive = [e for e in report["plugin_states"] if e["status"] != "state_wrapped_for_ardour"]
    lines = [f'Audio tracks: {len(report["tracks"]) - empty}    Clips: {len(report["clips"])}'
             f'    Buses: {len(report["buses"])}',
             "CNP fade lengths applied with linear curves." if report["native_fade_lengths_used"]
             else "Imported without clip fades."]
    if report.get("renamed_routes"):
        lines.append(f'Unique port names assigned to {len(report["renamed_routes"])} tracks or buses.')
    if report.get("mixer_differences"):
        lines.append("Mixer settings differ. Used the CXF mix and CNP fade lengths.")
    if wrapped:
        lines.append(f"Embedded plug-in states: {len(wrapped)}. Check installed plug-ins and playback.")
    if inactive:
        names = ", ".join(dict.fromkeys(str(e["name"]) for e in inactive))
        lines.append(f"Effects left out of the mixer: {len(inactive)} ({names[:160]}). Check return buses before playback.")
    if empty:
        lines.append(f"Empty instrument tracks retained without instruments: {empty}.")
    lines.append("See import_report.json in the new session folder for details.")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cxf", type=Path)
    parser.add_argument("destination", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cnp", type=Path)
    mode.add_argument("--no-fades", action="store_true")
    parser.add_argument("--audio", type=Path)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        session, detail = convert(args)
    except NeedCNP as err:
        print("CNP", str(err)[:650], "Choose the matching .cnp file to preserve clip fades, "
              "or continue without those fades.", sep="\n")
        return 2
    except NeedMedia as err:
        print("MEDIA", str(err)[:800], sep="\n")
        return 3
    except Exception as err:
        reason = str(err)
        if isinstance(err, KeyError):
            reason = f"Missing project field or reference: {err}."
        elif isinstance(err, zipfile.BadZipFile):
            reason = "The CXF archive is invalid or damaged. Export the project again in Cakewalk Next."
        print("ERROR", (reason or "Unable to import this CXF.")[:800], sep="\n")
        return 1
    print("OK", session, detail, sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
