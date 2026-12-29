/* KM Ardour route lifecycle integration checks. GPL-2.0-or-later. */
#include <array>
#include <cmath>
#include <cstdio>
#include <fstream>
#include <functional>
#include <iostream>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

#include "common.h"
#include "pbd/memento_command.h"
#include "pbd/property_list.h"
#include "ardour/amp.h"
#include "ardour/audio_track.h"
#include "ardour/audioengine.h"
#include "ardour/audioregion.h"
#include "ardour/automation_list.h"
#include "ardour/file_source.h"
#include "ardour/km_plugin_groups.h"
#include "ardour/km_plugin_rename.h"
#include "ardour/km_track_color.h"
#include "ardour/lua_api.h"
#include "ardour/midi_model.h"
#include "ardour/midi_region.h"
#include "ardour/midi_source.h"
#include "ardour/midi_track.h"
#include "ardour/playlist.h"
#include "ardour/plugin_insert.h"
#include "ardour/port.h"
#include "ardour/region_factory.h"
#include "ardour/send.h"
#include "ardour/session.h"
#include "ardour/sndfilesource.h"
#include "ardour/source_factory.h"

using namespace ARDOUR;
using Temporal::Beats;
using Temporal::timecnt_t;
using Temporal::timepos_t;

namespace {

void require (bool condition, std::string const& message)
{
	if (!condition) { throw std::runtime_error ("Route history: " + message); }
}

bool close_to (double a, double b)
{
	return std::abs (a - b) < 0.0001;
}

void settle_controls ()
{
	// Some controls are queued for the real-time thread even while stopped.
	require (LuaAPI::wait_for_process_callback (2, 1000), "dummy engine applies queued control changes");
}

struct Fixture {
	PBD::ID sink, audio, peer, midi, pure_midi, folder;
	PBD::ID audio_playlist, audio_region, audio_source, midi_region, midi_source;
	PBD::ID eq, instrument, send;
	samplepos_t audio_position = 512;
};

std::shared_ptr<Route> route (Session& session, PBD::ID const& id)
{
	auto result = session.route_by_id (id);
	require (bool (result), "route restored with its original ID " + id.to_s ());
	return result;
}

std::shared_ptr<Track> track (Session& session, PBD::ID const& id)
{
	auto result = std::dynamic_pointer_cast<Track> (route (session, id));
	require (bool (result), "restored route is a track");
	return result;
}

std::shared_ptr<PluginInsert> insert (Session& session, char const* uri)
{
	auto result = std::dynamic_pointer_cast<PluginInsert> (LuaAPI::new_plugin (&session, uri, LV2, ""));
	require (bool (result), std::string ("load bundled plugin ") + uri);
	return result;
}

void connect_audio (std::shared_ptr<Route> from, std::shared_ptr<Route> to)
{
	require (from->output ()->disconnect () == 0, "disconnect original audio outputs");
	for (unsigned c = 0; c < 2; ++c) {
		require (from->output ()->connect (from->output ()->nth (c), to->input ()->nth (c)->name ()) == 0,
			"connect stereo audio channel");
	}
}

void check_audio_connection (std::shared_ptr<Route> from, std::shared_ptr<Route> to)
{
	for (unsigned c = 0; c < 2; ++c) {
		require (from->output ()->nth (c)->connected_to (to->input ()->nth (c)->name ()),
			"stereo output connection retained");
	}
}

void seed_audio (Session& session, Fixture& f)
{
	auto a = track (session, f.audio);
	auto source = std::dynamic_pointer_cast<SndFileSource> (SourceFactory::createWritable (
		DataType::AUDIO, session, session.new_audio_source_path ("history-fixture", 1, 0, false), 48000));
	require (bool (source), "create in-session audio source");
	std::vector<Sample> samples (2048, 0.125f);
	require (source->write (samples.data (), samples.size ()) == samplecnt_t (samples.size ()), "write audio fixture");
	source->flush ();
	source->flush_header ();
	source->done_with_peakfile_writes ();
	PBD::PropertyList properties;
	properties.add (Properties::name, std::string ("Lifecycle audio region"));
	properties.add (Properties::start, timepos_t (samplepos_t (64)));
	properties.add (Properties::length, timecnt_t (samplepos_t (1024)));
	auto region = RegionFactory::create (source, properties);
	require (bool (region), "create audio region");
	region->set_clip_color (0x3d89baff);
	a->playlist ()->add_region (region, timepos_t (f.audio_position));
	f.audio_playlist = a->playlist ()->id ();
	f.audio_region = region->id ();
	f.audio_source = source->id ();
	a->gain_control ()->set_value (0.4, PBD::Controllable::NoGroup);
	a->mute_control ()->set_value (1.0, PBD::Controllable::NoGroup);
	auto eq = insert (session, "urn:ardour:a-eq");
	require (a->add_processor (eq, PreFader) == 0, "add audio EQ");
	require (LuaAPI::set_plugin_insert_param (eq, 1, 5.5f), "set audio EQ parameter");
	eq->deactivate ();
	f.eq = eq->id ();
}

void seed_midi (Session& session, Fixture& f)
{
	auto m = track (session, f.midi);
	auto source = std::dynamic_pointer_cast<MidiSource> (SourceFactory::createWritable (
		DataType::MIDI, session, session.new_midi_source_path ("history-notes"), 48000));
	require (source && source->model (), "create MIDI source and model");
	auto model = source->model ();
	std::unique_ptr<MidiModel::NoteDiffCommand> command (model->new_note_diff_command ("Fixture note"));
	command->add (std::make_shared<Evoral::Note<Beats>> (2, Beats (1, 0), Beats (1, 0), 67, 93));
	model->apply_diff_command_only (command.get ());
	model->set_duration (Beats (4, 0));
	/* Use the normal save path: it detaches the model while flushing it, so
	 * sync_to_source does not re-enter that model's write lock under its read lock. */
	source->session_saved ();
	require (source->model () == model && !model->edited () && model->n_notes () == 1,
	         "write MIDI fixture through the normal save path");
	PBD::PropertyList properties;
	properties.add (Properties::name, std::string ("Lifecycle MIDI region"));
	properties.add (Properties::start, timepos_t (Beats (0, 0)));
	properties.add (Properties::length, timecnt_t (Beats (4, 0)));
	auto region = RegionFactory::create (source, properties);
	require (bool (region), "create MIDI region");
	m->playlist ()->add_region (region, timepos_t (Beats (8, 0)));
	f.midi_region = region->id ();
	f.midi_source = source->id ();
	m->gain_control ()->set_value (0.55, PBD::Controllable::NoGroup);
	auto synth = insert (session, "https://community.ardour.org/node/7596");
	Route::ProcessorList order;
	m->foreach_processor ([&] (std::weak_ptr<Processor> weak) {
		auto p = weak.lock ();
		if (p && p->display_to_user ()) { order.push_back (p); }
	});
	order.push_front (synth);
	require (Route::apply_plugin_history ({ { m, order } }) == 0, "add MIDI instrument");
	synth->activate ();
	f.instrument = synth->id ();
}

void check_audio_content (Session& session, Fixture const& f)
{
	settle_controls ();
	auto a = std::dynamic_pointer_cast<AudioTrack> (route (session, f.audio));
	require (bool (a), "audio track type retained");
	require (a->playlist ()->id () == f.audio_playlist, "audio playlist identity retained");
	auto region = std::dynamic_pointer_cast<AudioRegion> (a->playlist ()->region_by_id (f.audio_region));
	require (bool (region), "audio region restored with original ID");
	require (region->position ().samples () == f.audio_position && region->start ().samples () == 64
		&& region->length ().samples () == 1024 && region->clip_color () == 0x3d89baff,
		"audio region position, trim, length and clip color retained");
	require (region->audio_source ()->id () == f.audio_source, "audio source identity retained");
	Sample sample = 0;
	require (region->audio_source ()->read (&sample, 64, 1) == 1 && close_to (sample, 0.125),
		"audio media remains readable after restoration");
	require (close_to (a->gain_control ()->get_value (), 0.4) && a->muted_by_self (), "audio gain and mute retained");
	auto eq = std::dynamic_pointer_cast<PluginInsert> (a->processor_by_id (f.eq));
	require (eq && !eq->active () && close_to (eq->plugin ()->get_parameter (1), 5.5),
		"audio plugin identity, parameter and bypass retained");
}

void check_audio (Session& session, Fixture const& f)
{
	check_audio_content (session, f);
	require (close_to (route (session, f.peer)->gain_control ()->get_value (), 0.73), "other track gain retained");
	check_audio_connection (route (session, f.peer), route (session, f.audio));
}

void check_midi (Session& session, Fixture const& f)
{
	settle_controls ();
	auto m = std::dynamic_pointer_cast<MidiTrack> (route (session, f.midi));
	require (bool (m), "MIDI track type retained");
	auto region = std::dynamic_pointer_cast<MidiRegion> (m->playlist ()->region_by_id (f.midi_region));
	require (region && region->position ().beats () == Beats (8, 0) && region->length ().beats () == Beats (4, 0),
		"MIDI region identity, position and length retained");
	auto source = region->midi_source ();
	require (source->id () == f.midi_source, "MIDI source identity retained");
	if (!source->model ()) {
		Source::WriterLock lock (source->mutex ());
		source->load_model (lock);
	}
	auto model = source->model ();
	require (model && model->n_notes () == 1, "MIDI note content retained");
	auto note = *model->notes ().begin ();
	require (note->channel () == 2 && note->note () == 67 && note->velocity () == 93
		&& note->time () == Beats (1, 0) && note->length () == Beats (1, 0), "MIDI note properties retained");
	require (m->the_instrument () && m->the_instrument ()->id () == f.instrument
		&& m->the_instrument ()->active (), "MIDI instrument retained");
	require (close_to (m->gain_control ()->get_value (), 0.55), "MIDI gain retained");
}

void check_folder (Session& session, Fixture const& f, bool collapsed = true)
{
	settle_controls ();
	auto folder = route (session, f.folder);
	auto audio = route (session, f.audio);
	auto pure_midi = route (session, f.pure_midi);
	require (!folder->is_track () && folder->km_is_folder () && folder->km_folder_collapsed () == collapsed,
		"folder bus identity and expected expansion state retained");
	require (route (session, f.peer)->presentation_info ().order () < folder->presentation_info ().order ()
		&& folder->presentation_info ().order () < route (session, f.midi)->presentation_info ().order (),
		"folder stays between the selected audio track and the next MIDI track");
	require (close_to (folder->gain_control ()->get_value (), 0.65), "folder bus gain retained");
	require (audio->km_folder_parent () == folder && pure_midi->km_folder_parent () == folder,
		"audio and pure MIDI folder membership retained");
	require (audio->km_folder_hidden () == collapsed && pure_midi->km_folder_hidden () == collapsed,
		"audio and pure MIDI members follow folder expansion");
	check_audio_connection (audio, folder);
	check_audio_connection (folder, route (session, f.sink));
	require (pure_midi->output ()->nth (0)->connected_to (route (session, f.midi)->input ()->nth (0)->name ()),
		"pure MIDI output preserved while in an audio folder");
	auto send = route (session, f.peer)->internal_send_for (folder);
	require (send && send->id () == f.send && close_to (send->amp ()->gain_control ()->get_value (), 0.31),
		"incoming auxiliary send identity and gain retained");
}

void cycle_creation (Session& session, std::vector<PBD::ID> const& ids, std::function<void()> verify)
{
	settle_controls ();
	const auto depth = session.undo_depth ();
	const auto count = session.get_routes ()->size ();
	require (depth == 1, "route creation contributes exactly one undo transaction");
	for (unsigned i = 0; i < 2; ++i) {
		session.undo (1);
		for (auto const& id : ids) { require (!session.route_by_id (id), "undo creation removes route"); }
		require (session.get_routes ()->size () == count - ids.size (), "undo creation removes only its routes");
		require (session.undo_depth () == depth - 1 && session.redo_depth () == 1, "undo replay does not add history");
		session.redo (1);
		require (session.get_routes ()->size () == count, "redo creation restores route count");
		require (session.undo_depth () == depth && session.redo_depth () == 0, "redo replay does not add history");
		verify ();
	}
	session.history ().clear ();
}

void delete_routes (Session& session, std::vector<PBD::ID> const& ids)
{
	auto routes = std::make_shared<RouteList> ();
	for (auto const& id : ids) { routes->push_back (route (session, id)); }
	session.remove_routes (routes);
}

constexpr uint32_t copied_color = 0x27a6bcff;
const std::string eq_label = "Vocal EQ & Presence";

struct GroupFixture {
	PBD::ID route_id;
	std::vector<PBD::ID> eq;
	std::vector<std::string> ids;

	std::vector<PBD::ID> pair (size_t i) const { return { eq[2 * i], eq[2 * i + 1] }; }
};

const std::array<std::string, 3> group_names {"Warm", "Bright", "Air & Presence"};
constexpr size_t bypassed_eq = 5;

void expect_groups (Session& session, GroupFixture const& f, std::array<bool, 3> enabled)
{
	auto t = track (session, f.route_id);
	KMPluginGroups fx (t);
	auto groups = fx.groups ();
	require (groups.size () == group_names.size () && f.ids.size () == groups.size (), "three plugin groups");
	for (size_t i = 0; i < groups.size (); ++i) {
		auto const& g = groups[i];
		require (g.id == f.ids[i] && g.name == group_names[i] && g.enabled == enabled[i] &&
		         g.members == f.pair (i), "group identity, order, members and state for " + group_names[i]);
	}
	for (size_t i = 0; i < f.eq.size (); ++i) {
		auto p = t->nth_plugin (i);
		bool const blocked = i / 2 < enabled.size () && !enabled[i / 2];
		require (p && p->id () == f.eq[i] && fx.blocked (p->id ()) == blocked &&
		         p->active () == (!blocked && i != bypassed_eq), "group switching preserves individual bypass and unrelated EQ");
	}
}

GroupFixture check_plugin_groups (Session& session)
{
	auto tracks = session.new_audio_track (2, 2, {}, 1, "EQ comparison", PresentationInfo::max_order, Normal, false);
	require (tracks.size () == 1, "create plugin group test track");
	auto t = tracks.front ();
	GroupFixture f;
	f.route_id = t->id ();
	// Three pairs plus an unrelated insert. Leave the second insert in the last pair bypassed.
	for (size_t i = 0; i < 2 * group_names.size () + 1; ++i) {
		auto eq = insert (session, "urn:ardour:a-eq");
		require (t->add_processor (eq, PreFader) == 0, "insert group EQ");
		if (i == bypassed_eq) { eq->deactivate (); }
		f.eq.push_back (eq->id ());
	}
	KMPluginGroups fx (t);
	for (size_t i = 0; i < group_names.size (); ++i) {
		require (fx.group (f.pair (i), group_names[i]), "group two EQs");
	}
	for (auto const& g : fx.groups ()) { f.ids.push_back (g.id); }
	expect_groups (session, f, {true, true, true});
	auto const& a = f.ids[0];
	auto const& b = f.ids[1];
	auto const& c = f.ids[2];
	require (!fx.collapsed (a) && !fx.collapsed (b) && !fx.collapsed (c), "groups default expanded");
	auto const view_depth = session.undo_depth ();
	require (fx.set_collapsed (a, true) && fx.set_collapsed (c, true), "collapse two independent groups");
	require (fx.collapsed (a) && !fx.collapsed (b) && fx.collapsed (c), "only chosen groups collapse");
	require (!fx.set_collapsed (a, true) && !fx.set_collapsed ("missing", true), "no-op and absent group do not change state");
	require (fx.set_collapsed (a, false) && !fx.collapsed (a) && fx.collapsed (c), "expanding one group leaves another collapsed");
	require (session.undo_depth () == view_depth, "view changes do not consume plugin undo steps");
	expect_groups (session, f, {true, true, true});
	require (fx.toggle (c), "bypass one group");
	expect_groups (session, f, {true, true, false});
	require (fx.toggle (c), "restore one group");
	expect_groups (session, f, {true, true, true});

	auto cycle = [&] (std::set<std::string> const& selected, std::array<bool, 3> expected) {
		auto depth = session.undo_depth ();
		require (fx.toggle (b, selected) && session.undo_depth () == depth + 1, "one undo step per group switch");
		expect_groups (session, f, expected);
	};
	cycle ({a, b}, {true, false, true});
	cycle ({a, b}, {false, true, true});
	cycle ({a, b}, {true, false, true});
	cycle ({a, b, c}, {true, false, false});
	cycle ({a, b, c}, {false, true, false});
	cycle ({a, b, c}, {false, false, true});
	cycle ({a, b, c}, {true, false, false});
	session.undo (1);
	expect_groups (session, f, {false, false, true});
	session.redo (1);
	expect_groups (session, f, {true, false, false});
	return f;
}

struct BusFXFixture {
	PBD::ID route_id, pre, post, off;
};

BusFXFixture check_bus_fx (Session& session, std::shared_ptr<Route> const& bus)
{
	require (bus && !bus->is_track (), "find FX test bus");
	auto pre = insert (session, "urn:ardour:a-eq");
	auto post = insert (session, "urn:ardour:a-comp");
	auto off = insert (session, "urn:ardour:a-eq");
	require (bus->add_processor (pre, PreFader) == 0 &&
	         bus->add_processor (post, PostFader) == 0 &&
	         bus->add_processor (off, PostFader) == 0, "add pre- and post-fader bus plug-ins");
	pre->activate ();
	post->activate ();
	off->deactivate ();
	auto const gain = bus->gain_control ()->get_value ();
	bool const amp_active = bus->amp ()->active ();
	bool const outs_active = bus->main_outs ()->active ();
	bus->set_fx_bypassed (true);
	require (bus->fx_bypassed () && !pre->active () && !post->active () && !off->active (),
	         "FX bypasses every inserted plug-in on " + bus->name ());
	require (bus->gain_control ()->get_value () == gain &&
	         bus->amp ()->active () == amp_active && bus->main_outs ()->active () == outs_active,
	         "fader and output remain unchanged on " + bus->name ());
	bus->set_fx_bypassed (true);
	bus->set_fx_bypassed (false);
	require (!bus->fx_bypassed () && pre->active () && post->active () && !off->active (),
	         "FX restores mixed original activation states on " + bus->name ());
	bus->set_fx_bypassed (true);
	return {bus->id (), pre->id (), post->id (), off->id ()};
}

void check_bus_fx_reopened (Session& session, BusFXFixture const& f)
{
	auto bus = route (session, f.route_id);
	require (!bus->fx_bypassed (), "FX audition is temporary on " + bus->name ());
	auto pre = bus->processor_by_id (f.pre);
	auto post = bus->processor_by_id (f.post);
	auto off = bus->processor_by_id (f.off);
	require (pre && post && off && pre->active () && post->active () && !off->active (),
	         "normal activation states saved during bypass on " + bus->name ());
}

void check_plugin_rename (Session& session, Fixture const& f)
{
	auto eq = std::dynamic_pointer_cast<PluginInsert> (session.processor_by_id (f.eq));
	require (bool (eq), "find the inserted EQ");
	auto original = eq->name ();
	std::string const product = eq->plugin ()->name ();
	auto depth = session.undo_depth ();
	KMPluginRename::rename (session, eq, "   ", "Blank name");
	KMPluginRename::rename (session, eq, "  " + eq_label + "  ", "Rename Plugin");
	KMPluginRename::rename (session, eq, eq_label, "Identical name");
	require (session.undo_depth () == depth + 1 && eq->display_name () == eq_label, "one undoable plugin rename");
	session.undo (1);
	require (eq->name () == original, "undo restores original plugin label");
	session.redo (1);
	require (eq->name () == eq_label && eq->plugin ()->name () == product, "redo preserves plugin identity");
	check_audio_content (session, f);
	std::cout << "PASS plugin instance rename, undo, redo and preserved settings\n";
}

void check_track_color (Session& session, Fixture const& f)
{
	session.history ().clear ();
	auto source = route (session, f.peer);
	auto audio = route (session, f.audio);
	auto midi = route (session, f.midi);
	auto other = route (session, f.pure_midi);
	auto const untouched = other->color ();
	source->presentation_info ().set_color (copied_color);
	audio->presentation_info ().set_color (0x275418ff);
	midi->presentation_info ().set_color (0xb81c42ff);

	KMTrackColorClipboard clipboard;
	clipboard.paste (session, {audio}, "Empty");
	require (!clipboard.available () && session.undo_depth () == 0, "empty color clipboard is inert");
	clipboard.copy (*source);
	source->presentation_info ().set_color (0x449922ff);
	clipboard.paste (session, {audio}, "One track");
	require (audio->color () == copied_color && midi->color () == 0xb81c42ff, "paste uses copied value on one track");
	session.undo (1);
	clipboard.paste (session, {audio, midi}, "Two tracks");
	clipboard.paste (session, {audio, midi}, "No color change");
	require (session.undo_depth () == 1 && audio->color () == copied_color && midi->color () == copied_color,
	         "one undo for multiple changed tracks and no history for identical colors");
	session.undo (1);
	require (audio->color () == 0x275418ff && midi->color () == 0xb81c42ff, "undo restores distinct colors");
	session.redo (1);
	require (audio->color () == copied_color && midi->color () == copied_color &&
	         source->color () == 0x449922ff && other->color () == untouched, "redo changes only the targets");
	std::cout << "PASS track color copy, single and multi-track paste, undo and redo\n";
}

Fixture run_checks (Session& session)
{
	Fixture f;
	{
		auto sinks = session.new_audio_route (2, 2, {}, 1, "History Receiver", PresentationInfo::AudioBus, PresentationInfo::max_order);
		require (sinks.size () == 1, "create unchanged receiver bus");
		f.sink = sinks.front ()->id ();
		sinks.front ()->gain_control ()->set_value (0.82, PBD::Controllable::NoGroup);
	}
	session.history ().clear ();
	{
		auto tracks = session.new_audio_track (2, 2, {}, 2, "Lifecycle Audio", PresentationInfo::max_order, Normal, false);
		require (tracks.size () == 2, "create grouped audio tracks");
		f.audio = tracks.front ()->id ();
		f.peer = tracks.back ()->id ();
		tracks.back ()->gain_control ()->set_value (0.73, PBD::Controllable::NoGroup);
		connect_audio (tracks.front (), route (session, f.sink));
		connect_audio (tracks.back (), tracks.front ());
	}
	seed_audio (session, f);
	cycle_creation (session, { f.audio, f.peer }, [&] { check_audio (session, f); });
	std::cout << "PASS grouped audio creation undo/redo with content, gain, plugin and connections\n";
	{
		auto tracks = session.new_midi_track (ChanCount (DataType::MIDI, 1), ChanCount (DataType::AUDIO, 2),
			false, {}, nullptr, {}, 1, "Lifecycle Instrument", PresentationInfo::max_order, Normal, false);
		require (tracks.size () == 1, "create MIDI track");
		f.midi = tracks.front ()->id ();
	}
	seed_midi (session, f);
	cycle_creation (session, { f.midi }, [&] { check_midi (session, f); });
	std::cout << "PASS MIDI creation undo/redo with note content and instrument\n";
	{
		auto tracks = session.new_midi_track (ChanCount (DataType::MIDI, 1), ChanCount (DataType::MIDI, 1),
			false, {}, nullptr, {}, 1, "Lifecycle Pure MIDI", PresentationInfo::max_order, Normal, false);
		require (tracks.size () == 1, "create pure MIDI track");
		auto pure_midi = tracks.front ();
		f.pure_midi = pure_midi->id ();
		require (pure_midi->output ()->connect (pure_midi->output ()->nth (0), route (session, f.midi)->input ()->nth (0)->name ()) == 0,
			"connect pure MIDI output");
	}
	session.history ().clear ();
	{
		auto const after_peer = route (session, f.peer)->presentation_info ().order () + 1;
		auto buses = session.new_audio_route (2, 2, {}, 1, "Lifecycle Folder", PresentationInfo::AudioBus, after_peer);
		require (buses.size () == 1, "create folder bus");
		auto folder = buses.front ();
		f.folder = folder->id ();
		folder->gain_control ()->set_value (0.65, PBD::Controllable::NoGroup);
		connect_audio (folder, route (session, f.sink));
		folder->km_set_folder (true);
		folder->km_set_folder_collapsed (true);
		require (!folder->km_set_folder_parent (folder), "reject folder parenting itself");
		require (route (session, f.audio)->km_set_folder_parent (folder), "add audio folder member");
		require (route (session, f.pure_midi)->km_set_folder_parent (folder), "add pure MIDI folder member");
		auto senders = std::make_shared<RouteList> ();
		senders->push_back (route (session, f.peer));
		session.add_internal_sends (folder, PostFader, senders);
		auto send = route (session, f.peer)->internal_send_for (folder);
		require (bool (send), "create incoming auxiliary send");
		send->amp ()->gain_control ()->set_value (0.31, PBD::Controllable::NoGroup);
		f.send = send->id ();
	}
	{
		auto folder = route (session, f.folder);
		auto audio = route (session, f.audio);
		auto pure_midi = route (session, f.pure_midi);
		auto peer = route (session, f.peer);
		check_folder (session, f);
		for (bool manually_hidden : { false, true, false }) {
			audio->presentation_info ().set_hidden (manually_hidden);
			for (bool collapsed : { false, true }) {
				folder->km_set_folder_collapsed (collapsed);
				check_folder (session, f, collapsed);
				require (audio->is_hidden () == manually_hidden && !pure_midi->is_hidden (),
					"folding preserves independent track visibility");
				require (!peer->is_hidden () && !peer->km_folder_hidden () && !folder->is_hidden (),
					"folder header and neighboring track remain visible");
			}
		}
	}
	std::cout << "PASS repeated folder expansion preserves track visibility, audio routing and MIDI routing\n";
	cycle_creation (session, { f.folder }, [&] { check_folder (session, f); });
	std::cout << "PASS folder bus creation undo/redo with members, routing and incoming send\n";
	{
		auto audio = route (session, f.audio);
		require (audio->km_set_folder_parent ({}), "detach audio folder member");
		check_audio_connection (audio, route (session, f.sink));
		require (!audio->km_folder_hidden (), "detached track is visible");
		require (audio->km_set_folder_parent (route (session, f.folder)), "reattach audio folder member");
	}
	// A real pre-existing edit must still operate on the restored playlist.
	{
		auto region = track (session, f.audio)->playlist ()->region_by_id (f.audio_region);
		region->clear_changes ();
		session.begin_reversible_command ("Move lifecycle region");
		region->set_position (timepos_t (samplepos_t (768)));
		session.add_stateful_diff_command (region);
		session.commit_reversible_command ();
	}
	f.audio_position = 768;
	delete_routes (session, { f.audio });
	require (session.undo_depth () == 2, "track deletion follows the existing edit");
	session.undo (1);
	check_audio (session, f);
	session.undo (1);
	f.audio_position = 512;
	check_audio (session, f);
	session.redo (1);
	f.audio_position = 768;
	check_audio (session, f);
	session.redo (1);
	require (!session.route_by_id (f.audio), "redo deletion after prior edit");
	session.undo (1);
	check_audio (session, f);
	check_folder (session, f);
	session.history ().clear ();
	std::cout << "PASS earlier region edit undo/redo remains valid after track resurrection\n";
	{
		// UI/controller objects can retain a deleted Route until a later idle
		// callback. Its old ports must be retired before the same IDs/names return.
		auto stale_route = route (session, f.audio);
		const std::string original_name = stale_route->name ();
		std::vector<std::string> input_names, output_names;
		for (unsigned c = 0; c < 2; ++c) {
			input_names.push_back (stale_route->input ()->nth (c)->name ());
			output_names.push_back (stale_route->output ()->nth (c)->name ());
		}
		delete_routes (session, { f.audio });
		require (!session.route_by_id (f.audio), "retained deleted Route is absent from the session");
		session.undo (1);
		auto restored = route (session, f.audio);
		require (restored.get () != stale_route.get () && restored->id () == stale_route->id ()
			&& restored->name () == original_name, "reconstructed route retains identity while the old object survives");
		for (unsigned c = 0; c < 2; ++c) {
			require (restored->input ()->nth (c)->name () == input_names[c]
				&& restored->output ()->nth (c)->name () == output_names[c],
				"restored ports keep exact original names without collision suffixes");
		}
		check_audio (session, f);
		check_folder (session, f);
		stale_route.reset ();
		settle_controls ();
		check_audio_connection (route (session, f.peer), restored);
		check_audio_connection (restored, route (session, f.folder));
	}
	session.history ().clear ();
	std::cout << "PASS stale Route references do not collide with or detach restored ports\n";
	{
		// AutomationLine uses an object-bound MementoCommand. Route restoration
		// must retarget it to the newly constructed list with the same saved ID.
		auto stale_route = route (session, f.audio);
		auto original_list = stale_route->gain_control ()->alist ();
		require (bool (original_list), "gain automation list exists");
		const PBD::ID original_list_id = original_list->id ();
		bool route_reconstructed = false;
		std::unique_ptr<XMLNode> initial_state (&original_list->get_state ());
		original_list->clear ();
		original_list->add (timepos_t (samplepos_t (0)), 0.4, false, false);
		original_list->add (timepos_t (samplepos_t (48000)), 0.4, false, false);
		stale_route->gain_control ()->set_automation_state (Play);
		XMLNode* before = &original_list->get_state ();
		session.begin_reversible_command ("Edit lifecycle gain envelope");
		original_list->clear ();
		original_list->add (timepos_t (samplepos_t (0)), 0.25, false, false);
		original_list->add (timepos_t (samplepos_t (48000)), 0.75, false, false);
		session.commit_reversible_command (new MementoCommand<AutomationList> (
			*original_list, before, &original_list->get_state ()));
		auto check_envelope = [&] (double first, double last) {
			auto gain = route (session, f.audio)->gain_control ();
			require (gain->alist ()->id () == original_list_id, "restored gain automation retains its saved ID");
			if (route_reconstructed) {
				require (gain->alist () != original_list, "restored gain uses a newly constructed automation list");
			}
			require (gain->automation_state () == Play
				&& close_to (gain->alist ()->eval (timepos_t (samplepos_t (0))), first)
				&& close_to (gain->alist ()->eval (timepos_t (samplepos_t (48000))), last),
				"preceding automation undo/redo updates the restored gain envelope");
			PBD::Mutex::Lock lock (AudioEngine::instance ()->process_lock ());
			gain->automation_run (0, 1);
			require (close_to (gain->get_value (), first), "restored gain control applies the current automation value");
		};
		check_envelope (0.25, 0.75);
		delete_routes (session, { f.audio });
		require (session.undo_depth () == 2, "deletion preserves the prior envelope edit in history");
		session.undo (1);
		require (route (session, f.audio).get () != stale_route.get (), "gain envelope belongs to the reconstructed route");
		route_reconstructed = true;
		check_envelope (0.25, 0.75);
		session.undo (1);
		check_envelope (0.4, 0.4);
		require (close_to (original_list->eval (timepos_t (samplepos_t (0))), 0.25)
			&& close_to (original_list->eval (timepos_t (samplepos_t (48000))), 0.75),
			"historical Undo changes the restored list instead of its detached predecessor");
		stale_route.reset ();
		session.redo (1);
		check_envelope (0.25, 0.75);
		session.redo (1);
		require (!session.route_by_id (f.audio), "redo deletion after automation edit");
		session.undo (1);
		check_envelope (0.25, 0.75);
		session.history ().clear ();
		auto restored_list = route (session, f.audio)->gain_control ()->alist ();
		require (restored_list->set_state (*initial_state, PBD::Stateful::current_state_version) == 0,
			"restore original envelope after the focused history check");
		route (session, f.audio)->gain_control ()->set_value (0.4, PBD::Controllable::NoGroup);
		settle_controls ();
	}
	check_audio (session, f);
	std::cout << "PASS earlier gain-envelope undo/redo controls the restored track\n";
	delete_routes (session, { f.folder });
	require (!route (session, f.audio)->km_folder_parent (), "deleting folder releases its child");
	check_audio_connection (route (session, f.audio), route (session, f.sink));
	session.undo (1);
	check_folder (session, f);
	session.history ().clear ();
	std::cout << "PASS deleting folder restores original routing and Undo restores membership\n";
	const auto count = session.get_routes ()->size ();
	std::vector<PBD::ID> deleted { f.audio, f.midi, f.pure_midi, f.folder };
	delete_routes (session, deleted);
	require (session.undo_depth () == 1, "multi-route deletion is one transaction");
	for (unsigned i = 0; i < 3; ++i) {
		for (auto const& id : deleted) { require (!session.route_by_id (id), "deleted route is absent"); }
		require (session.get_routes ()->size () == count - deleted.size (), "unrelated routes survive deletion");
		session.undo (1);
		check_audio (session, f);
		check_midi (session, f);
		check_folder (session, f);
		require (session.get_routes ()->size () == count && session.undo_depth () == 0 && session.redo_depth () == 1,
			"multi-route restore does not duplicate routes or history");
		require (close_to (route (session, f.sink)->gain_control ()->get_value (), 0.82), "unrelated bus remains unchanged");
		if (i < 2) { session.redo (1); }
	}
	std::cout << "PASS repeated multi-route deletion undo/redo retains content, effects and routing\n";
	check_track_color (session, f);
	check_plugin_rename (session, f);
	return f;
}

} // namespace

void km_route_history_checks (std::string const& directory)
{
	using SessionPointer = std::unique_ptr<Session, void (*) (Session*)>;
	SessionPointer session (SessionUtils::create_session (directory, "Route History Check", 48000), SessionUtils::unload_session);
	require (bool (session), "create lifecycle test session");
	Fixture fixture = run_checks (*session);
	BusFXFixture folder_fx, sink_fx;
	{
		auto folder = route (*session, fixture.folder);
		auto sink = route (*session, fixture.sink);
		auto senders = std::make_shared<RouteList> ();
		senders->push_back (folder);
		session->add_internal_sends (sink, PostFader, senders);
		auto send = folder->internal_send_for (sink);
		require (bool (send), "create outgoing folder send");
		send->activate ();
		folder_fx = check_bus_fx (*session, folder);
		require (send->active () && folder->internal_send_for (sink) == send, "folder FX preserves its outgoing send");
		require (!sink->fx_bypassed () && !route (*session, fixture.audio)->fx_bypassed (),
		         "folder FX leaves downstream bus and member track independent");
		sink_fx = check_bus_fx (*session, sink);
		check_folder (*session, fixture);
	}
	require (session->save_state ("", false, false, false) == 0, "save restored routes");
	session.reset ();
	session.reset (SessionUtils::load_session (directory, "Route History Check", false));
	require (bool (session), "reopen restored session");
	require (route (*session, fixture.audio)->color () == copied_color && route (*session, fixture.midi)->color () == copied_color,
	         "pasted audio and MIDI track colors survive reopening");
	check_audio (*session, fixture);
	check_midi (*session, fixture);
	check_folder (*session, fixture);
	check_bus_fx_reopened (*session, folder_fx);
	check_bus_fx_reopened (*session, sink_fx);
	std::cout << "PASS bus and folder FX bypass, mixed states, routing, sends and save/reopen\n";
	require (route (*session, fixture.audio)->processor_by_id (fixture.eq)->name () == eq_label, "reopened instance label");
	std::cout << "PASS save/reopen retains restored routes, media, plugins and folder routing\n";

	const std::string audio = directory + "/Audio take.kmtrack";
	const std::string midi = directory + "/Instrument.kmtrack";
	const std::string destination = directory + "-import";
	{
		auto gain = track (*session, fixture.audio)->gain_control ();
		gain->alist ()->clear ();
		gain->alist ()->add (timepos_t (samplepos_t (0)), 0.4, false, false);
		gain->alist ()->add (timepos_t (samplepos_t (48000)), 0.75, false, false);
		gain->set_automation_state (Play);
		settle_controls ();
	}
	session->km_track_copy (track (*session, fixture.audio), audio);
	session->km_track_copy (track (*session, fixture.midi), midi);
	session.reset ();
	session.reset (SessionUtils::create_session (destination, "Track Import", 48000));
	require (bool (session), "create independent import session");
	const auto before = session->get_routes ()->size ();
	const std::string corrupt = directory + "/broken.kmtrack";
	std::ofstream (corrupt, std::ios::binary) << "invalid package";
	for (auto const& path : { directory + "/missing.kmtrack", corrupt }) {
		bool rejected = false;
		try { session->km_track_import (path); }
		catch (std::runtime_error const&) { rejected = true; }
		require (rejected && session->get_routes ()->size () == before, "bad package leaves routes unchanged");
	}

	Fixture imported;
	imported.audio_position = fixture.audio_position;
	{
		auto a = session->km_track_import (audio);
		auto m = session->km_track_import (midi);
		auto duplicate = session->km_track_import (audio);
		require (a && m && duplicate && session->get_routes ()->size () == before + 3, "import three new tracks");
		require (a->id () != duplicate->id () && a->name () != duplicate->name ()
			&& a->playlist ()->id () != duplicate->playlist ()->id (), "repeat import has independent name and playlist");
		require (a->playlist ()->n_regions () == 1 && m->playlist ()->n_regions () == 1
			&& duplicate->playlist ()->n_regions () == 1 && a->nth_plugin (0) && m->the_instrument (), "import regions and plugins");
		auto ar = a->playlist ()->region_list ()->front ();
		auto mr = m->playlist ()->region_list ()->front ();
		auto dr = duplicate->playlist ()->region_list ()->front ();
		require (ar->id () != dr->id () && ar->source ()->id () != dr->source ()->id (), "repeat import has independent media");
		imported.audio = a->id ();
		imported.audio_playlist = a->playlist ()->id ();
		imported.audio_region = ar->id ();
		imported.audio_source = ar->source ()->id ();
		imported.eq = a->nth_plugin (0)->id ();
		require (a->nth_plugin (0)->name () == eq_label && duplicate->nth_plugin (0) &&
		         duplicate->nth_plugin (0)->name () == eq_label, "import retains renamed plugin");
		imported.midi = m->id ();
		imported.midi_region = mr->id ();
		imported.midi_source = mr->source ()->id ();
		imported.instrument = m->the_instrument ()->id ();
	}
	auto verify_import = [&] {
		check_audio_content (*session, imported);
		check_midi (*session, imported);
		for (auto const& id : { imported.audio_source, imported.midi_source }) {
			auto file = std::dynamic_pointer_cast<FileSource> (session->source_by_id (id));
			require (file && file->within_session (), "imported media resides in destination session");
		}
		auto gain = track (*session, imported.audio)->gain_control ();
		require (gain->automation_state () == Play && close_to (gain->alist ()->eval (timepos_t (samplepos_t (48000))), 0.75),
			"imported gain envelope and automation mode retained");
	};
	verify_import ();
	auto const groups = check_plugin_groups (*session);
	require (session->master_out () && session->master_out ()->is_master (), "find Master bus");
	auto const master_fx = check_bus_fx (*session, session->master_out ());
	expect_groups (*session, groups, {true, false, false});
	require (session->save_state ("", false, false, false) == 0, "save imported tracks");
	session.reset ();
	require (std::remove (audio.c_str ()) == 0 && std::remove (midi.c_str ()) == 0, "remove portable packages");
	session.reset (SessionUtils::load_session (destination, "Track Import", false));
	require (bool (session), "reopen destination without packages");
	verify_import ();
	check_bus_fx_reopened (*session, master_fx);
	std::cout << "PASS Master FX bypass, restoration, track independence and save/reopen\n";
	std::cout << "PASS independent audio and MIDI track imports retain media, automation and plugins after reopening\n";
	expect_groups (*session, groups, {true, false, false});
	KMPluginGroups reopened (track (*session, groups.route_id));
	require (!reopened.collapsed (groups.ids[0]) && !reopened.collapsed (groups.ids[1]) &&
	         reopened.collapsed (groups.ids[2]), "group view state survives reopening");
	require (reopened.toggle (groups.ids[2]), "restore bypassed group after reopening");
	expect_groups (*session, groups, {true, false, true});
	require (reopened.collapsed (groups.ids[2]) && reopened.set_collapsed (groups.ids[2], false),
	         "bypass leaves view state unchanged; expanding is independent");
	expect_groups (*session, groups, {true, false, true});
	std::cout << "PASS plugin group bypass, two- and three-way cycling, undo, redo and persistence\n";
}
