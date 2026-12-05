/* Exercise the public chooser API in the exact packaged libytk.
 * The small test driver is compiled on the validation host, outside the app.
 * It never changes or re-signs the production bundle or requests permission.
 * Save acceptance requires pre-existing Accessibility/event-posting access;
 * the other checks need neither that access nor user input.
 */
#import <Cocoa/Cocoa.h>
#import <ApplicationServices/ApplicationServices.h>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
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

@interface PanelDriver : NSObject {
@public
    int action;
    BOOL multiple;
    BOOL accept;
    BOOL observed;
    BOOL acted;
    BOOL prepared;
    BOOL panelClosed;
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
            fail("Save panel closed after Return, but GtkFileChooser did not return a response");
        if (accept && acted)
            fail("Save acceptance could not be verified: the panel stayed open after authorized WindowServer Return delivery; no modal result was forced");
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

            /* Previous runner checks did not accept in-process synthetic NSEvents.
             * Use WindowServer delivery only with authorization already held
             * by this driver. These public queries never request permission. */
            BOOL trusted = AXIsProcessTrusted();
            BOOL canPost = CGPreflightPostEventAccess();
            printf("EXISTING authorization: accessibility_trusted=%d event_posting=%d\n", trusted, canPost);
            fflush(stdout);
            if (!trusted)
                fail("Save acceptance unverified: this test process lacks existing Accessibility trust; no permission was requested and no event was posted");
            if (!canPost)
                fail("Save acceptance unverified: this test process lacks existing event-posting permission; no permission was requested and no event was posted");

            CGEventRef down = CGEventCreateKeyboardEvent(NULL, (CGKeyCode)36, YES);
            CGEventRef up = CGEventCreateKeyboardEvent(NULL, (CGKeyCode)36, NO);
            if (!down || !up) fail("Could not construct public Return key events");
            CGEventSetFlags(down, 0);
            CGEventSetFlags(up, 0);
            acted = YES;
            printf("POSTING authorized Return to test process: pid=%d key=%d active=%d responder=%s\n",
                getpid(), [panel isKeyWindow], [NSApp isActive],
                [NSStringFromClass([[panel firstResponder] class]) UTF8String]);
            fflush(stdout);
            CGEventPostToPid(getpid(), down);
            CGEventPostToPid(getpid(), up);
            CFRelease(down);
            CFRelease(up);
            printf("RETURNED authorized Return delivery: panel_visible=%d\n", [panel isVisible]);
            fflush(stdout);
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
        if (!chosen || ![[NSString stringWithUTF8String:chosen] isEqualToString:expected])
            fail("Native save filename did not round-trip through GtkFileChooser");
        free_data(chosen);
        if ([[NSFileManager defaultManager] fileExistsAtPath:expected])
            fail("Chooser unexpectedly wrote a file");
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
