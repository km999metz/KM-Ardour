# Native macOS file dialogs and plugin undo

This revision builds on KM Ardour 9.10.44. It keeps the existing hearing
compensation, isolated preferences, branding and official-stack build recipe.
Pinch-to-zoom is restored following its earlier diagnostic removal; that
removal did not establish that magnification caused the reported UI stalls.

## Timeline pinch zoom

The editor registers a native magnification callback on its own mapped window.
The Cocoa view forwards actual magnify events to that callback, which checks
that the pointer is inside the timeline canvas and that no drag or modal grab
is active. It anchors the zoom under the gesture and clamps the zoom range.
Unmapping or destroying the editor removes the callback. There is no
application-wide GDK event filter. The Editor preference is enabled by default;
an explicitly saved preference remains respected.

## Hearing-compensation status

The Hearing Compensation page now shows a live status from the CoreAudio
render path and the actual engine playback output. An enabled checkbox and
an approved device name do not by themselves establish that processing is
active. The status distinguishes active filtering, its short transition,
disabled or zero correction, and specific bypass reasons such as output
approval, channel count, route detection, recording, export or latency tests.
The GUI polls the diagnostic only while the page is visible. The audio path
publishes atomic state values; the existing filters and eligibility checks
are unchanged.

## File and folder selection

The macOS implementation of the bundled GtkFileChooser interface uses
`NSOpenPanel` and `NSSavePanel`. This covers host-created file dialogs, embedded
file widgets and folder buttons centrally, including session selection, media
import, export destinations, preferences, the audiogram importer and generic
plugin file controls. Native panels provide the macOS sidebar, keyboard
navigation and save overwrite confirmation. File filters, multiple selection,
initial folders, Unicode names and existing GTK response signals are retained.

Import and export windows still contain Ardour's audio/session options. Their
file-selection control opens a native panel; after selection, the Ardour
window receives the filenames and updates its preview and options. It is not
possible to turn an entire audio-export configuration window into a standard
Save panel without removing its application-specific controls. A dialog drawn
inside a third-party plugin remains that plugin's responsibility.

Cancellation retains the embedded chooser's previous selection. Selecting a
save location does not itself write a file; the original caller remains
responsible for saving. The macOS backend only accepts local or mounted paths.

## Plugin chain history

For track and bus inserts, additions and removals are grouped by the user action, including
multi-selection, paste, cut, clearing plugins, instrument replacement,
cross-track moves and reordering. A restored plugin keeps its processor ID,
saved state and chain position. Other processors remain live objects; history
does not restore the entire route. Undo of an addition captures the plugin's
latest state so that redo can recreate it.

History replay constructs required plugin instances before changing chains and
validates the requested processor order. It configures affected routes under
the engine's process lock and rolls back their previous live processors if
configuration fails. Removed objects drop references after a successful
configuration. Instrument replay does not repeat setup prompts or create new
fan-out tracks. Automatic fan-out route creation is not itself undone.

Sends, external inserts and other routing processors are outside plugin
addition/deletion history. The Remove All confirmation explains that distinction.
Availability of a plugin and compatibility with the current I/O are required
for restoration. The history is session-local; closing and reopening a session
does not preserve these plugin undo entries. Region FX uses a separate host
interface and is outside this implementation; its plugin membership and
internal settings do not acquire the new history behavior.

## Plugin settings history

Host parameter changes enter the ordinary session Undo/Redo history. A reported
touch gesture groups a knob drag into one command. Plugins that omit gesture
boundaries use a short settling interval, and VST3 group-edit notifications can
group several parameters. Commands address the route and processor ID, allowing
an earlier setting edit to find a plugin after deletion has been undone.

Host preset loading and reset-to-default operations use plugin-state snapshots.
An open editor also enables event-driven snapshots for opaque state changes
reported through the plugin's host notifications. There is no continuous
full-state polling. Snapshots and restoration are kept off the audio callback.

Playback automation is excluded: this undo handles manual controls with their
automation mode Off. Plugin-internal edits that expose neither parameter changes
nor state-change notifications cannot reliably enter the host's history. Such
editors may provide their own Undo. Native plugin keyboard-focus mode can also
send Cmd-Z to the plugin rather than Ardour. The host toolbar now provides
Undo and Redo buttons, with tooltips showing the next session operation. These
buttons use the same history as timeline edits and plugin additions/removals.

## Validation

Production compilation and packaging continue to use the pinned Apple clang
13.0.0, SDK 12.1, minimum macOS 11.0 and official ARM64 dependency recipe on
`macos-15-intel`. No compiler, SDK or dependency upgrade is part of this revision.

The separate `native-check` job runs on Apple Silicon. It verifies the exact
archive checksum, bundle identity/source revision and strict signature, launches
the packaged application, creates a 48 kHz dummy session, and uses the packaged
toolkit to exercise real AppKit open, save and folder panels. The panel driver
checks multiple-selection mode, cancellation, an accepted Unicode save filename,
embedded browsing, repeated dialog presentation and native magnification callback
registration/removal. It runs outside the bundle and does not re-sign it.
The host compiler builds only that small validation driver.

A separate plugin-history driver is compiled with the same production sources
and official ARM64 toolchain. It runs against the packaged libraries and bundled
plugins to exercise the core chain-restoration API. It is uploaded as a test
artifact and is not included in the delivered app. Native plugin editor gestures
and the user's commercial plugins still require interactive testing.

Check the workflow result and its `km-native-arm64-checks` artifact for actual
pass/fail results. A listed test is not evidence that it has passed. These checks
do not establish performance or compatibility with Waves or other third-party
plugins, hardware audio, user sessions, or every supported macOS release.

### Initial 9.10.46 validation record

The development package was compiled from
`fd8fc2123bd6d6a21c15c72d893e17f910e279ff`, with ZIP SHA-256
`d4c680374dcbb449d8838de83b5b72dd5e9baf1d6675dbd12b6cd0db749a5671`.
The external harness was repaired and rerun against those same, unchanged
package bytes in [native validation run 47454738658](https://github.com/km999metz/KM-Ardour/actions/runs/47454738658).

On Apple Silicon macOS 26.7.2, package identity and checksum, strict signature
verification before launch, application launch, dummy-session creation and
the bundled-plugin history fixture passed. The real native panels opened and
cancelled in each tested mode, repeated dialog presentation worked, embedded
browsing preserved its previous selection on cancellation, and the scoped
magnification callback was delivered and removed successfully.

**The overall native check did not pass.** Save acceptance remains unverified:
the panel displayed the configured Unicode filename and directory, became the
active key window, but its remote content view did not accept either queued or
direct synthetic Return events. The test does not force a modal response or
mark this case as passed. This does not establish a failure when a person clicks
Save, but an actual Save operation still needs interactive verification. The
9.10.46 download is a development build with this outstanding check, not a fully
validated release. Physical-trackpad use and third-party plugin editors also
remain interactive checks.

### Final 9.10.46 validation result

[Native validation run 47458479906](https://github.com/km999metz/KM-Ardour/actions/runs/47458479906)
passed every automated check against the same 9.10.46 archive and source
revision identified above. This resolves the earlier Save-acceptance gap.
Strict signature verification passed both before and after the tests; the
application bundle was not modified or re-signed.

The standalone driver now completes AppKit startup as Ardour itself does. With
the runner's existing Accessibility authorization, it locates the single
enabled Save button in its own focused native panel and performs the public
press action. The actual GTK response was ACCEPT. The returned filename used
macOS's decomposed Unicode representation and resolved `/var` to `/private/var`;
the test verified the same parent device/inode and canonically identical
basename, and confirmed that the chooser itself did not write a file. No
permission was requested or changed and no modal result was forced.

Package identity/checksum, native launch and dummy-session creation, the
bundled-plugin history fixture, native panel modes and cancellation, repeated
dialog presentation, embedded selection preservation and scoped magnification
callback delivery/removal all passed. Hardware playback, a physical trackpad,
third-party plugin editors, existing user sessions and every supported macOS
version remain outside these automated checks.

### Interactive checks

Use a disposable session or a copy of a song:

1. Open a session and import several audio files through the macOS panel. Cancel
   a second selection and confirm the prior selection remains. Test an export
   directory, MIDI export, a Unicode filename and replacement of an existing file.
2. Add two effects in one action; Undo and Redo. Change an effect, delete it,
   Undo the deletion, then Undo and Redo its setting change. Check position,
   bypass and untouched plugins.
3. Drag an EQ control, undo once and redo once. Repeat with a typed value, a
   toggle, a host preset and reset. Repeat in generic, AU and VST3 editors.
4. Exercise multi-delete, cut/paste, moving plugins between tracks and instrument
   replacement. Try an incompatible configuration and confirm the previous chain
   remains usable.
5. Play existing parameter automation and confirm it creates no new manual edit
   history. Test the plugin's own keyboard-focus mode separately.
6. Check pinch zoom on the timeline, zoom limits and focus switching; play the
   user's usual song and check responsiveness and shutdown separately.

The app remains ad hoc signed. Developer ID signing and Apple notarization
require the developer identity discussed separately and are not supplied by
these source changes.
