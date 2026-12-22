#import <Cocoa/Cocoa.h>
#include <string>
#include <cstring>
#include <stdexcept>
#include "pluginterfaces/base/ipluginbase.h"
#include "pluginterfaces/vst/ivstcomponent.h"
using namespace Steinberg;
#define DEBUG_TRACE(...)
struct failed_constructor {};
struct VST3PluginModule {
 std::string _path;
 virtual void* fn_ptr(const char*)const=0;
 IPluginFactory* _factory=nullptr;
 IPluginFactory* factory();
 void release_factory();
};
#include "ArdourLoader.inc"
int main(int argc, char** argv) {
 @autoreleasepool {
  NSString* path=[NSString stringWithUTF8String:argv[1]];
  BOOL package=[[NSWorkspace sharedWorkspace] isFilePackageAtPath:path];
  printf("Finder package = %d\n",package);
  VST3MacModule m(argv[1]);
  auto* f=m.factory(); if(!f)return 1;
  PFactoryInfo fi; if(f->getFactoryInfo(&fi)!=kResultTrue)return 2;
  for(int i=0;i<f->countClasses();i++) {
   PClassInfo ci;
   if(f->getClassInfo(i,&ci)!=kResultTrue || strcmp(ci.category,"Audio Module Class"))continue;
   printf("KM loader found %s by %s\n",ci.name,fi.vendor);
   if(strcmp(ci.name,"KM Spotify Reference"))return 3;
   TUID iid=INLINE_UID(0xE831FF31,0xF2D54301,0x928EBBEE,0x25697802);
   Vst::IComponent* c=nullptr;
   if(f->createInstance(ci.cid,iid,(void**)&c)!=kResultOk||!c)return 4;
   if(c->initialize(nullptr)!=kResultOk)return 5;
   for(auto dir:{Vst::kInput,Vst::kOutput}){
    Vst::BusInfo b;
    if(c->getBusInfo(Vst::kAudio,dir,0,b)!=kResultOk || b.channelCount!=2)return 6;
   }
   c->terminate(); c->release();
   puts("Stereo input and output verified");return package||argc>2?0:7;
  }
  return 8;
 }
}
