#!/bin/bash
# Experimental fallback for CI only. Ardour's own dependency stack remains preferred.
# Record the installed dependency set; packaging and runtime checks are separate.
set -euo pipefail

test "$(uname -s)" = Darwin
KM_BUILD_ARCH="$(uname -m)"
KM_WAF_CONFIGURE_FLAGS=(--optimize --ptformat --no-phone-home --versioned)
case "$KM_BUILD_ARCH" in
  arm64) KM_WAF_CONFIGURE_FLAGS+=(--arm64) ;;
  x86_64) ;; # Native Intel compile validation; no cross-compilation flags.
  *) printf 'Unsupported Mac architecture: %s\n' "$KM_BUILD_ARCH" >&2; exit 1 ;;
esac
test -f waf
command -v brew >/dev/null

KM_LOG_DIR="${KM_LOG_DIR:-$PWD/km-build-logs}"
mkdir -p "$KM_LOG_DIR"
printf '%s\n' "$KM_BUILD_ARCH" > "$KM_LOG_DIR/host-architecture.txt"
export HOMEBREW_NO_AUTO_UPDATE=1
export HOMEBREW_NO_INSTALL_CLEANUP=1
export HOMEBREW_NO_ENV_HINTS=1

# Ardour builds its own YTK, ATK, pixbuf and Suil. Do not install an external GTK.
# These versioned C++ wrappers preserve the ABI required by Ardour 9.10.
KM_FORMULAE=(
  pkgconf boost glibmm@2.66 pangomm@2.46 cairomm@1.14 libsigc++@2
  glib pango cairo gettext libpng jpeg-turbo fontconfig
  libsndfile libsamplerate liblo taglib vamp-plugin-sdk rubberband
  aubio fftw flac libogg libusb lilv lv2 serd sord sratom
  libarchive libxml2 curl lrdf readline
)
brew install "${KM_FORMULAE[@]}" 2>&1 | tee "$KM_LOG_DIR/dependency-install.log"
brew info --json=v2 --installed > "$KM_LOG_DIR/installed-dependencies.json"
brew config > "$KM_LOG_DIR/brew-config.txt"

KM_BREW_PREFIX="$(brew --prefix)"
export PKG_CONFIG_PATH=""
for km_formula in "${KM_FORMULAE[@]}"; do
  km_prefix="$(brew --prefix "$km_formula")"
  if test -d "$km_prefix/lib/pkgconfig"; then
    PKG_CONFIG_PATH="${PKG_CONFIG_PATH:+$PKG_CONFIG_PATH:}$km_prefix/lib/pkgconfig"
  fi
  if test -d "$km_prefix/share/pkgconfig"; then
    PKG_CONFIG_PATH="${PKG_CONFIG_PATH:+$PKG_CONFIG_PATH:}$km_prefix/share/pkgconfig"
  fi
done
export PATH="$KM_BREW_PREFIX/opt/gettext/bin:$KM_BREW_PREFIX/opt/pkgconf/bin:$PATH"
pkg-config --modversion glib-2.0 glibmm-2.4 giomm-2.4 sigc++-2.0 \
  cairomm-1.0 pangomm-1.4 sndfile libcurl libarchive liblo taglib \
  vamp-sdk vamp-hostsdk rubberband lv2 lilv-0 libxml-2.0 \
  > "$KM_LOG_DIR/pkg-config-versions.txt"

export CC=clang
export CXX=clang++
# Bottle dependencies on macos-15 require macOS 15+ at runtime even though
# Ardour's own default compilation deployment target is older.
export MACOSX_DEPLOYMENT_TARGET=15.0

python3 ./waf configure \
  "${KM_WAF_CONFIGURE_FLAGS[@]}" \
  --with-backends=coreaudio,dummy \
  --boost-include="$(brew --prefix boost)/include" \
  --also-include="$KM_BREW_PREFIX/include,$(brew --prefix gettext)/include,$(brew --prefix jpeg-turbo)/include,$(brew --prefix libarchive)/include,$(brew --prefix raptor)/include/raptor2" \
  --also-libdir="$KM_BREW_PREFIX/lib,$(brew --prefix gettext)/lib,$(brew --prefix jpeg-turbo)/lib,$(brew --prefix libarchive)/lib" \
  --program-name="${KM_PROGRAM_NAME:-KM Ardour}" \
  2>&1 | tee "$KM_LOG_DIR/configure.log"

# Keep the same conservative parallelism on either native Mac architecture.
# Standard arm64 hosted runners have three physical cores and 7 GB RAM.
python3 ./waf -j3 2>&1 | tee "$KM_LOG_DIR/compile.log"
git rev-parse HEAD > "$KM_LOG_DIR/source-commit.txt"
file build/gtk2_ardour/ardour-* > "$KM_LOG_DIR/executable-architecture.txt"
