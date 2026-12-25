"""System-wide hotkey for Windows, independent of the GUI and of the keyboard layout

The key state is polled (GetAsyncKeyState) instead of RegisterHotKey: many games register raw input
with RIDEV_NOHOTKEYS, which silently disables RegisterHotKey while the game is in focus. Polling
works there (OBS does the same). Keys are stored as virtual keys with Latin names, so "alt+m"
fires on Russian, English or any other layout

    hk = GlobalHotkey("alt+f10", callback)
    hk.start()
    ...
    hk.stop()
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
from typing import Callable

log = logging.getLogger("screen_replay.hotkey")

MODS = {"alt": 0x1, "ctrl": 0x2, "control": 0x2, "shift": 0x4, "win": 0x8, "meta": 0x8}
MOD_NOREPEAT = 0x4000
NAMED_KEYS = {
    "space": 0x20, "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdown": 0x22, "end": 0x23,
    "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "print": 0x2C,
    "printscreen": 0x2C, "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E, "pause": 0x13,
    "scrolllock": 0x91, "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "esc": 0x1B,
    "escape": 0x1B, "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE,
    ",": 0xBC, ".": 0xBE, "/": 0xBF, "\\": 0xDC,
}
# Russian (ЙЦУКЕН) letters -> keys of the same physical position, for hotkeys saved by older versions
_RU = "йцукенгшщзхъфывапролджэячсмитьбюё"
_EN = "qwertyuiop[]asdfghjkl;'zxcvbnm,.`"
RU_TO_LATIN = dict(zip(_RU, _EN))
MOD_VKS = {0x1: (0x12,), 0x2: (0x11,), 0x4: (0x10,), 0x8: (0x5B, 0x5C)}  # alt, ctrl, shift, win
MODIFIER_VKS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}


def vk_name(vk: int) -> str | None:
    """Virtual key -> Latin name used in the config ("m", "f10", "num5", "pageup"), or None"""
    if 0x41 <= vk <= 0x5A or 0x30 <= vk <= 0x39:
        return chr(vk).lower()
    if 0x70 <= vk <= 0x87:
        return f"f{vk - 0x6F}"
    if 0x60 <= vk <= 0x69:
        return f"num{vk - 0x60}"
    for name, code in NAMED_KEYS.items():
        if code == vk:
            return name
    return None


def combo_from_vk(mods: int, vk: int) -> str | None:
    name = vk_name(vk)
    if name is None:
        return None
    parts = [m for bit, m in ((0x2, "ctrl"), (0x1, "alt"), (0x4, "shift"), (0x8, "win")) if mods & bit]
    return "+".join(parts + [name])


def parse_hotkey(text: str) -> tuple[int, int]:
    """"alt+f10" -> (modifiers, virtual key). Raises ValueError for unknown keys"""
    parts = [p.strip().lower() for p in text.replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    mods, key = 0, parts[-1]
    key = RU_TO_LATIN.get(key, key)
    for p in parts[:-1]:
        if p not in MODS:
            raise ValueError(f"unknown modifier: {p}")
        mods |= MODS[p]
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        vk = 0x70 + int(key[1:]) - 1
    elif key.startswith("num") and key[3:].isdigit() and len(key) == 4:
        vk = 0x60 + int(key[3])
    elif len(key) == 1 and key.isascii() and key.isalnum():
        vk = ord(key.upper())
    elif key in NAMED_KEYS:
        vk = NAMED_KEYS[key]
    else:
        raise ValueError(f"unknown key: {key}")
    return mods, vk


def normalize_hotkey(text: str) -> str:
    """Any saved form ("Alt+Ь", "ALT+m") -> canonical Latin form ("alt+m"); unknown text is returned as is"""
    try:
        mods, vk = parse_hotkey(text)
    except ValueError:
        return text
    return combo_from_vk(mods, vk) or text


def pretty_hotkey(text: str) -> str:
    text = normalize_hotkey(text)
    return "+".join(p.capitalize() if len(p) > 1 else p.upper() for p in text.lower().split("+") if p)


class GlobalHotkey:
    POLL_SEC = 0.015

    def __init__(self, combo: str, callback: Callable[[], None]):
        self.combo = combo
        self.callback = callback
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.paused = False  # a new combination is being recorded in Settings
        self.ok = False

    def start(self) -> bool:
        if os.name != "nt" or not self.combo:
            return False
        try:
            self._mods, self._vk = parse_hotkey(self.combo)
        except ValueError as e:
            log.warning("Hotkey %r ignored: %s", self.combo, e)
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="hotkey")
        self._thread.start()
        self.ok = True
        log.info("Hotkey %s active (works in games and on any keyboard layout)", pretty_hotkey(self.combo))
        return True

    def _run(self) -> None:
        user32 = ctypes.WinDLL("user32")
        user32.GetAsyncKeyState.restype = ctypes.c_short

        def down(vk: int) -> bool:
            return bool(user32.GetAsyncKeyState(vk) & 0x8000)

        was = False
        while not self._stop.wait(self.POLL_SEC):
            try:
                # the hotkey's own modifiers must be down; extra ones held in a game (Shift to run,
                # Ctrl to crouch) do not block it
                now = down(self._vk) and all(
                    any(down(v) for v in vks) for bit, vks in MOD_VKS.items() if self._mods & bit)
            except Exception:
                now = False
            if now and not was and not self.paused:
                try:
                    self.callback()
                except Exception as e:
                    log.error("Hotkey handler failed: %s", e)
            was = now

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(2)
        self._thread = None
