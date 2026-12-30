#import <AppKit/AppKit.h>

// Only the main window can opt in. Keep the user's preference while macOS
// requires an opaque window and restore it when that setting changes.
static __weak NSWindow *translucentWindow;
static uint8_t requestedTransparency;
static id displayObserver;

static void refreshTransparency(void) {
    BOOL reduce = NSWorkspace.sharedWorkspace.accessibilityDisplayShouldReduceTransparency;
    translucentWindow.alphaValue = reduce ? 1.0 : 1.0 - requestedTransparency / 100.0;
}

bool omh_window_transparency(void *handle, uint8_t percent) {
    if (!handle || percent > 15) return false;
    void (^apply)(void) = ^{
        @autoreleasepool {
            NSNotificationCenter *center = NSWorkspace.sharedWorkspace.notificationCenter;
            translucentWindow = (__bridge NSWindow *)handle;
            requestedTransparency = percent;
            if (percent && !displayObserver) {
                displayObserver = [center addObserverForName:NSWorkspaceAccessibilityDisplayOptionsDidChangeNotification
                    object:nil queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *note) {
                        refreshTransparency();
                    }];
            } else if (!percent && displayObserver) {
                [center removeObserver:displayObserver];
                displayObserver = nil;
            }
            refreshTransparency();
        }
    };
    if (NSThread.isMainThread) apply();
    else dispatch_sync(dispatch_get_main_queue(), apply);
    return true;
}

// NSApplication retains the icon for the running process. Setting it to nil
// restores the original bundle icon without modifying the signed application.
bool omh_dock_icon(const uint8_t *bytes, size_t length) {
    if ((bytes == NULL) != (length == 0)) return false;
    __block bool applied = false;
    void (^apply)(void) = ^{
        @autoreleasepool {
            if (!NSApp) return;
            NSImage *image = nil;
            if (bytes) {
                NSData *data = [NSData dataWithBytes:bytes length:length];
                image = [[NSImage alloc] initWithData:data];
                if (!image.valid) return;
            }
            NSApp.applicationIconImage = image;
            applied = true;
        }
    };
    if (NSThread.isMainThread) apply();
    else dispatch_sync(dispatch_get_main_queue(), apply);
    return applied;
}
