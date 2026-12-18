#!/usr/bin/env python3
"""Check all four menu nudges against a minimal playlist and undo stack."""

from pathlib import Path
import os
import re
import shlex
import subprocess
import tempfile

root = Path(__file__).resolve().parents[3]


def method(file, pattern):
    match = re.search(pattern, (root / file).read_text(), re.M | re.S)
    if not match:
        raise RuntimeError(f'Missing method {pattern} in {file}')
    return match[0]


cpp = r"""
#include <algorithm>
#include <cassert>
#include <string>
#include <vector>
#include <memory>
using namespace std;
#define _(s) (s)
namespace PBD {
"""
cpp += method('libs/pbd/pbd/unwind.h', r'template <typename T>\nclass [^\n]*Unwinder .*?^\};')
cpp += r"""
}
namespace ARDOUR { enum Mode {Slide, Lock}; }
struct Settings {
    ARDOUR::Mode mode = ARDOUR::Slide;
    ARDOUR::Mode get_edit_mode() {return mode;}
} settings, *Config = &settings;
enum Domain {Audio, Beats};
struct timecnt_t {
    int n=0;
    bool is_zero() const {return n==0;}
};
struct timepos_t {
    Domain dom; int n;
    explicit timepos_t(Domain d=Audio, int t=0):dom(d),n(t){}
    Domain time_domain() const {return dom;}
    static timepos_t max(Domain d) {return timepos_t(d,100000);}
    timepos_t earlier(timecnt_t dt) const {return timepos_t(dom,n-dt.n);}
    timepos_t operator+(timecnt_t dt) const {return timepos_t(dom,n+dt.n);}
    bool operator!=(timepos_t p) const {return p.n!=n||p.dom!=dom;}
    bool operator>=(timepos_t p) const {return n>=p.n;}
    bool operator>(timepos_t p) const {return n>p.n;}
    bool operator>(timecnt_t d) const {return n>d.n;}
};
struct Region {
    timepos_t pos, before;
    bool locked;
    Region(Domain domain,int n,bool lock=false):pos(domain,n),locked(lock){}
    timepos_t position() const {return pos;}
    timecnt_t length() const {return {3};}
    timepos_t nt_last() const {return pos+length();}
    bool can_move() const {return !locked;}
    void set_position(timepos_t);
};
struct Command {
    Region* region=nullptr;
    timepos_t from, to;
    Command()=default;
    Command(Region* r):region(r),from(r->before),to(r->pos){}
    void undo() {if(region) region->pos=from;}
    void redo() {if(region) region->pos=to;}
    virtual ~Command()=default;
};
struct Session {
    bool recording=false;
    vector<unique_ptr<Command>> pending, last;
    string name; int edits=0;
    void add_command(Command* c) {assert(recording); pending.emplace_back(c);}
    void add_commands(vector<Command*> cs) {for(auto c:cs)add_command(c);}
    bool collected_undo_commands() const {return !pending.empty();}
} session;
void Region::set_position(timepos_t p) {
    assert(!locked);
    session.add_command(new Command); // synchronous automation move
    pos=p;
}
using RegionList=vector<shared_ptr<Region>>;
struct Playlist {
    bool _nudging=false;
    RegionList regions;
    void notify_contents_changed(){assert(!_nudging);}
    void clear_changes(){}
    void clear_owned_changes(){for(auto r:regions)r->before=r->pos;}
    bool changed() const {return false;}
    void rdiff(vector<Command*>& cmds) {
        for(auto r:regions)if(r->before!=r->pos)cmds.push_back(new Command(r.get()));
    }
    void nudge_after(timepos_t const&,timecnt_t const&,bool);
};
struct RegionWriteLock {
    Playlist* pl;
    explicit RegionWriteLock(Playlist* p):pl(p){}
    ~RegionWriteLock(){assert(!pl->_nudging);}
    struct {void add(shared_ptr<Region>){}} thawlist;
};
struct StatefulDiffCommand : Command {explicit StatefulDiffCommand(shared_ptr<Playlist>){}};
struct View {shared_ptr<Playlist> pl; shared_ptr<Playlist> playlist(){return pl;}};
struct TrackViewList:vector<View*> {
    bool contains(View* t) const {return find(begin(),end(),t)!=end();}
    TrackViewList filter_to_unique_playlists(){
        TrackViewList result;
        for(auto t:*this)if(none_of(result.begin(),result.end(),[&](View* v){return v->pl==t->pl;}))result.push_back(t);
        return result;
    }
};
struct Selection {TrackViewList tracks;} sel;
struct Editor {
    Session* _session=&session;
    Selection* selection=&sel;
    View* clicked_routeview=nullptr;
    int step=5;
    enum {EDIT_IGNORE_NONE};
    timepos_t get_preferred_edit_position(int,bool context){assert(context);return timepos_t(Audio,10);}
    timecnt_t get_nudge_distance(timepos_t,timecnt_t&){return {step};}
    void begin_reversible_command(string n){assert(!session.recording);session.recording=true;session.name=n;}
    void commit_reversible_command(){
        assert(session.recording && session.collected_undo_commands());
        session.last=move(session.pending);session.pending.clear();++session.edits;session.recording=false;
    }
    void abort_reversible_command(){assert(session.recording && !session.collected_undo_commands());session.recording=false;}
    void nudge_track(bool,bool);
};
"""
cpp += method('libs/ardour/playlist.cc',r'^void\nPlaylist::nudge_after .*?^\}')+'\n'
cpp += method('gtk2_ardour/editor_ops.cc',r'^void\nEditor::nudge_track .*?^\}')+'\n'
cpp += r"""
int main(){
    Editor e;
    View a{make_shared<Playlist>()}, b{make_shared<Playlist>()}, shared{a.pl};
    auto first=make_shared<Region>(Beats,2), second=make_shared<Region>(Beats,10);
    auto locked=make_shared<Region>(Beats,12,true), audio=make_shared<Region>(Audio,20);
    a.pl->regions={first,second,locked}; b.pl->regions={audio};
    e.clicked_routeview=&a;
    for(bool after:{false,true})for(bool later:{false,true}){
        int before=session.edits;
        e.nudge_track(after,later);
        assert(session.edits==before+1 && !session.recording);
        assert(session.name==string("Nudge ")+(after?"Track After Edit Point ":"Entire Track ")+(later?"Later":"Earlier"));
        assert(first->pos.n==(after?2:later?7:0) && second->pos.n==(later?15:5));
        assert(locked->pos.n==12 && audio->pos.n==20);
        for(auto& c:session.last)c->undo();
        assert(first->pos.n==2 && second->pos.n==10 && first->pos.dom==Beats);
        for(auto& c:session.last)c->redo();
        assert(first->pos.n==(after?2:later?7:0) && second->pos.n==(later?15:5));
        for(auto& c:session.last)c->undo();
    }
    sel.tracks.push_back(&b); e.nudge_track(false,true);
    assert(audio->pos.n==20 && second->pos.n==15);
    sel.tracks.push_back(&a);sel.tracks.push_back(&shared);
    e.nudge_track(false,true); assert(session.edits==6 && audio->pos.n==25 && second->pos.n==20);
    for(auto& c:session.last)c->undo();
    assert(audio->pos.n==20 && second->pos.n==15);
    settings.mode=ARDOUR::Lock; e.nudge_track(false,true); settings.mode=ARDOUR::Slide;
    e.step=0; e.nudge_track(false,true); e.step=5;
    sel.tracks.clear(); a.pl->regions={locked}; e.nudge_track(false,true);
    a.pl->regions={first}; e.nudge_track(true,false);
    first->pos.n=0; e.nudge_track(false,false);
    a.pl->regions.clear(); e.nudge_track(false,true);
    assert(!a.pl->_nudging && session.edits==6 && !session.recording);
}
"""
with tempfile.TemporaryDirectory() as tmp:
    binary = str(Path(tmp) / 'track_nudge')
    subprocess.run(shlex.split(os.environ.get('CXX','c++')) +
                   ['-std=c++17','-Wall','-Wextra','-Werror','-x','c++','-','-o',binary],
                   input=cpp, text=True, check=True)
    subprocess.run([binary],check=True)
print('Track nudge and Undo/Redo checks passed.')
