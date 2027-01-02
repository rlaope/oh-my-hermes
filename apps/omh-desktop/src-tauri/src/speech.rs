//! Turns speech in any language into text on this Mac, with Whisper.
//! dictation.m feeds 16 kHz audio in, and the text so far comes out after each pass.
//! Each sentence gets its own language, so a speaker can switch between sentences.
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering::SeqCst};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::Duration;
use whisper_rs::{
    get_lang_id, get_lang_str, FullParams, SamplingStrategy, WhisperContext,
    WhisperContextParameters, WhisperState, WhisperVadContext, WhisperVadContextParams,
    WhisperVadParams,
};

const RATE: usize = 16_000;
/// New audio worth another pass.
const STEP: usize = RATE * 3 / 10;
/// Silence that closes a sentence.
const PAUSE: usize = RATE * 7 / 10;
/// Audio kept on both sides of speech, so soft first and last sounds survive.
const EDGE: usize = RATE / 5;
/// Whisper reads 30 seconds at a time and writes a limited number of words for it.
const LONGEST: usize = RATE * 25;
/// Below this much speech the language is still a guess worth checking again.
const SURE: usize = RATE * 3;
const IDLE: Duration = Duration::from_secs(180);

struct Part {
    name: &'static str,
    url: &'static str,
    size: u64,
    sha256: &'static str,
}

// Both models are MIT licensed. The addresses name one exact revision.
const MODEL: Part = Part {
    name: "ggml-large-v3-turbo-q5_0.bin",
    url: "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-large-v3-turbo-q5_0.bin",
    size: 574_041_195,
    sha256: "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
};
const VOICE: Part = Part {
    name: "ggml-silero-v5.1.2.bin",
    url: "https://huggingface.co/ggml-org/whisper-vad/resolve/9ffd54a1e1ee413ddf265af9913beaf518d1639b/ggml-silero-v5.1.2.bin",
    size: 885_098,
    sha256: "29940d98d42b91fbd05ce489f3ecf7c72f0a42f027e4875919a28fb4c04ea2cf",
};

static CLOSING: AtomicBool = AtomicBool::new(false);
static DOWNLOAD: Mutex<Option<Child>> = Mutex::new(None);
static ENGINE: Mutex<Option<Engine>> = Mutex::new(None);
static SESSIONS: AtomicU32 = AtomicU32::new(0);

fn hold<T>(lock: &Mutex<T>) -> MutexGuard<'_, T> {
    lock.lock().unwrap_or_else(|broken| broken.into_inner())
}

/// Files appear under their final name only after their checksum matched.
pub fn ready(dir: &Path) -> bool {
    [&MODEL, &VOICE].iter().all(|part| {
        fs::metadata(dir.join(part.name)).is_ok_and(|file| file.len() == part.size)
    })
}

/// Downloads what is missing and reports whole percents. A stopped download goes on
/// where it was. The caller runs one download at a time.
pub fn fetch(dir: &Path, mut percent: impl FnMut(u64)) -> Result<(), String> {
    fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    get(dir, &VOICE, |_| {})?;
    get(dir, &MODEL, |bytes| percent(bytes * 100 / MODEL.size))
}

fn intact(path: &Path, part: &Part) -> Result<bool, String> {
    let sum = Command::new("/usr/bin/shasum")
        .args(["-a", "256"])
        .arg(path)
        .output()
        .map_err(|e| e.to_string())?;
    Ok(sum.stdout.starts_with(part.sha256.as_bytes()))
}

fn get(dir: &Path, part: &Part, mut progress: impl FnMut(u64)) -> Result<(), String> {
    let done = dir.join(part.name);
    let size = |path: &Path| fs::metadata(path).map_or(0, |file| file.len());
    if size(&done) == part.size {
        return Ok(());
    }
    let partial = dir.join(format!("{}.part", part.name));
    if size(&partial) < part.size {
        let child = Command::new("/usr/bin/curl")
            .args(["--fail", "--silent", "--location", "--proto", "=https"])
            .args(["--retry", "3", "--connect-timeout", "20"])
            .args(["--speed-limit", "1000", "--speed-time", "60"])
            .args(["--continue-at", "-", "--output"])
            .arg(&partial)
            .arg(part.url)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| e.to_string())?;
        *hold(&DOWNLOAD) = Some(child);
        let status = loop {
            std::thread::sleep(Duration::from_millis(400));
            progress(size(&partial));
            let mut slot = hold(&DOWNLOAD);
            if CLOSING.load(SeqCst) {
                slot.as_mut().map(Child::kill);
                return Err("The download was stopped.".into());
            }
            let Some(child) = slot.as_mut() else {
                return Err("The download was stopped.".into());
            };
            if let Some(status) = child.try_wait().map_err(|e| e.to_string())? {
                slot.take();
                break status;
            }
        };
        if !status.success() {
            return Err("Check your connection and free disk space.".into());
        }
    }
    if !intact(&partial, part)? {
        let _ = fs::remove_file(&partial);
        return Err("The downloaded file was damaged.".into());
    }
    fs::rename(&partial, &done).map_err(|e| e.to_string())
}

/// Audio on its way from the microphone to the listening thread.
#[derive(Default)]
pub struct Feed {
    state: Mutex<Audio>,
    wake: Condvar,
}

#[derive(Default)]
struct Audio {
    samples: Vec<f32>,
    ended: bool,
    dropped: bool,
}

impl Feed {
    pub fn push(&self, samples: &[f32]) {
        hold(&self.state).samples.extend_from_slice(samples);
        self.wake.notify_one();
    }

    /// No more audio will come. The words still waiting are wanted.
    pub fn end(&self) {
        hold(&self.state).ended = true;
        self.wake.notify_one();
    }

    /// Nobody wants the words any more.
    pub fn drop_all(&self) {
        hold(&self.state).dropped = true;
        self.wake.notify_one();
    }

    fn dropped(&self) -> bool {
        hold(&self.state).dropped || CLOSING.load(SeqCst)
    }

    /// Waits for enough audio for another pass. True means it was the last.
    fn take(&self) -> Option<(Vec<f32>, bool)> {
        let mut state = hold(&self.state);
        while state.samples.len() < STEP && !state.ended && !state.dropped {
            state = self.wake.wait(state).unwrap_or_else(|broken| broken.into_inner());
        }
        (!state.dropped).then(|| (std::mem::take(&mut state.samples), state.ended))
    }
}

struct Engine {
    state: WhisperState,
    voice: WhisperVadContext,
}

impl Engine {
    fn load(dir: &Path) -> Result<Self, String> {
        whisper_rs::install_logging_hooks();
        let text = |e: whisper_rs::WhisperError| e.to_string();
        let mut options = WhisperContextParameters::default();
        options.use_gpu(true).flash_attn(true);
        let model = WhisperContext::new_with_params(dir.join(MODEL.name), options).map_err(text)?;
        let voice = dir.join(VOICE.name);
        let voice = voice.to_str().ok_or("Unreadable path")?;
        Ok(Self {
            state: model.create_state().map_err(text)?,
            voice: WhisperVadContext::new(voice, WhisperVadContextParams::new()).map_err(text)?,
        })
    }

    /// Where somebody speaks, in samples. Whisper invents words for silence.
    fn speech(&mut self, audio: &[f32]) -> Vec<(usize, usize)> {
        let mut options = WhisperVadParams::new();
        options.set_min_speech_duration(120);
        let Ok(found) = self.voice.segments_from_samples(options, audio) else {
            return Vec::new();
        };
        // Timestamps count hundredths of a second.
        let at = |time: f32| ((time.max(0.0) as usize) * RATE / 100).min(audio.len());
        found
            .map(|part| (at(part.start), at(part.end)))
            .filter(|(start, end)| start < end)
            .collect()
    }

    /// The language, and whether it is clear enough to stop asking.
    fn language(&mut self, audio: &[f32], spoken: usize, liked: &[i32]) -> Option<(i32, bool)> {
        self.state.pcm_to_mel(audio, 4).ok()?;
        let (_, odds) = self.state.lang_detect(0, 4).ok()?;
        let id = likely(&odds, liked, spoken)?;
        Some((id, spoken >= SURE || (spoken >= RATE * 3 / 2 && odds[id as usize] > 0.9)))
    }

    fn write(&mut self, audio: &[f32], language: Option<i32>, closing: bool) -> String {
        let mut options = FullParams::new(SamplingStrategy::Greedy { best_of: 1 });
        options.set_language(language.and_then(get_lang_str).or(Some("auto")));
        options.set_n_threads(4);
        options.set_no_context(true);
        options.set_no_timestamps(true);
        options.set_single_segment(true);
        options.set_suppress_nst(true);
        options.set_print_progress(false);
        options.set_print_realtime(false);
        options.set_print_timestamps(false);
        if !closing {
            options.set_temperature_inc(0.0);
        }
        if self.state.full(options, audio).is_err() {
            return String::new();
        }
        self.state
            .as_iter()
            .filter(|part| part.no_speech_probability() < 0.8)
            .filter_map(|part| part.to_str_lossy().ok().map(|text| text.into_owned()))
            .collect()
    }
}

/// The languages in System Settings and the one just spoken win close calls. They win
/// by more on a single short word, where the model is often sure and wrong.
fn likely(odds: &[f32], liked: &[i32], spoken: usize) -> Option<i32> {
    let favor = if spoken < RATE * 3 / 2 { 40.0 } else { 4.0 };
    let score = |id: usize| odds[id] * if liked.contains(&(id as i32)) { favor } else { 1.0 };
    (0..odds.len()).max_by(|a, b| score(*a).total_cmp(&score(*b))).map(|id| id as i32)
}

/// A long stretch without a pause is cut at the quietest tenth of a second in its
/// second half, which falls between words.
fn cut(audio: &[f32]) -> usize {
    let span = RATE / 10;
    let power = |from: &usize| audio[*from..from + span].iter().map(|sample| sample * sample).sum::<f32>();
    (audio.len() / 2..audio.len().saturating_sub(span))
        .step_by(span / 4)
        .min_by(|a, b| power(a).total_cmp(&power(b)))
        .map_or(audio.len(), |from| from + span / 2)
}

/// Whisper starts its text with a space in languages that put one between words.
/// A sentence in another language after a Latin one needs the space too.
fn join(settled: &str, live: &str) -> String {
    let gap = settled.ends_with(|c: char| c.is_ascii_graphic()) && !live.is_empty() && !live.starts_with(' ');
    format!("{settled}{}{live}", if gap { " " } else { "" })
}

/// Reads the feed until it ends. None means nobody wants the words any more.
fn listen(engine: &mut Engine, feed: &Feed, liked: &[i32], mut heard: impl FnMut(&str)) -> Option<String> {
    let mut settled = String::new();
    let mut audio: Vec<f32> = Vec::new();
    let mut liked = liked.to_vec();
    let mut known: Option<(i32, bool)> = None;
    let mut last: Option<((usize, usize), String)> = None;
    let mut ended = false;
    let mut more = false;
    loop {
        // Quiet passes write nothing, so look for the end of the session here too.
        if feed.dropped() {
            return None;
        }
        if !std::mem::take(&mut more) {
            let (new, last) = feed.take()?;
            audio.extend(new);
            ended = last;
        }
        // The recognizer refuses less than a tenth of a second.
        let mut parts = if audio.len() < RATE / 10 { Vec::new() } else { engine.speech(&audio) };
        // The next sentence can start while this one is being written. It may be in
        // another language, so finish this one first and then read on.
        if let Some(at) = parts.windows(2).position(|pair| pair[1].0 - pair[0].1 >= PAUSE) {
            parts.truncate(at + 1);
            more = true;
        }
        let Some((&(first, _), &(_, end))) = parts.first().zip(parts.last()) else {
            if ended {
                break;
            }
            audio.drain(..audio.len().saturating_sub(RATE / 2));
            last = None;
            known = None;
            continue;
        };
        let long = end - first >= LONGEST;
        more |= long;
        let closing = more || ended || long || audio.len() - end >= PAUSE;
        let stop = if long { first + cut(&audio[first..first + LONGEST]) } else { audio.len().min(end + EDGE) };
        let range = (first.saturating_sub(EDGE), stop);
        // A first syllable alone only produces a wrong guess.
        if !closing && end - first < RATE / 2 {
            continue;
        }

        // Nothing was said since the last pass. Keep its text instead of repeating it.
        let same = last.as_ref().is_some_and(|((from, to), _)| {
            from.abs_diff(range.0) < EDGE && to.abs_diff(range.1) <= EDGE / 4
        });
        if !same {
            let mut piece = audio[range.0..range.1].to_vec();
            piece.resize(piece.len().max(RATE * 11 / 10), 0.0);
            if !known.is_some_and(|(_, sure)| sure) {
                known = engine.language(&piece, end - first, &liked);
            }
            if feed.dropped() {
                return None;
            }
            let text = engine.write(&piece, known.map(|(id, _)| id), closing);
            if feed.dropped() {
                return None;
            }
            last = Some((range, text));
        }
        let live = last.as_ref().map_or("", |(_, text)| text.as_str());
        let whole = join(&settled, live);
        if !same {
            heard(whole.trim());
        }
        if closing {
            settled = whole;
            audio.drain(..stop);
            last = None;
            if let Some((id, _)) = known.take() {
                liked.push(id);
            }
        }
        if ended && !more {
            break;
        }
    }
    Some(settled.trim().to_string())
}

/// The first time a Mac opens the model it prepares the graphics code for it, which
/// takes several seconds. Do that right after the download, not while somebody speaks.
pub fn warm(dir: &Path) {
    let session = SESSIONS.load(SeqCst);
    {
        let mut slot = hold(&ENGINE);
        if slot.is_none() && !CLOSING.load(SeqCst) {
            *slot = Engine::load(dir).ok();
        }
    }
    rest(session);
}

/// The model takes about a gigabyte. Give it back after a quiet while.
fn rest(session: u32) {
    std::thread::sleep(IDLE);
    let mut slot = hold(&ENGINE);
    if SESSIONS.load(SeqCst) == session {
        slot.take();
    }
}

/// Listens on its own thread. `say` gets the text so far, then the last text or an error.
pub fn start(dir: PathBuf, feed: Arc<Feed>, languages: String, say: impl Fn(&str, &str) + Send + 'static) {
    let session = SESSIONS.fetch_add(1, SeqCst) + 1;
    std::thread::spawn(move || {
        let liked: Vec<i32> = languages.split(' ').filter_map(get_lang_id).collect();
        {
            let mut slot = hold(&ENGINE);
            if slot.is_none() && !feed.dropped() {
                match Engine::load(&dir) {
                    Ok(engine) => *slot = Some(engine),
                    Err(_) => {
                        // The next press downloads a damaged file again.
                        for part in [&MODEL, &VOICE] {
                            if intact(&dir.join(part.name), part) == Ok(false) {
                                let _ = fs::remove_file(dir.join(part.name));
                            }
                        }
                        return say("error", "The speech model could not be opened. Press the microphone to try again.");
                    }
                }
            }
            if let Some(engine) = slot.as_mut() {
                if let Some(text) = listen(engine, &feed, &liked, |text| say("heard", text)) {
                    say("final", &text);
                }
            }
        }
        rest(session);
    });
}

/// The graphics library aborts the process if a model is still open when it exits.
/// Drop the live feed first. The listening thread keeps the model while it waits for it.
pub fn close() {
    CLOSING.store(true, SeqCst);
    if let Some(mut child) = hold(&DOWNLOAD).take() {
        let _ = child.kill();
        let _ = child.wait();
    }
    hold(&ENGINE).take();
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Instant;

    fn id(code: &str) -> i32 {
        get_lang_id(code).unwrap()
    }

    #[test]
    fn close_calls_go_to_the_languages_of_the_mac_and_clear_ones_do_not() {
        let mut odds = vec![0.0; 100];
        odds[id("ja") as usize] = 0.4;
        odds[id("ko") as usize] = 0.3;
        let mine = [id("ko"), id("en")];
        assert_eq!(likely(&odds, &[], SURE), Some(id("ja")));
        assert_eq!(likely(&odds, &mine, SURE), Some(id("ko")));
        odds[id("ja") as usize] = 0.9;
        odds[id("ko") as usize] = 0.05;
        assert_eq!(likely(&odds, &mine, SURE), Some(id("ja")));
        assert_eq!(likely(&odds, &mine, RATE / 2), Some(id("ko")));
        assert_eq!(likely(&[], &[], SURE), None);
    }

    #[test]
    fn sentences_join_the_way_each_language_writes_them() {
        assert_eq!(join(" Send it.", " 네."), " Send it. 네.");
        assert_eq!(join(" Send it.", "今日"), " Send it. 今日");
        assert_eq!(join("今日。", "明日"), "今日。明日");
        assert_eq!(join(" Send it.", ""), " Send it.");
    }

    #[test]
    fn a_long_stretch_is_cut_between_words() {
        let mut audio = vec![0.5; RATE * 10];
        audio[RATE * 2..RATE * 3].fill(0.0); // Too early. It would leave a long rest.
        audio[RATE * 7..RATE * 7 + RATE / 5].fill(0.01);
        assert!((RATE * 7..RATE * 7 + RATE / 5).contains(&cut(&audio)));
        assert_eq!(cut(&[]), 0);
    }

    #[test]
    fn the_feed_hands_over_the_rest_when_it_ends_and_nothing_when_dropped() {
        let feed = Feed::default();
        feed.push(&[0.5; 10]);
        feed.end();
        assert_eq!(feed.take(), Some((vec![0.5; 10], true)));
        feed.drop_all();
        assert_eq!(feed.take(), None);
    }

    #[test]
    fn dropping_the_feed_wakes_a_listener_that_waits_in_silence() {
        let feed = Arc::new(Feed::default());
        let waiting = feed.clone();
        let listener = std::thread::spawn(move || waiting.take());
        std::thread::sleep(Duration::from_millis(50));
        feed.drop_all();
        assert_eq!(listener.join().unwrap(), None);
        assert!(feed.dropped());
    }

    #[test]
    fn a_file_of_the_wrong_size_is_not_ready() {
        let dir = std::env::temp_dir().join(format!("omh-speech-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join(MODEL.name), b"half").unwrap();
        fs::write(dir.join(VOICE.name), b"half").unwrap();
        assert!(!ready(&dir));
        fs::remove_dir_all(&dir).unwrap();
    }

    /// Needs the network: OMH_SPEECH_FETCH=<folder> cargo test real_download -- --ignored --nocapture
    #[test]
    #[ignore = "downloads 574 MB"]
    fn real_download() {
        let dir = PathBuf::from(std::env::var("OMH_SPEECH_FETCH").unwrap());
        let mut seen = Vec::new();
        println!("{:?}", fetch(&dir, |percent| seen.push(percent)));
        println!("ready {} from {:?} to {:?}", ready(&dir), seen.first(), seen.last());
    }

    /// Quitting during a silent dictation must neither hang nor abort.
    #[test]
    #[ignore = "needs the downloaded models"]
    fn real_quit() {
        let dir = PathBuf::from(std::env::var("OMH_SPEECH_MODELS").unwrap());
        let feed = Arc::new(Feed::default());
        start(dir, feed.clone(), "ko en".into(), |state, _| panic!("{state}"));
        feed.push(&vec![0.0; RATE * 2]);
        std::thread::sleep(Duration::from_secs(2));
        let begun = Instant::now();
        feed.drop_all();
        close();
        println!("closed in {:.2}s", begun.elapsed().as_secs_f32());
    }

    /// Needs the real models: OMH_SPEECH_MODELS=<folder> OMH_SPEECH_WAV=<16 kHz mono file>
    /// cargo test real_speech -- --ignored --nocapture
    #[test]
    #[ignore = "needs the downloaded models"]
    fn real_speech() {
        let dir = PathBuf::from(std::env::var("OMH_SPEECH_MODELS").unwrap());
        assert!(ready(&dir));
        let wav = fs::read(std::env::var("OMH_SPEECH_WAV").unwrap()).unwrap();
        let data = wav.windows(4).position(|name| name == b"data").unwrap() + 8;
        let samples: Vec<f32> = (data..wav.len() - 1)
            .step_by(2)
            .map(|at| f32::from(i16::from_le_bytes([wav[at], wav[at + 1]])) / 32768.0)
            .collect();
        let feed = Arc::new(Feed::default());
        let source = feed.clone();
        let begun = Instant::now();
        let speaker = std::thread::spawn(move || {
            for piece in samples.chunks(RATE / 10) {
                source.push(piece);
                // OMH_SPEECH_BURST hands over everything at once, like a slow first start.
                if std::env::var_os("OMH_SPEECH_BURST").is_none() {
                    std::thread::sleep(Duration::from_millis(100));
                }
            }
            source.end();
            Instant::now()
        });
        let mut engine = Engine::load(&dir).unwrap();
        println!("loaded {:.2}", begun.elapsed().as_secs_f32());
        let liked = [id("ko"), id("en")];
        let text = listen(&mut engine, &feed, &liked, |text| {
            println!("{:6.2} {text}", begun.elapsed().as_secs_f32());
        });
        println!("FINAL {:.2}s after the end: {text:?}", speaker.join().unwrap().elapsed().as_secs_f32());
    }
}
