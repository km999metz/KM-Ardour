# KM Ardour project instructions

## Preserve the working macOS build

On 2026-12-03 the user reported that the delivered **9.10.26** official-stack
build "works better" and requested the same build configuration for future
revisions. Its source was `ac869f3d8c7a229c84deb4413e68e5c076937a97`.
Use that build configuration as the baseline for subsequent source/UI changes.
This observation does not establish that every performance or shutdown issue
is fixed.

The authoritative entry point is
`.github/workflows/km-macos-official-stack.yml`. Preserve its current scripts,
manifests, dependency patches, configuration and packaging behavior:

- Intel `macos-15-intel` host cross-compiling ARM64, with macOS 11.0 as the
  deployment target.
- Apple Command Line Tools 13.2, **Apple clang 13.0.0
  (`clang-1300.0.29.30`)** and **macOS SDK 12.1**, pinned in
  `tools/km/apple-clt13.json` and prepared by `prepare-apple-clt.py`.
  The workflow's initial Xcode 16.4 path is bootstrap state; the verified
  isolated CLT environment must be selected before compiling.
- Ardour `x-applearm.sh` at build-tools commit
  `3cbf14d1c2c556f327534141c848ff63460df91f`, using the 68 pinned downloads
  in `tools/km/official-stack-sources.json` and the existing documented
  adaptations in `build-official-stack.py`.
- The full configure command in `tools/km/compile-official-arm64.sh`:
  `--arm64 --strict --ptformat --libjack=weak --optimize --dist-target=bigsur
  --depstack-root=/tmp/km-official-stack --no-phone-home --versioned
  --program-name="KM Ardour"`.
- `tools/km/package-macos.sh` with `KM_CROSS_BUILD=1`, `KM_OFFICIAL_STACK=1`
  and `KM_STACK_PREFIX=/tmp/km-official-stack/gtk/inst`; retain translations,
  stripping, bundle dependency checks, KM branding, ad-hoc signing and package
  hashes.

Do not silently upgrade the compiler, SDK, dependencies or recipe, change
optimization flags, or substitute system/Homebrew copies of pinned dependencies.
The Homebrew native and bottle-based cross-build workflows are historical paths, not
fallbacks for new deliveries. Keep manifest/cache compatibility checks and
build provenance intact. If a task requires a build configuration change,
make that change explicit and document its reason and validation.

## Isolated host recovery branch

On **2026-12-11**, GitHub failed to acquire a `macos-15-intel` hosted runner,
cancelling a job before checkout or compilation with runner-acquisition and
internal-server errors. A second attempt failed the same way. The explicit
`km/recovery-macos26` branch may therefore select `macos-26-intel` and the
image's `/Applications/Xcode.app/Contents/Developer` bootstrap alias. All other
branches retain the normal `macos-15-intel` host and Xcode 16.4 bootstrap path.
The separate native ARM check retains its `macos-15` runner.

This is an **unvalidated host recovery path**, not a validated replacement
baseline. Keep the exact isolated CLT 13.2, Apple clang 13.0.0, SDK 12.1,
deployment target, dependency recipe, flags and packaging checks above.
Before building dependencies, the existing probes must verify the selected
compiler/SDK, compile and link x86_64 and ARM64, and execute the x86_64 probe.
Host-scoped dependency/object caches start cold on the changed host; retain
their full identity checks. Verified source/toolchain downloads may be reused.
Record actual probe, build and package results before describing this host as
validated, and record native ARM runtime results separately.

## Validation and documentation

Read `tools/km/README.md` for build entry points and known limits. Retain the
existing build/package verification. Record native ARM launch/session checks
separately from Intel cross-build checks, and do not imply that smoke tests
validate the user's plug-ins, playback workload or shutdown behavior. Update
documentation when behavior changes; do not alter historical validation
records to describe a newer build.
