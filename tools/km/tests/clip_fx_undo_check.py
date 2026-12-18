#!/usr/bin/env python3
"""Exercise plug-in chain edits, cross-clip moves and failed restoration."""
import os
import shlex
from subprocess import run
import tempfile
from pathlib import Path
s=(Path(__file__).resolve().parents[3] / 'gtk2_ardour/region_editor.cc').read_text()
command=s[s.index('class ClipFxCommand'):s.index('} // namespace',s.index('class ClipFxCommand'))]
code=r'''
#include <memory>
#include <list>
#include <map>
#include <vector>
#include <functional>
#include <cassert>
#include <string>
using namespace std;
struct XMLNode {XMLNode(const char*){} XMLNode(int i,int v):id(i),value(v){} int id;int value;};
struct Stateful {static const int current_state_version=1;};
namespace PBD {
using ID=int;
struct Command {
 string n;
 Command(string const& x):n(x){}
 virtual ~Command(){}
 virtual void undo()=0;
 virtual void operator()()=0;
 virtual XMLNode& get_state() const=0;
 string name()const{return n;}
 void drop_references(){}
};
}
struct Session {
 vector<unique_ptr<PBD::Command>> history;
 void begin_reversible_command(string const&){}
 void commit_reversible_command(PBD::Command* p){history.emplace_back(p);}
};
struct RegionFxPlugin {
 int uid, value; bool plugin()const{return true;}
 RegionFxPlugin(Session&, int id):uid(id),value(id*50){}
 int id()const{return uid;}
 XMLNode& get_state() const{return *new XMLNode(uid,value);}
 int set_state(XMLNode const& n,int){uid=n.id;value=n.value;return 0;}
};
struct Region {
 using RegionFxList = list<shared_ptr<RegionFxPlugin>>;
 Session& s;
 RegionFxList fx;
 int refuse=0;
 Region(Session& a): s(a){}
 Session& session(){return s;}
 int time_domain()const{return 1;}
 void foreach_plugin(function<void(weak_ptr<RegionFxPlugin>)> f){for(auto i:fx)f(i);}
 bool add_plugin(shared_ptr<RegionFxPlugin> p){if(p->id()==refuse)return false;fx.push_back(p);return true;}
 void remove_plugin(shared_ptr<RegionFxPlugin> p){fx.remove(p);}
 void reorder_plugins(RegionFxList const& other){fx=other;}
};
''' + command + r'''
int main(){
 Session s;auto a=make_shared<Region>(s),b=make_shared<Region>(s);
 auto one=make_shared<RegionFxPlugin>(s,1),two=make_shared<RegionFxPlugin>(s,2),three=make_shared<RegionFxPlugin>(s,3);
 a->fx={one};b->fx={three};
 auto e=make_unique<ClipFxCommand>(a,"no op");ClipFxCommand::commit(move(e));assert(s.history.empty());
 e=make_unique<ClipFxCommand>(a,"add");
 a->add_plugin(two);ClipFxCommand::commit(move(e));
 two->value=999;
 for(int i=0;i<4;++i){s.history[0]->undo();assert(a->fx.size()==1&&a->fx.front()==one);(*s.history[0])();assert(a->fx.size()==2&&a->fx.back()->value==999);}
 e=make_unique<ClipFxCommand>(a,"order");
 a->fx.reverse();ClipFxCommand::commit(move(e));
 s.history[1]->undo();assert(a->fx.front()==one);(*s.history[1])();assert(a->fx.back()==one);
 e=make_unique<ClipFxCommand>(b,"move");
 b->add_plugin(make_shared<RegionFxPlugin>(s,4));e->watch(a);
 e->removing(a->fx.front());a->fx.pop_front();ClipFxCommand::commit(move(e));
 a->refuse=2;s.history[2]->undo();assert(a->fx.size()==1&&b->fx.size()==2);a->refuse=0;
 for(int i=0;i<4;++i){s.history[2]->undo();assert(a->fx.front()->value==999&&a->fx.back()==one&&b->fx.size()==1);(*s.history[2])();assert(a->fx.size()==1&&b->fx.back()->id()==4);}
 e=make_unique<ClipFxCommand>(b,"delete");
 for(auto& p:b->fx)e->removing(p);
 b->fx.clear();ClipFxCommand::commit(move(e));b->refuse=4;
 s.history[3]->undo();assert(b->fx.empty());b->refuse=0;
 for(int i=0;i<4;++i){s.history[3]->undo();assert(b->fx.size()==2&&b->fx.front()->id()==3&&b->fx.back()->id()==4);(*s.history[3])();assert(b->fx.empty());}
 a.reset();s.history[2]->undo();assert(b->fx.empty());
}
'''

with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / 'clip_fx_undo')
    run(shlex.split(os.environ.get('CXX', 'c++')) +
        ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-x', 'c++', '-', '-o', exe],
        input=code, text=True, check=True)
    run([exe], check=True)
