// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <string>

namespace Gtk { class Window; }

namespace KM {
	// Returns an existing, newly converted statefile, or empty on cancel/failure.
	std::string import_cakewalk (Gtk::Window& parent);
}
