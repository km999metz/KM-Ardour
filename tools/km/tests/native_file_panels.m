/* Exercise the public chooser API in the exact packaged libytk.
 * The small test driver is compiled on the validation host, outside the app.
 * It never changes or re-signs the production bundle or requests permission.
 * Save acceptance requires pre-existing Accessibility access;
 * the other checks need neither that access nor user input.
 */
#import <Cocoa/Cocoa.h>
#import <ApplicationServices/ApplicationServices.h>
#include <dlfcn.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { OPEN = 0, SAVE = 1, FOLDER = 2, CREATE_FOLDER = 3 };
enum { ACCEPT = -3, CANCEL = -6 };

static void *(*chooser_new)(const char *, void *, int, const char *, ...);
static void *(*chooser_widget_new)(int);
static int (*dialog_run)(void *);
static void (*widget_destroy)(void *);
static void (*widget_show_all)(void *);
static void (*widget_hide)(void *);
static void *(*window_new)(int);
static void (*container_add)(void *, void *);
static void (*container_foreach)(void *, void (*)(void *, void *), void *);
static unsigned long (*container_get_type)(void);
static unsigned long (*button_get_type)(void);
static int (*is_a)(void *, unsigned long);
static const char *(*button_get_label)(void *);
static void (*button_clicked)(void *);
static void (*set_multiple)(void *, int);
static int (*set_folder)(void *, const char *);
static int (*set_filename)(void *, const char *);
static char *(*get_filename)(void *);
static void (*set_name)(void *, const char *);
static void (*object_ref_sink)(void *);
static void (*object_unref)(void *);
static void (*free_data)(void *);
static void *(*widget_get_window)(void *);
static NSView *(*native_view)(void *);
static void (*set_magnify)(void *, int (*)(void *, void *, void *), void *);

static void fail(const char *message)
{
    fprintf(stderr, "FAIL: %s\n", message);
    fflush(stderr);
    exit(1);
}

static void *symbol(const char *name)
{
    void *p = dlsym(RTLD_DEFAULT, name);
    if (!p) fail(name);
    return p;
}

static void log_path_bytes(const char *label, const char *path)
{
    if (!path) { printf("PATH %s: (null)\n", label); fflush(stdout); return; }
    size_t length = strlen(path);
    printf("PATH %s: bytes=%zu raw=", label, length);
    for (size_t i = 0; i < length && i < 1024; ++i) {
        unsigned char c = (unsigned char)path[i];
        if (c >= 32 && c < 127 && c != '\\') putchar(c);
        else printf("\\x%02x", c);
    }
    if (length > 1024) fputs("...(truncated)", stdout);
    putchar('\n');
    fflush(stdout);
}

typedef struct {
    CFStringRef windowTitle;
    CFStringRef buttonTitle;
    AXError result;
} AXSaveRequest;

static CFTypeRef ax_copy_value(AXUIElementRef element, CFStringRef attribute)
{
    CFTypeRef value = NULL;
    if (AXUIElementCopyAttributeValue(element, attribute, &value) != kAXErrorSuccess) {
        if (value) CFRelease(value);
        return NULL;
    }
    return value;
}

static BOOL ax_string_equal(CFTypeRef value, CFStringRef expected)
{
    return value && CFGetTypeID(value) == CFStringGetTypeID() && CFEqual(value, expected);
}

static BOOL ax_true(CFTypeRef value)
{
    return value && CFGetTypeID(value) == CFBooleanGetTypeID() && CFBooleanGetValue(value);
}

static const char *ax_text(CFTypeRef value, char *buffer, size_t size)
{
    if (!value || CFGetTypeID(value) != CFStringGetTypeID()) return "(absent)";
    if (!CFStringGetCString(value, buffer, size, kCFStringEncodingUTF8)) return "(long title)";
    return buffer;
}

/* AX requests to our own process run off the AppKit thread. The worker owns
 * its AX objects and uses only copied immutable input, never driver ivars. */
static void *press_save_accessibility(void *opaque)
{
    AXSaveRequest *request = opaque;
    AXUIElementRef app = AXUIElementCreateApplication(getpid());
    if (!app || AXUIElementSetMessagingTimeout(app, 0.5) != kAXErrorSuccess)
        fail("Cannot initialize bounded Accessibility access to the test process");
    const CFAbsoluteTime limit = CFAbsoluteTimeGetCurrent() + 8.0;
    unsigned attempts = 0;
    BOOL reportedWindow = NO;
    while (CFAbsoluteTimeGetCurrent() < limit) {
        ++attempts;
        CFTypeRef focused = NULL;
        AXError focusError = AXUIElementCopyAttributeValue(app, kAXFocusedWindowAttribute, &focused);
        CFArrayRef windows = NULL;
        AXError windowError = AXUIElementCopyAttributeValues(app, kAXWindowsAttribute, 0, 8, &windows);
        if (attempts == 1) {
            printf("AX scope query: focus_status=%d windows_status=%d windows=%ld\n",
                (int)focusError, (int)windowError, windows ? (long)CFArrayGetCount(windows) : 0L);
            fflush(stdout);
        }
        BOOL scoped = focusError == kAXErrorSuccess && focused && CFGetTypeID(focused) == AXUIElementGetTypeID() &&
            windowError == kAXErrorSuccess && windows &&
            CFArrayContainsValue(windows, CFRangeMake(0, CFArrayGetCount(windows)), focused);
        if (windows) CFRelease(windows);
        if (!scoped) {
            if (focused) CFRelease(focused);
            usleep(100000);
            continue;
        }
        AXUIElementRef window = (AXUIElementRef)focused;
        if (AXUIElementSetMessagingTimeout(window, 0.5) != kAXErrorSuccess)
            fail("Cannot bound Accessibility messaging for the focused test window");
        CFTypeRef role = ax_copy_value(window, kAXRoleAttribute);
        CFTypeRef title = ax_copy_value(window, kAXTitleAttribute);
        CFTypeRef modal = ax_copy_value(window, kAXModalAttribute);
        scoped = ax_string_equal(role, kAXWindowRole) &&
            (ax_string_equal(title, request->windowTitle) || ax_true(modal));
        if (scoped && !reportedWindow) {
            char text[256];
            printf("AX scoped focused window: title=%s modal=%d\n", ax_text(title, text, sizeof(text)), ax_true(modal));
            fflush(stdout);
            reportedWindow = YES;
        }
        if (role) CFRelease(role);
        if (title) CFRelease(title);
        if (modal) CFRelease(modal);
        if (!scoped) {
            CFRelease(window);
            usleep(100000);
            continue;
        }

        enum { MAX_NODES = 256, MAX_DEPTH = 12 };
        CFMutableArrayRef nodes = CFArrayCreateMutable(NULL, 0, &kCFTypeArrayCallBacks);
        unsigned depths[MAX_NODES] = {0};
        AXUIElementRef selected = NULL;
        unsigned matches = 0;
        BOOL complete = YES;
        CFArrayAppendValue(nodes, window);
        for (CFIndex index = 0; index < CFArrayGetCount(nodes); ++index) {
            if (CFAbsoluteTimeGetCurrent() >= limit) { complete = NO; break; }
            AXUIElementRef node = (AXUIElementRef)CFArrayGetValueAtIndex(nodes, index);
            if (AXUIElementSetMessagingTimeout(node, 0.5) != kAXErrorSuccess)
                fail("Cannot bound Accessibility messaging for a panel element");
            CFTypeRef nodeRole = ax_copy_value(node, kAXRoleAttribute);
            if (!nodeRole) { complete = NO; break; }
            if (ax_string_equal(nodeRole, kAXButtonRole)) {
                CFTypeRef nodeTitle = ax_copy_value(node, kAXTitleAttribute);
                CFTypeRef enabled = ax_copy_value(node, kAXEnabledAttribute);
                if (ax_string_equal(nodeTitle, request->buttonTitle) || ax_string_equal(nodeTitle, CFSTR("Save"))) {
                    char text[256];
                    printf("AX candidate: role=AXButton title=%s enabled=%d\n", ax_text(nodeTitle, text, sizeof(text)), ax_true(enabled));
                    fflush(stdout);
                    if (ax_true(enabled)) {
                        ++matches;
                        if (!selected) selected = (AXUIElementRef)CFRetain(node);
                    }
                }
                if (nodeTitle) CFRelease(nodeTitle);
                if (enabled) CFRelease(enabled);
            }
            CFRelease(nodeRole);
            CFIndex count = 0;
            AXError childrenError = AXUIElementGetAttributeValueCount(node, kAXChildrenAttribute, &count);
            if (childrenError == kAXErrorAttributeUnsupported || childrenError == kAXErrorNoValue)
                continue;
            if (childrenError != kAXErrorSuccess) { complete = NO; break; }
            if (!count) continue;
            if (depths[index] >= MAX_DEPTH || count > MAX_NODES - CFArrayGetCount(nodes))
                fail("Save-panel Accessibility traversal exceeded its depth or node bound");
            CFArrayRef children = NULL;
            childrenError = AXUIElementCopyAttributeValues(node, kAXChildrenAttribute, 0, count, &children);
            if (childrenError != kAXErrorSuccess || !children) { complete = NO; break; }
            for (CFIndex childIndex = 0; childIndex < CFArrayGetCount(children); ++childIndex) {
                CFTypeRef child = CFArrayGetValueAtIndex(children, childIndex);
                if (CFGetTypeID(child) != AXUIElementGetTypeID()) continue;
                if (CFArrayContainsValue(nodes, CFRangeMake(0, CFArrayGetCount(nodes)), child)) continue;
                depths[CFArrayGetCount(nodes)] = depths[index] + 1;
                CFArrayAppendValue(nodes, child);
            }
            CFRelease(children);
        }
        if (attempts == 1 || matches) {
            printf("AX traversal: nodes=%ld enabled_matches=%u complete=%d\n", (long)CFArrayGetCount(nodes), matches, complete);
            fflush(stdout);
        }
        CFRelease(nodes);
        CFRelease(window);
        if (complete && matches > 1) fail("More than one enabled Save button matched in the focused panel");
        if (complete && matches == 1 && CFAbsoluteTimeGetCurrent() < limit) {
            /* The sole matching enabled button is retained beyond traversal.
             * AXPress follows its normal UI action; only GTK's actual returned
             * response and filename can satisfy the acceptance check. */
            if (AXUIElementSetMessagingTimeout(selected, 2.0) != kAXErrorSuccess)
                fail("Cannot bound Accessibility Save-button action time");
            request->result = AXUIElementPerformAction(selected, kAXPressAction);
            printf("AX action: role=AXButton action=AXPress status=%d\n", (int)request->result);
            fflush(stdout);
            CFRelease(selected);
            CFRelease(app);
            return request;
        }
        if (selected) CFRelease(selected);
        usleep(100000);
    }
    CFRelease(app);
    fail("Save acceptance unverified: no unique enabled Save button was available in the test process's focused native panel within 8 seconds");
    return NULL;
}

static void *press_save_accessibility_thread(void *opaque)
{
    @autoreleasepool {
        return press_save_accessibility(opaque);
    }
}

@interface PanelDriver : NSObject {
@public
    int action;
    BOOL multiple;
    BOOL accept;
    BOOL observed;
    BOOL acted;
    BOOL prepared;
    BOOL panelClosed;
    BOOL axThreadStarted;
    pthread_t axThread;
    NSString *directory;
    NSString *filename;
    NSDate *deadline;
}
- (void)tick:(NSTimer *)timer;
@end

/* A direct responder-method probe: this does not synthesize system input or
 * claim to test a physical trackpad, editor hit testing or zoom anchoring. */
@interface MagnifyProbeEvent : NSEvent
@end
@implementation MagnifyProbeEvent
- (NSEventType)type { return NSEventTypeMagnify; }
- (CGFloat)magnification { return 0.25; }
- (NSEventPhase)phase { return NSEventPhaseChanged; }
@end

static int magnify_callback(void *window, void *opaque_event, void *data)
{
    NSEvent *event = (NSEvent *)opaque_event;
    if (!window || [event type] != NSEventTypeMagnify || [event magnification] != 0.25)
        fail("Native magnification callback did not preserve its event");
    ++*(int *)data;
    return 1;
}

static void check_scoped_magnification(void)
{
    void *window = window_new(0);
    object_ref_sink(window);
    widget_show_all(window);
    void *gdk_window = widget_get_window(window);
    NSView *view = native_view(gdk_window);
    if (!view || ![view respondsToSelector:@selector(magnifyWithEvent:)])
        fail("Native window does not provide magnification delivery");
    int count = 0;
    MagnifyProbeEvent *event = [MagnifyProbeEvent new];
    set_magnify(gdk_window, magnify_callback, &count);
    [view magnifyWithEvent:event];
    if (count != 1) fail("Registered window did not receive native magnification");
    set_magnify(gdk_window, NULL, NULL);
    [view magnifyWithEvent:event];
    if (count != 1) fail("Cleared native magnification callback remained active");
    [event release];
    widget_destroy(window);
    object_unref(window);
    puts("PASS window-scoped magnification callback delivery and removal");
}

@implementation PanelDriver
- (void)dealloc
{
    [directory release];
    [filename release];
    [deadline release];
    [super dealloc];
}
- (void)tick:(NSTimer *)timer
{
    if ([deadline timeIntervalSinceNow] <= 0) {
        if (accept && panelClosed)
            fail("Save panel closed during Accessibility acceptance, but GtkFileChooser did not return a response");
        if (accept && acted)
            fail("Save acceptance could not be verified: the panel stayed open during authorized Accessibility acceptance; no modal result was forced");
        if (accept && observed)
            fail("Save acceptance automation unavailable: the visible panel did not become the key window");
        fail("Native panel did not complete within 12 seconds");
    }
    for (NSWindow *window in [NSApp windows]) {
        if (![window isKindOfClass:[NSSavePanel class]] || ![window isVisible]) continue;
        NSSavePanel *panel = (NSSavePanel *)window;
        BOOL isOpen = [panel isKindOfClass:[NSOpenPanel class]];
        if ((action == SAVE) == isOpen) fail("Wrong AppKit panel class");
        if (isOpen) {
            NSOpenPanel *open = (NSOpenPanel *)panel;
            BOOL folders = action == FOLDER || action == CREATE_FOLDER;
            if ([open canChooseDirectories] != folders || [open canChooseFiles] == folders)
                fail("Incorrect file/folder selection mode");
            if ([open allowsMultipleSelection] != multiple)
                fail("Incorrect multi-selection mode");
        }
        if (!observed) {
            printf("OBSERVED AppKit panel=%s key=%d active=%d\n",
                [NSStringFromClass([panel class]) UTF8String], [panel isKeyWindow], [NSApp isActive]);
            fflush(stdout);
            observed = YES;
        }
        if (acted) return;
        if (accept) {
            if (!prepared) {
                /* The GTK API has already supplied the folder and filename.
                 * Allow a run-loop turn for the remote panel to become key. */
                prepared = YES;
                [NSApp activateIgnoringOtherApps:YES];
                [panel makeKeyAndOrderFront:nil];
                printf("PREPARED save name=%s directory=%s\n",
                    [[panel nameFieldStringValue] UTF8String],
                    [[[panel directoryURL] path] UTF8String]);
                fflush(stdout);
                return;
            }
            if (![panel isKeyWindow]) return;
            if (![[panel nameFieldStringValue] isEqualToString:filename])
                fail("Save panel did not receive the filename configured through GtkFileChooser");

            /* Use only Accessibility authorization already held by this
             * process. No permission request or global event injection. */
            BOOL trusted = AXIsProcessTrusted();
            printf("EXISTING authorization: accessibility_trusted=%d\n", trusted);
            fflush(stdout);
            if (!trusted)
                fail("Save acceptance unverified: this test process lacks existing Accessibility trust; no permission was requested and no action was performed");

            AXSaveRequest *request = calloc(1, sizeof(*request));
            if (!request) fail("Cannot allocate Accessibility Save request");
            NSString *windowTitle = [panel title];
            NSString *buttonTitle = [panel prompt];
            request->windowTitle = CFStringCreateCopy(NULL, (CFStringRef)(windowTitle ? windowTitle : @""));
            request->buttonTitle = CFStringCreateCopy(NULL, (CFStringRef)([buttonTitle length] ? buttonTitle : @"Save"));
            if (!request->windowTitle || !request->buttonTitle)
                fail("Cannot copy Accessibility Save request labels");
            request->result = kAXErrorFailure;
            acted = YES;
            printf("STARTING authorized AX Save search: pid=%d key=%d active=%d responder=%s\n",
                getpid(), [panel isKeyWindow], [NSApp isActive],
                [NSStringFromClass([[panel firstResponder] class]) UTF8String]);
            fflush(stdout);
            if (pthread_create(&axThread, NULL, press_save_accessibility_thread, request) != 0)
                fail("Cannot start the Accessibility Save worker");
            axThreadStarted = YES;
        } else {
            acted = YES;
            [panel cancel:nil];
        }
        return;
    }
    if (accept && acted && !panelClosed) {
        panelClosed = YES;
        puts("OBSERVED save panel closed; waiting for GTK response");
        fflush(stdout);
    }
}
@end

static NSTimer *start_driver(PanelDriver *driver)
{
    /* GDK drains its own autorelease pool when entering the GTK main loop.
     * Everything used after that entry must have explicit ownership. */
    [driver->deadline release];
    driver->deadline = [[NSDate dateWithTimeIntervalSinceNow:12] retain];
    NSTimer *timer = [[NSTimer timerWithTimeInterval:0.1 target:driver
        selector:@selector(tick:) userInfo:nil repeats:YES] retain];
    [[NSRunLoop mainRunLoop] addTimer:timer forMode:NSDefaultRunLoopMode];
    [[NSRunLoop mainRunLoop] addTimer:timer forMode:NSModalPanelRunLoopMode];
    return timer;
}

static void check_dialog(int action, BOOL multiple, BOOL accept, NSString *directory)
{
    printf("RUN dialog action=%d multiple=%d accept=%d\n", action, multiple, accept);
    fflush(stdout);
    PanelDriver *driver = [PanelDriver new];
    driver->action = action;
    driver->multiple = multiple;
    driver->accept = accept;
    driver->directory = [directory copy];
    driver->filename = [@"KM native save café.wav" retain];
    void *dialog = chooser_new("KM native panel check", NULL, action,
        "Cancel", CANCEL, "Select", ACCEPT, NULL);
    if (!dialog) fail("Could not construct chooser dialog");
    object_ref_sink(dialog);
    if (!set_folder(dialog, [directory fileSystemRepresentation])) fail("Cannot set initial directory");
    if (action == OPEN) set_multiple(dialog, multiple);
    if (action == SAVE) set_name(dialog, [driver->filename UTF8String]);
    NSTimer *timer = start_driver(driver);
    int response = dialog_run(dialog);
    printf("RETURNED GTK response=%d\n", response);
    fflush(stdout);
    [timer invalidate];
    [timer release];
    if (driver->axThreadStarted) {
        void *result = NULL;
        if (pthread_join(driver->axThread, &result) != 0 || !result)
            fail("Cannot join the Accessibility Save worker");
        driver->axThreadStarted = NO;
        AXSaveRequest *request = result;
        AXError actionResult = request->result;
        CFRelease(request->windowTitle);
        CFRelease(request->buttonTitle);
        free(request);
        if (actionResult != kAXErrorSuccess)
            fail("The Accessibility Save-button press did not report success");
    }
    if (!driver->observed) fail("Chooser returned without presenting an AppKit panel");
    if (response != (accept ? ACCEPT : CANCEL)) fail("Incorrect GTK response returned from native panel");
    if (action == OPEN && !multiple && !accept) {
        /* Ardour retries a dialog after an unsuccessful export without
         * hiding the GTK object first. The native panel must reopen. */
        driver->observed = NO;
        driver->acted = NO;
        timer = start_driver(driver);
        response = dialog_run(dialog);
        [timer invalidate];
        [timer release];
        if (!driver->observed || response != CANCEL)
            fail("Re-running a visible chooser did not reopen its native panel");
    }
    if (accept) {
        char *chosen = get_filename(dialog);
        NSString *expected = [directory stringByAppendingPathComponent:driver->filename];
        const char *expectedNative = [expected fileSystemRepresentation];
        log_path_bytes("chosen", chosen);
        log_path_bytes("expected-filesystem", expectedNative);
        log_path_bytes("expected-UTF8", [expected UTF8String]);
        BOOL samePath = chosen && expectedNative && strcmp(chosen, expectedNative) == 0;
        NSString *chosenPath = chosen ? [[NSFileManager defaultManager]
            stringWithFileSystemRepresentation:chosen length:strlen(chosen)] : nil;
        if (!samePath && chosenPath && [chosenPath isAbsolutePath]) {
            /* Save panels may resolve /var to /private/var or normalize
             * Unicode. Accept only the same existing directory and the same
             * canonically equivalent basename; do not fold case or spelling. */
            NSString *chosenParent = [chosenPath stringByDeletingLastPathComponent];
            struct stat chosenStat, expectedStat;
            samePath = stat([chosenParent fileSystemRepresentation], &chosenStat) == 0 &&
                stat([directory fileSystemRepresentation], &expectedStat) == 0 &&
                S_ISDIR(chosenStat.st_mode) && S_ISDIR(expectedStat.st_mode) &&
                chosenStat.st_dev == expectedStat.st_dev && chosenStat.st_ino == expectedStat.st_ino &&
                [[[chosenPath lastPathComponent] precomposedStringWithCanonicalMapping]
                    isEqualToString:[[expected lastPathComponent] precomposedStringWithCanonicalMapping]];
            if (samePath) puts("PATH matched existing parent identity and canonical basename");
        } else if (samePath) {
            puts("PATH matched native filesystem bytes");
        }
        if (!samePath)
            fail("Native save filename did not round-trip through GtkFileChooser");
        if ([[NSFileManager defaultManager] fileExistsAtPath:expected] ||
            (chosenPath && [[NSFileManager defaultManager] fileExistsAtPath:chosenPath]))
            fail("Chooser unexpectedly wrote a file");
        free_data(chosen);
    }
    widget_hide(dialog);
    widget_destroy(dialog);
    object_unref(dialog);
    [driver release];
    printf("PASS dialog action=%d multiple=%d accept=%d\n", action, multiple, accept);
    fflush(stdout);
}

static void find_choose_button(void *widget, void *result)
{
    if (*(void **)result) return;
    if (is_a(widget, button_get_type())) {
        const char *label = button_get_label(widget);
        if (label && (strstr(label, "Choose") || strstr(label, "Browse"))) {
            *(void **)result = widget;
            return;
        }
    }
    if (is_a(widget, container_get_type())) container_foreach(widget, find_choose_button, result);
}

static void check_embedded(NSString *directory)
{
    puts("RUN embedded native browse and cancellation");
    fflush(stdout);
    void *window = window_new(0);
    object_ref_sink(window);
    void *chooser = chooser_widget_new(OPEN);
    container_add(window, chooser);
    widget_show_all(window);
    NSString *existing = [[directory stringByAppendingPathComponent:@"existing.wav"] retain];
    if (!set_filename(chooser, [existing fileSystemRepresentation])) fail("Cannot preselect embedded file");
    void *button = NULL;
    find_choose_button(chooser, &button);
    if (!button) fail("Embedded chooser has no native browse button");
    PanelDriver *driver = [PanelDriver new];
    driver->action = OPEN;
    NSTimer *timer = start_driver(driver);
    button_clicked(button);
    [timer invalidate];
    [timer release];
    if (!driver->observed) fail("Embedded chooser did not open an NSOpenPanel");
    char *chosen = get_filename(chooser);
    if (!chosen || ![[NSString stringWithUTF8String:chosen] isEqualToString:existing])
        fail("Cancellation changed the embedded chooser's previous selection");
    free_data(chosen);
    [existing release];
    widget_destroy(window);
    object_unref(window);
    [driver release];
    puts("PASS embedded native browse and cancellation preserve selection");
}

int main(int argc, char **argv)
{
    @autoreleasepool {
        if (argc != 3) fail("Usage: native_file_panels <packaged libytk.dylib> <temporary directory>");
        if (!dlopen(argv[1], RTLD_NOW | RTLD_GLOBAL)) fail(dlerror());
        int (*init)(int *, char ***) = symbol("gtk_init_check");
        int gtk_argc = 1;
        char **gtk_argv = argv;
        if (!init(&gtk_argc, &gtk_argv)) fail("GTK initialization failed");
#define LOAD(variable, name) variable = symbol(name)
        LOAD(chooser_new, "gtk_file_chooser_dialog_new");
        LOAD(chooser_widget_new, "gtk_file_chooser_widget_new");
        LOAD(dialog_run, "gtk_dialog_run");
        LOAD(widget_destroy, "gtk_widget_destroy");
        LOAD(widget_show_all, "gtk_widget_show_all");
        LOAD(widget_hide, "gtk_widget_hide");
        LOAD(window_new, "gtk_window_new");
        LOAD(container_add, "gtk_container_add");
        LOAD(container_foreach, "gtk_container_foreach");
        LOAD(container_get_type, "gtk_container_get_type");
        LOAD(button_get_type, "gtk_button_get_type");
        LOAD(is_a, "g_type_check_instance_is_a");
        LOAD(button_get_label, "gtk_button_get_label");
        LOAD(button_clicked, "gtk_button_clicked");
        LOAD(set_multiple, "gtk_file_chooser_set_select_multiple");
        LOAD(set_folder, "gtk_file_chooser_set_current_folder");
        LOAD(set_filename, "gtk_file_chooser_set_filename");
        LOAD(get_filename, "gtk_file_chooser_get_filename");
        LOAD(set_name, "gtk_file_chooser_set_current_name");
        LOAD(object_ref_sink, "g_object_ref_sink");
        LOAD(object_unref, "g_object_unref");
        LOAD(free_data, "g_free");
        LOAD(widget_get_window, "gtk_widget_get_window");
        LOAD(native_view, "gdk_quartz_window_get_nsview");
        LOAD(set_magnify, "gdk_quartz_window_set_magnify_callback");
        /* gtk_init_check creates NSApplication but does not finish launching
         * it. Ardour calls gtk_application_ready(), which performs this step;
         * this standalone driver must likewise complete AppKit startup before
         * exercising native panels or querying its Accessibility window tree. */
        printf("INITIAL native activation policy=%ld\n", (long)[NSApp activationPolicy]);
        fflush(stdout);
        if ([NSApp activationPolicy] != NSApplicationActivationPolicyRegular &&
            ![NSApp setActivationPolicy:NSApplicationActivationPolicyRegular])
            fail("Cannot establish the native test application's activation policy");
        [NSApp finishLaunching];
        [NSApp activateIgnoringOtherApps:YES];
        puts("FINISHED native test application startup");
        fflush(stdout);
        /* gtk_init_check creates a GDK autorelease pool inside this outer
         * pool; a convenience NSString would be freed at the first run(). */
        NSString *directory = [[NSString alloc] initWithUTF8String:argv[2]];
        if (!directory) fail("Temporary directory is not valid UTF-8");
        check_dialog(OPEN, NO, NO, directory);
        check_dialog(OPEN, YES, NO, directory);
        check_dialog(FOLDER, NO, NO, directory);
        check_dialog(CREATE_FOLDER, NO, NO, directory);
        check_dialog(SAVE, NO, NO, directory);
        check_embedded(directory);
        puts("RUN window-scoped magnification callback");
        fflush(stdout);
        check_scoped_magnification();
        /* Keep acceptance last: an unsupported automation route must not
         * prevent the independent embedded and responder checks from running. */
        check_dialog(SAVE, NO, YES, directory);
        [directory release];
        puts("PASS all packaged native file panel checks");
    }
    return 0;
}
