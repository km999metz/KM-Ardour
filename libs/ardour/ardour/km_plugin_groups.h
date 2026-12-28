/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <algorithm>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "pbd/command.h"
#include "pbd/signals.h"
#include "pbd/uuid.h"
#include "pbd/xml++.h"
#include "ardour/plugin_insert.h"
#include "ardour/route.h"
#include "ardour/session.h"

namespace ARDOUR {

/* UI-thread operations. Membership travels with the insert's normal session
 * state. No routing, processor order or native bypass parameters are changed. */
class KMPluginGroups
{
public:
	struct Group {
		std::string id, name;
		bool enabled = true;
		std::vector<PBD::ID> members;
	};

	explicit KMPluginGroups (std::shared_ptr<Route> const& route) : _route (route) {}

	static PBD::Signal<void(PBD::ID)>& Changed ()
	{
		static PBD::Signal<void(PBD::ID)> signal;
		return signal;
	}

	static bool eligible (std::shared_ptr<Processor> const& p)
	{
		auto pi = std::dynamic_pointer_cast<PluginInsert> (p);
		return pi && pi->display_to_user () && pi->get_count () && !pi->is_channelstrip () && !pi->is_instrument ();
	}

	static bool blocked (std::shared_ptr<Processor> const& p)
	{
		return eligible (p) && !read (p).enabled;
	}

	bool blocked (PBD::ID const& id) const
	{
		return _route && blocked (_route->processor_by_id (id));
	}

	/* View state is independent of the members' audio bypass/undo state.
	 * Route-owned XML keeps both processor boxes in sync and survives save/load.
	 */
	bool collapsed (std::string const& id) const
	{
		if (!_route || id.empty ()) { return false; }
		bool value = false;
		if (auto* xml = _route->extra_xml ("KMPluginGroupView", false)) {
			xml->get_property (("group-" + id).c_str (), value);
		}
		return value;
	}

	bool set_collapsed (std::string const& id, bool value)
	{
		if (!_route) { return false; }
		auto const all = groups ();
		if (std::none_of (all.begin (), all.end (), [&] (Group const& g) { return g.id == id; }) ||
		    collapsed (id) == value) { return false; }
		auto* xml = _route->extra_xml ("KMPluginGroupView", true);
		if (value) {
			xml->set_property (("group-" + id).c_str (), true);
		} else {
			xml->remove_property ("group-" + id);
		}
		if (_route->session ().writable ()) { _route->session ().set_dirty (); }
		Changed () (_route->id ());
		return true;
	}

	/* The first member determines group order even after plug-in reordering. */
	std::vector<Group> groups () const
	{
		std::vector<Group> result;
		if (!_route) { return result; }
		std::map<std::string, size_t> slots;
		_route->foreach_processor ([&] (std::weak_ptr<Processor> weak) {
			auto p = weak.lock ();
			if (!eligible (p)) { return; }
			auto const m = read (p);
			if (m.id.empty ()) { return; }
			auto slot = slots.emplace (m.id, result.size ());
			if (slot.second) { result.push_back ({m.id, m.name, m.enabled, {}}); }
			result[slot.first->second].members.push_back (p->id ());
		});
		return result;
	}

	bool group (std::vector<PBD::ID> const& members, std::string const& name)
	{
		auto const all = groups ();
		auto const label = trimmed (name);
		if (!unique_name (all, label)) { return false; }
		std::string id;
		do { id = PBD::UUID ().to_s ().substr (0, 8); }
		while (std::any_of (all.begin (), all.end (), [&] (Group const& g) { return g.id == id; }));
		return commit ("Group plug-ins", {{id, label, true, members}});
	}

	bool ungroup (std::string const& id)
	{
		for (auto const& g : groups ()) {
			if (g.id == id) { return commit ("Ungroup plug-ins", {{"", "", true, g.members}}); }
		}
		return false;
	}

	/* An empty destination removes just these members from their groups. */
	bool move (std::vector<PBD::ID> const& members, std::string const& destination)
	{
		if (destination.empty ()) { return commit ("Remove from plug-in group", {{"", "", true, members}}); }
		for (auto const& g : groups ()) {
			if (g.id == destination) { return commit ("Move to plug-in group", {{g.id, g.name, g.enabled, members}}); }
		}
		return false;
	}

	bool rename (std::string const& id, std::string const& name)
	{
		auto const all = groups ();
		auto const label = trimmed (name);
		if (!unique_name (all, label)) { return false; }
		for (auto const& g : all) {
			if (g.id == id) { return commit ("Rename plug-in group", {{id, label, g.enabled, g.members}}); }
		}
		return false;
	}

	bool toggle (std::string const& clicked, std::set<std::string> const& selected = {})
	{
		bool const compare = selected.size () > 1 && selected.count (clicked);
		std::vector<Group> targets;
		size_t on = 0, next = 0;
		bool found = false;
		for (auto const& g : groups ()) {
			if (clicked == g.id) {
				if (!compare) { return commit ("Toggle plug-in group", {{g.id, g.name, !g.enabled, g.members}}); }
				found = true;
			}
			if (compare && selected.count (g.id)) {
				targets.push_back (g);
				if (g.enabled) { ++on; next = targets.size (); }
			}
		}
		if (!found || targets.size () != selected.size ()) { return false; }
		next = on == 1 ? next % targets.size () : 0;
		for (size_t i = 0; i < targets.size (); ++i) { targets[i].enabled = i == next; }
		return commit ("Compare plug-in groups", targets);
	}

private:
	struct Member {
		std::string id, name;
		bool enabled = true;
		bool was_active = false;
	};

	static std::string trimmed (std::string const& s)
	{
		auto first = s.find_first_not_of (" \t\r\n");
		return first == std::string::npos ? "" : s.substr (first, s.find_last_not_of (" \t\r\n") - first + 1);
	}

	static bool unique_name (std::vector<Group> const& all, std::string const& name)
	{
		return !name.empty () && std::none_of (all.begin (), all.end (), [&] (Group const& g) { return g.name == name; });
	}

	static Member read (std::shared_ptr<Processor> const& p)
	{
		Member m;
		auto* xml = p->extra_xml ("KMPluginGroup", false);
		if (xml && xml->get_property ("id", m.id) && !m.id.empty ()) {
			xml->get_property ("name", m.name);
			xml->get_property ("enabled", m.enabled);
			xml->get_property ("was-active", m.was_active);
		}
		/* While enabled, individual edits always supersede the last snapshot. */
		if (m.enabled) { m.was_active = p->active (); }
		return m;
	}

	static void store (std::shared_ptr<Processor> const& p, Member const& m)
	{
		auto* xml = p->extra_xml ("KMPluginGroup", true);
		if (m.id.empty ()) {
			for (auto key : {"id", "name", "enabled", "was-active"}) { xml->remove_property (key); }
		} else {
			xml->set_property ("id", m.id);
			xml->set_property ("name", m.name);
			xml->set_property ("enabled", m.enabled);
			xml->set_property ("was-active", m.was_active);
		}
	}

	struct Change {
		PBD::ID id;
		Member before, after;
	};

	class Edit final : public PBD::Command
	{
	public:
		Edit (Session& s, PBD::ID const& route, std::vector<Change> changes)
			: _session (s), _route_id (route), _changes (std::move (changes)) {}
		~Edit () override { drop_references (); }
		void undo () override { apply (false); }
		void operator() () override { apply (true); }
		XMLNode& get_state () const override { return *new XMLNode ("KMPluginGroupSessionOnly"); }

		/* Resolve IDs again after undo of a track/insert deletion. Never
		 * activate a replacement plug-in or partially switch a stale set. */
		bool apply (bool forward)
		{
			auto route = _session.route_by_id (_route_id);
			if (!route) { return false; }
			bool const bypassed = route->fx_bypassed ();
			std::vector<std::shared_ptr<Processor>> processors;
			for (auto const& c : _changes) {
				auto p = route->processor_by_id (c.id);
				if (!eligible (p)) { return false; }
				processors.push_back (p);
			}
			/* Disable the outgoing group first. Hard bypass leaves automation
			 * and the plug-in's own bypass switch intact, including VST3. */
			for (bool enable : {false, true}) {
				for (size_t i = 0; i < _changes.size (); ++i) {
					auto const& c = _changes[i];
					auto const& m = forward ? c.after : c.before;
					if (m.enabled != enable) { continue; }
					auto const& p = processors[i];
					store (p, m);
					if (c.before.enabled == c.after.enabled) { continue; }
					bool const active = enable && m.was_active;
					if (bypassed) {
						/* Undo/redo under the temporary track FX switch edits its
						 * snapshot, leaving the live processors bypassed. */
						route->km_update_bypassed_fx (p, active);
					} else if (active != p->active ()) {
						if (active) { p->activate (); } else { p->deactivate (); }
					}
				}
			}
			_session.set_dirty ();
			KMPluginGroups::Changed () (_route_id);
			return true;
		}

	private:
		Session& _session;
		PBD::ID _route_id;
		std::vector<Change> _changes;
	};

	bool commit (std::string const& label, std::vector<Group> const& targets)
	{
		if (!_route || _route->fx_bypassed ()) { return false; }
		auto& session = _route->session ();
		if (!session.writable () || session.route_by_id (_route->id ()) != _route) { return false; }
		std::vector<Change> changes;
		std::set<PBD::ID> seen;
		for (auto const& g : targets) {
			for (auto const& id : g.members) {
				if (!seen.insert (id).second) { continue; }
				auto p = _route->processor_by_id (id);
				if (!eligible (p)) { return false; }
				auto const m = read (p);
				if (m.id == g.id && m.name == g.name && m.enabled == g.enabled) { continue; }
				changes.push_back ({id, m, {g.id, g.name, g.enabled, m.was_active}});
			}
		}
		if (changes.empty ()) { return false; }
		std::unique_ptr<Edit> command (new Edit (session, _route->id (), std::move (changes)));
		if (!command->apply (true)) { return false; }
		session.begin_reversible_command (label);
		session.commit_reversible_command (command.release ());
		return true;
	}

	std::shared_ptr<Route> _route;
};

} // namespace ARDOUR
