#pragma once
#include <atomic>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <unistd.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <algorithm>
#include <cmath>

constexpr unsigned capacity=65536;
constexpr uint32_t magic=0x4b4d5633;
struct Frame {float l,r;};
static_assert(sizeof(Frame)==8,"stereo layout");
static_assert(std::atomic<uint64_t>::is_always_lock_free,"shared ring requires lock-free atomic uint64_t");
inline uint64_t pack(Frame f){uint64_t v;std::memcpy(&v,&f,8);return v;}
inline Frame unpack(uint64_t v){Frame f;std::memcpy(&f,&v,8);return f;}
struct Bridge {
 uint32_t ownerPID=0;
 std::atomic<uint32_t> signature{0}, alive{1}, rate{0}, capture{0}, epoch{0};
 std::atomic<uint32_t> showSeq{0}, windowWanted{0}, closedSeq{0};
 std::atomic<uint64_t> write{0};
 std::atomic<uint64_t> ring[capacity]{};
};
inline void name(char* s,size_t n){snprintf(s,n,"/kmspotifyvst3_%u",(unsigned)getuid());}
// Darwin rounds POSIX shared memory allocations to whole VM pages (16 KiB
// on Apple Silicon, often 4 KiB elsewhere). Match that allocation explicitly.
inline size_t bridgeAllocationSize(){
 const size_t page=(size_t)getpagesize();
 return ((sizeof(Bridge)+page-1)/page)*page;
}
inline Bridge* mapBridge(bool diagnostic=false){
 char s[64];name(s,sizeof s);int fd=shm_open(s,O_RDWR,0);
 if(fd<0){if(diagnostic)perror("Shared bridge shm_open");return nullptr;}
 struct stat st{};
 if(fstat(fd,&st)){if(diagnostic)perror("Shared bridge fstat");close(fd);return nullptr;}
 // Allow the exact struct length or its page-rounded allocation, but never
 // map undersized or unrelated oversized objects.
 if(st.st_size!=(off_t)sizeof(Bridge)&&st.st_size!=(off_t)bridgeAllocationSize()){
  if(diagnostic)fprintf(stderr,"Shared bridge size mismatch: got %lld, expected %zu or %zu bytes\n",(long long)st.st_size,sizeof(Bridge),bridgeAllocationSize());
  close(fd);return nullptr;
 }
 void* p=mmap(nullptr,sizeof(Bridge),PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);
 if(p==MAP_FAILED){if(diagnostic)perror("Shared bridge mmap");close(fd);return nullptr;}close(fd);
 auto* b=(Bridge*)p;
 if(b->signature.load()!=magic||!b->alive.load()){
  if(diagnostic)fprintf(stderr,"Shared bridge invalid header: signature=%08x, alive=%u\n",(unsigned)b->signature.load(),(unsigned)b->alive.load());
  munmap(p,sizeof(Bridge));return nullptr;
 }return b;
}
inline void writeFrames(Bridge& b,const float* l,const float* r,unsigned n,unsigned stride){
 auto w=b.write.load(std::memory_order_relaxed);
 for(unsigned i=0;i<n;i++)b.ring[(w+i)%capacity].store(pack({l[i*stride],r[i*stride]}),std::memory_order_relaxed);
 b.write.store(w+n,std::memory_order_release);
}
struct Reader {
 double rate,cursor=0; bool synced=false;uint32_t epoch=0;uint64_t lastWrite=0, resumeAt=0;
 explicit Reader(double sr):rate(sr){}
 void reset(){synced=false;cursor=0;}
 void render(Bridge* b,float* l,float* r,unsigned n,bool offline){
  if(!l||!r)return;
  auto zero=[&](){std::fill_n(l,n,0.f);std::fill_n(r,n,0.f);};
  if(!b||offline||!b->alive.load()||!b->capture.load()){reset();zero();return;}
  const uint32_t e=b->epoch.load();const unsigned sr=b->rate.load();
  if(e!=epoch){epoch=e;reset();resumeAt=0;lastWrite=0;}
  if(!sr||rate<=0){reset();zero();return;}
  const auto w=b->write.load(std::memory_order_acquire);
  if(w<lastWrite){reset();resumeAt=0;}lastWrite=w;
  const double step=sr/rate;
  const uint64_t need=(uint64_t)std::ceil(n*step)+2;
  const uint64_t target=std::min<uint64_t>(capacity/2,std::max<uint64_t>(2048,need*3));
  if(need>=capacity/2){reset();zero();return;}
  if(!synced){if(w<target||w<resumeAt){zero();return;}cursor=double(w-target);synced=true;}
  if(cursor>double(w)||double(w)-cursor>=capacity-need){if(w<target){reset();zero();return;}cursor=double(w-target);}
  if(double(w)-cursor<need){resumeAt=w+target;reset();zero();return;}
  // Gently adjust for independent device clocks to keep latency bounded.
  const double correction=std::clamp((double(w)-cursor-double(target))/double(target)*0.001,-0.002,0.002);
  const double increment=step*(1+correction);
  for(unsigned i=0;i<n;i++){
   auto k=(uint64_t)cursor;float t=float(cursor-k);
   Frame a=unpack(b->ring[k%capacity].load(std::memory_order_relaxed));
   Frame c=unpack(b->ring[(k+1)%capacity].load(std::memory_order_relaxed));
   l[i]=a.l+(c.l-a.l)*t;r[i]=a.r+(c.r-a.r)*t;cursor+=increment;
  }
  const auto end=b->write.load();
  if(b->epoch.load()!=e||end<uint64_t(cursor)||end-uint64_t(cursor)>=capacity){reset();zero();}
 }
};
