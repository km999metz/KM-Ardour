#!/bin/bash
# Assemble, relocate, verify, sign and smoke-test a self-contained Apple Silicon app.
set -euo pipefail
test "$(uname -s)" = Darwin
test "$(uname -m)" = arm64

KM_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$KM_ROOT"
KM_LOG_DIR="${KM_LOG_DIR:-$KM_ROOT/km-build-logs}"
KM_DIST_DIR="${KM_DIST_DIR:-$KM_ROOT/dist}"
KM_STAGE="$(mktemp -d "${RUNNER_TEMP:-/tmp}/km-ardour-package.XXXXXX")"
KM_DELIVERY="$KM_STAGE/KM-Ardour"
KM_BUNDLE="$KM_DELIVERY/KM Ardour.app"
KM_REVISION="$(git rev-parse HEAD)"
KM_BUILD_NUMBER="${GITHUB_RUN_NUMBER:-0}"
KM_BREW_PREFIX="$(brew --prefix)"
mkdir -p "$KM_LOG_DIR" "$KM_DIST_DIR" "$KM_DELIVERY"
export PATH="$(brew --prefix gettext)/bin:$PATH"

python3 tools/km/branding.py prepare
python3 ./waf i18n 2>&1 | tee "$KM_LOG_DIR/translations.log"
(
  cd tools/osx_packaging
  # Add optional components below with bounded HTTPS downloads and a manifest.
  # The upstream default remains unchanged for other users of osx_build.
  bash ./osx_build --public --stack "$KM_BREW_PREFIX" --nostrip \
    --bundle-only --no-extra-downloads
) 2>&1 | tee "$KM_LOG_DIR/upstream-packaging.log"

python3 tools/km/branding.py finish tools/osx_packaging/Ardour/Ardour9.app \
  "$KM_BUNDLE" --revision "$KM_REVISION" --build-number "$KM_BUILD_NUMBER"

python3 - "$KM_ROOT" "$KM_BUNDLE" <<'PY'
import json, plistlib, shutil, sys
from pathlib import Path
root, bundle = map(Path, sys.argv[1:])
contents = bundle / 'Contents'
plist = contents / 'Info.plist'
with plist.open('rb') as stream:
    info = plistlib.load(stream)
# The Homebrew arm64_sequoia dependency bottles require macOS 15 or newer.
info['LSMinimumSystemVersion'] = '15.0'
with plist.open('wb') as stream:
    plistlib.dump(info, stream, sort_keys=False)
for source in sorted((root / 'build/session_utils').glob('km ardour9-*')):
    if not source.is_file() or source.suffix in ('.o', '.d'):
        continue
    name = source.name.replace('km ardour9-', 'kmardour9-', 1)
    target = contents / 'lib' / name
    shutil.copy2(source, target)
    target.chmod(0o755)
    wrapper = contents / 'MacOS' / name
    wrapper.write_text('''#!/bin/sh
KM_CONTENTS="$(cd "$(dirname "$0")/.." && pwd)"
export ARDOUR_DATA_PATH="$KM_CONTENTS/Resources"
export ARDOUR_CONFIG_PATH="$KM_CONTENTS/Resources"
export ARDOUR_DLL_PATH="$KM_CONTENTS/lib"
export VAMP_PATH="$KM_CONTENTS/lib"
export SUIL_MODULE_DIR="$KM_CONTENTS/lib"
exec "$KM_CONTENTS/lib/''' + name + '''" "$@"
''')
    wrapper.chmod(0o755)
metadata_file = contents / 'Resources/km-build.json'
metadata = json.loads(metadata_file.read_text())
metadata.update({'minimum_macos': '15.0', 'architecture': 'arm64',
                 'signature': 'ad-hoc', 'notarized': False, 'gui_tested': False,
                 'hardware_audio_tested': False, 'third_party_plugins_tested': False})
metadata_file.write_text(json.dumps(metadata, indent=2) + '\n')
PY

python3 tools/km/bundle-macos-extras.py "$KM_BUNDLE" \
  --cache "${RUNNER_TEMP:-/tmp}/km-ardour-extra-cache" \
  2>&1 | tee "$KM_LOG_DIR/optional-components.log"

# Upstream packaging handles its usual dependencies. This completes @rpath and
# Homebrew keg relocation, then rejects every remaining non-Apple external link.
python3 tools/km/verify-macos-bundle.py "$KM_BUNDLE" --repair \
  --dependency-root "$KM_BREW_PREFIX" --source-build "$KM_ROOT/build" \
  --require-ardour --report "$KM_LOG_DIR/bundle-verification.json"

python3 - "$KM_ROOT" "$KM_BUNDLE" "$KM_LOG_DIR" "$KM_DELIVERY" <<'PY'
import importlib.util, json, os, plistlib, subprocess, sys, tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
root, app, logs, delivery = map(Path, sys.argv[1:])
spec = importlib.util.spec_from_file_location('km_bundle', root / 'tools/km/verify-macos-bundle.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
bundle = module.Bundle(app)
for path, _ in sorted(bundle.images(), key=lambda item: len(item[0].parts), reverse=True):
    subprocess.run(['codesign', '--force', '--sign', '-', '--timestamp=none', str(path)], check=True)
for nested in sorted(app.rglob('*.app'), key=lambda path: len(path.parts), reverse=True):
    subprocess.run(['codesign', '--force', '--sign', '-', '--timestamp=none', str(nested)], check=True)
subprocess.run(['codesign', '--force', '--sign', '-', '--timestamp=none', str(app)], check=True)
subprocess.run(['codesign', '--verify', '--deep', '--strict', '--verbose=2', str(app)], check=True)

environment = {key: value for key, value in os.environ.items() if not key.startswith('DYLD_')}
environment.pop('ARDOUR_BUNDLED', None)
environment.pop('ARDOUR_LOGGING', None)
environment.update({'PATH': str(app / 'Contents/MacOS') + ':/usr/bin:/bin:/usr/sbin:/sbin',
                    'ARDOUR_DATA_PATH': str(app / 'Contents/Resources'),
                    'ARDOUR_CONFIG_PATH': str(app / 'Contents/Resources'),
                    'ARDOUR_DLL_PATH': str(app / 'Contents/lib'),
                    'VAMP_PATH': str(app / 'Contents/lib'),
                    'SUIL_MODULE_DIR': str(app / 'Contents/lib')})
checks = {}
def check(name, command, timeout=60):
    result = subprocess.run([str(part) for part in command], env=environment,
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    (logs / (name + '.log')).write_text(result.stdout)
    checks[name] = {'exit_code': result.returncode, 'passed': result.returncode == 0}
    if result.returncode:
        raise RuntimeError(name + ' failed:\n' + result.stdout[-4000:])
    return result.stdout

version = check('app-version', [bundle.main, '--version'])
if '9.10' not in version:
    raise RuntimeError('The packaged app did not report the expected Ardour version')
with tempfile.TemporaryDirectory(prefix='km-audio-smoke-') as temporary:
    session = Path(temporary) / 'SmokeSession'
    helper = app / 'Contents/MacOS/kmardour9-new_empty_session'
    if not helper.is_file():
        raise RuntimeError('The packaged session creation utility is missing')
    check('dummy-session', [helper, '-s', '48000', session, 'SmokeSession'], timeout=90)
    state = ET.parse(session / 'SmokeSession.ardour').getroot()
    if state.tag != 'Session' or state.get('sample-rate') != '48000':
        raise RuntimeError('Dummy backend did not create the expected usable session')
    checks['dummy-session']['session_xml_valid'] = True

verification = bundle.verify(require_ardour=True)
if not verification['passed']:
    raise RuntimeError('Post-signing dependency verification failed: ' + json.dumps(verification['errors']))
metadata_file = app / 'Contents/Resources/km-build.json'
metadata = json.loads(metadata_file.read_text())
metadata['automated_checks'] = checks
metadata['self_contained_dependencies_verified'] = True
metadata_file.write_text(json.dumps(metadata, indent=2) + '\n')
(logs / 'smoke-tests.json').write_text(json.dumps(checks, indent=2) + '\n')
components = json.loads((app / 'Contents/Resources/km-optional-components.json').read_text())
missing = [entry for entry in components if entry['status'] != 'included']
notes = ['KM Ardour — Apple Silicon test build', '',
         'Requires macOS 15 or newer. Drag KM Ardour.app to Applications.',
         'It uses its own name and preferences and can coexist with standard Ardour.',
         'Source: https://github.com/km999metz/KM-Ardour', '',
         'This app has an ad-hoc signature; it has not been notarized by Apple.',
         'If macOS requests approval, use System Settings > Privacy & Security.', '',
         'Automated checks: arm64 libraries, self-contained dependencies, app version,',
         'and creating a 48 kHz session with the dummy audio backend passed.',
         'Interactive GUI, real audio hardware, trackpad gestures and third-party',
         'plug-in windows still need testing on a Mac.', '']
if missing:
    notes += ['Optional components not included in this build:']
    notes += ['- ' + entry['name'] + ': ' + entry['reason'] for entry in missing]
    notes.append('')
(delivery / 'READ-ME.txt').write_text('\n'.join(notes))
# Refresh the outer resource seal after writing the verified build metadata.
subprocess.run(['codesign', '--force', '--sign', '-', '--timestamp=none', str(app)], check=True)
subprocess.run(['codesign', '--verify', '--deep', '--strict', '--verbose=2', str(app)], check=True)
PY

KM_ARCHIVE="$KM_DIST_DIR/KM-Ardour-macOS-arm64.zip"
test ! -e "$KM_ARCHIVE"
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$KM_DELIVERY" "$KM_ARCHIVE"
(
  cd "$KM_DIST_DIR"
  shasum -a 256 KM-Ardour-macOS-arm64.zip > KM-Ardour-macOS-arm64.zip.sha256
)
printf 'Verified test build: %s\n' "$KM_ARCHIVE"
