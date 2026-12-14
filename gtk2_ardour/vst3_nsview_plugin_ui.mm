/*
 * Copyright (C) 2020 Robin Gareus <robin@gareus.org>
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

#ifdef WAF_BUILD
#include "gtk2ardour-config.h"
#endif

#include <ytkmm/ytkmm.h>
#include <ytk/ytk.h>
#include <ydk/gdkquartz.h>

#include "pbd/convert.h"
#include "pbd/error.h"
#include "pbd/unwind.h"

#include "ardour/plug_insert_base.h"
#include "ardour/vst3_plugin.h"

#include "gtkmm2ext/gui_thread.h"

#include "gui_thread.h"
#include "vst3_nsview_plugin_ui.h"

#include "pbd/i18n.h"

using namespace PBD;
using namespace ARDOUR;
using namespace Steinberg;

/* VST3 view sizes are logical Cocoa points, not Retina backing pixels.
 * Reject empty or unreasonable rectangles, including signed overflow. */
static bool
valid_editor_size (int64 width, int64 height)
{
	return width > 0 && height > 0 && width <= 16384 && height <= 16384;
}

static void
query_editor_size (IPlugView* view, int& width, int& height)
{
	ViewRect rect;
	if (view && view->getSize (&rect) == kResultOk) {
		const int64 w = static_cast<int64> (rect.right) - rect.left;
		const int64 h = static_cast<int64> (rect.bottom) - rect.top;
		if (valid_editor_size (w, h)) {
			width = static_cast<int> (w);
			height = static_cast<int> (h);
		}
	}
}

VST3PluginUI*
create_mac_vst3_gui (std::shared_ptr<PlugInsertBase> pib, Gtk::VBox** box)
{
	VST3NSViewPluginUI* v = new VST3NSViewPluginUI (pib, std::dynamic_pointer_cast<VST3Plugin> (pib->plugin()));
	*box = v;
	return v;
}


VST3NSViewPluginUI::VST3NSViewPluginUI (std::shared_ptr<PlugInsertBase> pib, std::shared_ptr<VST3Plugin> vst3)
	: VST3PluginUI (pib, vst3)
	, _ns_view (0)
	, _kilohearts_attach_attempted (false)
{
	pack_start (_gui_widget, true, true);

	_gui_widget.add_events (Gdk::VISIBILITY_NOTIFY_MASK | Gdk::EXPOSURE_MASK);
	_gui_widget.signal_realize().connect (mem_fun (*this, &VST3NSViewPluginUI::view_realized));
	_gui_widget.signal_visibility_notify_event ().connect (mem_fun (*this, &VST3NSViewPluginUI::view_visibility_notify));
	_gui_widget.signal_size_request ().connect (mem_fun (*this, &VST3NSViewPluginUI::view_size_request));
	_gui_widget.signal_size_allocate ().connect (mem_fun (*this, &VST3NSViewPluginUI::view_size_allocate));
	_gui_widget.signal_map ().connect (mem_fun (*this, &VST3NSViewPluginUI::view_map));
	_gui_widget.signal_unmap ().connect (mem_fun (*this, &VST3NSViewPluginUI::view_unmap));
	_gui_widget.signal_scroll_event ().connect (sigc::mem_fun (*this, &VST3NSViewPluginUI::forward_scroll_event), false);

	//vst->LoadPresetProgram.connect (_program_connection, invalidator (*this), std::bind (&VST3NSViewPluginUI::set_program, this), gui_context());

	if (kilohearts_native_editor ()) {
		/* HeartCore 2.4.6 can trap in NSView::setFrame when attached to
		 * an empty, windowless parent (KM crash 2026-12-14: width is NaN).
		 * Seed a valid frame before attach; use a temporary size only if
		 * the plug-in cannot report its dimensions before attachment. */
		_req_width = 480;
		_req_height = 320;
		query_editor_size (_vst3->view (), _req_width, _req_height);
		_ns_view = [[NSView alloc] initWithFrame:NSMakeRect (0, 0, _req_width, _req_height)];
		_gui_widget.show ();
		return;
	}

	_ns_view = [[NSView new] retain];

	IPlugView* view = _vst3->view ();

	if (!view) {
		printf ("FAILED TO get view.\n");
		return;
	}

	if (kResultOk != view->attached (reinterpret_cast<void*> (_ns_view), Steinberg::kPlatformTypeNSView)) {
		printf ("FAILED TO ATTACH..\n");
	}

	ViewRect rect;
	if (view->getSize (&rect) == kResultOk) {
		_req_width  = rect.right - rect.left;
		_req_height = rect.bottom - rect.top;
	}

	_gui_widget.show ();
}

VST3NSViewPluginUI::~VST3NSViewPluginUI ()
{
	if (kilohearts_native_editor ()) {
		/* A failed or deferred attachment must not call removed(). */
		_vst3->close_view (_view_realized);
	} else {
		assert (_view_realized);
		_vst3->close_view ();
	}
	[_ns_view removeFromSuperview];
	[_ns_view release];
}

void
VST3NSViewPluginUI::view_size_request (GtkRequisition* requisition)
{
	requisition->width  = _req_width + 8;
	requisition->height = _req_height + 6;
}

void
VST3NSViewPluginUI::view_size_allocate (Gtk::Allocation& allocation)
{
	if (!_view_realized) {
		return;
	}
	IPlugView* view = _vst3->view ();
	if (!view) {
		return;
	}

	gint xx = 0;
	gint yy = 0;
	const bool translated = gtk_widget_translate_coordinates(
			GTK_WIDGET(_gui_widget.gobj()),
			GTK_WIDGET(_gui_widget.get_parent()->gobj()),
			0, 0, &xx, &yy);

	if (kilohearts_native_editor ()) {
		/* GTK allocation may be tiny during initial layout. Do not pass
		 * that size or GTK offsets to the plugin. Move only the host view;
		 * the plugin is responsible for its own internal NSView. */
		if (translated && !_resize_in_progress && valid_editor_size (_req_width, _req_height)) {
			PBD::Unwinder<bool> uw (_resize_in_progress, true);
			const NSRect frame = NSMakeRect (xx, yy, _req_width, _req_height);
			if (!NSEqualRects ([_ns_view frame], frame)) {
				[_ns_view setFrame:frame];
			}
		}
		return;
	}

	PBD::Unwinder<bool> uw (_resize_in_progress, true);

	ViewRect rect;
	if (view->getSize (&rect) == kResultOk
	    && !(rect.right - rect.left == allocation.get_width () && rect.bottom - rect.top ==  allocation.get_height () && rect.left == xx && rect.top == yy))
	{
		rect.left   = xx;
		rect.top    = yy;
		rect.right  = rect.left + allocation.get_width ();
		rect.bottom = rect.top + allocation.get_height ();
#if 0
		if (view->checkSizeConstraint (&rect) != kResultTrue) {
			view->getSize (&rect);
		}
		allocation.set_width (rect.right - rect.left);
		allocation.set_height (rect.bottom - rect.top);
#endif
		bool can_resize = true;
#if 1 // quirks
		/* Reason reports canResize() == kResultTrue, but crashes in onSize()
		 * reported to reasonstudios.com on 2020-11-19 */
		if (_vst3->unique_id() == "D75F65D1581F203A8D793B3C01583323" /* Reason Rack Plugin */) can_resize = false;
		if (_vst3->unique_id() == "C64E2730B0614A6EAEFC432F9CF6151A" /* Reason Rack Plugin Effect */) can_resize = false;
#endif
		if (can_resize && view->canResize() == kResultTrue) {
			view->onSize (&rect);
		}
	}

	[_ns_view setFrame:NSMakeRect (xx, yy, allocation.get_width (), allocation.get_height ())];
	NSArray* subviews = [_ns_view subviews];
	for (unsigned long i = 0; i < [subviews count]; ++i) {
		NSView* subview = [subviews objectAtIndex:i];
		[subview setFrame:NSMakeRect (0, 0, allocation.get_width (), allocation.get_height ())];
		break; /* only resize first subview */
	}
}

void
VST3NSViewPluginUI::resize_callback (int width, int height)
{
	//printf ("VST3NSViewPluginUI::resize_callback %d x %d\n", width, height);
	if (kilohearts_native_editor ()) {
		if (_resize_in_progress || !valid_editor_size (width, height)) {
			return;
		}
		_req_width = width;
		_req_height = height;
		if (_ns_view && [_ns_view window]) {
			PBD::Unwinder<bool> uw (_resize_in_progress, true);
			const NSSize size = NSMakeSize (width, height);
			if (!NSEqualSizes ([_ns_view frame].size, size)) {
				[_ns_view setFrameSize:size];
			}
		}
		if (_view_realized) {
			_gui_widget.queue_resize ();
		}
		return;
	}
	IPlugView* view = _vst3->view ();
	if (!view || _resize_in_progress) {
		return;
	}
	if (view->canResize() == kResultTrue) {
		gint xx, yy;
		if (gtk_widget_translate_coordinates (
		    GTK_WIDGET(_gui_widget.gobj()),
		    GTK_WIDGET(get_toplevel()->gobj()),
		    0, 0, &xx, &yy))
		{
			get_window()->resize (width + xx, height + yy);
		}
	} else {
		_req_width  = width;
		_req_height = height;
		_gui_widget.queue_resize ();
	}
}

void
VST3NSViewPluginUI::view_realized ()
{
	if (_view_realized || _kilohearts_attach_attempted) {
		return;
	}
	NSWindow* win = get_nswindow ();
	if (!win) {
		printf ("NO WINDOW!\n");
		return;
	}

	[win setAutodisplay:1]; // turn off GTK stuff for this window

	if (!_gui_widget.get_window ()) {
		return;
	}
	NSView* nsview = gdk_quartz_window_get_nsview (_gui_widget.get_window()->gobj());
	if (!nsview) {
		return;
	}
	if (kilohearts_native_editor ()) {
		/* Attach only after the host has a native window and positive bounds. */
		if (![_ns_view window]) {
			[nsview addSubview:_ns_view];
		}
		if (![_ns_view window] || !valid_editor_size (_req_width, _req_height)) {
			return; /* map can retry when the native window is ready */
		}
		[_ns_view setFrameSize:NSMakeSize (_req_width, _req_height)];
		IPlugView* view = _vst3->view ();
		_kilohearts_attach_attempted = true;
		if (!view || view->attached (reinterpret_cast<void*> (_ns_view), Steinberg::kPlatformTypeNSView) != kResultOk) {
			error << _("Kilohearts VST3 editor could not attach; audio processing is unchanged.") << endmsg;
			[_ns_view removeFromSuperview];
			return;
		}
		query_editor_size (view, _req_width, _req_height);
		[_ns_view setFrameSize:NSMakeSize (_req_width, _req_height)];
	} else {
		[nsview addSubview:_ns_view];
	}
	_view_realized = true;
	_gui_widget.queue_resize ();
}

bool
VST3NSViewPluginUI::view_visibility_notify (GdkEventVisibility* ev)
{
	return false;
}

void
VST3NSViewPluginUI::view_map ()
{
	if (kilohearts_native_editor () && !_view_realized && !_kilohearts_attach_attempted) {
		view_realized ();
	}
	[_ns_view setHidden:0];
}

void
VST3NSViewPluginUI::view_unmap ()
{
	[_ns_view setHidden:1];
}


bool
VST3NSViewPluginUI::on_window_show (const std::string& /*title*/)
{
	gtk_widget_realize (GTK_WIDGET(_gui_widget.gobj()));
	show_all ();
	_gui_widget.queue_resize ();
	return true;
}

void
VST3NSViewPluginUI::on_window_hide ()
{
	hide_all ();
}

void
VST3NSViewPluginUI::forward_key_event (GdkEventKey* ev)
{
	/* despite the VST3 spec mandating onKeyUp/Down, many
	 * plugins (notably JUCE) reply on platform callbacks.
	 */
	NSEvent* nsevent = gdk_quartz_event_get_nsevent ((GdkEvent*)ev);
	if (!nsevent) {
		return;
	}
	if ([nsevent type] == NSKeyDown) {
		[[[_ns_view window] firstResponder] keyDown:nsevent];
	} else if ([nsevent type] == NSKeyUp) {
		[[[_ns_view window] firstResponder] keyUp:nsevent];
	} else if ([nsevent type] == NSFlagsChanged) {
		[[[_ns_view window] firstResponder] flagsChanged:nsevent];
	}
}

void
VST3NSViewPluginUI::grab_focus ()
{
	[_ns_view becomeFirstResponder];
}

NSWindow*
VST3NSViewPluginUI::get_nswindow ()
{
	Gtk::Container* toplevel = get_toplevel();
	if (!toplevel || !toplevel->is_toplevel() || !toplevel->get_window ()) {
		error << _("VST3NSViewPluginUI: no top level window!") << endmsg;
		return 0;
	}
	NSWindow* true_parent = gdk_quartz_window_get_nswindow (toplevel->get_window()->gobj());

	if (!true_parent) {
		error << _("VST3NSViewPluginUI: no top level window!") << endmsg;
		return 0;
	}

	return true_parent;
}
