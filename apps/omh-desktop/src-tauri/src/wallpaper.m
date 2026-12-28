// Only a flattened, orientation-corrected JPEG enters Desktop's private storage.
// ImageIO never receives a URL or the user's original metadata as output options.
#import <Foundation/Foundation.h>
#import <CoreGraphics/CoreGraphics.h>
#import <ImageIO/ImageIO.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

static const char wallpaper[] = "chat-background.jpg";
static const size_t sourceLimit = 32 * 1024 * 1024;
static const size_t previewLimit = 4 * 1024 * 1024;
static const size_t longestSide = 2560;

static NSData *readBounded(int dir, const char *name, size_t limit) {
    int fd = openat(dir, name, O_RDONLY | O_NOFOLLOW_ANY | O_NONBLOCK | O_CLOEXEC);
    if (fd < 0) return nil;
    struct stat file;
    if (fstat(fd, &file) != 0 || !S_ISREG(file.st_mode) || file.st_size <= 0 ||
        (uint64_t)file.st_size > limit || (dir != AT_FDCWD && file.st_nlink != 1)) {
        close(fd);
        return nil;
    }
    NSMutableData *data = [NSMutableData dataWithLength:(size_t)file.st_size];
    size_t offset = 0;
    while (offset < data.length) {
        ssize_t n = read(fd, (uint8_t *)data.mutableBytes + offset, data.length - offset);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        offset += n;
    }
    close(fd);
    return offset == data.length ? data : nil;
}

// ImageIO can decode a partially written JPEG as an otherwise valid image.
// Check its end marker before replacing a previously good wallpaper.
static bool rasterBytes(NSData *data, bool saved) {
    const uint8_t *bytes = data.bytes;
    size_t count = data.length;
    if (count < 12) return false;
    if (bytes[0] == 0xff && bytes[1] == 0xd8) {
        while (count && (bytes[count - 1] == '\r' || bytes[count - 1] == '\n')) --count;
        return count >= 4 && bytes[count - 2] == 0xff && bytes[count - 1] == 0xd9;
    }
    if (saved) return false;
    if (!memcmp(bytes, "\x89PNG\r\n\x1a\n", 8))
        return !memcmp(bytes + count - 8, "IEND\xae\x42\x60\x82", 8);
    return (!memcmp(bytes, "RIFF", 4) && !memcmp(bytes + 8, "WEBP", 4)) ||
           !memcmp(bytes + 4, "ftyp", 4);
}

static bool validImage(CGImageSourceRef source, bool saved) {
    if (!source || CGImageSourceGetCount(source) != 1 ||
        CGImageSourceGetStatus(source) != kCGImageStatusComplete) return false;
    NSString *type = (__bridge NSString *)CGImageSourceGetType(source);
    if (![type isEqualToString:@"public.jpeg"] &&
        (saved || ![@[@"public.png", @"org.webmproject.webp", @"public.heic", @"public.heif"]
                    containsObject:type])) return false;
    NSDictionary *properties = CFBridgingRelease(CGImageSourceCopyPropertiesAtIndex(source, 0, NULL));
    uint64_t width = [properties[(__bridge NSString *)kCGImagePropertyPixelWidth] unsignedLongLongValue];
    uint64_t height = [properties[(__bridge NSString *)kCGImagePropertyPixelHeight] unsignedLongLongValue];
    uint64_t side = saved ? longestSide : 16384;
    return width && height && width <= side && height <= side && width * height <= 64000000;
}

static NSData *normalizedImage(CGImageSourceRef source) {
    NSDictionary *options = @{
        (__bridge NSString *)kCGImageSourceCreateThumbnailFromImageAlways: @YES,
        (__bridge NSString *)kCGImageSourceCreateThumbnailWithTransform: @YES,
        (__bridge NSString *)kCGImageSourceThumbnailMaxPixelSize: @(longestSide),
    };
    CGImageRef thumb = CGImageSourceCreateThumbnailAtIndex(source, 0, (__bridge CFDictionaryRef)options);
    if (!thumb) return nil;
    size_t w = CGImageGetWidth(thumb), h = CGImageGetHeight(thumb);
    CGColorSpaceRef space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef ctx = CGBitmapContextCreate(NULL, w, h, 8, 0, space, (CGBitmapInfo)kCGImageAlphaNoneSkipLast);
    CGColorSpaceRelease(space);
    if (!ctx) {
        CGImageRelease(thumb);
        return nil;
    }
    // Draw into fresh, opaque pixels. A source profile, path, GPS, EXIF or
    // thumbnail must never be copied through to the persisted background.
    CGContextSetRGBFillColor(ctx, .07, .07, .08, 1);
    CGContextFillRect(ctx, CGRectMake(0, 0, w, h));
    CGContextDrawImage(ctx, CGRectMake(0, 0, w, h), thumb);
    CGImageRelease(thumb);
    CGImageRef flat = CGBitmapContextCreateImage(ctx);
    CGContextRelease(ctx);
    if (!flat) return nil;
    NSMutableData *jpeg = [NSMutableData data];
    for (NSNumber *quality in @[@0.84, @0.62]) {
        jpeg.length = 0;
        CGImageDestinationRef dest = CGImageDestinationCreateWithData(
            (__bridge CFMutableDataRef)jpeg, CFSTR("public.jpeg"), 1, NULL);
        if (!dest) break;
        NSDictionary *settings = @{(__bridge NSString *)kCGImageDestinationLossyCompressionQuality: quality};
        CGImageDestinationAddImage(dest, flat, (__bridge CFDictionaryRef)settings);
        bool success = CGImageDestinationFinalize(dest);
        CFRelease(dest);
        if (success && jpeg.length && jpeg.length <= previewLimit) {
            CGImageRelease(flat);
            return jpeg;
        }
    }
    CGImageRelease(flat);
    return nil;
}

// Pin the directory before any background read, rename or unlink.
static int storageDirectory(const char *root, bool create) {
    int flags = O_RDONLY | O_DIRECTORY | O_NOFOLLOW_ANY | O_CLOEXEC;
    int fd = open(root, flags);
    if (fd >= 0 || !create || errno != ENOENT) return fd;
    NSString *path = [NSFileManager.defaultManager stringWithFileSystemRepresentation:root length:strlen(root)];
    // A clean installation may have no Application Support directory yet.
    fd = open("/", flags);
    for (NSString *component in path.pathComponents) {
        if ([component isEqualToString:@"/"]) continue;
        if (fd < 0) return -1;
        const char *name = component.fileSystemRepresentation;
        int next = openat(fd, name, flags);
        if (next < 0 && errno == ENOENT && (mkdirat(fd, name, 0700) == 0 || errno == EEXIST))
            next = openat(fd, name, flags);
        close(fd);
        fd = next;
    }
    return fd;
}

static bool replaceBackground(int dir, NSData *jpeg) {
    NSString *temp = [@".background-" stringByAppendingString:NSUUID.UUID.UUIDString];
    const char *name = temp.fileSystemRepresentation;
    int fd = openat(dir, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) return false;
    size_t offset = 0;
    while (offset < jpeg.length) {
        ssize_t n = write(fd, (const uint8_t *)jpeg.bytes + offset, jpeg.length - offset);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        offset += n;
    }
    bool ok = offset == jpeg.length && fsync(fd) == 0;
    if (close(fd) == 0 && ok && renameat(dir, name, dir, wallpaper) == 0) return true;
    unlinkat(dir, name, 0);
    return false;
}

// Return 0 for success, 1 for an unreadable selection, 2 for local storage errors.
// The caller copies the returned NUL-terminated string and releases it below.
int omh_wallpaper(const char *root, const char *picked, bool clear, char **result) {
    @autoreleasepool {
        *result = NULL;
        int dir = storageDirectory(root, picked != NULL);
        if (dir < 0) return !picked && errno == ENOENT ? 0 : 2;
        @try {
            struct stat file;
            if (fstatat(dir, wallpaper, &file, AT_SYMLINK_NOFOLLOW) == 0) {
                if (!S_ISREG(file.st_mode) || file.st_nlink != 1) return 2;
                struct stat selection;
                if (picked && lstat(picked, &selection) == 0 &&
                    selection.st_dev == file.st_dev && selection.st_ino == file.st_ino) return 1;
            } else if (errno != ENOENT) return 2;
            else if (!picked) return 0;
            if (clear) return unlinkat(dir, wallpaper, 0) == 0 ? 0 : 2;
            NSData *data = picked ? readBounded(AT_FDCWD, picked, sourceLimit)
                                  : readBounded(dir, wallpaper, previewLimit);
            if (!data || !rasterBytes(data, picked == NULL)) return picked ? 1 : 2;
            NSDictionary *options = @{(__bridge NSString *)kCGImageSourceShouldCache: @NO};
            CGImageSourceRef source = CGImageSourceCreateWithData(
                (__bridge CFDataRef)data, (__bridge CFDictionaryRef)options);
            if (!source) return picked ? 1 : 2;
            NSData *jpeg = nil;
            if (validImage(source, picked == NULL)) jpeg = picked ? normalizedImage(source) : data;
            CFRelease(source);
            if (!jpeg) return picked ? 1 : 2;
            if (picked && !replaceBackground(dir, jpeg)) return 2;
            *result = strdup([jpeg base64EncodedStringWithOptions:0].UTF8String);
            return *result ? 0 : 2;
        } @catch (NSException *exception) {
            return picked ? 1 : 2;
        } @finally {
            close(dir);
        }
    }
}

void omh_wallpaper_free(char *encoded) {
    free(encoded);
}
