"""Losslessly unpack saved Cakewalk Next JUCE/AU plug-in state.

This module reads observed state containers; it does not emulate any plug-in or
assert that a particular host/version can restore its state. No third-party
packages are required. MIT license; decoding logic based on the published JUCE
MemoryBlock format and the structure of the supplied files.

Public APIs:
    juce_from_base64(text) -> bytes
    juce_to_base64(data) -> str
    decode_plugin_state(blob, metadata=None) -> dict
        Result includes JSON-safe `summary`, `settings`, and `artifacts` whose
        values are bytes. VST3 raw states are in `components` by interface name.
    export_blob(blob, metadata, output_directory) -> JSON-safe manifest record
    extract_cxf(archive, document, output_directory) -> complete manifest

An .aupreset is an XML property list equivalent to the original binary plist;
original .bin bytes are also retained. IComponent/IEditController artifacts are
raw VST3 interface payloads, NOT .vstpreset files. A verified class FUID is needed
to construct a standard VST3 preset without inventing the plug-in identity.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import plistlib
import re
import struct
from pathlib import Path, PurePosixPath
from typing import Any
import xml.etree.ElementTree as ET
import zipfile
import zlib

JUCE_ALPHABET = ".ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+"
_JUCE_VALUE = {char: value for value, char in enumerate(JUCE_ALPHABET)}
MAX_STATE_BYTES = 128 * 1024 * 1024


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def juce_to_base64(data: bytes) -> str:
    """JUCE MemoryBlock's historical encoding (not RFC 4648 base64)."""
    chars = []
    accumulator = 0
    nbits = 0
    for value in data:
        accumulator |= value << nbits
        nbits += 8
        while nbits >= 6:
            chars.append(JUCE_ALPHABET[accumulator & 63])
            accumulator >>= 6
            nbits -= 6
    if nbits:
        chars.append(JUCE_ALPHABET[accumulator & 63])
    return str(len(data)) + "." + "".join(chars)


def juce_from_base64(text: str) -> bytes:
    """Decode a canonical JUCE length-prefixed string, validating all bytes."""
    prefix, separator, encoded = text.partition(".")
    if separator != "." or not prefix.isascii() or not prefix.isdecimal():
        raise ValueError("Missing decimal length in JUCE MemoryBlock encoding")
    length = int(prefix)
    if length > MAX_STATE_BYTES:
        raise ValueError("JUCE state exceeds supported allocation limit")
    if len(encoded) != (length * 8 + 5) // 6:
        raise ValueError("JUCE encoded length disagrees with declared byte count")
    result = bytearray()
    accumulator = 0
    nbits = 0
    for char in encoded:
        if char not in _JUCE_VALUE:
            raise ValueError("Invalid JUCE MemoryBlock alphabet character")
        accumulator |= _JUCE_VALUE[char] << nbits
        nbits += 6
        while nbits >= 8:
            result.append(accumulator & 255)
            accumulator >>= 8
            nbits -= 8
    data = bytes(result)
    if len(data) != length or juce_to_base64(data) != text:
        raise ValueError("Noncanonical JUCE data or nonzero padding bits")
    return data


def vc2_xml(blob: bytes) -> tuple[bytes, ET.Element, bytes]:
    if len(blob) < 8 or blob[:4] != b"VC2!":
        raise ValueError("Not a JUCE VC2 XML block")
    size = struct.unpack_from("<I", blob, 4)[0]
    if size > MAX_STATE_BYTES or size > len(blob) - 8:
        raise ValueError("Truncated or excessive JUCE XML block")
    xml = blob[8:8 + size]
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        raise ValueError("DTD/entity declarations are not supported")
    return xml, ET.fromstring(xml), blob[8 + size:]


def _fourcc(value: int) -> str:
    return int(value).to_bytes(4, "big", signed=False).decode("latin1")


def _safe_stem(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._") or "plugin"


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf8")


def _xml_tree(value: ET.Element) -> dict[str, Any]:
    record: dict[str, Any] = {"tag": value.tag, "attributes": dict(value.attrib)}
    if value.text and value.text.strip():
        record["text"] = value.text.strip()
    if len(value):
        record["children"] = [_xml_tree(child) for child in value]
    return record


def _vst_component(component: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
    settings: dict[str, Any] = {}
    files: dict[str, bytes] = {}
    # Kilohearts: LE version + ZIP length + a ZIP with its state.json.
    if len(component) >= 12 and component[8:12] == b"PK\x03\x04":
        version, size = struct.unpack_from("<II", component)
        if size != len(component) - 8:
            raise ValueError("Kilohearts ZIP size mismatch")
        with zipfile.ZipFile(io.BytesIO(component[8:])) as archive:
            candidates = [item for item in archive.infolist() if item.filename == "state.json"]
            if len(candidates) != 1 or candidates[0].file_size > MAX_STATE_BYTES:
                raise ValueError("Missing or excessive Kilohearts state.json")
            raw_json = archive.read(candidates[0])
        state = json.loads(raw_json)
        files["state.json"] = raw_json
        files["state.zip"] = component[8:]
        settings = {"encoding": "kilohearts-state-json", "container_version": version,
                    "state": state,
                    "parameter_units": "Raw stored values; units not asserted by this decoder."}
        return settings, files

    # JUCE's VST2-compatible VST3 component wrapper.
    if component.startswith(b"VstW"):
        if len(component) < 16:
            raise ValueError("Truncated VstW header")
        wrapper_size = struct.unpack_from(">I", component, 4)[0]
        bank_offset = 8 + wrapper_size
        if bank_offset > len(component) - 160:
            raise ValueError("Truncated VstW bank")
        bank = component[bank_offset:]
        if bank[:4] != b"CcnK" or bank[8:12] != b"FBCh":
            return {"encoding": "unknown-vstw", "note": "Exact component retained."}, files
        bank_length = struct.unpack_from(">I", bank, 4)[0] + 8
        chunk_size = struct.unpack_from(">I", bank, 156)[0]
        if bank_length != len(bank) or chunk_size != len(bank) - 160:
            raise ValueError("FXB length mismatch")
        chunk = bank[160:]
        effect_id = bank[16:20].decode("latin1")
        files["state.fxb"] = bank
        files["fxb-chunk.bin"] = chunk
        settings = {"encoding": "vstw-fxb", "effect_id": effect_id,
                    "fxb_version": struct.unpack_from(">I", bank, 12)[0],
                    "plugin_version_raw": struct.unpack_from(">I", bank, 20)[0]}
        if chunk.startswith(b"VC2!"):
            xml, root, trailing = vc2_xml(chunk)
            files["parameters.xml"] = xml
            settings["xml"] = _xml_tree(root)
            settings["display_values"] = dict(root.attrib)
            logical = root.find("logical")
            if logical is not None:
                settings["logical_values"] = dict(logical.attrib)
            info = root.find("info")
            if info is not None:
                settings["plugin_version"] = info.get("version")
            settings["opaque_xml_trailer_bytes"] = len(trailing)
        elif effect_id == "PvWr" and len(chunk) >= 12:
            settings["unnamed_float32_le_values"] = list(struct.unpack_from("<fff", chunk))
            settings["note"] = "These three raw float values have no verified parameter labels or units; exact FXB and component retained."
        return settings, files
    return {"encoding": "opaque-component", "note": "Exact payload retained; no parameter decoder available."}, files


def _waves_data(data: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Extract readable Waves preset XML plus exact nested state when present."""
    marker = b"<PresetChunkXMLTree"
    ending = b"</PresetChunkXMLTree>"
    start = data.find(marker)
    stop = data.find(ending, max(start, 0))
    if start < 0 or stop < 0:
        return {"encoding": "opaque-waves-xpst"}, {}
    xml = data[start:stop + len(ending)]
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        raise ValueError("DTD/entity declarations are not supported")
    root = ET.fromstring(xml)
    files = {"Waves-PresetChunk.xml": xml}
    presets = []
    for preset in root.findall("Preset"):
        entry: dict[str, Any] = {"attributes": dict(preset.attrib)}
        header = preset.find("PresetHeader")
        entry["header"] = {child.tag: child.text or "" for child in header} if header is not None else {}
        entry["setups"] = []
        for preset_data in preset.findall("PresetData"):
            setup = preset_data.get("Setup", "unnamed")
            item: dict[str, Any] = {"setup": setup, "parameter_blocks": [], "plugin_specific": []}
            for parameters in preset_data.findall("Parameters"):
                item["parameter_blocks"].append({"attributes": dict(parameters.attrib),
                                                  "unnamed_values": (parameters.text or "").split()})
            for extra in preset_data.findall("PluginSpecific"):
                tag = extra.get("TagName", "unnamed")
                value = extra.findtext("Data", "")
                datatype = extra.get("DataType")
                base = _safe_stem(setup + "-" + tag)
                detail: dict[str, Any] = {"attributes": dict(extra.attrib)}
                descriptors = extra.find("Descriptors")
                if descriptors is not None:
                    detail["descriptors"] = {node.get("Name", ""): node.text for node in descriptors}
                if datatype == "XMLObject":
                    raw = value.encode("utf8")
                    files[base + ".xml"] = raw
                    parsed = ET.fromstring(raw)
                    detail["xml_root"] = parsed.tag
                    detail["xml_child_count"] = len(parsed)
                    if len(raw) < 4096:
                        detail["xml"] = _xml_tree(parsed)
                    detail["artifact"] = base + ".xml"
                elif datatype == "CompressedBase64":
                    compressed = base64.b64decode("".join(value.split()), validate=True)
                    decompressor = zlib.decompressobj()
                    raw = decompressor.decompress(compressed, MAX_STATE_BYTES + 1)
                    if len(raw) > MAX_STATE_BYTES or not decompressor.eof:
                        raise ValueError("Excessive or incomplete compressed Waves data")
                    expected = extra.get("UncompressedSize")
                    if expected is not None and int(expected) != len(raw):
                        raise ValueError("Waves uncompressed size mismatch")
                    files[base + ".bin"] = raw
                    detail.update({"artifact": base + ".bin", "size": len(raw), "sha256": sha256(raw)})
                else:
                    detail["raw_text"] = value
                item["plugin_specific"].append(detail)
            entry["setups"].append(item)
        presets.append(entry)
    return {"encoding": "waves-preset-xml", "presets": presets,
            "note": "Numeric parameter vectors are preserved without inventing parameter names."}, files


def decode_plugin_state(blob: bytes, metadata: dict | None = None) -> dict[str, Any]:
    """Decode bytes into summary/settings plus exact binary artifacts."""
    if len(blob) > MAX_STATE_BYTES:
        raise ValueError("Plug-in state exceeds supported size")
    summary = {"metadata": dict(metadata or {}), "original_bytes": len(blob), "original_sha256": sha256(blob)}
    artifacts: dict[str, bytes] = {"original.bin": blob}
    components: dict[str, bytes] = {}
    settings: dict[str, Any] = {}
    if blob.startswith(b"VC2!"):
        xml, root, trailing = vc2_xml(blob)
        if root.tag != "VST3PluginState":
            raise ValueError("Unexpected JUCE state root " + root.tag)
        artifacts["VST3PluginState.xml"] = xml
        for child in root:
            if child.tag not in ("IComponent", "IEditController"):
                raise ValueError("Unknown VST3 state interface " + child.tag)
            if child.tag in components:
                raise ValueError("Duplicate VST3 state interface")
            raw = juce_from_base64(child.text or "")
            components[child.tag] = raw
            artifacts[child.tag + ".bin"] = raw
        if "IComponent" in components:
            settings, inner_files = _vst_component(components["IComponent"])
            artifacts.update(inner_files)
        summary.update({"container": "juce-vst3", "interfaces": {
            name: {"size": len(raw), "sha256": sha256(raw), "juce_roundtrip_verified": True}
            for name, raw in components.items()}, "xml_trailer_bytes": len(trailing)})
    elif blob.startswith(b"bplist") or blob.lstrip().startswith(b"<?xml"):
        state = plistlib.loads(blob)
        if not isinstance(state, dict):
            raise ValueError("Audio Unit state property list is not a dictionary")
        preset = plistlib.dumps(state, fmt=plistlib.FMT_XML, sort_keys=False)
        if plistlib.loads(preset) != state:
            raise ValueError("Audio Unit plist roundtrip mismatch")
        artifacts["state.aupreset"] = preset
        summary.update({"container": "audio-unit-property-list", "plist_roundtrip_verified": True,
                        "audio_unit_id": {key: {"integer": state[key], "fourcc": _fourcc(state[key])}
                                          for key in ("manufacturer", "type", "subtype") if key in state}})
        settings = {"plist_values": {key: value for key, value in state.items() if not isinstance(value, bytes)}}
        if isinstance(state.get("data"), bytes):
            artifacts["AudioUnit-data.bin"] = state["data"]
        if isinstance(state.get("Waves_XPst"), bytes):
            artifacts["Waves_XPst.bin"] = state["Waves_XPst"]
            waves, files = _waves_data(state["Waves_XPst"])
            settings["waves"] = waves
            artifacts.update(files)
    else:
        summary["container"] = "opaque"
        settings = {"note": "Exact original bytes retained; state format is unrecognized."}
    return {"summary": summary, "settings": settings, "artifacts": artifacts, "components": components}


def export_blob(blob: bytes, metadata: dict, output_directory: str | Path) -> dict:
    output = Path(output_directory)
    output.mkdir(parents=True, exist_ok=True)
    decoded = decode_plugin_state(blob, metadata)
    record = decoded["summary"]
    record["artifacts"] = {}
    for filename, data in decoded["artifacts"].items():
        (output / filename).write_bytes(data)
        record["artifacts"][filename] = {"size": len(data), "sha256": sha256(data)}
    (output / "settings.json").write_bytes(_json_bytes(decoded["settings"]))
    record["settings_file"] = "settings.json"
    (output / "manifest.json").write_bytes(_json_bytes(record))
    return record


def _write_inventory(manifest: dict, output: Path) -> None:
    lines = ["# Recovered plug-in state inventory", "", f"Source: `{manifest['source_kind']}`", "",
             "Available external state bytes are preserved. Decoded files expose the saved settings; restoring sound requires the same compatible plug-ins in the target host. Raw VST3 interface states are not complete VST3 preset files until a verified class ID is supplied.", "",
             "| Track / bus | Position | Plug-in | Saved bypass | State recovery |", "|---|---:|---|---|---|"]
    for record in manifest["plugins"]:
        meta = record["metadata"]
        lines.append("| " + " | ".join(str(x).replace("|", "\\|") for x in [meta.get("track_name", "?"),
            int(meta.get("effect_index", meta.get("external_plugin_index", 0))) + 1, meta.get("name", "?"), meta.get("bypass", "unknown"),
            record.get("container", "inline")]) + " |")
    lines += ["", "## Interpretation limits", "",
              "- TDR Nova: display attributes and high-precision logical values are both retained; the original XML includes full A/B, preset and undo data.",
              "- Kilohearts: the complete `state.json` is retained. Parameter values use their stored representation; this extractor does not claim all parameter units.",
              "- Wider: the exact FXB and VST3 component are retained. Three stored float values are exposed without unverified parameter labels.",
              "- Waves Audio Units: `state.aupreset` preserves every property-list value, including Waves Tune note/correction data. Extracted Waves parameter vectors have no verified names here.",
              "- Bypass is a host state and is separate from a plug-in's own internal bypass parameter.",
              "- Native CNP and CXF can represent different saves. Keep their recovered states separate.", ""]
    (output / "INVENTORY.md").write_text("\n".join(lines), encoding="utf8")
    (output / "manifest.json").write_bytes(_json_bytes(manifest))


def extract_cxf(archive, document, output: Path) -> dict:
    output.mkdir()
    manifest = {"schema": "next-plugin-recovery-1", "source_kind": "CXF",
                "source_name": Path(archive.filename).name, "plugins": []}
    plugin_members = {}
    for entry in archive.infolist():
        path = PurePosixPath(entry.filename)
        if path.parts[-3:-1] == ("Assets", "Plugins") and not entry.is_dir():
            if path.name in plugin_members:
                raise ValueError("Duplicate plug-in state " + path.name)
            plugin_members[path.name] = entry
    for track in document.get("auxChannels", []) + document.get("tracks", []):
        for index, effect in enumerate(track.get("effects", [])):
            metadata = dict(effect)
            metadata.update({"track_id": track["id"], "track_name": track["name"], "effect_index": index})
            stem = f"{track['id'].replace('-', '')}-{effect['uniqueId']}-{index}"
            folder = str(len(manifest["plugins"])) + "-" + _safe_stem(stem)[:140]
            filename = stem + ".bin"
            if effect.get("format") == "BandLab":
                sub = output / folder
                sub.mkdir(exist_ok=True)
                (sub / "settings.json").write_bytes(_json_bytes(effect.get("params", {})))
                record = {"metadata": metadata, "container": "bandlab-inline-json", "settings_file": "settings.json", "artifacts": {}}
                (sub / "manifest.json").write_bytes(_json_bytes(record))
            else:
                entry = plugin_members.get(filename)
                if entry is None:
                    record = {"metadata": metadata, "container": "missing",
                              "reason": "The CXF does not include this effect state."}
                    (output / folder).mkdir()
                    (output / folder / "manifest.json").write_bytes(_json_bytes(record))
                elif entry.file_size > MAX_STATE_BYTES:
                    raise ValueError("Excessive plug-in state " + filename)
                else:
                    blob = archive.read(entry)
                    try:
                        record = export_blob(blob, metadata, output / folder)
                    except (ValueError, TypeError, KeyError, OverflowError, ET.ParseError,
                            plistlib.InvalidFileException, zipfile.BadZipFile, struct.error, zlib.error):
                        record = {"metadata": metadata, "container": "unsupported",
                                  "original_sha256": sha256(blob),
                                  "reason": "Unknown plug-in data. Original bytes saved."}
                        (output / folder / "original.bin").write_bytes(blob)
                        (output / folder / "manifest.json").write_bytes(_json_bytes(record))
            record["directory"] = folder
            manifest["plugins"].append(record)
    _write_inventory(manifest, output)
    return manifest
