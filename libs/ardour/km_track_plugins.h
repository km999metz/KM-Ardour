// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <filesystem>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

#include "pbd/id.h"
#include "pbd/xml++.h"
#include "ardour/session.h"

namespace KMTrack {
namespace PluginFiles {

namespace fs = std::filesystem;

inline bool
digits (std::string const& s)
{
	return !s.empty () && s.find_first_not_of ("0123456789") == std::string::npos;
}

inline void
check_path (std::string const& name)
{
	fs::path const p (name);
	if (name.empty () || p.has_root_path () || name.find_first_of ("\\:\r\n\t") != std::string::npos ||
	    name.find ('\0') != std::string::npos || p.generic_string () != name) {
		throw std::runtime_error ("Invalid LV2 state filename.");
	}
	for (auto const& part : p) {
		if (part.empty () || part == "." || part == "..") {
			throw std::runtime_error ("Invalid LV2 state path.");
		}
	}
}

/* The same state format is used by track inserts and individual clip effects.
 * Leave embedded plug-in data (including VST parameter IDs) untouched. */
template <typename F>
void
visit (XMLNode& node, bool importing, F const& handle)
{
	if (node.name () == "Processor" || node.name () == "RegionFXPlugin") {
		/* Route checks processor IDs before normal ID regeneration. */
		if (importing) { node.set_property ("id", PBD::ID ().to_s ()); }
		XMLNode* lv2 = node.child ("lv2");
		if (node.has_property_with_value ("type", "lv2") != (lv2 != nullptr) ||
		    (lv2 && node.children ("lv2").size () != 1)) {
			throw std::runtime_error ("Invalid LV2 plug-in state.");
		}
		if (lv2) {
			lv2->remove_property ("template-dir");
			std::string state;
			if (lv2->get_property ("state-dir", state)) {
				if (state.compare (0, 5, "state") != 0 || !digits (state.substr (5)) ||
				    state.size () > 15 || (state.size () == 15 && state > "state4294967295")) {
					throw std::runtime_error ("Invalid LV2 state directory.");
				}
				handle (node, *lv2, state);
			}
		}
	}
	for (auto* child : node.children ()) {
		visit (*child, importing, handle);
	}
}

} // namespace PluginFiles

inline void
collect_plugins (ARDOUR::Session& session, XMLNode& root, XMLNode& assets, std::vector<std::string>& paths)
{
	namespace fs = std::filesystem;
	PluginFiles::visit (root, false, [&] (XMLNode& owner, XMLNode& lv2, std::string const& state) {
		std::string id;
		if (!owner.get_property ("id", id) || !PluginFiles::digits (id)) {
			throw std::runtime_error ("Missing LV2 insert ID.");
		}
		fs::path const dir = fs::path (session.plugins_dir ()) / id / state;
		if (!fs::is_regular_file (dir / "state.ttl") || !fs::file_size (dir / "state.ttl")) {
			throw std::runtime_error ("The LV2 plug-in state file is missing or empty.");
		}
		std::string const key = std::to_string (paths.size ());
		lv2.set_property ("km-state-key", key);
		for (auto const& entry : fs::recursive_directory_iterator (dir)) {
			if (fs::is_directory (entry.symlink_status ())) {
				continue;
			}
			/* Lilv can link to snapshots and external samples. Store their
			 * bytes under the names referenced by the state, never links. */
			if (!entry.is_regular_file ()) {
				throw std::runtime_error ("Unsupported or missing LV2 state file.");
			}
			auto const name = entry.path ().lexically_relative (dir).generic_string ();
			PluginFiles::check_path (name);
			XMLNode* file = assets.add_child ("PluginFile");
			file->set_property ("key", key);
			file->set_property ("file", name);
			paths.push_back (fs::canonical (entry.path ()).string ());
		}
	});
}

inline void
prepare_plugins (ARDOUR::Session& session, XMLNode& root, XMLNode& assets,
                 std::map<XMLNode*, std::string>& outputs, std::vector<std::string>& created_dirs)
{
	namespace fs = std::filesystem;
	std::map<std::string, std::map<std::string, XMLNode*>> groups;
	for (auto* file : assets.children ("PluginFile")) {
		std::string key, name;
		if (!file->get_property ("key", key) || !PluginFiles::digits (key) ||
		    !file->get_property ("file", name) || !groups[key].emplace (name, file).second) {
			throw std::runtime_error ("Missing or duplicate LV2 file information.");
		}
		PluginFiles::check_path (name);
	}
	PluginFiles::visit (root, true, [&] (XMLNode& owner, XMLNode& lv2, std::string const& state) {
		std::string key;
		if (!lv2.get_property ("km-state-key", key) || !groups.count (key) || !groups.at (key).count ("state.ttl")) {
			throw std::runtime_error ("Track package is missing LV2 state.");
		}
		/* Ardour reads sidecars by the XML insert ID before regenerating IDs.
		 * Use a session-owned ID so even an unavailable plug-in can reload. */
		std::string const id = owner.property ("id")->value ();
		fs::path const base (session.plugins_dir ());
		fs::path const dir = base / id;
		if (fs::is_symlink (base) || !fs::create_directories (dir)) {
			throw std::runtime_error ("Could not create an independent plug-in state directory.");
		}
		created_dirs.push_back (dir.string ());
		lv2.remove_property ("km-state-key");
		for (auto const& file : groups.at (key)) {
			fs::path const path = dir / state / file.first;
			fs::create_directories (path.parent_path ());
			outputs[file.second] = path.string ();
		}
		groups.erase (key);
	});
	if (!groups.empty ()) {
		throw std::runtime_error ("Track package contains unreferenced LV2 files.");
	}
}

} // namespace KMTrack
