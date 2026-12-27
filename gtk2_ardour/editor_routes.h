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

#ifndef _ardour_gtk_editor_routes_h_
#define _ardour_gtk_editor_routes_h_

#include "route_list_base.h"

class EditorRoutes : public RouteListBase
{
public:
	EditorRoutes ();

private:
	void init ();
	bool km_folder_button_press (GdkEventButton*);
	bool km_folder_drag_motion (Glib::RefPtr<Gdk::DragContext> const&, int, int, guint);
	bool km_folder_drag_drop (Glib::RefPtr<Gdk::DragContext> const&, int, int, guint);
	std::shared_ptr<ARDOUR::Route> km_folder_drop_target (int, int, Gtk::TreeModel::Path&);
	void km_render_folder_name (Gtk::CellRenderer*, Gtk::TreeModel::iterator const&);
	void km_folder_name_edit_started (Gtk::CellEditable*, Glib::ustring const&);
};

#endif /* _ardour_gtk_editor_routes_h_ */
