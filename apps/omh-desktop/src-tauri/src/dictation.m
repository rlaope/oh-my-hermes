// The main queue owns the recording. Audio goes to speech.rs when its model is there,
// and otherwise to an explicitly on-device request. It never goes through the renderer.
#import <AppKit/AppKit.h>
#import <AVFoundation/AVFoundation.h>
#import <Speech/Speech.h>

typedef void (*OMHReply)(uint32_t, int32_t, const char *);
typedef void (*OMHFeed)(uint32_t, const float *, uint32_t);
enum { Listening, Finishing, Heard, Level, Final, Cancelled, Failed };

// Bars of the waveform per second. dictation.js draws them at the same rate.
static const double BARS = 20;
// Long enough to think out loud, short enough for a forgotten microphone.
static const int64_t LIMIT = 300;

@interface OMHRecorder : NSObject
@property(nonatomic) uint32_t token;
@property(nonatomic) OMHReply callback;
// Set when speech.rs listens. This recorder then supplies audio and reports no words.
@property(nonatomic) OMHFeed feed;
@property(nonatomic, strong) SFSpeechRecognizer *recognizer;
// The audio thread reads the request while the main queue replaces it.
@property(atomic, strong) SFSpeechAudioBufferRecognitionRequest *request;
@property(nonatomic, strong) SFSpeechRecognitionTask *task;
@property(nonatomic, strong) AVAudioEngine *engine;
@property(nonatomic) BOOL tapped;
@property(nonatomic) BOOL ending;
// Sentences the recognizer has closed, and the one it is still changing.
@property(nonatomic, strong) NSString *settled;
@property(nonatomic, strong) NSString *live;
@property(nonatomic) NSTimeInterval began;
- (void)authorize;
- (void)recognize;
- (void)hear:(AVAudioPCMBuffer *)buffer;
- (void)finish;
- (void)finish:(NSString *)reason;
- (void)complete:(int32_t)event text:(NSString *)text;
@end

static OMHRecorder *current;

static NSString *join(NSString *before, NSString *after) {
    if (!before.length) return after ?: @"";
    return after.length ? [NSString stringWithFormat:@"%@ %@", before, after] : before;
}

// The app ships in English, so the default recognizer would take every language for
// English. Follow the languages chosen in System Settings instead.
static SFSpeechRecognizer *listener(void) {
    for (NSString *language in NSLocale.preferredLanguages) {
        NSLocale *locale = [NSLocale localeWithLocaleIdentifier:language];
        SFSpeechRecognizer *recognizer = [[SFSpeechRecognizer alloc] initWithLocale:locale];
        if (recognizer.supportsOnDeviceRecognition) return recognizer;
    }
    return [SFSpeechRecognizer new];
}

@implementation OMHRecorder {
    // The waveform bar being measured. Only the audio thread touches these.
    double _power;
    NSUInteger _measured;
    AVAudioConverter *_converter;
}

- (NSString *)words {
    return join(_settled, _live);
}

- (void)stopInput {
    _ending = YES;
    if (!_engine) return;
    [_engine stop];
    if (_tapped) [_engine.inputNode removeTapOnBus:0];
    _tapped = NO;
    _engine = nil;
    [self.request endAudio];
}

- (void)complete:(int32_t)event text:(NSString *)text {
    if (current != self) return;
    [NSNotificationCenter.defaultCenter removeObserver:self];
    [self stopInput];
    if (event != Final) [_task cancel];
    _task = nil;
    self.request = nil;
    _recognizer = nil;
    OMHReply callback = _callback;
    uint32_t token = _token;
    current = nil;
    callback(token, event, text.UTF8String);
}

- (void)fail:(NSString *)reason {
    [self complete:Failed text:reason];
}

// Leaving the window closes the microphone at once. What was said stays in the draft.
- (void)lostFocus:(NSNotification *)note {
    [self finish];
}

- (void)audioChanged:(NSNotification *)note {
    // A device change can stop the engine on an audio thread.
    dispatch_async(dispatch_get_main_queue(), ^{
        if (self.engine && !self.engine.running)
            [self finish:@"The microphone changed, so dictation stopped. Press it again to go on."];
    });
}

- (void)finish {
    [self finish:nil];
}

// Keeps what was said. The reason appears once the last words are in.
- (void)finish:(NSString *)reason {
    if (current != self || !_engine) return;
    [self stopInput];
    [_task finish];
    _callback(_token, Finishing, reason.UTF8String);
    __weak OMHRecorder *weak = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        if (weak.words.length) [weak complete:Final text:weak.words];
    });
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 20 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
        [weak fail:@"Dictation timed out. Try a shorter message."];
    });
}

// The recognizer starts its text over after a pause of about two seconds, and the
// final result covers the last sentence only. Keep each sentence as it closes.
- (void)heard:(SFSpeechRecognitionResult *)result {
    NSString *text = result.bestTranscription.formattedString;
    if (result.isFinal || result.speechRecognitionMetadata) {
        _settled = join(_settled, text);
        _live = nil;
    } else {
        _live = text;
    }
    if (result.isFinal) [self closed:nil];
    else if (!_ending) _callback(_token, Heard, self.words.UTF8String);
}

// A recognition task can end by itself, after a long silence for one. Go on with a
// new task while the microphone is open, unless tasks fail as soon as they start.
- (void)closed:(NSError *)error {
    _settled = self.words;
    _live = nil;
    BOOL silent = !error || ([error.domain isEqualToString:@"kAFAssistantErrorDomain"] && error.code == 1110)
        || [error.localizedDescription rangeOfString:@"No speech" options:NSCaseInsensitiveSearch].length;
    if (!_ending && NSProcessInfo.processInfo.systemUptime - _began > 1) {
        [self recognize];
        return;
    }
    if (_ending && (silent || _settled.length)) [self complete:Final text:_settled];
    else [self fail:@"Could not transcribe speech on this Mac. Check the Dictation language in System Settings → Keyboard."];
}

- (void)recognize {
    SFSpeechAudioBufferRecognitionRequest *request = [SFSpeechAudioBufferRecognitionRequest new];
    request.requiresOnDeviceRecognition = YES;
    request.shouldReportPartialResults = YES;
    request.taskHint = SFSpeechRecognitionTaskHintDictation;
    if (@available(macOS 13.0, *)) request.addsPunctuation = YES;
    self.request = request;
    _began = NSProcessInfo.processInfo.systemUptime;
    __weak OMHRecorder *weak = self;
    _task = [_recognizer recognitionTaskWithRequest:request resultHandler:^(SFSpeechRecognitionResult *result, NSError *error) {
        dispatch_async(dispatch_get_main_queue(), ^{
            OMHRecorder *owner = weak;
            if (owner != current || owner.request != request) return;
            if (result) [owner heard:result];
            else if (error) [owner closed:error];
        });
    }];
}

// speech.rs wants 16 kHz. Microphones with many channels put the voice in the first.
- (void)supply:(AVAudioPCMBuffer *)buffer {
    double rate = buffer.format.sampleRate;
    if (!_converter || _converter.inputFormat.sampleRate != rate) {
        AVAudioFormat *mono = [[AVAudioFormat alloc] initStandardFormatWithSampleRate:rate channels:1];
        AVAudioFormat *wanted = [[AVAudioFormat alloc] initStandardFormatWithSampleRate:16000 channels:1];
        _converter = [[AVAudioConverter alloc] initFromFormat:mono toFormat:wanted];
    }
    AVAudioPCMBuffer *voice = [[AVAudioPCMBuffer alloc] initWithPCMFormat:_converter.inputFormat frameCapacity:buffer.frameLength];
    AVAudioPCMBuffer *ready = [[AVAudioPCMBuffer alloc] initWithPCMFormat:_converter.outputFormat
        frameCapacity:(AVAudioFrameCount)(buffer.frameLength * 16000 / rate) + 64];
    if (!voice || !ready) return;
    voice.frameLength = buffer.frameLength;
    for (AVAudioFrameCount i = 0; i < buffer.frameLength; i++)
        voice.floatChannelData[0][i] = buffer.floatChannelData[0][i * buffer.stride];
    __block BOOL given = NO;
    [_converter convertToBuffer:ready error:NULL withInputFromBlock:^(AVAudioPacketCount count, AVAudioConverterInputStatus *status) {
        *status = given ? AVAudioConverterInputStatus_NoDataNow : AVAudioConverterInputStatus_HaveData;
        AVAudioBuffer *next = given ? nil : voice;
        given = YES;
        return next;
    }];
    if (ready.frameLength) _feed(_token, ready.floatChannelData[0], ready.frameLength);
}

// Runs on the audio thread. Loudness is all the window needs to draw the waveform.
- (void)hear:(AVAudioPCMBuffer *)buffer {
    [self.request appendAudioPCMBuffer:buffer];
    if (!buffer.floatChannelData || !buffer.frameLength) return;
    if (_feed) [self supply:buffer];
    const float *samples = buffer.floatChannelData[0];
    NSUInteger span = MAX(1, (NSUInteger)(buffer.format.sampleRate / BARS));
    NSMutableArray<NSString *> *bars = [NSMutableArray new];
    for (AVAudioFrameCount i = 0; i < buffer.frameLength; i++) {
        float sample = samples[i * buffer.stride];
        _power += sample * sample;
        if (++_measured < span) continue;
        // Speech on a built-in microphone sits between about -52 and -10 dBFS.
        double loudness = 10 * log10(_power / _measured + 1e-9);
        [bars addObject:[NSString stringWithFormat:@"%.2f", MIN(1, MAX(0, (loudness + 52) / 42))]];
        _power = 0;
        _measured = 0;
    }
    if (!bars.count) return;
    NSString *text = [bars componentsJoinedByString:@" "];
    dispatch_async(dispatch_get_main_queue(), ^{
        if (current == self && !self.ending) self.callback(self.token, Level, text.UTF8String);
    });
}

- (void)capture {
    if (current != self) return;
    if (!NSApp.active || !NSApp.keyWindow.visible) {
        [self fail:@"Return to the conversation and press the microphone again."];
        return;
    }
    if (!_feed && (!_recognizer.supportsOnDeviceRecognition || !_recognizer.available)) {
        [self fail:@"On-device recognition is unavailable. Check the Dictation language in System Settings → Keyboard."];
        return;
    }
    NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
    [center addObserver:self selector:@selector(lostFocus:) name:NSApplicationDidResignActiveNotification object:NSApp];
    [center addObserver:self selector:@selector(lostFocus:) name:NSWindowDidResignKeyNotification object:NSApp.keyWindow];

    _engine = [AVAudioEngine new];
    [center addObserver:self selector:@selector(audioChanged:) name:AVAudioEngineConfigurationChangeNotification object:_engine];
    __weak OMHRecorder *weak = self;
    @try {
        AVAudioInputNode *node = _engine.inputNode;
        AVAudioFormat *format = [node outputFormatForBus:0];
        if (format.channelCount == 0 || format.sampleRate <= 0) {
            [self fail:@"Select an input in System Settings → Sound, then try again."];
            return;
        }
        if (!_feed) [self recognize];
        [node installTapOnBus:0 bufferSize:1024 format:format block:^(AVAudioPCMBuffer *buffer, AVAudioTime *when) {
            [weak hear:buffer];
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
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, LIMIT * NSEC_PER_SEC), dispatch_get_main_queue(), ^{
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
        if (!weak.engine && !weak.ending) [weak fail:@"Permission request timed out. Press the microphone to try again."];
    });
    if (_feed) {
        [self openMicrophone];
        return;
    }
    [SFSpeechRecognizer requestAuthorization:^(SFSpeechRecognizerAuthorizationStatus status) {
        dispatch_async(dispatch_get_main_queue(), ^{
            OMHRecorder *owner = weak;
            if (!owner || owner != current) return;
            if (status != SFSpeechRecognizerAuthorizationStatusAuthorized) {
                [owner fail:@"Allow Oh-My-Hermes in System Settings → Privacy & Security → Speech Recognition."];
                return;
            }
            owner.recognizer = listener();
            if (!owner.recognizer.supportsOnDeviceRecognition) {
                [owner fail:@"On-device recognition is unavailable. Check the Dictation language in System Settings → Keyboard."];
                return;
            }
            [owner openMicrophone];
        });
    }];
}

- (void)openMicrophone {
    __weak OMHRecorder *weak = self;
    BOOL asks = [AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio] != AVAuthorizationStatusAuthorized;
    [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio completionHandler:^(BOOL allowed) {
        // Let the first-use system prompt return focus before opening the input.
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW, asks ? NSEC_PER_SEC / 5 : 0), dispatch_get_main_queue(), ^{
            if (!allowed)
                [weak fail:@"Allow Oh-My-Hermes in System Settings → Privacy & Security → Microphone."];
            else
                [weak capture];
        });
    }];
}
@end

// Two-letter codes of the languages in System Settings, separated by spaces.
void omh_dictation_languages(char *text, uint32_t room) {
    NSMutableArray<NSString *> *codes = [NSMutableArray new];
    for (NSString *language in NSLocale.preferredLanguages)
        [codes addObject:[language componentsSeparatedByString:@"-"].firstObject];
    strlcpy(text, [codes componentsJoinedByString:@" "].UTF8String, room);
}

void omh_dictation_start(uint32_t token, OMHReply callback, OMHFeed feed) {
    dispatch_async(dispatch_get_main_queue(), ^{
        current = [OMHRecorder new];
        current.token = token;
        current.callback = callback;
        current.feed = feed;
        [current authorize];
    });
}

void omh_dictation_end(uint32_t token, bool cancel) {
    dispatch_async(dispatch_get_main_queue(), ^{
        if (!current || current.token != token) return;
        if (cancel || (!current.engine && !current.ending)) [current complete:Cancelled text:nil];
        else [current finish];
    });
}
