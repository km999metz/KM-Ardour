#!/usr/bin/env python3
"""Verify and execute the exact cross-built package on native Apple Silicon.

No bundle edits, re-signing, production compilation, private sessions, audio
hardware, third-party plugins, or desktop permission changes are performed.
"""
import argparse
import datetime
import hashlib
import json
import os
import platform
import plistlib
import signal
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from zipfile import ZipFile


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--package-dir", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--logs", type=Path, required=True)
    parser.add_argument("--plugin-history-driver", type=Path, required=True)
    args = parser.parse_args()
    logs = args.logs.resolve()
    logs.mkdir(parents=True, exist_ok=True)
    report = {
        "passed": False,
        "source_revision": args.revision,
        "version": args.version,
        "host": {"architecture": platform.machine(), "macos": platform.mac_ver()[0]},
        "started_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "bundle_modified_or_resigned": False,
        "checks": {},
        "limitations": [
            "No hardware audio, user session, or third-party plugin was tested.",
            "Native panel checks cover public chooser API integration, not every Ardour workflow.",
            "Core plugin-history restoration is tested with bundled plugins; native plugin editor gestures still require interactive checks.",
            "This runner's macOS version does not cover every supported version.",
        ],
    }
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("DYLD_") and key not in ("GITHUB_TOKEN", "GH_TOKEN")}
    env.update(LC_ALL="C", LANG="C", LANGUAGE="C")

    def check(name, command, timeout=60):
        entry = report["checks"][name] = {"passed": False}
        log = logs / (name + ".log")
        with log.open("wb") as output:
            process = subprocess.Popen([str(part) for part in command], env=env,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                start_new_session=True)
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                if name == "native-file-panels":
                    # A main-thread AppKit call can prevent the driver's own
                    # timer from firing. Capture that thread before stopping
                    # this test process; do not synthesize an acceptance result.
                    try:
                        sampled = subprocess.run(
                            ["/usr/bin/sample", str(process.pid), "2", "-file",
                             str(logs / "native-file-panels.sample.txt")],
                            env=env, stdin=subprocess.DEVNULL, stdout=output,
                            stderr=subprocess.STDOUT, timeout=10, check=False)
                        entry["sample_exit_code"] = sampled.returncode
                    except (OSError, subprocess.TimeoutExpired) as error:
                        entry["sample_error"] = str(error)
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)
                entry["timed_out"] = True
                raise RuntimeError(name + " exceeded its time limit") from None
        entry.update(exit_code=process.returncode, passed=process.returncode == 0)
        if process.returncode:
            raise RuntimeError(name + " failed; see " + log.name)
        return log.read_text(errors="replace")

    try:
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            raise RuntimeError("This check requires native Apple Silicon macOS")
        filename = "KM-Ardour-" + args.version + "-macOS-arm64.zip"
        archive = (args.package_dir / filename).resolve()
        expected, named = Path(str(archive) + ".sha256").read_text().strip().split(maxsplit=1)
        if named.lstrip("*") != filename or sha256(archive) != expected:
            raise RuntimeError("The package did not match its SHA256 checksum")
        report["package_sha256"] = expected
        report["checks"]["package-checksum"] = {"passed": True}
        with ZipFile(archive) as zipped:
            for item in zipped.infolist():
                path = PurePosixPath(item.filename)
                if path.is_absolute() or ".." in path.parts or "\\" in item.filename:
                    raise RuntimeError("Unsafe ZIP member")
        with tempfile.TemporaryDirectory(prefix="km-native-check-") as temporary:
            work = Path(temporary)
            extracted = work / "extracted"
            check("extract", ["/usr/bin/ditto", "-x", "-k", archive, extracted], 90)
            app = extracted / "KM-Ardour" / ("KM Ardour " + args.version + ".app")
            contents = app / "Contents"
            info = plistlib.loads((contents / "Info.plist").read_bytes())
            metadata = json.loads((contents / "Resources/km-build.json").read_text())
            if (info.get("CFBundleIdentifier") != "com.km999metz.kmardour"
                    or info.get("CFBundleVersion") != args.version
                    or metadata.get("source_revision") != args.revision):
                raise RuntimeError("Packaged source/version identity mismatch")
            report["checks"]["package-identity"] = {"passed": True, "app": app.name}
            check("codesign-before", ["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", app])
            env.update({
                "PATH": str(contents / "MacOS") + ":/usr/bin:/bin:/usr/sbin:/sbin",
                "ARDOUR_DATA_PATH": str(contents / "Resources"),
                "ARDOUR_CONFIG_PATH": str(contents / "Resources"),
                "ARDOUR_DLL_PATH": str(contents / "lib"),
                "VAMP_PATH": str(contents / "lib"),
                "SUIL_MODULE_DIR": str(contents / "lib"),
            })
            version = check("app-launch", [contents / "MacOS/KMArdour", "--version"])
            if "9.10" not in version:
                raise RuntimeError("Application did not report the expected upstream version")
            session = work / "NativeCheck"
            check("dummy-session", [contents / "MacOS/kmardour9-new_empty_session",
                                    "-s", "48000", session, "NativeCheck"], 90)
            state = ET.parse(session / "NativeCheck.ardour").getroot()
            if state.tag != "Session" or state.get("sample-rate") != "48000":
                raise RuntimeError("Dummy backend did not create a valid 48 kHz session")
            history_driver = args.plugin_history_driver.resolve()
            history_driver.chmod(0o755)
            # The test driver is separate from the delivered bundle. Its
            # unrelocated build-time dependencies resolve to this exact app's
            # dylibs; the app itself is never changed to run the test.
            env["DYLD_LIBRARY_PATH"] = str(contents / "lib")
            env["LV2_PATH"] = str(contents / "lib/LV2")
            check("plugin-history", [history_driver, work / "PluginHistory"], 110)
            env.pop("DYLD_LIBRARY_PATH", None)
            env.pop("LV2_PATH", None)
            driver = work / "native-file-panels"
            check("compile-panel-test-driver", ["/usr/bin/xcrun", "clang", "-fno-objc-arc",
                "-framework", "Cocoa", "-framework", "ApplicationServices",
                Path(__file__).with_name("native_file_panels.m").resolve(),
                "-o", driver])
            fixture = work / "chooser files"
            fixture.mkdir()
            (fixture / "existing.wav").write_bytes(b"Native chooser selection fixture\n")
            check("native-file-panels", [driver, contents / "lib/libytk.dylib", fixture], 65)
            check("codesign-after", ["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", app])
            report["passed"] = True
    except Exception as error:
        report["error"] = str(error)
    finally:
        report["finished_utc"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        (logs / "native-check-report.json").write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as output:
                output.write("## KM Ardour native package checks\n\n")
                output.write("Result: " + ("passed" if report["passed"] else "failed") + "\n\n")
                for name, result in report["checks"].items():
                    output.write("- " + name + ": " + ("passed" if result["passed"] else "failed") + "\n")
                output.write("\n" + "\n".join(report["limitations"]) + "\n")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
