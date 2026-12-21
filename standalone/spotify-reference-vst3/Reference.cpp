#include "Capture.h"
#include "public.sdk/source/vst/vstaudioeffect.h"
#include "public.sdk/source/vst/vsteditcontroller.h"
#include "public.sdk/source/main/pluginfactory.h"
#include "pluginterfaces/vst/ivstprocesscontext.h"
#include "pluginterfaces/base/ibstream.h"
#include "pluginterfaces/vst/vstspeaker.h"
#include <memory>
using namespace Steinberg;
using namespace Steinberg::Vst;

IPlugView* createSpotifyEditor();
namespace KM {
static const FUID processorID(0x6E770E82,0x53CE44C0,0xBCFA2BC0,0x5BF37CA1);
static const FUID controllerID(0xB86AA7C3,0x7D2B45C7,0x9CA953F9,0xB1BEC3A0);
class Processor final : public AudioEffect {
    std::unique_ptr<Instance> capture;
public:
    Processor() { setControllerClass(controllerID); }
    static FUnknown* createInstance(void*) { return static_cast<IAudioProcessor*>(new Processor); }
    tresult PLUGIN_API initialize(FUnknown* context) override {
        auto r = AudioEffect::initialize(context);
        if (r != kResultOk) return r;
        addAudioInput(STR16("Stereo input (unused)"), SpeakerArr::kStereo);
        addAudioOutput(STR16("Spotify stereo"), SpeakerArr::kStereo);
        return kResultOk;
    }
    tresult PLUGIN_API setBusArrangements(SpeakerArrangement* in, int32 ni,
                                          SpeakerArrangement* out, int32 no) override {
        if (ni != 1 || no != 1 || !in || !out ||
            in[0] != SpeakerArr::kStereo || out[0] != SpeakerArr::kStereo) return kResultFalse;
        return AudioEffect::setBusArrangements(in,ni,out,no);
    }
    tresult PLUGIN_API canProcessSampleSize(int32 size) override {
        return size == kSample32 ? kResultTrue : kResultFalse;
    }
    tresult PLUGIN_API setActive(TBool state) override {
        if (state && !capture) {
            try { capture = std::make_unique<Instance>(processSetup.sampleRate); }
            catch (...) { return kOutOfMemory; }
        }
        if (!state) capture.reset();
        return AudioEffect::setActive(state);
    }
    tresult PLUGIN_API setProcessing(TBool state) override {
        if (capture) capture->reader.reset();
        (void)state; return kResultOk;
    }
    uint32 PLUGIN_API getTailSamples() override { return kInfiniteTail; }
    tresult PLUGIN_API process(ProcessData& d) override {
        if (d.numSamples <= 0 || d.numOutputs == 0) return kResultOk;
        if (d.symbolicSampleSize != kSample32 || !d.outputs ||
            d.outputs[0].numChannels != 2 || !d.outputs[0].channelBuffers32) return kResultFalse;
        float* l = d.outputs[0].channelBuffers32[0];
        float* r = d.outputs[0].channelBuffers32[1];
        if (!l || !r) return kResultFalse;
        const bool offline = d.processMode == kOffline;
        if (capture && !offline) capture->render(l,r,d.numSamples,false);
        else {
            if (capture) capture->reader.reset();
            std::fill_n(l,d.numSamples,0.f); std::fill_n(r,d.numSamples,0.f);
        }
        uint64 silence=3;
        for (int32 i=0;i<d.numSamples && silence;++i) {
            if (l[i]!=0.f) silence &= ~uint64(1);
            if (r[i]!=0.f) silence &= ~uint64(2);
        }
        d.outputs[0].silenceFlags=silence;
        return kResultOk;
    }
    tresult PLUGIN_API getState(IBStream* stream) override {
        const char version[4]={'K','M','V','1'};
        int32 n=0;
        if(!stream) return kInvalidArgument;
        auto result=stream->write(const_cast<char*>(version),4,&n);
        return result==kResultOk && n==4 ? kResultOk : kResultFalse;
    }
    tresult PLUGIN_API setState(IBStream* stream) override {
        if(!stream) return kInvalidArgument;
        char version[4]{};int32 n=0;
        auto result=stream->read(version,4,&n);
        return result==kResultOk && n==4 && !memcmp(version,"KMV1",4) ? kResultOk : kResultFalse;
    }
    tresult PLUGIN_API terminate() override { capture.reset(); return AudioEffect::terminate(); }
};
class Controller final : public EditController {
public:
    static FUnknown* createInstance(void*) { return static_cast<IEditController*>(new Controller); }
    IPlugView* PLUGIN_API createView(FIDString name) override {
        return name && !strcmp(name, ViewType::kEditor) ? createSpotifyEditor() : nullptr;
    }
    tresult PLUGIN_API setComponentState(IBStream* stream) override {
        if (!stream) return kInvalidArgument;
        return kResultOk;
    }
};
}
BEGIN_FACTORY_DEF("KM Audio", "", "")
DEF_CLASS2(INLINE_UID_FROM_FUID(KM::processorID), PClassInfo::kManyInstances,
    kVstAudioEffectClass, "KM Spotify Reference", 0, "Fx|Tools", "0.4.0",
    kVstVersionString, KM::Processor::createInstance)
DEF_CLASS2(INLINE_UID_FROM_FUID(KM::controllerID), PClassInfo::kManyInstances,
    kVstComponentControllerClass, "KM Spotify Reference Controller", 0, "", "0.4.0",
    kVstVersionString, KM::Controller::createInstance)
END_FACTORY
