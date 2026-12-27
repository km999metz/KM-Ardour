/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include <memory>
#include <string>

#include "pbd/command.h"
#include "pbd/whitespace.h"
#include "ardour/plugin_insert.h"
#include "ardour/session.h"

namespace ARDOUR {

// Change the session's insert label without reloading the plug-in or
// copying its state. Resolve by ID after a delete/restore or a move.
class KMPluginRename final : public PBD::Command
{
public:
	static void rename (Session& session, std::shared_ptr<PluginInsert> const& insert,
	                    std::string name, std::string const& label)
	{
		PBD::strip_whitespace_edges (name);
		if (!insert || !session.writable () || name.empty () || name == insert->name () ||
		    session.processor_by_id (insert->id ()) != insert) {
			return;
		}
		std::unique_ptr<KMPluginRename> cmd (new KMPluginRename (session, *insert, name));
		session.begin_reversible_command (label);
		(*cmd) ();
		session.commit_reversible_command (cmd.release ());
	}

	~KMPluginRename () override { drop_references (); }
	void undo () override { apply (_before); }
	void operator() () override { apply (_after); }
	XMLNode& get_state () const override { return *new XMLNode ("KMPluginEditSessionOnly"); }

private:
	KMPluginRename (Session& session, PluginInsert const& insert, std::string const& name)
		: _session (session), _processor_id (insert.id ()), _before (insert.name ()), _after (name) {}

	void apply (std::string const& name)
	{
		auto insert = std::dynamic_pointer_cast<PluginInsert> (_session.processor_by_id (_processor_id));
		if (insert && insert->set_name (name)) {
			_session.set_dirty ();
		}
	}

	Session& _session;
	PBD::ID _processor_id;
	std::string _before;
	std::string _after;
};

} // namespace ARDOUR
