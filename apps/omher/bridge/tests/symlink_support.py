"""Whether this system lets a test make a symbolic link: Windows refuses without Developer Mode or an elevated shell."""
from __future__ import annotations

import os
import tempfile

NO_SYMLINK = "this system cannot make symlinks (Windows without the privilege)"


def _can_symlink() -> bool:
    with tempfile.TemporaryDirectory() as d:
        try:
            os.symlink("target", os.path.join(d, "link"))
        except (OSError, NotImplementedError):
            return False
    return True


CAN_SYMLINK = _can_symlink()
