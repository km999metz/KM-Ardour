/*
 * Copyright (C) 2002-2017 Paul Davis <paul@linuxaudiosystems.com>
 * Copyright (C) 2005-2006 Jesse Chappell <jesse@essej.net>
 * Copyright (C) 2006-2009 Sampo Savolainen <v2@iki.fi>
 * Copyright (C) 2006-2014 David Robillard <d@drobilla.net>
 * Copyright (C) 2007-2012 Carl Hetherington <carl@carlh.net>
 * Copyright (C) 2013-2019 Robin Gareus <robin@gareus.org>
 * Copyright (C) 2015-2018 Ben Loftis <ben@harrisonconsoles.com>
 * Copyright (C) 2016 Tim Mayberry <mojofunk@gmail.com>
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

#include "pbd/command.h"
#include "pbd/enumwriter.h"
#include "pbd/error.h"

#include "evoral/Curve.h"

#include "temporal/tempo.h"

#include "ardour/amp.h"
#include "ardour/audio_buffer.h"
#include "ardour/audio_track.h"
#include "ardour/audioplaylist.h"
#include "ardour/boost_debug.h"
#include "ardour/buffer_set.h"
#include "ardour/delivery.h"
#include "ardour/disk_reader.h"
#include "ardour/disk_writer.h"
#include "ardour/meter.h"
#include "ardour/monitor_control.h"
#include "ardour/playlist_factory.h"
#include "ardour/processor.h"
#include "ardour/profile.h"
#include "ardour/region.h"
#include "ardour/region_factory.h"
#include "ardour/session.h"
#include "ardour/session_playlists.h"
#include "ardour/source.h"
#include "ardour/types_convert.h"
#include "ardour/utils.h"

#include "pbd/i18n.h"

using namespace std;
using namespace ARDOUR;
using namespace PBD;

AudioTrack::AudioTrack (Session& sess, string name, TrackMode mode)
	: Track (sess, name, PresentationInfo::AudioTrack, mode)
{
}

AudioTrack::~AudioTrack ()
{
	if (_freeze_record.playlist && !_session.deletion_in_progress()) {
		_freeze_record.playlist->release();
	}
}

int
AudioTrack::set_state (const XMLNode& node, int version)
{
	if (!node.get_property (X_("mode"), _mode)) {
		_mode = Normal;
	}

	if (_mode == Destructive) {
		/* XXX warn user */
		_mode = Normal;
	}

	if (Track::set_state (node, version)) {
		return -1;
	}

	pending_state = const_cast<XMLNode*> (&node);

	if (_session.loading ()) {
		_session.StateReady.connect_same_thread (*this, std::bind (&AudioTrack::set_state_part_two, this));
	} else {
		set_state_part_two ();
	}

	return 0;
}

XMLNode&
AudioTrack::state (bool save_template) const
{
	XMLNode& root (Track::state (save_template));
	XMLNode* freeze_node;

	if (_freeze_record.playlist) {
		XMLNode* inode;

		freeze_node = new XMLNode (X_("freeze-info"));
		freeze_node->set_property ("playlist", _freeze_record.playlist->name());
		freeze_node->set_property ("playlist-id", _freeze_record.playlist->id().to_s ());
		freeze_node->set_property ("state", _freeze_record.state);

		for (vector<FreezeRecordProcessorInfo*>::const_iterator i = _freeze_record.processor_info.begin(); i != _freeze_record.processor_info.end(); ++i) {
			inode = new XMLNode (X_("processor"));
			inode->set_property (X_ ("id"), (*i)->id.to_s ());
			inode->add_child_copy ((*i)->state);

			freeze_node->add_child_nocopy (*inode);
		}

		root.add_child_nocopy (*freeze_node);
	}

	root.set_property (X_("mode"), _mode);

	return root;
}

void
AudioTrack::set_state_part_two ()
{
	XMLNode* fnode;
	XMLProperty const * prop;

	/* This is called after all session state has been restored but before
	   have been made ports and connections are established.
	*/

	if (pending_state == 0) {
		return;
	}

	if ((fnode = find_named_node (*pending_state, X_("freeze-info"))) != 0) {

		_freeze_record.state = Frozen;

		for (vector<FreezeRecordProcessorInfo*>::iterator i = _freeze_record.processor_info.begin(); i != _freeze_record.processor_info.end(); ++i) {
			delete *i;
		}
		_freeze_record.processor_info.clear ();

		std::shared_ptr<Playlist> freeze_pl;
		if ((prop = fnode->property (X_("playlist-id"))) != 0) {
			freeze_pl = _session.playlists()->by_id (prop->value());
		} else if ((prop = fnode->property (X_("playlist"))) != 0) {
			freeze_pl = _session.playlists()->by_name (prop->value());
		}
		if (freeze_pl) {
			_freeze_record.playlist = std::dynamic_pointer_cast<AudioPlaylist> (freeze_pl);
			_freeze_record.playlist->use();
		} else {
			_freeze_record.playlist.reset ();
			_freeze_record.state = NoFreeze;
			return;
		}

		fnode->get_property (X_("state"), _freeze_record.state);

		XMLNodeConstIterator citer;
		XMLNodeList clist = fnode->children();

		for (citer = clist.begin(); citer != clist.end(); ++citer) {
			if ((*citer)->name() != X_("processor")) {
				continue;
			}

			if ((prop = (*citer)->property (X_("id"))) == 0) {
				continue;
			}

			FreezeRecordProcessorInfo* frii = new FreezeRecordProcessorInfo (*((*citer)->children().front()),
										   std::shared_ptr<Processor>());
			frii->id = prop->value ();
			_freeze_record.processor_info.push_back (frii);
		}
	}
}

MonitorState
AudioTrack::get_input_monitoring_state (bool recording, bool talkback) const
{
	if (!recording && !talkback) {
		return MonitoringSilence;
	}

	RecordMode const rmode = _session.config.get_record_mode ();
	if (Config->get_monitoring_model() == SoftwareMonitoring) {
		return (rmode == RecSoundOnSound) ? MonitoringCue : MonitoringInput;
	} else {
		return (rmode == RecSoundOnSound) ? MonitoringDisk : MonitoringSilence;
	}
}

int
AudioTrack::export_stuff (BufferSet& buffers, samplepos_t start, samplecnt_t nframes,
                          std::shared_ptr<Processor> endpoint, bool include_endpoint, bool for_export, bool for_freeze,
                          MidiNoteTracker& /* ignored, this is audio */)
{
	std::unique_ptr<gain_t[]> gain_buffer (new gain_t[nframes]);
	std::unique_ptr<Sample[]> mix_buffer (new Sample[nframes]);

	PBD::RWLock::ReaderLock rlock (_processor_lock);

	std::shared_ptr<AudioPlaylist> apl = std::dynamic_pointer_cast<AudioPlaylist>(playlist());

	assert(apl);
	assert(buffers.count().n_audio() >= 1);
	assert ((samplecnt_t) buffers.get_audio(0).capacity() >= nframes);

	if (apl->read (buffers.get_audio(0).data(), mix_buffer.get(), gain_buffer.get(), timepos_t (start), timecnt_t (nframes)) != nframes) {
		return -1;
	}

	uint32_t n=1;
	Sample* b = buffers.get_audio(0).data();
	BufferSet::audio_iterator bi = buffers.audio_begin();
	++bi;
	for ( ; bi != buffers.audio_end(); ++bi, ++n) {
		if (n < _disk_reader->output_streams().n_audio()) {
			if (apl->read (bi->data(), mix_buffer.get(), gain_buffer.get(), timepos_t (start), timecnt_t (nframes), n) != nframes) {
				return -1;
			}
			b = bi->data();
		} else {
			/* duplicate last across remaining buffers */
			memcpy (bi->data(), b, sizeof (Sample) * nframes);
		}
	}

	bounce_process (buffers, start, nframes, endpoint, include_endpoint, for_export, for_freeze);

	return 0;
}

bool
AudioTrack::bounceable (std::shared_ptr<Processor> endpoint, bool include_endpoint) const
{
	if (!endpoint && !include_endpoint) {
		/* no processing - just read from the playlist and create new
		   files: always possible.
		*/
		return true;
	}

	PBD::RWLock::ReaderLock lm (_processor_lock);
	uint32_t naudio = n_inputs().n_audio();

	for (ProcessorList::const_iterator r = _processors.begin(); r != _processors.end(); ++r) {

		/* if we're not including the endpoint, potentially stop
		   right here before we test matching i/o valences.
		*/

		if (!include_endpoint && (*r) == endpoint) {
			return true;
		}

		/* ignore any processors that do routing, because we will not
		 * use them during a bounce/freeze/export operation.
		 */

		if ((*r)->does_routing()) {
			continue;
		}

		if (std::dynamic_pointer_cast<PeakMeter>(*r)) {
			continue;
		}

		/* does the output from the last considered processor match the
		 * input to this one?
		 */

		if (naudio != (*r)->input_streams().n_audio()) {
			return false;
		}

		/* we're including the endpoint - if we just hit it,
		   then stop.
		*/

		if ((*r) == endpoint) {
			return true;
		}

		/* save outputs of this processor to test against inputs
		   of the next one.
		*/

		naudio = (*r)->output_streams().n_audio();
	}

	return true;
}

/* Keep both actual playlists. Redo must never re-render a track or depend
 * on the current session bounds. Save only the processors involved in the
 * freeze, identified by ID so track deletion/undo does not leave stale refs. */
class AudioTrack::FreezeCommand final : public PBD::Command
{
	struct SavedProcessor {
		PBD::ID id;
		XMLNode original;
		bool active;
	};

public:
	struct Snapshot {
		Snapshot (AudioTrack& track, bool bypass)
			: playlist (track.playlist ())
			, state (track.freeze_state ())
			, gain (track.gain_control ()->get_value ())
			, automation (track.gain_control ()->automation_state ())
			, armed (track._disk_writer->record_enabled ())
			, bypassed (bypass)
		{
			for (auto const& p : track._freeze_record.processor_info) {
				if (auto processor = track.processor_by_id (p->id)) {
					processors.push_back ({p->id, p->state, processor->active ()});
				}
			}
		}
		std::shared_ptr<Playlist> playlist;
		FreezeState state;
		double gain;
		AutoState automation;
		bool armed;
		bool bypassed;
		std::vector<SavedProcessor> processors;
	};

	FreezeCommand (AudioTrack& track, Snapshot&& before, Snapshot&& after)
		: PBD::Command (after.state == Frozen ? _("Freeze") : _("Unfreeze"))
		, _session (track.session ())
		, _id (track.id ())
		, _before (std::move (before))
		, _after (std::move (after))
	{}

	~FreezeCommand () override { drop_references (); }
	void undo () override { apply (_after, _before); }
	void operator() () override { apply (_before, _after); }
	XMLNode& get_state () const override { return *new XMLNode ("KMFreezeSessionOnly"); }

private:
	void apply (Snapshot const& from, Snapshot& to)
	{
		auto track = std::dynamic_pointer_cast<AudioTrack> (_session.route_by_id (_id));
		if (!track || _session.actively_recording () || track->playlist () != from.playlist ||
		    _session.playlists ()->by_id (to.playlist->id ()) != to.playlist ||
		    (track->freeze_state () == Frozen) != (from.state == Frozen)) {
			return;
		}
		auto& record = track->_freeze_record;
		if (from.state == Frozen && record.playlist != to.playlist) {
			return;
		}
		bool const bypassed = track->fx_bypassed ();
		if (bypassed) {
			track->set_fx_bypassed (false);
		}
		if (to.state == Frozen) {
			if (track->use_playlist (DataType::AUDIO, to.playlist, false) != 0) {
				if (bypassed) {
					track->set_fx_bypassed (true);
				}
				return;
			}
			record.playlist = from.playlist;
			record.playlist->use ();
			for (auto& saved : to.processors) {
				if (auto processor = track->processor_by_id (saved.id)) {
					auto info = new FreezeRecordProcessorInfo (saved.original, processor);
					info->id = saved.id;
					record.processor_info.push_back (info);
					if (processor->active () != saved.active) {
						saved.active ? processor->activate () : processor->deactivate ();
					}
				}
			}
		} else {
			track->unfreeze ();
		}
		record.state = to.state;
		track->gain_control ()->set_value (to.gain, Controllable::NoGroup);
		track->gain_control ()->set_automation_state (to.automation);
		track->_disk_writer->set_record_enabled (to.armed);
		if (to.bypassed) {
			track->set_fx_bypassed (true);
		}
		if (to.state == Frozen) {
			track->FreezeChange ();
		}
		_session.set_dirty ();
	}

	Session& _session;
	PBD::ID _id;
	Snapshot _before;
	Snapshot _after;
};

void
AudioTrack::edit_freeze (std::function<void ()> const& perform)
{
	/* Run on the UI thread outside the worker. Do not leave a transaction
	 * open while the progress dialog is pumping events. */
	bool const bypassed = fx_bypassed ();
	if (bypassed) {
		set_fx_bypassed (false);
	}
	FreezeCommand::Snapshot before (*this, bypassed);
	perform ();
	if (before.state == freeze_state () || !before.playlist || !playlist ()) {
		if (bypassed) {
			set_fx_bypassed (true);
		}
		return;
	}
	bool const restore_bypass = bypassed && freeze_state () != Frozen;
	FreezeCommand::Snapshot after (*this, restore_bypass);
	if (restore_bypass) {
		set_fx_bypassed (true);
	}
	auto command = new FreezeCommand (*this, std::move (before), std::move (after));
	_session.begin_reversible_command (command->name ());
	_session.commit_reversible_command (command);
}

void
AudioTrack::freeze_me (InterThreadInfo& itt)
{
	vector<std::shared_ptr<Source> > srcs;
	string new_playlist_name;
	std::shared_ptr<Playlist> new_playlist;
	string dir;
	string region_name;

	auto original = std::dynamic_pointer_cast<AudioPlaylist> (playlist ());
	if (!original || freeze_state () == Frozen) {
		return;
	}

	uint32_t n = 1;

	while (n < (UINT_MAX-1)) {

		string candidate;

		candidate = string_compose ("<F%2>%1", original->name(), n);

		if (_session.playlists()->by_name (candidate) == 0) {
			new_playlist_name = candidate;
			break;
		}

		++n;

	}

	if (n == (UINT_MAX-1)) {
	  error << string_compose (X_("There are too many frozen versions of playlist \"%1\""
			    " to create another one"), original->name())
	       << endmsg;
		return;
	}

	std::shared_ptr<Region> res;

	if ((res = _session.write_one_track (*this, _session.current_start_sample(), _session.current_end_sample(),
					true, srcs, itt, main_outs(), false, false, true, "")) == 0) {
		return;
	}

	if (itt.cancel) {
		return;
	}
	_freeze_record.playlist = original;
	_freeze_record.processor_info.clear ();

	{
		PBD::RWLock::ReaderLock lm (_processor_lock);

		for (ProcessorList::iterator r = _processors.begin(); r != _processors.end(); ++r) {

			if (std::dynamic_pointer_cast<PeakMeter>(*r)) {
				continue;
			}

			if (!can_freeze_processor (*r)) {
				break;
			}

			FreezeRecordProcessorInfo* frii  = new FreezeRecordProcessorInfo ((*r)->get_state(), (*r));

			frii->id = (*r)->id();

			_freeze_record.processor_info.push_back (frii);

			/* now deactivate the processor, */
			if (!std::dynamic_pointer_cast<Amp>(*r) && *r != _disk_reader && *r != main_outs()) {
				(*r)->deactivate ();
			}

			_session.set_dirty ();
		}
	}

	new_playlist = PlaylistFactory::create (DataType::AUDIO, _session, new_playlist_name, false);

	/* XXX need main outs automation state _freeze_record.pan_automation_state = _mainpanner->automation_state(); */

	region_name = new_playlist_name;

	/* create a new region from all filesources, keep it private */

	PropertyList plist;

	plist.add (Properties::start, timepos_t (0));
	plist.add (Properties::length, srcs[0]->length());
	plist.add (Properties::name, region_name);
	plist.add (Properties::whole_file, true);

	std::shared_ptr<Region> region (RegionFactory::create (srcs, plist, false));

	new_playlist->set_orig_track_id (id());

	timepos_t pos;

	pos = timepos_t (_session.current_start_sample());

	if (time_domain() != Temporal::AudioTime) {
		pos = timepos_t (pos.beats());
	}

	new_playlist->add_region (region, pos);
	new_playlist->set_frozen (true);
	region->set_locked (true);

	use_playlist (DataType::AUDIO, std::dynamic_pointer_cast<AudioPlaylist>(new_playlist));
	_disk_writer->set_record_enabled (false);

	_freeze_record.playlist->use(); // prevent deletion

	/* reset stuff that has already been accounted for in the freeze process */

	gain_control()->set_value (GAIN_COEFF_UNITY, Controllable::NoGroup);
	gain_control()->set_automation_state (Off);

	/* XXX need to use _main_outs _panner->set_automation_state (Off); */

	_freeze_record.state = Frozen;
	FreezeChange(); /* EMIT SIGNAL */
}

void
AudioTrack::unfreeze ()
{
	if (_freeze_record.playlist) {
		use_playlist (DataType::AUDIO, _freeze_record.playlist);
		_freeze_record.playlist->release();

		{
			PBD::RWLock::ReaderLock lm (_processor_lock); // should this be a write lock? jlc
			for (ProcessorList::iterator i = _processors.begin(); i != _processors.end(); ++i) {
				for (vector<FreezeRecordProcessorInfo*>::iterator ii = _freeze_record.processor_info.begin(); ii != _freeze_record.processor_info.end(); ++ii) {
					if ((*ii)->id == (*i)->id()) {
						(*i)->set_state (((*ii)->state), Stateful::current_state_version);
						break;
					}
				}
			}
		}

		_freeze_record.playlist.reset ();
		/* XXX need to use _main_outs _panner->set_automation_state (_freeze_record.pan_automation_state); */
	}

	for (vector<FreezeRecordProcessorInfo*>::iterator ii = _freeze_record.processor_info.begin(); ii != _freeze_record.processor_info.end(); ++ii) {
		delete *ii;
	}
	_freeze_record.processor_info.clear ();

	_freeze_record.state = UnFrozen;
	FreezeChange (); /* EMIT SIGNAL */
}

std::shared_ptr<AudioFileSource>
AudioTrack::write_source (uint32_t n)
{
	assert (_disk_writer);
	return _disk_writer->audio_write_source (n);
}
