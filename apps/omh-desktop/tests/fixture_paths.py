"""Disposable paths that stay hostile on every platform without failing to exist on Windows."""

import os
import unittest

# Each character breaks a store opened through an unescaped SQLite URI. Windows forbids "?" in a name.
HOME_NAME = "home #문서" + ("" if os.name == "nt" else "?")


def symlink_or_skip(link, target, **options):
    """Create the link, or skip only where Windows withholds the privilege to make one."""
    try:
        link.symlink_to(target, **options)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        raise unittest.SkipTest("this Windows account may not create symbolic links") from None
