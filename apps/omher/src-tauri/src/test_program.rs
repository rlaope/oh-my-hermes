//! Programs that a test makes and then runs: stand-ins, fake CLIs, a copy of the test binary.
//!
//! While this process holds a file open for writing, a child that another test starts at that moment gets a copy of the
//! descriptor and keeps it until its own program runs. Linux refuses to run a file that anyone still has open for
//! writing ("Text file busy", ETXTBSY), also after the test closed it. So another process writes the file here: this
//! one never has it open, and once that process is gone, nobody has.
// In test builds only (lib.rs). tests/test_omher_boundary.py counts what stands above this mark as the app's own code.
#[cfg(test)]
use std::path::Path;
use std::process::Command;

/// Writes the script `body` to `path` (its folder must exist) as a program anyone may run.
pub fn write(path: &Path, body: impl AsRef<str>) {
    let done = Command::new("/bin/sh")
        .args(["-c", "printf %s \"$2\" > \"$1\" && /bin/chmod 755 \"$1\"", "sh"])
        .arg(path)
        .arg(body.as_ref())
        .status()
        .unwrap();
    assert!(done.success(), "could not write {}", path.display());
}

/// Copies the program `from` to `to`.
pub fn copy(from: &Path, to: &Path) {
    assert!(Command::new("/bin/cp").arg(from).arg(to).status().unwrap().success(), "could not copy to {}", to.display());
}
