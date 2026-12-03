#!/bin/bash
# Build the six KM changes against Ardour's published Apple Silicon stack.
set -euo pipefail
test "$(uname -s)" = Darwin
test "$(uname -m)" = x86_64
test -f waf

KM_LOG_DIR="${KM_LOG_DIR:-$PWD/km-build-logs}"
KM_OFFICIAL_ROOT=/tmp/km-official-stack
KM_STACK_PREFIX="$KM_OFFICIAL_ROOT/gtk/inst"
KM_HOST_TOOLS="$KM_OFFICIAL_ROOT/gtk/tool"
mkdir -p "$KM_LOG_DIR"
test -f "$KM_OFFICIAL_ROOT/gtk/.vers"

# Only native bootstrap programs enter PATH. pkg-config intentionally lives in
# inst/bin in the upstream recipe; its executable must be Intel, its .pc files
# describe the ARM target. No Homebrew include/library directories are allowed.
export PATH="$KM_HOST_TOOLS/bin:$KM_STACK_PREFIX/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export PKG_CONFIG_PATH="$KM_STACK_PREFIX/lib/pkgconfig:$KM_STACK_PREFIX/share/pkgconfig"
export PKG_CONFIG_LIBDIR="$PKG_CONFIG_PATH"
unset CPATH C_INCLUDE_PATH CPLUS_INCLUDE_PATH LIBRARY_PATH
unset DYLD_LIBRARY_PATH DYLD_FALLBACK_LIBRARY_PATH DEPSTACK_ROOT
unset CFLAGS CXXFLAGS CPPFLAGS LDFLAGS LINKFLAGS
export CC=clang
export CXX=clang++
export MACOSX_DEPLOYMENT_TARGET=11.0
# Early Waf probes precede --arm64 flag setup. Keep those target-aware too.
export CFLAGS="-arch arm64 -mmacosx-version-min=11.0"
export CXXFLAGS="$CFLAGS"
export LDFLAGS="$CFLAGS"
export LINKFLAGS="$CFLAGS"

KM_REQUIRED_PKGS=(
  glib-2.0 gthread-2.0 gobject-2.0 gio-2.0 gmodule-2.0
  glibmm-2.4 giomm-2.4 sigc++-2.0 cairomm-1.0 pangomm-1.4
  sndfile libcurl libarchive liblo taglib vamp-sdk vamp-hostsdk rubberband
  libusb-1.0 fftw3f aubio libpng pango cairo pangocairo pangoft2 fontconfig
  lv2 libxml-2.0 lrdf samplerate serd-0 sord-0 sratom-0 lilv-0 ogg flac jack
)
pkg-config --modversion "${KM_REQUIRED_PKGS[@]}" > "$KM_LOG_DIR/official-pkg-config-versions.txt"
pkg-config --cflags --libs "${KM_REQUIRED_PKGS[@]}" > "$KM_LOG_DIR/official-target-link-flags.txt"
"$KM_PYTHON3" - "$KM_LOG_DIR/official-target-link-flags.txt" "$KM_STACK_PREFIX" <<'PY'
from pathlib import Path
import re, subprocess, sys
flags = Path(sys.argv[1]).read_text()
if any(value in flags for value in ('/opt/homebrew', '/usr/local', '@@HOMEBREW_')):
    raise SystemExit('Unexpected package-manager dependency in the official stack')
expected = {'glib-2.0':'2.56.4', 'cairo':'1.16.0', 'pango':'1.42.4',
            'glibmm-2.4':'2.56.1', 'pangomm-1.4':'2.42.0', 'sigc++-2.0':'2.10.2',
            'rubberband':'3.3.0', 'samplerate':'0.1.9'}
for package, version in expected.items():
    actual = subprocess.check_output(['pkg-config', '--modversion', package], text=True).strip()
    if actual != version:
        raise SystemExit(f'{package}: expected {version}, found {actual}')
for header in ('boost/version.hpp', 'jack/jack.h', 'ladspa.h'):
    if not (Path(sys.argv[2]) / 'include' / header).is_file():
        raise SystemExit('Required official-stack header missing: ' + header)
features_text = (Path(sys.argv[2]) / 'include/cairo/cairo-features.h').read_text()
features = {name: int(value) for name, value in re.findall(
    r'^\s*#\s*define\s+(CAIRO_HAS_\w+)\s+([01])\b', features_text, re.M)}
if (features.get('CAIRO_HAS_QUARTZ_SURFACE') != 1
        or features.get('CAIRO_HAS_XLIB_SURFACE', 0)
        or features.get('CAIRO_HAS_XCB_SURFACE', 0)):
    raise SystemExit('Cairo must use the official macOS Quartz backend without X11/XCB')
PY

# The first five flags are the published ARM build command. The explicit
# target/prefix replace the official host's inferred values. KM naming and the
# existing no-phone-home preference are recorded custom build differences.
"$KM_PYTHON3" ./waf configure \
  --arm64 --strict --ptformat --libjack=weak --optimize \
  --dist-target=bigsur --depstack-root="$KM_OFFICIAL_ROOT" \
  --no-phone-home --versioned --program-name="${KM_PROGRAM_NAME:-KM Ardour}" \
  2>&1 | tee "$KM_LOG_DIR/official-configure.log"

"$KM_PYTHON3" ./waf -j4 2>&1 | tee "$KM_LOG_DIR/official-compile.log"
git rev-parse HEAD > "$KM_LOG_DIR/source-commit.txt"
KM_SOURCE_EXECUTABLE="$(
  cd tools/osx_packaging
  . ../define_versions.sh
  printf '%s' "build/gtk2_ardour/ardour-$release_version"
)"
/usr/bin/lipo "$KM_SOURCE_EXECUTABLE" -verify_arch arm64
file "$KM_SOURCE_EXECUTABLE" > "$KM_LOG_DIR/executable-architecture.txt"
printf 'Compiled the ARM64 app with the published Ardour dependency recipe.\n'
