/* KM Ardour portable track files. GPL-2.0-or-later */
#include "ardour/session.h"
#include "ardour/audioengine.h"
#include "ardour/file_source.h"
#include "ardour/io.h"
#include "ardour/playlist_factory.h"
#include "ardour/playlist_source.h"
#include "ardour/port.h"
#include "ardour/region.h"
#include "ardour/region_factory.h"
#include "ardour/region_fx_plugin.h"
#include "ardour/session_directory.h"
#include "ardour/session_playlists.h"
#include "ardour/source_factory.h"
#include "ardour/track.h"
#include "pbd/types_convert.h"
#include "pbd/unwind.h"
#include "km_track_archive.h"
#include "km_track_plugins.h"

#include <set>

namespace PBD {
	DEFINE_ENUM_CONVERT(ARDOUR::PresentationInfo::Flag);
	DEFINE_ENUM_CONVERT(ARDOUR::Source::Flag);
}

using namespace ARDOUR;
using KMTrack::require_track;
using std::shared_ptr;
using std::string;

namespace {
namespace fs = std::filesystem;

string attr (XMLNode const& node, const char* key)
{
	string s;
	require_track (node.get_property (key, s) && !s.empty (), "Missing information in the track package.");
	return s;
}

XMLNode& section (XMLNode& node, const char* name)
{
	require_track (node.children (name).size () == 1, "Missing or duplicate section in the track package.");
	return *node.child (name);
}

string media_type (XMLNode const& node, const char* key = "type")
{
	string const t = attr (node, key);
	require_track (t == "audio" || t == "midi", "Unknown track media type.");
	return t;
}

template<typename F> void for_sources (XMLNode& region, F visit)
{
	uint32_t channels = 1;
	region.get_property ("channels", channels);
	require_track (channels && channels <= 1024 && region.property ("name") && region.property ("id") &&
	               region.property ("length") && region.property ("start"), "Invalid clip in track package.");
	for (auto prefix : {"source-", "master-source-"}) {
		if (string (prefix) == "master-source-" && !region.property ("master-source-0")) { continue; }
		for (uint32_t i = 0; i < channels; ++i) {
			auto key = prefix + std::to_string (i);
			visit (key.c_str (), attr (region, key.c_str ()));
		}
	}
}

template<typename F> void for_cues (XMLNode& route, F visit)
{
	for (auto* p : route.children ("Processor")) {
		if (auto* triggers = p->child ("Triggers")) {
			for (auto* t : triggers->children ("Trigger")) {
				string id;
				if (t->get_property ("region", id)) { visit (*t, id); }
			}
		}
	}
}

/* Follow just the media dependencies of this track, including alternate
 * playlists, cue slots, original takes and the parts of combined clips. */
struct Snapshot {
	Session& session;
	XMLNode& sources;
	XMLNode& regions;
	XMLNode& assets;
	std::vector<string> files;
	std::set<string> seen_sources, seen_regions;
	std::map<string, string> file_ids;
	std::map<string, shared_ptr<Region>> originals;

	Snapshot (Session& s, XMLNode& root)
		: session (s)
		, sources (*root.add_child ("Sources"))
		, regions (*root.add_child ("Regions"))
		, assets (*root.add_child ("Assets"))
	{
		for (auto const& pair : RegionFactory::compound_associations ()) {
			originals[pair.first->id ().to_s ()] = pair.second;
		}
	}

	void extra_region (shared_ptr<Region> r)
	{
		if (!r || !seen_regions.insert (r->id ().to_s ()).second) { return; }
		auto& state = r->get_state ();
		regions.add_child_nocopy (state);
		clip (state);
	}

	void clip (XMLNode& r)
	{
		/* Store each nested source once in dependency order, outside the
		 * parent region. Ardour adds NestedSource back on session save. */
		r.remove_nodes_and_delete ("NestedSource");
		for_sources (r, [this] (const char*, string const& id) { source (id); });
	}

	void source (string const& id)
	{
		if (!seen_sources.insert (id).second) { return; }
		auto src = session.source_by_id (PBD::ID (id));
		require_track (src && !(src->flags () & Source::Missing), "A clip is missing its original recording.");
		src->session_saved (); // flush edited MIDI before reading the SMF
		std::unique_ptr<XMLNode> state (&src->get_state ());
		if (auto file = std::dynamic_pointer_cast<FileSource> (src)) {
			auto const path = file->path ();
			require_track (fs::is_regular_file (path), "Cannot locate a recording used by the track.");
			auto added = file_ids.emplace (path, std::to_string (files.size ()));
			if (added.second) {
				auto* media = assets.add_child ("Media");
				media->set_property ("name", fs::path (path).filename ().string ());
				media->set_property ("type", src->type ().to_string ());
				files.push_back (path);
			}
			state->set_property ("asset", added.first->second);
			state->remove_property ("origin");
			state->set_property ("name", fs::path (path).filename ().string ());
		} else if (state->property ("playlist")) {
			for (auto* r : section (*state, "Playlist").children ("Region")) {
				clip (*r);
				auto const it = originals.find (attr (*r, "id"));
				if (it != originals.end ()) {
					r->set_property ("km-original", it->second->id ().to_s ());
					extra_region (it->second);
				}
			}
		} else {
			throw std::runtime_error ("This track uses a source that cannot be saved as a track file.");
		}
		sources.add_child_nocopy (*state.release ());
		extra_region (RegionFactory::get_whole_region_for_source (src));
	}
};

/* Local route IDs cannot be interpreted in another song. Rebind sends by
 * bus name. Keep the port layout, and use Master when a mix bus is absent. */
void prepare_route (Session& session, XMLNode& route, std::set<string>& warnings)
{
	string const type = media_type (route, "default-type");
	int version = 0;
	require_track (route.get_property ("version", version) && version == PBD::Stateful::current_state_version &&
	               route.property ((type + "-playlist").c_str ()) && !route.child ("freeze-info") &&
	               !route.children ("Processor").empty () && route.children ("IO").size () == 2,
	               "Incompatible track state. Use a matching version of KM Ardour.");
	auto& info = section (route, "PresentationInfo");
	PresentationInfo::Flag flags = PresentationInfo::AudioTrack;
	info.get_property ("flags", flags);
	info.set_property ("flags", PresentationInfo::Flag ((type == "audio" ? PresentationInfo::AudioTrack : PresentationInfo::MidiTrack) |
	                                                  (flags & PresentationInfo::TriggerTrack)));
	route.remove_property ("route-group");
	route.remove_nodes_and_delete ("Slavable");
	route.remove_nodes_and_delete ("KMFolder");
	route.remove_node_and_delete ("Controllable", "name", "rec-enable");

	for (auto* p : route.children ("Processor")) {
		if (!p->has_property_with_value ("role", "Aux")) { continue; }
		string name;
		p->get_property ("km-target", name);
		p->remove_property ("km-target");
		auto target = session.route_by_name (name);
		if (target && !target->is_track () && !target->is_singleton ()) {
			p->set_property ("target", target->id ());
		} else {
			p->remove_property ("target");
			warnings.insert ("Missing send destination: " + name);
		}
	}
	auto master = session.master_out ();
	for (auto* io : route.children ("IO")) {
		media_type (*io, "default-type");
		bool out = io->has_property_with_value ("direction", "Output");
		size_t channel = 0;
		for (auto* port : io->children ("Port")) {
			bool audio = media_type (*port) == "audio";
			std::set<string> keep;
			bool missing = false;
			for (auto* c : port->children ("Connection")) {
				string const other = attr (*c, "other");
				if (session.engine ().get_port_by_name (other)) {
					keep.insert (other);
				} else {
					missing = true;
					warnings.insert ("Missing connection: " + other);
				}
			}
			if (missing) {
				port->remove_nodes_and_delete ("Connection");
				if (out && audio && keep.empty () && master && master->n_inputs ().n_audio ()) {
					keep.insert (master->input ()->nth (channel % master->n_inputs ().n_audio ())->name ());
					warnings.insert ("Unconnected audio outputs were routed to Master.");
				}
				for (auto const& name : keep) { port->add_child ("Connection")->set_property ("other", name); }
			}
			if (audio) { ++channel; }
		}
	}
}

/* Allocate all media and plug-in paths under the destination song. Track
 * only files created by this attempt so a failed import can remove them. */
struct ImportedFiles {
	std::map<string, std::pair<string, string>> media;
	std::vector<string> written, dirs;
	bool committed = false;

	~ImportedFiles ()
	{
		if (committed) { return; }
		std::error_code ec;
		for (auto const& f : written) { fs::remove (f, ec); }
		for (auto const& d : dirs) { fs::remove_all (d, ec); }
	}

	void extract (Session& s, XMLNode& root, KMTrack::Reader& reader)
	{
		auto& assets = section (root, "Assets");
		std::map<XMLNode*, string> plugins;
		KMTrack::prepare_plugins (s, root, assets, plugins, dirs);
		for (auto* entry : assets.children ()) {
			string dest;
			if (entry->name () == "Media") {
				auto const type = media_type (*entry);
				string const name = attr (*entry, "name");
				require_track (name.find_first_of ("/\\:") == string::npos && name != "." && name != "..", "Invalid media filename.");
				auto const& dir = s.session_directory ();
				string const base = type == "audio" ? dir.sound_path () : dir.midi_path ();
				string const leaf = "KM-" + PBD::ID ().to_s () + "-" + name;
				dest = (fs::path (base) / leaf).string ();
				media.emplace (std::to_string (written.size ()), std::make_pair (type, leaf));
			} else {
				require_track (plugins.count (entry), "Unrecognized file in the track package.");
				dest = plugins.at (entry);
			}
			reader.extract (dest);
			written.push_back (dest);
			if (entry->has_property_with_value ("file", "state.ttl")) {
				require_track (fs::file_size (dest) > 0, "Empty LV2 state file.");
			}
		}
		reader.finish ();
	}
};

struct Restore {
	Session& session;
	ImportedFiles files;
	std::map<string, shared_ptr<Source>> sources;
	std::map<string, shared_ptr<Playlist>> playlists;
	std::map<string, shared_ptr<Region>> extras;
	std::vector<std::pair<shared_ptr<Region>, string>> combined;
	std::set<string> warnings;

	explicit Restore (Session& s) : session (s) {}

	void clip (XMLNode& r, string const& type)
	{
		require_track (r.name () == "Region" && media_type (r) == type && !r.child ("NestedSource"), "Invalid clip format.");
		for_sources (r, [&] (const char* key, string const& old) {
			auto it = sources.find (old);
			require_track (it != sources.end () && it->second->type ().to_string () == type, "Missing or mismatched clip media.");
			r.set_property (key, it->second->id ());
		});
		uint64_t group = 0;
		if (r.get_property ("rgroup", group)) {
			r.set_property ("rgroup", Region::get_region_operation_group_id (group, Paste));
		}
		/* Playlist::set_state looks up the region before calling its factory. */
		r.set_property ("id", PBD::ID ());
	}

	void playlist_state (XMLNode& node)
	{
		string type = media_type (node);
		node.remove_property ("shared-with-ids");
		node.remove_property ("pgroup-id");
		node.set_property ("orig-track-id", "0");
		string const name = attr (node, "name");
		if (session.playlists ()->by_name (name)) {
			node.set_property ("name", Playlist::bump_name (name, session));
		}
		for (auto* r : node.children ("Region")) { clip (*r, type); }
	}

	void check_fx (shared_ptr<Region> const& r, XMLNode& state)
	{
		uint32_t index = 0;
		for (auto* fx : state.children ("RegionFXPlugin")) {
			auto p = r->nth_plugin (index++);
			if (!p || !p->plugin ()) {
				string name;
				fx->get_property ("name", name);
				warnings.insert ("Unavailable clip plug-in: " + name);
			}
		}
	}

	void load_source (XMLNode& state)
	{
		string const id = attr (state, "id");
		string const type = media_type (state);
		require_track (state.name () == "Source" && !sources.count (id), "Invalid or duplicate media source.");
		state.remove_property ("origin");
		if (state.property ("playlist")) {
			require_track (type == "audio" && state.property ("offset") && state.property ("length") &&
			               state.property ("channel") && !state.property ("asset"), "Invalid combined audio source.");
			auto& pl = section (state, "Playlist");
			require_track (media_type (pl) == "audio", "Invalid combined playlist.");
			playlist_state (pl);
			/* Treat as a copy so Uncombine never reuses the old song's IDs. */
			state.set_property ("original", "0");
			state.remove_property ("owner");
			state.set_property ("name", "KM-" + PBD::ID ().to_s () + "-" + fs::path (attr (state, "name")).filename ().string ());
		} else {
			auto it = files.media.find (attr (state, "asset"));
			require_track (it != files.media.end () && it->second.first == type, "Missing track media file.");
			state.set_property ("name", it->second.second);
			state.remove_property ("asset");
		}
		Source::Flag flags = Source::Flag (0);
		state.get_property ("flags", flags);
		state.set_property ("flags", Source::Flag ((flags & (Source::Broadcast | Source::RF64_RIFF | Source::NoPeakFile)) |
		                                         (type == "midi" ? Source::Writable | (flags & Source::Empty) : 0)));
		auto src = SourceFactory::create (session, state, true);
		require_track (bool (src), "Cannot open a track media source.");
		sources.emplace (id, src);
		if (auto nested = std::dynamic_pointer_cast<PlaylistSource> (src)) {
			auto const& rows = nested->playlist ()->region_list_property ().rlist ();
			auto const& children = section (state, "Playlist").children ("Region");
			require_track (rows.size () == children.size (), "Incomplete combined clip.");
			auto row = rows.begin ();
			for (auto* child : children) {
				string original;
				if (child->get_property ("km-original", original)) { combined.emplace_back (*row, original); }
				check_fx (*row++, *child);
			}
		}
	}

	void load (XMLNode& root, XMLNode& route)
	{
		PBD::Unwinder<int> version (PBD::Stateful::loading_state_version, PBD::Stateful::current_state_version);
		PBD::Stateful::ForceIDRegeneration new_ids;
		Region::RegionGroupRetainer groups;
		for (auto* src : section (root, "Sources").children ()) { load_source (*src); }
		for (auto* r : section (root, "Regions").children ()) {
			string const id = attr (*r, "id");
			clip (*r, media_type (*r));
			auto region = RegionFactory::create (session, *r, true);
			require_track (region && extras.emplace (id, region).second, "Cannot restore a source or cue clip.");
			check_fx (region, *r);
		}
		for (auto const& pair : combined) {
			require_track (extras.count (pair.second), "Missing component of a combined clip.");
		}
		for_cues (route, [&] (XMLNode& trigger, string const& id) {
			require_track (extras.count (id), "Missing cue clip.");
			trigger.set_property ("region", extras.at (id)->id ());
		});
		for (auto* p : section (root, "Playlists").children ()) {
			auto id = attr (*p, "id");
			require_track (p->name () == "Playlist" && !playlists.count (id), "Invalid playlist in track file.");
			playlist_state (*p);
			auto pl = PlaylistFactory::create (session, *p);
			require_track (bool (pl), "Could not load the track playlist.");
			playlists.emplace (id, pl);
			auto const& rows = pl->region_list_property ().rlist ();
			auto const& children = p->children ("Region");
			require_track (rows.size () == children.size (), "Cannot restore every clip in the playlist.");
			auto row = rows.begin ();
			for (auto* child : children) { check_fx (*row++, *child); }
		}
		for (string const type : {"audio", "midi"}) {
			auto key = type + "-playlist";
			string id;
			if (!route.get_property (key.c_str (), id)) { continue; }
			require_track (playlists.count (id) && playlists.at (id)->data_type ().to_string () == type, "Missing active playlist.");
			route.set_property (key.c_str (), playlists.at (id)->id ());
		}
	}
};
} // namespace

void
Session::km_track_copy (shared_ptr<Track> tr, string const& path)
{
	require_track (tr && tr->playlist () && route_by_id (tr->id ()) == tr, "Choose an audio or MIDI track.");
	require_track (!actively_recording (), "Stop recording before copying a track.");
	require_track (tr->freeze_state () != Track::Frozen, "Unfreeze this track before copying so its editable clips and plug-ins can be included.");
	XMLTree doc;
	auto& root = *doc.set_root (new XMLNode ("KMTrack"));
	root.set_property ("format", "1");
	root.set_property ("sample-rate", nominal_sample_rate ());
	auto& route = tr->get_state ();
	root.add_child_nocopy (route);
	for (auto* p : route.children ("Processor")) {
		string target;
		if (p->has_property_with_value ("role", "Aux") && p->get_property ("target", target)) {
			auto bus = route_by_id (PBD::ID (target));
			if (bus) { p->set_property ("km-target", bus->name ()); }
		}
	}

	Snapshot snap (*this, root);
	auto* lists = root.add_child ("Playlists");
	auto candidates = playlists ()->playlists_for_track (tr);
	for (auto key : {"audio-playlist", "midi-playlist"}) {
		string id;
		if (route.get_property (key, id)) { candidates.push_back (playlists ()->by_id (PBD::ID (id))); }
	}
	std::set<string> included;
	for (auto const& pl : candidates) {
		require_track (bool (pl), "Missing track playlist.");
		if (!included.insert (pl->id ().to_s ()).second) { continue; }
		auto& state = pl->get_state ();
		lists->add_child_nocopy (state);
		for (auto* r : state.children ("Region")) { snap.clip (*r); }
	}
	for_cues (route, [&] (XMLNode&, string const& id) {
		auto r = RegionFactory::region_by_id (PBD::ID (id));
		require_track (bool (r), "A cue clip could not be found.");
		snap.extra_region (r);
	});
	KMTrack::collect_plugins (*this, root, snap.assets, snap.files);
	KMTrack::write_package (path, doc.write_buffer (), snap.files);
}

shared_ptr<Track>
Session::km_track_import (string const& path, PresentationInfo::order_t insert_at, string* warnings)
{
	require_track (writable () && !actively_recording (), "Track import requires a writable session with recording stopped.");
	KMTrack::Reader reader (path);
	XMLTree doc;
	require_track (doc.read_buffer (reader.manifest ().c_str ()) && doc.root () && doc.root ()->name () == "KMTrack" &&
	               doc.root ()->has_property_with_value ("format", "1"), "This is not a compatible KM track file.");
	auto& root = *doc.root ();
	samplecnt_t rate = 0;
	require_track (root.get_property ("sample-rate", rate) && rate > 0, "Invalid track sample rate.");
	if (rate != nominal_sample_rate ()) {
		throw std::runtime_error ("This track was copied at " + std::to_string (rate) + " Hz. Open a song at the same sample rate to preserve pitch and timing.");
	}

	auto& route = section (root, "Route");
	string const name = attr (route, "name");
	Restore restore (*this);
	prepare_route (*this, route, restore.warnings);
	restore.files.extract (*this, root, reader);
	shared_ptr<Track> result;
	bool const was_dirty = dirty ();
	try {
		restore.load (root, route);
		/* SharePlaylist attaches the newly created private playlists by ID,
		 * preserving the exact edits. Ardour takes care of naming, ordering,
		 * processor/control IDs and normal track-creation Undo/Redo. */
		auto added = new_route_from_template (1, insert_at, route, name, SharePlaylist);
		if (!added.empty ()) { result = std::dynamic_pointer_cast<Track> (added.front ()); }
		require_track (bool (result), "Could not create the imported track.");
		restore.files.committed = true;
	} catch (...) {
		/* Never clear the user's Undo history or save partial state. */
		{
			PBD::Unwinder<StateOfTheState> guard (_state_of_the_state, StateOfTheState (_state_of_the_state | InCleanup));
			for (auto const& entry : restore.playlists) { remove_playlist (entry.second); }
			for (auto const& entry : restore.sources) {
				RegionFactory::remove_regions_using_source (entry.second);
				remove_source (entry.second, false);
			}
		}
		if (!was_dirty) { unset_dirty (true); }
		throw;
	}

	for (auto const& entry : restore.playlists) {
		entry.second->reset_shares ();
		entry.second->set_orig_track_id (result->id ());
	}
	for (auto const& pair : restore.combined) {
		RegionFactory::add_compound_association (restore.extras.at (pair.second), pair.first);
	}
	if (warnings) {
		for (auto const& missing : result->unknown_processors ()) {
			restore.warnings.insert ("Unavailable processor: " + missing);
		}
		warnings->clear ();
		for (auto const& message : restore.warnings) { *warnings += message + "\n"; }
	}
	return result;
}
