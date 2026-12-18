#!/usr/bin/env python3
"""Check Freeze and Unfreeze transactions against an in-memory audio track."""
import os
import shlex
import subprocess
import tempfile
from pathlib import Path
src = (Path(__file__).resolve().parents[3] / 'libs/ardour/audio_track.cc').read_text()
command = src[src.index('class AudioTrack::FreezeCommand'):src.index('void\nAudioTrack::freeze_me')]
test = r'''
#include <cassert>
#include <vector>
#include <functional>
#include <memory>
#include <map>
#include <string>
#define _(s) s
struct XMLNode {XMLNode(const char*){} XMLNode(bool a) : active(a){} bool active = false;};
namespace PBD {
using ID=int;
struct Command {
 explicit Command(std::string const& n): _name(n) {}
 virtual ~Command() {}
 virtual void undo()=0;
 virtual void operator()()=0;
 virtual XMLNode& get_state() const =0;
 void drop_references(){}
 std::string name(){return _name;}
 std::string _name;
};
}
struct Controllable { enum { NoGroup }; };
enum AutoState {Off, Play};
enum class DataType { AUDIO };
struct Processor {
 bool a = true;
 bool active() const {return a;}
 void activate(){a=true;}
 void deactivate(){a=false;}
};
struct Playlist {
 explicit Playlist(int i):identifier(i){}
 int id(){return identifier;}
 void use(){++uses;}
 void release(){--uses;assert(uses>=0);}
 int identifier, uses=0;
};
struct Route { virtual ~Route() {} };
struct Session {
 std::map<int,std::shared_ptr<Playlist>> pls;
 std::shared_ptr<Route> track;
 std::vector<std::unique_ptr<PBD::Command>> history;
 std::shared_ptr<Route> route_by_id(int i){assert(i==1);return track;}
 std::shared_ptr<Playlist> by_id(int i){return pls[i];}
 bool actively_recording(){return false;}
 Session* playlists(){return this;}
 void begin_reversible_command(std::string const&){}
 void commit_reversible_command(PBD::Command* c){history.emplace_back(c);}
 void set_dirty(){}
};
struct Control {
 double v=.56; AutoState as=Play;
 double get_value(){return v;}
 void set_value(double val,int){v=val;}
 AutoState automation_state(){return as;}
 void set_automation_state(AutoState a){as=a;}
};
struct Writer {
 bool armed=true;
 bool record_enabled(){return armed;}
 void set_record_enabled(bool a){armed=a;}
};
struct Track : Route {
 enum FreezeState {NoFreeze,Frozen,UnFrozen};
 protected:
 struct FreezeRecordProcessorInfo{
   FreezeRecordProcessorInfo(XMLNode& s,std::shared_ptr<Processor> p):state(s),processor(p){}
   XMLNode state;
   std::shared_ptr<Processor> processor;
   int id;
 };
 struct FreezeRecord {
   std::shared_ptr<Playlist> playlist;
   std::vector<FreezeRecordProcessorInfo*> processor_info;
   FreezeState state=NoFreeze;
   ~FreezeRecord(){for(auto* p:processor_info)delete p;}
 } _freeze_record;
 Writer writer;
 Writer* _disk_writer=&writer;
};
struct AudioTrack : Track {
 Session& _session;
 int renders=0;
 bool bypass=false, previous=false;
 Control gain;
 std::shared_ptr<Playlist> pl;
 std::shared_ptr<Processor> proc = std::make_shared<Processor>();
 explicit AudioTrack(Session& s):_session(s),pl(s.pls[1]){}
 int id(){return 1;}
 Session& session(){return _session;}
 bool fx_bypassed(){return bypass;}
 void set_fx_bypassed(bool x){
   if (bypass==x) return;
   bypass=x;
   if(x){previous=proc->a;proc->a=false;}else{proc->a=previous;}
 }
 Control* gain_control(){return &gain;}
 void FreezeChange(){}
 FreezeState freeze_state(){return _freeze_record.state;}
 std::shared_ptr<Processor> processor_by_id(int i){assert(i==10);return proc;}
 std::shared_ptr<Playlist> playlist(){return pl;}
 int use_playlist(DataType,std::shared_ptr<Playlist> p,bool){pl=p;return 0;}
 void freeze(){
  assert(!bypass);
  ++renders;
  auto& r=_freeze_record;
  r.state=Frozen;
  r.playlist=pl;
  pl->use();
  pl=_session.pls[2];
  XMLNode saved(proc->active());
  auto* info=new FreezeRecordProcessorInfo(saved,proc);
  info->id=10;
  r.processor_info.push_back(info);
  proc->deactivate();
  gain.v=1;gain.as=Off;writer.armed=false;
 }
 bool armed(){return writer.armed;}
 void unfreeze(){
  auto& r=_freeze_record;
  assert(r.state==Frozen);
  pl=r.playlist;
  pl->release();
  r.playlist.reset();
  for(auto* i:r.processor_info){proc->a=i->state.active;delete i;}
  r.processor_info.clear();
  r.state=UnFrozen;gain.v=.56;gain.as=Play;
 }
 void edit_freeze(std::function<void()>const&);
 private:
 class FreezeCommand;
};
''' + command + r'''
int main(){
 for(bool bypass:{false,true}){
  Session s;
  auto original=s.pls[1]=std::make_shared<Playlist>(1);
  auto rendered=s.pls[2]=std::make_shared<Playlist>(2);
  auto t=std::make_shared<AudioTrack>(s);
  s.track=t;
  t->set_fx_bypassed(bypass);
  t->edit_freeze([]{});
  assert(s.history.empty()&&t->fx_bypassed()==bypass);
  t->edit_freeze([&]{t->freeze();});
  auto frozen=[&]{
    assert(t->playlist()==rendered&&t->freeze_state()==Track::Frozen);
    assert(t->renders==1&&original->uses==1&&!t->proc->a&&!t->armed());
    assert(t->gain.as==Off&&t->gain.v==1);
  };
  frozen();
  assert(s.history.size()==1);
  for(int i=0;i<4;++i){
    s.history[0]->undo();
    assert(t->playlist()==original&&t->freeze_state()==Track::NoFreeze&&original->uses==0&&t->armed());
    assert(t->fx_bypassed()==bypass&&t->proc->a!=bypass&&t->gain.as==Play&&t->gain.v==.56);
    (*s.history[0])();
    frozen();
  }
  t->edit_freeze([&]{t->unfreeze();});
  assert(s.history.size()==2);
  for(int i=0;i<4;++i){
    s.history[1]->undo();frozen();
    (*s.history[1])();
    assert(t->playlist()==original&&original->uses==0&&t->proc->a&&t->freeze_state()==Track::UnFrozen);
  }
  s.track.reset();
  s.history[1]->undo();
  assert(t->playlist()==original&&t->renders==1);
 }
}
'''

with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / 'freeze_undo')
    subprocess.run(shlex.split(os.environ.get('CXX', 'c++')) +
                   ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-x', 'c++', '-', '-o', exe],
                   input=test, text=True, check=True)
    subprocess.run([exe], check=True)
print('Freeze and Unfreeze undo checks passed.')
