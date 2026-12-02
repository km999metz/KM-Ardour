/*
 * KM Ardour native trackpad magnification.
 *
 * This program is free software; you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation; either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU General Public License for more details.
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

GdkFilterReturn
Editor::canvas_magnify_filter (GdkXEvent* native_event, GdkEvent* translated_event, gpointer data)
{
	NSEvent* event = static_cast<NSEvent*> (native_event);
	if ([event type] != NSEventTypeMagnify) {
		return GDK_FILTER_CONTINUE;
	}

	Editor& editor = *static_cast<Editor*> (data);
	if (!editor._session || !UIConfiguration::instance().get_use_trackpad_pinch_zoom() ||
	    !gtk_widget_get_mapped (GTK_WIDGET (editor._track_canvas->gobj())) ||
	    !gtk_widget_is_sensitive (GTK_WIDGET (editor._track_canvas->gobj())) ||
	    editor._drags->active() || gtk_grab_get_current()) {
		editor._pinch_active = false;
		return GDK_FILTER_CONTINUE;
	}

	/* The canvas is a client-side YTK window. Convert via its native
	 * top-level view and then through GTK's widget coordinates. Both use
	 * logical points, so this also works on Retina displays and when the
	 * editor is detached from the main application window. */
	Gtk::Widget* toplevel = editor._track_canvas->get_toplevel();
	if (!toplevel || !toplevel->get_window()) {
		return GDK_FILTER_CONTINUE;
	}
	NSView* view = gdk_quartz_window_get_nsview (toplevel->get_window()->gobj());
	if (!view || [view window] != [event window]) {
		return GDK_FILTER_CONTINUE;
	}

	NSPoint point = [view convertPoint:[event locationInWindow] fromView:nil];
	if (![view isFlipped]) {
		point.y = NSHeight ([view bounds]) - point.y;
	}
	int x, y;
	if (!toplevel->translate_coordinates (*editor._track_canvas, (int) std::floor (point.x), (int) std::floor (point.y), x, y)) {
		return GDK_FILTER_CONTINUE;
	}
	double const canvas_x = x + point.x - std::floor (point.x);
	double const canvas_y = y + point.y - std::floor (point.y);
	if (!editor._track_canvas->visible_area().contains (ArdourCanvas::Duple (canvas_x, canvas_y))) {
		editor._pinch_active = false;
		return GDK_FILTER_CONTINUE;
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

		/* Inspect the session extent once per gesture, not for every trackpad
		 * event. Do not jump inward if an older session opens at a wider zoom. */
		auto const extent = editor.max_zoom_extent();
		double const extent_limit = (extent.second.samples() - extent.first.samples()) /
		        std::max (1.0, editor._track_canvas_width);
		double const absolute_limit = std::min (2592000.0, 3.0 * 24 * 60 * 60 * editor._session->sample_rate() / 4000.0);
		editor._pinch_maximum_samples_per_pixel = std::max (1.0, std::min (absolute_limit,
		        std::max (extent_limit, editor._pinch_samples_per_pixel)));
	}

	/* AppKit supplies a delta since the previous event; 1 + delta is the
	 * magnification factor. Keep a floating-point accumulator so small
	 * gestures are not lost when samples-per-pixel rounds to an integer. */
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
			/* One visual Undo entry per gesture, rather than per native event. */
			PBD::Unwinder<bool> save (editor.no_save_visual, editor.no_save_visual || editor._pinch_saved_visual);
			editor.reposition_and_zoom ((samplepos_t) std::llround (left), spp);
			editor._pinch_saved_visual = true;
		}
	}

	if (phase & (NSEventPhaseEnded | NSEventPhaseCancelled)) {
		editor._pinch_active = false;
	}

	/* Consume only magnification over this canvas. GDK_FILTER_REMOVE in the
	 * Quartz backend forwards the original event to AppKit; translating to
	 * an ignored GDK_NOTHING event avoids a second responder-chain delivery. */
	translated_event->any.type = GDK_NOTHING;
	translated_event->any.window = editor._track_canvas->get_window()->gobj();
	return GDK_FILTER_TRANSLATE;
}
