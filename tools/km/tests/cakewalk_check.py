"""Exercise the bundled CXF importer without user files or plug-ins.

With --fixture the only stdout line is the new state path for a native
smoke test. The track plays for half a second after 0.25 s of silence.
"""
import argparse
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import uuid
import wave
import xml.etree.ElementTree as ET
import zipfile


ROOT = Path(__file__).resolve().parents[3]
AUDIO = "Source.wav"
ID = [str(uuid.UUID(int=n)) for n in range(12)]


def sound(channels=2):
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((channels, 2, 48000, 48000, "NONE", ""))
        stream.writeframes(b"".join(struct.pack("<h", round(8192 * math.sin(math.tau * f * i / 48000)))
                                    for i in range(48000) for f in (440, 660)[:channels]))
    return output.getvalue()


def document():
    common = {"volume": 1, "pan": 0, "isMuted": False, "isSolo": False}
    clip = {"file": AUDIO, "name": "Verse", "sampleId": ID[4],
            "startPosition": .25, "endPosition": .75, "sampleOffset": .125}
    return {"meta": {"type": "cxf", "version": "1.0"},
            "mainBusId": ID[1],
            "metronome": {"bpm": 120, "signature": {"notesCount": 4, "noteValue": 4}},
            "auxChannels": [{**common, "id": ID[1], "order": 1, "name": "Master",
                             "type": "Aux", "idOutput": ID[0]}],
            "tracks": [{**common, "id": ID[2], "order": 2, "name": "Voice",
                        "type": "Audio", "idOutput": ID[1], "regions": [clip]}],
            "samples": [{"id": ID[4], "file": AUDIO}]}


def native_project(start=.25):
    """One matching binary Next 1.1 track, clip and bus, with two different fades."""
    def text(value):
        data = value.encode() + bytes(1)
        return struct.pack("<I", len(data)) + data

    def chunk(tag, payload, version=0):
        return struct.pack("<Q4sH", len(payload) + 14, tag[::-1].encode(), version) + payload

    def time(seconds):
        return chunk("time", struct.pack("<Bd", 2, seconds))

    def route(track, name, output):
        gain = text(ID[track + 5])
        header = text(ID[track]) + text(ID[0]) + text("ff000000") + text(name) + bytes(32) + gain
        routing = chunk("rout", chunk("rout", bytes(4) + text(ID[output])), 1)
        controls = b"".join(struct.pack("<5I", 0, i, 0, 0, 0) + gain + chunk("prmb", bytes(12))
                            for i in (0, 1, 2, 3, 4, 6))
        pin = bytes(4) + routing + struct.pack("<BI", 0, 6) + controls + chunk("autc", b"")
        mixer = chunk("proc", text(ID[track + 8]) + text(name)) + chunk("opin", chunk("ppin", pin))
        return chunk("trck", chunk("trck", header), 1) + chunk("mixs", mixer)

    attrs = chunk("prat", chunk("prat", b"") + chunk("prat", struct.pack("<I", 48000), 1), 1)
    bus = chunk("tkbs", route(1, "Master", 0))
    voice = route(2, "Voice", 1)
    timing = time(.125) + time(.5) + time(start) + time(.75)
    region = chunk("regn", timing + bytes(1) + time(.01) + bytes(1) + time(.02) + time(0))
    header = text(ID[3]) + bytes(4) + text(AUDIO) + text("Verse") + time(start) + time(.75)
    clip = chunk("clip", header + struct.pack("<BBI", 0, 0, 1) + region)
    track = chunk("autk", voice + chunk("aclp", chunk("clip", clip, 1) + bytes(8)))
    bus_pos, track_pos = len(attrs), len(attrs + bus)
    toc = [("prat", 0), ("tkbs", bus_pos), ("trck", bus_pos + 14),
           ("autk", track_pos), ("trck", track_pos + 14), ("aclp", track_pos + 14 + len(voice))]
    return (attrs + bus + track + b"1cot" + struct.pack("<HI", 0, len(toc))
            + b"".join(struct.pack("<4sIQ", tag[::-1].encode(), i, pos)
                       for i, (tag, pos) in enumerate(toc)))


def export(path, doc, audio=None, unsafe=False):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Song/Song.cxf", json.dumps(doc))
        if audio is not None:
            archive.writestr("Song/Assets/Audio/" + AUDIO, audio)
        if unsafe:
            archive.writestr("../traversal", b"unsafe")


def run(engine, source, parent, *args, status="OK"):
    result = subprocess.run([sys.executable, "-I", "-B", "-S", "-X", "utf8", str(engine / "import_session.py"),
                             str(source), str(parent), *map(str, args)], capture_output=True,
                            encoding="utf-8", timeout=30)
    lines = result.stdout.splitlines()
    if result.returncode != {"OK": 0, "ERROR": 1, "CNP": 2, "MEDIA": 3}[status] or lines[:1] != [status]:
        raise RuntimeError(f"Expected {status}, got {result.returncode}: {result.stdout} {result.stderr}")
    if status == "OK":
        state = Path(lines[1])
        assert state.is_absolute() and state.parent.parent == parent.resolve() and state.is_file()
        return state
    assert len(lines) > 1
    return lines[1:]


def check(engine, work, fixture=False):
    audio = sound()
    source = work / "Song.cxf"
    export(source, document(), audio)
    state = run(engine, source, work, "--no-fades")
    xml = ET.parse(state)
    assert xml.getroot().get("sample-rate") == "48000"
    assert len(xml.findall("./Routes/Route")) == 2
    clip = xml.find("./Playlists/Playlist/Region")
    assert clip.get("start") == "a35280000" and clip.get("length") == "a141120000@a70560000"
    assert (state.parent / "interchange" / state.stem / "audiofiles" / AUDIO).read_bytes() == audio
    if fixture:
        print(state)
        return
    first = state.read_bytes()
    archive_bytes = source.read_bytes()
    run(engine, source, work, status="CNP")
    cnp = work / "sOnG.CNP"
    cnp.write_bytes(native_project())
    paired = run(engine, source, work)
    assert paired != state and state.read_bytes() == first
    assert cnp.read_bytes() == native_project() and source.read_bytes() == archive_bytes
    clip = ET.parse(paired).find("./Playlists/Playlist/Region")
    assert clip.get("fade-in-active") == clip.get("fade-out-active") == "1"
    assert "a2822400 1" in clip.findtext("FadeIn/AutomationList/events")
    assert "a5644800 0" in clip.findtext("FadeOut/AutomationList/events")
    moved = work / "Another project.cnp"
    cnp.rename(moved)
    run(engine, source, work, "--cnp", moved)
    moved.write_bytes(native_project(.275))
    run(engine, source, work, "--cnp", moved, status="CNP")
    moved.write_bytes(b"malformed")
    run(engine, source, work, "--cnp", moved, status="CNP")

    # A missing embedded sound requests an explicit folder and leaves no session.
    export(source, document())
    before = set(work.iterdir())
    assert AUDIO in run(engine, source, work, "--no-fades", status="MEDIA")
    assert set(work.iterdir()) == before
    media = work / "Audio"
    media.mkdir()
    (media / AUDIO).symlink_to(source)
    run(engine, source, work, "--no-fades", "--audio", media, status="MEDIA")
    (media / AUDIO).unlink()
    (media / AUDIO).write_bytes(audio)
    recovered = run(engine, source, work, "--no-fades", "--audio", media)
    assert (recovered.parent / "interchange" / recovered.stem / "audiofiles" / AUDIO).read_bytes() == audio

    # Unsupported effects remain archived without artificial processors.
    doc = document()
    doc["tracks"][0]["effects"] = [{"name": "Built-in", "format": "BandLab", "uniqueId": 9},
                                   {"name": "Missing", "format": "VST3", "uniqueId": 12}]
    export(source, doc, sound(1))
    result = run(engine, source, work, "--no-fades")
    tree = ET.parse(result)
    assert len(tree.findall("./Sources/Source")) == 1
    placeholders = tree.findall("./Routes/Route/Processor[@type='lv2']")
    assert not placeholders
    report = json.loads((result.parent / "import_report.json").read_text())
    assert len(report["plugin_states"]) == 2
    assert all(effect["status"] != "state_wrapped_for_ardour" for effect in report["plugin_states"])

    # Duplicate track names must generate distinct port names and connect each
    # route to the correct destination, even when the visible names coincide.
    import copy
    doc = document()
    other = copy.deepcopy(doc["tracks"][0])
    other["id"] = ID[6]
    other["order"] = 3
    doc["tracks"].append(other)
    export(source, doc, audio)
    duplicate = run(engine, source, work, "--no-fades")
    xml = ET.parse(duplicate)
    routes = xml.findall("./Routes/Route")
    names = [r.get("name") for r in routes]
    assert len(names) == len(set(names)) == 3
    ports = [p.get("name") for p in xml.findall("./Routes/Route/IO/Port")]
    assert len(ports) == len(set(ports))
    report = json.loads((duplicate.parent / "import_report.json").read_text())
    assert len(report["renamed_routes"]) == 1

    # A mixer edit does not invalidate matching audio placement or CNP fades.
    doc = document()
    doc["tracks"][0]["isMuted"] = True
    export(source, doc, audio)
    moved.write_bytes(native_project())
    edited_mix = run(engine, source, work, "--cnp", moved)
    report = json.loads((edited_mix.parent / "import_report.json").read_text())
    assert report["native_fade_lengths_used"] and report["mixer_differences"]
    clip = ET.parse(edited_mix).find("./Playlists/Playlist/Region")
    assert clip.get("fade-in-active") == clip.get("fade-out-active") == "1"
    moved.write_bytes(native_project(.275))
    run(engine, source, work, "--cnp", moved, status="CNP")

    before = set(work.iterdir())
    export(source, document(), audio, unsafe=True)
    run(engine, source, work, "--no-fades", status="ERROR")
    doc = document()
    doc["samples"][0]["file"] = "../Source.wav"
    export(source, doc)
    run(engine, source, work, "--no-fades", "--audio", media, status="ERROR")
    for field, value in (("playbackRate", 2), ("loopLength", 1), ("endPosition", 42)):
        doc = document()
        doc["tracks"][0]["regions"][0][field] = value
        export(source, doc, audio)
        run(engine, source, work, "--no-fades", status="ERROR")
    doc = document()
    doc["tracks"][0]["type"] = "Instrument"
    export(source, doc, audio)
    run(engine, source, work, "--no-fades", status="ERROR")
    export(source, document(), audio[:-10])
    run(engine, source, work, "--no-fades", status="ERROR")
    source.write_bytes(b"not a CXF")
    run(engine, source, work, status="ERROR")
    assert set(work.iterdir()) == before
    assert state.read_bytes() == first


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, default=ROOT / "share" / "km-cakewalk")
    parser.add_argument("--fixture", type=Path)
    args = parser.parse_args()
    if args.fixture:
        args.fixture.mkdir(exist_ok=True, parents=True)
        if any(args.fixture.iterdir()):
            raise RuntimeError("Choose an empty fixture folder")
        check(args.engine, args.fixture, True)
    else:
        with tempfile.TemporaryDirectory(prefix="KM Āudio ") as temp:
            check(args.engine, Path(temp))
        print("Cakewalk import checks passed.")


if __name__ == "__main__":
    main()
