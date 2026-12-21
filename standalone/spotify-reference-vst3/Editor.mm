#import <Cocoa/Cocoa.h>
#import <QuartzCore/QuartzCore.h>
#include "public.sdk/source/common/pluginview.h"
#include <dlfcn.h>
#include <cstring>
using namespace Steinberg;
static const ViewRect fixedRect(0,0,430,158);
static NSURL* helperURL(){
    Dl_info info{};
    if (!dladdr((const void*)&helperURL,&info)||!info.dli_fname) return nil;
    NSString* path=[[NSFileManager defaultManager] stringWithFileSystemRepresentation:info.dli_fname length:strlen(info.dli_fname)];
    NSString* contents=[[path stringByDeletingLastPathComponent] stringByDeletingLastPathComponent];
    return [NSURL fileURLWithPath:[contents stringByAppendingPathComponent:@"Resources/KM Spotify Reference.app"]];
}
@interface KMSpotifyEditorView:NSView
@property(nonatomic,strong) NSTextField* message;
-(void)openControls:(id)sender;
@end
@implementation KMSpotifyEditorView
-(void)openControls:(id)sender {
    NSURL* url=helperURL();
    if(!url||![[NSFileManager defaultManager] fileExistsAtPath:url.path]){
        self.message.stringValue=@"Spotify controls are missing. Reinstall the complete VST3 bundle.";
        return;
    }
    NSWorkspaceOpenConfiguration* config=[NSWorkspaceOpenConfiguration configuration];
    config.activates=YES;
    __weak KMSpotifyEditorView* weakSelf=self;
    [[NSWorkspace sharedWorkspace] openApplicationAtURL:url configuration:config completionHandler:^(NSRunningApplication* app,NSError* error){
        dispatch_async(dispatch_get_main_queue(), ^{
            KMSpotifyEditorView* editor=weakSelf;
            if(editor) editor.message.stringValue=error?error.localizedDescription:@"Use the Spotify window to choose a song. Use this track’s fader, mute and solo.";
        });
    }];
}
@end
class SpotifyView final : public CPluginView {
    __strong KMSpotifyEditorView* view=nil;
public:
    SpotifyView():CPluginView(&fixedRect){}
    tresult PLUGIN_API isPlatformTypeSupported(FIDString type) override {
        return type && !strcmp(type,kPlatformTypeNSView)?kResultTrue:kResultFalse;
    }
    tresult PLUGIN_API attached(void* parent,FIDString type) override {
        if(!parent||view||isPlatformTypeSupported(type)!=kResultTrue) return kResultFalse;
        view=[[KMSpotifyEditorView alloc] initWithFrame:NSMakeRect(0,0,430,158)];
        view.wantsLayer=YES; view.layer.backgroundColor=[NSColor windowBackgroundColor].CGColor;
        NSTextField* title=[NSTextField labelWithString:@"KM Spotify Reference"];
        title.font=[NSFont boldSystemFontOfSize:19];title.frame=NSMakeRect(18,112,394,28);
        [view addSubview:title];
        NSButton* button=[NSButton buttonWithTitle:@"Open Spotify controls" target:view action:@selector(openControls:)];
        button.frame=NSMakeRect(15,69,205,35);[view addSubview:button];
        view.message=[NSTextField wrappingLabelWithString:@"Live Spotify audio on this stereo track. Audio capture permission may be required."];
        view.message.frame=NSMakeRect(18,12,394,52);[view addSubview:view.message];
        [(__bridge NSView*)parent addSubview:view];
        auto result=CPluginView::attached(parent,type);
        [view openControls:nil];
        return result;
    }
    tresult PLUGIN_API removed() override {
        [view removeFromSuperview];view=nil;
        return CPluginView::removed();
    }
    ~SpotifyView() override { [view removeFromSuperview]; }
    tresult PLUGIN_API onSize(ViewRect* r) override {
        if (!r || r->getWidth()!=430 || r->getHeight()!=158) return kResultFalse;
        return CPluginView::onSize(r);
    }
};
IPlugView* createSpotifyEditor(){ return new SpotifyView; }
