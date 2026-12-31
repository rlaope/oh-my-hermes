// The main queue owns the recording. AVAudioEngine hands audio buffers directly
// to an explicitly on-device request. Audio never goes through the renderer.
#import <AppKit/AppKit.h>
#import <AVFoundation/AVFoundation.h>
#import <Speech/Speech.h>

typedef void (*OMHReply)(uint32_t, int32_t, const char *);
enum { Listening, Finishing, Final, Cancelled, Failed };

@interface OMHRecorder : NSObject
@property(nonatomic) uint32_t token;
@property(nonatomic) OMHReply callback;
@property(nonatomic, strong) SFSpeechRecognizer *recognizer;
@property(nonatomic, strong) SFSpeechAudioBufferRecognitionRequest *request;
@property(nonatomic, strong) SFSpeechRecognitionTask *task;
@property(nonatomic, strong) AVAudioEngine *engine;
@property(nonatomic) BOOL tapped;
- (void)authorize;
- (void)finish;
- (void)complete:(int32_t)event text:(NSString *)text;
@end

static OMHRecorder *current;

@implementation OMHRecorder
- (void)stopInput {
    if (!_engine) return;
    [_engine stop];
    if (_tapped) [_engine.inputNode removeTapOnBus:0];
    _tapped = NO;
    _engine = nil;
    [_request endAudio];
}

- (void)complete:(int32_t)event text:(NSString *)text {
    if (current != self) return;
    [NSNotificationCenter.defaultCenter removeObserver:self];
    [self stopInput];
    if (event != Final) [_task cancel];
    _task = nil;
    _request = nil;
    _recognizer = nil;
    OMHReply callback = _callback;
    uint32_t token = _token;
    current = nil;
    callback(token, event, text.UTF8String);
}

- (void)fail:(NSString *)reason {
    [self complete:Failed text:reason];
}

- (void)lostFocus:(NSNotification *)note {
    [self complete:Cancelled text:nil];
}

- (void)audioChanged:(NSNotification *)note {
    // A device change can stop the engine on an audio thread.
    dispatch_async(dispatch_get_main_queue(), ^{
        if (self.engine && !self.engine.running)
            [self fail:@"Microphone disconnected. Check your audio input and try again."];
    });
}

- (void)finish {
    if (current != self || !_engine) return;
    [self stopInput];
    [_task finish];
    _callback(_token, Finishing, NULL);
    __weak OMHRecorder *weak = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 10 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        [weak fail:@"Dictation timed out. Try a shorter message."];
    });
}

- (void)capture {
    if (current != self) return;
    if (!NSApp.active || !NSApp.keyWindow.visible) {
        [self fail:@"Return to the conversation and press the microphone again."];
        return;
    }
    if (!_recognizer.supportsOnDeviceRecognition || !_recognizer.available) {
        [self fail:@"On-device recognition is unavailable. Check the Dictation language in System Settings → Keyboard."];
        return;
    }
    NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
    [center addObserver:self selector:@selector(lostFocus:) name:NSApplicationDidResignActiveNotification object:NSApp];
    [center addObserver:self selector:@selector(lostFocus:) name:NSWindowDidResignKeyNotification object:NSApp.keyWindow];

    _engine = [AVAudioEngine new];
    [center addObserver:self selector:@selector(audioChanged:) name:AVAudioEngineConfigurationChangeNotification object:_engine];
    SFSpeechAudioBufferRecognitionRequest *request = [SFSpeechAudioBufferRecognitionRequest new];
    _request = request;
    request.requiresOnDeviceRecognition = YES;
    request.shouldReportPartialResults = NO;
    request.taskHint = SFSpeechRecognitionTaskHintDictation;
    if (@available(macOS 13.0, *)) request.addsPunctuation = YES;

    __weak OMHRecorder *weak = self;
    @try {
        AVAudioInputNode *node = _engine.inputNode;
        AVAudioFormat *format = [node outputFormatForBus:0];
        if (format.channelCount == 0 || format.sampleRate <= 0) {
            [self fail:@"Select an input in System Settings → Sound, then try again."];
            return;
        }
        _task = [_recognizer recognitionTaskWithRequest:request resultHandler:^(SFSpeechRecognitionResult *result, NSError *error) {
            dispatch_async(dispatch_get_main_queue(), ^{
                if (result.isFinal) {
                    [weak complete:Final text:result.bestTranscription.formattedString];
                } else if (error) {
                    BOOL silent = ([error.domain isEqualToString:@"kAFAssistantErrorDomain"] && error.code == 1110)
                        || (error.localizedDescription && [error.localizedDescription rangeOfString:@"No speech" options:NSCaseInsensitiveSearch].location != NSNotFound);
                    if (silent) {
                        [weak complete:Cancelled text:nil];
                    } else {
                        [weak fail:@"Could not transcribe speech on this Mac. Check the Dictation language in System Settings → Keyboard."];
                    }
                }
            });
        }];
        [node installTapOnBus:0 bufferSize:1024 format:format block:^(AVAudioPCMBuffer *buffer, AVAudioTime *when) {
            [request appendAudioPCMBuffer:buffer];
        }];
        _tapped = YES;
        [_engine prepare];
        if (![_engine startAndReturnError:NULL]) {
            [self fail:@"Could not start the microphone. Check your audio input and try again."];
            return;
        }
    } @catch (NSException *exception) {
        // AVAudioEngine can raise if the active input changes during tap installation.
        [self fail:@"The microphone became unavailable. Check your audio input and try again."];
        return;
    }
    _callback(_token, Listening, NULL);
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 55 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        [weak finish];
    });
}

- (void)authorize {
    NSDictionary *info = NSBundle.mainBundle.infoDictionary;
    if (!info[@"NSSpeechRecognitionUsageDescription"] || !info[@"NSMicrophoneUsageDescription"]) {
        [self fail:@"Open the installed Oh-My-Hermes app to use dictation."];
        return;
    }
    if (!NSApp.active || !NSApp.keyWindow.visible) {
        [self fail:@"Dictation requires an active conversation window."];
        return;
    }
    __weak OMHRecorder *weak = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 90 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        if (!weak.task) [weak fail:@"Permission request timed out. Press the microphone to try again."];
    });
    [SFSpeechRecognizer requestAuthorization:^(SFSpeechRecognizerAuthorizationStatus status) {
        dispatch_async(dispatch_get_main_queue(), ^{
            OMHRecorder *owner = weak;
            if (!owner || owner != current) return;
            if (status != SFSpeechRecognizerAuthorizationStatusAuthorized) {
                [owner fail:@"Allow Oh-My-Hermes in System Settings → Privacy & Security → Speech Recognition."];
                return;
            }
            owner.recognizer = [SFSpeechRecognizer new];
            if (!owner.recognizer.supportsOnDeviceRecognition) {
                [owner fail:@"On-device recognition is unavailable. Check the Dictation language in System Settings → Keyboard."];
                return;
            }
            [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio completionHandler:^(BOOL allowed) {
                // Let the first-use system prompt return focus before opening the input.
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC / 5), dispatch_get_main_queue(), ^{
                    if (!allowed)
                        [weak fail:@"Allow Oh-My-Hermes in System Settings → Privacy & Security → Microphone."];
                    else
                        [weak capture];
                });
            }];
        });
    }];
}
@end

void omh_dictation_start(uint32_t token, OMHReply callback) {
    dispatch_async(dispatch_get_main_queue(), ^{
        current = [OMHRecorder new];
        current.token = token;
        current.callback = callback;
        [current authorize];
    });
}

void omh_dictation_end(uint32_t token, bool cancel) {
    dispatch_async(dispatch_get_main_queue(), ^{
        if (!current || current.token != token) return;
        if (cancel || !current.task) [current complete:Cancelled text:nil];
        else [current finish];
    });
}
