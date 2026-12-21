#include "Capture.h"
#include <cassert>
#include <vector>
int main(){
 for (double sampleRate : {44100.,48000.,96000.}) {
   Instance p(sampleRate); assert(p.b);
   Bridge* view=mapBridge(true); assert(view&&view->ownerPID==(uint32_t)getpid());
   Instance additional(sampleRate); assert(!additional.b);
   float l[256],r[256];
   auto check=[](const float* f,float expected){for(int i=0;i<256;i++) assert(f[i]==expected);};
   p.render(l,r,256,false);check(l,0);check(r,0);
   view->capture=1;view->rate=48000;
   std::vector<float>a(8192,.25f),b(8192,-.5f);
   writeFrames(*view,a.data(),b.data(),8192,1);
   p.render(l,r,256,false);check(l,.25f);check(r,-.5f);
   p.render(l,r,256,true);check(l,0);check(r,0);
   view->capture=0;p.render(l,r,256,false);check(l,0);check(r,0);
   munmap(view,sizeof(Bridge));
 }
 puts("Spotify bridge and stereo/offline output passed.");
}
