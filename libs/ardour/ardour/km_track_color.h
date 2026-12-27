/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <map>
#include <memory>
#include <string>

#include "pbd/command.h"
#include "ardour/route.h"
#include "ardour/session.h"

namespace ARDOUR {

// Keep only the RGBA value so the source can be recolored, deleted or closed.
class KMTrackColorClipboard
{
	using Color = PresentationInfo::color_t;

	class Paste final : public PBD::Command
	{
	public:
		Paste (Session& session, RouteList const& targets, Color color)
			: _session (session), _color (color)
		{
			for (auto const& route : targets) {
				if (route && route->presentation_info ().color () != color) {
					_before.emplace (route->id (), route->presentation_info ().color ());
				}
			}
		}
		~Paste () override { drop_references (); }
		bool empty () const override { return _before.empty (); }
		void undo () override { apply (false); }
		void operator() () override { apply (true); }
		XMLNode& get_state () const override { return *new XMLNode ("KMTrackColorSessionOnly"); }

	private:
		void apply (bool paste)
		{
			PresentationInfo::ChangeSuspender batch;
			// A later delete and undo may have rebuilt the route under its original ID.
			for (auto const& entry : _before) {
				if (auto route = _session.route_by_id (entry.first)) {
					route->presentation_info ().set_color (paste ? _color : entry.second);
				}
			}
			_session.set_dirty ();
		}

		Session& _session;
		Color _color;
		std::map<PBD::ID, Color> _before;
	};

public:
	bool available () const { return _available; }

	void copy (Route const& source)
	{
		_color = source.color ();
		_available = true;
	}

	void paste (Session& session, RouteList const& targets, std::string const& label) const
	{
		if (!_available || !session.writable ()) {
			return;
		}
		std::unique_ptr<Paste> command (new Paste (session, targets, _color));
		if (command->empty ()) {
			return;
		}
		session.begin_reversible_command (label);
		(*command) ();
		session.commit_reversible_command (command.release ());
	}

private:
	Color _color = 0;
	bool _available = false;
};

} // namespace ARDOUR
