/* KM Ardour: session-local undo for user edits in plugin editors. */
#pragma once

#include <memory>
#include <string>
#include <functional>
#include <sigc++/trackable.h>

#include "pbd/signals.h"

namespace ARDOUR { class PluginInsert; }

class KMPluginUndo : public sigc::trackable, public PBD::ScopedConnectionList, public std::enable_shared_from_this<KMPluginUndo>
{
public:
	static std::shared_ptr<KMPluginUndo> watch (std::shared_ptr<ARDOUR::PluginInsert>, bool watch_opaque_state = false);
	static void begin_state (std::shared_ptr<ARDOUR::PluginInsert>, std::string const&);
	static void end_state (std::shared_ptr<ARDOUR::PluginInsert>);
	static void finish_pending (std::shared_ptr<ARDOUR::PluginInsert>);
	static void drain ();
	bool matches_next (bool redo) const;
	bool step (bool redo);
	~KMPluginUndo ();

private:
	struct Impl;
	explicit KMPluginUndo (std::shared_ptr<ARDOUR::PluginInsert>);
	std::unique_ptr<Impl> _impl;
};
