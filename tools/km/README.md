# KM Ardour

This is a custom build based on the upstream Ardour **9.10** tag
(`820eaaa7f53daab5c4e48831018dc4bbd6ff625c`). It uses Ardour's normal
session format and keeps the upstream license and credits.

## Compare plug-in groups on one track

In the editor's channel strip or the mixer, select the first effect and
Shift-click the last one in the set. Command-click can select individual
effects. Right-click a selected insert and choose **Plugin Groups → New
Group from Selection...**. Accept the suggested name **A** or enter a
name. Repeat for **B**, **C** and other groups. Group controls appear
above the inserts. Each button shows the group name and member count.
The prefix beside an effect shows its group. Hover to see the full name.

- Click the triangle beside a group to collapse (**▶**) or expand (**▼**)
  its member rows. This hides only that group's inserts, even if they are
  separated by shared effects or the fader. It leaves processing, order,
  group bypass and comparison controls unchanged. Collapsed members are
  excluded from insert selection and drag targets. The view is shared by
  the editor and mixer and saved with the song.

- Click one group's button to bypass its effects together. Click again
  to restore them. An insert already bypassed stays bypassed.
- Shift-click group buttons to highlight them in blue. This leaves the
  audio alone. Click any highlighted button to listen to just one of the
  highlighted groups. Repeat on the same button or another highlighted
  button to advance in order of first appearance in the chain. With
  multiple or no groups on, the first click chooses the first one. With
  exactly one on, the click advances to the next one and wraps around.
  A green light marks an enabled group. Other groups and shared effects
  stay as they were.
- Shift-click again to deselect a group. Right-click a group button for
  **Clear Group Selection**, **Rename Group...** or **Ungroup Plugins**.
  The **Plugin Groups** submenu on an insert can also add it to an
  existing group or remove it from one. Ungrouping keeps the inserts.

A group is local to one track or bus. Grouping keeps the processing
order, plug-in settings, routing and automation. It excludes instruments,
sends and faders. Each effect belongs to at most one group. Turn the
track's FX back on before changing groups. The song stores the groups and
their on/off state. Highlights are temporary. Undo and Redo work in the
open session. Listen at a consistent level when comparing different chains.

The native route checks use three pairs of EQs and one shared EQ to
exercise toggling, cycling, undo, redo, collapse state and session reopening.
On a Mac also check the two mixer/editor views, collapse of non-adjacent
members, expanding restores row order, Select All and Shift-click skip
hidden rows, drag around a collapsed group, group changes and removal,
narrow mixer strips, individual LEDs, and audible group comparison.

## Rename a plug-in on a track

Right-click a single inserted plug-in in the editor or mixer and choose
**Rename Plugin...** below **DELETE**. Enter a label and press Return.
The name is local to that instance. The tooltip shows the original product
name, and the reset arrow in the dialog restores it. Undo and Redo change
only the label. Save the song to retain it when reopening.

## Export one format by default

Each new export dialog restores the first saved format and destination
folder. The filename starts with the current song file's base name.
Changing the format menu replaces that output without adding another.
Click **Add another format** to create and select an
additional output for this export. Explicitly loading a saved multi-format
preset also remains supported. Duplicate-output protection is unchanged.

On a Mac, open a song previously saved with two formats, confirm only one
output is active, switch WAV to MP3 and back, enter a new filename, and
export. Add another format, confirm the new tab is selected and configure
it separately; close and reopen the dialog and confirm single-format mode.

## Choose the export time span

In **Export** or **Stem Export**, use **Time Span** just below the preset
on the **File format** page. Each new dialog starts on **Session**.
Choose a named range, a current time selection or **Loop** when available.
The timecode beside the menu shows the chosen start and end. One choice
applies to every file format, stem and **Only Analyze** in that dialog.
Changing presets keeps the current choice if it still exists. Older
multi-range selections no longer queue additional exports.

**Export Range**, **Export Selection** and **Export Region** keep their
specific target. The **Realtime Export** checkbox follows the same source
restrictions as before. On a Mac, compare the export report duration for
Session, a short range and Loop. Check multiple formats together, reopen
Export after choosing Loop, and confirm Region still has a **Source** tab.

## Track header width and height

Drag the vertical double arrow at the bottom right of the track header
to adjust height. It has its own 26 by 22 pixel target at normal scale.
You can also drag the blank background along the bottom edge. The grip
takes some extra horizontal space beside the meter and leaves the existing
header controls and saved track heights intact.

Drag the vertical divider between the track headers and the timeline to
give longer names more space. Pinned and scrolling headers resize together.
The width is saved with the song's editor settings when you release the
mouse. Double-click the divider to restore automatic sizing.

The controls set the minimum width. The divider lets the headers use up to
two thirds of the editor, with the saved value retained if the window
temporarily gets smaller. On Mac, check a long name beside the FX button,
pin and unpin a track, expand a folder, scroll, and reopen the song. Check
that dragging a track or its bottom edge still moves or resizes the row.

## Trim a clip or move it

In Grab mode, with Smart mode on or off, point near the middle of either
vertical edge. A tinted strip marks the trim area. Drag there to change
that boundary. To move the clip, drag from the center of its body. The
trim area extends up to 24 pixels inward at normal scale and shrinks for
short clips, keeping the middle third free. Fade grips keep priority at
the corners. The chosen end stays fixed even on a coarse snap grid.

On Mac, test both sides of a clip with a cached waveform, a short clip,
and two adjacent clips. Check after horizontal scrolling and zooming.
Verify an upper-half selection away from the edges, a center drag, and
Undo. Try height drags in compact, expanded and pinned headers.

## Internal aux send timing

When a connected aux bus adds latency, the send can delay the dry path
to keep the two paths aligned. Bypassing that send still runs the dry
delay. Route and port compensation now count that delay throughout the
bypass, including after the wet signal fades to zero. This leaves the
session audio, clip positions and saved send settings unchanged.

For a playback test with compensation enabled, use identical impulses
on two aligned tracks. On one track add a post-fader send to a bus with
a plug-in reporting latency. Silence the wet return. Compare the main
outputs with the send on at minus infinity, off, and on again. Check the
dry transients stay aligned across playback restarts and export.

## Audio clip fade handles

In Grab mode, including Smart mode, drag the upper-right handle to the
left to add a fade-out, or the upper-left handle to the right for a fade-in.
For an existing fade, look for the handle at the top end of the fade curve.
The handles are 22 by 18 pixels at normal scale when space permits. They
shrink on narrow or shallow clips to leave room for trimming. The pointer
can grab anywhere inside the handle without moving the fade to that spot.
Grid snapping still applies.

On Mac, approach each handle from above and below with Smart mode on and
off. Check that the fade cursor stays visible and the preview matches the
released fade. With snap off, try a small drag from either side of a handle.
Check the lower trims, ordinary edge trims and upper-half range selection
away from handles. Repeat on a short clip, with overlapping clips and after
a vertical resize. Undo and redo both fades.

## Track header menu

Right-click a track header for **DELETE**, **Pin to Top**, **Duplicate...**,
the two track package actions, then **Color Copy** and **Color Paste**.
The color picker, comments, connections and display controls follow.
**More** contains folder, MIDI, group and automation commands where
applicable. **Hide** and **Active** are the last two commands.

To unhide a track, open **View → Show Editor List** (Shift+L by default).
Choose **Tracks** on the right. If needed, use the arrow on either
selector and choose **Tracks & Busses**. Check **V** beside the track,
or right-click the list and choose **Show All**. To expand a collapsed
folder, click **▶** beside its name. Hiding a track leaves its sound and processing unchanged.
**Active** controls track processing independently of the Mute button.

## Track colors and muted clips

Right-click the source track header and choose **Color Copy**. Select one
or more destination tracks, right-click one of their headers and choose
**Color Paste**. The copied color is available until you copy another
color or quit KM Ardour. This leaves the regular clipboard alone.
Undo restores each selected track's previous color in one step. Save the
song normally to keep the changes. Shared group colors still take visual
precedence over individual colors. Pasting leaves the group and other
tracks unchanged.

Muted audio and MIDI clips retain their shading and show a black dotted
diagonal from bottom left to top right. Unmuting removes the diagonal.
Check the line at different zoom levels and track heights, after trimming,
and after reopening a song. Check that fade handles and clip FX remain
usable. The native route history check covers color paste, undo, redo and
reopening a song.

## Track copy and Track import

Stop recording. Right-click an audio or MIDI track header, choose **Track
copy** and save the suggested `.kmtrack` file. Unfreeze a frozen track
first. In another song at the same sample rate, right-click the track
above the desired position and choose **Track import**. From Master the
new track goes at the end. This works even in a song with no tracks.
Only open packages you trust. Like sessions, they can contain scripts
and load installed plug-ins.

The file holds the track's saved settings, mixer and processor state,
automation, playlists, cue clips and original media, including material
outside clip trims. Keep that in mind when sharing it. Each import gets
its own media and IDs. Save the destination song normally. The package
and the original song are no longer required. Track creation uses the
usual in-session Undo and Redo.

The destination keeps its tempo map. Beat-locked material follows that
map. The plug-ins and their external sound libraries must be available
on the destination machine. Embedded plug-in state and referenced LV2
state files travel with the track. Import reports unavailable processors
and missing internal port connections. Sends look for a matching bus name.
Audio outputs whose destination is missing fall back to Master if possible.
Solo, record arm, group, VCA and folder assignments stay in the original
song. The package does not copy other tracks or buses.

The standalone `tools/km/tests/track_archive.cc` checks the container
with C++17 and libarchive. The native route-history driver exercises audio
and MIDI import into a second session, repeat import, malformed files,
plug-ins, automation and reopening after the packages have been removed.
Interactive checks include menu placement, a cancelled or overwritten
save, third-party plug-ins, missing bus warnings and Undo/Redo.

## Floating dialogs on macOS

Dialog windows retain their existing floating level, but AppKit now hides
them when KM Ardour becomes inactive, just as for utility windows. This
does not send a GTK dialog response, unmap the GTK widget, or invoke its
close/cancel handler. The job and modal state remain intact. The dialog
returns when the application is active again.

Manual macOS validation: start an export or analysis long enough to switch
to Safari or Finder with Command-Tab. Check that the dialog does not cover
the other app; return to KM Ardour and confirm the progress or completed
report. Repeat while leaving KM Ardour in the background until completion,
with a confirmation dialog, with nested preferences dialogs, and with a
plug-in editor. Verify the result file and that explicit Cancel/Stop Export
still works. This requires native interactive testing.

## Delete actions and clip FX indicators

Explicit Delete commands are red, uppercase and first in GTK popup menus.
The processor menu starts with DELETE, Rename and Plugin Groups, followed
by New Plugin, New Insert and New External Send. The New Plugin submenu
no longer offers Favorites. The
mixer's separate favorites browser and plugin preferences remain available.
Single-choice track/bus/VCA, snapshot, last-capture and scratch-session
deletion confirmations use just "Are you sure?", No and Delete. Existing
multi-option cleanup and source-management dialogs retain their choices.
Delete, Undo, modifier keys, disabled actions and accelerator bindings retain
their existing behavior. The original small 13 × 16 clip FX plug is restored
inside the dotted border.

Manually check track, mixer, processor, clip and marker popup menus, including
disabled Delete actions and nested submenus. Check No, Escape and Delete on
track confirmation, then Undo a normal track/plugin deletion. Check clip FX
icons at several zoom levels. The native macOS menu bar is OS-rendered.

## VST3 latency-change restart

The host skips redundant restarts on notifications during plug-in activation
or state loading and coalesces pending latency-change callbacks. A deferred
restart waits for the plug-in's audio processing lock and is invalidated
before destruction. This addresses a host-side race consistent with the
LANDR Mastering Pro VST3 crash in prepareToPlay during a Butler restart. It
does not establish that the third-party plug-in itself is fault-free.
Test insertion, removal, project reload, and processing with LANDR 1.1.54
and other latency-changing VST3 plug-ins on a Mac before declaring it fixed.

## Import a Cakewalk Next session

Save the project in Cakewalk Next and export a CXF. Choose **Import Cakewalk
Next** in the startup window or **Session > Import Cakewalk Next Session…**.
Choose the .cxf, then the parent folder for the new session. Choose **Open
Session** to load it, or **Done** to keep working in the current session.
Regular session switching still prompts for unsaved edits.

The importer includes the conversion engine in the signed application and
runs it locally using Python 3.9 or newer with only the standard library.
On Mac it looks for the python.org, Homebrew and system installations.
The separate converter application is unnecessary. The bundled engine incorporates the standalone converter 1.2 fixes.

- An adjacent, matching .cnp supplies clip fade lengths. If missing or
  mismatched, choose **Locate CNP…** or explicitly import without clip
  fades. Unsupported native fade shapes require the latter choice.
- The session includes its own audio. Missing WAVs trigger a folder chooser.
  Existing projects stay intact. A repeat import creates a numbered folder.
- Duplicate route names get unique port-safe names. Valid clip fades survive mixer-only differences between the CNP and CXF; mismatching audio identity or timing is still rejected. The CXF determines mixer routing and settings. Unmapped effects are archived without inserting artificial processors.
- Check the completion message and import_report.json before mixing.
  Original effects settings can be recovered for supported plug-ins, but
  playback requires compatible installed versions. Inactive return effects
  may pass dry audio through their buses.

Supported inputs are Next CXF 1.0 audio projects up to 5 GiB unpacked
and compatible Next CNP files. Use mono or stereo WAVs at one sample
rate. Render MIDI instruments, loops and time transformations to audio
before export. Empty instrument tracks are labeled placeholders. Native
fade lengths and automation points use linear curves. Sends are post-fader.
Folder routing uses buses. Check fades, effects and levels against Next.

Run `python3 -B tools/km/tests/cakewalk_check.py` to exercise the importer
with generated projects. The native package check runs the packaged importer
and exports a synthetic session through the matching KM engine. For manual
checks, test both entry points, missing files, cancel, repeated imports,
switching from an unsaved session, and reopening with compatible plug-ins.
The checks do not establish identical sound with third-party plug-ins.

## Open an existing session

In the session window, **Open** starts each folder with files sorted by
modification time, newest first. Folders stay below the files. Column
headers can still change the order within a folder. The Recent tab,
Places sidebar and other file choosers retain their own order.

To check on Mac, browse a folder with several session snapshots whose
names sort differently from their dates. Confirm the latest file comes
first even if a folder is newer. Try switching tabs and folders, clicking
Name, then reopening the dialog. Check another file chooser's sort order.

## VSX on Master during export

Leave Steven Slate VSX enabled on Master while mixing. For offline and
realtime exports, KM Ardour skips the audio processing of each Master
insert identified as VSX (Audio Unit or VST3). This uses the plug-in's
original name and manufacturer, so renaming an insert does not affect
the check. LANDR and other Master processors keep their normal settings.
VSX on other tracks or buses is unchanged.

The bypass applies only while rendering, including preroll. It preserves
the insert's channel mapping and compensates its reported latency. The
plug-in light remains in its original state during export. Playback uses
the original settings after completion or cancellation.

On Mac, compare two otherwise identical unnormalized WAV renders with
VSX active and manually disabled. Use a deterministic source with no
randomized effects or dither and check alignment and the difference
signal. Repeat for AU and VST3, offline and realtime, multiple ranges
and a canceled render. Verify that changing VSX rooms affects playback
before and after each test and that a disabled instance stays disabled.

## Global Solo

Solo one or more tracks and press **Solo** in the toolbar to clear them.
Press it again to restore that set. The Monitor section's **Soloing**
button shares the same selection. Clearing a different set replaces the
previous one. The selection belongs to the open session and ignores
deleted tracks. Individual Solo buttons and **Cancel Solo** keep their
existing behavior.

Run the focused C++ fixture tests from the repository root with
`python3 tools/km/tests/vsx_export_check.py` and
`python3 tools/km/tests/global_solo_check.py`. They exercise production
methods with stand-ins for the session and plug-ins. Also check the live
buttons on Mac with grouped tracks, reordered tracks and a session change.

## View last export graph

Choose **Session > Export > View Last Export Graph** to reopen the saved
analysis plots from the last successful audio export that generated a report.
The read-only viewer preserves each output tab, waveform, loudness and peak
measurements, and spectrogram even after closing or restarting KM Ardour.
A hidden cache is stored in the session folder per snapshot, independently of
the optional export PNG preference. It does not store audio, reanalyze files,
change export settings, or replace a report after a cancelled export. An older
export from before this feature is not restored retroactively. If the cache
cannot be written, the previous saved graph is retained and a warning logged.

Mac acceptance checks: export with analysis enabled and PNG sidecars disabled;
close and reopen the graph via the menu; compare it with the original, including
multiple files; reopen the session after quitting; export another version and
confirm replacement; cancel an export and confirm the previous graph remains.
Open a different session/snapshot and check that no unrelated report appears.
The native window and file-writing behavior require macOS validation.

## Session names

In **Session > Open** and the **Open** tab at startup, **Name** fills the
visible file list. The **Recent** tab gives **Session Name** the same width.
Both follow the list as the window resizes. Scroll right to see the other
columns. The Places sidebar and unrelated file dialogs are unchanged.

## Disabled plugin names

In the editor and mixer, a plugin name turns gray when its green light
goes out. Turning the plugin back on restores the usual text color.
The label follows the light when you bypass several plugins together
or reopen a session. Faders, sends and other controls are unchanged.

## Clip context menu

Right-click an audio clip to see the track name, **Plugins**, **Mute**,
**Lock**, **Color** and **Combine** in that order. The track name opens the existing region
submenu. **Plugins** opens **Region Properties** for the clicked audio
clip, including when several clips are selected. Double-click empty
space in **Region Effects** to add an effect. **Mute** and **Color**
use the existing clip selection and support Undo. **Combine** is enabled
when at least two selected clips share a track. Until then its label
stays visible in light gray. It uses the same undoable
action as **Region > Edit > Combine**. MIDI clips have the
same shortcuts except for the audio-only **Plugins** command.

A yellow electrical plug and a wide dotted yellow border identify an
audio clip with one or more effects attached directly to it. Track and
bus effects do not trigger either indicator. The border follows all four
edges and scales down on small clips. The plug measures 52 by 64 canvas
pixels at full size. The clip name shifts right as needed. The symbol stays
visible with clip names hidden, scales down for short clips and hides
when there is too little room to draw it.
Both indicators pass clicks through to the existing clip controls.

On Mac, open the menu over split clips and clips on different tracks.
Check the first row follows the track name and its submenu still opens.
**Lock** uses the same toggle as **Region > Position > Lock**. Check that
both menus agree, then unlock a clip and try moving and trimming it.
Check the Mute checkmark, color picker, Undo and multi-selection. Try
Combine with a single clip, two on one track, and one on each of two tracks.
Verify Plugins targets the clicked clip and that repeated clicks do
not duplicate menu items. Right-clicking empty track space is unchanged.
Check both indicators by adding two effects, removing the first, then the last.
Scroll across a long clip and check that dots follow the actual clip edges.
Check trim and fade handles and the clip name in stacked and normal views.
Try zooming, resizing the track and reopening a session containing clip FX.
Undo and redo adding, deleting, reordering and dragging effects between
clips. Check the order, settings, automation and the plug on both clips.

## Undo from the clip menu

Each of the four track Nudge commands creates one named Undo step for
all the affected playlists and any automation following the clips. A
right-click outside the selected tracks targets the clicked track.
An empty move or a locked clip alone creates no history entry.

Use Undo and Redo for rename, tags, Choose Top Region, MIDI patch
insertion and changes to clip gain or polarity. Clip effect chain edits,
Fade Before FX, transient edits, Make Mono Regions and Freeze or Unfreeze
depend on live objects and are reversible during the open session.
Redo reuses the frozen render. Undo preserves the media
files. Range selection uses Undo Selection. Playback, opening a dialog,
external file output and the optional asynchronous Bounce to Trigger Slot
are outside timeline edit history.

Run the focused Python checks in `tools/km/tests` for clip_menu,
clip_edit_undo, track_nudge, mono_regions and freeze_undo. Each script
ends in `_check.py` and compiles the affected methods in a C++17 fixture.
In the Mac app, right-click a MIDI clip with no track selected, then
try all four Nudge commands with audio, locked clips, overlapping clips,
grouped tracks and automation following regions. Check the menu label,
undo to the original positions and redo. Also test earlier movement at
time zero, canceled Freeze, and Undo after reopening a saved session.

## Clip position padlock

The small padlock beside Audition and Feedback toggles the existing Lock
edit mode. It lights when locked, follows the mode selector on every bar,
and returns to the previous Slide or Ripple mode on release. If launched
in Lock, it returns to Slide. This does not set or clear individual region
locks. Normal and modifier drags keep audio and MIDI regions at their
original time, including multi-selection and transfers between tracks.
Region and track nudges, explicit position entry, align, sequence, snap to
grid, gap removal and natural-position commands respect Lock. The playhead
and Undo remain usable. This is a time lock, not a read-only session.
Trimming, deleting and editing MIDI notes remain editing operations.

On Mac, try off-grid regions on two tracks with opposite time domains.
Check plain and middle-button drags, modifier drags, keyboard nudges and
numeric start edits while locked. Verify vertical transfers retain time.
Unlock and check ordinary moves, Undo and Redo. Also check the edit-mode
selector, detached windows and pre-existing per-region locks.

The headphone monitor limiter now caps its release at the gain required
for the current stereo sample pair. Sustained peaks stay within the 0.98
sample ceiling. This does not affect exports or the test playback cap.

## Window menu

Plugin Manager is the second entry, immediately after Audio/MIDI Setup.
Both are above the first separator. I/O Plugins keeps its original position.

## Music EQ and stereo center

Preferences > Hearing Compensation keeps the original correction until you
select **Use Music EQ** or save a new guided calibration. With a valid
audiogram, select and approve your headphone output. Bypass VSX and other
spatial or EQ processing and keep a comfortable level. Music EQ starts at
50% of the rounded average audiogram curve in both ears. Balance starts at
zero and moves in 0.25 dB steps within ±3 dB by attenuating the other side.
The original correction and strengths are preserved for direct comparison.

**Calibrate music** starts a fresh candidate with four broad listening
ranges and a final synthetic drum pattern. Use Play test, listen to the end,
then answer. Each adjustment cuts one side by 0.5 dB per step within ±2 dB
for that range. A reversal never counts as a centered answer. Confirm twice
on separate plays at each setting, or skip a faint range to keep it neutral.
Bass includes 63 and 125 Hz as well as 250 and 500 Hz. These share one low
range because the monitor filter cannot independently resolve them. The drum
check uses the separate balance control in 0.25 dB steps up to ±1 dB and
requires two confirmations. Cancel, an inconclusive final check, or declining
the save leaves the existing profile untouched. The linked tone amount and
manual balance remain adjustable during playback. Resetting the two controls
keeps the range corrections. Clear music calibration resets those as well.

Use **Check music in mono** with the session's Monitor Section enabled to
audition your own drums and vocals. End the check to restore stereo. Leaving
the page also releases mono if this page engaged it. A pre-existing mono
setting stays on. This check uses the existing monitor action. No track
pan, audio clip or mix setting is written. Compare with compensation off.
These are experimental listening controls. The displayed targets are filter
inputs. Actual frequency response and perceived balance may differ.

Both paths keep the existing output approval, trial limiter and recording
and export exclusions. Music settings are local to the profile and output.
Reverting to the original EQ reads the original records. The new tests
exercise persistence, gain bounds and direction, repeated answers, failure,
legacy rollback, and deterministic stimuli at 44.1, 48 and 96 kHz. Verify
on Mac with headphones, including route changes, save/reopen, cancellation,
mono restoration and bypass on export. Automated checks cannot verify
perceived balance or interactions with a physical audio interface.

## MIDI performance copies and clip boundaries

Whole timeline regions keep their MIDI sources, including bends, CC and
pressure. Rendering a trim or split now restores values already in effect
in that source at its new left edge. Shared sources are never rewritten by
this operation. Playback releases displaced pitch, channel pressure and
performance controllers (1, 2, 4, 11, 64–69 and 74) at the end, grouping
overlaps and contiguous slices of a continuous source. This avoids a global
reset and preserves unrelated mixer, program and bank settings. Seeking
before a lane's first point no longer pulls that later bend back in time.
Channel mapping also covers bends on channels 2–16.

Piano-roll copy, duplication and copy-drag snapshot controller points in
the selected phrase on the relevant channels, with key-specific poly pressure.
Pasting merges those points into the destination MIDI model with undo history.
Channel-wide events still affect simultaneous notes on the same channel.
A different instrument or patch may interpret the same message differently.
This does not convert plugin parameter automation, infer unrecorded wheel
movements, or reconstruct events missing from previously pasted notes.

The standalone test in tools/km/tests/midi_expression_check.cc checks pitch
encoding on all channels and selective releases. Extracted C++ tests of the
channel filter and control-list lookup (using simplified tick types) also
ran on Linux. These are not interactive Mac session tests. On a copy of a
session, record a bend, pedal and wheel gesture through a split. Copy the
second half to another track with the same preset. Play from before the
copy and verify the following independent take is in tune. Repeat with
piano-roll selection, undo/redo, saving and reopening. Check locating with
a bend later in the region and channels 2–16 forced to channel 1.

## Scroll protection, plugin settings and editor controls

Wheel and trackpad scrolling share the navigation path. Scroll over faders,
clocks, track controls, notes and regions to navigate their container without
editing. With no scrollable parent the gesture does nothing. Pinch zoom and
click-drag editing are separate. Embedded native plugin views lose wheel input.
Separate third-party windows may handle events outside this path.

Track and bus plugin Undo checks pending edits and, for manual controls, can
compare saved plugin state on demand for an unreported change. Plugin toolbar
Undo and Redo only step a matching setting at the top of session history.
Use Edit > Undo for intervening edits. Automation and recording exclusions
remain. State must be reported or serialized by the plugin.

Type a VS value and press Return. Closing keeps it active. Click VS again
to restore normal speed. Check 50%, 75%, negative semitones and external sync.
Check the black MASTER header selected and frozen. Open each Hearing
Compensation prompt after moving Preferences between displays and near edges.
Interactive validation of these changes is pending.

## Piano-roll click to locate

With Click to Locate enabled, use the selection tool in a timeline MIDI
region's piano roll. A plain left click on the grid or a note seeks to the
exact pointer time on release and preserves the transport state. Draw mode,
modified clicks, drags, cue triggers, recording and external sync are excluded.
Check both docked and separate windows with a trimmed, horizontally scrolled
region across tempo changes. Test stopped and rolling clicks, note selection,
resizing, marquee selection and drawing. Interactive validation is pending.

## Experimental Kilohearts macOS VST3 editor fix (2026-12-14)

This isolated source candidate is based on the delivered 9.10.90 revision
`3633658453cebdabfbe47855889d54368a3d956f`. The reported crash is a main-thread
AppKit geometry trap in HeartCore 2.4.6 on editor opening (`width is NaN`).
For Kilohearts only, initialize a positive-size Cocoa container, defer native
attachment until a real NSWindow exists, avoid early custom scaling and
host-forced child-view resizing, and allow plugin-requested dimensions.
Reject invalid or recursive macOS VST3 resize requests at the host boundary.
The plugin DSP, presets, state loading, and saved session format are unchanged.
The generic editor's reported feedback mismatch is a separate unverified
parameter-state issue; this candidate does not attempt to rewrite plugin state.

Validation required: compile with the pinned official stack; on an Apple Silicon
Mac running macOS 26, open old and fresh Kilohearts Delay, Reverb and Compressor
VST3 editors, reopen them, change parameters and save/reload a COPY of an existing
session. Verify audible delay feedback against displayed feedback and confirm
other VST3 editors still open and resize. A hard trap entirely inside a plugin
cannot be guaranteed recoverable in the host process. No native runtime result
or compilation is claimed for this candidate.

## Fader divider and compact transport controls

The Fader row uses a flat, square-corner gray band, 150% of the normal processor row's requested height, with centered bold white FADER text and no LED. The inactive state uses a darker flat gray. Its context menu provides activation/deactivation; the gain stage remains movable. Processor rows have additional clickable insertion spacing. Clip removal is labeled Delete, and plugin Delete is the final context menu action. The seven main transport controls use 30 logical pixels rather than 40. Native interactive verification is still required.

## Native history fixture correction

Native ARM checks of 9.10.85 and 9.10.86 passed archive identity, signatures,
application version launch and creation of an empty 48 kHz session. The history
driver passed its core plugin checks, then timed out while preparing MIDI data
for the lifecycle tests. The fixture called `MidiModel::sync_to_source()` while
the source still owned that model, causing a model read-to-write self-lock.

The fixture now uses the application's existing `MidiSource::session_saved()`
path, which temporarily detaches the model during persistence. It checks that
the model is retained, no longer edited and still contains the expected note.
No production MIDI, folder, route-undo or UI code is changed by this correction.
Native history timeouts now capture a thread sample before stopping the test;
the existing 180-second limit and failure behavior remain in place. The complete
corrected native suite must pass before its later lifecycle checks are claimed
as verified. Interactive UI, hardware audio and third-party plugins remain
separate checks.

## Track header pan controls removed (9.10.88)

The pan controls added beneath the track-header gain sliders in 9.10.86 are
removed at the user's request. This restores the earlier header layout and
minimum-height behavior, including the original MIDI pitch-range layout.
Previously saved or manually resized track heights are retained.

Panning remains available in the editor mixer and mixer strips. Existing pan
values, stereo width, routing and automation are unchanged. The active-track
outline, EDITING banner, enlarged pre-Fader insertion space, MIDI piano-roll
changes, folder tracks and track creation/deletion Undo remain in place.

The native test-fixture correction from 9.10.87 is retained. That version's
exact recovery package passed all eight native ARM checks on macOS 15.8.3,
including the complete history driver and signatures before/after execution
(workflow run 48917285577). The 9.10.88 build and native results must be recorded
separately; interactive UI, hardware audio and third-party plugins are not
covered by those automated checks.

## Editor mixer track indicator and plugin insertion space

The left editor mixer shows a white-outlined **EDITING** banner with its current
track or bus name immediately above the processor list. The corresponding
track header has a continuous white outline. The indicator follows the route
actually bound to that processor list, independently of keyboard focus and
multi-track selection. Renaming the route updates the banner; long names use
an ellipsis and a full-name tooltip. The regular mixer strips do not show the
additional banner.

The header outline uses the existing frame border around the controls and
meters, with no extra layout padding or input overlay. The adjacent MIDI
pitch-range control remains outside that frame. Switching tracks, hiding the
left strip, removing its route and closing the session update or clear the
indicator. A hidden or collapsed child track is not represented by marking
its folder as the plugin target.

Processor lists now reserve 20 logical pixels (scaled with the UI, minimum 12)
above their first displayed processor. Right-clicking, double-clicking or
dropping a plugin in this area targets insertion before that processor: before
**Fader** on a fresh track, or at the start of an existing chain. The padding
does not create a processor row or change list/reordering indices. Blank-area
double-clicks refresh their insertion position from the click location.

Manual acceptance on macOS: switch and multi-select tracks, rename the current
track, open a plugin window, hide/show the left mixer, and remove its current
route. Check the outline with the Master frozen and after vertical scrolling.
On a new track, use the enlarged gap with the plugin selector, Favorites, Last
Plugin and drag/drop; confirm each inserts before Fader. Repeat with an existing
chain and check later insertion/reordering positions. Source/geometry checks
and successful compilation do not establish native GUI interaction results.

## MIDI piano-roll Undo and pinch zoom

Undo/Redo now follows the focused piano-roll editing context from the note
grid, toolbar/inspector and separate piano-roll window. The main Edit menu
uses that local history while it has focus, including its labels and enabled
state. Existing customized Undo/Redo shortcuts are respected. An empty local
history consumes the shortcut instead of undoing an unrelated timeline or
track action. Text fields receive their own keyboard handling first. MIDI
commands and region/history lifecycle are unchanged.

Native Mac pinch now also zooms the piano-roll time axis, anchored at the
pointer over its note/controller grid. It uses the region's local tempo map,
accounts for the fixed keyboard/label gutter and follows the existing trackpad
pinch preference. Timeline and embedded piano-roll callbacks can share a
window; separate windows register independently. Hiding or closing a roll
removes only its callback.

Manual acceptance remains required on macOS: add, move, resize and delete MIDI
notes; Undo/Redo with the grid, toolbar and inspector focused; use the Edit
menu; verify text fields and empty local history; repeat in embedded and
separate windows. Pinch in note/controller areas after horizontal scrolling,
hide/reopen the roll, and verify timeline pinch still works after closing it.
Source review does not establish physical trackpad or GUI runtime behavior.

## Folder tracks and track creation/deletion Undo

**Track → New Folder Track...** (also in **Session**) creates an empty stereo
folder below the lowest highlighted track. Selecting a folder or one of its
members puts the new folder after that whole group. Selecting only pinned
headers places it at the top of the scrolling tracks. With no track selected
it goes at the bottom. The selection stays outside the new folder.

The editor header shows the name you typed, with a small folder icon beneath
the disclosure arrow. Click either mark to expand or collapse the folder.
To group existing tracks instead, right-click a track header and choose
**More → New Folder from Selected Tracks...**. This creates a bus wide
enough for the selected tracks.
On Mac, Command-click track headers to select separate tracks or Shift-click
to extend the selection. Selected headers have gold outlines. Drag the
name or blank header of any selected track onto a folder. The folder turns
blue and shows a count for a multi-track drop. Release to group the tracks
and expand the folder. One Undo restores the previous memberships while
the session is open. A drop into an incompatible folder is rejected and
the editor attempts to restore any routes already moved. Check a selection
of nonadjacent tracks, an existing folder member, a collapsed destination
and Undo/Redo. Pinned tracks retain their pins. You can also use
**More → Move to Folder**. Click **▼** at the left of the folder name to
hide its tracks and automation lanes, or **▶** to show them again. A track
individually hidden with **Hide** stays hidden. Collapsing keeps playback,
routing and plug-ins unchanged. **More → Remove from Folder** restores
the previous audio outputs. The Tracks & Busses sidebar also accepts
drops on folders and its arrows control the main editor. It keeps its
flat list so the individual visibility controls stay accessible.

A folder is a normal audio bus: its fader, mute, solo and effects act on the
combined audio while each member retains its own controls and plugins. Pure
MIDI tracks can be folder members without changing their MIDI output routing.
Membership, original audio destinations and collapse state are saved in the
session. Deleting a folder releases its members and restores their original
audio destinations. Unavailable external ports cannot be recreated. Nested
folders and routing that would create feedback are rejected. A folder must have enough inputs for each track. A new folder made from
the selection uses the required width.

Normal track and bus creation/deletion now enters the existing **Edit > Undo**
history (Cmd+Z on Mac), with Redo supported. Creating multiple tracks in one
operation is one history entry. Deletion snapshots route/plugin state and
connections, retains the original playlist objects and media, and restores the
original route and processor IDs. Folder restoration includes membership and
incoming sends. Existing plugin-history commands resolve restored routes by
their stable IDs. Earlier automation-envelope commands are rebound to the
restored automation lists by their saved IDs, preserving Undo without moving
old owner pointers or playback callbacks into the new track. Session loading,
history replay and teardown do not create
new creation/deletion entries. Master/monitor/special buses and VCAs are outside
this history. These new commands are available while the session remains open;
they are not restored as reusable commands after closing/reopening it.

The existing native integration driver now exercises audio/MIDI/bus creation,
repeated delete/restore, real audio and MIDI content, gain/plugin state, sends,
folder routing, previous timeline and automation-envelope edits, and save/reopen. These checks must run
on the native runner before a runtime pass is claimed. UI dragging, physical
trackpad behavior, and third-party plugin editor/state behavior remain separate
interactive checks. The pinned production compiler, SDK, dependency recipe,
configuration and packaging are unchanged.

## Track header colors

Audio and MIDI track headers now follow their track color, using a darker
tint so existing light labels remain readable. Changing the track color updates
its header immediately. Selected track headers use a brighter tint of the same
color; selection and theme changes refresh the header explicitly because
Ardour selects tracks by changing widget names rather than GTK widget states.
Waveform colors and individual clip color overrides retain their existing
behavior. The timeline and region background painting is unchanged, preserving
the dark gray background used by the current theme and preferences.

This change is based on the latest 9.10.79 source on
`km/follow-drums-tempo-map`, including the corrected vertical scrolling and
optional first-track freezing. Continue UI builds on this branch so they retain
the newer features and compatible v2 build caches. The older
`km/macos-official-stack` branch does not contain these later changes.

The separate native package check uses the supported `macos-15` Apple Silicon
runner pool. The last three attempts on `macos-26` were cancelled before any
runner or test step was assigned. The production Intel cross-build, pinned
compiler and SDK, dependency recipe, cache identity checks and package
verification are unchanged. The native check still runs against the exact
finished archive without modifying it.

Interactive acceptance: recolor two tracks, select and deselect each, reopen the
session and change theme; confirm the header follows its track, the selected
header remains distinguishable, and the gray area behind the waveform stays
gray. Compilation and package smoke checks do not constitute this visual test.

## FX bypass on tracks, buses and Master

Click **FX** on a header to bypass processing temporarily. The button
turns yellow in the default theme. Click again to restore each plug-in's
previous state, including any that were already bypassed.

- **Master, ordinary buses and folder buses** bypass the plug-ins before
  and after that bus's fader. Sends, external routing, gain, pan and
  output stay active. A folder's FX button leaves its member tracks alone.
- **Audio and MIDI tracks** bypass effect inserts, external inserts and
  sends. Instruments, internal monitoring, region effects and downstream
  processing keep running. Freezing a track ends the audition before
  rendering. Already frozen tracks keep FX disabled.

The host bypass leaves native plug-in controls and automation intact.
Saving while bypassed preserves the original states for reopening. Newly
added processors join the audition. Avoid changing individual bypass
controls during the audition.

The native route-history checks cover Master, regular and folder buses,
pre- and post-fader effects, mixed states, sends, routing and reopening a
saved song. On Mac, also click the header buttons during playback, check
the yellow indicator and add a plug-in while bypassed.

## Undo for rendered pitch and time edits

Pitch Shift and Time Stretch render first. Once the render succeeds, the
editor replaces the selected regions and records the changes in one undo
transaction, including playlist layering. A cancelled render leaves the
previous edit available to Undo. Stretching several MIDI regions uses each
region's own position or end anchor.

## Individual clip colors

Select one or more audio or MIDI timeline regions and use Clip Color... in
the Region menu or context menu. Reset Clip Color restores the inherited
track/theme color. The optional RGBA override is a Region property, saved in
the session and copied by the existing Region copy/split constructors. Color
changes participate in normal edit Undo/Redo. Selection/recording indicators
retain their normal appearance. Test selecting just one region, changing its
color, undo/redo, reset, split/copy, track recolor, and save/reopen on macOS.

## Return on Play

Transport > Return on Play is an opt-in, session-saved alternative to Auto Return.
It leaves the playhead at stop and starts ordinary Play (including Space) from
Ardour's last playback-start or explicit locate position. Enabling either mode
turns the other off. Follow Playhead is independent. Recording, externally
synchronized playback, explicit loop/range/preroll commands retain their normal
semantics. Follow Range's implicit range play does not force an immediate return
when this option is active.

Native macOS validation: enable Follow Playhead and Return on Play, locate to A,
play to B, stop, confirm B remains, press Play, confirm playback starts at A;
stop again, locate to C and confirm repeated playback starts at C. Test both
Space and the Play/Stop buttons; test toggling modes, loading another session,
recording, and explicit loop/range playback. These are required manual checks,
not a claim of completed native validation.

## First version

The first Apple Silicon version contains these six changes:

1. Horizontal timeline zoom with the trackpad pinch gesture.
2. Plain clicks on the track editing surface move the playhead, while clip
   drags, trimming, modifiers and the existing `P` command keep their roles.
3. Solo, Audition and Feedback indicators beside Punch Out.
4. A live dB readout at horizontal track-header gain faders, on hover and drag.
5. Transport buttons centered beneath the main time readouts.
6. The name **KM Ardour**, a distinct KM icon and separate preferences.

That first version did not include plugin parameter undo or native macOS file
dialogs. The current implementation is described in
[native dialogs and plugin undo](native-dialogs-plugin-undo.md).

## Earlier pinch zoom removal (performance diagnostic)

An earlier diagnostic revision removed custom macOS trackpad magnification, including its
application-wide event filter, gesture implementation, editor state, and
preference. Ordinary scroll and zoom controls remain unchanged. This isolates
the custom gesture code as a possible source of UI stalls; it does not establish
that the stalls are fixed. Test the same session, normal pointer movement,
scrolling, playback, and shutdown on the user's Mac. The pinned official-stack
build recipe and prior plugin undo and toolbar changes are retained.

The current revision restores pinch zoom through an editor-specific native
view responder. It does not reinstall the application-wide event filter. The
gesture is enabled by default under Preferences > Editor > Scroll and Zoom
Behaviors.

## Toolbar revision

The December 3 interface mockup adds these layout changes to that baseline:

- Seven larger transport buttons, centered below the two clocks. Their order
  remains Start, End, Loop, Play Range, Play, Stop and Record.
- The primary clock's tempo/time-signature information and secondary clock's
  sync-source information sit to the left of the clocks. Secondary details
  such as external sync delta remain available below its source indicator.
- MIDI Panic and Metronome remain small and sit below the recording-mode
  selector. Hiding optional recording controls does not hide these utilities.
- Audition and Feedback sit above a wider Solo indicator beside Punch Out.

The large controls use 40 logical pixels, utilities retain their 20-pixel
minimum, and Solo has a 64-pixel minimum width, all through the existing UI
scale. This layout applies to the main toolbar; the separate Big Transport
window retains its existing layout. Clock formats, visibility preferences,
button actions and shortcuts retain their existing behavior.

Build **9.10.28**, source `5923b8f6ff96732c4474d0c951b6434e4ba6622c`,
passed compilation and bundle verification in the unchanged
[official-stack workflow](https://github.com/km999metz/KM-Ardour/actions/runs/47154092571).
The delivered ZIP SHA-256 is
`759e1e218280b9e7e8a84ec9b2794a31e6323d6013e57452cb33308aafed0055`.
Its [build record](validation/toolbar-9.10.28-build.json) records the package
identity and verification limits. The additional
[native ARM check](https://github.com/km999metz/KM-Ardour/actions/runs/47160225778)
was still queued at that record's timestamp; no native launch or visual-layout
result is claimed for this revision there. Consult that run for any later result.

## Plugin insertion/deletion undo (historical first implementation)

Ordinary audio effect inserts on tracks and buses are entered in the normal
session undo history. The command name identifies the effect and destination
track/bus. This covers the plugin selector, plugin-browser drops, copying/pasting
inserts, and explicit deletion, including the idle-delete shortcut. Multiple
inserts/deletions are recorded individually. Undo of deletion and redo of
insertion reconstruct the plugin with its saved XML state, processor ID and
visible chain position; undo of insertion captures the latest settings first.
Other inserts are not reset.

This is deliberately session-local: these undo entries are discarded when the
session is reopened. Parameter edits, instruments/replacement/fan-out, external
sidechain inserts, routing/sends, cut, cross-track moves, and processor
reordering are not included. Restoration is subject to plugin availability,
state support, and I/O compatibility. A failure is reported in the log rather
than applying a full-route reset. No new dependencies or build settings.

Manual validation on a disposable session: add a Waves VST3 effect to a bus,
undo and redo; configure its parameters, delete it, undo and compare settings
and position; repeat on a mono track and with an AU; test existing timeline
undo and redo ordering, reopening the session, and a failed plugin insertion.
Verify bypass state, no duplicate insert, and unchanged unrelated plugins.
These are test cases, not completed runtime tests.

## Native macOS dialogs and expanded plugin undo

The current revision replaces the bundled toolkit's macOS file-chooser backend
with AppKit panels and adds session undo for plugin settings, grouped plugin
chain edits and instrument restoration. See the
[implementation and acceptance checks](native-dialogs-plugin-undo.md) for exact
coverage and limitations. The official compiler, SDK, dependency stack and
production configure flags are unchanged. A separate Apple Silicon validation
job checks the finished archive without modifying or re-signing the app.

## Build baseline for future revisions

On **2026-12-03**, the user reported that the delivered **9.10.26**
official-stack build "works better" and requested that future revisions use
the same build configuration. Preserve the pinned compiler, SDK, dependency
recipe, configure flags and packaging workflow described below when making
further source or interface changes. [Project instructions](../../AGENTS.md)
record this requirement for subsequent work.

### Temporary hosted-runner recovery (2026-12-11)

GitHub cancelled a `macos-15-intel` build before checkout or compilation after
failing to acquire a hosted runner, with runner-acquisition and internal-server
error annotations. A second attempt failed the same way before compilation.
To provide a narrowly scoped recovery path, the workflow accepts the explicit
`km/recovery-macos26` branch. Only that exact branch selects `macos-26-intel`
and uses `/Applications/Xcode.app/Contents/Developer` for bootstrap. The normal
branches keep `macos-15-intel` and their Xcode 16.4 bootstrap path. The separate
native ARM package check continues to use `macos-15`.

GitHub's [available-image table](https://github.com/actions/runner-images/blob/main/README.md)
lists `macos-26-intel` as an x64 label. Its
[macOS 26 image manifest](https://github.com/actions/runner-images/blob/main/images/macos/macos-26-Readme.md)
lists `/Applications/Xcode.app` as the default Xcode alias. This bootstrap
selection does not select the production compiler: `prepare-apple-clt.py`
still extracts and verifies the same pinned CLT 13.2 packages, replaces
`DEVELOPER_DIR` and `SDKROOT`, and requires the exact Apple clang
13.0.0 (`clang-1300.0.29.30`) and macOS SDK 12.1. Its existing C++17 probes
compile/link x86_64 and ARM64 and execute the x86_64 probe before the dependency
build starts. No compiler, SDK, dependency recipe, deployment target,
production flags, cache checks or packaging checks are relaxed by this path.

**The recovery host has not been validated.** Actual toolchain probes,
dependency compilation, app compilation and bundle verification must be
recorded before claiming success. Native ARM launch/session results remain a
separate check. Because the full Mac host identity is part of both cache keys,
dependency stages and object files start cold on macOS 26; verified CLT/source
download caches can still be reused. Runner allocation and successful use of
the old compiler on the new host are not guaranteed by this workflow change.

## Official dependency rebuild

The first Apple Silicon build launched on the user's M2 Mac, and the user
confirmed that all six interface changes worked. Loading an existing song and
subsequent responsiveness were worse than the stock application. That prompted
this branch's rebuild using Ardour's published Apple Silicon dependency recipe.
The cause of the performance difference has not been established.

The **KM Ardour official dependency stack** workflow uses upstream
`x-applearm.sh` from `ardour/ardour-build-tools` at
`3cbf14d1c2c556f327534141c848ff63460df91f`. It retains the exact library releases,
Ardour's patches and recipe options, including GLib 2.56.4, Cairo 1.16.0,
Pango 1.42.4 and the patched libsndfile 1.1.0 source. All 68 source downloads
are pinned by SHA-256 and retrieved over certificate-verified HTTPS.

The upstream recipe runs on Intel and cross-compiles ARM64. The adapter uses
isolated directories and successful-stage checkpoints. It records any required
host configuration adjustments. Cairo explicitly receives the macOS backend
options from the same upstream `build-stack`: Quartz enabled, Xlib and XCB
disabled. This prevents detection of the hosted Mac's unrelated Intel X11
headers and libraries. Pango explicitly links CoreFoundation for the Apple
language APIs already used in its source. Rubber Band's package version metadata
is populated from its verified source header. The old Homebrew-only toolkit visibility
workarounds have been removed; the six custom runtime features are preserved.

### Fidelity and validation limits

The reference is the **published post-9.10 nightly profile**, not an independently
verified manifest for the stock 9.10 installer. That reference uses Apple clang
13.0.0 from an Xcode13.2 installation. Apple's public Software Update catalog supplies **Command Line Tools13.2**,
whose actual payload contains the same **Apple clang13.0.0 build1300.0.29.30**
and **SDK12.1**. The workflow verifies package signatures and hashes, extracts
these tools into an isolated directory and requires successful native and ARM
C++17 compile/link probes. It does not run an installer. The build host remains
Intel macOS15 on normal branches; the explicit recovery branch above is a
separate, unvalidated host exception. The published reference host is Intel
BigSur. Compiler parity
and host parity are recorded separately rather than claiming identical hosts.
Ardour is configured with the published optimized ARM flags and weak JACK
linkage; KM branding, the isolated stack path and disabled phone-home setting
remain intentional customizations.

Build **9.10.26** completed successfully from source
`ac869f3d8c7a229c84deb4413e68e5c076937a97` in
[the official-stack workflow](https://github.com/km999metz/KM-Ardour/actions/runs/47050851355).
Compilation, ARM64 dependency closure, required resources, minimum OS consistency
and strict ad-hoc signature checks passed. The packaged ZIP's SHA-256 is
`7ce98faeef437ce28cabbdc207a6e0127b5e92cd687993bd0edcaeecdd0cac13`.

[A separate native ARM workflow](https://github.com/km999metz/KM-Ardour/actions/runs/47059022741)
downloaded that exact archive and passed signature verification, command-line
application launch and creation of a valid 48 kHz dummy-backend session on
macOS 26.7.2. The app was not modified or re-signed for that check. Its
[recorded result](validation/official-stack-9.10.26-native-arm64.json) preserves
the package and source identities. Build-time metadata still correctly says the
Intel builder did not run the ARM executable; the later native check is recorded
separately.

The user's "works better" report is evidence of an improvement in their use of
this rebuild. It is not a controlled performance comparison or confirmation
that all responsiveness, beachball or shutdown issues are resolved. Automated
validation covers launch and dummy-session creation; it does not cover
interactive playback, plug-in windows, gestures or the user's full song. The
app is not Apple notarized.

Optional GM synth and video helpers use verified upstream archives. Availability
is recorded in the packaged component manifest. Commercial Harrison demo
plug-ins are not bundled. The original Homebrew build workflows remain in the
repository for historical reference only; new revisions use
`.github/workflows/km-macos-official-stack.yml`.

### Build entry points

The workflow selects the verified isolated Apple13.2 toolchain and records an
absolute `KM_PYTHON3` before the
upstream bootstrap installs Python2 for its legacy build tools. It then runs:

```sh
python3 tools/km/prepare-apple-clt.py --cache "$RUNNER_TEMP/km-apple-clt13-downloads" \
  --root /tmp/km-apple-clt13 --logs km-build-logs
# The workflow exports the verified DEVELOPER_DIR and SDKROOT for later steps.
python3 tools/km/fetch-official-sources.py --cache "$RUNNER_TEMP/km-official-sources"
python3 tools/km/build-official-stack.py \
  --source-checkout "$RUNNER_TEMP/km-official-build-tools" \
  --source-cache "$RUNNER_TEMP/km-official-sources" \
  --root /tmp/km-official-stack --logs km-build-logs --jobs 4
bash tools/km/compile-official-arm64.sh
KM_CROSS_BUILD=1 KM_OFFICIAL_STACK=1 \
  KM_STACK_PREFIX=/tmp/km-official-stack/gtk/inst \
  bash tools/km/package-macos.sh
```

The scripts produce the recipe/compatibility record, exact dependency manifest,
configure output, compiler/SDK versions and bundle verification under
`km-build-logs`. Keep the full app archive intact when transferring it to a Mac.

## Branding

The official-stack workflow runs `python3 tools/km/branding.py prepare` before
configuration. Its full configure command in `compile-official-arm64.sh`
includes `--program-name='KM Ardour'` and `--versioned`.
`PROGRAM_NAME` selects `~/Library/Preferences/KM Ardour9` and
`~/Library/Caches/KM Ardour9`, separate from stock Ardour. No preferences or
sessions are migrated or replaced automatically.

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

## Historical build commands

These commands document the earlier Homebrew builds. **Do not use them for
new KM Ardour revisions**; use the official-stack workflow and build entry
points above.

The native Homebrew workflow used:

```sh
python3 tools/km/branding.py prepare
bash tools/km/macos-homebrew-compile.sh
bash tools/km/package-macos.sh
```

The earlier Intel-hosted cross-build used Homebrew bottles:

```sh
bash tools/km/cross-compile-arm64.sh
KM_CROSS_BUILD=1 KM_STACK_PREFIX=/tmp/km-arm64 bash tools/km/package-macos.sh
```

## Acceptance checks on a Mac

- Launch KM Ardour alongside the installed stock app; confirm its Dock icon,
  app menu, About name and separate preferences directory.
- Open a copy or snapshot of an existing session and check playback and saving.
- Confirm pinching no longer changes timeline zoom; verify ordinary two-finger
  scrolling and standard zoom controls still work.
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
- [Published ARM64 build host](https://nightly.ardour.org/i/A_MAC_arm64/info.txt)
- [Published ARM64 build log](https://nightly.ardour.org/i/A_MAC_arm64/build_log.txt)

## Reversion of macOS file panels

The requested native macOS Open/Save replacement has been reverted. The original GTK file selection dialogs are used again. Plugin undo, pinch zoom and the new independent-ear hearing EQ are retained.


## Experimental Follow Drums tempo-map action (development branch)

The new `share/scripts/KM_Follow_Drums.lua` EditorAction reads **one selected
Drums audio region** using the bundled QM Vamp BarBeat tracker. It previews
measured bar positions and quarter-note BPMs, rejects outliers or pre-existing
tempo changes, and generates a per-bar 4/4 tempo map anchored to detected
bar positions. Imported audio is **not** stretched or moved intentionally;
verify any beat-locked MIDI material and all audio alignment after application.
Create a separate session snapshot before testing. A zero or multi-bar intro
can be accommodated; non-aligned short intros are rejected rather than
silently producing a displaced grid. Changing tempo maps does not enable
pitch-preserving slow practice/playback; Ardour's VariSpeed is distinct.

Validation to date: Lua syntax parse and an isolated headless API stub test
using five artificial downbeats (four 120 BPM markers). This is **not** a
successful native Ardour run or an end-to-end audio-analysis test. Test the
bundled plugin's timestamps, tempo-map semantics, preserve existing audio
positions, and compare grid/downbeats on a real Suno stem before release.

Keep the official-stack compiler, dependency manifest and packaging recipe
unchanged. The feature branch adds only itself and `share/scripts/**` to
the build workflow's push triggers for isolated validation.

## Original stereo-center headphone calibration (historical)

Preferences > Hearing Compensation > Calibrate stereo center starts a local
adaptive center-localization check with the imported audiogram as a prior.
Stop transport, explicitly approve the actual headphone output, disable any
spatial or personalized headphone DSP and use a comfortable normal volume.
Eight common narrow-band noise bursts are presented at candidate left/right
gains, with an adaptive bracket on the same whole-dB grid as the monitor FIR.
A repeated centered response or adjacent crossing determines the band result;
an unbounded result or failed broadband center check leaves the old settings
unchanged. The common gain is kept as close to the NAL-R prior as permitted by
0–12 dB per-ear limits. Results are keyed to exact audiogram rows and the
approved output name in local preferences; identical hardware device names
cannot distinguish physically different analog headphones. Reset restores
the audiogram-only result for that profile/output.

Calibration sounds are finite, explicitly triggered, peak-bounded to -20
dBFS and confined to the approved two-channel physical output. The transport
must be stopped; recording, export, engine interruption and route changes
cancel tests. Digital amplitude is not acoustic SPL. All trial bursts and the final broadband check use the same FIR design as
normal monitoring. Follow with a manual mono-vocal verification. This is a single-level experimental monitoring calibration, not
a clinically validated fitting. No audiogram or results are transmitted.

The helper test checks bracketing, limits, exact device/profile keying and
noise bounds. Native acceptance requires physical headphones: cancel without
saving, run all bands, switch headphones, reopen preferences, verify a centered
mono voice and confirm recording/export are unchanged. A runner cannot verify
perceived localization or actual headphone sound pressure.

## Simplified export filename and track menu

The Filename field starts with the open snapshot's name each time you
open Export. For example, opening `Passing thru v67.ardour` suggests
`Passing thru v67`. Selecting WAV adds `.wav` to the output. You can edit
the name for this export or load a preset with its own names. Clearing
the field uses the current snapshot name. The export engine still handles
separate channels, stems and multiple formats.

To check on Mac, export a file under a custom name. Reopen Export and
verify that the song name returns and the folder stays the same. Switch
to another snapshot and confirm the new version appears. Type a different
name, switch formats and check the preview. Verify that a matching file
still triggers the overwrite warning.

Track context menus say Delete instead of Remove. The confirmation and
deletion action are unchanged.

## Optional first-track freezing and scrolling correction

Right-click the first Master track's header and check **Freeze First Track**
to hold that row in place. Uncheck the same item to let it scroll normally.
The choice appears only on the first Master row. Freezing is off by default;
the new `freeze-first-track` preference intentionally does not inherit the
automatically enabled `pin-master-track` preference introduced in 9.10.77.
After an explicit choice, the new preference is saved normally.

The frozen row is excluded from the logical top used by vertical track-step
scrolling. This corrects the 9.10.77 loop where every downward gesture selected
the first scrolling row but left the scroll position at zero. Upward stepping
also reaches zero from a partly visible first row, while merely selecting the
visible Master leaves the remaining tracks in place. Page and line scrolling
use the actual scrollable page bounds, and the GTK controls layout owns those
bounds when the window or frozen row changes size. Master automation lanes
continue to scroll. The opaque Master backdrop intercepts clicks that would
otherwise reach hidden regions beneath it.

`python3 tools/km/tests/editor_scroll_check.py` compiles and exercises the
actual production scrolling methods using adjustment and track-geometry
fixtures. It covers frozen and unfrozen rows, unequal heights, repeated
down/up movement, partial rows, automation lanes, hidden rows and scroll
limits. Running it with `--revision cedc5e2682d163797814262322d738f2e8f46a01`
reproduces the old failure on the first downward step. The official-stack
workflow runs this regression check with the selected Apple compiler before
building the application; the production toolchain and package recipe are
unchanged.

These checks do not synthesize a physical Mac trackpad or validate GTK drawing.
Interactive acceptance: with freezing off and on, scroll both directions over
track headers and the timeline, toggle while already scrolled, resize the
window, expand Master automation, and confirm covered regions cannot be
selected through the frozen row. The native package smoke test remains a
separate launch/session check, not validation of these interface interactions.

### Build cache separation after a hosted Mac update

The first 9.10.78 build attempt (run 48424695185) restored the 9.10.77
dependency cache built on macOS 15.7.9 / 24G830 onto a macOS 15.8.3 / 24H241
host. The existing strict toolchain identity check rejected that cache before
compilation. Dependency-stage and incremental-object cache keys now include
the full verified toolchain fingerprint already used by the build adapter,
including the Mac host identity. There is no fallback to the old incompatible
cache namespace. A new host therefore rebuilds from the verified source
archives and then saves its own compatible cache. Source-download and Apple
toolchain-download caches remain reusable because their checksums are pinned.
The compiler, SDK, dependency versions, build flags, cache validation guard
and package verification are unchanged.
