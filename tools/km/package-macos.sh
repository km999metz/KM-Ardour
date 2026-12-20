#!/bin/bash
# Assemble, relocate, verify and sign a self-contained Apple Silicon app.
# Native builds also require runtime smoke tests; explicit Intel cross builds
# record those tests as not run and produce a candidate for testing on arm64.
set -euo pipefail
test "$(uname -s)" = Darwin
KM_HOST_ARCH="$(uname -m)"
KM_CROSS_BUILD="${KM_CROSS_BUILD:-0}"
KM_OFFICIAL_STACK="${KM_OFFICIAL_STACK:-0}"
KM_MIN_MACOS=15.0
case "$KM_CROSS_BUILD" in
  0)
    test "$KM_HOST_ARCH" = arm64
    KM_DEPENDENCY_ROOT="$(brew --prefix)"
    ;;
  1)
    test "$KM_HOST_ARCH" = x86_64
    if test "$KM_OFFICIAL_STACK" = 1; then
      test "${KM_STACK_PREFIX:-}" = /tmp/km-official-stack/gtk/inst
      test -f /tmp/km-official-stack/gtk/.vers
      KM_MIN_MACOS=11.0
    else
      test "${KM_STACK_PREFIX:-}" = /tmp/km-arm64
    fi
    test -d "$KM_STACK_PREFIX/lib"
    KM_DEPENDENCY_ROOT="$KM_STACK_PREFIX"
    ;;
  *) printf 'KM_CROSS_BUILD must be 0 or 1.\n' >&2; exit 1 ;;
esac

KM_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$KM_ROOT"
KM_LOG_DIR="${KM_LOG_DIR:-$KM_ROOT/km-build-logs}"
KM_DIST_DIR="${KM_DIST_DIR:-$KM_ROOT/dist}"
KM_STAGE="$(mktemp -d "${RUNNER_TEMP:-/tmp}/km-ardour-package.XXXXXX")"
KM_DELIVERY="$KM_STAGE/KM-Ardour"
KM_REVISION="$(git rev-parse HEAD)"
KM_BUILD_NUMBER="${GITHUB_RUN_NUMBER:-0}"
if test "$KM_OFFICIAL_STACK" = 1; then
  # This workflow has a new run counter. Use the source revision count so the
  # replacement bundle sorts after the previously delivered 9.10.10 package.
  KM_BUILD_NUMBER="$(git rev-list --count 9.10..HEAD)"
fi
KM_VERSION="9.10.$KM_BUILD_NUMBER"
KM_BUNDLE="$KM_DELIVERY/KM Ardour $KM_VERSION.app"
mkdir -p "$KM_LOG_DIR" "$KM_DIST_DIR" "$KM_DELIVERY"
# gettext is a build tool and must run on the host, including in cross mode.
if test "$KM_OFFICIAL_STACK" = 1; then
  export PATH="/tmp/km-official-stack/gtk/tool/bin:$KM_STACK_PREFIX/bin:$PATH"
else
  export PATH="$(brew --prefix gettext)/bin:$PATH"
fi
KM_PYTHON3="${KM_PYTHON3:-$(command -v python3)}"
export KM_OFFICIAL_STACK KM_MIN_MACOS KM_DEPENDENCY_ROOT KM_LOG_DIR

KM_SOURCE_EXECUTABLE="$(
  cd tools/osx_packaging
  . ../define_versions.sh
  printf '%s' "$KM_ROOT/build/gtk2_ardour/ardour-$release_version"
)"
# lipo inspects the file without executing it. Fail before packaging any Intel
# executable under the Apple Silicon archive name.
/usr/bin/lipo "$KM_SOURCE_EXECUTABLE" -verify_arch arm64

"$KM_PYTHON3" tools/km/branding.py prepare
"$KM_PYTHON3" ./waf i18n 2>&1 | tee "$KM_LOG_DIR/translations.log"
(
  cd tools/osx_packaging
  # Add optional components below with bounded HTTPS downloads and a manifest.
  # The upstream default remains unchanged for other users of osx_build.
  KM_PACKAGE_OPTIONS=(--public --nls --stack "$KM_DEPENDENCY_ROOT" --bundle-only --no-extra-downloads)
  if test "$KM_OFFICIAL_STACK" != 1; then
    KM_PACKAGE_OPTIONS+=(--nostrip)
  fi
  bash ./osx_build "${KM_PACKAGE_OPTIONS[@]}"
) 2>&1 | tee "$KM_LOG_DIR/upstream-packaging.log"

"$KM_PYTHON3" tools/km/branding.py finish tools/osx_packaging/Ardour/Ardour9.app \
  "$KM_BUNDLE" --revision "$KM_REVISION" --build-number "$KM_BUILD_NUMBER"

"$KM_PYTHON3" - "$KM_ROOT" "$KM_BUNDLE" "$KM_CROSS_BUILD" "$KM_HOST_ARCH" <<'PY'
import json, os, plistlib, shutil, sys
from pathlib import Path
root, bundle = map(Path, sys.argv[1:3])
cross_build = sys.argv[3] == '1'
host_architecture = sys.argv[4]
contents = bundle / 'Contents'
# Seal the local Cakewalk converter as application data, before signing.
# Copy only the reviewed sources and template; exclude caches and test media.
cakewalk = contents / 'Resources/km-cakewalk'
cakewalk.mkdir()
for filename in ('import_session.py', 'cxf_to_ardour.py', 'inspect_cnp.py',
                 'plugin_state.py', 'plugin_bridge.py', 'ardour_template.xml',
                 'PLUGIN_ID_PROVENANCE.json', 'LICENSE'):
    shutil.copyfile(root / 'share/km-cakewalk' / filename, cakewalk / filename)
plist = contents / 'Info.plist'
with plist.open('rb') as stream:
    info = plistlib.load(stream)
minimum_macos = os.environ['KM_MIN_MACOS']
info['LSMinimumSystemVersion'] = minimum_macos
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
metadata.update({'minimum_macos': minimum_macos, 'architecture': 'arm64',
                 'host_architecture': host_architecture,
                 'cross_compiled': cross_build, 'runtime_tested': False,
                 'signature': 'ad-hoc', 'notarized': False, 'gui_tested': False,
                 'hardware_audio_tested': False, 'third_party_plugins_tested': False})
if os.environ['KM_OFFICIAL_STACK'] == '1':
    logs = Path(os.environ['KM_LOG_DIR'])
    compiler = (logs / 'compiler-version.txt').read_text().strip()
    sdk = (logs / 'sdk-version.txt').read_text().strip()
    compiler_matches = compiler.splitlines()[0] == 'Apple clang version 13.0.0 (clang-1300.0.29.30)'
    metadata['dependency_recipe'] = {
        'source': 'git://git.ardour.org/ardour/ardour-build-tools.git',
        'commit': '3cbf14d1c2c556f327534141c848ff63460df91f',
        'recipe': 'x-applearm.sh',
        'reference': 'https://nightly.ardour.org/i/A_MAC_arm64/info.txt',
        'reference_scope': 'published post-9.10 ARM64 nightly, not a verified release9.10 manifest',
        'compiler_matches_reference': compiler_matches,
        'compiler': compiler,
        'xcode': (logs / 'xcode-version.txt').read_text().strip(),
        'sdk': sdk,
        'sdk_matches_xcode_13_2_documentation': sdk == '12.1',
        'host_matches_reference': False,
        'reference_compiler': 'Apple clang 13.0.0 (clang-1300.0.29.30)',
    }
    shutil.copy2(root / 'tools/km/official-stack-sources.json',
                 contents / 'Resources/km-dependency-sources.json')
metadata_file.write_text(json.dumps(metadata, indent=2) + '\n')
PY

"$KM_PYTHON3" tools/km/bundle-macos-extras.py "$KM_BUNDLE" \
  --cache "${RUNNER_TEMP:-/tmp}/km-ardour-extra-cache" \
  2>&1 | tee "$KM_LOG_DIR/optional-components.log"

# Upstream packaging handles its usual dependencies. This completes @rpath and
# Homebrew keg relocation, then rejects every remaining non-Apple external link.
"$KM_PYTHON3" tools/km/verify-macos-bundle.py "$KM_BUNDLE" --repair \
  --dependency-root "$KM_DEPENDENCY_ROOT" --source-build "$KM_ROOT/build" \
  --require-ardour --report "$KM_LOG_DIR/bundle-verification.json"

"$KM_PYTHON3" - "$KM_ROOT" "$KM_BUNDLE" "$KM_LOG_DIR" "$KM_DELIVERY" "$KM_CROSS_BUILD" <<'PY'
import importlib.util, json, os, plistlib, subprocess, sys, tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
root, app, logs, delivery = map(Path, sys.argv[1:5])
cross_build = sys.argv[5] == '1'
spec = importlib.util.spec_from_file_location('km_bundle', root / 'tools/km/verify-macos-bundle.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
bundle = module.Bundle(app)
# Shell launchers belong in Resources so they are sealed as data, rather than
# treated as unsigned nested code. Keep the public MacOS entry points as relative
# aliases: the kernel passes the invoked alias as $0, preserving the wrappers'
# existing paths to Contents/lib and the embedded Jadeo application.
launcher_resources = app / 'Contents/Resources/bin'
for launcher in sorted((app / 'Contents/MacOS').iterdir()):
    if launcher == bundle.main or launcher.is_symlink() or not launcher.is_file():
        continue
    with launcher.open('rb') as stream:
        if stream.read(2) != b'#!':
            continue
    launcher_resources.mkdir(exist_ok=True)
    destination = launcher_resources / launcher.name
    if destination.exists() or destination.is_symlink():
        raise RuntimeError('Duplicate launcher resource: ' + str(destination))
    launcher.rename(destination)
    launcher.symlink_to(Path('../Resources/bin') / launcher.name)

# Signing a bundle's designated main executable can sign/inspect the enclosing
# bundle. Defer each such executable until its enclosing app is signed, after
# every inner code object and nested application has already been signed.
nested_apps = sorted(app.rglob('*.app'), key=lambda path: len(path.parts), reverse=True)
bundle_mains = {bundle.main.resolve()}
for nested in nested_apps:
    with (nested / 'Contents/Info.plist').open('rb') as stream:
        nested_info = plistlib.load(stream)
    bundle_mains.add((nested / 'Contents/MacOS' / nested_info['CFBundleExecutable']).resolve())
resource_audit = None
if cross_build:
    # A valid Mach-O dependency graph does not prove that compiled-in data paths
    # were relocated. Reject build paths in active text configuration and record
    # remaining binary strings for review; they may be fallback paths or debug
    # information. The fonts.conf default is explicitly overridden by the app.
    prefixes = tuple({b'/tmp/km-arm64', b'/opt/homebrew',
                      os.environ['KM_DEPENDENCY_ROOT'].encode()})
    resource_audit = {'configuration_paths': [], 'binary_prefix_strings': [],
                      'runtime_fallbacks_tested': False}
    active_suffixes = {'.conf', '.rc', '.ini', '.xml', '.plist', '.ttl', '.json',
                       '.sh', '.cfg', '.config', '.menus'}
    active_names = {'system_config', 'default_ui_config'}
    for path in sorted(app.rglob('*')):
        if path.is_symlink() or not path.is_file():
            continue
        info = module.macho_info(path)
        active_config = (path.suffix in active_suffixes or path.name in active_names
                         or path.parent == app / 'Contents/MacOS'
                         or path.parent == launcher_resources)
        if not info and not active_config:
            continue
        data = path.read_bytes()
        found = [prefix.decode() for prefix in prefixes if prefix in data]
        if found:
            key = 'binary_prefix_strings' if info else 'configuration_paths'
            resource_audit[key].append({'file': str(path.relative_to(app)), 'prefixes': found})
    (logs / 'cross-resource-path-audit.json').write_text(json.dumps(resource_audit, indent=2) + '\n')
    if resource_audit['configuration_paths']:
        raise RuntimeError('Cross-build paths remain in packaged configuration: ' +
                           json.dumps(resource_audit['configuration_paths']))
for path, _ in sorted(bundle.images(), key=lambda item: len(item[0].parts), reverse=True):
    if path.resolve() in bundle_mains:
        continue
    subprocess.run(['codesign', '--force', '--sign', '-', '--timestamp=none', str(path)], check=True)
for nested in nested_apps:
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

helper = app / 'Contents/MacOS/kmardour9-new_empty_session'
if not helper.is_file() or not os.access(helper, os.X_OK):
    raise RuntimeError('The packaged session creation utility is missing or not executable')
if cross_build:
    for name in ('app-version', 'dummy-session'):
        checks[name] = {'status': 'not_run', 'passed': None,
                        'reason': 'arm64 executable cannot run on the x86_64 build host'}
else:
    version = check('app-version', [bundle.main, '--version'])
    if '9.10' not in version:
        raise RuntimeError('The packaged app did not report the expected Ardour version')
    with tempfile.TemporaryDirectory(prefix='km-audio-smoke-') as temporary:
        session = Path(temporary) / 'SmokeSession'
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
metadata['signature_verified'] = True
metadata['runtime_tested'] = not cross_build
if resource_audit is not None:
    metadata['cross_build_resource_path_audit'] = {
        'configuration_staging_paths_found': len(resource_audit['configuration_paths']),
        'compiled_images_with_prefix_strings': len(resource_audit['binary_prefix_strings']),
        'runtime_fallbacks_tested': False}
metadata_file.write_text(json.dumps(metadata, indent=2) + '\n')
(logs / 'smoke-tests.json').write_text(json.dumps(checks, indent=2) + '\n')
components = json.loads((app / 'Contents/Resources/km-optional-components.json').read_text())
missing = [entry for entry in components if entry['status'] != 'included']
notes = ['KM Ardour — Apple Silicon test build', '',
         'Requires macOS ' + os.environ['KM_MIN_MACOS'] + ' or newer. Drag the versioned KM Ardour app to Applications.',
         'It uses its own name and preferences and can coexist with standard Ardour.',
         'Source: https://github.com/km999metz/KM-Ardour', '',
         'This app has an ad-hoc signature; it has not been notarized by Apple.',
         'If macOS requests approval, use System Settings > Privacy & Security.', '']
if os.environ['KM_OFFICIAL_STACK'] == '1':
    profile = metadata['dependency_recipe']
    notes += ['Built using Ardour\'s published Apple Silicon dependency source recipe',
              '(3cbf14d) and its library patches.',
              'Compiler matches the published Apple clang13.0.0 build: ' + str(profile['compiler_matches_reference']),
              'Actual SDK version: ' + profile['sdk'] + '. Build host: Intel macOS15.',
              'The reference is the published post-9.10 nightly profile; no separate',
              'production manifest for the stock9.10 installer was available.',
              'The KM features are retained, including original GTK file dialogs,',
              'track/bus plugin undo and restored timeline pinch zoom.',
              'Plugin-owned file dialogs and unreported internal plugin changes',
              'remain under the third-party plugin\'s control.', '']
if cross_build:
    notes += ['This is a cross-compiled candidate built on an Intel Mac for Apple Silicon.',
              'Static checks passed: arm64 libraries, self-contained dependencies,',
              'required resources, bundle symlinks and the ad-hoc code signature.',
              'These packaging checks run on the Intel build host. The separate',
              'Apple Silicon validation job tests this exact archive after upload.',
              'See the matching workflow\'s native-check job for its runtime results:',
              'https://github.com/km999metz/KM-Ardour/actions', '']
else:
    notes += ['Automated checks: arm64 libraries, self-contained dependencies, app version,',
              'and creating a 48 kHz session with the dummy audio backend passed.', '']
notes += ['Interactive GUI, real audio hardware, trackpad gestures and third-party',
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

KM_ARCHIVE="$KM_DIST_DIR/KM-Ardour-$KM_VERSION-macOS-arm64.zip"
test ! -e "$KM_ARCHIVE"
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$KM_DELIVERY" "$KM_ARCHIVE"
(
  cd "$KM_DIST_DIR"
  shasum -a 256 "$(basename "$KM_ARCHIVE")" > "$(basename "$KM_ARCHIVE").sha256"
)
if test "$KM_CROSS_BUILD" = 1; then
  printf 'Statically checked cross-compiled test candidate: %s\n' "$KM_ARCHIVE"
else
  printf 'Verified test build: %s\n' "$KM_ARCHIVE"
fi
