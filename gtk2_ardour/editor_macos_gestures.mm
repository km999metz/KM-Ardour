/*
 * KM Ardour native timeline magnification.
 * Licensed under the GNU General Public License, version 2 or later.
 */

#ifdef WAF_BUILD
#include "gtk2ardour-config.h"
#endif

#include <algorithm>
#include <cmath>

#include "pbd/unwind.h"
#include "temporal/scope.h"
#include "ardour/session.h"
#include "canvas/canvas.h"
#include "editor.h"
#include "editor_drag.h"
#include "ui_config.h"
#include <ydk/gdkquartz.h>

using namespace ARDOUR;

void
Editor::connect_canvas_magnify ()
{
	disconnect_canvas_magnify ();
	Gtk::Widget* top = _track_canvas->get_toplevel ();
	if (top && top->get_window ()) {
		_pinch_window = top->get_window ();
		gdk_quartz_window_set_magnify_callback (_pinch_window->gobj (), &Editor::canvas_magnify, this);
	}
}

void
Editor::disconnect_canvas_magnify ()
{
	if (_pinch_window) {
		gdk_quartz_window_set_magnify_callback (_pinch_window->gobj (), nullptr, nullptr);
		_pinch_window.reset ();
	}
	_pinch_active = false;
}

gboolean
Editor::canvas_magnify (GdkWindow* window, gpointer native_event, gpointer data)
{
	NSEvent* event = static_cast<NSEvent*> (native_event);
	Editor& editor = *static_cast<Editor*> (data);
	if ([event type] != NSEventTypeMagnify || !editor._session ||
	    !UIConfiguration::instance().get_use_trackpad_pinch_zoom() ||
	    !gtk_widget_get_mapped (GTK_WIDGET (editor._track_canvas->gobj())) ||
	    !gtk_widget_is_sensitive (GTK_WIDGET (editor._track_canvas->gobj())) ||
	    editor._drags->active() || gtk_grab_get_current()) {
		editor._pinch_active = false;
		return FALSE;
	}

	Gtk::Widget* toplevel = editor._track_canvas->get_toplevel();
	if (!toplevel || !toplevel->get_window() || toplevel->get_window()->gobj() != window) {
		return FALSE;
	}
	NSView* view = gdk_quartz_window_get_nsview (window);
	if (!view || [view window] != [event window]) {
		return FALSE;
	}
	NSPoint point = [view convertPoint:[event locationInWindow] fromView:nil];
	if (![view isFlipped]) {
		point.y = NSHeight ([view bounds]) - point.y;
	}
	int x, y;
	if (!toplevel->translate_coordinates (*editor._track_canvas, (int) std::floor (point.x), (int) std::floor (point.y), x, y)) {
		return FALSE;
	}
	double const canvas_x = x + point.x - std::floor (point.x);
	double const canvas_y = y + point.y - std::floor (point.y);
	if (!editor._track_canvas->visible_area().contains (ArdourCanvas::Duple (canvas_x, canvas_y))) {
		editor._pinch_active = false;
		return FALSE;
	}

	EC_LOCAL_TEMPO_SCOPE_ARG (editor);
	NSEventPhase const phase = [event phase];
	if (!editor._pinch_active || (phase & NSEventPhaseBegan)) {
		editor._pinch_active = true;
		editor._pinch_saved_visual = false;
		editor._pinch_samples_per_pixel = (editor.pending_visual_change.pending & VisualChange::ZoomLevel)
		        ? editor.pending_visual_change.samples_per_pixel : editor.samples_per_pixel;
		samplepos_t const left = (editor.pending_visual_change.pending & VisualChange::TimeOrigin)
		        ? editor.pending_visual_change.time_origin : editor._leftmost_sample;
		editor._pinch_anchor_x = canvas_x;
		editor._pinch_anchor_sample = left + canvas_x * editor._pinch_samples_per_pixel;

		/* Inspect session extent once per gesture. A previously wider zoom
		 * remains available; rounding and bounds are shared with normal zoom. */
		auto const extent = editor.max_zoom_extent();
		double const extent_limit = (extent.second.samples() - extent.first.samples()) /
		        std::max (1.0, editor._track_canvas_width);
		double const absolute_limit = std::min (2592000.0, 3.0 * 24 * 60 * 60 * editor._session->sample_rate() / 4000.0);
		editor._pinch_maximum_samples_per_pixel = std::max (1.0, std::min (absolute_limit,
		        std::max (extent_limit, editor._pinch_samples_per_pixel)));
	}

	double const factor = 1.0 + [event magnification];
	if (std::isfinite (factor) && factor > 0.0 && factor != 1.0 && !(phase & NSEventPhaseCancelled)) {
		editor._pinch_samples_per_pixel = std::max (1.0,
		        std::min (editor._pinch_maximum_samples_per_pixel, editor._pinch_samples_per_pixel / factor));
		samplecnt_t const spp = std::max<samplecnt_t> (1, std::llround (editor._pinch_samples_per_pixel));
		samplecnt_t const current_spp = (editor.pending_visual_change.pending & VisualChange::ZoomLevel)
		        ? editor.pending_visual_change.samples_per_pixel : editor.samples_per_pixel;
		if (spp != current_spp) {
			double const page = editor._track_canvas_width * spp;
			double const left = std::max (0.0, std::min (double (max_samplepos) - page,
			        editor._pinch_anchor_sample - editor._pinch_anchor_x * spp));
			PBD::Unwinder<bool> save (editor.no_save_visual, editor.no_save_visual || editor._pinch_saved_visual);
			editor.reposition_and_zoom ((samplepos_t) std::llround (left), spp);
			editor._pinch_saved_visual = true;
		}
	}
	if (phase & (NSEventPhaseEnded | NSEventPhaseCancelled)) {
		editor._pinch_active = false;
	}
	return TRUE;
}
