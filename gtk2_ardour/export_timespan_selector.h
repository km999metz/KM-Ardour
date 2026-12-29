/*
 * Copyright (C) 2008-2011 Sakari Bergen <sakari.bergen@beatwaves.net>
 * Copyright (C) 2008-2017 Paul Davis <paul@linuxaudiosystems.com>
 * Copyright (C) 2009-2012 David Robillard <d@drobilla.net>
 * Copyright (C) 2010-2011 Carl Hetherington <carl@carlh.net>
 * Copyright (C) 2013-2014 Colin Fletcher <colin.m.fletcher@googlemail.com>
 * Copyright (C) 2016-2017 Robin Gareus <robin@gareus.org>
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

#pragma once

#include <memory>
#include <string>

#include <ytkmm/box.h>
#include <ytkmm/checkbutton.h>
#include <ytkmm/combobox.h>
#include <ytkmm/label.h>
#include <ytkmm/liststore.h>

#include "ardour/export_profile_manager.h"
#include "ardour/session_handle.h"

/** One time span shared by every output on the File format page. */
class ExportTimespanSelector : public Gtk::HBox, public ARDOUR::SessionHandlePtr
{
public:
	ExportTimespanSelector (ARDOUR::Session*, std::shared_ptr<ARDOUR::ExportProfileManager>,
	                        std::string const& fixed_range = std::string ());

	void sync_with_manager ();
	void allow_realtime_export (bool);
	sigc::signal<void> CriticalSelectionChanged;

private:
	std::string range_id (ARDOUR::Location const*) const;
	std::string timecode_str (ARDOUR::samplecnt_t) const;
	void        selection_changed ();
	void        toggle_realtime ();

	std::shared_ptr<ARDOUR::ExportProfileManager> manager;
	ARDOUR::ExportProfileManager::TimespanStatePtr state;
	const std::string fixed_id;
	std::string       selected_id;
	bool              realtime_available;
	bool              syncing;

	struct RangeCols : public Gtk::TreeModelColumnRecord {
		Gtk::TreeModelColumn<ARDOUR::Location*> location;
		Gtk::TreeModelColumn<std::string>       label;

		RangeCols ()
		{
			add (location);
			add (label);
		}
	} range_cols;

	Glib::RefPtr<Gtk::ListStore> range_list;
	Gtk::Label                   span_label;
	Gtk::ComboBox                range_combo;
	Gtk::Label                   span_times;
	Gtk::CheckButton             realtime_checkbutton;
};
