"""One language per application session. The UI locks the selector during work."""

from __future__ import annotations
import locale
import sys

CODES = ("zh", "en", "ja")
NAMES = ("简体中文", "English", "日本語")


def default():
    try:
        if sys.platform == "win32":
            import ctypes

            name = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "")
        else:
            name = locale.getlocale()[0] or ""
        return next((c for c in CODES if name.startswith(c)), "en")
    except (ValueError, OSError):
        return "en"


code = default()


def use(language):
    global code
    if language in CODES:
        code = language


def tr(zh, en, ja):
    return (zh, en, ja)[CODES.index(code)]
