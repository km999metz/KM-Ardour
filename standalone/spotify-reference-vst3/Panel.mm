#import <Cocoa/Cocoa.h>
#import <CoreAudio/CoreAudio.h>
#import <CoreAudio/CATapDescription.h>
#if __has_include(<CoreAudio/AudioHardwareTapping.h>)
#import <CoreAudio/AudioHardwareTapping.h>
#else
#error "CoreAudio process tap header missing: update Apple Command Line Tools (macOS SDK 14.2 or later)."
#endif
#include "Bridge.h"
#include <signal.h>
static Bridge* bus=nullptr;
static AudioObjectID tapID=0,device=0;
static AudioDeviceIOProcID proc=nullptr;
static bool started=false;
static OSStatus input(AudioObjectID,const AudioTimeStamp*,const AudioBufferList* list,const AudioTimeStamp*,AudioBufferList*,const AudioTimeStamp*,void*){
 if(!bus||!list||!list->mNumberBuffers)return 0;
 const auto& a=list->mBuffers[0];auto* l=(const float*)a.mData;if(!l)return 0;
 const float* r=nullptr;unsigned stride=a.mNumberChannels;
 if(stride==2)r=l+1;
 else if(stride==1&&list->mNumberBuffers==2&&list->mBuffers[1].mDataByteSize==a.mDataByteSize&&list->mBuffers[1].mNumberChannels==1)r=(const float*)list->mBuffers[1].mData;
 if(r)writeFrames(*bus,l,r,a.mDataByteSize/(4*stride),stride);return 0;
}
static void stopTap(){
 if(bus){bus->capture=0;bus->epoch++;}
 if(proc){if(started)AudioDeviceStop(device,proc);AudioDeviceDestroyIOProcID(device,proc);proc=nullptr;}
 if(device)AudioHardwareDestroyAggregateDevice(device);if(tapID)AudioHardwareDestroyProcessTap(tapID);
 device=tapID=0;started=false;if(bus)bus->rate=0;
}
static NSString* connectTap(){
 if(!bus||!bus->alive.load())return @"Add KM Spotify Reference VST3 to a stereo track first.";
 if(started)return nil;
 NSMutableArray* ids=[NSMutableArray array];
 for(NSRunningApplication* app in [NSRunningApplication runningApplicationsWithBundleIdentifier:@"com.spotify.client"]){
  pid_t pid=app.processIdentifier;AudioObjectID obj=0;UInt32 size=sizeof obj;
  AudioObjectPropertyAddress addr={kAudioHardwarePropertyTranslatePIDToProcessObject,kAudioObjectPropertyScopeGlobal,kAudioObjectPropertyElementMain};
  if(!AudioObjectGetPropertyData(kAudioObjectSystemObject,&addr,sizeof pid,&pid,&size,&obj)&&obj)[ids addObject:@(obj)];
 }
 if(!ids.count)return @"Open Spotify and start a song locally, then click Connect.";
 CATapDescription* t=[[CATapDescription alloc]initStereoMixdownOfProcesses:ids];t.name=@"KM Spotify Reference";t.muteBehavior=CATapMutedWhenTapped;
 OSStatus err=AudioHardwareCreateProcessTap(t,&tapID);
 if(err)return [NSString stringWithFormat:@"Audio capture permission or tap error: %d",(int)err];
 AudioStreamBasicDescription fmt={};UInt32 size=sizeof fmt;
 AudioObjectPropertyAddress addr={kAudioTapPropertyFormat,kAudioObjectPropertyScopeGlobal,kAudioObjectPropertyElementMain};
 if(AudioObjectGetPropertyData(tapID,&addr,0,nullptr,&size,&fmt)||fmt.mFormatID!=kAudioFormatLinearPCM||!(fmt.mFormatFlags&kAudioFormatFlagIsFloat)||fmt.mBitsPerChannel!=32||fmt.mSampleRate<=0||fmt.mChannelsPerFrame!=2){stopTap();return @"Unsupported Spotify capture format.";}
 NSDictionary* config=@{@kAudioAggregateDeviceNameKey:@"KM Spotify Reference",@kAudioAggregateDeviceUIDKey:NSUUID.UUID.UUIDString,@kAudioAggregateDeviceIsPrivateKey:@YES,@kAudioAggregateDeviceTapListKey:@[@{@kAudioSubTapUIDKey:t.UUID.UUIDString,@kAudioSubTapDriftCompensationKey:@YES}]};
 err=AudioHardwareCreateAggregateDevice((__bridge CFDictionaryRef)config,&device);
 if(err){stopTap();return [NSString stringWithFormat:@"Audio device error: %d",(int)err];}
 bus->capture=0;bus->write=0;bus->epoch++;bus->rate=(unsigned)fmt.mSampleRate;
 err=AudioDeviceCreateIOProcID(device,input,nullptr,&proc);
 if(!err)err=AudioDeviceStart(device,proc);
 if(err){stopTap();return [NSString stringWithFormat:@"Could not start Spotify audio: %d",(int)err];}
 started=true;bus->capture=1;return nil;
}
@interface Panel:NSObject<NSApplicationDelegate,NSWindowDelegate>{
 NSWindow* window;NSTextField *query,*status,*track;NSButton *connectButton;uint32_t seq;uint64_t lastWrite;unsigned quietTicks;BOOL attempted;
}
@end
@implementation Panel
-(NSButton*)button:(NSString*)title x:(CGFloat)x y:(CGFloat)y w:(CGFloat)w action:(SEL)sel{
 NSButton* b=[NSButton buttonWithTitle:title target:self action:sel];b.frame=NSMakeRect(x,y,w,32);[window.contentView addSubview:b];return b;
}
-(NSTextField*)label:(NSString*)value x:(CGFloat)x y:(CGFloat)y w:(CGFloat)w size:(CGFloat)size{
 NSTextField* l=[NSTextField wrappingLabelWithString:value];l.frame=NSMakeRect(x,y,w,44);l.font=[NSFont systemFontOfSize:size];[window.contentView addSubview:l];return l;
}
-(void)applicationDidFinishLaunching:(NSNotification*)n{
 window=[[NSWindow alloc]initWithContentRect:NSMakeRect(0,0,540,276) styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|NSWindowStyleMaskMiniaturizable backing:NSBackingStoreBuffered defer:NO];
 window.title=@"KM Spotify Reference";window.releasedWhenClosed=NO;window.delegate=self;
 NSMenu* main=[NSMenu new];NSMenuItem* item=[main addItemWithTitle:@"Edit" action:NULL keyEquivalent:@""];NSMenu* edit=[[NSMenu alloc]initWithTitle:@"Edit"];item.submenu=edit;
 [edit addItemWithTitle:@"Paste" action:@selector(paste:) keyEquivalent:@"v"];[edit addItemWithTitle:@"Copy" action:@selector(copy:) keyEquivalent:@"c"];[edit addItemWithTitle:@"Select All" action:@selector(selectAll:) keyEquivalent:@"a"];[edit addItemWithTitle:@"Quit KM Spotify Reference" action:@selector(terminate:) keyEquivalent:@"q"];NSApp.mainMenu=main;
 NSTextField* head=[self label:@"SPOTIFY REFERENCE" x:20 y:222 w:500 size:21];head.font=[NSFont systemFontOfSize:21 weight:NSFontWeightSemibold];
 query=[[NSTextField alloc]initWithFrame:NSMakeRect(20,199,367,27)];query.placeholderString=@"Paste a Spotify track link or enter a song";query.target=self;query.action=@selector(search:);[window.contentView addSubview:query];
 [self button:@"Play / Search" x:394 y:196 w:128 action:@selector(search:)];
 [self button:@"Open Spotify" x:16 y:158 w:124 action:@selector(openSpotify:)];
 [self button:@"Play / Pause" x:143 y:158 w:120 action:@selector(toggle:)];
 connectButton=[self button:@"Connect" x:270 y:158 w:119 action:@selector(connect:)];
 [self button:@"Disconnect" x:392 y:158 w:130 action:@selector(disconnect:)];
 track=[self label:@"Choose a track in Spotify or paste its link above." x:20 y:105 w:500 size:13];
 status=[self label:@"Connecting to your reference track…" x:20 y:59 w:500 size:13];status.textColor=NSColor.secondaryLabelColor;
 [self label:@"Use the KM Ardour track's mute, solo and fader. Mute before exporting. Close this window to keep listening." x:20 y:8 w:500 size:12];
 [window center];[window makeKeyAndOrderFront:nil];[NSApp activateIgnoringOtherApps:YES];
 [self refresh:nil];[NSTimer scheduledTimerWithTimeInterval:.25 target:self selector:@selector(refresh:) userInfo:nil repeats:YES];
}
-(BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication*)s{return NO;}
-(BOOL)applicationShouldHandleReopen:(NSApplication*)a hasVisibleWindows:(BOOL)v{[window makeKeyAndOrderFront:nil];return YES;}
-(BOOL)windowShouldClose:(NSWindow*)sender{[window orderOut:nil];if(bus){bus->windowWanted=0;bus->closedSeq++;}return NO;}
-(void)refresh:(id)sender{
 if(bus&&(!bus->alive.load()||(bus->ownerPID&&kill((pid_t)bus->ownerPID,0)<0&&errno==ESRCH))){[self disconnect:nil];munmap(bus,sizeof(Bridge));bus=nullptr;attempted=NO;[window orderOut:nil];}
 if(!bus){bus=mapBridge();if(!bus){status.stringValue=@"Add KM Spotify Reference to a stereo track in KM Ardour.";return;}seq=bus->showSeq.load();attempted=NO;}
 if(seq!=bus->showSeq.load()){seq=bus->showSeq.load();if(bus->windowWanted.load()){[window makeKeyAndOrderFront:nil];[NSApp activateIgnoringOtherApps:YES];}else [window orderOut:nil];}
 if(!attempted){attempted=YES;[self connect:nil];}
 if(started){auto w=bus->write.load();if(w!=lastWrite){lastWrite=w;quietTicks=0;status.stringValue=@"Spotify routed to KM Ardour. Use the track fader, mute and solo.";}else if(++quietTicks==12)status.stringValue=@"No new audio. Play Spotify on this Mac, or reconnect.";}
}
-(void)applicationWillTerminate:(NSNotification*)n{[self disconnect:nil];if(bus){bus->closedSeq++;munmap(bus,sizeof(Bridge));bus=nullptr;}}
-(BOOL)command:(NSString*)cmd{
 NSDictionary* error=nil;NSAppleScript* script=[[NSAppleScript alloc]initWithSource:[@"tell application \"Spotify\" to " stringByAppendingString:cmd]];[script executeAndReturnError:&error];if(error){status.stringValue=error[NSAppleScriptErrorMessage]?:@"Allow Spotify control in Automation settings.";return NO;}return YES;
}
-(void)connect:(id)sender{if(!bus)bus=mapBridge();NSString* message=connectTap();if(message){stopTap();status.stringValue=message;connectButton.title=@"Connect";}else{status.stringValue=@"Connected. Start a Spotify song and unmute the reference track.";connectButton.title=@"Connected";lastWrite=0;quietTicks=0;}}
-(void)disconnect:(id)sender{BOOL paused=YES;if(started&&[NSRunningApplication runningApplicationsWithBundleIdentifier:@"com.spotify.client"].count)paused=[self command:@"pause"];stopTap();connectButton.title=@"Connect";status.stringValue=paused?@"Disconnected. Spotify is no longer routed into KM Ardour.":@"Disconnected; Spotify may play directly. Pause it in Spotify.";}
-(void)openSpotify:(id)sender{NSURL* url=[NSWorkspace.sharedWorkspace URLForApplicationWithBundleIdentifier:@"com.spotify.client"];if(url)[NSWorkspace.sharedWorkspace openURL:url];else status.stringValue=@"Install the Spotify desktop app first.";}
-(void)toggle:(id)sender{[self command:@"playpause"];}
-(void)search:(id)sender{
 NSString* q=[query.stringValue stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];if(!q.length)return;
 NSRegularExpression* p=[NSRegularExpression regularExpressionWithPattern:@"^(?:spotify:track:|https://open[.]spotify[.]com/(?:intl-[a-z]+/)?track/)([A-Za-z0-9]{22})(?:[?#].*)?$" options:0 error:nil];
 NSTextCheckingResult* m=[p firstMatchInString:q options:0 range:NSMakeRange(0,q.length)];
 if(m){NSString* iden=[q substringWithRange:[m rangeAtIndex:1]];if([self command:[NSString stringWithFormat:@"play track \"spotify:track:%@\"",iden]]){track.stringValue=@"Spotify track selected. Connect if not already connected.";if(!started)[self connect:nil];}return;}
 NSString* escaped=[q stringByAddingPercentEncodingWithAllowedCharacters:NSCharacterSet.alphanumericCharacterSet];[NSWorkspace.sharedWorkspace openURL:[NSURL URLWithString:[@"spotify:search:" stringByAppendingString:escaped]]];track.stringValue=@"Choose a result in Spotify; audio follows the desktop player.";
}
@end
int main(){@autoreleasepool{NSApplication* app=[NSApplication sharedApplication];__attribute__((objc_precise_lifetime)) Panel* panel=[Panel new];app.delegate=panel;[app setActivationPolicy:NSApplicationActivationPolicyRegular];[app run];(void)panel;}return 0;}
