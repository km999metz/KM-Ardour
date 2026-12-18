#!/usr/bin/env python3
"""Compile clip edit paths with an in-memory history and no GTK dialogs."""
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile


root = Path(__file__).resolve().parents[3]
audio = (root / "libs/ardour/audioregion.cc").read_text()
editor = (root / "gtk2_ardour/editor_ops.cc").read_text()


def method(source, name):
    return re.search(r'^(?:void|PBD::Command\*)\n' + name + r'\s*\(.*?^\}', source, re.M | re.S)[0]


fixture = r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <list>
#include <memory>
#include <string>
#include <vector>
#define _(s) s
using samplepos_t = int64_t;
using sampleoffset_t = int64_t;
using AnalysisFeatureList = std::list<samplepos_t>;
struct XMLNode { XMLNode (const char*) {} };
namespace PBD {
struct Command {
    virtual ~Command () = default;
    virtual void operator() () = 0;
    virtual void undo () = 0;
    virtual XMLNode& get_state () const { return *new XMLNode (""); }
    void drop_references () {}
};
}
struct PropertyChange { PropertyChange (int) {} };
namespace Properties { const int valid_transients = 1; }
struct Region : std::enable_shared_from_this<Region> {
    virtual ~Region () = default;
    std::string label, tag, previous_label, previous_tag;
    std::string name () { return label; }
    bool set_name (std::string s) { if (s == "/") return false; label = s; return true; }
    std::string tags () { return tag; }
    void set_tags (std::string t) { tag = t; }
    void clear_changes () { previous_label = label; previous_tag = tag; }
protected:
    AnalysisFeatureList _user_transients, _onsets;
    bool _valid_transients = false;
    samplepos_t _transient_user_start = 0;
};
struct AudioRegion : Region {
    enum class TransientEdit { Place, Move, Remove };
    PBD::Command* edit_transient (TransientEdit, samplepos_t, samplepos_t = 0);
    void add_transient (samplepos_t);
    void remove_transient (samplepos_t);
    void update_transient (samplepos_t, samplepos_t);
    int start = 10;
    int position_sample () const { return 100; }
    int first_sample () const { return 100; }
    int last_sample () const { return 200; }
    int start_sample () const { return start; }
    void send_change (PropertyChange) {}
    AnalysisFeatureList& points () { return _user_transients; }
    AnalysisFeatureList& onsets () { return _onsets; }
    bool valid () { return _valid_transients; }
    int origin () { return _transient_user_start; }
};
"""
for name in ("edit_transient", "add_transient", "remove_transient", "update_transient"):
    fixture += method(audio, "AudioRegion::" + name) + "\n"

fixture += r"""
struct StatefulDiffCommand : PBD::Command {
    std::shared_ptr<Region> r;
    std::string label, tag;
    StatefulDiffCommand (std::shared_ptr<Region> r)
        : r (r), label (r->previous_label), tag (r->previous_tag) {}
    void undo () override { (*this) (); }
    void operator() () override { label.swap (r->label); tag.swap (r->tag); }
};
struct ArdourMessageDialog { ArdourMessageDialog (const char*) {} void run () {} };
struct Editor {
    Editor* _session = this;
    Editor* _regions = this;
    bool pending = false;
    int commits = 0;
    std::vector<std::unique_ptr<PBD::Command>> transaction;
    void redisplay () {}
    void set_dirty () {}
    void begin_reversible_command (const char*) { assert (!pending); pending = true; transaction.clear (); }
    void add_command (PBD::Command* c) { assert (pending); transaction.emplace_back (c); }
    void abort_reversible_command () { assert (pending); pending = false; transaction.clear (); }
    void commit_reversible_command () {
        assert (pending); pending = false; if (!transaction.empty ()) ++commits;
    }
    void undo () { for (auto c = transaction.rbegin (); c != transaction.rend (); ++c) (*c)->undo (); }
    void redo () { for (auto& c : transaction) (*c) (); }
    void rename (std::shared_ptr<Region> region, std::string str) {
"""
fixture += method(editor, 'Editor::rename_region').split('strip_whitespace_edges (str);')[1]
fixture += '\nvoid tag (std::list<std::shared_ptr<Region>> regions, std::string tagstr) {\n'
fixture += method(editor, 'Editor::tag_regions').split('strip_whitespace_edges (tagstr);')[1]
fixture += r"""
};
int main () {
    Editor ui;
    auto a = std::make_shared<AudioRegion> ();
    auto b = std::make_shared<Region> ();
    a->label = "voice"; b->tag = "old";
    ui.rename (a, "/"); ui.rename (a, "voice"); ui.rename (a, "");
    assert (!ui.pending && ui.commits == 0);
    ui.rename (a, "lead");
    assert (ui.commits == 1 && a->label == "lead");
    ui.undo (); assert (a->label == "voice");
    ui.redo (); assert (a->label == "lead");
    ui.tag ({a, b, a}, "good");
    assert (ui.commits == 2 && ui.transaction.size () == 2);
    ui.undo (); assert (a->tag.empty () && b->tag == "old");
    ui.redo (); assert (a->tag == "good" && b->tag == "good");
    ui.tag ({a, b}, "good"); assert (!ui.pending && ui.commits == 2);

    using Edit = AudioRegion::TransientEdit;
    using Tx = std::unique_ptr<PBD::Command>;
    assert (!a->edit_transient (Edit::Place, 99));
    Tx one (a->edit_transient (Edit::Place, 110));
    assert (one && a->points ().front () == 10);
    assert (!a->edit_transient (Edit::Place, 110));
    one->undo (); assert (a->points ().empty () && !a->valid ());
    (*one) (); assert (a->valid () && a->origin () == 10);
    a->start = 0; // extend to the left, placing earlier than the old origin
    Tx two (a->edit_transient (Edit::Place, 102));
    assert (two && a->origin () == 0 && a->points () == AnalysisFeatureList ({20, 2}));
    two->undo (); assert (a->origin () == 10 && a->points ().front () == 10);
    (*two) ();
    a->onsets () = {40};
    assert (!a->edit_transient (Edit::Move, 130, 150));
    Tx move (a->edit_transient (Edit::Move, 120, 130));
    assert (move && a->points ().front () == 30 && a->onsets ().front () == 40);
    move->undo (); assert (a->points ().front () == 20);
    (*move) (); assert (a->points ().front () == 30);
    Tx onset (a->edit_transient (Edit::Move, 140, 130));
    assert (onset && a->onsets ().front () == 30);
    Tx remove (a->edit_transient (Edit::Remove, 130));
    assert (remove && a->onsets ().empty () && a->points ().size () == 1);
    remove->undo (); assert (a->onsets ().front () == 30 && a->points ().front () == 30);
    onset->undo (); assert (a->onsets ().front () == 40);
    ui.transaction.clear (); std::weak_ptr<Region> weak = a; a.reset ();
    assert (!weak.lock ()); one->undo (); // no retained region or dangling pointer
}
"""
with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / 'clip_edit_undo')
    subprocess.run(shlex.split(os.environ.get('CXX', 'c++')) +
                   ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-x', 'c++', '-', '-o', exe],
                   input=fixture, text=True, check=True)
    subprocess.run([exe], check=True)
print('Clip name, tag and transient undo checks passed.')
