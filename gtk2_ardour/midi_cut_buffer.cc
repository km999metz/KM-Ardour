/*
 * Copyright (C) 2009-2017 Paul Davis <paul@linuxaudiosystems.com>
 * Copyright (C) 2011-2015 David Robillard <d@drobilla.net>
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
#include <limits>

#include "ardour/automation_control.h"
#include "ardour/midi_automation_list_binder.h"
#include "ardour/midi_model.h"
#include "ardour/midi_source.h"
#include "pbd/history_owner.h"
#include "midi_cut_buffer.h"

using namespace ARDOUR;

MidiCutBuffer::MidiCutBuffer (Session* s)
	: AutomatableSequence<Temporal::Beats> (*s, Temporal::TimeDomainProvider (Temporal::BeatTime))
{

}

MidiCutBuffer::~MidiCutBuffer ()
{
}

void
MidiCutBuffer::set_origin (MidiCutBuffer::TimeType when)
{
	_origin = when;
}

void
MidiCutBuffer::set (const Evoral::Sequence<MidiCutBuffer::TimeType>::Notes& notes)
{
	_spans.clear ();
	set_notes (notes);
}

namespace {

/* Preserve real CC messages. Avoid synthesizing bank changes, parameter
 * selection/data entry and channel-mode commands at the phrase boundaries. */
bool
can_chase (Evoral::Parameter const& p)
{
	if (p.type () != MidiCCAutomation) {
		return true;
	}
	const uint32_t cc = p.id ();
	return cc != 0 && cc != 32 && cc != 6 && cc != 38 &&
	       (cc < 96 || cc > 101) && cc < 120;
}

} // namespace

void
MidiCutBuffer::capture_controllers (MidiModel& model, std::map<uint8_t, uint8_t> const* pitch_map)
{
	using namespace Temporal;
	_spans.clear ();

	/* Channel messages apply to the phrase on that channel. Poly pressure
	 * applies only to the selected key. Store a snapshot, never source pointers. */
	PBD::Mutex::Lock controls_lock (model.control_lock ());
	for (auto const& entry : model.controls ()) {
		auto const& p = entry.first;
		switch (p.type ()) {
		case MidiCCAutomation:
		case MidiPitchBenderAutomation:
		case MidiChannelPressureAutomation:
		case MidiNotePressureAutomation:
			break;
		default:
			continue;
		}

		auto al = std::dynamic_pointer_cast<AutomationList> (entry.second->list ());
		if (!al || al->automation_state () != Play) {
			continue;
		}
		Beats first = std::numeric_limits<Beats>::max ();
		Beats end;
		for (auto const& note : notes ()) {
			if (note->channel () != p.channel () || (p.type () == MidiNotePressureAutomation && note->note () != p.id ())) {
				continue;
			}
			first = std::min (first, note->time ());
			end = std::max (end, note->end_time ());
		}
		if (first >= end) {
			continue;
		}

		PBD::RWLock::ReaderLock lock (al->lock ());
		if (al->empty () || al->front ()->when.beats () >= end) {
			continue;
		}
		ControllerSpan span;
		span.interpolation = al->interpolation ();
		span.end = end;

		/* A pedal or wheel may already be held when the first note starts.
		 * eval() extrapolates the first future point backwards, so first
		 * establish that a previous event actually exists. */
		auto it = al->begin ();
		while (it != al->end () && (*it)->when.beats () < first) {
			++it;
		}
		if (it != al->begin () && can_chase (p) && (it == al->end () || (*it)->when.beats () != first)) {
			span.points.emplace_back (first, al->unlocked_eval (timepos_t (first)));
		}
		while (it != al->end () && (*it)->when.beats () < end) {
			span.points.emplace_back ((*it)->when.beats (), (*it)->value);
			++it;
		}
		if (span.points.empty ()) {
			continue;
		}
		/* Preserve a ramp crossing the right edge of the selection. */
		const Beats last = end - Beats::ticks (1);
		if (can_chase (p) && span.interpolation != Evoral::ControlList::Discrete && it != al->end () && span.points.back ().first < last) {
			span.points.emplace_back (last, al->unlocked_eval (timepos_t (last)));
		}
		Evoral::Parameter target = p;
		if (pitch_map && p.type () == MidiNotePressureAutomation) {
			auto pitch = pitch_map->find (static_cast<uint8_t> (p.id ()));
			if (pitch != pitch_map->end ()) {
				target = Evoral::Parameter (p.type (), p.channel (), pitch->second);
			}
		}
		_spans.emplace (target, std::move (span));
	}
}

void
MidiCutBuffer::paste_controllers (MidiModel& model, MidiSource& source, PBD::HistoryOwner& history, TimeType offset) const
{
	using namespace Temporal;
	const Beats tick = Beats::ticks (1);
	for (auto const& entry : _spans) {
		auto const& p = entry.first;
		auto const& span = entry.second;
		const Beats first = span.points.front ().first + offset;
		const Beats end = span.end + offset;
		if (first < Beats ()) {
			continue;
		}

		auto control = model.automation_control (p, true);
		auto al = control ? control->alist () : nullptr;
		if (!al) {
			continue;
		}
		XMLNode& before = al->get_state ();
		/* Preserve existing lane interpolation outside the paste. Use a
		 * temporary list to avoid the editor's implicit point at beat zero. */
		Evoral::ControlList merged (p, al->descriptor (), *al);
		const bool empty = al->empty ();
		const bool discrete = (empty ? span.interpolation : al->interpolation ()) == Evoral::ControlList::Discrete;
		{
			PBD::RWLock::ReaderLock lock (al->lock ());
			auto it = al->begin ();
			while (it != al->end () && (*it)->when.beats () < first) {
				merged.fast_simple_add ((*it)->when, (*it)->value);
				++it;
			}
			if (can_chase (p) && !discrete && !merged.empty () && merged.back ()->when.beats () < first - tick) {
				const timepos_t guard (first - tick);
				merged.fast_simple_add (guard, al->unlocked_eval (guard));
			}
			for (auto const& point : span.points) {
				const Beats t = point.first + offset;
				if (can_chase (p) && !discrete && span.interpolation == Evoral::ControlList::Discrete && t > first && merged.back ()->when.beats () < t - tick) {
					merged.fast_simple_add (timepos_t (t - tick), merged.back ()->value);
				}
				merged.fast_simple_add (timepos_t (t), point.second);
			}
			while (it != al->end () && (*it)->when.beats () < end) {
				++it;
			}
			/* Restore the destination state, without replacing an event
			 * already at the boundary. A fresh bend lane returns to 8192. */
			if (can_chase (p) && (it == al->end () || (*it)->when.beats () > end)) {
				const double rest = p.type () == MidiNotePressureAutomation ? 0.0 : al->descriptor ().normal;
				const double restore = it == al->begin () ? rest : al->unlocked_eval (timepos_t (end));
				if (!discrete && merged.back ()->when.beats () < end - tick) {
					merged.fast_simple_add (timepos_t (end - tick), merged.back ()->value);
				}
				if (!discrete || restore != merged.back ()->value) {
					merged.fast_simple_add (timepos_t (end), restore);
				}
			}
			for (; it != al->end (); ++it) {
				merged.fast_simple_add ((*it)->when, (*it)->value);
			}
		}
		if (empty) {
			al->set_interpolation (span.interpolation);
		}
		al->copy_events (merged);
		history.add_command (new MementoCommand<AutomationList> (new MidiAutomationListBinder (source, p), &before, &al->get_state ()));
	}
}
