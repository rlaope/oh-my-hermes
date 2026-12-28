#import <AppKit/AppKit.h>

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
