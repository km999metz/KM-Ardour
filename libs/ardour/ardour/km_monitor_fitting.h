/* KM: provisional independent-ear, linear NAL-R monitor target.
 * Real-ear headphone response and hearing comfort are NOT measured here.
 * The 12 dB cap limits trial correction for an unverified old audiogram.
 * This code is shared by the UI and hardware output engine. */
#ifndef KM_MONITOR_FITTING_H
#define KM_MONITOR_FITTING_H
#include <algorithm>
#include <cmath>
#include <cstdint>
namespace ARDOUR {
static constexpr double km_hc_freq[8] = {250,500,1000,2000,3000,4000,6000,8000};
static constexpr double km_hc_nal_c[8] = {-17,-8,1,-1,-2,-2,-2,-2};
inline bool km_hc_interpolate(double* values) {
  int measured=0;
  for(int i=0;i<8;++i) if(values[i]!=-999.) ++measured;
  if(measured<3 || values[1]==-999. || values[2]==-999. || values[3]==-999.) return false;
  for(int i=0;i<8;++i) if(values[i]==-999.) {
    int lo=i-1,hi=i+1;
    while(lo>=0 && values[lo]==-999.) --lo;
    while(hi<8 && values[hi]==-999.) ++hi;
    if(lo<0) values[i]=values[hi];
    else if(hi==8) values[i]=values[lo];
    else {
      const double w=std::log(km_hc_freq[i]/km_hc_freq[lo])/std::log(km_hc_freq[hi]/km_hc_freq[lo]);
      values[i]=values[lo]*(1.-w)+values[hi]*w;
    }
  }
  return true;
}
inline bool km_hc_targets(double* left,double* right,const double* left_manual,const double* right_manual,double target[2][8],double& maximum) {
  if(!km_hc_interpolate(left)||!km_hc_interpolate(right)) return false;
  maximum=0.;
  for(int ch=0;ch<2;++ch) {
    const double* t=ch==0?left:right;
    const double* manual=ch==0?left_manual:right_manual;
    const double pta=(t[1]+t[2]+t[3])/3.;
    for(int i=0;i<8;++i) {
      // NAL-R insertion gain: 0.15*three-frequency PTA + 0.31*HL + C(f).
      // Not a NAL-NL2/3 nonlinear fitting and not real-ear verified.
      const double gain=std::max(0.,std::min(12.,0.15*pta+0.31*t[i]+km_hc_nal_c[i]));
      target[ch][i]=std::max(0.,gain-manual[i]);
      maximum=std::max(maximum,target[ch][i]);
    }
  }
  return true;
}
inline uint64_t km_hc_pack_cuts(const double target[2][8],double maximum) {
  if(maximum<=0.) return 0;
  uint64_t packed=0;
  for(int ch=0;ch<2;++ch) for(int i=0;i<8;++i) {
    // 1 dB integers, 4 bits per band; all gains translated to cuts from
    // the highest target. This ensures the hardware cannot digitally boost.
    const unsigned cut=unsigned(std::max(0.,std::min(15.,std::round(maximum-target[ch][i]))));
    packed|=uint64_t(cut)<<(4*(ch*8+i));
  }
  return packed;
}
}
#endif
