//! The terminal themes that come with omher: the folders in `themes/`, drawn by `themes/make.py` and part of the program,
//! so the window and `omher theme` have the same ones with nothing to find on the disk. They are read only. A person's
//! folder of the same name is used instead (term_themes.rs).

pub struct Bundled {
    pub id: &'static str,
    pub file: &'static [u8],
    pub picture: Option<&'static [u8]>,
}

macro_rules! theme {
    ($id:literal, $picture:expr) => {
        Bundled { id: $id, file: include_bytes!(concat!("../themes/", $id, "/theme.json")), picture: $picture }
    };
}
macro_rules! scene {
    ($id:literal) => {
        theme!($id, Some(include_bytes!(concat!("../themes/", $id, "/scene.jpg"))))
    };
}

pub const ALL: [Bundled; 8] = [
    theme!("apricot-dawn", None),
    theme!("deep-tide", None),
    theme!("ember", None),
    scene!("harbour-lights"),
    scene!("moonlit-ridge"),
    scene!("northern-lights"),
    scene!("paper-hills"),
    theme!("sea-glass", None),
];

pub fn find(id: &str) -> Option<&'static Bundled> {
    const { &ALL }.iter().find(|b| b.id == id)
}
