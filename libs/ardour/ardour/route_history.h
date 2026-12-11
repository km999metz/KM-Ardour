/* Session-local undo for track and bus creation/deletion. */
#pragma once

#include <memory>
#include "pbd/command.h"
#include "ardour/types.h"

namespace ARDOUR {
class Session;

class RouteHistoryCommand : public PBD::Command {
public:
	RouteHistoryCommand (Session&, RouteList const&, bool addition);
	~RouteHistoryCommand () override;
	void undo () override;
	void operator() () override;
	XMLNode& get_state () const override;
	bool empty () const override;
	void finish_removal ();

private:
	struct State;
	std::unique_ptr<State> _state;
	bool capture ();
	bool remove ();
	bool restore ();
	void apply (bool present);
};
}
