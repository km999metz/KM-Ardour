// SPDX-License-Identifier: GPL-2.0-or-later
#ifdef WAF_BUILD
#include "gtk2ardour-config.h"
#endif

#include <chrono>
#include <future>
#include <string>
#include <vector>
#include <glib.h>
#include <glibmm.h>
#include <ytkmm/dialog.h>
#include <ytkmm/filechooserdialog.h>
#include <ytkmm/filefilter.h>
#include <ytkmm/label.h>
#include <ytkmm/progressbar.h>
#include <ytkmm/stock.h>

#include "pbd/file_utils.h"
#include "pbd/replace_all.h"
#include "pbd/search_path.h"
#include "ardour/rc_configuration.h"
#include "gtkmm2ext/utils.h"
#include "ardour_message.h"
#include "km_cakewalk.h"
#include "pbd/i18n.h"

namespace {
using std::string;
using std::vector;

string
choose (Gtk::Window& parent, string const& title, string const& folder, string const& extension = "")
{
	bool const directory = extension.empty ();
	Gtk::FileChooserDialog dialog (parent, title, directory ? Gtk::FILE_CHOOSER_ACTION_SELECT_FOLDER : Gtk::FILE_CHOOSER_ACTION_OPEN);
	dialog.set_position (Gtk::WIN_POS_CENTER_ON_PARENT);
	dialog.add_button (Gtk::Stock::CANCEL, Gtk::RESPONSE_CANCEL);
	dialog.add_button (directory ? _("Choose Folder") : _("Open"), Gtk::RESPONSE_ACCEPT);
	dialog.set_default_response (Gtk::RESPONSE_ACCEPT);
	Gtkmm2ext::add_volume_shortcuts (dialog);
	if (Glib::file_test (folder, Glib::FILE_TEST_IS_DIR)) {
		dialog.set_current_folder (folder);
	}
	Gtk::FileFilter filter;
	if (!directory) {
		filter.set_name (extension == "cnp" ? _("Cakewalk Next projects (.cnp)") : _("Cakewalk Next exports (.cxf)"));
		// GTK patterns use '*' and '?' only. Include mixed-case extensions.
		for (unsigned int n = 0; n < 8; ++n) {
			string pattern = "*." + extension;
			for (unsigned int i = 0; i < 3; ++i) {
				if (n & (1u << i)) {
					pattern[2 + i] = g_ascii_toupper (pattern[2 + i]);
				}
			}
			filter.add_pattern (pattern);
		}
		dialog.add_filter (filter);
	}
	if (dialog.run () != Gtk::RESPONSE_ACCEPT) {
		return "";
	}
	return dialog.get_filename ();
}

// Pass user paths as individual argv entries, never through a command string.
// The interpreter runs in isolated mode, without loading user site packages
// or creating a bytecode cache in the signed application.
bool
invoke (vector<string> args, string& output)
{
	vector<gchar*> argv;
	for (auto& arg : args) {
		argv.push_back (&arg[0]);
	}
	argv.push_back (nullptr);
	gchar* out = nullptr;
	gchar* err = nullptr;
	GError* error = nullptr;
	gint status = -1;
	bool const ran = g_spawn_sync (nullptr, argv.data (), nullptr, G_SPAWN_DEFAULT, nullptr, nullptr, &out, &err, &status, &error);
	if (ran && out && *out && g_utf8_validate (out, -1, nullptr)) {
		output = out;
	} else {
		output = "ERROR\n";
		output += error ? error->message : _("The Cakewalk importer could not start. Check your Python installation and available disk space.");
	}
	g_clear_error (&error);
	g_free (out);
	g_free (err);
	return ran && status == 0;
}

string
run_converter (vector<string> args)
{
	string reply;
	vector<string> candidates;
#ifdef __APPLE__
	candidates = {"/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
	              "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3"};
#else
	candidates.push_back (Glib::find_program_in_path ("python3"));
#endif
	for (auto const& python : candidates) {
		if (python.empty () || !Glib::file_test (python, Glib::FILE_TEST_IS_EXECUTABLE)) {
			continue;
		}
		if (!invoke ({python, "-I", "-B", "-S", "-c", "import sys; sys.exit(sys.version_info < (3,9))"}, reply)) {
			continue;
		}
		args.insert (args.begin (), {python, "-I", "-B", "-S", "-X", "utf8"});
		bool const success = invoke (args, reply);
		if (!success && reply.compare (0, 3, "OK\n") == 0) {
			return "ERROR\n" + string (_("The importer exited unexpectedly."));
		}
		return reply;
	}
	return "ERROR\n" + string (_("Install Python 3.9 or later from python.org to import Cakewalk sessions. No additional Python packages are needed."));
}

string
with_progress (Gtk::Window& parent, vector<string> const& args)
{
	Gtk::Dialog progress (_("Import Cakewalk Next Session"), parent, true);
	progress.set_position (Gtk::WIN_POS_CENTER_ON_PARENT);
	progress.set_deletable (false);
	progress.set_resizable (false);
	progress.get_vbox ()->set_border_width (18);
	progress.get_vbox ()->set_spacing (12);
	Gtk::Label label (_("Reading the Cakewalk project and copying audio…"));
	Gtk::ProgressBar bar;
	progress.get_vbox ()->pack_start (label);
	progress.get_vbox ()->pack_start (bar);
	progress.get_vbox ()->show_all ();
	auto task = std::async (std::launch::async, run_converter, args);
	bool done = false;
	sigc::connection poll = Glib::signal_timeout ().connect ([&] () -> bool {
		if (task.wait_for (std::chrono::milliseconds (0)) != std::future_status::ready) {
			bar.pulse ();
			return true;
		}
		done = true;
		progress.response (Gtk::RESPONSE_OK);
		return false;
	}, 80);
	// Never abandon a running copy if the window manager sends Escape.
	while (!done) {
		progress.run ();
	}
	poll.disconnect ();
	progress.hide ();
	return task.get ();
}

void
show_error (Gtk::Window& parent, string const& message)
{
	ArdourMessageDialog dialog (parent, _("Could not import the Cakewalk session"), false, Gtk::MESSAGE_ERROR);
	dialog.set_secondary_text (message);
	dialog.run ();
}
} // namespace

std::string
KM::import_cakewalk (Gtk::Window& parent)
{
	try {
		// Only search application data directories, not session or preference folders.
		PBD::Searchpath resources (Glib::getenv ("ARDOUR_DATA_PATH"));
		resources.add_subdirectory_to_paths ("km-cakewalk");
		string script;
		if (!PBD::find_file (resources, "import_session.py", script)) {
			show_error (parent, _("The Cakewalk import files are missing from this installation."));
			return "";
		}
		string const preferred = poor_mans_glob (ARDOUR::Config->get_default_session_parent_dir ());
		string const source = choose (parent, _("Select the CXF export from Cakewalk Next"), preferred, "cxf");
		if (source.empty ()) {
			return "";
		}
		string const destination = choose (parent, _("Choose where to create the new KM Ardour session"), preferred);
		if (destination.empty ()) {
			return "";
		}
		string cnp;
		string media;
		bool omit_fades = false;
		for (;;) {
			vector<string> args {script, source, destination};
			if (omit_fades) {
				args.emplace_back ("--no-fades");
			} else if (!cnp.empty ()) {
				args.insert (args.end (), {"--cnp", cnp});
			}
			if (!media.empty ()) {
				args.insert (args.end (), {"--audio", media});
			}
			string const reply = with_progress (parent, args);
			size_t const split = reply.find ('\n');
			string const type = reply.substr (0, split);
			string const message = split == string::npos ? "" : reply.substr (split + 1);
			if (type == "CNP") {
				ArdourMessageDialog dialog (parent, _("Locate the matching Cakewalk Next project?"), false, Gtk::MESSAGE_QUESTION, Gtk::BUTTONS_NONE);
				dialog.set_secondary_text (message);
				dialog.add_button (Gtk::Stock::CANCEL, Gtk::RESPONSE_CANCEL);
				dialog.add_button (_("Import Without Fades"), Gtk::RESPONSE_REJECT);
				dialog.add_button (_("Locate CNP…"), Gtk::RESPONSE_ACCEPT);
				dialog.set_default_response (Gtk::RESPONSE_ACCEPT);
				int const response = dialog.run ();
				dialog.hide ();
				if (response == Gtk::RESPONSE_REJECT) {
					omit_fades = true;
				} else if (response == Gtk::RESPONSE_ACCEPT) {
					cnp = choose (parent, _("Select the matching Cakewalk Next project"), Glib::path_get_dirname (source), "cnp");
					if (cnp.empty ()) {
						return "";
					}
				} else {
					return "";
				}
			} else if (type == "MEDIA") {
				ArdourMessageDialog dialog (parent, _("Locate the missing audio files"), false, Gtk::MESSAGE_QUESTION, Gtk::BUTTONS_NONE);
				dialog.set_secondary_text (message);
				dialog.add_button (Gtk::Stock::CANCEL, Gtk::RESPONSE_CANCEL);
				dialog.add_button (_("Locate Audio Folder…"), Gtk::RESPONSE_ACCEPT);
				if (dialog.run () != Gtk::RESPONSE_ACCEPT) {
					return "";
				}
				dialog.hide ();
				media = choose (parent, _("Select the folder containing the missing audio"), Glib::path_get_dirname (source));
				if (media.empty ()) {
					return "";
				}
			} else if (type == "OK") {
				size_t const line = message.find ('\n');
				string const path = message.substr (0, line);
				if (line == string::npos || !Glib::path_is_absolute (path) || !g_str_has_suffix (path.c_str (), ".ardour") || !Glib::file_test (path, Glib::FILE_TEST_IS_REGULAR)) {
					show_error (parent, _("The importer did not return a valid session file."));
					return "";
				}
				ArdourMessageDialog dialog (parent, _("Cakewalk session imported"), false, Gtk::MESSAGE_INFO, Gtk::BUTTONS_NONE);
				dialog.set_secondary_text (message.substr (line + 1) + "\n\n" + path);
				dialog.add_button (_("Done"), Gtk::RESPONSE_CLOSE);
				dialog.add_button (_("Open Session"), Gtk::RESPONSE_ACCEPT);
				dialog.set_default_response (Gtk::RESPONSE_ACCEPT);
				return dialog.run () == Gtk::RESPONSE_ACCEPT ? path : "";
			} else {
				show_error (parent, type == "ERROR" ? message : _("The importer returned an unreadable result."));
				return "";
			}
		}
	} catch (Glib::Error const& e) {
		show_error (parent, e.what ());
	} catch (std::exception const& e) {
		show_error (parent, e.what ());
	}
	return "";
}
