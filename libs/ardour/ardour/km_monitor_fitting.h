/* KM: provisional independent-ear, linear NAL-R monitor target.
 * Real-ear headphone response and hearing comfort are NOT measured here.
 * The 12 dB cap limits trial correction for an unverified old audiogram.
 * Monitor-only positive gains require output peak management.
 * This code is shared by the UI and hardware output engine. */
#ifndef KM_MONITOR_FITTING_H
#define KM_MONITOR_FITTING_H
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <locale>
#include <sstream>
#include <string>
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
inline uint64_t km_hc_pack_gains(const double target[2][8]) {
  uint64_t packed=0;
  for(int ch=0;ch<2;++ch) for(int i=0;i<8;++i) {
    // Encode independent-ear NAL-R gains in whole dB, never attenuate all
    // bands just to create headroom. The hardware output applies a linked
    // stereo safety limiter if the boosted monitor signal would clip.
    const unsigned gain=unsigned(std::max(0.,std::min(12.,std::round(target[ch][i]))));
    packed|=uint64_t(gain)<<(4*(ch*8+i));
  }
  return packed;
}
/* KM stereo-center calibration: the audiogram is a starting prior, not a
 * suprathreshold loudness or localization measurement. The actual DSP
 * quantizes gains to integer dB; calibrate on that same grid. */
inline int km_hc_gain(uint64_t p,unsigned ch,unsigned i) {
  return int((p>>(4*(ch*8+i)))&15);
}
inline uint64_t km_hc_set_gain(uint64_t p,unsigned ch,unsigned i,int gain) {
  const unsigned shift=4*(ch*8+i);
  return (p&~(uint64_t(15)<<shift))|(uint64_t(std::max(0,std::min(12,gain)))<<shift);
}
/* Independent reduction of EQ gain in dB, not channel volume. */
inline uint64_t km_hc_scale_strength(uint64_t packed,int left,int right) {
  const int strengths[2]={std::max(0,std::min(100,left)),std::max(0,std::min(100,right))};
  uint64_t scaled=0;
  for(unsigned ch=0;ch<2;++ch) for(unsigned i=0;i<8;++i)
    scaled=km_hc_set_gain(scaled,ch,i,int(std::round(km_hc_gain(packed,ch,i)*strengths[ch]/100.)));
  return scaled;
}
inline uint64_t km_hc_center_band(uint64_t prior,unsigned i,int delta) {
  delta=std::max(-12,std::min(12,delta));
  const double mean=.5*(km_hc_gain(prior,0,i)+km_hc_gain(prior,1,i));
  const int right=std::max(std::max(0,-delta),std::min(std::min(12,12-delta),int(std::round(mean-.5*delta))));
  return km_hc_set_gain(km_hc_set_gain(prior,0,i,right+delta),1,i,right);
}
/* Add a small uniform interaural difference to the measured bands without
 * exceeding the original per-ear gain cap or distorting their relative
 * interaural differences through independent clipping. */
static constexpr int km_hc_broadband_limit=4;
inline bool km_hc_broadband_shift(uint64_t bands,int shift,uint64_t& result) {
  if(shift < -km_hc_broadband_limit || shift > km_hc_broadband_limit) return false;
  for(unsigned i=0;i<8;++i) {
    const int delta=km_hc_gain(bands,0,i)-km_hc_gain(bands,1,i)+shift;
    if(delta < -12 || delta > 12) return false;
  }
  result=bands;
  for(unsigned i=0;i<8;++i) {
    const int delta=km_hc_gain(bands,0,i)-km_hc_gain(bands,1,i)+shift;
    result=km_hc_center_band(result,i,delta);
  }
  return true;
}
/* Adaptive forced-direction bracketing with a single center confirmation.
 * Left means delta is too positive; right means too negative.
 * A bounded, adjacent crossing chooses the smaller absolute correction.
 * One-sided or inconsistent responses fail closed instead of extrapolating. */
struct KMCentreSearch {
  int lower=-13,upper=13,current=0,answer=0,steps=0;
  explicit KMCentreSearch(int start):current(std::max(-12,std::min(12,start))) {}
  enum Result { More, Done, Failed };
  Result respond(int side) {
    if(++steps>16 || side<-1 || side>1) return Failed;
    if(side==0) {answer=current;return Done;}
    if(side<0) upper=std::min(upper,current);
    else lower=std::max(lower,current);
    if(lower>=upper) return Failed;
    if(upper-lower==1) {
      if(lower==-13 || upper==13) return Failed;
      answer=std::abs(lower)<=std::abs(upper)?lower:upper;
      return Done;
    }
    current=lower+(upper-lower)/2;
    return More;
  }
};
/* Store a local calibration for a particular slot, exact input rows and
 * explicit headphone device name. A reimport with different thresholds
 * cannot accidentally inherit an old calibration. No session or telemetry. */
inline std::string km_hc_calibration_key(int slot,const std::string& device,
    const std::string& l,const std::string& r,const std::string& lt,const std::string& rt) {
  const std::string raw=std::to_string(slot)+"\n"+device+"\n"+l+"\n"+r+"\n"+lt+"\n"+rt;
  static const char hex[]="0123456789abcdef";
  std::string key; key.reserve(raw.size()*2);
  for(unsigned char c:raw) {key+=hex[c>>4];key+=hex[c&15];}
  return key;
}
inline bool km_hc_valid_packed(uint64_t p) {
  for(unsigned ch=0;ch<2;++ch) for(unsigned i=0;i<8;++i)
    if(km_hc_gain(p,ch,i)>12) return false;
  return true;
}
inline bool km_hc_get_calibration(const std::string& data,const std::string& key,uint64_t& packed) {
  if(key.empty()) return false;
  std::istringstream in(data); std::string item;
  const std::string prefix=key+"=";
  while(std::getline(in,item,';')) {
    if(item.compare(0,prefix.size(),prefix)!=0) continue;
    std::istringstream n(item.substr(prefix.size())); n.imbue(std::locale::classic());
    uint64_t v=0; char extra;
    if(!(n>>v)||(n>>extra)||!km_hc_valid_packed(v)) return false;
    packed=v;return true;
  }
  return false;
}
inline std::string km_hc_store_calibration(const std::string& data,const std::string& key,bool save,uint64_t packed) {
  std::istringstream in(data); std::string item,out;
  const std::string prefix=key+"=";
  while(std::getline(in,item,';')) if(!item.empty()&&item.compare(0,prefix.size(),prefix)!=0) out+=item+";";
  if(save&&km_hc_valid_packed(packed)) out+=prefix+std::to_string(packed)+";";
  return out;
}
/* A calibration request carries an ordinary band (0..8) or a separate
 * strongly panned reference for that same band. Only ordinary trials are
 * eligible for a response; reference attenuation never changes saved gains. */
inline unsigned km_hc_trial_code(unsigned band,int reference) {
  return band+(reference<0?9u:reference>0?18u:0u);
}
inline bool km_hc_valid_trial(unsigned code) {return code<27;}
inline unsigned km_hc_trial_band(unsigned code) {return code%9;}
inline int km_hc_trial_reference(unsigned code) {return code<9?0:code<18?-1:1;}
inline double km_hc_trial_scale(int reference,unsigned channel) {
  return ((reference<0&&channel==1)||(reference>0&&channel==0))?0.063095734448:1.;
}
static constexpr double km_hc_trial_seconds=3.0;
/* One-third-octave-ish common-noise test generator. Identical source for
 * both ears, matched timing, bounded output. Digital level is not SPL. */
struct KMCalibrationNoise {
  double b=0.,a1=0.,a2=0.,x1=0.,x2=0.,y1=0.,y2=0.,scale=1.;
  uint32_t rng=1;
  void configure(double rate,double hz,uint32_t seed) {
    const double w=6.28318530717958647692*hz/rate;
    const double alpha=std::sin(w)/(2.*4.318);
    b=alpha/(1.+alpha); a1=-2.*std::cos(w)/(1.+alpha); a2=(1.-alpha)/(1.+alpha);
    x1=x2=y1=y2=0.; rng=seed?seed:1;
    scale=std::sqrt(rate/(3.14159265358979323846*hz)*4.318);
  }
  double next() {
    rng^=rng<<13;rng^=rng>>17;rng^=rng<<5;
    const double x=double(rng)/2147483648.-1.;
    const double y=b*(x-x2)-a1*y1-a2*y2;
    x2=x1;x1=x;y2=y1;y1=y;
    return std::max(-1.,std::min(1.,y*scale*.5));
  }
};
}
#endif
