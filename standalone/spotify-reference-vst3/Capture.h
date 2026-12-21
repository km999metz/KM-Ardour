#pragma once
#include "Bridge.h"
#include <sys/file.h>
#include <new>
struct Instance {
 Reader reader;Bridge* b=nullptr;int lock=-1;
 explicit Instance(double sr):reader(sr){
  char file[100];snprintf(file,sizeof file,"/tmp/kmspotifyvst3-%u.lock",(unsigned)getuid());
  lock=open(file,O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC,0600);if(lock<0)return;
  struct stat st{};if(fstat(lock,&st)||st.st_uid!=getuid()||!S_ISREG(st.st_mode)||flock(lock,LOCK_EX|LOCK_NB)){close(lock);lock=-1;return;}
  char s[64];name(s,sizeof s);shm_unlink(s);
  int fd=shm_open(s,O_RDWR|O_CREAT|O_EXCL,0600);if(fd<0)return;
  if(!ftruncate(fd,bridgeAllocationSize())){void* ptr=mmap(nullptr,sizeof(Bridge),PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);if(ptr!=MAP_FAILED){b=new(ptr)Bridge{};b->ownerPID=(uint32_t)getpid();b->signature=magic;}}
  close(fd);if(!b)shm_unlink(s);
 }
 ~Instance(){if(b){b->alive=0;b->capture=0;munmap(b,sizeof(Bridge));char s[64];name(s,sizeof s);shm_unlink(s);}if(lock>=0)close(lock);}
 void render(float* l,float* r,unsigned n,bool offline){reader.render(b,l,r,n,offline);}
};
