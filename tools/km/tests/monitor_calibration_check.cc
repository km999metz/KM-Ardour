#include "ardour/km_monitor_fitting.h"
#include <cassert>
#include <iostream>
using namespace ARDOUR;
int main() {
  uint64_t prior=0;
  prior=km_hc_set_gain(prior,0,5,9);
  prior=km_hc_set_gain(prior,1,5,0);
  uint64_t strength_base=0;
  for(unsigned ch=0;ch<2;++ch) for(unsigned i=0;i<8;++i)
    strength_base=km_hc_set_gain(strength_base,ch,i,int(i)+4);
  assert(km_hc_scale_strength(strength_base,100,100)==strength_base);
  assert(km_hc_scale_strength(strength_base,0,0)==0);
  assert(km_hc_scale_strength(strength_base,150,-10)==km_hc_scale_strength(strength_base,100,0));
  const uint64_t half=km_hc_scale_strength(strength_base,50,100);
  for(unsigned i=0;i<8;++i) {
    assert(km_hc_gain(half,0,i)==int(std::round(km_hc_gain(strength_base,0,i)*.5)));
    assert(km_hc_gain(half,1,i)==km_hc_gain(strength_base,1,i));
  }
  for(int d=-12;d<=12;++d) {
    uint64_t p=km_hc_center_band(prior,5,d);
    assert(km_hc_valid_packed(p));
    assert(km_hc_gain(p,0,5)-km_hc_gain(p,1,5)==d);
    assert(km_hc_gain(p,0,4)==0 && km_hc_gain(p,1,4)==0);
  }
  for(int ideal=-12;ideal<=12;++ideal) {
    KMCentreSearch s(9);
    KMCentreSearch::Result r=KMCentreSearch::More;
    while(r==KMCentreSearch::More) r=s.respond(s.current==ideal?0:s.current>ideal?-1:1);
    assert(r==KMCentreSearch::Done && s.answer==ideal);
  }
  KMCentreSearch one_center(2);
  assert(one_center.respond(0)==KMCentreSearch::Done && one_center.answer==2);
  uint64_t balanced=0;
  for(unsigned i=0;i<8;++i) {
    balanced=km_hc_set_gain(balanced,0,i,3+int(i%3));
    balanced=km_hc_set_gain(balanced,1,i,4+int(i%2));
  }
  for(int shift=-4;shift<=4;++shift) {
    uint64_t trial=0;
    assert(km_hc_broadband_shift(balanced,shift,trial));
    assert(km_hc_valid_packed(trial));
    for(unsigned i=0;i<8;++i)
      assert(km_hc_gain(trial,0,i)-km_hc_gain(trial,1,i)==km_hc_gain(balanced,0,i)-km_hc_gain(balanced,1,i)+shift);
    if(shift==0) assert(trial==balanced);
  }
  uint64_t trial=123;
  assert(!km_hc_broadband_shift(balanced,5,trial) && trial==123);
  uint64_t saturated=km_hc_set_gain(0,0,0,12);
  assert(!km_hc_broadband_shift(saturated,1,trial) && trial==123);
  assert(km_hc_broadband_shift(saturated,-1,trial) && km_hc_valid_packed(trial));
  KMCentreSearch one_sided(0);
  KMCentreSearch::Result result=KMCentreSearch::More;
  while(result==KMCentreSearch::More) result=one_sided.respond(-1);
  assert(result==KMCentreSearch::Failed);
  KMCentreSearch all_right(0);
  result=KMCentreSearch::More;
  while(result==KMCentreSearch::More) result=all_right.respond(1);
  assert(result==KMCentreSearch::Failed && all_right.steps<=16);
  for(unsigned band=0;band<9;++band) for(int side=-1;side<=1;++side) {
    unsigned code=km_hc_trial_code(band,side);
    assert(km_hc_valid_trial(code));
    assert(km_hc_trial_band(code)==band && km_hc_trial_reference(code)==side);
    for(unsigned ch=0;ch<2;++ch) {
      double scale=km_hc_trial_scale(side,ch);
      assert(scale>0. && scale<=1.);
      assert((side==0||(side<0&&ch==0)||(side>0&&ch==1))?scale==1.:scale<0.1);
    }
  }
  assert(!km_hc_valid_trial(27));
  assert(km_hc_trial_seconds==3.);
  const auto a=km_hc_calibration_key(0,"headphones A","1","2","0","0");
  const auto b=km_hc_calibration_key(0,"headphones B","1","2","0","0");
  const auto c=km_hc_calibration_key(0,"headphones A","3","2","0","0");
  auto data=km_hc_store_calibration("",a,true,prior);
  data=km_hc_store_calibration(data,b,true,0);
  uint64_t found=123;
  assert(km_hc_get_calibration(data,a,found)&&found==prior);
  assert(km_hc_get_calibration(data,b,found)&&found==0);
  assert(!km_hc_get_calibration(data,c,found));
  data=km_hc_store_calibration(data,a+"-unverified",true,0);
  assert(km_hc_get_calibration(data,a,found)&&found==prior);
  assert(km_hc_get_calibration(data,a+"-unverified",found)&&found==0);
  data=km_hc_store_calibration(data,a+"-unverified",false,0);
  assert(!km_hc_get_calibration(data,a+"-unverified",found));
  data=km_hc_store_calibration(data,a,false,0);
  assert(!km_hc_get_calibration(data,a,found)&&km_hc_get_calibration(data,b,found));
  for(double rate:{44100.,48000.,96000.}) for(double hz:km_hc_freq) {
    KMCalibrationNoise x; x.configure(rate,hz,123);
    double power=0.;
    for(int i=0;i<48000;++i) {double y=x.next();assert(std::isfinite(y)&&std::abs(y)<=1.);power+=y*y;}
    assert(power>1.);
  }
  // Music EQ uses a separate key. It can be disabled without changing the
  // original eight-band result or legacy slider strengths.
  KMMusicProfile m;
  m.enabled=true;
  const std::string original=km_hc_store_calibration("",a,true,prior);
  for(int level=0;level<=100;++level) for(int step=-12;step<=12;++step) {
    m.tone=level;m.balance=step;
    const auto d=m.store(original,a);
    const auto back=KMMusicProfile::load(d,a);
    assert(back.enabled && back.tone==level && back.balance==step);
    assert(!KMMusicProfile::load(d,b).enabled);
    const auto p=km_hc_monitor_target(strength_base,d,a,29,100);
    assert(km_hc_music_target(p)&&km_hc_valid_target(p));
    for(unsigned i=0;i<8;++i) {
      const double l=km_hc_monitor_db(p,0,i),r=km_hc_monitor_db(p,1,i);
      assert(std::abs(r-l-step*.25)<1.e-10);
      assert(l<=12.&&r<=12.);
    }
    KMMusicProfile off=back;off.enabled=false;
    assert(km_hc_monitor_target(strength_base,off.store(d,a),a,29,100)==km_hc_scale_strength(prior,29,100));
  }
  assert(!km_hc_valid_target(~uint64_t(0)));
  assert(!KMMusicProfile::load(a+"-music2=0;",a).enabled);
  m.balance=0;
  for(unsigned g=0;g<4;++g) {
    for(int delta=-4;delta<=4;++delta) {
      m.cuts[g]=delta;
      m.checked=true;
      const auto back=KMMusicProfile::load(m.store(original,a),a);
      assert(back.checked&&back.cuts[g]==delta);
      const auto p=back.target(prior);
      for(unsigned i=0;i<8;++i) {
        assert(km_hc_monitor_db(p,1,i)-km_hc_monitor_db(p,0,i)==(i/2==g ? .5*delta : 0.));
      }
    }
    m.cuts[g]=0;
  }
  KMMusicSearch search;
  assert(search.respond(0)==KMMusicSearch::More);
  assert(search.respond(-1)==KMMusicSearch::More&&search.current==1);
  assert(search.respond(0)==KMMusicSearch::More);
  assert(search.respond(0)==KMMusicSearch::Done);
  KMMusicSearch inconsistent;
  for(int n=0;n<14;++n)assert(inconsistent.respond(n%2?-1:1)==KMMusicSearch::More);
  assert(inconsistent.respond(0)==KMMusicSearch::Failed);
  for(int dir:{-1,1}) {
    KMMusicSearch edge;
    for(int i=0;i<4;++i) assert(edge.respond(dir)==KMMusicSearch::More);
    assert(edge.respond(dir)==KMMusicSearch::Failed);
  }
  assert(!km_hc_valid_trial(33));
  for(double sr:{44100.,48000.,96000.}) for(unsigned g=0;g<5;++g) {
    assert(km_hc_music_trial(28+g) && km_hc_valid_trial(28+g));
    KMMusicStimulus x,y;
    x.configure(sr,g);y.configure(sr,g);
    double energy=0.;
    for(uint32_t i=0;i<sr*3;++i) {
      const double v=x.next(i);
      assert(std::isfinite(v)&&std::abs(v)<.1&&v==y.next(i));
      energy+=v*v;
    }
    assert(energy>.01);
  }
  std::cout<<"KM stereo calibration helper checks passed\n";
}
