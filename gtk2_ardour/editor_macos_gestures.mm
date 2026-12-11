/*
 * KM Ardour native timeline and piano-roll magnification.
 * Licensed under the GNU General Public License, version 2 or later.
 */

#ifdef WAF_BUILD
#include "gtk2ardour-config.h"
#endif

#include <algorithm>
#include <cmath>
#include <vector>

#include "pbd/unwind.h"
#include "temporal/scope.h"
#include "ardour/session.h"
#include "canvas/canvas.h"
#include "editor.h"
#include "editor_drag.h"
#include "pianoroll.h"
#include "ui_config.h"
#include <ydk/gdkquartz.h>

using namespace ARDOUR;

namespace {

struct CanvasMagnifyTarget {
	GdkQuartzMagnifyFunc callback;
	gpointer data;
};

typedef std::vector<CanvasMagnifyTarget> CanvasMagnifyTargets;
char const* const magnify_targets_key = "km-canvas-magnify-targets";

gboolean
dispatch_canvas_magnify (GdkWindow* window, gpointer event, gpointer)
{
	auto targets = static_cast<CanvasMagnifyTargets*> (g_object_get_data (G_OBJECT (window), magnify_targets_key));
	if (!targets) { return FALSE; }
	/* Embedded piano rolls and the timeline can share one native window.
	 * Each callback accepts only events over its own mapped canvas. Keep a
	 * snapshot because a callback is allowed to unregister itself. */
	CanvasMagnifyTargets const snapshot (*targets);
	for (auto i = snapshot.rbegin (); i != snapshot.rend (); ++i) {
		targets = static_cast<CanvasMagnifyTargets*> (g_object_get_data (G_OBJECT (window), magnify_targets_key));
		if (!targets) { break; }
		if (std::none_of (targets->begin (), targets->end (), [&] (CanvasMagnifyTarget const& target) {
			return target.callback == i->callback && target.data == i->data;
		})) { continue; }
		if (i->callback (window, event, i->data)) { return TRUE; }
	}
	return FALSE;
}

void
register_canvas_magnify (GdkWindow* window, GdkQuartzMagnifyFunc callback, gpointer data)
{
	auto targets = static_cast<CanvasMagnifyTargets*> (g_object_get_data (G_OBJECT (window), magnify_targets_key));
	if (!targets) {
		targets = new CanvasMagnifyTargets;
		g_object_set_data_full (G_OBJECT (window), magnify_targets_key, targets, [] (gpointer p) {
			delete static_cast<CanvasMagnifyTargets*> (p);
		});
		gdk_quartz_window_set_magnify_callback (window, &dispatch_canvas_magnify, nullptr);
	}
	targets->push_back ({ callback, data });
}

void
unregister_canvas_magnify (GdkWindow* window, gpointer data)
{
	auto targets = static_cast<CanvasMagnifyTargets*> (g_object_get_data (G_OBJECT (window), magnify_targets_key));
	if (!targets) { return; }
	targets->erase (std::remove_if (targets->begin (), targets->end (), [data] (CanvasMagnifyTarget const& target) {
		return target.data == data;
	}), targets->end ());
	if (targets->empty ()) {
		gdk_quartz_window_set_magnify_callback (window, nullptr, nullptr);
		g_object_set_data_full (G_OBJECT (window), magnify_targets_key, nullptr, nullptr);
	}
}

bool
canvas_event_position (GdkWindow* window, NSEvent* event, ArdourCanvas::GtkCanvas& canvas, double& x, double& y)
{
	Gtk::Widget* toplevel = canvas.get_toplevel ();
	if (!toplevel || !toplevel->get_window () || toplevel->get_window ()->gobj () != window) {
		return false;
	}
	NSView* view = gdk_quartz_window_get_nsview (window);
	if (!view || [view window] != [event window]) {
		return false;
	}
	NSPoint point = [view convertPoint:[event locationInWindow] fromView:nil];
	if (![view isFlipped]) {
		point.y = NSHeight ([view bounds]) - point.y;
	}
	int ix, iy;
	if (!toplevel->translate_coordinates (canvas, (int) std::floor (point.x), (int) std::floor (point.y), ix, iy)) {
		return false;
	}
	x = ix + point.x - std::floor (point.x);
	y = iy + point.y - std::floor (point.y);
	return canvas.visible_area ().contains (ArdourCanvas::Duple (x, y));
}

} // namespace

void
Editor::connect_canvas_magnify ()
{
	disconnect_canvas_magnify ();
	Gtk::Widget* top = _track_canvas->get_toplevel ();
	if (top && top->get_window ()) {
		_pinch_window = top->get_window ();
		register_canvas_magnify (_pinch_window->gobj (), &Editor::canvas_magnify, this);
	}
}

void
Editor::disconnect_canvas_magnify ()
{
	if (_pinch_window) {
		unregister_canvas_magnify (_pinch_window->gobj (), this);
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

	double canvas_x, canvas_y;
	if (!canvas_event_position (window, event, *editor._track_canvas, canvas_x, canvas_y)) {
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

void
Pianoroll::connect_canvas_magnify ()
{
	disconnect_canvas_magnify ();
	Gtk::Widget* top = _canvas.get_toplevel ();
	if (top && top->get_window ()) {
		_pinch_window = top->get_window ();
		register_canvas_magnify (_pinch_window->gobj (), &Pianoroll::canvas_magnify, this);
	}
}

void
Pianoroll::disconnect_canvas_magnify ()
{
	if (_pinch_window) {
		unregister_canvas_magnify (_pinch_window->gobj (), this);
		_pinch_window.reset ();
	}
	_pinch_active = false;
}

gboolean
Pianoroll::canvas_magnify (GdkWindow* window, gpointer native_event, gpointer data)
{
	NSEvent* event = static_cast<NSEvent*> (native_event);
	Pianoroll& roll = *static_cast<Pianoroll*> (data);
	if ([event type] != NSEventTypeMagnify || !roll._session ||
	    !UIConfiguration::instance().get_use_trackpad_pinch_zoom() ||
	    !gtk_widget_get_mapped (GTK_WIDGET (roll._canvas.gobj())) ||
	    !gtk_widget_is_sensitive (GTK_WIDGET (roll._canvas.gobj())) ||
	    roll._track_canvas_width <= 0 || roll._drags->active() || gtk_grab_get_current()) {
		roll._pinch_active = false;
		return FALSE;
	}

	double canvas_x, canvas_y;
	if (!canvas_event_position (window, event, roll._canvas, canvas_x, canvas_y) || canvas_x < roll._timeline_origin) {
		roll._pinch_active = false;
		return FALSE;
	}
	/* The keyboard and controller labels occupy fixed canvas space. The
	 * time under the pointer starts at the note grid's horizontal origin. */
	double const grid_x = canvas_x - roll._timeline_origin;
	EC_LOCAL_TEMPO_SCOPE_ARG (roll);
	NSEventPhase const phase = [event phase];
	if (!roll._pinch_active || (phase & NSEventPhaseBegan)) {
		roll._pinch_active = true;
		roll._pinch_samples_per_pixel = (roll.pending_visual_change.pending & VisualChange::ZoomLevel)
		        ? roll.pending_visual_change.samples_per_pixel : roll.samples_per_pixel;
		samplepos_t const left = (roll.pending_visual_change.pending & VisualChange::TimeOrigin)
		        ? roll.pending_visual_change.time_origin : roll._leftmost_sample;
		roll._pinch_anchor_x = grid_x;
		roll._pinch_anchor_sample = left + grid_x * roll._pinch_samples_per_pixel;

		auto const extent = roll.max_zoom_extent ();
		double const extent_limit = (extent.second.samples() - extent.first.samples()) / roll._track_canvas_width;
		double const absolute_limit = std::min (2592000.0, 3.0 * 24 * 60 * 60 * roll._session->sample_rate() / 4000.0);
		roll._pinch_maximum_samples_per_pixel = std::max (1.0, std::min (absolute_limit,
		        std::max (extent_limit, roll._pinch_samples_per_pixel)));
	}

	double const factor = 1.0 + [event magnification];
	if (std::isfinite (factor) && factor > 0.0 && factor != 1.0 && !(phase & NSEventPhaseCancelled)) {
		roll._pinch_samples_per_pixel = std::max (1.0,
		        std::min (roll._pinch_maximum_samples_per_pixel, roll._pinch_samples_per_pixel / factor));
		samplecnt_t const spp = std::max<samplecnt_t> (1, std::llround (roll._pinch_samples_per_pixel));
		samplecnt_t const current_spp = (roll.pending_visual_change.pending & VisualChange::ZoomLevel)
		        ? roll.pending_visual_change.samples_per_pixel : roll.samples_per_pixel;
		if (spp != current_spp) {
			double const page = roll._track_canvas_width * spp;
			double const left = std::max (0.0, std::min (double (max_samplepos) - page,
			        roll._pinch_anchor_sample - roll._pinch_anchor_x * spp));
			roll.reposition_and_zoom ((samplepos_t) std::llround (left), spp);
		}
	}
	if (phase & (NSEventPhaseEnded | NSEventPhaseCancelled)) {
		roll._pinch_active = false;
	}
	return TRUE;
}
