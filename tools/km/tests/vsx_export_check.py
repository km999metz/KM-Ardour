#!/usr/bin/env python3
"""Compile KM's export and insert methods with a small stereo graph fixture."""

from pathlib import Path
import os
import re
import shlex
import subprocess
import tempfile

libs = Path(__file__).resolve().parents[3] / 'libs'
insert = (libs / 'ardour/plugin_insert.cc').read_text()
export = (libs / 'ardour/session_export.cc').read_text()
unwind = (libs / 'pbd/pbd/unwind.h').read_text()


def extract(src, pattern):
    match = re.search(pattern, src, re.M | re.S)
    if not match:
        raise RuntimeError(f'Missing code: {pattern}')
    return match[0]


# Exercise the actual methods with a predictable effect that changes every sample.
cpp = r"""
#include <algorithm>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <deque>
#include <memory>
#include <strings.h>
#include <string>
#include <vector>
namespace PBD {
"""
cpp += extract(unwind, r'template <typename T>\nclass [^\n]*Unwinder .*?^\};')
cpp += r"""
}
using samplecnt_t = int64_t;
using samplepos_t = int64_t;
using pframes_t = uint32_t;
namespace ARDOUR { enum PluginType { AudioUnit, VST3, Other }; }
int g_ascii_strcasecmp(const char* a, const char* b) { return strcasecmp(a, b); }
struct PluginInfo { ARDOUR::PluginType type; std::string name, creator; };
using PluginInfoPtr = std::shared_ptr<PluginInfo>;
struct Plug {
    PluginInfoPtr info;
    PluginInfoPtr get_info () const { return info; }
    void flush () {}
    void deactivate () {}
};
struct Route {};
struct Session {
    std::shared_ptr<Route> master = std::make_shared<Route> ();
    bool _rendering_export = false;
    Route* master_ptr () { return master.get (); }
    std::shared_ptr<Route> master_out () const { return master; }
    bool rendering_export () const { return _rendering_export; }
    bool transport_rolling () const { return true; }
    bool bounce_processing () const { return false; }
};
struct Channels { unsigned n_audio () const { return 2; } };
using AudioBuffer = std::vector<float>;
struct BufferSet {
    AudioBuffer audio[2];
    explicit BufferSet (size_t n) : audio{AudioBuffer(n,1), AudioBuffer(n,2)} {}
    AudioBuffer& get_audio (size_t c) { return audio[c]; }
};
enum class DataType { AUDIO };
struct FixedDelay {
    std::deque<float> q[2];
    int len = 0;
    void set (Channels, int n) { len = n; flush (); }
    int delay () const { return len; }
    void flush () { for (auto& x : q) x.assign (len, 0); }
    void delay (DataType, int ch, AudioBuffer& out, const AudioBuffer& in,
                unsigned n, unsigned dst, unsigned src) {
        assert (n <= 8192 && len > 0);
        for (unsigned i = 0; i < n; ++i) {
            q[ch].push_back (in.at (src+i));
            out.at (dst+i) = q[ch].front (); q[ch].pop_front ();
        }
    }
};
struct Dummy {
    void reset () {} void start () {} void update () {}
    template <typename... Args> void run (Args...) { assert(false); }
};
namespace PBD { struct Mutex {
    enum Kind { TryLock };
    struct Lock { Lock (int, Kind) {} bool locked () { return true; } };
};
}
struct PluginInsert {
    using Plugins = std::vector<std::shared_ptr<Plug>>;
    Session& _session;
    Route* route;
    Channels _configured_out;
    Plugins _plugins;
    std::unique_ptr<FixedDelay> _vsx_export_delay;
    FixedDelay _delaybuffers;
    bool _pending_active = true, _active = true;
    int latency = 0, automation = 0;
    std::atomic<int> _stat_reset{0}, _flush{0};
    Dummy _timing_stats, *_sidechain = nullptr;
    PluginInsert (Session& s, PluginInfo info) : _session(s), route(s.master_ptr()) {
        _plugins.push_back(std::make_shared<Plug>(Plug{std::make_shared<PluginInfo>(info)}));
    }
    int control_lock () { return 0; }
    bool check_active () { return (_active = _pending_active); }
    int effective_latency () { return latency; }
    Route* owner () const { return route; }
    void automation_run (samplepos_t, pframes_t, bool) { ++automation; }
    void bypass (BufferSet&, pframes_t) {}
    void automate_and_run (BufferSet& b, samplepos_t, samplepos_t, double, pframes_t) {
        for (auto& channel : b.audio) for (float& s : channel) s *= 3;
    }
    template <typename... Args> void connect_and_run (Args...) { assert(false); }
    void run (BufferSet&, samplepos_t, samplepos_t, double, pframes_t, bool);
    void prepare_master_export ();
    bool bypass_vsx_for_export () const;
    void delay_export_audio (BufferSet&, pframes_t);
};
"""
for fn in ('prepare_master_export', 'bypass_vsx_for_export', 'delay_export_audio', 'run'):
    cpp += extract(insert, rf'^(?:bool|void)\nPluginInsert::{fn} \(.*?^\}}') + '\n'
extract(export, r'_master_out->foreach_processor .*?insert->prepare_master_export \(\);')
cpp += 'template<class F> void render (Session& s, F fn) { bool& _rendering_export = s._rendering_export;\n'
cpp += extract(export, r'PBD::Unwinder<bool> rendering .*?;')
cpp += r"""
    fn ();
}
int main () {
    using namespace ARDOUR;
    Session session;
    Route other;
    for (auto type : {AudioUnit, VST3}) {
        for (const char* maker : {"Steven Slate", "Steven Slate Audio"}) {
            PluginInsert fx (session, {type, "VSX", maker});
            fx.prepare_master_export ();
            BufferSet a(8);
            fx.run (a,0,8,1,8,true); assert(a.audio[0][0] == 3);
            try {
                render (session, [&] {
                    fx.run (a,0,8,1,8,true);
                    assert (a.audio[0][0] == 3 && fx.automation == 1 && fx._pending_active);
                    throw 1; // interrupted bounce
                });
            } catch (int) {}
            fx.run (a,0,8,1,8,true); assert (a.audio[0][0] == 9);
            fx.route = &other;
            render (session, [&] { assert (!fx.bypass_vsx_for_export ()); });
            fx.route = session.master_ptr ();
            fx.latency = 7;
            for (int range = 0; range < 2; ++range) {
                fx.prepare_master_export ();
                render (session, [&] {
                    BufferSet b(10003);
                    fx.run (b,0,10003,1,10003,true);
                    for (int c = 0; c < 2; ++c)
                        for (int i = 0; i < 10003; ++i)
                            assert (b.audio[c][i] == (i < 7 ? 0 : c + 1));
                    BufferSet next(2);
                    next.audio[0][0] = 42;
                    fx.run (next,10003,10005,1,2,true);
                    assert (next.audio[0][0] == 1 && next.audio[1][1] == 2);
                });
            }
            fx._pending_active = false;
            fx.prepare_master_export ();
            render (session, [&] { fx.run (a,0,8,1,8,true); });
            fx.run (a,0,8,1,8,true);
            assert (!fx._pending_active && a.audio[0][0] == 9);
        }
    }
    for (auto info : std::vector<PluginInfo>{{VST3,"LANDR Mastering","LANDR"},
                 {Other,"VSX","Steven Slate"}, {VST3,"VSX","Other maker"},
                 {AudioUnit,"VSX Meter","Steven Slate"}, {AudioUnit,"ACE Amplifier","Ardour"}}) {
        PluginInsert fx (session, info);
        fx.prepare_master_export ();
        BufferSet b(1);
        render (session, [&] { fx.run (b,0,1,1,1,true); });
        assert(b.audio[0][0] == 3);
    }
}
"""
with tempfile.TemporaryDirectory() as tmp:
    binary = str(Path(tmp) / 'vsx_export')
    subprocess.run(shlex.split(os.environ.get('CXX', 'c++')) +
                   ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-x', 'c++', '-', '-o', binary],
                   input=cpp, text=True, check=True)
    subprocess.run([binary], check=True)
print('VSX export bypass checks passed.')
