#!/usr/bin/env python3
"""Run bounded load/session checks for the native Intel macOS development build.

This does not test the GUI, real audio hardware, or an Apple Silicon executable.
The upstream development wrapper supplies the build-tree library/resource paths.
"""

import json
import os
import platform
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path


def main():
    if platform.system() != "Darwin" or platform.machine() != "x86_64":
        raise RuntimeError("This smoke check requires a native x86_64 Mac host")

    root = Path(__file__).resolve().parents[2]
    logs = Path(os.environ.get("KM_LOG_DIR", root / "km-build-logs")).resolve()
    logs.mkdir(parents=True, exist_ok=True)
    environment = {
        key: value for key, value in os.environ.items()
        if not key.startswith("DYLD_")
    }
    environment.pop("ARDOUR_BUNDLED", None)
    environment.pop("ARDOUR_LOGGING", None)

    results = {
        "architecture": "x86_64",
        "app_version_load": "not_run",
        "dummy_session_48000": "not_run",
        "gui_tested": False,
        "hardware_audio_tested": False,
        "apple_silicon_runtime_tested": False,
    }

    def check(name, command, timeout=60):
        output = logs / (name + ".log")
        with output.open("w") as stream:
            subprocess.run(
                command, cwd=root, env=environment,
                stdout=stream, stderr=subprocess.STDOUT,
                timeout=timeout, check=True,
            )
        return output.read_text(errors="replace")

    try:
        results["app_version_load"] = "failed"
        version = check(
            "intel-app-version",
            ["/bin/sh", str(root / "gtk2_ardour/ardev"), "--version"],
        )
        if "KM Ardour" not in version or "9.10" not in version:
            raise RuntimeError("Unexpected application identity/version: " + version)
        results["app_version_load"] = "passed"

        results["dummy_session_48000"] = "failed"
        with tempfile.TemporaryDirectory(
            prefix="km-intel-smoke-", dir=os.environ.get("RUNNER_TEMP")
        ) as temporary:
            session = Path(temporary) / "SmokeSession"
            check(
                "intel-dummy-session",
                [
                    "/bin/bash", "-c",
                    '''
TOP="$PWD"
. "$TOP/build/gtk2_ardour/ardev_common_waf.sh"
exec "$TOP/build/session_utils/km ardour9-new_empty_session" \\
  -s 48000 "$1" SmokeSession
''',
                    "km-intel-smoke", str(session),
                ],
                timeout=90,
            )
            state = ET.parse(session / "SmokeSession.ardour").getroot()
            if state.tag != "Session" or state.get("sample-rate") != "48000":
                raise RuntimeError("Dummy backend did not create a valid 48 kHz session")
        results["dummy_session_48000"] = "passed"
    finally:
        (logs / "intel-runtime-smoke.json").write_text(
            json.dumps(results, indent=2) + "\n"
        )

    print("Native Intel app load and 48 kHz dummy-session checks passed.")


if __name__ == "__main__":
    main()
