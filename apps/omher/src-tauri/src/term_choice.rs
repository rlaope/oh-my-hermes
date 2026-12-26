//! Which terminal theme is in use, in a file an agent's `omher theme apply` can change (rule 120):
//! `~/.omher/term-theme-choice.json`. Nothing outside the page can reach its storage, so on the desktop this file is
//! what counts once it is there, and the page's own record follows it. The first pick, or the first apply, makes it;
//! until then, and while it is not a valid one, the page's record holds as before. The file has theme ids and nothing
//! else: the theme used under omher's dark and light look, which of the two is on, and what each apply from outside
//! replaced.
use crate::layout;
use crate::run_mark;
use crate::term_themes::{self, Theme};
use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, Instant};

const FILE: &str = "term-theme-choice.json";
/// Held by whoever changes the choice, for as long as that takes. It stays there, empty.
const LOCK: &str = "term-theme-choice.lock";
const MAX_FILE: u64 = 16 * 1024;
/// How many applies can be undone, the first under each look always.
const MAX_UNDO: usize = 20;
const UNAVAILABLE: &str = "~/.omher/term-theme-choice.json cannot be written";
/// How long a change waits for another one, which takes a few milliseconds.
const TURN: Duration = Duration::from_secs(3);
const BUSY: &str = "another omher is changing the terminal theme, and does not finish; try again";
const NO_LOCK: &str = "~/.omher/term-theme-choice.lock cannot be opened or locked, so nothing was changed; see who may read and write it";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Slot {
    Dark,
    Light,
}

/// One apply from outside: what it put in `slot`, and what was there. None: the page has not said yet. Until it has said
/// its look too (`mode`), `slot` is dark and stands for the look it will say.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Step {
    pub slot: Slot,
    pub id: String,
    pub was: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Choice {
    pub version: u32,
    pub dark: Option<String>,
    pub light: Option<String>,
    pub mode: Option<Slot>,
    pub undo: Vec<Step>,
}

/// What the page asks: what is chosen (telling what it has itself), a pick by the person, and the two answers to the
/// notice Settings shows after an apply from outside.
#[derive(Debug, Deserialize)]
#[serde(tag = "act", rename_all = "lowercase")]
pub enum Act {
    Read { dark: String, light: String, mode: Slot },
    Pick { slot: Slot, id: String, mode: Slot },
    Keep,
    Undo,
}

pub fn path(home: &Path) -> PathBuf {
    layout::config_dir(home).join(FILE)
}

/// The same for a hand-edited file as for a pick: a text of one line. The page knows which ids there are.
fn is_id(id: &str) -> bool {
    (1..=200).contains(&id.len()) && !id.chars().any(char::is_control)
}

/// The choice as the file has it; None when it is missing, broken, too large or behind a link.
fn load(home: &Path) -> Option<Choice> {
    let bytes = term_themes::is_plain_dir(&layout::config_dir(home)).then(|| term_themes::read_plain(&path(home), MAX_FILE))??;
    let c: Choice = serde_json::from_slice(&bytes).ok()?;
    let ids = || c.undo.iter().flat_map(|s| [Some(&s.id), s.was.as_ref()]).chain([c.dark.as_ref(), c.light.as_ref()]).flatten();
    (c.version == 1 && c.undo.len() <= MAX_UNDO && ids().all(|id| is_id(id))).then_some(c)
}
/// The same; one that says nothing in place of none.
pub fn read(home: &Path) -> Choice {
    load(home).unwrap_or(Choice { version: 1, dark: None, light: None, mode: None, undo: Vec::new() })
}

impl Choice {
    fn slot(&mut self, slot: Slot) -> &mut Option<String> {
        match slot {
            Slot::Dark => &mut self.dark,
            Slot::Light => &mut self.light,
        }
    }
    /// Take back the last apply.
    fn back(&mut self) -> Option<Step> {
        let step = self.undo.pop()?;
        *self.slot(step.slot) = step.was.clone();
        Some(step)
    }
}

/// One change at a time in this process.
static IO: Mutex<()> = Mutex::new(());

/// And in all of them: the app and each `omher theme` are processes of their own. The system lets go of the lock when
/// its process ends, however it ends, so none is ever left behind.
fn turn(home: &Path) -> Result<impl Sized, String> {
    let at = layout::config_dir(home).join(LOCK);
    let until = Instant::now() + TURN;
    layout::ensure_dir_owner_only(home).and_then(|_| layout::ensure_safe_target(home, &at)).map_err(|_| UNAVAILABLE)?;
    loop {
        if let Some(held) = run_mark::lock(&at).map_err(|_| NO_LOCK)? {
            return Ok(held);
        }
        if Instant::now() >= until {
            return Err(BUSY.into());
        }
        std::thread::sleep(Duration::from_millis(5));
    }
}

fn change<T>(home: &Path, f: impl FnOnce(&mut Choice) -> T) -> Result<(Choice, T), String> {
    let _io = IO.lock().unwrap();
    let _turn = turn(home)?;
    let was = read(home);
    let mut now = was.clone();
    let out = f(&mut now);
    if now != was {
        write(home, &now)?;
    }
    Ok((now, out))
}

/// Whole or not at all: another process reads the one before or this one.
fn write(home: &Path, c: &Choice) -> Result<(), String> {
    let body = serde_json::to_string_pretty(c).map_err(|e| e.to_string())? + "\n";
    layout::atomic_write_owner_only(home, &path(home), body.as_bytes()).map_err(|_| UNAVAILABLE.into())
}

pub fn act(home: &Path, act: Act) -> Result<Choice, String> {
    let ids: Vec<&String> = match &act {
        Act::Read { dark, light, .. } => vec![dark, light],
        Act::Pick { id, .. } => vec![id],
        _ => Vec::new(),
    };
    if !ids.iter().all(|id| is_id(id)) {
        return Err("not a theme id".into());
    }
    if !matches!(act, Act::Pick { .. }) && load(home).is_none() {
        return Ok(read(home)); // nobody picked anything since this file is kept: nothing to say, and nothing to write
    }
    change(home, |c| match act {
        Act::Read { dark, light, mode } => {
            if c.mode.is_none() && mode == Slot::Light && !c.undo.is_empty() && c.light.is_none() {
                c.light = c.dark.take(); // applied for the look omher is in, before it said which
                c.undo.iter_mut().for_each(|s| s.slot = mode);
            }
            c.mode = Some(mode);
            for (slot, mine) in [(Slot::Dark, dark), (Slot::Light, light)] {
                // applied before the page ever said what it had
                for step in c.undo.iter_mut().filter(|s| s.slot == slot && s.was.is_none()) {
                    step.was = Some(mine.clone());
                }
                c.slot(slot).get_or_insert(mine);
            }
        }
        Act::Pick { slot, id, mode } => {
            c.mode = Some(mode);
            c.undo.retain(|s| s.slot != slot);
            *c.slot(slot) = Some(id);
        }
        Act::Keep => c.undo.clear(),
        Act::Undo => drop(c.back()),
    })
    .map(|(c, ())| c)
}

/// Use a checked theme from now on, whatever its kind, under the look omher last said is on: who asks for a theme
/// expects to see it. Says which look; None when omher never said, and it goes to the one it says next. The theme in use
/// there already changes nothing.
pub fn apply(home: &Path, theme: &Theme) -> Result<Option<Slot>, String> {
    let id = format!("file:{}", theme.id);
    change(home, |c| {
        let slot = c.mode.unwrap_or(Slot::Dark);
        let was = c.slot(slot).replace(id.clone());
        if was.as_ref() != Some(&id) {
            if c.undo.len() == MAX_UNDO {
                // the first under each look has the person's own; another one goes
                let first = |i: usize| !c.undo[..i].iter().any(|s| s.slot == c.undo[i].slot);
                let at = (0..MAX_UNDO).find(|i| !first(*i)).unwrap_or(1);
                c.undo.remove(at);
            }
            c.undo.push(Step { slot, id, was });
        }
        c.mode
    })
    .map(|(_, said)| said)
}

/// Take back the last apply; None when there is none.
pub fn undo(home: &Path) -> Result<Option<Step>, String> {
    if load(home).is_none() {
        return Ok(None);
    }
    change(home, Choice::back).map(|(_, step)| step)
}

#[tauri::command]
pub async fn term_theme_choice(act: Act) -> Result<Choice, String> {
    term_themes::off_main(move || self::act(&crate::user_home()?, act)).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::fs;

    fn home(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("omher-choice-{tag}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }
    fn theme(id: &str, kind: &str) -> Theme {
        term_themes::validate(&json!({"version": 1, "id": id, "name": id, "kind": kind}), id).unwrap()
    }
    fn page(home: &Path, dark: &str, light: &str, mode: Slot) -> Choice {
        act(home, Act::Read { dark: dark.into(), light: light.into(), mode }).unwrap()
    }
    fn pick(home: &Path, slot: Slot, id: &str) -> Choice {
        act(home, Act::Pick { slot, id: id.into(), mode: Slot::Dark }).unwrap()
    }
    fn picks(c: &Choice) -> (Option<&str>, Option<&str>) {
        (c.dark.as_deref(), c.light.as_deref())
    }

    #[test]
    fn a_lock_that_cannot_be_opened_is_said_at_once() {
        let h = home("nolock");
        let at = layout::config_dir(&h).join(LOCK);
        fs::create_dir_all(at.parent().unwrap()).unwrap();
        fs::write(&at, "").unwrap();
        let mut closed = fs::metadata(&at).unwrap().permissions();
        closed.set_readonly(true);
        fs::set_permissions(&at, closed).unwrap();
        let start = Instant::now();
        let pick = Act::Pick { slot: Slot::Dark, id: "dracula".into(), mode: Slot::Dark };
        assert_eq!(act(&h, pick).unwrap_err(), NO_LOCK);
        assert!(start.elapsed() < Duration::from_secs(1), "{:?}", start.elapsed());
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn an_apply_is_undone_to_what_the_page_had() {
        let h = home("undo");
        pick(&h, Slot::Dark, "dracula");
        assert_eq!(apply(&h, &theme("rain", "dark")), Ok(Some(Slot::Dark)));
        assert_eq!(picks(&page(&h, "dracula", "omher-light", Slot::Dark)), (Some("file:rain"), Some("omher-light")));
        assert_eq!(undo(&h).unwrap(), Some(Step { slot: Slot::Dark, id: "file:rain".into(), was: Some("dracula".into()) }));
        assert_eq!(picks(&read(&h)), (Some("dracula"), Some("omher-light")));
        assert_eq!(undo(&h), Ok(None));
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn an_apply_before_omher_ever_said_its_look_waits_for_the_look_it_is_in() {
        for (mode, dark, light) in [(Slot::Dark, "file:rain", "github-light"), (Slot::Light, "nord", "file:rain")] {
            for kind in ["dark", "light"] {
                let h = home("early");
                assert_eq!(apply(&h, &theme("snow", kind)), Ok(None));
                assert_eq!(apply(&h, &theme("rain", kind)), Ok(None));
                // the app starts: it says what it has and which look is on, and hears the new one for that look
                assert_eq!(picks(&page(&h, "nord", "github-light", mode)), (Some(dark), Some(light)));
                assert_eq!(undo(&h).unwrap().unwrap().slot, mode);
                undo(&h).unwrap().unwrap();
                assert_eq!(picks(&read(&h)), (Some("nord"), Some("github-light")));
                let _ = fs::remove_dir_all(&h);
            }
        }
        // and undone before it starts, nothing changed for it
        let h = home("early-undone");
        apply(&h, &theme("rain", "dark")).unwrap();
        undo(&h).unwrap().unwrap();
        assert_eq!(picks(&page(&h, "nord", "omher-light", Slot::Light)), (Some("nord"), Some("omher-light")));
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn a_theme_goes_to_the_look_that_is_on_whatever_its_kind_and_the_other_look_stays() {
        let h = home("slot");
        pick(&h, Slot::Dark, "nord");
        page(&h, "nord", "omher-light", Slot::Light);
        assert_eq!(apply(&h, &theme("night", "dark")), Ok(Some(Slot::Light)));
        assert_eq!(picks(&read(&h)), (Some("nord"), Some("file:night")));
        // omher changes its look: the next one goes there, and each undo goes back where its apply was
        page(&h, "nord", "file:night", Slot::Dark);
        assert_eq!(apply(&h, &theme("day", "light")), Ok(Some(Slot::Dark)));
        assert_eq!(picks(&read(&h)), (Some("file:day"), Some("file:night")));
        undo(&h).unwrap();
        undo(&h).unwrap();
        assert_eq!(picks(&read(&h)), (Some("nord"), Some("omher-light")));
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn nothing_is_written_until_something_is_picked() {
        let h = home("quiet");
        assert_eq!(picks(&page(&h, "nord", "omher-light", Slot::Dark)), (None, None));
        for act in [Act::Keep, Act::Undo] {
            super::act(&h, act).unwrap();
        }
        assert_eq!(undo(&h), Ok(None));
        assert!(!h.join(".omher").exists());
        // a file that is not one is left as it is too, until a pick
        fs::create_dir_all(h.join(".omher")).unwrap();
        fs::write(path(&h), "{").unwrap();
        assert_eq!(picks(&page(&h, "nord", "omher-light", Slot::Dark)), (None, None));
        assert_eq!(fs::read_to_string(path(&h)).unwrap(), "{");
        pick(&h, Slot::Dark, "dracula");
        assert_eq!(picks(&page(&h, "nord", "omher-light", Slot::Dark)), (Some("dracula"), Some("omher-light")));
        // nothing new to say: not written again
        let before = fs::metadata(path(&h)).unwrap().modified().unwrap();
        std::thread::sleep(std::time::Duration::from_millis(20));
        page(&h, "nord", "omher-light", Slot::Dark);
        assert_eq!(fs::metadata(path(&h)).unwrap().modified().unwrap(), before);
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn whatever_was_there_before_comes_back() {
        let h = home("before");
        // built in, imported, edited by hand, another file, and one whose folder is gone since
        for was in ["dracula", "custom", "edited", "file:mine", "file:gone"] {
            pick(&h, Slot::Dark, was);
            apply(&h, &theme("rain", "dark")).unwrap();
            assert_eq!(undo(&h).unwrap().unwrap().was.as_deref(), Some(was));
            assert_eq!(read(&h).dark.as_deref(), Some(was));
        }
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn two_writers_at_once_leave_a_whole_file() {
        let h = home("two");
        pick(&h, Slot::Dark, "nord");
        // past this process's own turn-taking, as omher and the command line are two processes
        let at = |id: &str| Choice { dark: Some(id.repeat(150)), ..load(&h).unwrap() };
        let (a, b) = (at("a"), at("b"));
        std::thread::scope(|s| {
            for c in [&a, &b] {
                let h = &h;
                s.spawn(move || (0..60).for_each(|_| write(h, c).unwrap()));
            }
            for _ in 0..300 {
                let now = load(&h).expect("never half a file, never none");
                assert!(now.dark.unwrap().len() >= 4);
            }
        });
        let mut left: Vec<_> = fs::read_dir(h.join(".omher")).unwrap().flatten().map(|e| e.file_name()).collect();
        left.sort();
        assert_eq!(left, [FILE, LOCK]);
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn each_apply_is_undone_in_turn_and_applying_again_adds_none() {
        let h = home("turns");
        pick(&h, Slot::Dark, "nord");
        for id in ["one", "one", "two", "two"] {
            apply(&h, &theme(id, "dark")).unwrap();
        }
        assert_eq!(read(&h).undo.len(), 2);
        undo(&h).unwrap();
        assert_eq!(read(&h).dark.as_deref(), Some("file:one"));
        undo(&h).unwrap();
        assert_eq!(read(&h).dark.as_deref(), Some("nord"));
        // however many there were, the last undo is back at the person's own
        for i in 0..MAX_UNDO + 5 {
            apply(&h, &theme(&format!("t{i}"), "dark")).unwrap();
        }
        assert_eq!(read(&h).undo.len(), MAX_UNDO);
        while undo(&h).unwrap().is_some() {}
        assert_eq!(read(&h).dark.as_deref(), Some("nord"));
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn however_many_applies_each_look_goes_back_to_the_person_s_own() {
        let h = home("both");
        pick(&h, Slot::Dark, "nord");
        page(&h, "nord", "github-light", Slot::Dark);
        apply(&h, &theme("one", "dark")).unwrap();
        page(&h, "file:one", "github-light", Slot::Light);
        for i in 0..MAX_UNDO + 5 {
            apply(&h, &theme(&format!("t{i}"), "dark")).unwrap();
        }
        assert_eq!(read(&h).undo.len(), MAX_UNDO);
        while undo(&h).unwrap().is_some() {}
        assert_eq!(picks(&read(&h)), (Some("nord"), Some("github-light")));
        let _ = fs::remove_dir_all(&h);
    }

    /// This test's own program again, as another process: it writes one look, over and over, or takes the turn and dies.
    fn another(home: &Path, what: &str) -> std::process::Child {
        let me = std::env::current_exe().unwrap();
        let args = ["--exact", "term_choice::tests::two_processes_lose_no_choice", "--nocapture"];
        std::process::Command::new(me).args(args).env("OMHER_CHOICE_TEST", what).env("OMHER_CHOICE_HOME", home).stdout(std::process::Stdio::null()).spawn().unwrap()
    }

    #[test]
    fn two_processes_lose_no_choice() {
        if let (Ok(what), Some(h)) = (std::env::var("OMHER_CHOICE_TEST"), std::env::var_os("OMHER_CHOICE_HOME").map(PathBuf::from)) {
            if what == "die" {
                let _turn = turn(&h).unwrap();
                std::process::abort();
            }
            let slot = if what == "dark" { Slot::Dark } else { Slot::Light };
            for i in 0..60 {
                let id = format!("{what}-{i}");
                // two that write without a pause may keep each other waiting; what is said is then tried again
                while let Err(e) = act(&h, Act::Pick { slot, id: id.clone(), mode: Slot::Dark }) {
                    assert_eq!(e, BUSY);
                }
                assert_eq!(*read(&h).slot(slot), Some(id), "the other process wrote over it");
            }
            return;
        }
        let h = home("processes");
        pick(&h, Slot::Dark, "nord");
        for mut child in ["dark", "light"].map(|what| another(&h, what)) {
            assert!(child.wait().unwrap().success(), "a choice was lost");
        }
        assert_eq!(picks(&read(&h)), (Some("dark-59"), Some("light-59")));
        // one that died in its turn holds up nobody
        assert!(!another(&h, "die").wait().unwrap().success());
        assert_eq!(pick(&h, Slot::Dark, "nord").dark.as_deref(), Some("nord"));
        // one that never ends its turn: said, and nothing written over it
        let held = turn(&h).unwrap();
        assert_eq!(apply(&h, &theme("rain", "dark")), Err(BUSY.into()));
        drop(held);
        assert_eq!(read(&h).dark.as_deref(), Some("nord"));
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn a_pick_by_the_person_or_keep_ends_the_undo() {
        let h = home("pick");
        pick(&h, Slot::Dark, "nord");
        apply(&h, &theme("rain", "dark")).unwrap();
        // the other slot's pick leaves it
        assert_eq!(pick(&h, Slot::Light, "github-light").undo.len(), 1);
        let c = pick(&h, Slot::Dark, "dracula");
        assert_eq!((picks(&c), c.undo.len()), ((Some("dracula"), Some("github-light")), 0));
        apply(&h, &theme("rain", "dark")).unwrap();
        let c = act(&h, Act::Keep).unwrap();
        assert_eq!((c.dark.as_deref(), c.undo.len()), (Some("file:rain"), 0));
        apply(&h, &theme("snow", "dark")).unwrap();
        assert_eq!(act(&h, Act::Undo).unwrap().dark.as_deref(), Some("file:rain"));
        let _ = fs::remove_dir_all(&h);
    }

    #[test]
    fn a_file_that_is_not_one_counts_as_none_and_a_link_is_not_written_through() {
        let h = home("bad");
        fs::create_dir_all(h.join(".omher")).unwrap();
        for bad in ["", "{", "[]", r#"{"version":2,"dark":"a","light":"b","mode":null,"undo":[]}"#, r#"{"version":1,"dark":"a\nb","light":null,"mode":null,"undo":[]}"#] {
            fs::write(path(&h), bad).unwrap();
            assert_eq!(picks(&read(&h)), (None, None), "{bad}");
        }
        assert_eq!(pick(&h, Slot::Dark, "nord").dark.as_deref(), Some("nord"));
        assert!(act(&h, Act::Pick { slot: Slot::Dark, id: "a\nb".into(), mode: Slot::Dark }).is_err());
        fs::write(path(&h), format!("{}{}", fs::read_to_string(path(&h)).unwrap(), " ".repeat(MAX_FILE as usize))).unwrap();
        assert_eq!(load(&h), None); // too large
        pick(&h, Slot::Dark, "nord");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(fs::metadata(path(&h)).unwrap().permissions().mode() & 0o777, 0o600);
            let other = h.join("other");
            fs::write(&other, "mine").unwrap();
            fs::remove_file(path(&h)).unwrap();
            std::os::unix::fs::symlink(&other, path(&h)).unwrap();
            assert!(apply(&h, &theme("rain", "dark")).is_err());
            // nor is the turn taken through a link
            fs::remove_file(h.join(".omher").join(LOCK)).unwrap();
            std::os::unix::fs::symlink(h.join("none"), h.join(".omher").join(LOCK)).unwrap();
            assert!(apply(&h, &theme("rain", "dark")).is_err() && !h.join("none").exists());
            fs::remove_file(h.join(".omher").join(LOCK)).unwrap();
            assert_eq!(fs::read_to_string(&other).unwrap(), "mine");
            // nor is anything read through a link in the folder's place
            fs::remove_file(path(&h)).unwrap();
            pick(&h, Slot::Dark, "nord");
            fs::rename(h.join(".omher"), h.join("real")).unwrap();
            std::os::unix::fs::symlink(h.join("real"), h.join(".omher")).unwrap();
            assert_eq!(load(&h), None);
        }
        let _ = fs::remove_dir_all(&h);
    }
}
