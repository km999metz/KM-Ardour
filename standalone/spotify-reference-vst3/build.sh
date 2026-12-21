#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
archs=arm64
flags=(-arch arm64)
if [[ "$(uname -m)" = x86_64 ]]; then archs="arm64;x86_64"; flags+=(-arch x86_64); fi
sdk="$PWD/vst3-sdk"
git clone --depth 1 --branch v3.8.0_build_66 https://github.com/steinbergmedia/vst3sdk.git "$sdk"
git -C "$sdk" submodule update --init --depth 1 base cmake pluginterfaces public.sdk
export MACOSX_DEPLOYMENT_TARGET=14.2
if ! command -v ninja >/dev/null; then brew install ninja; fi
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_ARCHITECTURES="$archs" -DCMAKE_OSX_DEPLOYMENT_TARGET=14.2 -DVST3_SDK="$sdk"
cmake --build build --target KMSpotifyReference validator --parallel 4
xcrun clang++ -std=c++17 -O2 -mmacosx-version-min=14.2 Test.cpp -o build/bridge-test
build/bridge-test
bundle="$(find "$PWD/build" -name 'KMSpotifyReference.vst3' -type d -print -quit)"
test -n "$bundle"
helper="$bundle/Contents/Resources/KM Spotify Reference.app"
mkdir -p "$helper/Contents/MacOS"
cp Plugin.plist "$bundle/Contents/Info.plist"
cp Info.plist "$helper/Contents/Info.plist"
xcrun clang++ "${flags[@]}" -std=c++17 -fobjc-arc -O2 -mmacosx-version-min=14.2 Panel.mm -framework Cocoa -framework CoreAudio -framework Foundation -o "$helper/Contents/MacOS/KMSpotifyReference"
plutil -lint "$helper/Contents/Info.plist" "$bundle/Contents/Info.plist"
cp "$sdk/LICENSE.txt" "$bundle/Contents/Resources/Steinberg-VST3-LICENSE.txt"
lipo -verify_arch arm64 "$helper/Contents/MacOS/KMSpotifyReference"
lipo -verify_arch arm64 "$bundle/Contents/MacOS/KMSpotifyReference"
codesign --force --sign - "$helper"
codesign --force --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
file "$helper/Contents/MacOS/KMSpotifyReference" "$bundle/Contents/MacOS/"*
validator="$(find "$PWD/build" -type f -name validator -perm -111 -print -quit)"
test -n "$validator"
"$validator" "$bundle"
mkdir -p dist
ditto -c -k --keepParent "$bundle" dist/KM-Spotify-Reference-0.4.0-VST3-arm64.zip
unzip -t dist/KM-Spotify-Reference-0.4.0-VST3-arm64.zip
