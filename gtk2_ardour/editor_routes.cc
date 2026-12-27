/*
 * Copyright (C) 2022 Robin Gareus <robin@gareus.org>
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License along
 * with this program; if not, write to the Free Software Foundation, Inc.,
 * 51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
 */

#include "editor_routes.h"
#include "ui_config.h"
#include "ardour/session.h"
#include <ytkmm/cellrenderertext.h>
#include <ytkmm/entry.h>
#include <ytkmm/messagedialog.h>
#include <ytk/gtkdnd.h>
#include <ytk/gtktreeview.h>

#include "pbd/i18n.h"

EditorRoutes::EditorRoutes ()
{
	init ();
}

void
EditorRoutes::init ()
{
	setup_col (append_toggle (_columns.visible, _columns.noop_true, sigc::mem_fun (*this, &EditorRoutes::on_tv_visible_changed)), S_("Visible|V"), _("Track/Bus visible ?"));
	setup_col (append_toggle (_columns.trigger, _columns.is_track, sigc::mem_fun (*this, &EditorRoutes::on_tv_trigger_changed)),  S_("Cues|C"), _("Visible on Cues window ?"));
	setup_col (append_toggle (_columns.active, _columns.activatable, sigc::mem_fun (*this, &EditorRoutes::on_tv_active_changed)), S_("Active|A"),  _("Track/Bus active ?"));

	append_col_input_active ();
	append_col_rec_enable ();
	append_col_rec_safe ();
	append_col_mute ();
	append_col_solo ();

	setup_col (append_toggle (_columns.rta_enabled, _columns.active, sigc::mem_fun (*this, &EditorRoutes::on_tv_rta_enable_toggled)), S_("RTA|RA"),  _("Realtime Analyzer active?"));
	_display.signal_button_press_event ().connect (sigc::mem_fun (*this, &EditorRoutes::km_folder_button_press), false);
	_display.signal_drag_motion ().connect (sigc::mem_fun (*this, &EditorRoutes::km_folder_drag_motion), false);
	_display.signal_drag_drop ().connect (sigc::mem_fun (*this, &EditorRoutes::km_folder_drag_drop), false);
	Gtk::TreeViewColumn* name = _display.get_column (0);
	if (name && name->get_first_cell ()) {
		name->set_cell_data_func (*name->get_first_cell (), sigc::mem_fun (*this, &EditorRoutes::km_render_folder_name));
		Gtk::CellRendererText* text = dynamic_cast<Gtk::CellRendererText*> (name->get_first_cell ());
		if (text) {
			text->signal_editing_started ().connect (sigc::mem_fun (*this, &EditorRoutes::km_folder_name_edit_started));
		}
	}
}

bool
EditorRoutes::km_folder_button_press (GdkEventButton* ev)
{
	if (!_session || ev->button != 1 || ev->type != GDK_BUTTON_PRESS) { return false; }
	Gtk::TreeModel::Path path;
	Gtk::TreeViewColumn* column = nullptr;
	int x, y;
	if (!_display.get_path_at_pos (ev->x, ev->y, path, column, x, y) ||
	    column != _display.get_column (0) || x > 18 * UIConfiguration::instance ().get_ui_scale ()) { return false; }
	auto row = _display.get_model ()->get_iter (path);
	if (!row) { return false; }
	std::shared_ptr<ARDOUR::Stripable> strip = (*row)[_columns.stripable];
	auto folder = std::dynamic_pointer_cast<ARDOUR::Route> (strip);
	if (!folder || !folder->km_is_folder ()) { return false; }
	folder->km_set_folder_collapsed (!folder->km_folder_collapsed ());
	return true;
}

std::shared_ptr<ARDOUR::Route>
EditorRoutes::km_folder_drop_target (int x, int y, Gtk::TreeModel::Path& path)
{
	Gtk::TreeViewDropPosition position;
	if (!_session || _session->actively_recording () || !_display.get_dest_row_at_pos (x, y, path, position)) {
		return std::shared_ptr<ARDOUR::Route> ();
	}
	Gtk::TreeModel::iterator row = _display.get_model ()->get_iter (path);
	if (!row) {
		return std::shared_ptr<ARDOUR::Route> ();
	}
	std::shared_ptr<ARDOUR::Stripable> strip = (*row)[_columns.stripable];
	std::shared_ptr<ARDOUR::Route> route = std::dynamic_pointer_cast<ARDOUR::Route> (strip);
	return route && route->km_is_folder () ? route : std::shared_ptr<ARDOUR::Route> ();
}

bool
EditorRoutes::km_folder_drag_motion (Glib::RefPtr<Gdk::DragContext> const& context, int x, int y, guint time)
{
	if (gtk_drag_get_source_widget (context->gobj ()) != GTK_WIDGET (_display.gobj ())) {
		return false;
	}
	Gtk::TreeModel::Path path;
	if (!km_folder_drop_target (x, y, path)) {
		return false;
	}
	_display.set_drag_dest_row (path, Gtk::TREE_VIEW_DROP_INTO_OR_AFTER);
	context->drag_status (Gdk::ACTION_MOVE, time);
	return true;
}

bool
EditorRoutes::km_folder_drag_drop (Glib::RefPtr<Gdk::DragContext> const& context, int x, int y, guint time)
{
	if (gtk_drag_get_source_widget (context->gobj ()) != GTK_WIDGET (_display.gobj ())) {
		return false;
	}
	Gtk::TreeModel::Path path;
	std::shared_ptr<ARDOUR::Route> folder = km_folder_drop_target (x, y, path);
	if (!folder) {
		return false;
	}
	ARDOUR::RouteList members;
	for (auto const& selected : _display.get_selection ()->get_selected_rows ()) {
		Gtk::TreeModel::iterator row = _display.get_model ()->get_iter (selected);
		if (!row) {
			continue;
		}
		std::shared_ptr<ARDOUR::Stripable> strip = (*row)[_columns.stripable];
		std::shared_ptr<ARDOUR::Route> route = std::dynamic_pointer_cast<ARDOUR::Route> (strip);
		if (route && route != folder && !route->is_singleton () && !route->km_is_folder ()) {
			members.push_back (route);
		}
	}
	bool success = false;
	std::string failed;
	for (auto const& member : members) {
		if (member->km_set_folder_parent (folder)) {
			success = true;
		} else {
			failed += "\n" + member->name ();
		}
	}
	if (success) { folder->km_set_folder_collapsed (false); }
	context->drag_finish (success, false, time);
	gtk_tree_view_set_drag_dest_row (_display.gobj (), 0, GTK_TREE_VIEW_DROP_BEFORE);
	_display.queue_draw ();
	if (!failed.empty ()) {
		Gtk::MessageDialog (std::string (_("Could not move these tracks into the folder. Check channel counts and feedback routing:")) + failed, false, Gtk::MESSAGE_WARNING, Gtk::BUTTONS_OK).run ();
	}
	return true;
}

void
EditorRoutes::km_render_folder_name (Gtk::CellRenderer* renderer, Gtk::TreeModel::iterator const& row)
{
	Gtk::CellRendererText* text = dynamic_cast<Gtk::CellRendererText*> (renderer);
	if (!row || !text) {
		return;
	}
	std::shared_ptr<ARDOUR::Stripable> strip = (*row)[_columns.stripable];
	std::shared_ptr<ARDOUR::Route> route = std::dynamic_pointer_cast<ARDOUR::Route> (strip);
	if (!strip) {
		return;
	}
	std::string label = strip->name ();
	if (route && route->km_is_folder ()) {
		label = std::string (route->km_folder_collapsed () ? "▶ " : "▼ ") + _("Folder") + ": " + label;
	} else if (route && route->km_folder_parent ()) {
		label = "    " + label;
	}
	text->property_text () = label;
}

void
EditorRoutes::km_folder_name_edit_started (Gtk::CellEditable* editable, Glib::ustring const& path)
{
	Gtk::Entry* entry = dynamic_cast<Gtk::Entry*> (editable);
	Gtk::TreeModel::iterator row = _display.get_model ()->get_iter (path);
	if (entry && row) {
		std::shared_ptr<ARDOUR::Stripable> strip = (*row)[_columns.stripable];
		if (strip) {
			entry->set_text (strip->name ());
		}
	}
}
