"""Read the observed Cakewalk Next 1.1 native CNP audio arrangement.

The reader targets Next 1.1.0.056. compare_cxf checks the resulting data
against the export without filling in missing values.

Recovered: the native TOC, track identities/parents/colors/types, audio clip IDs,
media filenames, timeline positions, source offsets/durations, fade lengths,
output routes, mute/solo/bypass flags, external plugin blobs, and raw normalized
controls/automation. Uninterpreted fields remain explicit. Raw normalized volume
and automation values must not be treated as linear audio gain.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
import re
import struct
import uuid

NEXT_TICKS_PER_SECOND = 1_920_000_000


class UnsupportedCNP(ValueError):
    pass


class Reader:
    def __init__(self, path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        self.toc = self.read_toc()

    def unpack(self, fmt, offset):
        n = struct.calcsize(fmt)
        if offset < 0 or offset + n > len(self.data):
            raise UnsupportedCNP(f"Read outside file at {offset:#x}")
        return struct.unpack_from(fmt, self.data, offset)

    def read_toc(self):
        # The observed TOC exactly occupies the remainder of the file.
        # Require that invariant rather than trusting a tag found in plugin data.
        pos = self.data.rfind(b"1cot")
        if pos < 0:
            raise UnsupportedCNP("Native CNP table of contents not found")
        version, count = self.unpack("<HI", pos + 4)
        if version != 0 or pos + 10 + count * 16 != len(self.data):
            raise UnsupportedCNP("Unsupported CNP table-of-contents layout")
        entries = []
        for index in range(count):
            raw_tag, instance, offset = self.unpack("<4sIQ", pos + 10 + index * 16)
            ch = self.chunk(offset)
            if ch["tag"] != raw_tag[::-1].decode("ascii"):
                raise UnsupportedCNP(f"TOC/chunk mismatch at {offset:#x}")
            entries.append({**ch, "instance": instance})
        return entries

    def chunk(self, offset, expected=None, version=None):
        size, raw_tag, ver = self.unpack("<Q4sH", offset)
        try:
            tag = raw_tag[::-1].decode("ascii")
        except UnicodeDecodeError as exc:
            raise UnsupportedCNP(f"Invalid chunk tag at {offset:#x}") from exc
        if size < 14 or offset + size > len(self.data):
            raise UnsupportedCNP(f"Invalid chunk length at {offset:#x}")
        if expected is not None and tag != expected:
            raise UnsupportedCNP(f"Expected {expected} at {offset:#x}, got {tag}")
        if version is not None and ver != version:
            raise UnsupportedCNP(f"Unsupported {tag} version {ver} at {offset:#x}")
        return {"tag": tag, "version": ver, "offset": offset,
                "size": size, "payload_offset": offset + 14,
                "end_offset": offset + size}

    def string(self, offset, limit):
        length, = self.unpack("<I", offset)
        end = offset + 4 + length
        if length < 1 or end > limit or self.data[end - 1] != 0:
            raise UnsupportedCNP(f"Invalid string at {offset:#x}")
        return self.data[offset + 4:end - 1].decode("utf-8"), end

    def time(self, offset):
        ch = self.chunk(offset, "time", 0)
        if ch["size"] != 23:
            raise UnsupportedCNP(f"Unsupported time length at {offset:#x}")
        kind = self.data[offset + 14]
        if kind == 2:
            raw, = self.unpack("<d", offset + 15)
            seconds = raw
            units = "seconds_float64"
        elif kind == 3:
            raw, = self.unpack("<q", offset + 15)
            seconds = raw / NEXT_TICKS_PER_SECOND
            units = "ticks_1920000000_per_second"
        else:
            raise UnsupportedCNP(f"Unsupported time kind {kind} at {offset:#x}")
        if not math.isfinite(seconds):
            raise UnsupportedCNP(f"Non-finite time at {offset:#x}")
        return {"seconds": seconds, "kind": kind, "raw": raw,
                "units": units, "offset": offset}, ch["end_offset"]

    def project_metadata(self):
        candidates = [c for c in self.toc if c["tag"] == "prat"]
        if len(candidates) != 1:
            raise UnsupportedCNP("Expected exactly one project-attributes chunk")
        outer = self.chunk(candidates[0]["offset"], "prat", 1)
        base = self.chunk(outer["payload_offset"], "prat", 0)
        extension = self.chunk(base["end_offset"], "prat", 1)
        if extension["size"] != 18 or extension["end_offset"] != outer["end_offset"]:
            raise UnsupportedCNP("Unsupported project sample-rate structure")
        rate, = self.unpack("<I", extension["payload_offset"])
        if not 8000 <= rate <= 768000:
            raise UnsupportedCNP("Implausible native sample rate")
        return {"sample_rate": rate, "sample_rate_offset": extension["payload_offset"]}

    def scan_chunks(self, tag, start=0, end=None):
        """Find sized chunks, then require callers to validate their structure.

        Non-TOC chunks need discovery within independently bounded containers.
        A tag match alone is never sufficient evidence for a decoded object.
        """
        end = len(self.data) if end is None else end
        for match in re.finditer(re.escape(tag[::-1].encode("ascii")), self.data[start:end]):
            offset = start + match.start() - 8
            if offset < start:
                continue
            try:
                ch = self.chunk(offset, tag)
            except (UnsupportedCNP, UnicodeDecodeError):
                continue
            if ch["end_offset"] <= end:
                yield ch

    def host_parameter(self, offset, limit, expected_type):
        # Three stable dspp host parameters precede external-plugin state.
        # Their first parameter is the bypass control (cross-checked against
        # the export's true/false values).
        header = self.unpack("<5I", offset)
        if header != (5, expected_type, 0, 0, 0):
            raise UnsupportedCNP(f"Unexpected host-parameter header at {offset:#x}")
        identity, off = self.string(offset + 20, limit)
        ch = self.chunk(off, "prmb", 0)
        if ch["size"] != 26 or ch["end_offset"] > limit:
            raise UnsupportedCNP("Unsupported host-parameter value")
        value, flag = self.unpack("<dI", ch["payload_offset"])
        if not math.isfinite(value):
            raise UnsupportedCNP("Non-finite host parameter")
        return {"parameter_id": str(uuid.UUID(identity)), "type_raw": expected_type,
                "value_raw": value, "flag_raw": flag, "offset": offset}, ch["end_offset"]

    def output_pin(self, ch):
        out = self.chunk(ch["offset"], "opin", 0)
        pin = self.chunk(out["payload_offset"], "ppin", 0)
        if pin["end_offset"] != out["end_offset"]:
            raise UnsupportedCNP("Unexpected output pin tail")
        pin_kind, = self.unpack("<I", pin["payload_offset"])
        route = self.chunk(pin["payload_offset"] + 4, "rout", 1)
        route_base = self.chunk(route["payload_offset"], "rout", 0)
        route_type, = self.unpack("<I", route_base["payload_offset"])
        target_id, roff = self.string(route_base["payload_offset"] + 4, route_base["end_offset"])
        is_send = self.data[route["end_offset"]]
        count, = self.unpack("<I", route["end_offset"] + 1)
        if is_send not in (0, 1) or count != 6:
            raise UnsupportedCNP("Unsupported output pin controls")
        offset = route["end_offset"] + 5
        controls = []
        for expected_index in (0, 1, 2, 3, 4, 6):
            header = self.unpack("<5I", offset)
            if header != (0, expected_index, 0, 0, 0):
                raise UnsupportedCNP("Unsupported output parameter header")
            identity, off = self.string(offset + 20, pin["end_offset"])
            param = self.chunk(off, "prmb", 0)
            if param["size"] != 26 or param["end_offset"] > pin["end_offset"]:
                raise UnsupportedCNP("Unsupported output parameter value")
            value, flag = self.unpack("<dI", param["payload_offset"])
            controls.append({"parameter_id": str(uuid.UUID(identity)), "index_raw": expected_index,
                             "value_raw": value, "flag_raw": flag, "offset": offset})
            offset = param["end_offset"]
        automation = self.chunk(offset, "autc", 0)
        if automation["end_offset"] != pin["end_offset"]:
            raise UnsupportedCNP("Output automation bounds mismatch")
        values = {p["index_raw"]: p["value_raw"] for p in controls}
        if any(values[i] not in (0, 1) for i in (2, 3, 6)):
            raise UnsupportedCNP("Non-boolean output mute/solo/bypass")
        return {"offset": out["offset"], "pin_kind_raw": pin_kind,
                "route_type_raw": route_type, "target_native_id": str(uuid.UUID(target_id)),
                "route_base_tail_hex": self.data[roff:route_base["end_offset"]].hex(),
                "is_send": bool(is_send), "controls": controls,
                "volume_parameter_id": controls[0]["parameter_id"],
                "volume_normalized_raw": values[0], "pan_normalized_raw": values[1],
                "muted": bool(values[2]), "solo": bool(values[3]), "bypass": bool(values[6]),
                "automation_container_offset": automation["offset"]}

    def automation(self, ch):
        ch = self.chunk(ch["offset"], "auto", 0)
        header = self.unpack("<6I", ch["payload_offset"])
        identity, offset = self.string(ch["payload_offset"] + 24, ch["end_offset"])
        quantization_raw, count = self.unpack("<dQ", offset)
        offset += 16
        if offset + count * 32 + 1 != ch["end_offset"]:
            raise UnsupportedCNP("Unsupported automation point layout")
        points = []
        for index in range(count):
            position_raw, value_raw, secondary_raw, shape_raw = self.unpack("<qddd", offset)
            if not all(math.isfinite(v) for v in (value_raw, secondary_raw, shape_raw)):
                raise UnsupportedCNP("Non-finite automation value")
            points.append({"offset": offset, "position_raw_ticks": position_raw,
                           "seconds": position_raw / NEXT_TICKS_PER_SECOND,
                           "value_normalized_raw": value_raw, "secondary_value_raw": secondary_raw,
                           "shape_raw": shape_raw})
            offset += 32
        return {"parameter_id": str(uuid.UUID(identity)), "offset": ch["offset"],
                "header_raw": list(header), "quantization_candidate_raw": quantization_raw,
                "tail_byte_raw": self.data[offset], "points": points,
                "value_units": "normalized_native_parameter; NOT linear audio gain"}

    def plugin(self, ch):
        ch = self.chunk(ch["offset"], "plug", 0)
        dsp = self.chunk(ch["payload_offset"], "dspp", 0)
        proc = self.chunk(dsp["payload_offset"], "proc", 0)
        instance, off = self.string(proc["payload_offset"], proc["end_offset"])
        display_name, off = self.string(off, proc["end_offset"])
        proc_tail = self.data[off:proc["end_offset"]]
        off = proc["end_offset"]
        host = []
        for typ in (6, 21, 20):
            parameter, off = self.host_parameter(off, dsp["end_offset"], typ)
            host.append(parameter)
        if host[0]["value_raw"] not in (0, 1):
            raise UnsupportedCNP("Non-boolean plugin bypass")
        host_end = off
        descriptor_offset = dsp["end_offset"]
        unique_id, = self.unpack("<i", descriptor_offset)
        fmt, off = self.string(descriptor_offset + 4, ch["end_offset"])
        name, off = self.string(off, ch["end_offset"])
        state_size, = self.unpack("<Q", off)
        state_offset = off + 8
        if state_offset + state_size != ch["end_offset"] or name != display_name:
            raise UnsupportedCNP("Plugin descriptor/state bounds mismatch")
        blob = self.data[state_offset:state_offset + state_size]
        if fmt == "VST3" and not blob.startswith(b"VC2!"):
            raise UnsupportedCNP("Unrecognized native VST3 state encoding")
        if fmt == "AudioUnit" and not blob.startswith(b"bplist00"):
            raise UnsupportedCNP("Unrecognized native AudioUnit state encoding")
        if fmt not in ("VST3", "AudioUnit"):
            raise UnsupportedCNP(f"Unsupported external plugin format {fmt!r}")
        return {"instance_id": str(uuid.UUID(instance)), "name": name, "format": fmt,
                "unique_id_32": unique_id, "vst3_class_id": None,
                "bypass": bool(host[0]["value_raw"]), "host_parameters": host,
                "offset": ch["offset"], "end_offset": ch["end_offset"],
                "descriptor_offset": descriptor_offset,
                "state_offset": state_offset, "state_size": state_size,
                "state_sha256": hashlib.sha256(blob).hexdigest(),
                "unknown_fields": {"proc_tail_hex": proc_tail.hex(),
                                   "dspp_tail_after_host_parameters_hex": self.data[host_end:dsp["end_offset"]].hex()},
                "state_source": "native_cnp"}

    def track(self, ch):
        # All observed tracks are v1 containers, wrapping a v0 track structure.
        outer = self.chunk(ch["offset"], "trck", 1)
        base = self.chunk(outer["payload_offset"], "trck", 0)
        offset = base["payload_offset"]
        fields = {}
        for key in ("id", "parent_id", "color_argb", "name"):
            fields[key], offset = self.string(offset, base["end_offset"])
        fields["unknown_track_header_hex"] = self.data[offset:offset + 32].hex()
        gain_parameter_id, unused = self.string(offset + 32, base["end_offset"])
        fields["volume_parameter_id"] = str(uuid.UUID(gain_parameter_id))
        fields["id"] = str(uuid.UUID(fields["id"]))
        fields["parent_id"] = str(uuid.UUID(fields["parent_id"]))
        wrappers = [p for p in self.toc if p["tag"] in ("autk", "tkbs", "tkgp")
                    and p["payload_offset"] == outer["offset"]]
        # Empty instrument tracks can occur alongside ordinary audio tracks.
        # Its versioned MIDI-track container adds one sized wrapper between
        # the TOC entry and trck: mdtk(v1) -> mdtk(v0) -> trck(v1).
        # Recognize that identity/routing container without interpreting MIDI
        # events, the instrument's DSP, or the mdtk extension's value.
        for candidate in self.toc:
            if candidate["tag"] != "mdtk" or not (
                candidate["offset"] < outer["offset"] < candidate["end_offset"]
            ):
                continue
            midi_outer = self.chunk(candidate["offset"], "mdtk", 1)
            midi_base = self.chunk(midi_outer["payload_offset"], "mdtk", 0)
            extension = self.chunk(midi_base["end_offset"], "mdtk", 1)
            if (extension["size"] != 18 or extension["end_offset"] != midi_outer["end_offset"]
                    or outer["end_offset"] > midi_base["end_offset"]):
                raise UnsupportedCNP("Unsupported instrument-track wrapper layout")
            if midi_base["payload_offset"] == outer["offset"]:
                wrappers.append(candidate)
        if len(wrappers) != 1:
            raise UnsupportedCNP(f"Cannot identify track wrapper for {fields['name']!r}")
        wrapper = wrappers[0]
        fields.update({"kind": {"autk": "audio", "tkbs": "bus", "tkgp": "folder", "mdtk": "instrument"}[wrapper["tag"]],
                       "native_index": ch["instance"], "offset": ch["offset"],
                       "wrapper_offset": wrapper["offset"], "wrapper_end": wrapper["end_offset"],
                       "clips": [], "plugins": []})
        return fields

    def clip(self, ch):
        audio = self.chunk(ch["offset"], "aclp", 0)
        outer = self.chunk(audio["payload_offset"], "clip", 1)
        base = self.chunk(outer["payload_offset"], "clip", 0)
        off = base["payload_offset"]
        clip_id, off = self.string(off, base["end_offset"])
        unknown_header, = self.unpack("<I", off)
        off += 4
        filename, off = self.string(off, base["end_offset"])
        name, off = self.string(off, base["end_offset"])
        start, off = self.time(off)
        end, off = self.time(off)
        flag1, flag2, regions_count = self.unpack("<BBI", off)
        off += 6
        if regions_count != 1:
            raise UnsupportedCNP(f"Clip {clip_id} has {regions_count} regions; only one is supported")
        region = self.chunk(off, "regn", 0)
        rpos = region["payload_offset"]
        times = {"timeline_start": start, "timeline_end": end}
        for key in ("source_offset", "source_duration", "region_timeline_start", "region_timeline_end"):
            times[key], rpos = self.time(rpos)
        fade_in_shape = self.data[rpos]
        times["fade_in"], rpos = self.time(rpos + 1)
        fade_out_shape = self.data[rpos]
        times["fade_out"], rpos = self.time(rpos + 1)
        times["region_anchor"], rpos = self.time(rpos)
        region_tail = self.data[rpos:region["end_offset"]]
        tail = self.data[region["end_offset"]:base["end_offset"]]
        # The aclp payload ends in an observed source-tempo value. Preserve it
        # as unconfirmed metadata, not the project's current tempo.
        extra_audio = self.data[outer["end_offset"]:audio["end_offset"]]
        if len(extra_audio) != 8:
            raise UnsupportedCNP("Unexpected audio clip tail")
        source_tempo_candidate, = struct.unpack("<d", extra_audio)
        return {
            "id": str(uuid.UUID(clip_id)), "file": filename, "name": name,
            "native_index": ch["instance"], "offset": ch["offset"],
            "start_seconds": start["seconds"], "end_seconds": end["seconds"],
            "source_offset_seconds": times["source_offset"]["seconds"],
            "source_duration_seconds": times["source_duration"]["seconds"],
            "fade_in_seconds": times["fade_in"]["seconds"],
            "fade_out_seconds": times["fade_out"]["seconds"],
            "fade_in_shape_raw": fade_in_shape, "fade_out_shape_raw": fade_out_shape,
            "times": times,
            "unknown_fields": {"header_uint32": unknown_header,
                               "clip_flags": [flag1, flag2],
                               "region_tail_hex": region_tail.hex(),
                               "clip_tail_hex": tail.hex(),
                               "source_tempo_candidate": source_tempo_candidate},
        }

    def parse(self):
        metadata = self.project_metadata()
        tracks = [self.track(ch) for ch in self.toc if ch["tag"] == "trck"]
        clips = [self.clip(ch) for ch in self.toc if ch["tag"] == "aclp"]
        for clip in clips:
            owners = [t for t in tracks if t["wrapper_offset"] < clip["offset"] < t["wrapper_end"]]
            if len(owners) != 1 or owners[0]["kind"] != "audio":
                raise UnsupportedCNP(f"Cannot uniquely map clip {clip['id']} to audio track")
            owners[0]["clips"].append(clip)
        plugin_count = 0
        for track in tracks:
            mixes = list(self.scan_chunks("mixs", track["wrapper_offset"], track["wrapper_end"]))
            if len(mixes) != 1:
                raise UnsupportedCNP("Expected one mixer processor per track")
            mix = self.chunk(mixes[0]["offset"], "mixs", 0)
            proc = self.chunk(mix["payload_offset"], "proc", 0)
            identity, off = self.string(proc["payload_offset"], proc["end_offset"])
            mix_name, off = self.string(off, proc["end_offset"])
            track["mixer_processor_id"] = str(uuid.UUID(identity))
            track["mixer_processor_name"] = mix_name
            track["output_pins"] = [self.output_pin(p) for p in self.scan_chunks("opin", mix["offset"], mix["end_offset"])]
            mains = [p for p in track["output_pins"] if p["volume_parameter_id"] == track["volume_parameter_id"]]
            if len(mains) != 1 or mains[0]["is_send"]:
                raise UnsupportedCNP("Cannot identify track main output")
            track["main_output_pin_offset"] = mains[0]["offset"]
            for ch in self.scan_chunks("plug", track["wrapper_offset"], track["wrapper_end"]):
                plugin = self.plugin(ch)
                plugin["external_plugin_index"] = len(track["plugins"])
                track["plugins"].append(plugin)
                plugin_count += 1
        route_targets = {identity: track for track in tracks for identity in (track["id"], track["mixer_processor_id"])}
        for track in tracks:
            for pin in track["output_pins"]:
                target = route_targets.get(pin["target_native_id"])
                pin["target_track_id"] = target["id"] if target else None
                pin["target_track_name"] = target["name"] if target else None
        automation = [self.automation(c) for c in self.toc if c["tag"] == "auto"]
        return {"source_file": self.path.name, "source_sha256": hashlib.sha256(self.data).hexdigest(),
                "schema": "experimental_next_1_1_audio_cnp_v1",
                "supported": ["track_identity", "track_parent", "track_color", "audio_clip_identity",
                              "media_filename", "clip_timeline", "source_offset", "source_duration", "fade_duration",
                              "sample_rate", "external_plugin_state", "external_plugin_bypass",
                              "output_routes", "output_mute_solo_bypass", "normalized_output_controls",
                              "native_automation_times_and_normalized_values"],
                "not_decoded": ["fade_curve_enum_meaning", "clip_gain", "MIDI", "audio_input_routing", "automation_curve_meaning",
                                "tempo_map", "time_signature_map", "send_pre_post_fader_semantics",
                                "plugin_loading", "built_in_effects", "native_volume_transfer_function"],
                "ticks_per_second": NEXT_TICKS_PER_SECOND,
                "metadata": metadata,
                "toc_entries": len(self.toc), "tracks": tracks, "automation": automation,
                "counts": {"tracks_total": len(tracks), "audio_tracks": sum(t["kind"] == "audio" for t in tracks),
                           "instrument_tracks": sum(t["kind"] == "instrument" for t in tracks),
                           "buses": sum(t["kind"] == "bus" for t in tracks),
                           "folders": sum(t["kind"] == "folder" for t in tracks), "audio_clips": len(clips),
                           "external_plugins": plugin_count}}


def compare_cxf(parsed, cxf):
    cx_tracks = {t["id"]: t for t in cxf["tracks"] + cxf["auxChannels"]}
    errors = []
    checked = []
    notes = []
    rate = parsed["metadata"]["sample_rate"]
    native_ids = {t["id"] for t in parsed["tracks"]}
    if native_ids != set(cx_tracks) or len(native_ids) != len(parsed["tracks"]):
        errors.append("Track or bus identities differ")
    for native in parsed["tracks"]:
        if native["kind"] != "audio":
            continue
        target = cx_tracks.get(native["id"])
        if not target:
            errors.append(f"Missing track {native['name']}")
            continue
        regions = target.get("regions", [])
        if len(regions) != len(native["clips"]):
            errors.append(f"Clip count mismatch on {native['name']}")
            continue
        # Validate independently recovered physical ordering, which matches this
        # export. Do not search for a best fit or repair differing native data.
        for clip, region in zip(native["clips"], regions):
            row = {"track": native["name"], "clip_id": clip["id"], "differences_seconds": {},
                   "differences_rounded_samples": {}}
            if clip["file"] != region["file"]:
                errors.append(f"Media mismatch {clip['id']}")
            for a, b in (("start_seconds", "startPosition"), ("end_seconds", "endPosition"),
                         ("source_offset_seconds", "sampleOffset")):
                delta = clip[a] - region[b]
                row["differences_seconds"][a] = delta
                delta_samples = round(clip[a] * rate) - round(region[b] * rate)
                row["differences_rounded_samples"][a] = delta_samples
                if delta_samples != 0:
                    errors.append(f"Timing mismatch {clip['id']} {a}: {delta}")
            duration_delta = clip["source_duration_seconds"] - (region["endPosition"] - region["startPosition"])
            row["differences_seconds"]["source_duration_seconds"] = duration_delta
            duration_sample_delta = round(clip["source_duration_seconds"] * rate) - round((region["endPosition"] - region["startPosition"]) * rate)
            row["differences_rounded_samples"]["source_duration_seconds"] = duration_sample_delta
            if abs(duration_sample_delta) > 1:
                errors.append(f"Duration mismatch {clip['id']}: {duration_delta}")
            elif duration_sample_delta != 0:
                notes.append(f"Native source duration differs by {duration_sample_delta} sample from CXF timeline length for {clip['id']}; original native value retained")
            checked.append(row)
    # Only matching clips and media from the same sample clock are eligible for fades.
    # A mixer edit cannot change this mapping. Keep all mixer differences in the report.
    fade_errors = errors.copy()
    mixer_checked = []
    plugin_bypass_checked = 0
    automation_points_checked = 0
    automations = {a["parameter_id"]: a for a in parsed["automation"]}
    for native in parsed["tracks"]:
        target = cx_tracks.get(native["id"])
        if target is None:
            errors.append(f"Missing mixer track {native['id']}")
            continue
        main = next(p for p in native["output_pins"] if p["offset"] == native["main_output_pin_offset"])
        output_id = main["target_track_id"] or main["target_native_id"]
        mixer_row = {"track": native["name"], "route_matches": output_id == target.get("idOutput"),
                     "mute_matches": main["muted"] == target["isMuted"],
                     "solo_matches": main["solo"] == target["isSolo"],
                     "native_volume_normalized": main["volume_normalized_raw"],
                     "cxf_volume_linear": target["volume"], "send_checks": []}
        if not all(mixer_row[k] for k in ("route_matches", "mute_matches", "solo_matches")):
            errors.append(f"Mixer route/mute/solo mismatch on {native['name']}")
        cx_sends = {s["id"]: s for s in target.get("auxSends", [])}
        if len(cx_sends) != sum(p["is_send"] for p in native["output_pins"]):
            errors.append(f"Send count mismatch on {native['name']}")
        for pin in native["output_pins"]:
            if pin["is_send"]:
                send = cx_sends.get(pin["target_track_id"])
                matches = send is not None and pin["bypass"] == send["bypass"]
                mixer_row["send_checks"].append({"target": pin["target_track_name"], "route_and_bypass_match": matches})
                if not matches:
                    errors.append(f"Send route/bypass mismatch on {native['name']}")
                target_automation = send.get("automation", {}).get("sendLevel", []) if send else []
            else:
                target_automation = target.get("automation", {}).get("volume", [])
            source_automation = automations.get(pin["volume_parameter_id"])
            if source_automation:
                points = source_automation["points"]
                if len(points) != len(target_automation) or any(a["position_raw_ticks"] != b["utposition"] for a, b in zip(points, target_automation)):
                    errors.append(f"Automation timestamp mismatch on {native['name']}")
                else:
                    automation_points_checked += len(points)
        cx_plugins = [p for p in target.get("effects", []) if p["format"] in ("VST3", "AudioUnit")]
        if len(cx_plugins) != len(native["plugins"]):
            errors.append(f"External plugin count mismatch on {native['name']}")
        else:
            for a, b in zip(native["plugins"], cx_plugins):
                if (a["name"], a["format"], a["unique_id_32"], a["bypass"]) != (b["name"], b["format"], b["uniqueId"], b["bypass"]):
                    errors.append(f"Plugin descriptor/bypass mismatch on {native['name']}: {a['name']}")
                else:
                    plugin_bypass_checked += 1
        mixer_checked.append(mixer_row)
    return {"passed": not errors, "errors": errors, "notes": notes,
            "fade_errors": fade_errors, "mixer_differences": errors[len(fade_errors):], "clips_checked": len(checked),
            "mixer_tracks_checked": len(mixer_checked), "plugin_descriptors_bypass_checked": plugin_bypass_checked,
            "automation_points_with_exact_native_tick_match": automation_points_checked,
            "mixer_checks": mixer_checked,
            "comparison_basis": "same rounded project-sample start/end/source-offset; source-duration may differ by one sample; snapshots not assumed identical",
            "max_abs_timing_difference_seconds": max((abs(v) for row in checked for v in row["differences_seconds"].values()), default=0),
            "results": checked}
