"""Write an editable Ardour session from a decoded Cakewalk Next CXF document.

Python 3.9+, standard library only. Audio remains byte-for-byte unchanged.
The importer rejects unsupported audio transformations. See tools/km/README.md
for the supported subset.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import unicodedata
import xml.etree.ElementTree as ET

SUPERCLOCK = 282240000
FORMAT_VERSION = "7003"


def route_names(routes, master_id):
    """Assign one port-safe name per route ID before making any connections."""
    def label(route):
        value = unicodedata.normalize("NFC", route.get("name") or "")
        value = re.sub(r'[/\\:\x00-\x1f\x7f]', "_", value).strip(" .")
        # Leave room for the engine prefix, audio port suffix and a disambiguator.
        return value.encode("utf-8")[:64].decode("utf-8", "ignore").rstrip(" .") or "Audio"

    bases = {r["id"]: label(r) for r in routes}
    if len(bases) != len(routes):
        raise ValueError("Duplicate track or bus ID in Cakewalk project")
    reserved = {base.casefold() for base in bases.values()}
    used = {"click", "auditioner", "monitor"}
    result, counters = {}, {}
    # Keep the master name if a track is also called Master. Never take an
    # existing numbered name from a different track when adding a suffix.
    for r in sorted(routes, key=lambda x: x["id"] != master_id):
        base = candidate = bases[r["id"]]
        key = base.casefold()
        if key in used:
            n = counters.get(key, 1)
            while True:
                n += 1
                candidate = f"{base} ({n})"
                if candidate.casefold() not in used and candidate.casefold() not in reserved:
                    break
            counters[key] = n
        result[r["id"]] = candidate
        used.add(candidate.casefold())
    return result


def number(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("Non-finite value in project")
    return format(value, ".17g")


def flag(value):
    return "1" if value else "0"


def child(parent, tag, **attrs):
    return ET.SubElement(parent, tag, {k.replace("_", "-"): str(v) for k, v in attrs.items()})


def wave_info(path):
    """Read PCM/IEEE-float RIFF metadata without decoding or changing samples."""
    with open(path, "rb") as f:
        head = f.read(12)
        if len(head) != 12 or head[:4] != b"RIFF" or head[8:] != b"WAVE":
            raise ValueError(f"Only RIFF WAVE is supported: {path}")
        f.seek(0, 2)
        file_size = f.tell()
        f.seek(12)
        fmt = data_size = None
        while True:
            h = f.read(8)
            if not h:
                break
            if len(h) != 8:
                raise ValueError(f"Truncated WAVE chunk: {path}")
            ident, size = struct.unpack("<4sI", h)
            if f.tell() + size > file_size:
                raise ValueError(f"Truncated WAVE data: {path.name}")
            if ident == b"fmt ":
                if size < 16 or size > 65536:
                    raise ValueError(f"Invalid WAVE format header: {path.name}")
                body = f.read(size)
                fmt = struct.unpack("<HHIIHH", body[:16])
                if fmt[0] == 65534 and len(body) >= 26:
                    fmt = (struct.unpack("<H", body[24:26])[0],) + fmt[1:]
            elif ident == b"data":
                data_size = size
                f.seek(size, 1)
            else:
                f.seek(size, 1)
            if size & 1:
                f.seek(1, 1)
        if fmt is None or data_size is None or fmt[0] not in (1, 3):
            raise ValueError(f"Unsupported WAVE format: {path}")
        codec, channels, sample_rate, _, block_align, bits = fmt
        if not 8000 <= sample_rate <= 768000 or not channels or bits not in (8, 16, 24, 32, 64):
            raise ValueError(f"Unsupported WAVE settings: {path.name}")
        if block_align != channels * (bits // 8) or data_size % block_align:
            raise ValueError(f"Invalid WAVE block alignment: {path}")
        return dict(channels=channels, sample_rate=sample_rate,
                    frames=data_size // block_align, bits=bits,
                    encoding="PCM" if codec == 1 else "IEEE_FLOAT")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


class Writer:
    def __init__(self, document, media_dir, out_dir, name=None, fade_overrides=None,
                 template=None, plugin_processors=None):
        self.doc = document
        self.media_dir = Path(media_dir)
        self.out = Path(out_dir)
        self.name = name or self.out.name
        if not self.name or any(c in self.name for c in "/\\\x00"):
            raise ValueError("Session name must be a single safe filename")
        self.counter = 1000
        self.fade_overrides = fade_overrides or {}
        self.plugin_processors = plugin_processors or {}
        self.root = ET.parse(template or Path(__file__).with_name("ardour_template.xml")).getroot()
        routes = self.root.find("Routes")
        self.templates = {
            "master": copy.deepcopy(routes[0]),
            "track": copy.deepcopy(routes[1]),
            "bus": copy.deepcopy(routes[2]),
            "send": copy.deepcopy(routes[1].find("Processor[@type='intsend']")),
        }
        self.routes = sorted(document["auxChannels"] + document["tracks"],
                             key=lambda x: x["order"])
        self.route_names = route_names(self.routes, document["mainBusId"])
        self.route_ids = {r["id"]: self.next_id() for r in self.routes}
        self.track_ids = {r["id"] for r in document["tracks"]}
        self.playlist_ids = {r["id"]: self.next_id() for r in document["tracks"]}
        self.empty_instrument_ids = set()
        for track in document["tracks"]:
            track_type = track.get("type")
            if track_type == "Instrument":
                if track.get("regions"):
                    raise ValueError(
                        f"Instrument/MIDI regions are not supported: {track['name']}. "
                        "Render the instrument to audio in Next before conversion."
                    )
                self.empty_instrument_ids.add(track["id"])
            elif track_type != "Audio":
                raise ValueError(f"Unsupported track type {track_type!r}: {track['name']}")
        self.samples = {}
        for s in document["samples"]:
            if s.get("isMidi"):
                raise ValueError("MIDI import is not implemented")
            previous = self.samples.setdefault(s["id"], s)
            if previous["file"] != s["file"]:
                raise ValueError(f"Conflicting sample ID: {s['id']}")
        self.audio_info = {}
        self.source_ids = {}
        self.report = dict(format_version=FORMAT_VERSION, session_name=self.name,
                           tracks=[], buses=[], sources=[], clips=[], sends=[],
                           automation=[], warnings=[], effects=[],
                           empty_instrument_placeholders=[])
        self.report["renamed_routes"] = [
            dict(next_id=r["id"], original=r["name"], name=self.route_names[r["id"]])
            for r in self.routes if r["name"] != self.route_names[r["id"]]
        ]
        for track in document["tracks"]:
            if track["id"] in self.empty_instrument_ids:
                self.report["empty_instrument_placeholders"].append({
                    "track": self.route_names[track["id"]], "next_id": track["id"],
                    "soundbank": track.get("soundbank"),
                    "represented_as": "empty_audio_track", "instrument_restored": False,
                })
                self.report["warnings"].append(
                    f"Empty instrument track '{track['name']}' is retained as an empty audio "
                    "placeholder with its name, routing, mute and soundbank metadata. "
                    "Its instrument is not restored or playable."
                )
        rates = set()
        for sid, sample in self.samples.items():
            filename = sample["file"]
            if Path(filename).name != filename or "\\" in filename:
                raise ValueError(f"Unsafe audio filename: {filename}")
            info = wave_info(self.media_dir / filename)
            if info["channels"] not in (1, 2):
                raise ValueError(f"Please use mono or stereo WAVE audio: {filename}")
            self.audio_info[sid] = info
            self.source_ids[sid] = [self.next_id() for _ in range(info["channels"])]
            rates.add(info["sample_rate"])
        if len(rates) != 1:
            raise ValueError("Mixed source sample rates require resampling, which is not implemented")
        self.rate = next(iter(rates))
        if SUPERCLOCK % self.rate:
            raise ValueError("Sample rate does not map to integral Ardour superclock ticks")
        self.ticks_per_sample = SUPERCLOCK // self.rate
        self.report["sample_rate"] = self.rate

    def next_id(self):
        self.counter += 1
        return str(self.counter)

    def frames(self, seconds):
        f = float(seconds) * self.rate
        rounded = round(f)
        if abs(f - rounded) > 0.001:
            self.report["warnings"].append(f"Time {seconds} s rounded to sample {rounded}")
        return rounded

    def pos(self, samples):
        return "a" + str(samples * self.ticks_per_sample)

    def count(self, samples, position):
        return self.pos(samples) + "@" + self.pos(position)

    def clone(self, obj):
        n = copy.deepcopy(obj)
        for e in n.iter():
            if "id" in e.attrib:
                e.set("id", self.next_id())
        return n

    def automation(self, parent, param, points, label, mode="Play", interpolation="Linear"):
        auto = parent.find("Automation")
        if auto is None:
            auto = child(parent, "Automation")
        alist = auto.find(f"AutomationList[@automation-id='{param}']")
        if alist is None:
            alist = child(auto, "AutomationList", automation_id=param, id=self.next_id())
        alist.set("time-domain", "AudioTime")
        alist.set("interpolation-style", interpolation)
        alist.set("state", mode if points else "Off")
        for e in list(alist):
            alist.remove(e)
        if points:
            points = sorted(points, key=lambda x: x["position"])
            events = [(self.frames(x["position"]), x["value"]) for x in points]
            child(alist, "events").text = "\n" + "\n".join(
                f"{self.pos(t)} {number(v)}" for t, v in events) + "\n"
            self.report["automation"].append(dict(label=label, parameter=param,
                                                  points=len(events), interpolation=interpolation))

    def configure_pan(self, route, value=0):
        pannable = route.find("Pannable")
        pannable.find("Controllable[@name='pan-azimuth']").set("value", number((float(value)+1)/2))
        for automation in pannable.findall("Automation/AutomationList"):
            automation.set("time-domain", "AudioTime")
        for shell in route.findall("Processor[@type='main-outs']/PannerShell"):
            shell.clear()
            shell.attrib.update({"bypassed": "0", "user-panner": "http://ardour.org/plugin/panner_balance",
                                 "linked-to-route": "1"})
            child(shell, "Panner", uri="http://ardour.org/plugin/panner_balance", type="Stereo Balance")

    def write_region(self, parent, sample_id, name, start, duration, position,
                     whole=False, layer=0, clip_key=None):
        sources = self.source_ids[sample_id]
        n = child(parent, "Region", id=self.next_id(), name=name, type="audio",
                  start=self.pos(start), length=self.count(duration, position),
                  ancestral_start=self.pos(start), ancestral_length=self.count(duration, position),
                  sync_mark=self.pos(0), left_of_split="0", right_of_split="0",
                  muted="0", opaque="1", locked="0", video_locked="0",
                  whole_file=flag(whole), external="0",
                  sync_marked="0", stretch="1", shift="1", first_edit="nothing",
                  layering_index=layer, layer=layer, channels=len(sources),
                  scale_amplitude="1", envelope_active="0",
                  fade_in_active="0", fade_out_active="0", fade_before_fx="0")
        for i, sid in enumerate(sources):
            n.set(f"source-{i}", sid)
            n.set(f"master-source-{i}", sid)
        child(n, "Envelope", default="yes")
        fade = self.fade_overrides.get(clip_key, {}) if clip_key else {}
        for side, tag, param in [("in", "FadeIn", "fadein"), ("out", "FadeOut", "fadeout")]:
            data = fade.get(side)
            if not data or not data.get("frames", 0):
                child(n, tag, default="yes", active="0")
                continue
            length = int(data["frames"])
            if not 0 < length <= duration:
                raise ValueError(f"Invalid {side} fade for {clip_key}: {length}")
            # Explicit sampled curves can preserve a recovered native fade law.
            # Without points, only a verified linear fade may be synthesized.
            if "points" in data:
                pts = data["points"]
            elif data.get("curve") == "linear":
                pts = [[0, 0 if side == "in" else 1], [length, 1 if side == "in" else 0]]
            else:
                raise ValueError(f"Unverified fade curve for {clip_key}/{side}")
            f = child(n, tag, active="1")
            a = child(f, "AutomationList", automation_id=param, id=self.next_id(),
                      interpolation_style="Linear", time_domain="AudioTime", state="Off")
            child(a, "events").text = "\n" + "\n".join(
                f"{self.pos(int(t))} {number(v)}" for t, v in pts) + "\n"
            n.set(f"fade-{side}-active", "1")
        return n

    def plugin_node(self, spec, effect):
        """Create a mapped plug-in, leaving unknown slots in the recovery files only."""
        if isinstance(spec, str):
            node = ET.fromstring(spec)
            if node.tag != "Processor":
                raise ValueError("Plugin XML must have a Processor root")
            return self.clone(node)
        spec = spec or {}
        if spec.get("processor_xml"):
            return self.plugin_node(spec["processor_xml"], effect)
        ptype = spec.get("type", "lv2")
        uid = spec.get("unique_id")
        if not uid or str(uid).startswith("urn:next-import:unrestored:"):
            return None
        active = spec.get("active", not effect.get("bypass", False))
        name = spec.get("name", effect.get("name", "Imported effect"))
        node = ET.Element("Processor", {
            "id": self.next_id(), "name": name, "active": flag(active), "user-latency": "0",
            "use-user-latency": "0", "type": ptype, "unique-id": str(uid), "count": "1", "custom": "0",
        })
        for kind in ("ConfiguredInput", "ConfiguredOutput", "CustomSinks", "PresetOutput"):
            child(child(node, kind), "Channels", type="audio", count="2")
        if spec.get("plugin_state_xml"):
            node.append(ET.fromstring(spec["plugin_state_xml"]))
        elif spec.get("vst3_chunk_base64"):
            state = child(node, "vst3", last_preset_uri="", last_preset_label="",
                          parameter_changed_since_last_preset="1")
            child(state, "chunk").text = spec["vst3_chunk_base64"]
        elif ptype == "lv2":
            child(node, "lv2", name=name, uri=uid)
        else:
            child(node, ptype)
        extra = child(node, "Extra")
        original = child(extra, "NextImport", placeholder="0")
        child(original, "OriginalEffectJSON").text = json.dumps(effect, separators=(",", ":"))
        return node

    def write_route(self, r):
        is_track = r["id"] in self.track_ids
        is_master = r["id"] == self.doc["mainBusId"]
        route = self.clone(self.templates["master" if is_master else "track" if is_track else "bus"])
        route.set("id", self.route_ids[r["id"]])
        old_name = route.get("name")
        name = self.route_names[r["id"]]
        route.set("name", name)
        route.set("version", FORMAT_VERSION)
        if is_track:
            route.set("audio-playlist", self.playlist_ids[r["id"]])
        for p in list(route.findall("Processor[@type='intsend']")):
            route.remove(p)
        pi = route.find("PresentationInfo")
        pi.set("order", str(r["order"]-1))
        pi.set("color", str(int(r.get("color", "#808080").lstrip("#")+"FF", 16)))
        for control_name, val in [("mute", r.get("isMuted", False)), ("solo", r.get("isSolo", False))]:
            con = route.find(f"Controllable[@name='{control_name}']")
            con.set("value", flag(val))
            if control_name == "solo":
                con.set("self-solo", flag(val))
        route.find("MuteMaster").set("muted", flag(r.get("isMuted", False)))
        for io in route.findall("IO"):
            io.set("name", name)
            direction = io.get("direction")
            for i, port in enumerate(io.findall("Port"), 1):
                port.set("name", f"{name}/audio_{'in' if direction=='Input' else 'out'} {i}")
                for conn in list(port):
                    port.remove(conn)
                if direction == "Output":
                    target = self.route_names.get(r.get("idOutput"))
                    if target:
                        child(port, "Connection", other=f"{target}/audio_in {i}")
                    elif is_master:
                        # A generic legacy physical port name is mapped by the active backend.
                        child(port, "Connection", other=f"system:playback_{i}")
                    else:
                        raise ValueError(f"Unknown output for {name}: {r.get('idOutput')}")
                else:
                    for upstream in self.routes:
                        if upstream.get("idOutput") == r["id"]:
                            child(port, "Connection", other=f"{self.route_names[upstream['id']]}/audio_out {i}")
        for proc in route.findall("Processor"):
            for attr in ("name", "output", "input"):
                if attr in proc.attrib:
                    proc.set(attr, proc.get(attr).replace(old_name, name))
        amp = route.find("Processor[@type='amp']")
        amp.find("Controllable").set("value", number(r.get("volume", 1)))
        self.automation(amp, "gain", r.get("automation", {}).get("volume", []), f"{name}: volume")
        self.configure_pan(route, r.get("pan", 0))
        specs = self.plugin_processors.get(r["id"], [])
        if len(specs) > len(r.get("effects", [])):
            raise ValueError(f"Too many plugin states for {name}")
        omitted = []
        for i, effect in enumerate(r.get("effects", [])):
            spec = specs[i] if i < len(specs) else None
            node = self.plugin_node(spec, effect)
            if node is None:
                title = effect.get("name", "Unknown effect")
                omitted.append(f"{i+1}. {title}")
                self.report["effects"].append(dict(route=name, slot=i, effect=effect,
                    ardour_type=None, ardour_unique_id=None, state_supplied=False,
                    active=False, processing_verified=False, status="archived_only"))
                self.report["warnings"].append(
                    f"{name}, slot {i+1}: {title} could not be restored. "
                    "The original slot and available data are listed in Recovered_Plugins."
                )
                continue
            route.insert(list(route).index(amp), node)
            self.report["effects"].append(dict(route=name, slot=i, effect=effect,
                                                ardour_type=node.get("type"),
                                                ardour_unique_id=node.get("unique-id"),
                                                state_supplied=bool(spec),
                                                active=node.get("active") == "1",
                                                processing_verified=bool(isinstance(spec, dict) and spec.get("processing_verified"))))
        for i, send in enumerate(r.get("auxSends", [])):
            target_name = self.route_names[send["id"]]
            node = self.clone(self.templates["send"])
            node.set("name", target_name)
            node.set("target", self.route_ids[send["id"]])
            node.set("active", flag(not send.get("bypass", False)))
            node.set("bitslot", str(len(self.report["sends"])+1))
            node.find("Controllable[@name='gaincontrol']").set("value", number(send["sendLevel"]))
            node.find("Pannable/Controllable[@name='pan-azimuth']").set("value", number((send.get("sendPan", 0)+1)/2))
            node.find("PannerShell").set("linked-to-route", "0")
            self.automation(node, "send", send.get("automation", {}).get("sendLevel", []),
                            f"{name} → {target_name}: send level")
            meter = route.find("Processor[@type='meter']")
            route.insert(list(route).index(meter), node)
            self.report["sends"].append(dict(source=name, target=target_name,
                                             active=not send.get("bypass", False),
                                             level=send["sendLevel"], position="post-fader"))
        note = child(route, "Comment")
        note.text = "Imported from Cakewalk Next CXF."
        if r.get("type") == "AuxFolder":
            note.text += " Next folder audio routing preserved as an Ardour bus."
        if r["id"] in self.empty_instrument_ids:
            note.text += (" Empty instrument track retained as an audio placeholder. "
                          "The original soundbank metadata is retained, but the instrument "
                          "is not restored or playable.")
        if r.get("parentId"):
            note.text += " Next parent: " + self.route_names[r["parentId"]] + "."
        if omitted:
            note.text += " Effects omitted from the mixer (original slots): " + ", ".join(omitted) + ". See Recovered_Plugins."
        if r.get("effects"):
            note.text += " Check the import report for plug-in details."
        extra = child(route, "Extra")
        ni = child(extra, "NextImport", source_route_id=r["id"], source_type=r["type"])
        child(ni, "OriginalJSON").text = json.dumps(r, separators=(",", ":"), ensure_ascii=False)
        record = dict(name=name, id=self.route_ids[r["id"]], next_id=r["id"],
                      source_type=r["type"],
                      gain=r.get("volume", 1), pan=r.get("pan", 0), muted=r.get("isMuted", False),
                      output=self.route_names.get(r.get("idOutput"), "hardware"))
        if r["id"] in self.empty_instrument_ids:
            record.update(placeholder="empty_instrument", instrument_restored=False)
        self.report["tracks" if is_track else "buses"].append(record)
        self.root.find("Routes").append(route)

    def write(self):
        if self.out.exists() and any(self.out.iterdir()):
            raise FileExistsError(f"Refusing to overwrite nonempty output directory: {self.out}")
        self.out.mkdir(parents=True, exist_ok=True)
        audio_dir = self.out / "interchange" / self.name / "audiofiles"
        audio_dir.mkdir(parents=True)
        self.root.attrib.update({"version": FORMAT_VERSION, "name": self.name,
                                 "sample-rate": str(self.rate)})
        self.root.find("ProgramVersion").attrib.update({"created-with": "KM Ardour CXF importer",
                                                         "modified-with": "KM Ardour CXF importer"})
        for opt in self.root.findall("Config/Option"):
            if opt.get("name") == "default-time-domain":
                opt.set("value", "AudioTime")
        for tag in ["Sources", "Regions", "Locations", "Routes", "Playlists", "UnusedPlaylists", "RouteGroups"]:
            self.root.find(tag).clear()
        # Template Click and other top-level IDs must not collide with cloned IDs.
        for e in self.root.iter():
            if "id" in e.attrib:
                e.set("id", self.next_id())
        sources = self.root.find("Sources")
        staged_audio = set()
        for sid, sample in self.samples.items():
            info = self.audio_info[sid]
            source_file = self.media_dir / sample["file"]
            destination = audio_dir / sample["file"]
            if destination not in staged_audio:
                # These files already belong to the importer’s private temporary
                # directory. Move them once, even when multiple samples share audio.
                source_file.rename(destination)
                staged_audio.add(destination)
            for channel, source_id in enumerate(self.source_ids[sid]):
                child(sources, "Source", id=source_id, name=sample["file"], type="audio",
                      flags="", channel=channel, natural_position="0", gain="1", origin="")
            self.write_region(self.root.find("Regions"), sid, sample.get("name", source_file.stem),
                              0, info["frames"], 0, whole=True)
            self.report["sources"].append(dict(file=sample["file"], next_sample_id=sid,
                                               sha256=sha256(destination), **info))
        for route in self.routes:
            self.write_route(route)
        ports = self.root.findall("./Routes/Route/IO/Port") + self.root.findall("./Click/IO/Port")
        port_names = {port.get("name") for port in ports}
        if len(port_names) != len(ports):
            raise ValueError("Generated duplicate audio port in Ardour session")
        for port in ports:
            for connection in port.findall("Connection"):
                target = connection.get("other", "")
                if not target.startswith("system:") and target not in port_names:
                    raise ValueError(f"Unknown destination audio port: {target}")
        end = 0
        for track in self.doc["tracks"]:
            name = self.route_names[track["id"]]
            p = child(self.root.find("Playlists"), "Playlist", id=self.playlist_ids[track["id"]],
                      name=name+".1", type="audio", orig_track_id=self.route_ids[track["id"]],
                      pgroup_id="", shared_with_ids="", frozen="0", combine_ops="0")
            for i, reg in enumerate(track.get("regions", [])):
                if reg.get("playbackRate", 1) != 1 or reg.get("loopLength", 0) != 0:
                    raise ValueError(f"Unsupported clip stretch/loop: {track['name']} clip {i}")
                position = self.frames(reg["startPosition"])
                stop = self.frames(reg["endPosition"])
                offset = self.frames(reg["sampleOffset"])
                duration = stop-position
                if min(position, offset) < 0 or duration <= 0:
                    raise ValueError(f"Invalid clip bounds: {track['name']} clip {i}")
                if offset+duration > self.audio_info[reg["sampleId"]]["frames"]:
                    raise ValueError(f"Clip exceeds source: {track['name']} clip {i}")
                key = f"{track['id']}:{i}"
                region = self.write_region(p, reg["sampleId"], reg["name"], offset, duration,
                                           position, layer=i, clip_key=key)
                end = max(end, stop)
                self.report["clips"].append(dict(track=name, index=i, key=key,
                                                 region_id=region.get("id"), source=reg["file"],
                                                 position=position, offset=offset, length=duration,
                                                 fades=self.fade_overrides.get(key, {})))
        child(self.root.find("Locations"), "Location", id=self.next_id(), name="session",
              start=self.pos(0), end=self.pos(end), flags="IsSessionRange", locked="0", timestamp="0")
        tempo = self.root.find("TempoMap/Tempos/Tempo")
        bpm = self.doc["metronome"]["bpm"]
        tempo.set("npm", number(bpm))
        tempo.set("enpm", number(bpm))
        meter = self.root.find("TempoMap/Meters/Meter")
        meter.set("divisions-per-bar", str(self.doc["metronome"]["signature"]["notesCount"]))
        meter.set("note-value", str(self.doc["metronome"]["signature"]["noteValue"]))
        self.root.set("id-counter", str(self.counter+1000))
        self.report["end_sample"] = end
        self.report["duration_seconds"] = end / self.rate
        self.report["warnings"].extend([
            "Plugin identity and available state are preserved; this writer alone does not verify plugin processing or establish exact mix equivalence.",
            "Effect sends/returns preserve routing and can pass dry audio if the intended effects are unavailable or disabled.",
            "CXF does not identify automation interpolation; imported envelopes use linear interpolation between exact supplied points.",
            "Aux sends are placed post-fader; CXF does not encode their original pre/post position.",
            "Next AuxFolder is represented as an audio bus; native folder UI is not recreated.",
        ])
        if not self.fade_overrides:
            self.report["warnings"].append("CXF alone has no clip fade information. No clip fades were applied.")
        if any(d.get("verified") is False for f in self.fade_overrides.values()
               for d in (f.get("in", {}), f.get("out", {})) if d.get("frames", 0)):
            self.report["warnings"].append("Native CNP fade durations are recovered; shape enum meanings are unverified. Linear curves are an explicit provisional mapping, with raw values retained.")
        ET.indent(self.root, space="  ")
        session_file = self.out / (self.name+".ardour")
        ET.ElementTree(self.root).write(session_file, encoding="utf-8", xml_declaration=True)
        (self.out/"original_cxf_document.json").write_text(json.dumps(self.doc, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
        return self.report


def write_session(document, media_dir, out_dir, name=None, fade_overrides=None, template=None,
                  plugin_processors=None):
    return Writer(document, media_dir, out_dir, name, fade_overrides, template, plugin_processors).write()


def native_fades(document, native, sample_rate):
    """Associate native clip fade lengths by exact sample-aligned identity.

    Native shape numbers are retained. Curve 0 is provisionally rendered as
    linear, marked unverified in every override and in the conversion report.
    Other enum values require explicit curve data and are rejected.
    """
    tracks = {t["id"]: t for t in native["tracks"]}
    result = {}
    frames = lambda x: round(float(x) * sample_rate)
    for track in document["tracks"]:
        candidates = list(tracks[track["id"]]["clips"])
        for i, clip in enumerate(track.get("regions", [])):
            match = [c for c in candidates if c["file"] == clip["file"]
                     and frames(c["start_seconds"]) == frames(clip["startPosition"])
                     and frames(c["end_seconds"]) == frames(clip["endPosition"])
                     and frames(c["source_offset_seconds"]) == frames(clip["sampleOffset"])]
            if len(match) != 1:
                raise ValueError(f"Cannot uniquely associate native fade for {track['name']} clip {i}")
            c = match[0]
            candidates.remove(c)
            f = {"native_clip_id": c["id"]}
            for side in ("in", "out"):
                shape = c[f"fade_{side}_shape_raw"]
                if shape != 0:
                    raise ValueError(f"Unsupported native fade shape enum: {shape}")
                seconds = c[f"fade_{side}_seconds"]
                f[side] = dict(frames=frames(seconds), seconds=seconds,
                               curve="linear", native_shape_raw=shape, verified=False)
            result[f"{track['id']}:{i}"] = f
        if candidates:
            raise ValueError(f"Unmatched native clips on {track['name']}")
    return result
