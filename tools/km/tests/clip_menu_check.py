#!/usr/bin/env python3
"""Exercise the clip menu and action targets on repeated right-clicks."""
import os
import shlex
from subprocess import run
import tempfile
from pathlib import Path
import re
src=(Path(__file__).resolve().parents[3] / 'gtk2_ardour/editor.cc').read_text()
method=re.search(r'^void\nEditor::add_region_context_items .*?^\}',src,re.M|re.S)[0]
cpp=r"""
#include <memory>
#include <vector>
#include <functional>
#include <cassert>
#include <string>
using namespace std;
#define _(x) (x)
#define X_(x) (x)
#define EDIT_IGNORE_NONE 0
using timepos_t=int;
template<class T> using RefPtr=shared_ptr<T>;
struct Menu {};
namespace Gdk { struct Color {string value; explicit Color(string v):value(v){}}; }
namespace Gtk { enum { STATE_INSENSITIVE }; }
struct MenuItem {
    MenuItem(string n, bool = false): name(n){}
    string name;
    string disabled_color, tip;
    MenuItem* get_child(){return this;}
    void modify_fg(int state,Gdk::Color const& color){assert(state==Gtk::STATE_INSENSITIVE);disabled_color=color.value;}
    void set_tooltip_text(string t){tip=t;}
    Menu* sub=nullptr;
    function<void()> signal;
    void set_label(string n) {name=n;}
    void set_submenu(Menu& m){sub=&m;}
    void show(){}
};
vector<unique_ptr<MenuItem>> owned;
MenuItem* manage(MenuItem* m){owned.emplace_back(m); return m;}
namespace Menu_Helpers {
    using MenuList = vector<MenuItem>;
    struct MenuElem: MenuItem {
        MenuElem(string s,function<void()> fn):MenuItem(s) {signal=fn;}
    };
    struct SeparatorElem : MenuItem {SeparatorElem():MenuItem("-"){}};
}
struct Action {
    string name;
    void set_sensitive(bool){}
    MenuItem* create_menu_item(){
        auto p = new MenuItem(name=="toggle-region-mute"?"Mute":name=="combine-regions"?"Combine":name);
        p->signal = [n=name](){lastaction=n;};
        return p;
    }
    static string lastaction;
};
string Action::lastaction;
struct ActionManager {
    static Menu* get_widget(string path){assert(path=="/PopupRegionMenu");static Menu m;return &m;}
    static shared_ptr<Action> get_action(string name,string x=""){return make_shared<Action>(Action{name+x});}
};
enum Model {LaterHigher,Manual};
struct Settings { Model model=LaterHigher; Model get_layer_model(){return model;} } settings,*Config=&settings;
struct Track {
    string title;
    string name(){return title;}
    Track* playlist(){return this;}
    int count_regions_at(int){return 2;}
};
struct RegionView {virtual ~RegionView(){}};
struct AudioRegionView : RegionView {int calls=0;void show_region_editor(){++calls;}};
struct Layers {bool get_visible(){return false;}};
struct Editor {
    RegionView* clicked_regionview=nullptr;
    MenuItem* _popup_region_menu_item=nullptr;
    ActionManager actions;
    ActionManager* _region_actions=&actions;
    Layers* layering_order_editor=nullptr;
    int get_preferred_edit_position(int,bool){return 0;}
    void add_region_context_items(Menu_Helpers::MenuList&,shared_ptr<Track>);
    ~Editor(){delete _popup_region_menu_item;}
};
""" +method+r"""
int main(){
    auto track=make_shared<Track>();
    Editor editor;
    Menu_Helpers::MenuList items;
    AudioRegionView a,b;
    RegionView midi;
    for(int i=0;i<12;i++){
        items.clear();
        track->title=i%2?"8 Drums":"Bass_1";
        settings.model=i%2?Manual:LaterHigher;
        editor.clicked_regionview=&a;
        editor.add_region_context_items(items,track);
        assert(items[0].sub!=nullptr && items[0].name==track->title);
        assert(items[1].name=="Plugins" && items[2].name=="Mute" && items[3].name=="Color");
        assert(items.size()==(i%2?7:6) && items[4].name=="Combine");
        assert(items[4].disabled_color=="#b5b5b5" && items[4].tip.find("same track")!=string::npos);
        items[4].signal();assert(Action::lastaction=="combine-regions");
        items[1].signal();
        editor.clicked_regionview=&b;
        items[1].signal();
        assert(a.calls==i+1 && b.calls==0);
        items[2].signal();assert(Action::lastaction=="toggle-region-mute");
        items[3].signal();assert(Action::lastaction=="choose-region-color");
    }
    items.clear();
    editor.clicked_regionview=&midi;
    editor.add_region_context_items(items,track);
    assert(items[0].name==track->title && items[1].name=="Mute" && items[2].name=="Color" && items[3].name=="Combine");
}
"""

with tempfile.TemporaryDirectory() as tmp:
    exe = str(Path(tmp) / 'clip_menu')
    run(shlex.split(os.environ.get('CXX', 'c++')) +
        ['-std=c++17', '-Wall', '-Wextra', '-Werror', '-x', 'c++', '-', '-o', exe],
        input=cpp, text=True, check=True)
    run([exe], check=True)
