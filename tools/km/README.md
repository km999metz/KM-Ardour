# KM Ardour

This is a custom build based on the upstream Ardour **9.10** tag
(`820eaaa7f53daab5c4e48831018dc4bbd6ff625c`). It uses Ardour's normal
session format and keeps the upstream license and credits.

## First version

The first version is being developed for Apple Silicon macOS:

1. Horizontal timeline zoom with the trackpad pinch gesture.
2. Plain clicks on the track editing surface move the playhead, while clip
   drags, trimming, modifiers and the existing `P` command keep their roles.
3. Solo, Audition and Feedback indicators beside Punch Out.
4. A live dB readout at horizontal track-header gain faders, on hover and drag.
5. Transport buttons centered beneath the main time readouts.
6. The name **KM Ardour**, a distinct KM icon and separate preferences.

Plug-in undo/redo and native macOS file dialogs are deferred to a later version.

## Build status

The six custom changes have compiled successfully for both Intel and Apple
Silicon. The [Apple Silicon candidate build](https://github.com/km999metz/KM-Ardour/actions/runs/47008479493)
passed its architecture, dependency, resource and strict ad-hoc signature
checks and produced an installable ZIP. This is a first test build: launching
the ARM app, its interface and trackpad behavior, real audio hardware and
third-party plug-in windows still require testing on an Apple Silicon Mac.

The [Intel development build](https://github.com/km999metz/KM-Ardour/actions/runs/46996034689)
also passed an application version/load check and created a valid 48 kHz
session with the dummy audio backend. Those checks do not establish that the
separate Apple Silicon package runs correctly.

The **KM Ardour Mac test build** workflow compiles and packages the custom app
using recorded Homebrew dependencies and Ardour's bundled YTK toolkit. This is
an experimental alternative to upstream's recommended dependency stack. Its
bottled dependencies require **macOS 15 or newer**. Exact dependency versions
and build logs are retained with each run.

Only after dependency, architecture, ad-hoc signature and dummy-session smoke
checks pass does the workflow upload `KM-Ardour-macOS-arm64.zip`. It includes
the application and installation/test notes. The test build is not notarized.

The separate **KM Ardour Apple Silicon cross build** workflow uses an Intel
Mac to compile an arm64 candidate. It downloads checksum-pinned arm64 Homebrew
bottles into an isolated target SDK; target programs are never run on the Intel
host. It retains bundle architecture, dependency, resource and signature
checks, but explicitly records executable and audio-session tests as **not
run**. Its download is a candidate for testing on an Apple Silicon Mac, not a
runtime-verified release. The archive's `km-build.json` distinguishes the two
build modes.

Optional GM synth, video helpers and loops are attempted from their upstream
sources, with a component manifest recording availability and archive hashes.
Commercial Harrison demo plug-ins are not bundled.

An installable build must pass compilation, bundle dependency checks and code
signature verification. Trackpad behavior, toolbar layout and playback must
then be checked on a physical Mac.

## Branding

Before configuring the custom build:

```sh
python3 tools/km/branding.py prepare
./waf configure --arm64 --program-name='KM Ardour' --optimize --versioned
```

The complete configure options also depend on the installed Ardour dependency
stack; the command above documents the branding options, not a full build recipe.
`PROGRAM_NAME` selects `~/Library/Preferences/KM Ardour9` and
`~/Library/Caches/KM Ardour9`, separate from stock Ardour. No preferences or
sessions are migrated or replaced automatically.

The complete CI entry points are:

```sh
python3 tools/km/branding.py prepare
bash tools/km/macos-homebrew-compile.sh
bash tools/km/package-macos.sh
```

For the Intel-hosted arm64 workflow, the compile and package steps are:

```sh
bash tools/km/cross-compile-arm64.sh
KM_CROSS_BUILD=1 KM_STACK_PREFIX=/tmp/km-arm64 bash tools/km/package-macos.sh
```

The bundle finishing script changes the macOS display name, executable name,
bundle identifier, icons and metadata. Run it on a freshly packaged bundle,
**before** code signing:

```sh
python3 tools/km/branding.py finish path/to/Ardour9.app 'dist/KM Ardour.app' \
  --revision "$(git rev-parse HEAD)" --build-number 1
```

The resulting identifier is `com.km999metz.kmardour`. Source revision and build
number are recorded in `Contents/Resources/km-build.json`. The existing
`.ardour` document association is retained.

Editable icon/splash sources and their exports are in `assets/`. To regenerate
those exports, use `python3 tools/km/render_artwork.py` with CairoSVG 2.9.1.
This artwork utility is not a build or runtime dependency.

## Acceptance checks on a Mac

- Launch KM Ardour alongside the installed stock app; confirm its Dock icon,
  app menu, About name and separate preferences directory.
- Open a copy or snapshot of an existing session and check playback and saving.
- Pinch over the timeline at several zoom levels and display scales. Verify
  horizontal zoom, stable anchoring and ordinary two-finger scrolling.
- Click waveform and empty track surface, then use Space with Auto Return.
  Check that selecting, moving, trimming and modifier-assisted edits still work.
- Hover and drag several unselected tracks' gain faders, including silence and
  positive gain. Drag outside the fader and release; the readout must not stick.
- Check the toolbar at a 1280-pixel logical window width, with the secondary
  clock both visible and hidden. Test all relocated buttons.

## Sources

- [Ardour source](https://github.com/Ardour/ardour/tree/9.10)
- [Official macOS build guide](https://ardour.org/building_osx_native.html)
- [Current dependencies](https://ardour.org/current_dependencies.html)
