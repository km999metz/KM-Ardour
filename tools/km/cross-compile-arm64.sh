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

# The pinned bzip2 bottle supplies bzlib.h and libbz2 but no bzip2.pc, while
# FreeType's .pc explicitly requires that metadata. Describe the real target
# library; no system/host search path is added and no substitute code is used.
python3 - <<'PY'
import json
from pathlib import Path
root = Path('/tmp/km-arm64')
manifest = json.loads(Path('tools/km/cross-arm64-bottles.json').read_text())
version = manifest['formulae']['bzip2']['version']
keg = root/'opt/bzip2'
if not (keg/'include/bzlib.h').is_file() or not (keg/'lib/libbz2.a').is_file():
    raise SystemExit('The pinned target bzip2 header/static archive is missing')
metadata = root/'km-generated-pkgconfig'
metadata.mkdir()
(metadata/'bzip2.pc').write_text(
    'prefix=/tmp/km-arm64/opt/bzip2\n'
    'libdir=${prefix}/lib\n'
    'includedir=${prefix}/include\n\n'
    'Name: bzip2\n'
    'Description: Pinned Homebrew target bzip2 library\n'
    'Version: ' + version + '\n'
    'Libs: -L${libdir} -lbz2\n'
    'Cflags: -I${includedir}\n')
PY
cp "$KM_STACK_PREFIX/km-generated-pkgconfig/bzip2.pc" "$KM_LOG_DIR/bzip2.pc"

# Suppress the host pkg-config's compiled-in default search directories.
export PKG_CONFIG_PATH=""
export PKG_CONFIG_LIBDIR
PKG_CONFIG_LIBDIR="$(python3 - <<'PY'
from pathlib import Path
root = Path('/tmp/km-arm64')
dirs = {str(p) for p in (root/'Cellar').glob('*/*/lib/pkgconfig')}
dirs.update(str(p) for p in (root/'Cellar').glob('*/*/share/pkgconfig'))
print(':'.join([str(root/'km-generated-pkgconfig'), *sorted(dirs)]))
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

# Check the complete selected macOS dependency set together. --modversion
# alone can miss Requires.private entries needed to obtain compiler flags.
KM_REQUIRED_PKGS=(
  glib-2.0 gthread-2.0 gobject-2.0 gio-2.0 gmodule-2.0
  glibmm-2.4 giomm-2.4 sigc++-2.0 cairomm-1.0 pangomm-1.4
  sndfile libcurl libarchive liblo taglib vamp-sdk vamp-hostsdk rubberband
  libusb-1.0 fftw3f aubio libpng pango cairo pangocairo pangoft2 fontconfig
  lv2 libxml-2.0 lrdf samplerate serd-0 sord-0 sratom-0 lilv-0 ogg flac
)
pkg-config --modversion "${KM_REQUIRED_PKGS[@]}" > "$KM_LOG_DIR/pkg-config-versions.txt"
pkg-config --cflags --libs "${KM_REQUIRED_PKGS[@]}" \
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
KM_SOURCE_EXECUTABLE="$(
  cd tools/osx_packaging
  . ../define_versions.sh
  printf '%s' "build/gtk2_ardour/ardour-$release_version"
)"
file "$KM_SOURCE_EXECUTABLE" > "$KM_LOG_DIR/executable-architecture.txt"

# Inspection only: never attempt to run an arm64 program on the Intel host.
python3 - "$KM_SOURCE_EXECUTABLE" <<'PY'
import importlib.util
import sys
from pathlib import Path
spec = importlib.util.spec_from_file_location('km_bundle', 'tools/km/verify-macos-bundle.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
program = Path(sys.argv[1])
if not program.is_file():
    raise SystemExit('Current Ardour executable is missing: ' + str(program))
info = module.macho_info(program)
if not info or not info['executable'] or module.ARM64 not in info['architectures']:
    raise SystemExit('Current Ardour executable is not an arm64 Mach-O executable: ' + str(program))
print('Confirmed current arm64 executable:', program)
print('Runtime testing is not available on this Intel host.')
PY
