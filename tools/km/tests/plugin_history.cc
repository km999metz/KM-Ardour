/* KM Ardour plugin-history integration check. GPL-2.0-or-later. */
#include <algorithm>
#include <cmath>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include "common.h"
#include "pbd/signals.h"
#include "ardour/amp.h"
#include "ardour/audio_track.h"
#include "ardour/audioengine.h"
#include "ardour/lua_api.h"
#include "ardour/midi_track.h"
#include "ardour/plugin_insert.h"
#include "ardour/plugin_manager.h"
#include "ardour/port.h"
#include "ardour/route.h"
#include "ardour/session.h"

using namespace ARDOUR;

void km_route_history_checks (std::string const& directory);

namespace {
void require (bool condition, std::string const& message)
{
	if (!condition) { throw std::runtime_error (message); }
}

Route::ProcessorList visible (std::shared_ptr<Route> const& route)
{
	Route::ProcessorList result;
	route->foreach_processor ([&] (std::weak_ptr<Processor> wp) {
		auto p = wp.lock ();
		if (p && p->display_to_user ()) { result.push_back (p); }
	});
	return result;
}

std::shared_ptr<PluginInsert> plugin (Session& session, char const* uri)
{
	auto pi = std::dynamic_pointer_cast<PluginInsert> (LuaAPI::new_plugin (&session, uri, LV2, ""));
	require (bool (pi), std::string ("Cannot load bundled plugin: ") + uri);
	return pi;
}

std::shared_ptr<PluginInsert> restore (Session& session, std::shared_ptr<Route> route, XMLNode const& state)
{
	std::shared_ptr<PluginInsert> pi (new PluginInsert (session, *route));
	pi->set_owner (route.get ());
	require (pi->set_state (state, PBD::Stateful::current_state_version) == 0, "Restore plugin XML");
	return pi;
}

int apply_history (std::shared_ptr<Route> route, Route::ProcessorList const& order)
{
	return Route::apply_plugin_history ({ { route, order } });
}

// A real loaded LV2 insert with a deliberately incompatible I/O probe tests
// rollback after an earlier route has already been tentatively reconfigured.
class RejectingInsert : public PluginInsert
{
public:
	RejectingInsert (Session& session, Route& route, std::shared_ptr<Plugin> p)
		: PluginInsert (session, route, p) {}
	bool can_support_io_configuration (ChanCount const&, ChanCount&) override { return false; }
};

void run_checks (Session& session)
{
	auto tracks = session.new_audio_track (2, 2, {}, 2, "History Audio", PresentationInfo::max_order, Normal, false);
	require (tracks.size () == 2, "Create two audio tracks");
	std::shared_ptr<Route> a = tracks.front ();
	std::shared_ptr<Route> b = tracks.back ();
	const auto a_empty = visible (a);
	const auto b_empty = visible (b);
	auto eq = plugin (session, "urn:ardour:a-eq");
	auto comp = plugin (session, "urn:ardour:a-comp#stereo");
	eq->activate ();
	comp->deactivate ();
	const PBD::ID eq_id = eq->id ();
	const PBD::ID comp_id = comp->id ();

	Route::ProcessorList added = a_empty;
	added.push_front (comp);
	added.push_front (eq);
	require (apply_history (a, added) == 0, "Grouped add");
	require (a->processor_by_id (eq_id) == eq && a->processor_by_id (comp_id) == comp, "Inserted object IDs");
	require (LuaAPI::set_plugin_insert_param (eq, 1, 5.5f), "Set EQ gain");
	require (LuaAPI::wait_for_process_callback (2, 1000), "Dummy processing after parameter edit");
	require (std::abs (eq->plugin ()->get_parameter (1) - 5.5f) < 0.001f, "EQ gain changed");
	{
		const Evoral::Parameter gain (PluginAutomation, 0, 1);
		auto control = eq->automation_control (gain);
		require (control && control->automation_state () == Off, "Manual plugin control");
		std::vector<bool> touches;
		unsigned edits = 0;
		bool parameter_matches = true, edit_was_touching = false;
		double before = 0, after = 0;
		PBD::ScopedConnection touch_connection, edit_connection;
		eq->KMParameterTouch.connect_same_thread (touch_connection, [&] (Evoral::Parameter p, bool touch) {
			parameter_matches = parameter_matches && p == gain;
			touches.push_back (touch);
		});
		eq->KMParameterEdited.connect_same_thread (edit_connection, [&] (Evoral::Parameter p, double old_value, double new_value, bool touching) {
			parameter_matches = parameter_matches && p == gain;
			++edits; before = old_value; after = new_value; edit_was_touching = touching;
		});
		control->start_touch (Temporal::timepos_t (samplepos_t (0)));
		control->set_value (6.5, PBD::Controllable::NoGroup);
		control->stop_touch (Temporal::timepos_t (samplepos_t (0)));
		require (touches.size () == 2 && touches[0] && !touches[1], "One begin/end plugin gesture");
		require (edits == 1 && parameter_matches && edit_was_touching
			&& std::abs (before - 5.5) < 0.001 && std::abs (after - 6.5) < 0.001,
			"Plugin edit signal contains the original and new parameter values");
		eq->km_suspend_undo ();
		control->set_value (5.5, PBD::Controllable::NoGroup);
		eq->km_resume_undo ();
		require (edits == 1, "Undo replay does not create a new parameter edit");
		control->set_automation_state (Play);
		/* This is the same unchecked path used by automation playback. */
		control->set_value_unchecked (7.0);
		require (edits == 1, "Playback automation is excluded from user edit signals");
		control->set_automation_state (Off);
		eq->km_suspend_undo ();
		control->set_value (5.5, PBD::Controllable::NoGroup);
		eq->km_resume_undo ();
		require (std::abs (eq->plugin ()->get_parameter (1) - 5.5f) < 0.001f, "Restore EQ value after signal check");
		std::cout << "PASS real parameter gesture signals, replay suppression and automation exclusion\n";
	}
	require (a->add_remove_sidechain (comp, true), "Add compressor sidechain");
	const std::string sidechain_name = comp->sidechain_input ()->nth (0)->name ();
	const std::string sidechain_source = b->output ()->nth (0)->name ();
	require (comp->sidechain_input ()->connect (comp->sidechain_input ()->nth (0), sidechain_source) == 0, "Connect sidechain source");
	const auto control_id = eq->automation_control (Evoral::Parameter (PluginAutomation, 0, 1))->id ();
	std::unique_ptr<XMLNode> eq_state (&a->plugin_state_for_history (eq));
	std::unique_ptr<XMLNode> comp_state (&a->plugin_state_for_history (comp));
	const double fader = a->gain_control ()->get_value ();
	std::cout << "PASS grouped add and parameter setup\n";

	Route::ProcessorList reordered = a_empty;
	reordered.push_front (comp);
	reordered.push_back (eq);
	require (apply_history (a, reordered) == 0 && visible (a) == reordered, "Reorder across fader");
	require (a->processor_by_id (eq_id) == eq && a->gain_control ()->get_value () == fader, "Reorder retains live insert and fader");
	std::cout << "PASS reorder retains unrelated processor objects\n";

	require (apply_history (a, a_empty) == 0, "Grouped removal");
	require (!a->processor_by_id (eq_id) && !a->processor_by_id (comp_id), "Both inserts removed");
	added.clear ();
	reordered.clear ();
	eq.reset ();
	comp.reset ();
	eq = restore (session, a, *eq_state);
	comp = restore (session, a, *comp_state);
	added = a_empty;
	added.push_front (comp);
	added.push_front (eq);
	require (apply_history (a, added) == 0, "Restore deleted group");
	require (eq->id () == eq_id && comp->id () == comp_id, "Restored processor IDs");
	require (eq->automation_control (Evoral::Parameter (PluginAutomation, 0, 1))->id () == control_id, "Restored control ID");
	require (std::abs (eq->plugin ()->get_parameter (1) - 5.5f) < 0.001f, "Restored parameter value");
	require (eq->active () && !comp->active (), "Restored mixed bypass states");
	require (comp->has_sidechain () && comp->sidechain_input ()->nth (0)->name () == sidechain_name, "Restored sidechain port identity");
	require (comp->sidechain_input ()->nth (0)->connected_to (sidechain_source), "Restored sidechain connection");
	require (a->gain_control ()->get_value () == fader, "Restoration retains fader");
	std::cout << "PASS XML reconstruction preserves IDs, parameters, bypass and sidechain\n";

	// The temporary track FX audition must not be baked into saved history.
	a->set_fx_bypassed (true);
	std::unique_ptr<XMLNode> audition_state (&a->plugin_state_for_history (eq));
	bool saved_active = false;
	require (audition_state->get_property ("active", saved_active) && saved_active, "History preserves pre-audition activation");
	a->set_fx_bypassed (false);

	Route::ProcessorList bad = added;
	bad.remove (a->amp ());
	require (apply_history (a, bad) != 0 && visible (a) == added, "Reject removal of internal fader");
	bad = added;
	bad.push_front (eq);
	require (apply_history (a, bad) != 0 && visible (a) == added, "Reject duplicate insert");
	std::cout << "PASS invalid requests leave the chain unchanged\n";

	bool dropped = false;
	PBD::ScopedConnection dropped_connection;
	eq->DropReferences.connect_same_thread (dropped_connection, [&] () { dropped = true; });
	auto info = LuaAPI::new_plugin_info ("urn:ardour:a-eq", LV2);
	require (bool (info), "Find rollback test plugin");
	auto native_plugin = info->load (session);
	require (bool (native_plugin), "Load rollback test plugin");
	std::shared_ptr<PluginInsert> rejecting (new RejectingInsert (session, *b, native_plugin));
	Route::ProcessorList a_tentative = added;
	a_tentative.remove (eq);
	Route::ProcessorList b_tentative = b_empty;
	b_tentative.push_front (rejecting);
	require (Route::apply_plugin_history ({ { a, a_tentative }, { b, b_tentative } }) != 0, "Reject incompatible second-route restore");
	require (visible (a) == added && visible (b) == b_empty, "Rollback both route orders");
	require (a->processor_by_id (eq_id) == eq && !dropped, "Rollback retains original live object and controls");
	require (std::abs (eq->plugin ()->get_parameter (1) - 5.5f) < 0.001f && !comp->active (), "Rollback preserves parameter and bypass");
	require (comp->sidechain_input ()->nth (0)->connected_to (sidechain_source), "Rollback preserves sidechain connection");
	std::cout << "PASS incompatible multi-route restore rolls back atomically\n";

	// Restore a plugin on the other track while removing its current instance.
	auto moved = plugin (session, "urn:ardour:a-eq");
	moved->activate ();
	Route::ProcessorList moved_order = b_empty;
	moved_order.push_front (moved);
	require (Route::apply_plugin_history ({ { a, a_tentative }, { b, moved_order } }) == 0, "Apply two-route edit");
	require (!a->processor_by_id (eq_id) && b->processor_by_id (moved->id ()) == moved, "Two-route membership");
	eq.reset ();
	eq = restore (session, a, *eq_state);
	added = a_empty;
	added.push_front (comp);
	added.push_front (eq);
	require (Route::apply_plugin_history ({ { a, added }, { b, b_empty } }) == 0, "Restore two-route edit");
	std::cout << "PASS two-route restoration\n";

	auto midi_tracks = session.new_midi_track (ChanCount (DataType::MIDI, 1), ChanCount (DataType::AUDIO, 2),
		false, {}, nullptr, {}, 1, "History Instrument", PresentationInfo::max_order, Normal, false);
	require (midi_tracks.size () == 1, "Create MIDI track");
	std::shared_ptr<Route> midi = midi_tracks.front ();
	const auto midi_empty = visible (midi);
	auto synth = plugin (session, "https://community.ardour.org/node/7596");
	synth->activate ();
	const auto synth_id = synth->id ();
	auto instrument_order = midi_empty;
	instrument_order.push_front (synth);
	require (apply_history (midi, instrument_order) == 0 && midi->the_instrument () == synth, "Add instrument through history");
	std::unique_ptr<XMLNode> synth_state (&midi->plugin_state_for_history (synth));
	int setup_calls = 0;
	int fanout_calls = 0;
	PBD::ScopedConnection setup_connection, fanout_connection;
	Route::PluginSetup.connect_same_thread (setup_connection,
		[&] (std::shared_ptr<Route>, std::shared_ptr<PluginInsert>, Route::PluginSetupOptions) { ++setup_calls; return 2; });
	Route::FanOut.connect_same_thread (fanout_connection, [&] (std::weak_ptr<Route>) { ++fanout_calls; });
	auto replacement = plugin (session, "https://community.ardour.org/node/7596");
	instrument_order = midi_empty;
	instrument_order.push_front (replacement);
	require (apply_history (midi, instrument_order) == 0 && midi->the_instrument () == replacement, "Replace instrument");
	synth.reset ();
	synth = restore (session, midi, *synth_state);
	instrument_order = midi_empty;
	instrument_order.push_front (synth);
	require (apply_history (midi, instrument_order) == 0 && midi->the_instrument ()->id () == synth_id, "Undo instrument replacement");
	require (setup_calls == 0 && fanout_calls == 0, "History does not open setup or fan out");
	std::cout << "PASS instrument replacement without setup or fan-out\n";

	require (session.save_state ("", false, false, false) == 0, "Save validated session");
}
}

int main (int argc, char** argv)
{
	if (argc != 2) {
		std::cerr << "Usage: km-plugin-history-check <new-session-directory>\n";
		return 2;
	}
	Session* session = nullptr;
	int result = 0;
	SessionUtils::init ();
	try {
		PluginManager::instance ().refresh (true);
		session = SessionUtils::create_session (argv[1], "Plugin History Check", 48000);
		require (session != nullptr, "Create dummy session");
		run_checks (*session);
		std::cout << "PASS all plugin-history core integration checks\n";
		SessionUtils::unload_session (session);
		session = nullptr;
		km_route_history_checks (std::string (argv[1]) + "-routes");
	} catch (std::exception const& e) {
		std::cerr << "FAIL " << e.what () << '\n';
		result = 1;
	}
	SessionUtils::unload_session (session);
	SessionUtils::cleanup ();
	return result;
}
