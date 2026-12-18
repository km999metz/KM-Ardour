#!/usr/bin/env python3
"""Exercise registration of mono regions without touching the media."""
import os
import shlex
from subprocess import run
import tempfile
from pathlib import Path
src = Path(__file__).resolve().parents[3]
ops = (src/'gtk2_ardour/editor_ops.cc').read_text()
rf = (src/'libs/ardour/region_factory.cc').read_text()
definition = (src/'libs/ardour/ardour/region_factory.h').read_text()
def pick(s,a,b):
    return s[s.index(a):s.index(b,s.index(a))]
for h in ['"editor_sources.h"', '"ardour/region_factory.h"', '"ardour/session.h"', '"pbd/stateful_diff_command.h"']:
    assert h in ops
pre = r'''
#include <cassert>
#include <iostream>
#include <vector>
#include <map>
#include <list>
#include <memory>
#include <string>
#include <mutex>
#include <cstdlib>
#define X_(x) x
#define _(x) x
using namespace std;
struct XMLNode { string name; explicit XMLNode(const string& n):name(n){} };
namespace PBD {
struct Command {
 virtual ~Command(){}
 virtual void operator()()=0;
 virtual void undo()=0;
 virtual void redo(){ (*this)(); }
 virtual XMLNode& get_state () const =0;
 void drop_references () {}
};
struct Mutex : std::mutex { using Lock=std::lock_guard<Mutex>; };
struct ID {
 int value;
 explicit ID(int v=0):value(v){}
 bool operator==(const ID& o) const {return value==o.value;}
 bool operator<(const ID& o) const {return value<o.value;}
};
}
using namespace PBD;
namespace ARDOUR {
struct Region {
 ID uid; string label;
 bool detached=true,whole=true;
 vector<int> src,msrc;
 Region(int id,string n,vector<int> in):uid(id),label(n),src(in),msrc(in){}
 const ID& id() const {return uid;}
 const string& name() const {return label;}
 bool whole_file() const {return whole;}
 bool playlist() const {return !detached;}
 const vector<int>& sources() const {return src;}
 const vector<int>& master_sources() const {return msrc;}
 void separate_by_channel(vector<shared_ptr<Region>>& v) const;
};
struct RegionFactory {
 using RegionMap=map<ID,shared_ptr<Region>>;
 inline static RegionMap region_map;
 inline static PBD::Mutex region_map_lock,region_name_maps_mutex;
 inline static map<string,PBD::ID> region_name_map;
 inline static map<string,uint32_t> region_name_number_map;
 inline static int sequence=100,nconnections=0;
 static void add_to_region_name_maps (std::shared_ptr<Region>);
 static void update_region_name_number_map (std::shared_ptr<Region>);
 static void register_new (shared_ptr<Region> r) {region_map.emplace(r->id(),r);add_to_region_name_maps(r);nconnections++;}
'''
pre+=next(l for l in definition.splitlines() if 'km_register_mono_region (' in l)
pre+=r'''
};
void Region::separate_by_channel(vector<shared_ptr<Region>>& v) const{
 if (src.size()<2) return;
 for (int channel :src) {
  auto c = make_shared<Region>(++RegionFactory::sequence,label+"-"+to_string(channel),vector<int>{channel});
  RegionFactory::register_new(c);
  v.push_back(c);
 }
}
struct Session {
 int dirty=0,added=0,depth=0,commits=0;
 void begin_reversible_command(string name){assert(depth==0);assert(name=="Make Mono Regions");depth++;}
 unique_ptr<Command> cmd;
 void commit_reversible_command(Command* c){assert(depth==1);depth--;commits++;cmd.reset(c);added++;}
 void set_dirty(){dirty++;}
};
}
using namespace ARDOUR;
struct EditorSources {int redraw=0;void redisplay(){++redraw;}};
struct RegionView {shared_ptr<Region> value;shared_ptr<Region> region(){return value;}};
struct RegionSelection : list<RegionView*>{};
struct Editor {
 Session* _session=nullptr;EditorSources* _sources=nullptr;RegionSelection rs;
 RegionSelection get_regions_from_selection_and_entered(){return rs;}
 void split_multichannel_region();
};
'''
pre+=pick(rf,'void\nRegionFactory::add_to_region_name_maps','/** Account for a region rename')
pre+=pick(rf,'void\nRegionFactory::update_region_name_number_map','void\nRegionFactory::region_changed')
pre+=pick(rf,'bool\nRegionFactory::km_register_mono_region','std::shared_ptr<Region>\nRegionFactory::region_by_id')
pre+=pick(ops,'namespace {\n\n/* Make Mono Regions','void\nEditor::new_region_from_selection')
pre+=r'''
int main(){
 Session s; EditorSources src; Editor e; e.split_multichannel_region();
 e._session=&s;e.split_multichannel_region();
 e._sources=&src;e.split_multichannel_region();
 assert(s.commits==0&&s.dirty==0&&s.added==0);
 auto stereo=make_shared<Region>(1,"two",vector<int>{11,12});
 auto multi=make_shared<Region>(2,"four",vector<int>{21,22,23,24});
 auto mono=make_shared<Region>(3,"one",vector<int>{31});
 for (auto r:{stereo,multi,mono}) {r->detached=false; r->whole=false; RegionFactory::register_new(r);}
 RegionView a{stereo},b{multi},c{mono};e.rs.push_back(&c);e.split_multichannel_region();
 assert(s.commits==0&&s.dirty==0&&s.added==0&&s.depth==0);
 e.rs.push_back(&a);e.rs.push_back(&b);e.split_multichannel_region();
 assert(s.commits==1&&s.dirty==1&&s.added==1&&s.depth==0);
 unique_ptr<XMLNode> state(&s.cmd->get_state());
 assert(state->name=="KMMonoRegionsSessionOnly");
 using F=RegionFactory;
 auto& regions=F::region_map;
 assert(regions.size()==9);
 auto const initial=regions;
 auto const names=F::region_name_map;
 auto const connections=F::nconnections;
 for (int i=1;i<=100;++i){
  s.cmd->undo();assert(regions.size()==3);
  assert(regions.at(ID(1))==stereo&&regions.at(ID(2))==multi&&regions.at(ID(3))==mono);
  assert(stereo->src==vector<int>({11,12})&&multi->src==vector<int>({21,22,23,24}));
  assert(F::region_name_map.size()==3);
  s.cmd->undo();
  s.cmd->redo();s.cmd->redo();
  assert(regions==initial&&names==F::region_name_map&&F::nconnections==connections);
  assert(src.redraw==2*i&&s.dirty==2*i+1);
 }
 auto guarded=regions.at(ID(101)); guarded->detached=false;
 s.cmd->undo();assert(regions.size()==4&&regions.at(ID(101))==guarded);
 guarded->detached=true;
 initial.at(ID(102))->src.clear();
 initial.at(ID(103))->msrc.clear();
 initial.at(ID(104))->whole=false;
 auto other=make_shared<Region>(105,"unrelated",vector<int>{567});
 F::register_new(other);
 s.cmd->redo();assert(regions.size()==6&&regions.at(ID(105))==other);
 assert(regions.at(ID(106))==initial.at(ID(106)));
 s.cmd->undo();assert(regions.size()==4&&regions.at(ID(105))==other);
 s.cmd.reset();
 assert(stereo->src.size()==2&&multi->src.size()==4);
 cout<<"PASS: initial/no-op; one command for stereo+4ch+mono; 100 undo/redo loops incl duplicate dispatch; IDs, names, media, connection count, dirty/redraw; deletion, reuse, collision and lifetime guards.\n";
}
'''

with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / 'mono_regions')
    run(shlex.split(os.environ.get('CXX', 'c++')) +
        ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-x', 'c++', '-', '-o', exe],
        input=pre, text=True, check=True)
    run([exe], check=True)
