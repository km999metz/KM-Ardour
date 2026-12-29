/*
 * Copyright (C) 2008-2013 Sakari Bergen <sakari.bergen@beatwaves.net>
 * Copyright (C) 2008-2017 Paul Davis <paul@linuxaudiosystems.com>
 * Copyright (C) 2009-2011 Carl Hetherington <carl@carlh.net>
 * Copyright (C) 2009-2012 David Robillard <d@drobilla.net>
 * Copyright (C) 2013-2014 Colin Fletcher <colin.m.fletcher@googlemail.com>
 * Copyright (C) 2015-2016 Tim Mayberry <mojofunk@gmail.com>
 * Copyright (C) 2015-2019 Robin Gareus <robin@gareus.org>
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

#include <algorithm>
#include <iomanip>
#include <set>
#include <sstream>
#include <vector>

#include <ytkmm/cellrenderertext.h>

#include "ardour/export_handler.h"
#include "ardour/export_timespan.h"
#include "ardour/session.h"
#include "ardour/timecode.h"

#include "export_timespan_selector.h"

#include "pbd/i18n.h"

using namespace ARDOUR;

ExportTimespanSelector::ExportTimespanSelector (Session* session, std::shared_ptr<ExportProfileManager> profile, std::string const& fixed_range)
	: manager (profile)
	, fixed_id (fixed_range)
	, realtime_available (false)
	, syncing (false)
	, span_label (_("Time Span"), Gtk::ALIGN_START)
	, realtime_checkbutton (_("Realtime Export"))
{
	set_session (session);

	range_list = Gtk::ListStore::create (range_cols);
	range_combo.set_model (range_list);
	Gtk::CellRendererText* text = Gtk::manage (new Gtk::CellRendererText ());
	text->property_ellipsize () = Pango::ELLIPSIZE_END;
	range_combo.pack_start (*text);
	range_combo.add_attribute (text->property_text (), range_cols.label);
	range_combo.set_size_request (140, -1);
	range_combo.signal_changed ().connect (sigc::mem_fun (*this, &ExportTimespanSelector::selection_changed));

	realtime_checkbutton.set_sensitive (false);
	realtime_checkbutton.signal_toggled ().connect (sigc::mem_fun (*this, &ExportTimespanSelector::toggle_realtime));

	pack_start (span_label, false, false);
	pack_start (range_combo, true, true, 6);
	pack_start (span_times, false, false, 6);
	pack_end (realtime_checkbutton, false, false);
}

std::string
ExportTimespanSelector::range_id (Location const* loc) const
{
	return loc == state->selection_range.get () ? "selection" : loc->id ().to_s ();
}

void
ExportTimespanSelector::sync_with_manager ()
{
	// A preset may replace the profile and all its range objects. Preserve
	// the choice made in this dialog by ID, never by name or row number.
	syncing = true;
	range_list->clear ();
	state = manager->get_timespans ().front ();

	std::set<std::string> seen;
	std::vector<Location*> choices;
	auto add_choice = [&] (Location* loc) {
		if (!loc || loc->end_sample () <= loc->start_sample ()) {
			return;
		}
		std::string const id = range_id (loc);
		if ((!fixed_id.empty () && fixed_id != id) || !seen.insert (id).second) {
			return;
		}
		choices.push_back (loc);
	};
	for (auto* loc : *state->ranges) {
		add_choice (loc);
	}
	// A missing preset format may interrupt profile loading before the
	// manager has included the editor selection in its shared range list.
	add_choice (state->selection_range.get ());

	// Session first, named ranges in timeline order, Loop last.
	std::stable_sort (choices.begin (), choices.end (), [] (Location const* a, Location const* b) {
		if (a->is_session_range () != b->is_session_range ()) {
			return a->is_session_range ();
		}
		if (a->is_auto_loop () != b->is_auto_loop ()) {
			return b->is_auto_loop ();
		}
		return a->start_sample () < b->start_sample ();
	});

	int active = -1;
	int index = 0;
	for (auto* loc : choices) {
		std::string const label = loc->is_session_range () ? _("Session") : (loc->is_auto_loop () ? _("Loop") : loc->name ());
		auto row = range_list->append ();
		row->set_value (range_cols.location, loc);
		row->set_value (range_cols.label, label);
		if (!fixed_id.empty () || range_id (loc) == selected_id || (active < 0 && loc->is_session_range ())) {
			active = index;
		}
		++index;
	}
	range_combo.set_active (active);
	range_combo.set_sensitive (fixed_id.empty () && !choices.empty ());
	syncing = false;
	selection_changed ();
}

void
ExportTimespanSelector::selection_changed ()
{
	if (syncing || !state) {
		return;
	}

	// Clear any multiple selections from older profiles, including the
	// secondary states used by warnings and the export report.
	for (auto const& ts : manager->get_timespans ()) {
		ts->timespans->clear ();
	}
	selected_id.clear ();
	span_times.set_text ("");
	auto row = range_combo.get_active ();
	if (row) {
		Location const* loc = row->get_value (range_cols.location);
		selected_id = range_id (loc);
		ExportTimespanPtr span = _session->get_export_handler ()->add_timespan ();
		span->set_range (loc->start_sample (), loc->end_sample ());
		span->set_name (loc->name ());
		span->set_range_id (selected_id);
		span->set_realtime (realtime_available && _session->config.get_realtime_export ());
		state->timespans->push_back (span);
		span_times.set_text (timecode_str (loc->start_sample ()) + " – " + timecode_str (loc->end_sample ()));
	}
	CriticalSelectionChanged ();
}

void
ExportTimespanSelector::allow_realtime_export (bool allowed)
{
	realtime_available = allowed;
	bool const realtime = allowed && _session->config.get_realtime_export ();
	syncing = true;
	realtime_checkbutton.set_sensitive (allowed);
	realtime_checkbutton.set_active (realtime);
	syncing = false;
	if (state && !state->timespans->empty ()) {
		state->timespans->front ()->set_realtime (realtime);
	}
}

void
ExportTimespanSelector::toggle_realtime ()
{
	if (syncing || !realtime_available) {
		return;
	}
	_session->config.set_realtime_export (realtime_checkbutton.get_active ());
	allow_realtime_export (realtime_available);
	CriticalSelectionChanged ();
}

std::string
ExportTimespanSelector::timecode_str (samplecnt_t samples) const
{
	if (!_session) {
		return "Error!";
	}

	std::ostringstream oss;
	Timecode::Time time;

	_session->timecode_time (samples, time);

	oss << std::setfill('0') << std::right <<
	  std::setw(2) <<
	  time.hours << ":" <<
	  std::setw(2) <<
	  time.minutes << ":" <<
	  std::setw(2) <<
	  time.seconds << ":" <<
	  std::setw(2) <<
	  time.frames;

	return oss.str();
}
