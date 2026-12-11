/* Session-local undo for track and bus creation/deletion.
 * Route state is restored by stable IDs; existing playlists remain live so
 * earlier region-edit commands still address their original objects.
 */
#include <algorithm>
#include <map>
#include <set>
#include <vector>

#include "pbd/error.h"
#include "pbd/failed_constructor.h"
#include "pbd/unwind.h"
#include "pbd/xml++.h"
#include "ardour/audioengine.h"
#include "ardour/internal_send.h"
#include "ardour/io.h"
#include "ardour/midi_track.h"
#include "ardour/playlist.h"
#include "ardour/port.h"
#include "ardour/port_insert.h"
#include "ardour/route.h"
#include "ardour/route_group.h"
#include "ardour/route_history.h"
#include "ardour/session.h"
#include "ardour/session_playlists.h"
#include "ardour/track.h"
#include "pbd/i18n.h"

using namespace ARDOUR;
using namespace PBD;

struct RouteHistoryCommand::State {
	struct RouteState {
		std::shared_ptr<XMLNode> xml;
		std::vector<std::shared_ptr<Playlist> > playlists;
		std::shared_ptr<RouteGroup> group;
		std::shared_ptr<XMLNode> group_xml;
		std::weak_ptr<Route> original;
	};
	struct SendState {
		PBD::ID source;
		PBD::ID target;
		std::shared_ptr<XMLNode> xml;
		int index;
	};
	State (Session& s, bool a) : session (s), addition (a), present (a) {}
	Session& session;
	bool addition;
	bool present;
	std::set<PBD::ID> ids;
	std::map<PBD::ID, RouteState> routes;
	std::vector<SendState> sends;
	std::set<std::pair<std::string, std::string> > connections;
	std::map<PBD::ID, PresentationInfo::order_t> order;
	std::map<PBD::ID, std::string> folder_members;
	std::set<std::shared_ptr<Port> > retiring_ports;
	std::set<std::shared_ptr<Processor> > retiring_processors;
};

RouteHistoryCommand::RouteHistoryCommand (Session& s, RouteList const& routes, bool addition)
	: Command (addition ? _("Add Tracks/Buses") : _("Delete Tracks/Buses"))
	, _state (new State (s, addition))
{
	for (auto const& route : routes) {
		if (route && !route->is_singleton () && !route->is_auditioner () && s.route_by_id (route->id ()) == route) {
			_state->ids.insert (route->id ());
		}
	}
	if (!addition && !capture ()) {
		_state->ids.clear ();
	}
}

RouteHistoryCommand::~RouteHistoryCommand () { drop_references (); }
bool RouteHistoryCommand::empty () const { return _state->ids.empty (); }
XMLNode& RouteHistoryCommand::get_state () const { return *new XMLNode ("KMRouteHistorySessionOnly"); }
void RouteHistoryCommand::undo () { apply (!_state->addition); }
void RouteHistoryCommand::operator() () { apply (_state->addition); }

bool
RouteHistoryCommand::capture ()
{
	State& s (*_state);
	s.routes.clear ();
	s.sends.clear ();
	s.connections.clear ();
	s.order.clear ();
	s.folder_members.clear ();
	s.retiring_ports.clear ();
	s.retiring_processors.clear ();
	for (auto const& id : s.ids) {
		auto route = s.session.route_by_id (id);
		if (!route) { return false; }
		State::RouteState state;
		{
			PBD::Mutex::Lock lock (s.session.engine ().process_lock ());
			state.xml.reset (&route->get_state ());
		}
		state.group = route->route_group ();
		if (state.group) { state.group_xml.reset (&state.group->get_state ()); }
		state.original = route;
		for (char const* property : { "audio-playlist", "midi-playlist" }) {
			PBD::ID playlist_id;
			if (state.xml->get_property (property, playlist_id)) {
				auto playlist = s.session._playlists->by_id (playlist_id);
				if (playlist) { state.playlists.push_back (playlist); }
			}
		}
		s.routes.emplace (id, std::move (state));
		route->foreach_processor ([&s] (std::weak_ptr<Processor> wp) {
			if (auto processor = wp.lock ()) {
				if (std::dynamic_pointer_cast<Send> (processor) || std::dynamic_pointer_cast<PortInsert> (processor)) {
					s.retiring_processors.insert (processor);
				}
			}
		});
		/* Capture both directions and processor/side-chain ports. Input edges
		 * also remember connections originating on a surviving route. */
		auto capture_io = [&s] (std::weak_ptr<IO> const& wio) {
			if (auto io = wio.lock ()) {
				for (auto const& port : *io->ports ()) {
					s.retiring_ports.insert (port);
					std::vector<std::string> peers;
					port->get_connections (peers);
					for (auto const& peer : peers) { s.connections.emplace (port->name (), peer); }
				}
			}
		};
		for (auto const& io : route->all_inputs ()) { capture_io (io); }
		for (auto const& io : route->all_outputs ()) { capture_io (io); }
	}
	for (auto const& route : *s.session.get_routes ()) {
		s.order[route->id ()] = route->presentation_info ().order ();
		if (!route->km_folder_parent_id ().empty () && s.ids.count (PBD::ID (route->km_folder_parent_id ()))) {
			s.folder_members[route->id ()] = route->km_folder_parent_id ();
		}
		int index = 0;
		route->foreach_processor ([&] (std::weak_ptr<Processor> wp) {
			auto processor = wp.lock ();
			auto send = std::dynamic_pointer_cast<InternalSend> (processor);
			if (send && send->role () != Delivery::Listen &&
			    (s.ids.count (route->id ()) || s.ids.count (send->target_id ()))) {
				State::SendState ss;
				ss.source = route->id ();
				ss.target = send->target_id ();
				ss.xml.reset (&send->get_state ());
				ss.index = index;
				s.sends.push_back (std::move (ss));
				s.retiring_processors.insert (processor);
			}
			if (processor && processor->display_to_user ()) { ++index; }
		});
	}
	return true;
}

bool
RouteHistoryCommand::remove ()
{
	State& s (*_state);
	if (!capture ()) { return false; }
	auto routes = std::make_shared<RouteList> ();
	for (auto const& id : s.ids) { routes->push_back (s.session.route_by_id (id)); }
	s.session.remove_routes (routes);
	finish_removal ();
	return std::all_of (s.ids.begin (), s.ids.end (), [&] (PBD::ID const& id) { return !s.session.route_by_id (id); });
}

void
RouteHistoryCommand::finish_removal ()
{
	State& s (*_state);
	for (auto const& processor : s.retiring_processors) {
		if (auto send = std::dynamic_pointer_cast<Send> (processor)) { send->km_retire_for_history (); }
		if (auto insert = std::dynamic_pointer_cast<PortInsert> (processor)) { insert->km_retire_for_history (); }
	}
	s.retiring_processors.clear ();
	for (auto const& item : s.routes) {
		if (auto original = item.second.original.lock ()) {
			for (auto const& playlist : item.second.playlists) {
				if (playlist->time_domain_parent () == original.get ()) { playlist->clear_time_domain_parent (); }
			}
		}
	}
	if (s.retiring_ports.empty ()) { return; }
	/* PortDeleter normally waits for the connection thread. Undo/Redo can
	 * run again before that thread, or a script can retain the old Route.
	 * Retire only the exact captured ports, synchronously, after the route
	 * has left the process graph. Old IO destructors see a unique retired
	 * name, so they cannot remove the restored route's same-name ports. */
	PBD::Mutex::Lock lock (s.session.engine ().process_lock ());
	for (auto const& port : s.retiring_ports) {
		port->disconnect_all ();
		if (s.session.engine ().get_port_by_name (port->name ()) == port) {
			s.session.engine ().unregister_port (port);
		}
		port->signal_drop ();
		port->drop ();
		port->_name = std::string ("km-retired-") + PBD::ID ().to_s ();
	}
	s.retiring_ports.clear ();
}

bool
RouteHistoryCommand::restore ()
{
	State& s (*_state);
	/* Check all identities before creating anything. No unrelated route is
	 * replaced, renamed or reset by undo. */
	for (auto const& item : s.routes) {
		std::string name;
		item.second.xml->get_property ("name", name);
		if (s.session.route_by_id (item.first) || s.session.route_by_name (name)) {
			warning << _("Cannot restore the deleted track: its name or identity is already in use.") << endmsg;
			return false;
		}
	}
	RouteList restored;
	try {
		for (auto const& item : s.routes) {
			XMLNode xml (*item.second.xml);
			/* All aux sends are restored after every target has been added.
			 * The session itself regenerates Listen sends to the monitor. */
			xml.remove_nodes_and_delete ("type", "intsend");
			auto route = s.session.XMLRouteFactory (xml, Stateful::current_state_version);
			if (!route) { throw failed_constructor (); }
			restored.push_back (route);
		}
	} catch (...) {
		for (auto const& route : restored) { route->drop_references (); }
		warning << _("The deleted tracks could not be restored; existing tracks were left unchanged.") << endmsg;
		return false;
	}
	s.session.add_routes (restored, false, false, PresentationInfo::max_order);
	s.present = std::all_of (s.ids.begin (), s.ids.end (), [&] (PBD::ID const& id) { return bool (s.session.route_by_id (id)); });
	if (!s.present) { throw failed_constructor (); }
	Slavable::Assign (&s.session.vca_manager ());
	for (auto const& route : restored) {
		auto found = s.routes.find (route->id ());
		if (found == s.routes.end ()) { continue; }
		auto group = found->second.group;
		if (group) {
			if (std::find (s.session.route_groups ().begin (), s.session.route_groups ().end (), group) == s.session.route_groups ().end ()) {
				group = s.session.route_group_by_name (group->name ());
				if (!group) {
					group = s.session.new_route_group (found->second.group->name ());
					s.session.add_route_group (group);
					if (found->second.group_xml) { group->set_state (*found->second.group_xml, Stateful::current_state_version); }
				}
			}
			group->add (route);
		}
		/* Reinstall the disk I/O configuration as for template creation. */
		if (std::dynamic_pointer_cast<Track> (route)) {
			PBD::Mutex::Lock lock (s.session.engine ().process_lock ());
			IOChange change (IOChange::Type (IOChange::ConfigurationChanged | IOChange::ConnectionsChanged));
			change.after = route->input ()->n_ports ();
			route->input ()->changed (change);
			change.after = route->output ()->n_ports ();
			route->output ()->changed (change);
		}
		if (std::dynamic_pointer_cast<MidiTrack> (route) || route->n_inputs ().n_midi ()) {
			route->output ()->changed.connect_same_thread (s.session, std::bind (&Session::midi_output_change_handler, &s.session, std::placeholders::_1, std::weak_ptr<Route> (route)));
		}
	}
	for (auto const& item : s.sends) {
		auto source = s.session.route_by_id (item.source);
		auto target = s.session.route_by_id (item.target);
		if (!source || !target) {
			warning << _("A send destination is no longer available while restoring the deleted track.") << endmsg;
			continue;
		}
		PBD::ID id;
		if (item.xml->get_property ("id", id) && source->processor_by_id (id)) { continue; }
		Delivery::Role role = Delivery::Aux;
		item.xml->get_property ("role", role);
		try {
			if (!target->internal_return ()) { target->add_internal_return (); }
			auto send = std::make_shared<InternalSend> (s.session, source->pannable (), source->mute_master (), source, std::shared_ptr<Route> (), role, true);
			if (send->set_state (*item.xml, Stateful::current_state_version) || source->add_processor_by_index (send, item.index, nullptr, false)) {
				warning << _("A send could not be restored with the deleted track.") << endmsg;
			}
		} catch (...) {
			warning << _("A send could not be restored with the deleted track.") << endmsg;
		}
	}
	/* Existing children of a restored folder were ungrouped on deletion.
	 * Reattach them before reconnecting the saved edges. */
	for (auto const& member : s.folder_members) {
		auto child = s.session.route_by_id (member.first);
		auto folder = s.session.route_by_id (PBD::ID (member.second));
		if (child && folder && child->km_folder_parent_id () != member.second) {
			if (!child->km_set_folder_parent (folder)) {
				warning << _("A track could not be returned to its restored folder.") << endmsg;
			}
		}
	}
	{
		PBD::Mutex::Lock lock (s.session.engine ().process_lock ());
		for (auto const& edge : s.connections) {
			auto port = s.session.engine ().get_port_by_name (edge.first);
			if (!port || port->connect (edge.second) != 0) {
				warning << _("A saved connection could not be restored: ") << edge.first << " -> " << edge.second << endmsg;
			}
		}
	}
	{
		PresentationInfo::ChangeSuspender changes;
		for (auto const& order : s.order) {
			if (auto route = s.session.route_by_id (order.first)) { route->set_presentation_order (order.second); }
		}
	}
	s.session._playlists->update_tracking ();
	s.session.graph_reordered (false);
	s.session.update_route_solo_state ();
	s.session.set_dirty ();
	return true;
}

void
RouteHistoryCommand::apply (bool present)
{
	State& s (*_state);
	if (present == s.present || s.session.actively_recording () || s.session.deletion_in_progress ()) { return; }
	PBD::Unwinder<bool> replay (s.session._route_history_replay, true);
	Session::StateProtector protector (&s.session);
	try {
		if (present ? restore () : remove ()) { s.present = present; }
	} catch (...) {
		/* Keep command state consistent if integration after add_routes
		 * fails: a subsequent Redo Delete must still remove the live routes. */
		s.present = std::all_of (s.ids.begin (), s.ids.end (), [&] (PBD::ID const& id) { return bool (s.session.route_by_id (id)); });
		warning << _("The track undo operation could not be completed.") << endmsg;
	}
}
