#!/usr/bin/env python3
"""Run Ardour's pinned Intel-to-ARM dependency recipe with verified inputs.

The upstream sources and patches stay intact. This adapter replaces download
transport, unsafe global cleanup, and stage orchestration, and records narrow
host compatibility adjustments. Successful stages are resumable;
compiler/SDK/global-recipe changes cannot reuse an old prefix.
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import posixpath
import re
import shlex
import subprocess
import sys
import tarfile
from typing import Any
from urllib.parse import urlsplit


UPSTREAM_URL = "git://git.ardour.org/ardour/ardour-build-tools.git"
UPSTREAM_COMMIT = "3cbf14d1c2c556f327534141c848ff63460df91f"
UPSTREAM_SCRIPT_SHA256 = "09c037f6b899a261303c1dc578ae6670799f2d796c1edbce2b68b1e9811e220b"
SCHEMA = 1
ROOT_MARKER = ".km-official-stack.json"
BOOTSTRAP_BOUNDARY = "# tools to build tools\n"
FINAL_BOUNDARY = "# fix-up circular dependency.\n"
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+\-]*\Z")

# Add only adjustments justified by an observed compiler/build failure. Each
# entry is keyed by the stable stage ID and contains (old, new, reason) tuples.
# A change here invalidates that stage and its dependants, not earlier stages.
STAGE_ADJUSTMENTS: dict[str, list[tuple[str, str, str]]] = {
    '046-cairo-1.16.0': [(
        '--enable-interpreter=no --enable-script=no',
        '--enable-interpreter=no --enable-script=no '
        '--enable-xlib=no --enable-quartz=yes --enable-xcb=no',
        'Use the macOS CAIRO_CONF from the same pinned upstream build-stack; '
        'the hosted Mac has Intel X11 headers/libraries in /usr/local that '
        'the cross recipe otherwise auto-detects.',
    )],
    '052-pango-1.42.4': [(
        'autoconfbuild --with-included-modules=yes --enable-introspection=no --disable-doc-cross-references',
        'LIBS="${LIBS:+$LIBS }-framework CoreFoundation" '
        'autoconfbuild --with-included-modules=yes --enable-introspection=no --disable-doc-cross-references',
        'Link the Apple framework used by pango-language.c directly into '
        'libpango; the upstream Makefile only adds it to libpangocairo.',
    )],
    '071-rubberband-3.3.0': [(
        'cp $this_script_dir/rb-wscript ./wscript\nwafbuild',
        r'''cp $this_script_dir/rb-wscript ./wscript
"${BLDDEP}/bin/python" - <<'KM_RUBBERBAND_VERSION'
import re

with open('rubberband/RubberBandStretcher.h', 'r') as source:
    versions = re.findall(r'^#define\s+RUBBERBAND_VERSION\s+"([^"]+)"\s*$',
                          source.read(), re.M)
if versions != ['3.3.0']:
    raise SystemExit('Expected exactly RUBBERBAND_VERSION 3.3.0, got %r' % versions)
with open('wscript', 'r') as source:
    script = source.read()
old = "dict = {'PREFIX' : bld.env.PREFIX }"
if script.count(old) != 1:
    raise SystemExit('Expected exactly one pinned Rubber Band substitution dictionary')
new = "dct = {'PREFIX' : bld.env.PREFIX, 'VERSION' : %r }" % versions[0]
with open('wscript', 'w') as output:
    output.write(script.replace(old, new, 1))
KM_RUBBERBAND_VERSION
wafbuild''',
        'Populate rubberband.pc VERSION from the verified 3.3.0 source header; '
        'the pinned rb-wscript uses dict instead of Waf\'s dct and omits VERSION. Only the '
        'copied local metadata substitution dictionary changes.',
    )],
}


class BuildError(RuntimeError):
    pass


@dataclass(frozen=True)
class Stage:
    name: str
    body: str
    source_filename: str | None = None
    adjustments: tuple[str, ...] = ()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text)
    temporary.replace(path)


def run_output(command: list[str], *, env: dict[str, str] | None = None, cwd: Path | None = None) -> str:
    completed = subprocess.run(command, env=env, cwd=cwd, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if completed.returncode:
        raise BuildError(f"Command failed ({completed.returncode}): {shlex.join(command)}\n{completed.stdout}")
    return completed.stdout.strip()


def literal_source(line: str) -> tuple[str, str]:
    """Read a known top-level src/download invocation, not a shell expression."""
    words = shlex.split(line, comments=True)
    if words[0] == "src" and len(words) in (4, 5):
        filename = words[1] + (words[4] if len(words) == 5 else "") + "." + words[2]
        label = words[1]
    elif words[0] == "download" and len(words) == 3:
        filename, label = words[1], words[1]
    else:
        raise BuildError(f"Unexpected upstream source invocation: {line.rstrip()}")
    if not SAFE_NAME.fullmatch(filename) or not SAFE_NAME.fullmatch(label):
        raise BuildError(f"Nonliteral or unsafe upstream source filename: {filename}")
    return filename, label


def split_stages(script: str) -> tuple[str, list[Stage]]:
    """Split the pinned script at top-level package boundaries, preserving bodies."""
    if script.count(BOOTSTRAP_BOUNDARY) != 1 or script.count(FINAL_BOUNDARY) != 1:
        raise BuildError("The upstream script does not have the expected recipe boundaries")
    start = script.index(BOOTSTRAP_BOUNDARY) + len(BOOTSTRAP_BOUNDARY)
    final = script.index(FINAL_BOUNDARY, start)
    prefix, body, epilogue = script[:start], script[start:final], script[final:]
    boundaries: list[tuple[int, str, str]] = []
    offset = 0
    heredoc: str | None = None
    strip_tabs = False
    # All actual upstream heredocs have a literal delimiter. Tracking them also
    # prevents a future patch containing a line beginning "src" being split.
    for line in body.splitlines(keepends=True):
        if heredoc is not None:
            candidate = line.rstrip("\r\n")
            if (candidate.lstrip("\t") if strip_tabs else candidate) == heredoc:
                heredoc = None
        else:
            if re.match(r"^(?:src|download)\s", line):
                filename, label = literal_source(line)
                boundaries.append((offset, filename, label))
            if not line.lstrip().startswith("#"):
                match = re.search(r"<<(-?)\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", line)
                if match:
                    strip_tabs, heredoc = bool(match.group(1)), match.group(2)
        offset += len(line)
    if heredoc is not None or not boundaries:
        raise BuildError("Unterminated heredoc or missing upstream package stages")
    prefix += body[:boundaries[0][0]]
    stages = []
    for index, (position, filename, label) in enumerate(boundaries):
        end = boundaries[index + 1][0] if index + 1 < len(boundaries) else len(body)
        name = f"{index + 1:03d}-{label}"
        stages.append(Stage(name, body[position:end], filename))
    stages.append(Stage(f"{len(stages) + 1:03d}-finalize", epilogue))
    return prefix, stages


def adjusted_stages(stages: list[Stage]) -> list[Stage]:
    unknown = set(STAGE_ADJUSTMENTS) - {stage.name for stage in stages}
    if unknown:
        raise BuildError(f"Compatibility adjustments refer to unknown stages: {sorted(unknown)}")
    result = []
    for stage in stages:
        body, reasons = stage.body, []
        for old, new, reason in STAGE_ADJUSTMENTS.get(stage.name, []):
            if body.count(old) != 1:
                raise BuildError(f"Adjustment no longer matches exactly once: {stage.name}: {reason}")
            body = body.replace(old, new, 1)
            reasons.append(reason)
        # Upstream explicitly masks the b2 exit code. Require the expected
        # installed products before declaring this stage complete.
        if stage.source_filename == "boost_1_68_0.tar.bz2":
            body += '\ntest -f "$PREFIX/include/boost/version.hpp"\n'
            body += 'test -f "$PREFIX/lib/libboost_atomic.dylib"\n'
            body += 'test -f "$PREFIX/lib/libboost_exception.a"\n'
        result.append(replace(stage, body=body, adjustments=tuple(reasons)))
    return result


def read_manifest(path: Path, required: set[str]) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text())
    entries = data.get("sources") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        raise BuildError("Source manifest must be an array or an object containing sources[]")
    result = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise BuildError("Each source manifest entry must be an object")
        name = entry.get("filename", "")
        checksum = entry.get("sha256", "")
        size = entry.get("size")
        if (not isinstance(name, str) or not SAFE_NAME.fullmatch(name)
                or not isinstance(checksum, str) or not re.fullmatch(r"[0-9a-f]{64}", checksum)
                or isinstance(size, bool) or not isinstance(size, int) or size <= 0
                or urlsplit(entry.get("url", "")).scheme != "https"):
            raise BuildError(f"Invalid source manifest entry: {name!r}")
        if name in result:
            raise BuildError(f"Duplicate source manifest filename: {name}")
        result[name] = entry
    if set(result) != required:
        raise BuildError(f"Manifest differs from the pinned recipe; missing={sorted(required - set(result))}, "
                         f"unexpected={sorted(set(result) - required)}")
    return result


def validate_archive(path: Path) -> None:
    """Reject archive paths/link targets escaping the extraction directory."""
    if path.name == "ladspa.h":
        return
    try:
        with tarfile.open(path, "r:*") as archive:
            for member in archive:
                name = member.name
                normalized = posixpath.normpath(name)
                if name.startswith("/") or normalized == ".." or normalized.startswith("../"):
                    raise BuildError(f"Unsafe archive member in {path.name}: {name}")
                if member.isdev() or member.isfifo():
                    raise BuildError(f"Special device member in {path.name}: {name}")
                if member.issym() or member.islnk():
                    target = member.linkname
                    joined = posixpath.normpath(posixpath.join(posixpath.dirname(name), target)
                                               if member.issym() else target)
                    if target.startswith("/") or joined == ".." or joined.startswith("../"):
                        raise BuildError(f"Unsafe archive link in {path.name}: {name} -> {target}")
    except (tarfile.TarError, OSError) as error:
        raise BuildError(f"Cannot validate source archive {path.name}: {error}") from error


def verify_cache(cache: Path, manifest: dict[str, dict[str, Any]]) -> None:
    for filename, source in sorted(manifest.items()):
        path = cache / filename
        if path.is_symlink() or not path.is_file():
            raise BuildError(f"Missing or symlinked source cache file: {path}")
        if path.stat().st_size != source["size"] or sha256_file(path) != source["sha256"]:
            raise BuildError(f"Source cache checksum/size mismatch: {path}")
        validate_archive(path)
    print(f"Verified {len(manifest)} pinned source files and archive paths", flush=True)


def ensure_checkout(path: Path, env: dict[str, str]) -> tuple[str, str]:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        run_output(["/usr/bin/git", "clone", "--no-checkout", UPSTREAM_URL, str(path)], env=env)
        run_output(["/usr/bin/git", "-C", str(path), "checkout", "--detach", UPSTREAM_COMMIT], env=env)
    actual = run_output(["/usr/bin/git", "-C", str(path), "rev-parse", "HEAD"], env=env)
    if actual != UPSTREAM_COMMIT:
        raise BuildError(f"Build-tools checkout is {actual}, expected {UPSTREAM_COMMIT}")
    dirty = run_output(["/usr/bin/git", "-C", str(path), "status", "--porcelain", "--untracked-files=all"], env=env)
    if dirty:
        raise BuildError(f"Build-tools checkout is not pristine:\n{dirty}")
    source = path / "x-applearm.sh"
    if source.is_symlink() or sha256_file(source) != UPSTREAM_SCRIPT_SHA256:
        raise BuildError("Pinned x-applearm.sh SHA-256 does not match the reviewed source")
    return source.read_text(), run_output(
        ["/usr/bin/git", "-C", str(path), "log", "-n", "1", "--format=%H", "--", "x-applearm.sh"], env=env)


DOWNLOAD_ORIGINAL = '''function download {
echo "--- Downloading.. $2"
test -f "${SRCDIR}/${1}" || curl -k -L -o "${SRCDIR}/${1}" $2
}'''

DOWNLOAD_CHECKED = r'''function download {
    case "$1" in
        ""|*[!A-Za-z0-9._+-]*) echo "Invalid cache filename: $1" >&2; exit 1 ;;
    esac
    test -f "${KM_CACHE_CHECKS}/${1}.sha256"
    test -f "${SRCDIR}/${1}" && test ! -L "${SRCDIR}/${1}"
    ( cd "${SRCDIR}" && /usr/bin/shasum -a 256 -c "${KM_CACHE_CHECKS}/${1}.sha256" >/dev/null )
}'''

STAGE_HELPERS = r'''
# KM orchestration: recipe commands below are unchanged apart from documented
# per-stage adjustments. Keep shell state (notably PYVERS) when stages resume.
set -Ee -o pipefail
PYVERS=2.7
KM_CURRENT_STAGE=initialization
trap 'km_status=$?; printf "KM_STAGE FAILED %s line=%s status=%s\n" "$KM_CURRENT_STAGE" "$LINENO" "$km_status" >&2; exit "$km_status"' ERR

function km_should_run {
    local checkpoint="${KM_CHECKPOINTS}/${1}.done"
    if test -f "$checkpoint" && test "$(cat "$checkpoint")" = "$2"; then
        printf 'KM_STAGE RESUME %s\n' "$1"
        return 1
    fi
    return 0
}

function km_begin_stage {
    KM_CURRENT_STAGE="$1"
    KM_STAGE_STARTED=$SECONDS
    rm -f "${KM_CHECKPOINTS}/${1}.done"
    hash -r
    printf 'KM_STAGE START %s\n' "$1"
}

function km_complete_stage {
    local checkpoint="${KM_CHECKPOINTS}/${1}.done"
    printf '%s\n' "$2" > "${checkpoint}.tmp"
    mv "${checkpoint}.tmp" "$checkpoint"
    printf 'KM_STAGE DONE %s seconds=%s\n' "$1" "$((SECONDS - KM_STAGE_STARTED))"
}
'''


def amend_prelude(prelude: str) -> str:
    if prelude.count(DOWNLOAD_ORIGINAL) != 1:
        raise BuildError("Upstream downloader does not match reviewed source")
    prelude = prelude.replace(DOWNLOAD_ORIGINAL, DOWNLOAD_CHECKED, 1)
    lines = prelude.splitlines(keepends=True)
    location_lines = [index for index, line in enumerate(lines) if line.startswith('pushd "') and "this_script_dir=" in line]
    if len(location_lines) != 1:
        raise BuildError("Upstream script-directory detection changed")
    lines[location_lines[0]] = 'this_script_dir="${KM_UPSTREAM_SOURCE}"\n'
    prelude = "".join(lines)
    cleanup = "rm -rf ${PREFIX}\nrm -rf ${BUILDD}\nrm -rf ${BLDDEP}\n"
    if prelude.count(cleanup) != 1:
        raise BuildError("Upstream global cleanup does not match reviewed source")
    prelude = prelude.replace(cleanup, "# KM: prefix ownership was checked; completed stages are preserved.\n", 1)
    return prelude + STAGE_HELPERS


def stage_plan(stages: list[Stage], identity: str, manifest: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    chain = identity
    plan = []
    for stage in stages:
        source = manifest[stage.source_filename] if stage.source_filename else None
        inputs = {"previous": chain, "name": stage.name, "body": stage.body,
                  "adjustments": stage.adjustments,
                  "source": ({"filename": stage.source_filename, "sha256": source["sha256"],
                              "size": source["size"]} if source else None)}
        chain = digest(inputs)
        plan.append({"name": stage.name, "digest": chain, "source_filename": stage.source_filename,
                     "adjustments": list(stage.adjustments)})
    return plan


def render_script(prelude: str, stages: list[Stage], plan: list[dict[str, Any]]) -> str:
    result = [prelude]
    for stage, record in zip(stages, plan, strict=True):
        name, checksum = shlex.quote(stage.name), shlex.quote(record["digest"])
        result += [f"\nif km_should_run {name} {checksum}; then\n",
                   f"km_begin_stage {name}\n", stage.body.rstrip() + "\n",
                   # A failed left-hand command in a final && list does not
                   # trigger errexit. Preserve and explicitly check its status.
                   "km_recipe_status=$?\n",
                   'if test "$km_recipe_status" -ne 0; then exit "$km_recipe_status"; fi\n',
                   f"km_complete_stage {name} {checksum}\nfi\n"]
    return "".join(result)


def safe_path(value: str, label: str) -> Path:
    path = Path(value).expanduser().absolute()
    if any(character.isspace() for character in str(path)) or "\x00" in str(path):
        raise BuildError(f"{label} must not contain whitespace: upstream recipes do not quote all paths")
    return path


def prepare_root(root: Path, identity_data: dict[str, Any]) -> str:
    if root.is_symlink() or root.name != "km-official-stack" or root.parent.resolve() != Path("/tmp").resolve():
        raise BuildError("Build root must be the nonsymlink directory /tmp/km-official-stack")
    identity = digest(identity_data)
    marker = root / ROOT_MARKER
    expected = {"schema": SCHEMA, "owner": "KM Ardour official dependency stack",
                "root": str(root), "identity": identity, "configuration": identity_data}
    if root.exists():
        if not root.is_dir():
            raise BuildError(f"Build root is not a directory: {root}")
        if not marker.is_file() or marker.is_symlink():
            if any(root.iterdir()):
                raise BuildError(f"Refusing an existing unmarked build directory: {root}")
        else:
            stored = json.loads(marker.read_text())
            if stored != expected:
                changed = sorted(key for key in set(stored.get("configuration", {})) | set(identity_data)
                                 if stored.get("configuration", {}).get(key) != identity_data.get(key))
                raise BuildError("Cached stack belongs to a different build configuration; "
                                 f"do not reuse this cache (changed: {', '.join(changed) or 'marker identity'}).")
            if any((root / ".checkpoints").glob("*.done")):
                for relative in ("gtk/inst", "gtk/tool"):
                    if not (root / relative).is_dir():
                        raise BuildError(f"Checkpoint cache is incomplete: {root / relative} is missing")
    root.mkdir(parents=True, exist_ok=True)
    for relative in ("gtk", "gtk/inst", "gtk/tool", "gtk/src", ".checkpoints"):
        directory = root / relative
        if directory.is_symlink():
            raise BuildError(f"Build directory must not be a symlink: {directory}")
        directory.mkdir(exist_ok=True)
    atomic_text(marker, json.dumps(expected, indent=2, sort_keys=True) + "\n")
    return identity


def toolchain_environment() -> tuple[dict[str, str], dict[str, Any]]:
    if platform.system() != "Darwin" or platform.machine() != "x86_64":
        raise BuildError("The pinned official ARM recipe requires an Intel macOS host")
    env = os.environ.copy()
    for variable in ("CC", "CXX", "CPP", "CFLAGS", "CXXFLAGS", "CPPFLAGS", "LDFLAGS",
                     "CPATH", "C_INCLUDE_PATH", "CPLUS_INCLUDE_PATH", "LIBRARY_PATH",
                     "PKG_CONFIG", "PKG_CONFIG_PATH", "PKG_CONFIG_LIBDIR", "PKG_CONFIG_SYSROOT_DIR",
                     "PYTHON", "PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "CONDA_PREFIX",
                     "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH",
                     "LD_LIBRARY_PATH", "BASH_ENV", "ENV", "MFLAGS", "MAKEFLAGS", "ARCHFLAGS"):
        env.pop(variable, None)
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    env["CONFIG_SITE"] = "/dev/null"
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    env["MACOSX_DEPLOYMENT_TARGET"] = "11.0"
    compiler = run_output(["/usr/bin/xcrun", "--find", "clang"], env=env)
    cxx = run_output(["/usr/bin/xcrun", "--find", "clang++"], env=env)
    sdk = run_output(["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-path"], env=env)
    env.update(CC=compiler, CXX=cxx, SDKROOT=sdk)
    compiler_version = run_output([compiler, "--version"], env=env)
    sdk_version = run_output(["/usr/bin/xcrun", "--sdk", "macosx", "--show-sdk-version"], env=env)
    if env.get('KM_APPLE_CLT') == '1':
        manifest = json.loads(Path(__file__).with_name('apple-clt13.json').read_text())
        developer = Path(env['DEVELOPER_DIR']).resolve()
        if (compiler_version.splitlines()[0] != manifest['expected_clang']
                or sdk_version != manifest['expected_sdk_version']
                or Path(compiler).resolve() != (developer / 'usr/bin/clang').resolve()
                or Path(sdk).resolve() != (developer / 'SDKs' / manifest['expected_sdk_directory']).resolve()):
            raise BuildError('The selected Apple CLT compiler/SDK does not match the verified reference')
        # xcodebuild intentionally does not run with a CommandLineTools-only
        # developer directory. The package identity is pinned and probed instead.
        xcode = manifest['name'] + ' (' + manifest['package_version'] + ')'
    else:
        xcode = run_output(["/usr/bin/xcodebuild", "-version"], env=env)
    identity = {
        "host_architecture": platform.machine(),
        "macos": run_output(["/usr/bin/sw_vers"], env=env),
        "xcode": xcode,
        "compiler": compiler,
        "compiler_version": compiler_version,
        "compiler_sha256": sha256_file(Path(compiler)),
        "cxx": cxx,
        "cxx_version": run_output([cxx, "--version"], env=env),
        "sdk_path": sdk,
        "sdk_version": sdk_version,
        "deployment_target": "11.0",
        "stack_cflags": "-O2 -g",
        "host_path": env["PATH"],
        "config_site": env["CONFIG_SITE"],
    }
    return env, identity


def execute(script: Path, log: Path, env: dict[str, str], cwd: Path) -> int:
    tail: deque[str] = deque(maxlen=60)
    with log.open("w") as output:
        process = subprocess.Popen(["/bin/bash", str(script)], cwd=cwd, env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding="utf-8", errors="replace", bufsize=1)
        assert process.stdout is not None
        for line in process.stdout:
            output.write(line)
            output.flush()
            tail.append(line)
            if line.startswith("KM_STAGE "):
                print(line.rstrip(), flush=True)
        status = process.wait()
    if status:
        print(f"Official stack build failed with status {status}; last output follows:\n", file=sys.stderr)
        print("".join(tail), file=sys.stderr, end="")
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-checkout", required=True, help="Pristine pinned build-tools Git checkout; cloned if absent")
    parser.add_argument("--source-cache", required=True, help="Complete externally prefetched source cache")
    parser.add_argument("--manifest", default=str(Path(__file__).with_name("official-stack-sources.json")))
    parser.add_argument("--root", default="/tmp/km-official-stack")
    parser.add_argument("--logs", default="km-build-logs")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args(argv)
    if not 1 <= args.jobs <= 32:
        raise BuildError("--jobs must be between 1 and 32")
    checkout = safe_path(args.source_checkout, "Source checkout")
    cache = safe_path(args.source_cache, "Source cache")
    root = safe_path(args.root, "Build root")
    logs = safe_path(args.logs, "Logs")
    if root.resolve() in cache.resolve().parents or cache.resolve() == root.resolve():
        raise BuildError("Source cache must be outside the resumable build root")
    if root.resolve() in checkout.resolve().parents or checkout.resolve() == root.resolve():
        raise BuildError("Build-tools checkout must be outside the resumable build root")
    env, toolchain = toolchain_environment()
    original, script_commit = ensure_checkout(checkout, env)
    prelude, stages = split_stages(original)
    if len(stages) != 75 or len({stage.source_filename for stage in stages if stage.source_filename}) != 68:
        raise BuildError("Unexpected package/stage count in pinned upstream script")
    stages = adjusted_stages(stages)
    manifest_path = Path(args.manifest).resolve()
    manifest = read_manifest(manifest_path, {stage.source_filename for stage in stages if stage.source_filename})
    verify_cache(cache, manifest)
    prelude = amend_prelude(prelude)
    identity_data = {"schema": SCHEMA, "upstream_commit": UPSTREAM_COMMIT,
                     "upstream_script_sha256": UPSTREAM_SCRIPT_SHA256,
                     "shared_prelude_sha256": hashlib.sha256(prelude.encode()).hexdigest(),
                     "toolchain": toolchain, "root": str(root)}
    identity = prepare_root(root, identity_data)
    plan = stage_plan(stages, identity, manifest)
    logs.mkdir(parents=True, exist_ok=True)
    checks = logs / "official-source-checks"
    checks.mkdir(exist_ok=True)
    for filename, source in manifest.items():
        atomic_text(checks / (filename + ".sha256"), f"{source['sha256']}  {filename}\n")
    script = logs / "x-applearm.resumable.sh"
    atomic_text(script, render_script(prelude, stages, plan))
    run_output(["/bin/bash", "-n", str(script)], env=env)
    atomic_text(logs / "official-stack-plan.json", json.dumps(plan, indent=2) + "\n")
    timestamp = datetime.now(timezone.utc).isoformat()
    provenance = {"started_utc": timestamp, "status": "running", "identity": identity,
                  "configuration": identity_data, "upstream_url": UPSTREAM_URL,
                  "upstream_script_last_commit": script_commit,
                  "manifest_sha256": sha256_file(manifest_path), "sources": list(manifest.values()),
                  "amended_script_sha256": sha256_file(script), "jobs": args.jobs,
                  "adjustments": {stage.name: list(stage.adjustments) for stage in stages if stage.adjustments},
                  "compiler_matches_published_reference": toolchain['compiler_version'].splitlines()[0] ==
                      'Apple clang version 13.0.0 (clang-1300.0.29.30)',
                  "host_matches_published_reference": False,
                  "reference_scope": "Published post-9.10 ARM nightly; compiler/SDK and host identities are recorded separately"}
    provenance_path = logs / "official-stack-provenance.json"
    atomic_text(provenance_path, json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    env.update(BUILDROOT=str(root), PREFIX=str(root / "gtk/inst"), BLDDEP=str(root / "gtk/tool"),
               BUILDD=str(root / "gtk/src"), SRCDIR=str(cache), CONCURRENCY=f"-j{args.jobs}",
               MAKEFLAGS=f"-j{args.jobs}", STACKCFLAGS="-O2 -g", KM_UPSTREAM_SOURCE=str(checkout),
               KM_CACHE_CHECKS=str(checks), KM_CHECKPOINTS=str(root / ".checkpoints"))
    status = execute(script, logs / "official-stack-build.log", env, root)
    provenance.update(status="complete" if status == 0 else "failed", exit_status=status,
                      finished_utc=datetime.now(timezone.utc).isoformat())
    atomic_text(provenance_path, json.dumps(provenance, indent=2, sort_keys=True) + "\n")
    if status == 0:
        if (root / "gtk/.vers").read_text().strip() != script_commit:
            raise BuildError("Completed stack has an incorrect upstream .vers marker")
        atomic_text(root / ".complete", plan[-1]["digest"] + "\n")
        print(f"Official dependency recipe complete: {root / 'gtk/inst'}", flush=True)
    return status


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (BuildError, OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
