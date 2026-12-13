#import <Foundation/Foundation.h>
#import <Security/Security.h>
#import <WebKit/WebKit.h>
#import <objc/runtime.h>
#include <string.h>

@interface OmherMediaPermissions : NSObject <WKUIDelegate>
@end

@implementation OmherMediaPermissions
- (void)webView:(WKWebView *)webView
    requestMediaCapturePermissionForOrigin:(WKSecurityOrigin *)origin
                          initiatedByFrame:(WKFrameInfo *)frame
                                       type:(WKMediaCaptureType)type
                            decisionHandler:(void (^)(WKPermissionDecision))decide {
    BOOL bundledMainFrame = frame.isMainFrame && origin.port == 0 &&
        [origin.protocol isEqualToString:@"tauri"] &&
        [origin.host isEqualToString:@"localhost"];
    decide(bundledMainFrame && type == WKMediaCaptureTypeMicrophone
        ? WKPermissionDecisionGrant
        : WKPermissionDecisionDeny);
}
@end

extern "C" void omher_install_media_permissions(void *handle) {
    WKWebView *webView = (__bridge WKWebView *)handle;
    static char delegateKey;
    OmherMediaPermissions *delegate = [OmherMediaPermissions new];
    objc_setAssociatedObject(webView, &delegateKey, delegate, OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    webView.UIDelegate = delegate;
#if !__has_feature(objc_arc)
    [delegate release];
#endif
}

// This identity stays in the local Keychain and is available only while the device is unlocked.
static NSDictionary *identityQuery() {
    return @{
        (__bridge NSString *)kSecClass: (__bridge NSString *)kSecClassGenericPassword,
        (__bridge NSString *)kSecAttrService: @"dev.ohmyhermes.omher.mobile",
        (__bridge NSString *)kSecAttrAccount: @"ssh-identity-v1",
    };
}

extern "C" long omher_read_ssh_identity(unsigned char *buffer, size_t capacity) {
    @autoreleasepool {
        NSMutableDictionary *query = [NSMutableDictionary dictionaryWithDictionary:identityQuery()];
        query[(__bridge NSString *)kSecReturnData] = @YES;
        query[(__bridge NSString *)kSecMatchLimit] = (__bridge NSString *)kSecMatchLimitOne;
        CFTypeRef result = NULL;
        OSStatus status = SecItemCopyMatching((__bridge CFDictionaryRef)query, &result);
        if (status == errSecItemNotFound) return 0;
        if (status != errSecSuccess || !result) return -1;
        NSData *data = (__bridge NSData *)result;
        NSUInteger count = data.length;
        if (count > 0 && count <= capacity) memcpy(buffer, data.bytes, count);
        CFRelease(result);
        return count > 0 && count <= capacity ? (long)count : -1;
    }
}

extern "C" bool omher_store_ssh_identity(const unsigned char *buffer, size_t count) {
    @autoreleasepool {
        NSMutableDictionary *query = [NSMutableDictionary dictionaryWithDictionary:identityQuery()];
        query[(__bridge NSString *)kSecValueData] = [NSData dataWithBytes:buffer length:count];
        query[(__bridge NSString *)kSecAttrAccessible] =
            (__bridge NSString *)kSecAttrAccessibleWhenUnlockedThisDeviceOnly;
        return SecItemAdd((__bridge CFDictionaryRef)query, NULL) == errSecSuccess;
    }
}

// App Intents write a one-shot tab selection. A shortcut never authorizes voice capture.
extern "C" int omher_take_shortcut(void) {
    @autoreleasepool {
        NSUserDefaults *defaults = [NSUserDefaults standardUserDefaults];
        NSString *action = [defaults stringForKey:@"omher.pendingShortcut"];
        NSTimeInterval writtenAt = [defaults doubleForKey:@"omher.pendingShortcutAt"];
        if (action == nil) return 0;
        [defaults removeObjectForKey:@"omher.pendingShortcut"];
        [defaults removeObjectForKey:@"omher.pendingShortcutAt"];
        NSTimeInterval age = [[NSDate date] timeIntervalSince1970] - writtenAt;
        if (!(age >= 0 && age <= 60)) return 0;
        if ([action isEqualToString:@"bots"]) return 1;
        if ([action isEqualToString:@"voice"]) return 2;
        return 0;
    }
}
