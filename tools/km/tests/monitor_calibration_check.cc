#include "ardour/km_monitor_fitting.h"
#include <cassert>
#include <iostream>
using namespace ARDOUR;
int main() {
  uint64_t prior=0;
  prior=km_hc_set_gain(prior,0,5,9);
  prior=km_hc_set_gain(prior,1,5,0);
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
  KMCentreSearch one_sided(0);
  KMCentreSearch::Result result=KMCentreSearch::More;
  while(result==KMCentreSearch::More) result=one_sided.respond(-1);
  assert(result==KMCentreSearch::Failed);
  const auto a=km_hc_calibration_key(0,"headphones A","1","2","0","0");
  const auto b=km_hc_calibration_key(0,"headphones B","1","2","0","0");
  const auto c=km_hc_calibration_key(0,"headphones A","3","2","0","0");
  auto data=km_hc_store_calibration("",a,true,prior);
  data=km_hc_store_calibration(data,b,true,0);
  uint64_t found=123;
  assert(km_hc_get_calibration(data,a,found)&&found==prior);
  assert(km_hc_get_calibration(data,b,found)&&found==0);
  assert(!km_hc_get_calibration(data,c,found));
  data=km_hc_store_calibration(data,a,false,0);
  assert(!km_hc_get_calibration(data,a,found)&&km_hc_get_calibration(data,b,found));
  for(double rate:{44100.,48000.,96000.}) for(double hz:km_hc_freq) {
    KMCalibrationNoise x; x.configure(rate,hz,123);
    double power=0.;
    for(int i=0;i<48000;++i) {double y=x.next();assert(std::isfinite(y)&&std::abs(y)<=1.);power+=y*y;}
    assert(power>1.);
  }
  std::cout<<"KM stereo calibration helper checks passed\n";
}
