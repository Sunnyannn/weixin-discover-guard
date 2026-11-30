from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as wt
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import sys
import time

from PIL import Image

import cv2
import numpy as np

u32 = ct.WinDLL("user32", use_last_error=True)
k32 = ct.WinDLL("kernel32", use_last_error=True)
dwm = ct.WinDLL("dwmapi", use_last_error=True)
gdi = ct.WinDLL("gdi32", use_last_error=True)
RESULT = ct.c_ssize_t
MouseCallback = ct.WINFUNCTYPE(RESULT, ct.c_int, wt.WPARAM, wt.LPARAM)
LOCAL = Path(__file__).resolve().parent / ".local"
PROFILE_PATH = LOCAL / "profile.json"
EXIT_HOTKEY = 1


def bind(dll, name, result, *parameters):
    fn = getattr(dll, name)
    fn.restype = result
    fn.argtypes = parameters
    return fn


get_foreground = bind(u32, "GetForegroundWindow", wt.HWND)
window_at = bind(u32, "WindowFromPoint", wt.HWND, wt.POINT)
root_window = bind(u32, "GetAncestor", wt.HWND, wt.HWND, wt.UINT)
window_pid = bind(u32, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD))
get_window_dpi = bind(u32, "GetDpiForWindow", wt.UINT, wt.HWND)
get_rect = bind(u32, "GetWindowRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
get_attribute = bind(dwm, "DwmGetWindowAttribute", wt.LONG, wt.HWND, wt.DWORD,
                     ct.POINTER(wt.RECT), wt.DWORD)
open_process = bind(k32, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
process_image = bind(k32, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD,
                     wt.LPWSTR, ct.POINTER(wt.DWORD))
close_handle = bind(k32, "CloseHandle", wt.BOOL, wt.HANDLE)
module_handle = bind(k32, "GetModuleHandleW", wt.HMODULE, wt.LPCWSTR)
create_mutex = bind(k32, "CreateMutexW", wt.HANDLE, wt.LPVOID, wt.BOOL, wt.LPCWSTR)
set_dpi = bind(u32, "SetProcessDpiAwarenessContext", wt.BOOL, ct.c_void_p)
set_hook = bind(u32, "SetWindowsHookExW", wt.HHOOK, ct.c_int, MouseCallback, wt.HMODULE, wt.DWORD)
unset_hook = bind(u32, "UnhookWindowsHookEx", wt.BOOL, wt.HHOOK)
next_hook = bind(u32, "CallNextHookEx", RESULT, wt.HHOOK, ct.c_int, wt.WPARAM, wt.LPARAM)
register_hotkey = bind(u32, "RegisterHotKey", wt.BOOL, wt.HWND, ct.c_int, wt.UINT, wt.UINT)
unregister_hotkey = bind(u32, "UnregisterHotKey", wt.BOOL, wt.HWND, ct.c_int)
get_message = bind(u32, "GetMessageW", ct.c_int, ct.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)


class MouseInput(ct.Structure):
    _fields_ = [("pt", wt.POINT), ("data", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ct.c_size_t)]


class BitmapHeader(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG),
                ("planes", wt.WORD), ("bit_count", wt.WORD), ("compression", wt.DWORD),
                ("image_size", wt.DWORD), ("ppm_x", wt.LONG), ("ppm_y", wt.LONG),
                ("colors", wt.DWORD), ("important_colors", wt.DWORD)]


get_dc = bind(u32, "GetDC", wt.HDC, wt.HWND)
release_dc = bind(u32, "ReleaseDC", ct.c_int, wt.HWND, wt.HDC)
create_dc = bind(gdi, "CreateCompatibleDC", wt.HDC, wt.HDC)
delete_dc = bind(gdi, "DeleteDC", wt.BOOL, wt.HDC)
flush_gdi = bind(gdi, "GdiFlush", wt.BOOL)
create_dib = bind(gdi, "CreateDIBSection", wt.HANDLE, wt.HDC, ct.POINTER(BitmapHeader),
                  wt.UINT, ct.POINTER(ct.c_void_p), wt.HANDLE, wt.DWORD)
select_object = bind(gdi, "SelectObject", wt.HANDLE, wt.HDC, wt.HANDLE)
delete_object = bind(gdi, "DeleteObject", wt.BOOL, wt.HANDLE)
bitblt = bind(gdi, "BitBlt", wt.BOOL, wt.HDC, ct.c_int, ct.c_int, ct.c_int, ct.c_int,
              wt.HDC, ct.c_int, ct.c_int, wt.DWORD)


def capture_region(left, top, width, height):
    """Copy only the requested pixels from the desktop."""
    dc = get_dc(None)
    if not dc:
        raise OSError("GetDC failed")
    memory = None
    bitmap = None
    original = None
    try:
        memory = create_dc(dc)
        if not memory:
            raise OSError("CreateCompatibleDC failed")
        header = BitmapHeader(ct.sizeof(BitmapHeader), width, -height, 1, 32)
        pixels = ct.c_void_p()
        bitmap = create_dib(memory, ct.byref(header), 0, ct.byref(pixels), None, 0)
        if not bitmap or not pixels:
            raise OSError("CreateDIBSection failed")
        original = select_object(memory, bitmap)
        if not original or not bitblt(memory, 0, 0, width, height, dc, left, top, 0x00CC0020):
            raise OSError("Capturing the Weixin sidebar failed")
        if not flush_gdi():
            raise OSError("GdiFlush failed")
        buffer = ct.string_at(pixels, width * height * 4)
        return Image.frombytes("RGB", (width, height), buffer, "raw", "BGRX")
    finally:
        if original:
            select_object(memory, original)
        if bitmap:
            delete_object(bitmap)
        if memory:
            delete_dc(memory)
        release_dc(None, dc)


def get_bounds(hwnd):
    rect = wt.RECT()
    if get_attribute(hwnd, 9, ct.byref(rect), ct.sizeof(rect)) != 0:
        if not get_rect(hwnd, ct.byref(rect)):
            return None
    if rect.right <= rect.left or rect.bottom <= rect.top:
        return None
    return rect.left, rect.top, rect.right, rect.bottom


def executable_path(hwnd):
    pid = wt.DWORD()
    if not window_pid(hwnd, ct.byref(pid)):
        return None
    handle = open_process(0x1000, False, pid.value)
    if not handle:
        return None
    try:
        name = ct.create_unicode_buffer(32768)
        length = wt.DWORD(len(name))
        return Path(name.value) if process_image(handle, 0, name, ct.byref(length)) else None
    finally:
        close_handle(handle)


MENU_NAMES = ("moments", "channels", "search", "games", "mini-programs")
NORMAL_PITCH = 68


@lru_cache(maxsize=1)
def profile():
    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def templates():
    data = profile()
    with Image.open(LOCAL / "menu-text.png") as image:
        return tuple(
            np.array(image.crop((0, i * data["patch_height"],
                                 data["title_width"] if i == 0 else NORMAL_PITCH,
                                 (i + 1) * data["patch_height"])))
            for i in range(6)
        )


@lru_cache(maxsize=128)
def scaled_template(index, scale):
    template = templates()[index]
    return cv2.resize(template, (round(template.shape[1] * scale), round(template.shape[0] * scale)),
                      interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)


def match(image, index, scale, rectangle):
    x0, y0, x1, y1 = rectangle
    x0, y0 = max(0, round(x0)), max(0, round(y0))
    sample = image[y0:max(y0, round(y1)), x0:max(x0, round(x1))]
    template = scaled_template(index, scale)
    if sample.shape[0] < template.shape[0] or sample.shape[1] < template.shape[1]:
        return 0.0, 0.0, 0.0
    response = cv2.matchTemplate(sample, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, y) = cv2.minMaxLoc(cv2.absdiff(response, 0))
    return score, x + x0, y + y0 + template.shape[0] / 2


def classify_click(image, x, y, preferred=None, dpi=96):
    """Verify the current page and the clicked row from the same on-demand capture."""
    image = np.asarray(image.convert("L"))
    data = profile()
    base_scale = data["pitch"] / NORMAL_PITCH
    preferred = preferred if preferred is not None else base_scale
    # The calibrated size follows the app's own scaling, with monitor DPI as a hint.
    dpi_scale = base_scale * dpi / data["dpi"]
    scales = dict.fromkeys(
        round(scale, 3) for scale in
        (preferred, 1.0, dpi_scale, dpi_scale / 1.25, dpi_scale / 1.5,
         base_scale, 0.75, 0.8, 0.9, 1.1, 1.25, 1.5, 1.75, 2.0)
        if 0.65 <= scale <= 2.1
    )
    for scale in scales:
        pitch = NORMAL_PITCH * scale
        tx0 = data["title_x"] * scale
        header, hx, hy = match(image, 0, scale, (tx0 - 45 * scale, 0, tx0 + 98 * scale, 150 * scale))
        if header < 0.78:
            continue
        left = hx + (data["sidebar_left"] - data["title_x"]) * scale
        if not left <= x < left + data["sidebar_width"] * scale:
            continue
        tx = hx + (data["row_x"] - data["title_x"]) * scale
        moment_center = hy + data["moments_offset"] * scale
        moment, mx, my = match(image, 1, scale, (tx - 12 * scale, moment_center - 24 * scale,
                                                  tx + 83 * scale, moment_center + 24 * scale))
        if moment < 0.72:
            continue
        row = int((y - (my - pitch * 0.5)) // pitch)
        if row <= 0 or row >= len(MENU_NAMES):
            continue
        center = my + row * pitch
        score, _, _ = match(image, row + 1, scale, (mx - 9 * scale, center - 23 * scale,
                                                     mx + 78 * scale, center + 23 * scale))
        if score >= 0.73:
            return MENU_NAMES[row], scale
    return None, preferred


class Guard:
    def __init__(self):
        self.block_release = False
        self.preferred_scale = profile()["pitch"] / NORMAL_PITCH
        self.app = Path(profile()["exe"])
        self.hook = None

    def clicked_menu(self, point):
        target = window_at(point)
        hwnd = root_window(target, 2) if target else None
        if not hwnd or executable_path(hwnd) != self.app:
            return None
        bounds = get_bounds(hwnd)
        if not bounds:
            return None
        left, top, right, bottom = bounds
        x, y = point.x - left, point.y - top
        dpi = get_window_dpi(hwnd) or 96
        data = profile()
        dpi_scale = data["pitch"] / NORMAL_PITCH * dpi / data["dpi"]
        scale_limit = max(dpi_scale, self.preferred_scale, 1.05)
        max_x = min(right - left, round((data["sidebar_left"] + data["sidebar_width"] + 32) * scale_limit))
        max_y = min(bottom - top, round(data["capture_height"] * scale_limit))
        if not 0 <= x < max_x or not 0 <= y < max_y:
            return None
        image = capture_region(left, top, max_x, max_y)
        menu, scale = classify_click(image, x, y, self.preferred_scale, dpi)
        if menu is None:
            return None
        # The window can move or another window can cover the click during capture.
        target = window_at(point)
        if target and root_window(target, 2) == hwnd and get_bounds(hwnd) == bounds:
            self.preferred_scale = scale
            return menu
        return None

    def on_mouse(self, code, message, data):
        if code >= 0 and message == 0x0202 and self.block_release:
            self.block_release = False
            return 1
        if code >= 0 and message == 0x0201:
            self.block_release = False
            try:
                started = time.perf_counter()
                point = ct.cast(data, ct.POINTER(MouseInput)).contents.pt
                menu = self.clicked_menu(point)
                if menu:
                    self.block_release = True
                    logging.info("blocked menu=%s elapsed_ms=%.1f", menu,
                                 (time.perf_counter() - started) * 1000)
                    return 1
            except (OSError, ValueError, cv2.error):
                logging.exception("click verification failed")
        return next_hook(self.hook, code, message, data)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stdout)
    if not set_dpi(ct.c_void_p(-4)) and ct.get_last_error() != 5:
        raise ct.WinError(ct.get_last_error())

    ct.set_last_error(0)
    mutex = create_mutex(None, False, r"Local\WeixinDiscoverYOLOGuard")
    if not mutex:
        raise ct.WinError(ct.get_last_error())
    try:
        if ct.get_last_error() == 183:
            logging.info("already-running")
            return 77
        cv2.setNumThreads(1)
        templates()

        guard = Guard()
        callback = MouseCallback(guard.on_mouse)
        if not register_hotkey(None, EXIT_HOTKEY, 0x4003, 0x79):  # Ctrl+Alt+F10
            raise ct.WinError(ct.get_last_error())
        try:
            guard.hook = set_hook(14, callback, module_handle(None), 0)  # WH_MOUSE_LL
            if not guard.hook:
                raise ct.WinError(ct.get_last_error())
            try:
                logging.info("ready mode=on-click pid=%d hotkey=Ctrl+Alt+F10", os.getpid())
                msg = wt.MSG()
                while True:
                    result = get_message(ct.byref(msg), None, 0, 0)
                    if result < 0:
                        raise ct.WinError(ct.get_last_error())
                    if result == 0 or (msg.message == 0x0312 and msg.wParam == EXIT_HOTKEY):
                        break
            finally:
                unset_hook(guard.hook)
        finally:
            unregister_hotkey(None, EXIT_HOTKEY)
    finally:
        close_handle(mutex)


if __name__ == "__main__":
    raise SystemExit(main())
