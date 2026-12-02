#!/bin/bash
# Apple Silicon compilation using native Intel tools and a separate target SDK.
set -euo pipefail

test "$(uname -s)" = Darwin
test "$(uname -m)" = x86_64
test -f waf

KM_LOG_DIR="${KM_LOG_DIR:-$PWD/km-build-logs}"
KM_STACK_PREFIX=/tmp/km-arm64
KM_BOTTLE_CACHE="${KM_BOTTLE_CACHE:-$RUNNER_TEMP/km-arm64-bottle-cache}"
mkdir -p "$KM_LOG_DIR"
export HOMEBREW_NO_AUTO_UPDATE=1
export HOMEBREW_NO_INSTALL_CLEANUP=1
export HOMEBREW_NO_ENV_HINTS=1

# These are executable host tools. Target formula binaries never enter PATH.
brew install pkgconf gettext glib 2>&1 | tee "$KM_LOG_DIR/host-tools.log"
export PATH="$(brew --prefix pkgconf)/bin:$(brew --prefix gettext)/bin:$(brew --prefix glib)/bin:$PATH"
python3 --version
command -v pkg-config glib-mkenums msgfmt

python3 tools/km/cross-stage-bottles.py \
  --manifest tools/km/cross-arm64-bottles.json \
  --cache "$KM_BOTTLE_CACHE" \
  --physical-prefix "$RUNNER_TEMP/km-arm64-dependencies" \
  2>&1 | tee "$KM_LOG_DIR/target-dependencies.log"
cp "$KM_STACK_PREFIX/.km-cross-sdk.json" "$KM_LOG_DIR/target-sdk.json"
cp tools/km/cross-arm64-bottles.json "$KM_LOG_DIR/target-bottles.json"

# Suppress the host pkg-config's compiled-in default search directories.
export PKG_CONFIG_PATH=""
export PKG_CONFIG_LIBDIR
PKG_CONFIG_LIBDIR="$(python3 - <<'PY'
from pathlib import Path
root = Path('/tmp/km-arm64')
dirs = {str(p) for p in (root/'Cellar').glob('*/*/lib/pkgconfig')}
dirs.update(str(p) for p in (root/'Cellar').glob('*/*/share/pkgconfig'))
print(':'.join(sorted(dirs)))
PY
)"
unset CPATH C_INCLUDE_PATH CPLUS_INCLUDE_PATH LIBRARY_PATH
unset DYLD_LIBRARY_PATH DYLD_FALLBACK_LIBRARY_PATH
export CC=clang
export CXX=clang++
# Waf has feature probes before its --arm64 handling; make those target-aware too.
export CFLAGS="-arch arm64"
export CXXFLAGS="-arch arm64"
export LDFLAGS="-arch arm64"
export LINKFLAGS="-arch arm64"
export MACOSX_DEPLOYMENT_TARGET=15.0

pkg-config --modversion glib-2.0 glibmm-2.4 giomm-2.4 sigc++-2.0 \
  cairomm-1.0 pangomm-1.4 sndfile libcurl libarchive liblo taglib \
  vamp-sdk vamp-hostsdk rubberband lv2 lilv-0 libxml-2.0 \
  > "$KM_LOG_DIR/pkg-config-versions.txt"
pkg-config --cflags --libs glib-2.0 glibmm-2.4 sndfile libcurl \
  > "$KM_LOG_DIR/target-link-flags.txt"
python3 - "$KM_LOG_DIR/target-link-flags.txt" <<'PY'
from pathlib import Path
import sys
flags = Path(sys.argv[1]).read_text()
if any(value in flags for value in ('/opt/homebrew', '/usr/local', '@@HOMEBREW_')):
    raise SystemExit('Target pkg-config output references host or unrelocated libraries')
PY

# Big Sur selects Ardour's existing compile-only Cocoa feature check. The
# bottle dependencies determine the final app's honest minimum of macOS 15.
python3 ./waf configure \
  --arm64 --dist-target=bigsur --optimize --ptformat --no-phone-home --versioned \
  --with-backends=coreaudio,dummy \
  --boost-include="$KM_STACK_PREFIX/opt/boost/include" \
  --also-include="$KM_STACK_PREFIX/include,$KM_STACK_PREFIX/opt/gettext/include,$KM_STACK_PREFIX/opt/jpeg-turbo/include,$KM_STACK_PREFIX/opt/libarchive/include,$KM_STACK_PREFIX/opt/raptor/include/raptor2" \
  --also-libdir="$KM_STACK_PREFIX/lib,$KM_STACK_PREFIX/opt/gettext/lib,$KM_STACK_PREFIX/opt/jpeg-turbo/lib,$KM_STACK_PREFIX/opt/libarchive/lib" \
  --program-name="${KM_PROGRAM_NAME:-KM Ardour}" \
  2>&1 | tee "$KM_LOG_DIR/configure.log"

python3 ./waf -j4 2>&1 | tee "$KM_LOG_DIR/compile.log"
git rev-parse HEAD > "$KM_LOG_DIR/source-commit.txt"
file build/gtk2_ardour/ardour-* > "$KM_LOG_DIR/executable-architecture.txt"

# Inspection only: never attempt to run an arm64 program on the Intel host.
python3 - <<'PY'
import importlib.util
from pathlib import Path
spec = importlib.util.spec_from_file_location('km_bundle', 'tools/km/verify-macos-bundle.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
programs = list(Path('build/gtk2_ardour').glob('ardour-*'))
images = [module.macho_info(p) for p in programs if p.is_file()]
images = [i for i in images if i and i['executable']]
if len(images) != 1 or module.ARM64 not in images[0]['architectures']:
    raise SystemExit('Expected exactly one arm64 Ardour executable')
print('Confirmed arm64 executable; runtime testing is not available on this Intel host.')
PY
