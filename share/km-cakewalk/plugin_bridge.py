"""Wrap recovered Next plug-in states for Ardour without changing DSP data.

Standard library only. MIT license. This converts state containers; actual sound
and plug-in/version compatibility must be tested in the destination host.
"""
from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET


# TDR Nova is also confirmed by the vendor's 2.2.3 moduleinfo.json. Wider's
# VST2-wrapper ID is derived from the saved PvWr bank and verified against the
# exact JUCE 32-bit identity stored by Next. Kilohearts IDs are taken from the
# vendor's 2.4.6 HeartCore plugin descriptors (both Mach-O architectures), next
# to the matching product code/name, and checked against the same Next hash.
KNOWN_CLASSES = {
    "TDR Nova": "56535454643561746472206E6F766100",
    # These VST2-wrapper class IDs match the component four-character codes
    # and JUCE identity hashes independently recovered from Passing Through.
    "IVGI2": "56535449564732697667693200000000",
    "TAL Reverb 4 Plugin": "5653547265563474616C207265766572",
    "Waves Tune Mono": "565354544E474D77617665732074756E",
    "Wider": "56535450765772776964657200000000",
    "kHs Delay": "5D9100D0008A45C000C52E1200BB99BF",
    "kHs Compressor": "34ABB87000624821003D227500C57453",
    "kHs Reverb": "57C6C07F0065421600BF482A003AFA7A",
}


def juce_class_hash(class_id: str) -> int:
    """JUCE's normalized FUID hash, independent of platform byte ordering."""
    if not re.fullmatch(r"[0-9a-fA-F]{32}", class_id):
        raise ValueError("VST3 class ID must contain exactly 32 hexadecimal digits")
    value = 0
    for word in struct.unpack(">4I", bytes.fromhex(class_id)):
        value = (31 * value + word) & 0xFFFFFFFF
    return value if value < 0x80000000 else value - 0x100000000


def make_vstpreset(class_id: str, component: bytes,
                   controller: bytes | None = None) -> bytes:
    """Create Steinberg's standard VST3 preset container (48-byte header)."""
    juce_class_hash(class_id)
    chunks = [(b"Comp", component)]
    if controller is not None:
        chunks.append((b"Cont", controller))
    payload = bytearray()
    entries = []
    for name, data in chunks:
        entries.append((name, 48 + len(payload), len(data)))
        payload.extend(data)
    list_offset = 48 + len(payload)
    result = bytearray(b"VST3" + struct.pack("<I", 1)
                       + class_id.upper().encode("ascii")
                       + struct.pack("<q", list_offset))
    result.extend(payload)
    result.extend(b"List" + struct.pack("<I", len(entries)))
    for entry in entries:
        result.extend(struct.pack("<4sqq", *entry))
    # Independently read our container and check its offsets and exact content.
    parsed_id, parsed_chunks = read_vstpreset(bytes(result))
    if parsed_id != class_id.upper() or parsed_chunks != dict(chunks):
        raise ValueError("VST3 preset validation failed")
    return bytes(result)


def read_vstpreset(data: bytes) -> tuple[str, dict[bytes, bytes]]:
    if len(data) < 56 or data[:4] != b"VST3":
        raise ValueError("Invalid VST3 preset header")
    version = struct.unpack_from("<I", data, 4)[0]
    if version != 1:
        raise ValueError(f"Unsupported VST3 preset version {version}")
    class_id = data[8:40].decode("ascii")
    juce_class_hash(class_id)
    list_offset = struct.unpack_from("<q", data, 40)[0]
    if not 48 <= list_offset <= len(data) - 8 or data[list_offset:list_offset+4] != b"List":
        raise ValueError("Invalid VST3 chunk list offset")
    count = struct.unpack_from("<I", data, list_offset + 4)[0]
    if list_offset + 8 + count * 20 != len(data):
        raise ValueError("Invalid VST3 chunk list length")
    chunks = {}
    for index in range(count):
        name, offset, size = struct.unpack_from("<4sqq", data, list_offset + 8 + 20 * index)
        if name in chunks or offset < 48 or size < 0 or offset + size > list_offset:
            raise ValueError("Invalid VST3 chunk bounds or duplicate ID")
        chunks[name] = data[offset:offset+size]
    return class_id, chunks


def discover_installed_classes(home: Path | None = None):
    """Read local VST3 class metadata; never launch or load plug-in binaries."""
    if home is None and sys.platform != "darwin":
        return {}
    home = Path(home or Path.home())
    candidates = {}
    def add(name, cid):
        if not isinstance(name, str) or not isinstance(cid, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", cid):
            return
        candidates.setdefault((name.strip().casefold(), juce_class_hash(cid)), set()).add(cid.upper())
    cache = home / "Library/Caches"
    for root in (cache, home / "Library/Preferences"):
        # Include the standard and custom Ardour caches. The cache format is
        # VST3Cache(module, bundle) containing VST3Info(name, uid) children.
        for directory in root.glob("*[Aa]rdour*"):
            for sub in ("vst-arm64", "vst"):
                for path in (directory / sub).glob("*.v3i"):
                    try:
                        if path.stat().st_size > 8*1024*1024:
                            continue
                        data = ET.parse(path).getroot()
                        if data.tag != "VST3Cache" or not Path(data.attrib["module"]).is_file():
                            continue
                        for info in data.findall("VST3Info"):
                            add(info.get("name"), info.get("uid"))
                    except (OSError, ValueError, KeyError, ET.ParseError):
                        continue
    for root in (home / "Library/Audio/Plug-Ins/VST3", Path("/Library/Audio/Plug-Ins/VST3")):
        for f in root.rglob("moduleinfo.json"):
            try:
                if not f.is_file() or f.stat().st_size > 8*1024*1024:
                    continue
                # Only read actual VST3 bundles.
                if not any(p.suffix.lower() == ".vst3" for p in f.parents):
                    continue
                data = json.loads(f.read_text(encoding="utf-8-sig"))
                for row in data.get("Classes", []):
                    if row.get("Category") == "Audio Module Class":
                        add(row.get("Name"), row.get("CID"))
            except (OSError, ValueError, TypeError, AttributeError):
                continue
    # If two different classes have the same name AND hash, don't guess.
    return {key: next(iter(ids)) for key, ids in candidates.items() if len(ids) == 1}


def build_processors(recovery_dir: Path, registry: dict | None = None) -> tuple[dict, list]:
    """Read plugin_state.py's recovery output; export presets and writer specs."""
    recovery_dir = Path(recovery_dir)
    manifest = json.loads((recovery_dir / "manifest.json").read_text())
    classes = dict(KNOWN_CLASSES)
    classes.update(registry or {})
    installed = discover_installed_classes()
    processors = {}
    report = []
    for record in manifest["plugins"]:
        metadata = record["metadata"]
        route = metadata["track_id"]
        slot = metadata.get("effect_index", metadata.get("external_plugin_index"))
        if slot is None:
            raise ValueError("Missing effect slot")
        name = metadata["name"]
        fmt = metadata["format"]
        folder = recovery_dir / record["directory"]
        if not folder.resolve().is_relative_to(recovery_dir.resolve()):
            raise ValueError("Recovery folder is outside the requested root")
        spec = {"name": name, "active": not metadata.get("bypass", False)}
        result = {"track": metadata.get("track_name"), "track_id": route, "slot": slot + 1,
                  "name": name, "format": fmt,
                  "bypassed": metadata.get("bypass", False),
                  "processing_verified": False,
                  "recovered_state_sha256": record.get("original_sha256")}
        source_hash = metadata.get("uniqueId", metadata.get("unique_id_32"))
        local_class = installed.get((name.strip().casefold(), source_hash))
        class_id = local_class or classes.get(name)
        if (fmt == "VST3" and class_id and
                (folder / "IComponent.bin").is_file() and
                juce_class_hash(class_id) == source_hash):
            class_id = class_id.upper()
            component = (folder / "IComponent.bin").read_bytes()
            controller_file = folder / "IEditController.bin"
            controller = controller_file.read_bytes() if controller_file.exists() else None
            preset = make_vstpreset(class_id, component, controller)
            (folder / "state.vstpreset").write_bytes(preset)
            spec.update(type="vst3", unique_id=class_id,
                        vst3_chunk_base64=base64.b64encode(preset).decode("ascii"))
            result.update(status="state_wrapped_for_ardour", class_id=class_id,
                          next_identity_hash_verified=True,
                          identity_source="installed_vst3_metadata" if local_class else "verified_class_mapping",
                          component_sha256=hashlib.sha256(component).hexdigest(),
                          preset=f"{record['directory']}/state.vstpreset")
        elif fmt == "AudioUnit" and {"type", "subtype", "manufacturer"} <= set(record.get("audio_unit_id", {})):
            identity = record["audio_unit_id"]
            unique_id = "-".join(identity[k]["fourcc"] for k in ("type", "subtype", "manufacturer"))
            plist = ET.fromstring((folder / "state.aupreset").read_bytes())
            if plist.tag != "plist":
                raise ValueError("AudioUnit preset does not contain a property list")
            state = ET.Element("audiounit", {"last-preset-uri": "", "last-preset-label": "",
                                             "parameter-changed-since-last-preset": "1"})
            state.append(plist)
            spec.update(type="audiounit", unique_id=unique_id,
                        plugin_state_xml=ET.tostring(state, encoding="unicode"))
            result.update(status="state_wrapped_for_ardour", audio_unit_id=unique_id,
                          preset=f"{record['directory']}/state.aupreset")
        else:
            # Keep the original state outside the mixer without declaring a fake plug-in.
            result.update(status="archived_only",
                          reason=record.get("reason", "No verified standalone plug-in identity is available"))
        route_specs = processors.setdefault(route, [])
        while len(route_specs) <= slot:
            route_specs.append(None)
        if route_specs[slot] is not None:
            raise ValueError(f"Duplicate slot {slot} in {route}")
        route_specs[slot] = spec
        report.append(result)
    return processors, report
