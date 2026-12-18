#!/usr/bin/env python3
"""Run the actual global solo callbacks with a small session fixture, without GTK."""

import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

UI = Path(__file__).resolve().parents[3] / 'gtk2_ardour'


def extract(file, pattern):
    match = re.search(pattern, (UI / file).read_text(), re.M | re.S)
    if not match:
        raise RuntimeError(f'Cannot find {pattern} in {file}')
    return match[0]


for source in ('application_bar.cc', 'monitor_section.cc'):
    extract(source, r'get_action \(X_\("Main"\), X_\("toggle-global-solo"\)\)')
for action, method in (('cancel-solo', 'cancel_solo'), ('toggle-global-solo', 'toggle_global_solo')):
    extract('ardour_ui_ed.cc', rf'register_action \(main_actions, X_\("{action}"\)[^;]*&ARDOUR_UI::{method}\)')

fixture = r"""
#include <cassert>
#include <list>
#include <memory>
#include <set>
namespace PBD {
using ID = int;
struct Controllable { enum GroupControlDisposition { NoGroup, UseGroup, ForGroup }; };
}
struct Settings {
    bool listen = false, exclusive = false;
    bool get_solo_control_is_listen_control () const { return listen; }
    bool get_exclusive_solo () const { return exclusive; }
} settings, *Config = &settings;
struct Solo {
    bool direct = false, inherited = false, allowed = true;
    int group = 0;
    bool self_soloed () const { return direct; }
    bool can_solo () const { return allowed; }
};
struct Strip {
    explicit Strip (int n) : number (n) {}
    int number;
    std::shared_ptr<Solo> sc = std::make_shared<Solo> ();
    int id () const { return number; }
    std::shared_ptr<Solo> solo_control () const { return sc; }
};
using StripableList = std::list<std::shared_ptr<Strip>>;
using AutomationControlList = std::list<std::shared_ptr<Solo>>;
struct Session {
    StripableList strips;
    bool monitor = false, temporary = false;
    bool listening () const { return monitor; }
    bool solo_selection_active () const { return temporary; }
    bool soloing () const {
        for (auto const& s : strips) {
            if (s->sc && s->sc->direct) return true;
        }
        return false;
    }
    void get_stripables (StripableList& out) const { out = strips; }
    void cancel_all_solo () {
        monitor = false;
        for (auto& s : strips) if (s->sc) s->sc->direct = s->sc->inherited = false;
    }
    void set_controls (std::shared_ptr<AutomationControlList> controls, double v,
                       PBD::Controllable::GroupControlDisposition grouping) {
        assert (grouping != PBD::Controllable::UseGroup && v == 1.0 && !controls->empty ());
        for (auto& c : *controls) {
            assert (c->allowed);
            if (settings.exclusive) {
                for (auto& s : strips) {
                    if (grouping == PBD::Controllable::ForGroup && c->group && c->group == s->sc->group)
                        continue;
                    s->sc->direct = false;
                }
            } else {
                assert (grouping == PBD::Controllable::NoGroup);
            }
            c->direct = true;
        }
    }
};
struct SessionHandlePtr {
    Session* _session = nullptr;
    void set_session (Session* s) { _session = s; }
};
struct ARDOUR_UI : SessionHandlePtr {
"""
fixture += extract('ardour_ui.h', r'\bvoid cancel_solo \(\);.*?_last_global_solo_was_listen = false;')
fixture += '\nvoid set_session (Session*);\n};\n'
fixture += extract('ardour_ui_dialogs.cc', r'^void\nARDOUR_UI::set_session .*?SessionHandlePtr::set_session \(s\);') + '\n}\n'
for name in ('cancel_solo', 'toggle_global_solo'):
    fixture += extract('ardour_ui3.cc', rf'^void\nARDOUR_UI::{name} \(\).*?^\}}') + '\n'

fixture += r"""
int main () {
    ARDOUR_UI ui;
    Session s, other;
    auto a = std::make_shared<Strip> (1), b = std::make_shared<Strip> (2);
    auto bus = std::make_shared<Strip> (3), c = std::make_shared<Strip> (4);
    auto toggle = [&] () { ui.toggle_global_solo (); };
    toggle (); // no session
    s.strips = {a, bus, b, c};
    ui.set_session (&s);
    toggle ();
    assert (!s.soloing ());

    a->sc->direct = b->sc->direct = bus->sc->inherited = true;
    toggle (); assert (!s.soloing ());
    s.strips.reverse ();
    toggle (); assert (a->sc->direct && b->sc->direct && !bus->sc->direct && !c->sc->direct);
    settings.exclusive = true;
    a->sc->group = b->sc->group = 1;
    toggle (); c->sc->group = 1; // joined while cleared, must remain off
    toggle (); assert (a->sc->direct && b->sc->direct && !c->sc->direct);
    settings.exclusive = false;
    toggle (); assert (!s.soloing ());
    c->sc->direct = true; // new selection supersedes previous one
    toggle (); toggle (); assert (c->sc->direct && !a->sc->direct && !b->sc->direct);

    a->sc->direct = b->sc->direct = true;
    toggle (); s.strips.remove (a); b->sc->allowed = false;
    toggle (); assert (!a->sc->direct && !b->sc->direct && c->sc->direct);
    toggle (); s.strips.remove (c); toggle (); assert (!c->sc->direct && !s.soloing ());

    b->sc->allowed = b->sc->direct = true;
    toggle (); settings.listen = true;
    toggle (); assert (!s.soloing ()); // no recall across Solo / Listen mode changes
    b->sc->direct = true; toggle (); toggle (); assert (b->sc->direct);
    toggle (); s.monitor = true; toggle (); toggle (); assert (!s.monitor && !s.soloing ());

    settings.listen = false;
    b->sc->direct = s.temporary = true;
    toggle (); s.temporary = false; toggle (); assert (!s.soloing ());
    b->sc->direct = true; toggle (); ui.cancel_solo (); toggle (); assert (!s.soloing ());
    b->sc->direct = true; toggle (); other.strips = {std::make_shared<Strip> (2)};
    ui.set_session (&other); toggle (); assert (!other.soloing ());
}
"""
with tempfile.TemporaryDirectory() as tmp:
    binary = str(Path(tmp) / 'global_solo')
    subprocess.run(shlex.split(os.environ.get('CXX', 'c++')) +
                   ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-x', 'c++', '-', '-o', binary],
                   input=fixture, text=True, check=True)
    subprocess.run([binary], check=True)
print('Global Solo clear/recall checks passed.')
