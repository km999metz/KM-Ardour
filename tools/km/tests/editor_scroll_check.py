#!/usr/bin/env python3
"""Exercise the production Editor vertical-scroll methods without a GUI.

The method bodies are read from the working tree (or --revision) and compiled
unchanged. Only GTK adjustment and track geometry dependencies are replaced by
small fixtures. This catches the frozen-Master no-progress regression; it is
not a native GTK, macOS gesture, rendering, or application-launch test.
"""
import argparse
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[3]
METHODS = {
    "gtk2_ardour/editor_ops.cc": [
        "scroll_tracks_down", "scroll_tracks_up", "scroll_tracks_down_line",
        "scroll_tracks_up_line", "select_topmost_track", "scroll_down_one_track",
        "scroll_up_one_track",
    ],
    "gtk2_ardour/editor_canvas.cc": ["ensure_time_axis_view_is_visible"],
}


def method(source, name):
    """Copy one complete definition, using the next unindented closing brace."""
    match = re.search(r"^(?:void|bool)\nEditor::" + re.escape(name)
                      + r"\s*\([^\n]*\)\n\{.*?^\}", source, re.M | re.S)
    if not match:
        raise RuntimeError("Cannot locate production definition: " + name)
    return match.group(0)


FIXTURES = r'''
#include <algorithm>
#include <cassert>
#include <cmath>
#include <iostream>
#include <list>
#include <memory>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

struct Adjustment {
    double value = 0, upper = 0, page = 180;
    double get_value () const { return value; }
    double get_upper () const { return upper; }
    double get_page_size () const { return page; }
    void set_value (double v) { value = std::max (0.0, std::min (v, upper - page)); }
};

struct TimeAxisView {
    typedef std::vector<std::shared_ptr<TimeAxisView> > Children;
    double y = 0, height;
    bool invisible = false;
    Children children;
    explicit TimeAxisView (double h) : height (h) {}
    bool hidden () const { return invisible; }
    double y_position () const { return y; }
    double effective_height () const {
        double h = height;
        for (auto const& c : children) if (!c->hidden ()) h += c->effective_height ();
        return h;
    }
    Children get_child_list () const { return children; }
    // Same half-open row bounds and recursive child lookup as TimeAxisView.
    std::pair<TimeAxisView*, double> covers_y_position (double pos) const {
        if (hidden ()) return {nullptr, 0};
        if (y <= pos && pos < y + height) return {const_cast<TimeAxisView*> (this), 0};
        for (auto const& c : children) {
            auto found = c->covers_y_position (pos);
            if (found.first) return found;
        }
        return {nullptr, 0};
    }
};

typedef std::list<TimeAxisView*> TrackViewList;
struct Selection {
    TimeAxisView* selected = nullptr;
    void set (TimeAxisView* t) { selected = t; }
};

struct Editor {
    Adjustment vertical_adjustment;
    TrackViewList track_views;
    int _pinned_master_height = 0;
    double _visible_canvas_height = 0;
    Selection selected;
    Selection* selection = &selected;
    bool process_redisplay_track_views () { return false; }
    void reset_y_origin (double y) { vertical_adjustment.set_value (y); }
    void scroll_tracks_down ();
    void scroll_tracks_up ();
    void scroll_tracks_down_line ();
    void scroll_tracks_up_line ();
    void select_topmost_track ();
    bool scroll_down_one_track (bool skip_child_views = false);
    bool scroll_up_one_track (bool skip_child_views = false);
    void ensure_time_axis_view_is_visible (TimeAxisView const&, bool);
};

struct Fixture {
    Editor editor;
    std::vector<std::shared_ptr<TimeAxisView> > rows;
    explicit Fixture (int master_height, bool frozen) {
        for (double h : {double (master_height), 100., 140., 60., 200., 400.}) {
            rows.emplace_back (new TimeAxisView (h));
            editor.track_views.push_back (rows.back ().get ());
        }
        editor._pinned_master_height = frozen ? master_height : 0;
        layout ();
    }
    void child (unsigned parent, double height) {
        rows.at (parent)->children.emplace_back (new TimeAxisView (height));
        layout ();
    }
    void layout () {
        double y = 0;
        for (auto const& row : rows) {
            row->y = y;
            if (row->hidden ()) continue;
            y += row->height;
            for (auto const& c : row->children) {
                c->y = y;
                if (!c->hidden ()) y += c->height;
            }
        }
        editor.vertical_adjustment.upper = y - editor._pinned_master_height;
        // Rulers and the frozen header are outside the scrolling page.
        editor._visible_canvas_height = editor.vertical_adjustment.page + 40
                                      + editor._pinned_master_height;
    }
};

static int checks = 0;
static void expect (bool condition, std::string const& label) {
    ++checks;
    if (!condition) throw std::runtime_error (label);
}
static void position (Editor const& e, double expected, std::string const& label) {
    expect (std::abs (e.vertical_adjustment.get_value () - expected) < .001,
            label + ": expected " + std::to_string (expected)
            + ", got " + std::to_string (e.vertical_adjustment.get_value ()));
}
'''


CHECKS = r'''
int main () {
    try {
        for (int height : {80, 140}) {
            for (bool frozen : {true, false}) {
                Fixture f (height, frozen);
                Editor& e = f.editor;
                e.select_topmost_track ();
                const bool selected_first = e.selected.selected == f.rows[frozen ? 1 : 0].get ();
                e.scroll_down_one_track ();
                position (e, frozen ? 100 : height, "First downward gesture must move");
                expect (selected_first, "Select the first row in the scrolling viewport");
                e.scroll_down_one_track ();
                position (e, frozen ? 240 : height + 100, "Repeated downward gesture");
                e.select_topmost_track ();
                expect (e.selected.selected == f.rows[frozen ? 3 : 2].get (),
                        "Selection follows visible rows after scrolling");
                e.scroll_up_one_track ();
                position (e, frozen ? 100 : height, "Upward gesture reverses one row");
                e.scroll_up_one_track ();
                position (e, 0, "Repeated upward gestures return to start");
                if (frozen) {
                    e.vertical_adjustment.set_value (25);
                    e.ensure_time_axis_view_is_visible (*f.rows[0], false);
                    position (e, 25, "Selecting frozen Master preserves ordinary-track scroll");
                    e.ensure_time_axis_view_is_visible (*f.rows[0], true);
                    position (e, 25, "Already visible frozen Master never repositions tracks");
                    e.scroll_up_one_track ();
                    position (e, 0, "Partial first row returns to start");
                }
                const double limit = e.vertical_adjustment.get_upper ()
                                   - e.vertical_adjustment.get_page_size ();
                e.vertical_adjustment.set_value (limit - 10);
                e.scroll_tracks_down ();
                position (e, limit, "Page down reaches the last visible row");
                e.scroll_tracks_down ();
                position (e, limit, "Page down stops at bottom");
                e.vertical_adjustment.set_value (limit - 10);
                e.scroll_tracks_down_line ();
                position (e, limit, "Line down uses scrolling page bounds");
                e.scroll_tracks_up_line ();
                position (e, limit - 60, "Line up remains available");
                e.vertical_adjustment.set_value (10);
                e.scroll_tracks_up ();
                position (e, 0, "Page up stops at beginning");
            }

            Fixture master_lanes (height, true);
            master_lanes.child (0, 40);
            master_lanes.child (0, 30);
            Editor& m = master_lanes.editor;
            for (double target : {40., 70., 170.}) {
                m.scroll_down_one_track ();
                position (m, target, "Master automation lanes scroll below frozen row");
            }
            for (double target : {70., 40., 0.}) {
                m.scroll_up_one_track ();
                position (m, target, "Master automation lanes scroll back to start");
            }
            m.scroll_down_one_track (true);
            position (m, 70, "Skip automation lands on first ordinary track");
            m.scroll_up_one_track (true);
            position (m, 0, "Skip automation returns to top");

            Fixture track_lanes (height, true);
            track_lanes.child (1, 30);
            track_lanes.child (1, 50);
            Editor& t = track_lanes.editor;
            for (double target : {100., 130., 180.}) {
                t.scroll_down_one_track ();
                position (t, target, "Ordinary track automation progresses");
            }
            for (double target : {130., 100., 0.}) {
                t.scroll_up_one_track ();
                position (t, target, "Ordinary automation returns to track");
            }
        }
        Fixture hidden (80, true);
        hidden.rows[2]->invisible = true;
        hidden.layout ();
        hidden.editor.scroll_down_one_track ();
        position (hidden.editor, 100, "Hidden row is skipped going down");
        hidden.editor.scroll_up_one_track ();
        position (hidden.editor, 0, "Hidden row is skipped going up");
        std::cout << "PASS: " << checks << " production vertical-scroll checks\n";
    } catch (std::exception const& error) {
        std::cerr << "FAIL: " << error.what () << '\n';
        return 1;
    }
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", help="Read production methods at a git revision")
    parser.add_argument("--cxx", default=os.environ.get("CXX", "c++"))
    args = parser.parse_args()
    definitions = []
    for path, names in METHODS.items():
        source = (subprocess.check_output(["git", "show", args.revision + ":" + path],
                                         cwd=ROOT, text=True) if args.revision
                  else (ROOT / path).read_text())
        definitions.extend(method(source, name) for name in names)
    with tempfile.TemporaryDirectory(prefix="km-editor-scroll-") as directory:
        source = Path(directory) / "check.cc"
        binary = Path(directory) / "check"
        source.write_text(FIXTURES + "\n" + "\n\n".join(definitions) + "\n" + CHECKS)
        subprocess.run(shlex.split(args.cxx) + ["-std=c++11", "-Wall", "-Wextra",
                                              str(source), "-o", str(binary)], check=True)
        return subprocess.run([str(binary)], check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
