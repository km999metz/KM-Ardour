/* KM Ardour: GPL-2.0-or-later, same license as Ardour. */
#include "km_plugin_undo.h"

#include <cmath>
#include <map>
#include <set>
#include <vector>
#include <deque>
#include <glibmm/main.h>

#include "pbd/command.h"
#include "pbd/error.h"
#include "pbd/xml++.h"
#include "ardour/audioengine.h"
#include "ardour/plugin_insert.h"
#include "ardour/route.h"
#include "ardour/session.h"
#include "gui_thread.h"
#include "pbd/i18n.h"

using namespace ARDOUR;
using namespace PBD;

namespace {
typedef std::shared_ptr<XMLNode> Snapshot;

struct UndoBlock {
	explicit UndoBlock (PluginInsert& p) : pi (p) { pi.km_suspend_undo (); }
	~UndoBlock () { pi.km_resume_undo (); }
	PluginInsert& pi;
};

Snapshot snapshot (std::shared_ptr<PluginInsert> const& pi)
{
	Snapshot state (new XMLNode ("KMPluginSettings"));
	UndoBlock guard (*pi);
	/* Plug-in state functions are non-realtime. Serialize them against DSP,
	 * not against the GUI callback queue. Never take this lock in a callback
	 * from the process thread.
	 */
	PBD::Mutex::Lock lock (pi->session ().engine ().process_lock ());
	for (uint32_t n = 0; n < pi->get_count (); ++n) {
		state->add_child_nocopy (pi->plugin (n)->get_state ());
	}
	return state;
}

bool same_settings (Snapshot const& a, Snapshot const& b)
{
	if (!a || !b) { return false; }
	XMLNode ca (*a), cb (*b);
	for (XMLNode* n : ca.children ()) { n->remove_property ("parameter-changed-since-last-preset"); }
	for (XMLNode* n : cb.children ()) { n->remove_property ("parameter-changed-since-last-preset"); }
	return ca == cb;
}

bool manual (std::shared_ptr<PluginInsert> const& pi)
{
	for (auto const& c : pi->controls ()) {
		auto ac = std::dynamic_pointer_cast<AutomationControl> (c.second);
		if (ac && ac->automation_state () != Off) { return false; }
	}
	return true;
}

struct Edit {
	Edit (std::shared_ptr<Route> const& r, PBD::ID const& p)
		: session (r->session ()), route_id (r->id ()), processor_id (p), full_state (false), open (true), needs_snapshot (false) {}
	Session& session;
	PBD::ID route_id;
	PBD::ID processor_id;
	std::map<Evoral::Parameter, std::pair<double, double> > parameters;
	Snapshot before;
	Snapshot after;
	bool full_state;
	bool open;
	bool needs_snapshot;

	std::shared_ptr<PluginInsert> target () const
	{
		auto r = session.route_by_id (route_id);
		if (!r) { return {}; }
		return std::dynamic_pointer_cast<PluginInsert> (r->processor_by_id (processor_id));
	}

	void finish ()
	{
		if (full_state && needs_snapshot) {
			auto pi = target ();
			if (pi) { after = snapshot (pi); needs_snapshot = false; }
		}
		open = false;
	}
};

class SettingsCommand : public PBD::Command
{
public:
	explicit SettingsCommand (std::shared_ptr<Edit> e) : edit (e) {}
	bool matches (std::shared_ptr<PluginInsert> const& pi) const { return pi && edit->processor_id == pi->id (); }
	~SettingsCommand () override { drop_references (); }
	void undo () override { apply (false); }
	void operator() () override { apply (true); }
	XMLNode& get_state () const override { return *new XMLNode ("KMPluginEditSessionOnly"); }
private:
	std::shared_ptr<Edit> edit;
	void apply (bool redo)
	{
		auto pi = edit->target ();
		if (!pi || pi->session ().actively_recording ()) { return; }
		try {
			edit->finish ();
			UndoBlock guard (*pi);
			if (edit->full_state) {
				Snapshot state = redo ? edit->after : edit->before;
				if (!state || state->children ().size () != pi->get_count () || !manual (pi)) {
					warning << _("Cannot restore plugin settings while its controls are automated or its instance count has changed.") << endmsg;
					return;
				}
				{
					PBD::Mutex::Lock lock (pi->session ().engine ().process_lock ());
					uint32_t n = 0;
					for (XMLNode const* s : state->children ()) {
						if (pi->plugin (n++)->set_state (*s, Stateful::current_state_version) != 0) {
							warning << _("The plugin could not restore its saved settings.") << endmsg;
							return;
						}
					}
				}
				/* Refresh host widgets without rewriting automation or I/O. */
				for (auto const& c : pi->controls ()) {
					auto pc = std::dynamic_pointer_cast<PlugInsertBase::PluginControl> (c.second);
					if (pc) { pc->catch_up_with_external_value (pi->plugin ()->get_parameter (c.first.id ())); }
				}
				pi->plugin ()->announce_property_values ();
			} else {
				for (auto const& p : edit->parameters) {
					auto ac = pi->automation_control (p.first);
					if (!ac || ac->automation_state () != Off) {
						warning << _("Cannot undo a plugin control while that control is automated.") << endmsg;
						return;
					}
				}
				for (auto const& p : edit->parameters) {
					pi->automation_control (p.first)->set_value (redo ? p.second.second : p.second.first, Controllable::NoGroup);
				}
			}
			pi->session ().set_dirty ();
		} catch (...) {
			warning << _("Could not undo or redo plugin settings.") << endmsg;
		}
	}
};

std::map<PluginInsert*, std::weak_ptr<KMPluginUndo> > watchers;
std::deque<std::function<void()> > queued_edits;
sigc::connection queued_idle;
bool draining_edits = false;

bool drain_idle ()
{
	KMPluginUndo::drain ();
	return false;
}
}

struct KMPluginUndo::Impl {
	Impl (KMPluginUndo& o, std::shared_ptr<PluginInsert> pi)
		: owner (o), insert (pi), key (pi.get ()), session (pi->session ()),
		  committing (false), replaying (false), opaque (false), checkpoint_needed (false), group_depth (0) {}
	KMPluginUndo& owner;
	std::weak_ptr<PluginInsert> insert;
	PluginInsert* key;
	Session& session;
	bool committing;
	bool replaying;
	bool opaque;
	bool checkpoint_needed;
	unsigned group_depth;
	std::set<Evoral::Parameter> touches;
	std::weak_ptr<Edit> current;
	Snapshot baseline;
	Snapshot state_before;
	std::string state_label;
	sigc::connection settle;

	/* Native plugin callbacks may hold the plugin's own state lock. Dispatch
	 * their work after returning to the GUI loop, never call getState inside
	 * beginEdit/endEdit/setDirty. A single FIFO preserves cross-plugin order.
	 */
	void enqueue (std::function<void(Impl&)> event)
	{
		std::weak_ptr<KMPluginUndo> w = owner.shared_from_this ();
		queued_edits.push_back ([w, event] {
			if (auto s = w.lock ()) { event (*s->_impl); }
		});
		if (!queued_idle.connected ()) { queued_idle = Glib::signal_idle ().connect (sigc::ptr_fun (&drain_idle)); }
	}
	void queue_parameter (Evoral::Parameter p, double before, double after, bool touching)
	{ enqueue ([p, before, after, touching] (Impl& s) { s.parameter (p, before, after, touching); }); }
	void queue_touch (Evoral::Parameter p, bool start)
	{ enqueue ([p, start] (Impl& s) { s.touch (p, start); }); }
	void queue_group (bool start)
	{ enqueue ([start] (Impl& s) { s.group (start); }); }
	void queue_opaque ()
	{
		auto pi = insert.lock ();
		if (pi && !pi->km_undo_suppressed () && !replaying) {
			enqueue ([] (Impl& s) { s.opaque_change (); });
		}
	}
	void before_command ()
	{
		if (!committing && !draining_edits) {
			KMPluginUndo::drain ();
			const bool pending = !current.expired ();
			seal ();
			if (pending) { refresh_baseline (); }
		}
	}
	void before_undo_redo () { KMPluginUndo::drain (); seal (); }
	void session_dropped ()
	{
		settle.disconnect ();
		current.reset (); baseline.reset (); state_before.reset (); insert.reset ();
	}

	std::shared_ptr<PluginInsert> valid () const
	{
		auto pi = insert.lock ();
		if (!pi || session.deletion_in_progress () || session.actively_recording ()
		    || session.processor_by_id (pi->id ()) != pi) { return {}; }
		return pi;
	}

	std::shared_ptr<Route> route (std::shared_ptr<PluginInsert> const& pi) const
	{
		auto r = dynamic_cast<Route*> (pi->owner ());
		return r ? session.route_by_id (r->id ()) : std::shared_ptr<Route> ();
	}

	void seal ()
	{
		settle.disconnect ();
		checkpoint_needed = false;
		if (auto e = current.lock ()) {
			try { e->finish (); } catch (...) { e->open = false; }
		}
		current.reset ();
	}

	void after_dispatch ()
	{
		/* A plugin may call setDirty immediately after endEdit. Keep the
		 * gesture's before snapshot until the entire callback batch has been
		 * delivered, allowing that notification to extend the same command.
		 */
		if (checkpoint_needed && touches.empty () && !group_depth) {
			seal ();
			refresh_baseline ();
		}
	}

	void end_gesture ()
	{
		if (auto e = current.lock ()) { e->open = false; }
		checkpoint_needed = true;
	}

	void refresh_baseline ()
	{
		if (!opaque) { return; }
		auto pi = valid ();
		if (!pi || !manual (pi)) { baseline.reset (); return; }
		try { baseline = snapshot (pi); } catch (...) { baseline.reset (); }
	}

	void enable_opaque ()
	{
		if (!opaque) { opaque = true; refresh_baseline (); }
	}

	bool settled ()
	{
		if (group_depth || !touches.empty ()) { return true; }
		seal ();
		refresh_baseline ();
		return false;
	}

	void schedule_settle ()
	{
		settle.disconnect ();
		settle = Glib::signal_timeout ().connect (sigc::mem_fun (*this, &Impl::settled), 350);
	}

	void history_changed ()
	{
		if (!committing) {
			const bool was_open = !current.expired ();
			seal ();
			if (was_open && !replaying) { refresh_baseline (); }
		}
	}
	void begin_replay () { seal (); replaying = true; }
	void end_replay () { replaying = false; refresh_baseline (); }
	void dropped () { seal (); settle.disconnect (); insert.reset (); baseline.reset (); }

	void commit (std::shared_ptr<Edit> const& e, std::string const& name)
	{
		committing = true;
		session.begin_reversible_command (name);
		session.commit_reversible_command (new SettingsCommand (e));
		committing = false;
		current = e;
		session.set_dirty ();
	}

	void parameter (Evoral::Parameter p, double before, double after, bool /*touching*/)
	{
		auto pi = valid ();
		if (!pi || replaying || state_before
		    || !std::isfinite (before) || !std::isfinite (after) || before == after) { return; }
		auto ac = pi->automation_control (p);
		if (!ac || ac->automation_state () != Off) { return; }
		auto r = route (pi);
		if (!r) { return; }
		auto e = current.lock ();
		/* The settle timer, explicit gesture end, or a different session edit
		 * closes a burst. Do not discard an unfinished baseline merely because
		 * the GUI was too busy to dispatch the timer on time.
		 */
		bool reuse = e && e->open;
		if (!reuse) {
			seal ();
			e.reset (new Edit (r, pi->id ()));
			e->before = baseline;
			e->parameters[p] = std::make_pair (before, after);
			commit (e, string_compose (_("Change %1: %2"), pi->name (), ac->name ()));
		} else {
			auto i = e->parameters.find (p);
			if (i == e->parameters.end ()) { e->parameters[p] = std::make_pair (before, after); }
			else { i->second.second = after; }
		}
		if (e->full_state) { e->needs_snapshot = true; }
		schedule_settle ();
	}

	void touch (Evoral::Parameter p, bool start)
	{
		if (replaying) { return; }
		if (start) {
			if (touches.empty () && !group_depth) {
				/* A preceding callback without gesture markers may still be
				 * unsettled. Keep its accurate before-state in this burst rather
				 * than checkpointing after the new native edit already happened.
				 */
				if (auto e = current.lock ()) { e->open = true; }
			}
			touches.insert (p);
		} else {
			touches.erase (p);
			if (touches.empty () && !group_depth) { end_gesture (); }
		}
	}

	void group (bool start)
	{
		if (replaying) { return; }
		if (start) {
			if (!group_depth++) { if (auto e = current.lock ()) { e->open = true; } }
		} else if (group_depth && !--group_depth) { end_gesture (); }
	}

	void begin_state (std::string label)
	{
		KMPluginUndo::drain ();
		auto pi = valid ();
		if (!pi || replaying || !manual (pi)) { return; }
		seal ();
		try { state_before = snapshot (pi); state_label = label; }
		catch (...) { state_before.reset (); }
	}

	void end_state ()
	{
		Snapshot before = state_before;
		state_before.reset ();
		auto pi = valid ();
		if (!pi || !before || replaying) { return; }
		try {
			Snapshot after = snapshot (pi);
			if (!same_settings (before, after)) {
				auto r = route (pi);
				if (!r) { return; }
				auto e = std::make_shared<Edit> (r, pi->id ());
				e->before = before; e->after = after; e->full_state = true; e->open = false;
				commit (e, string_compose (_("%1: %2"), pi->name (), state_label));
				current.reset ();
			}
			if (opaque) { baseline = after; }
		} catch (...) { warning << _("Could not capture plugin settings for undo.") << endmsg; }
	}

	void opaque_change ()
	{
		auto pi = valid ();
		if (!pi || replaying || state_before || !opaque || !manual (pi)) { return; }
		try {
			auto e = current.lock ();
			if (e && (e->open || checkpoint_needed) && e->before) {
				e->full_state = true; e->needs_snapshot = true;
			} else if (baseline) {
				Snapshot after = snapshot (pi);
				if (same_settings (baseline, after)) { return; }
				auto r = route (pi);
				if (!r) { return; }
				e = std::make_shared<Edit> (r, pi->id ());
				e->before = baseline; e->after = after; e->full_state = true;
				commit (e, string_compose (_("Change %1 settings"), pi->name ()));
			}
			schedule_settle ();
		} catch (...) { warning << _("Could not capture the plugin's internal edit for undo.") << endmsg; }
	}
};

KMPluginUndo::KMPluginUndo (std::shared_ptr<PluginInsert> pi)
	: _impl (new Impl (*this, pi))
{
	using namespace std::placeholders;
	pi->KMParameterEdited.connect (*this, invalidator (*this), std::bind (&Impl::queue_parameter, _impl.get (), _1, _2, _3, _4), gui_context ());
	pi->KMParameterTouch.connect (*this, invalidator (*this), std::bind (&Impl::queue_touch, _impl.get (), _1, _2), gui_context ());
	pi->KMStateEditBegin.connect (*this, invalidator (*this), std::bind (&Impl::begin_state, _impl.get (), _1), gui_context ());
	pi->KMStateEditEnd.connect (*this, invalidator (*this), std::bind (&Impl::end_state, _impl.get ()), gui_context ());
	pi->plugin ()->EditGroup.connect (*this, invalidator (*this), std::bind (&Impl::queue_group, _impl.get (), _1), gui_context ());
	pi->plugin ()->StateChangedExternally.connect (*this, invalidator (*this), std::bind (&Impl::queue_opaque, _impl.get ()), gui_context ());
	pi->plugin ()->PresetLoaded.connect (*this, invalidator (*this), std::bind (&Impl::queue_opaque, _impl.get ()), gui_context ());
	pi->DropReferences.connect (*this, invalidator (*this), std::bind (&Impl::dropped, _impl.get ()), gui_context ());
	pi->session ().DropReferences.connect (*this, invalidator (*this), std::bind (&Impl::session_dropped, _impl.get ()), gui_context ());
	pi->session ().BeforeCommand.connect (*this, invalidator (*this), std::bind (&Impl::before_command, _impl.get ()), gui_context ());
	pi->session ().BeforeUndoRedo.connect (*this, invalidator (*this), std::bind (&Impl::before_undo_redo, _impl.get ()), gui_context ());
	pi->session ().history ().Changed.connect (*this, invalidator (*this), std::bind (&Impl::history_changed, _impl.get ()), gui_context ());
	pi->session ().history ().BeginUndoRedo.connect (*this, invalidator (*this), std::bind (&Impl::begin_replay, _impl.get ()), gui_context ());
	pi->session ().history ().EndUndoRedo.connect (*this, invalidator (*this), std::bind (&Impl::end_replay, _impl.get ()), gui_context ());
}

KMPluginUndo::~KMPluginUndo ()
{
	drop_connections ();
	_impl->seal ();
	auto i = watchers.find (_impl->key);
	if (i != watchers.end () && i->second.expired ()) { watchers.erase (i); }
}

std::shared_ptr<KMPluginUndo>
KMPluginUndo::watch (std::shared_ptr<PluginInsert> pi, bool opaque)
{
	if (!pi || !pi->display_to_user () || !pi->plugin ()) { return {}; }
	auto w = watchers[pi.get ()].lock ();
	if (!w || w->_impl->insert.lock () != pi) { w.reset (new KMPluginUndo (pi)); watchers[pi.get ()] = w; }
	if (opaque) { w->_impl->enable_opaque (); }
	return w;
}

void KMPluginUndo::begin_state (std::shared_ptr<PluginInsert> pi, std::string const& label)
{
	if (pi) { pi->km_begin_state_edit (label); }
}

void KMPluginUndo::end_state (std::shared_ptr<PluginInsert> pi)
{
	if (pi) { pi->km_end_state_edit (); }
}

bool KMPluginUndo::matches_next (bool redo) const
{
	auto pi = _impl->insert.lock ();
	if (!pi) { return false; }
	auto cmd = dynamic_cast<SettingsCommand const*> (pi->session ().history ().next_single_command (redo));
	return cmd && cmd->matches (pi);
}

bool KMPluginUndo::step (bool redo)
{
	drain ();
	auto pi = _impl->valid ();
	if (!pi || pi->session ().current_reversible_command () || _impl->state_before) { return false; }
	/* An editor can serialize a change without notifying its host. Compare
	 * only on an explicit Undo, outside the plugin callback and audio thread.
	 * Never duplicate an already queued or settling parameter gesture. */
	if (!redo && _impl->current.expired () && _impl->baseline && _impl->touches.empty () && !_impl->group_depth) {
		_impl->opaque_change ();
	}
	if (!matches_next (redo)) { return false; }
	_impl->seal ();
	if (redo) { pi->session ().redo (1); }
	else { pi->session ().undo (1); }
	return true;
}

void KMPluginUndo::finish_pending (std::shared_ptr<PluginInsert> pi)
{
	drain ();
	if (!pi) { return; }
	auto i = watchers.find (pi.get ());
	if (i == watchers.end ()) { return; }
	if (auto w = i->second.lock ()) { w->_impl->seal (); w->_impl->refresh_baseline (); }
}

void KMPluginUndo::drain ()
{
	if (draining_edits) { return; }
	draining_edits = true;
	queued_idle.disconnect ();
	while (!queued_edits.empty ()) {
		auto event = queued_edits.front ();
		queued_edits.pop_front ();
		try { event (); }
		catch (...) { warning << _("Could not capture a plugin edit for undo.") << endmsg; }
	}
	std::vector<std::shared_ptr<KMPluginUndo> > live;
	for (auto const& i : watchers) { if (auto w = i.second.lock ()) { live.push_back (w); } }
	for (auto const& w : live) { w->_impl->after_dispatch (); }
	draining_edits = false;
}
