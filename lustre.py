"""
Lustre — a glossy, background Windows app for local image work.

Three tools live behind one global shortcut:
  * AI background remover (IS-Net / U²-Net via the bundled Node worker)
  * PNG / JPG / WEBP / BMP / TIFF / ICO conversion
  * PDF maker from several images

The app has no browser, no server and no console window. It lives in the
tray, opens a Liquid Glass selection panel at the cursor, keeps a small drop
stage on screen and reports progress with a liquid ring driven by the real
processing state. Everything is rendered locally with Pillow and shown with
per-pixel layered Win32 windows.
"""

from __future__ import annotations

import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
import traceback
import winreg
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

# --------------------------------------------------------------------- paths

ROOT = Path(__file__).resolve().parent
APP_NAME = "Lustre"
CLASS_NAME = "LustreWindowClass"
HOST_TITLE = "LustreHostWindow"
SINGLE_MUTEX = "Local\\LustreAppMutex"

if os.environ.get("LOCALAPPDATA"):
    LOG_DIR = Path(os.environ["LOCALAPPDATA"]) / APP_NAME
else:
    LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = LOG_DIR / "lustre.log"
CONFIG_DIR = Path(os.environ.get("APPDATA") or ROOT) / APP_NAME
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_PATH = CONFIG_DIR / "config.json"
ASSETS = ROOT / "assets"
ICON_PATH = ASSETS / "lustre.ico"

if LOG_PATH.exists() and LOG_PATH.stat().st_size > 2_000_000:
    try:
        LOG_PATH.replace(LOG_DIR / "lustre.old.log")
    except OSError:
        pass

_LOG_LOCK = threading.Lock()
_STDOUT_IS_LOG = False
_EXPLORER_IMPORT_ERROR: str | None = None
_EXPLORER_RUNTIME_ERROR: str | None = None
if sys.stdout is None or sys.stderr is None:
    try:
        _log_stream = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = _log_stream
        if sys.stderr is None:
            sys.stderr = _log_stream
        _STDOUT_IS_LOG = True
    except OSError:
        pass


def log(message: str) -> None:
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}"
    try:
        with _LOG_LOCK:
            with open(LOG_PATH, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
    except OSError:
        pass
    if not _STDOUT_IS_LOG:
        try:
            print(line, flush=True)
        except Exception:
            pass


def _fatal(message: str) -> None:
    log(message)
    try:
        ctypes.windll.user32.MessageBoxW(None, message, APP_NAME, 0x10)
    except Exception:
        pass
    raise SystemExit(1)


try:
    from PIL import Image, ImageChops

    import render
    import engine
except Exception as exc:  # pragma: no cover - startup guard
    _fatal(f"Lustre could not start.\n\n{exc}\n\nRun: pip install -r requirements.txt")
    raise

if not ICON_PATH.is_file():
    try:
        render.make_tray_icon(ICON_PATH)
    except Exception:
        log("could not create tray icon:\n" + traceback.format_exc())

# ---------------------------------------------------------------- win32 types

HWND = wintypes.HWND
HINSTANCE = wintypes.HINSTANCE
HICON = wintypes.HICON
HCURSOR = wintypes.HCURSOR
HBRUSH = wintypes.HBRUSH
HDC = wintypes.HDC
HMENU = wintypes.HMENU
HANDLE = wintypes.HANDLE
UINT = wintypes.UINT
DWORD = wintypes.DWORD
WORD = wintypes.WORD
BYTE = wintypes.BYTE
BOOL = wintypes.BOOL
WCHAR = wintypes.WCHAR
LPCWSTR = wintypes.LPCWSTR
LPWSTR = wintypes.LPWSTR
POINT = wintypes.POINT
RECT = wintypes.RECT
SIZE = wintypes.SIZE
MSG = wintypes.MSG
WPARAM = ctypes.c_size_t
LPARAM = ctypes.c_ssize_t
LRESULT = ctypes.c_ssize_t
UINT_PTR = ctypes.c_size_t
ULONG_PTR = ctypes.c_size_t
SHORT = ctypes.c_short
ATOM = ctypes.c_ushort
HHOOK = HANDLE
HGDIOBJ = HANDLE
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, WPARAM, LPARAM)
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HWND, UINT, WPARAM, LPARAM)


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", DWORD), ("Data2", WORD), ("Data3", WORD),
        ("Data4", BYTE * 8),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", UINT), ("style", UINT), ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", HINSTANCE), ("hIcon", HICON), ("hCursor", HCURSOR),
        ("hbrBackground", HBRUSH), ("lpszMenuName", LPCWSTR),
        ("lpszClassName", LPCWSTR), ("hIconSm", HICON),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
        ("biPlanes", WORD), ("biBitCount", WORD), ("biCompression", DWORD),
        ("biSizeImage", DWORD), ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", DWORD),
        ("biClrImportant", DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", DWORD * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
        ("dwFlags", DWORD),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", DWORD), ("hWnd", HWND), ("uID", UINT), ("uFlags", UINT),
        ("uCallbackMessage", UINT), ("hIcon", HICON), ("szTip", WCHAR * 128),
        ("dwState", DWORD), ("dwStateMask", DWORD), ("szInfo", WCHAR * 256),
        ("uVersion", UINT), ("szInfoTitle", WCHAR * 64), ("dwInfoFlags", DWORD),
        ("guidItem", GUID), ("hBalloonIcon", HICON),
    ]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [
        ("cbSize", DWORD), ("dwFlags", DWORD), ("hwndTrack", HWND),
        ("dwHoverTime", DWORD),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT), ("mouseData", DWORD), ("flags", DWORD),
        ("time", DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class OPENFILENAMEW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", DWORD), ("hwndOwner", HWND), ("hInstance", HINSTANCE),
        ("lpstrFilter", LPCWSTR), ("lpstrCustomFilter", LPWSTR),
        ("nMaxCustFilter", DWORD), ("nFilterIndex", DWORD),
        ("lpstrFile", LPWSTR), ("nMaxFile", DWORD), ("lpstrFileTitle", LPWSTR),
        ("nMaxFileTitle", DWORD), ("lpstrInitialDir", LPCWSTR),
        ("lpstrTitle", LPCWSTR), ("Flags", DWORD), ("nFileOffset", WORD),
        ("nFileExtension", WORD), ("lpstrDefExt", LPCWSTR),
        ("lCustData", LPARAM), ("lpfnHook", ctypes.c_void_p),
        ("lpTemplateName", LPCWSTR), ("pvReserved", ctypes.c_void_p),
        ("dwReserved", DWORD), ("FlagsEx", DWORD),
    ]


class BROWSEINFOW(ctypes.Structure):
    _fields_ = [
        ("hwndOwner", HWND), ("pidlRoot", ctypes.c_void_p),
        ("pszDisplayName", LPWSTR), ("lpszTitle", LPCWSTR),
        ("ulFlags", UINT), ("lpfn", ctypes.c_void_p), ("lParam", LPARAM),
        ("iImage", ctypes.c_int),
    ]


# --------------------------------------------------------------- win32 calls

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
comdlg32 = ctypes.WinDLL("comdlg32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


def _fn(dll, name, restype, argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


register_class = _fn(user32, "RegisterClassExW", ATOM, [ctypes.POINTER(WNDCLASSEXW)])
create_window = _fn(user32, "CreateWindowExW", HWND, [
    DWORD, LPCWSTR, LPCWSTR, DWORD, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, HWND, HMENU, HINSTANCE, ctypes.c_void_p,
])
def_window_proc = _fn(user32, "DefWindowProcW", LRESULT, [HWND, UINT, WPARAM, LPARAM])
destroy_window = _fn(user32, "DestroyWindow", BOOL, [HWND])
post_quit = _fn(user32, "PostQuitMessage", None, [ctypes.c_int])
post_message = _fn(user32, "PostMessageW", BOOL, [HWND, UINT, WPARAM, LPARAM])
get_message = _fn(user32, "GetMessageW", ctypes.c_int, [ctypes.POINTER(MSG), HWND, UINT, UINT])
translate_message = _fn(user32, "TranslateMessage", BOOL, [ctypes.POINTER(MSG)])
dispatch_message = _fn(user32, "DispatchMessageW", LRESULT, [ctypes.POINTER(MSG)])
set_timer = _fn(user32, "SetTimer", UINT_PTR, [HWND, UINT_PTR, UINT, ctypes.c_void_p])
kill_timer = _fn(user32, "KillTimer", BOOL, [HWND, UINT_PTR])
register_hotkey = _fn(user32, "RegisterHotKey", BOOL, [HWND, ctypes.c_int, UINT, UINT])
unregister_hotkey = _fn(user32, "UnregisterHotKey", BOOL, [HWND, ctypes.c_int])
set_hook = _fn(user32, "SetWindowsHookExW", HHOOK, [ctypes.c_int, HOOKPROC, HINSTANCE, DWORD])
unhook = _fn(user32, "UnhookWindowsHookEx", BOOL, [HHOOK])
call_next_hook = _fn(user32, "CallNextHookEx", LRESULT, [HHOOK, ctypes.c_int, WPARAM, LPARAM])
get_async_key = _fn(user32, "GetAsyncKeyState", SHORT, [ctypes.c_int])
get_cursor_pos = _fn(user32, "GetCursorPos", BOOL, [ctypes.POINTER(POINT)])
get_foreground_window = _fn(user32, "GetForegroundWindow", HWND, [])
set_cursor_pos = _fn(user32, "SetCursorPos", BOOL, [ctypes.c_int, ctypes.c_int])
set_cursor = _fn(user32, "SetCursor", HCURSOR, [HCURSOR])
load_cursor = _fn(user32, "LoadCursorW", HCURSOR, [HINSTANCE, ctypes.c_void_p])
load_image = _fn(user32, "LoadImageW", HANDLE, [HINSTANCE, LPCWSTR, UINT, ctypes.c_int, ctypes.c_int, UINT])
load_icon = _fn(user32, "LoadIconW", HICON, [HINSTANCE, ctypes.c_void_p])
destroy_icon = _fn(user32, "DestroyIcon", BOOL, [HICON])
get_dc = _fn(user32, "GetDC", HDC, [HWND])
release_dc = _fn(user32, "ReleaseDC", ctypes.c_int, [HWND, HDC])
update_layered = _fn(user32, "UpdateLayeredWindow", BOOL, [
    HWND, HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE), HDC,
    ctypes.POINTER(POINT), DWORD, ctypes.POINTER(BLENDFUNCTION), DWORD,
])
show_window = _fn(user32, "ShowWindow", BOOL, [HWND, ctypes.c_int])
is_visible = _fn(user32, "IsWindowVisible", BOOL, [HWND])
monitor_from_point = _fn(user32, "MonitorFromPoint", HANDLE, [POINT, DWORD])
get_monitor_info = _fn(user32, "GetMonitorInfoW", BOOL, [HANDLE, ctypes.POINTER(MONITORINFO)])
track_mouse_event = _fn(user32, "TrackMouseEvent", BOOL, [ctypes.POINTER(TRACKMOUSEEVENT)])
set_capture = _fn(user32, "SetCapture", HWND, [HWND])
release_capture = _fn(user32, "ReleaseCapture", BOOL, [])
set_foreground = _fn(user32, "SetForegroundWindow", BOOL, [HWND])
find_window = _fn(user32, "FindWindowW", HWND, [LPCWSTR, LPCWSTR])
register_window_message = _fn(user32, "RegisterWindowMessageW", UINT, [LPCWSTR])
create_popup_menu = _fn(user32, "CreatePopupMenu", HMENU, [])
append_menu = _fn(user32, "AppendMenuW", BOOL, [HMENU, UINT, UINT_PTR, LPCWSTR])
track_popup_menu = _fn(user32, "TrackPopupMenu", UINT, [
    HMENU, UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, HWND, ctypes.c_void_p,
])
destroy_menu = _fn(user32, "DestroyMenu", BOOL, [HMENU])
open_clipboard = _fn(user32, "OpenClipboard", BOOL, [HWND])
get_clipboard_data = _fn(user32, "GetClipboardData", HANDLE, [UINT])
close_clipboard = _fn(user32, "CloseClipboard", BOOL, [])
set_dpi_context = _fn(user32, "SetProcessDpiAwarenessContext", BOOL, [ctypes.c_void_p])
set_dpi_aware = _fn(user32, "SetProcessDPIAware", BOOL, [])
get_module_handle = _fn(kernel32, "GetModuleHandleW", HINSTANCE, [LPCWSTR])
create_mutex = _fn(kernel32, "CreateMutexW", HANDLE, [ctypes.c_void_p, BOOL, LPCWSTR])
close_handle = _fn(kernel32, "CloseHandle", BOOL, [HANDLE])
get_last_error = _fn(kernel32, "GetLastError", DWORD, [])

create_compatible_dc = _fn(gdi32, "CreateCompatibleDC", HDC, [HDC])
delete_dc = _fn(gdi32, "DeleteDC", BOOL, [HDC])
create_dib_section = _fn(gdi32, "CreateDIBSection", HANDLE, [
    HDC, ctypes.POINTER(BITMAPINFO), UINT, ctypes.POINTER(ctypes.c_void_p),
    HANDLE, DWORD,
])
select_object = _fn(gdi32, "SelectObject", HGDIOBJ, [HDC, HGDIOBJ])
delete_object = _fn(gdi32, "DeleteObject", BOOL, [HGDIOBJ])

shell_notify_icon = _fn(shell32, "Shell_NotifyIconW", BOOL, [DWORD, ctypes.POINTER(NOTIFYICONDATAW)])
drag_accept_files = _fn(shell32, "DragAcceptFiles", None, [HWND, BOOL])
drag_query_file = _fn(shell32, "DragQueryFileW", UINT, [HANDLE, UINT, LPWSTR, UINT])
drag_finish = _fn(shell32, "DragFinish", None, [HANDLE])
browse_for_folder = _fn(shell32, "SHBrowseForFolderW", ctypes.c_void_p, [ctypes.POINTER(BROWSEINFOW)])
get_path_from_idlist = _fn(shell32, "SHGetPathFromIDListW", BOOL, [ctypes.c_void_p, LPWSTR])
get_open_file_name = _fn(comdlg32, "GetOpenFileNameW", BOOL, [ctypes.POINTER(OPENFILENAMEW)])
co_initialize = _fn(ole32, "CoInitializeEx", ctypes.c_long, [ctypes.c_void_p, DWORD])
co_uninitialize = _fn(ole32, "CoUninitialize", None, [])
co_task_mem_free = _fn(ole32, "CoTaskMemFree", None, [ctypes.c_void_p])

# ----------------------------------------------------------------- constants

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
WM_TIMER = 0x0113
WM_HOTKEY = 0x0312
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
WM_DROPFILES = 0x0233
WM_MOUSELEAVE = 0x02A3
WM_NULL = 0x0000
WM_APP = 0x8000
WM_APP_JOB = WM_APP + 1
WM_APP_TRAY = WM_APP + 3
WM_APP_CLICK_TRIGGER = WM_APP + 4
WM_APP_OUTSIDE_CLICK = WM_APP + 5
WM_APP_SHOW = WM_APP + 6
WM_APP_WHEEL = WM_APP + 7
WM_APP_WHEEL_START = WM_APP + 8
WM_APP_SETTINGS = WM_APP + 9

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_ACCEPTFILES = 0x00000010
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
ULW_ALPHA = 2
AC_SRC_OVER = 0
AC_SRC_ALPHA = 1
DIB_RGB_COLORS = 0
MA_NOACTIVATE = 3
TME_LEAVE = 2
MONITOR_DEFAULTTOPRIMARY = 1
MONITOR_DEFAULTTONEAREST = 2

NIM_ADD = 0
NIM_DELETE = 2
NIF_MESSAGE = 1
NIF_ICON = 2
NIF_TIP = 4
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
LR_DEFAULTSIZE = 0x40
IDC_ARROW = 32512
IDC_HAND = 32649
IDI_APPLICATION = 32512

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28

HOTKEY_MAIN = 1
HOTKEY_ESC = 2
TIMER_UI = 1

MENU_OPEN = 1001
MENU_CHOOSE = 1002
MENU_STAGE = 1003
MENU_OUTPUT = 1004
MENU_CHANGE_OUTPUT = 1005
MENU_AUTOSTART = 1006
MENU_HELP = 1007
MENU_QUIT = 1008
MENU_CLEAR = 1009
MENU_SETTINGS = 1010
WH_MOUSE_LL = 14
HC_ACTION = 0

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
MF_CHECKED = 0x0008
MF_GRAYED = 0x0001
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080

OFN_ALLOWMULTISELECT = 0x00000200
OFN_EXPLORER = 0x00080000
OFN_FILEMUSTEXIST = 0x00001000
OFN_PATHMUSTEXIST = 0x00000800
OFN_NOCHANGEDIR = 0x00000008
OFN_HIDEREADONLY = 0x00000004
BIF_RETURNONLYFSDIRS = 0x0001
BIF_NEWDIALOGSTYLE = 0x0040
BIF_EDITBOX = 0x0010
ERROR_ALREADY_EXISTS = 183

# Surface sizes live in the renderer so window and artwork stay in step.
PANEL_W, PANEL_H = render.PANEL_W, render.PANEL_H
STAGE_W, STAGE_H = render.STAGE_W, render.STAGE_H
PROGRESS_W, PROGRESS_H = render.PROGRESS_W, render.PROGRESS_H
TOAST_W, TOAST_H = render.TOAST_W, render.TOAST_H


# ------------------------------------------------------------------- helpers

def dpi_aware() -> None:
    try:
        if set_dpi_context(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        set_dpi_aware()
    except Exception:
        pass


def cursor_pos() -> tuple[int, int]:
    pt = POINT()
    get_cursor_pos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def monitor_work_at(x: int, y: int) -> RECT:
    mon = monitor_from_point(POINT(int(x), int(y)), MONITOR_DEFAULTTONEAREST)
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if mon and get_monitor_info(mon, ctypes.byref(info)):
        return info.rcWork
    return RECT(0, 0, 1920, 1080)


def primary_work() -> RECT:
    mon = monitor_from_point(POINT(0, 0), MONITOR_DEFAULTTOPRIMARY)
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if mon and get_monitor_info(mon, ctypes.byref(info)):
        return info.rcWork
    return RECT(0, 0, 1920, 1080)


def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def clamp_rect(x: int, y: int, w: int, h: int, work: RECT) -> tuple[int, int]:
    if work.right - work.left < w:
        x = work.left
    else:
        x = clamp(x, work.left + 8, work.right - w - 8)
    if work.bottom - work.top < h:
        y = work.top
    else:
        y = clamp(y, work.top + 8, work.bottom - h - 8)
    return x, y


def premultiplied_bgra(img: Image.Image) -> bytes:
    img = img.convert("RGBA")
    r, g, b, a = img.split()
    r = ImageChops.multiply(r, a)
    g = ImageChops.multiply(g, a)
    b = ImageChops.multiply(b, a)
    return Image.merge("RGBA", (b, g, r, a)).tobytes()


def show_layered(hwnd: int, img: Image.Image, x: int, y: int, opacity: int = 255) -> bool:
    """Paint an RGBA image into a layered window at screen x/y."""
    if not hwnd:
        return False
    w, h = img.size
    opacity = clamp(opacity, 0, 255)
    screen = get_dc(None)
    if not screen:
        return False
    mem = create_compatible_dc(screen)
    if not mem:
        release_dc(None, screen)
        return False
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0
    bits = ctypes.c_void_p()
    hbmp = create_dib_section(mem, ctypes.byref(bmi), DIB_RGB_COLORS,
                              ctypes.byref(bits), None, 0)
    if not hbmp or not bits:
        delete_dc(mem)
        release_dc(None, screen)
        return False
    data = premultiplied_bgra(img)
    ctypes.memmove(bits, data, len(data))
    old = select_object(mem, hbmp)
    dst = POINT(int(x), int(y))
    size = SIZE(w, h)
    src = POINT(0, 0)
    blend = BLENDFUNCTION(AC_SRC_OVER, 0, opacity, AC_SRC_ALPHA)
    ok = update_layered(hwnd, screen, ctypes.byref(dst), ctypes.byref(size),
                        mem, ctypes.byref(src), 0, ctypes.byref(blend), ULW_ALPHA)
    select_object(mem, old)
    delete_object(hbmp)
    delete_dc(mem)
    release_dc(None, screen)
    if not is_visible(hwnd):
        show_window(hwnd, SW_SHOWNOACTIVATE)
    return bool(ok)


def is_image(path: Path) -> bool:
    return path.suffix.lower() in engine.IMAGE_EXTS


def clip_text(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: max(1, limit - 1)] + "…"


def friendly_dir(path: Path) -> str:
    try:
        pictures = Path.home() / "Pictures"
        if path.parent.resolve() == pictures.resolve():
            return f"Pictures\\{path.name}"
    except OSError:
        pass
    return clip_text(str(path), 42)



def read_explorer_selected_files() -> list[Path]:
    """Read selected image files from the foreground Explorer window via pywin32."""
    global _EXPLORER_IMPORT_ERROR, _EXPLORER_RUNTIME_ERROR

    # A broken/missing pywin32 install cannot recover during this process.
    # Cache the import failure and log the full traceback once, not per wheel tick.
    if _EXPLORER_IMPORT_ERROR:
        return []
    try:
        import pythoncom
        import win32com.client
    except Exception as exc:
        _EXPLORER_IMPORT_ERROR = (
            f"{type(exc).__name__}: {exc} "
            f"(Python {sys.version.split()[0]}, executable: {sys.executable})"
        )
        log("Explorer COM dependency import failed. Install/repair pywin32 "
            "for this exact Python interpreter; the module is 'pythoncom' "
            "(not 'pycom').\n" + traceback.format_exc())
        return []

    initialized = False
    try:
        pythoncom.CoInitialize()
        initialized = True
        foreground = int(get_foreground_window() or 0)
        if not foreground:
            return []
        shell = win32com.client.Dispatch("Shell.Application")
        for window in shell.Windows():
            try:
                if int(window.HWND) != foreground:
                    continue
                selected = window.Document.SelectedItems()
                paths: list[Path] = []
                for index in range(selected.Count):
                    item = selected.Item(index)
                    path = Path(str(item.Path))
                    if path.is_file() and is_image(path):
                        paths.append(path)
                return paths
            except Exception:
                # Other Shell windows may not expose an Explorer selection.
                continue
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        if message != _EXPLORER_RUNTIME_ERROR:
            _EXPLORER_RUNTIME_ERROR = message
            log("Explorer COM selection query failed: " + message + "\n"
                + traceback.format_exc())
    finally:
        if initialized:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass
    return []


def read_clipboard_files() -> list[Path]:
    """Return CF_HDROP files currently on the clipboard."""
    CF_HDROP = 15
    if not open_clipboard(None):
        return []
    try:
        handle = get_clipboard_data(CF_HDROP)
        if not handle:
            return []
        count = drag_query_file(handle, 0xFFFFFFFF, None, 0)
        paths: list[Path] = []
        for i in range(count):
            buf = ctypes.create_unicode_buffer(32768)
            drag_query_file(handle, i, buf, 32768)
            if buf.value:
                p = Path(buf.value)
                if p.is_file():
                    paths.append(p)
        return paths
    except Exception:
        log("clipboard read failed:\n" + traceback.format_exc())
        return []
    finally:
        try:
            close_clipboard()
        except Exception:
            pass


def pick_files(owner: int | None = None) -> list[Path]:
    filt = ("Images\0"
            "*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tif;*.tiff;*.gif;*.ico;"
            "*.heic;*.heif;*.avif\0"
            "All files\0*.*\0\0")
    filt_buf = ctypes.create_unicode_buffer(filt)
    file_buf = ctypes.create_unicode_buffer(65536)
    ofn = OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.hwndOwner = owner or None
    ofn.lpstrFilter = ctypes.cast(filt_buf, LPCWSTR)
    ofn.lpstrFile = ctypes.cast(file_buf, LPWSTR)
    ofn.nMaxFile = 65536
    ofn.lpstrTitle = "Choose images for Lustre"
    ofn.Flags = (OFN_ALLOWMULTISELECT | OFN_EXPLORER | OFN_FILEMUSTEXIST |
                 OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR | OFN_HIDEREADONLY)
    if not get_open_file_name(ctypes.byref(ofn)):
        return []
    raw = bytes(file_buf).decode("utf-16-le", "ignore")
    parts = [p for p in raw.split("\0") if p]
    if not parts:
        return []
    if len(parts) == 1:
        paths = [Path(parts[0])]
    else:
        base = Path(parts[0])
        paths = [base / name for name in parts[1:]]
    return [p for p in paths if p.is_file()]


def pick_folder(owner: int | None = None) -> Path | None:
    name_buf = ctypes.create_unicode_buffer(260)
    bi = BROWSEINFOW()
    bi.hwndOwner = owner or None
    bi.pszDisplayName = ctypes.cast(name_buf, LPWSTR)
    bi.lpszTitle = "Choose where Lustre saves files"
    bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX
    pidl = browse_for_folder(ctypes.byref(bi))
    if not pidl:
        return None
    try:
        path_buf = ctypes.create_unicode_buffer(32768)
        if get_path_from_idlist(pidl, path_buf):
            return Path(path_buf.value)
        return None
    finally:
        co_task_mem_free(pidl)


def pythonw_path() -> Path:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return candidate if candidate.is_file() else exe


def autostart_command() -> str:
    return f'"{pythonw_path()}" "{Path(__file__).resolve()}"'


class LustreApp:
    def __init__(self, demo: str | None = None, demo_job: tuple[str, Path] | None = None):
        self.demo = demo
        self.demo_job = demo_job
        self.hinst = get_module_handle(None)
        self.host = 0
        self.stage = 0
        self.panel = 0
        self.progress = 0
        self.toast = 0
        self.mutex = 0
        self.icon = 0
        self.icon_owned = False
        self.nid: NOTIFYICONDATAW | None = None
        self.hotkey_ok = False
        self.hotkey_label = "Ctrl+Alt+Space"
        self.esc_registered = False
        self.mouse_hook = 0
        self.mouse_hook_proc = None
        self.taskbar_msg = register_window_message("TaskbarCreated")
        self.cursor_arrow = load_cursor(None, ctypes.c_void_p(IDC_ARROW))
        self.cursor_hand = load_cursor(None, ctypes.c_void_p(IDC_HAND))
        self.wndproc_cb = WNDPROC(self._wndproc)
        self.events: queue.Queue = queue.Queue()
        self.cleaned = False
        self.com_initialized = False

        self.config = self._load_config()
        if not self.config.get("tray_first_mode"):
            self.config["stage_visible"] = False
            self.config["tray_first_mode"] = True
        out = Path(str(self.config.get("output_dir") or engine.default_output_dir()))
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError:
            out = engine.default_output_dir()
        self.output_dir = out

        self.staged: list[Path] = []
        self.stage_visible = bool(self.config.get("stage_visible", False))
        self.stage_x = int(self.config.get("stage_x") or 0)
        self.stage_y = int(self.config.get("stage_y") or 0)
        self.stage_hover = False
        self.stage_drag: dict | None = None
        self.stage_cache: dict[tuple[bool, str], Image.Image] = {}

        self.panel_open = False
        self.panel_dir = 0  # +1 fading in, -1 fading out, 0 settled
        self.panel_x = 0
        self.panel_y = 0
        self.panel_hover = -1
        self.panel_center = False
        self.panel_wheel_mode = False
        self.panel_alpha = 255
        self.panel_focus = 1.0
        self.panel_img: Image.Image | None = None
        self.panel_open_at = 0.0
        self.panel_center_at: tuple[int, int] | None = None
        self.key_prev: dict[int, bool] = {}
        self.swallow_next_up = False

        self.progress_visible = False
        self.progress_x = 0
        self.progress_y = 0
        self.progress_pct = 0.0
        self.progress_stage = ""
        self.progress_detail = ""
        self.progress_action = ""
        self.progress_foot = ""
        self.progress_state = "running"
        self.progress_phase = 0.0
        self.progress_alpha = 255
        self.progress_dir = 0
        self.progress_hold_until = 0.0
        self.progress_img: Image.Image | None = None
        self.progress_dirty = False
        self.progress_last_render = 0.0
        self.progress_center: tuple[int, int] | None = None
        self.pending_toast: tuple[str, str, str] | None = None

        self.toast_visible = False
        self.toast_x = 0
        self.toast_y = 0
        self.toast_alpha = 255
        self.toast_fade_in = False
        self.toast_hover = False
        self.toast_until = 0.0
        self.toast_kind = "ok"
        self.toast_normal: Image.Image | None = None
        self.toast_hover_img: Image.Image | None = None
        self.toast_title = ""
        self.toast_sub = ""

        self.job_busy = False
        self.job_action = ""
        self.job_files: list[Path] = []
        self.job_output_dir = self.output_dir
        self.first_run_pending = False
        self.first_run_at = time.time() + 1.4
        self.hotkey_notice = False
        self.wheel_enabled = bool(self.config.get("wheel_enabled", True))
        self.wheel_gesture_active = False
        self.wheel_anchor = (0, 0)
        self.demo_until = 0.0

    # ------------------------------------------------------------- config

    def _load_config(self) -> dict:
        defaults = {
            "stage_visible": False,
            "wheel_enabled": True,
            "stage_x": None,
            "stage_y": None,
            "output_dir": str(engine.default_output_dir()),
            "first_run": True,
        }
        try:
            data = json.loads(CONFIG_PATH.read_text("utf-8-sig"))
            if isinstance(data, dict):
                defaults.update(data)
        except FileNotFoundError:
            pass
        except Exception:
            log("config read failed:\n" + traceback.format_exc())
        return defaults

    def save_config(self) -> None:
        self.config["stage_visible"] = bool(self.stage_visible)
        self.config["tray_first_mode"] = True
        self.config["wheel_enabled"] = bool(self.wheel_enabled)
        self.config["stage_x"] = int(self.stage_x)
        self.config["stage_y"] = int(self.stage_y)
        self.config["output_dir"] = str(self.output_dir)
        try:
            tmp = CONFIG_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.config, indent=2, ensure_ascii=False), "utf-8")
            tmp.replace(CONFIG_PATH)
        except OSError:
            log("config save failed:\n" + traceback.format_exc())

    # -------------------------------------------------------------- startup

    def setup(self) -> bool:
        self.mutex = create_mutex(None, False, SINGLE_MUTEX)
        if not self.mutex:
            log(f"CreateMutex failed: {get_last_error()}")
        elif get_last_error() == ERROR_ALREADY_EXISTS:
            existing = find_window(CLASS_NAME, HOST_TITLE)
            for _ in range(20):
                if existing:
                    break
                time.sleep(0.1)
                existing = find_window(CLASS_NAME, HOST_TITLE)
            if existing:
                post_message(existing, WM_APP_SHOW, 0, 0)
                close_handle(self.mutex)
                self.mutex = 0
                return False

        try:
            result = co_initialize(None, 2)
            self.com_initialized = result in (0, 1)
        except Exception:
            self.com_initialized = False

        self._load_icon()
        if not self._register_class():
            return False
        self.host = create_window(0, CLASS_NAME, HOST_TITLE, WS_POPUP,
                                  0, 0, 0, 0, None, None, self.hinst, None)
        if not self.host:
            log(f"host window failed: {get_last_error()}")
            return False

        self._register_hotkey()
        self._add_tray()
        self._install_mouse_hook()
        self._create_ui_windows()
        self._place_stage()
        self.stage_cache.clear()
        if self.stage_visible:
            self._refresh_stage()
        else:
            show_window(self.stage, SW_HIDE)

        threading.Thread(target=render.warm_up, daemon=True,
                         name="lustre-warm").start()
        set_timer(self.host, TIMER_UI, 30, None)
        log(f"Lustre ready; shortcut {self.hotkey_label}")
        return True

    def _load_icon(self) -> None:
        try:
            icon = load_image(None, str(ICON_PATH), IMAGE_ICON, 0, 0,
                              LR_LOADFROMFILE | LR_DEFAULTSIZE)
            if icon:
                self.icon = icon
                self.icon_owned = True
                return
        except Exception:
            pass
        self.icon = load_icon(None, ctypes.c_void_p(IDI_APPLICATION))
        self.icon_owned = False

    def _register_class(self) -> bool:
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = 0x0008  # CS_DBLCLKS
        wc.lpfnWndProc = self.wndproc_cb
        wc.hInstance = self.hinst
        wc.hIcon = self.icon
        wc.hCursor = self.cursor_arrow
        wc.lpszClassName = CLASS_NAME
        wc.hIconSm = self.icon
        atom = register_class(ctypes.byref(wc))
        if not atom and get_last_error() != 1410:
            log(f"RegisterClassEx failed: {get_last_error()}")
            return False
        return True

    def _register_hotkey(self) -> None:
        # Lustre is invoked only by the Ctrl+Shift + mouse-wheel gesture.
        self.hotkey_ok = True
        self.hotkey_label = "Ctrl+Shift + Scroll"
        log("Lustre ready for Ctrl+Shift + mouse-wheel")

    def _add_tray(self) -> None:
        if not self.host or not self.icon:
            return
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.host
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_APP_TRAY
        nid.hIcon = self.icon
        nid.szTip = f"Lustre · {self.hotkey_label}"
        if shell_notify_icon(NIM_ADD, ctypes.byref(nid)):
            self.nid = nid
        else:
            log(f"Shell_NotifyIcon add failed: {get_last_error()}")

    def _remove_tray(self) -> None:
        if self.nid is not None:
            shell_notify_icon(NIM_DELETE, ctypes.byref(self.nid))
            self.nid = None

    def _install_mouse_hook(self) -> None:
        try:
            self.mouse_hook_proc = HOOKPROC(self._mouse_proc)
            self.mouse_hook = set_hook(WH_MOUSE_LL, self.mouse_hook_proc,
                                       self.hinst, 0)
            if not self.mouse_hook:
                log(f"mouse hook failed: {get_last_error()}")
        except Exception:
            log("mouse hook install failed:\n" + traceback.format_exc())

    def _create_ui_windows(self) -> None:
        base_ex = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE
        self.stage = create_window(base_ex | WS_EX_ACCEPTFILES, CLASS_NAME,
                                   "LustreStage", WS_POPUP, 0, 0,
                                   STAGE_W, STAGE_H, None, None, self.hinst, None)
        self.panel = create_window(base_ex | WS_EX_ACCEPTFILES, CLASS_NAME,
                                   "LustrePanel", WS_POPUP, 0, 0,
                                   PANEL_W, PANEL_H, None, None,
                                   self.hinst, None)
        self.progress = create_window(base_ex | WS_EX_TRANSPARENT, CLASS_NAME,
                                      "LustreProgress", WS_POPUP, 0, 0,
                                      PROGRESS_W, PROGRESS_H, None, None,
                                      self.hinst, None)
        self.toast = create_window(base_ex, CLASS_NAME, "LustreToast", WS_POPUP,
                                   0, 0, TOAST_W, TOAST_H, None, None,
                                   self.hinst, None)
        for hwnd in (self.stage, self.panel):
            if hwnd:
                drag_accept_files(hwnd, True)

    def _place_stage(self) -> None:
        work = primary_work()
        if self.config.get("stage_x") is None or self.config.get("stage_y") is None:
            x = work.left + (work.right - work.left - STAGE_W) // 2
            y = work.bottom - STAGE_H - 24
        else:
            x, y = self.stage_x, self.stage_y
        work = monitor_work_at(x + STAGE_W // 2, y + STAGE_H // 2)
        self.stage_x, self.stage_y = clamp_rect(x, y, STAGE_W, STAGE_H, work)

    # ------------------------------------------------------------ messages

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_PAINT:
                return 0
            if msg == WM_SETCURSOR:
                return self._on_set_cursor(hwnd)
            if msg == WM_TIMER:
                if wparam == TIMER_UI:
                    self._on_timer()
                return 0
            if msg == WM_HOTKEY:
                self._on_hotkey(int(wparam))
                return 0
            if msg == WM_APP_TRAY:
                self._on_tray(int(lparam))
                return 0
            if msg == WM_APP_JOB:
                self._handle_events()
                return 0
            if msg == WM_APP_CLICK_TRIGGER:
                self._toggle_panel()
                return 0
            if msg == WM_APP_OUTSIDE_CLICK:
                self._outside_click()
                return 0
            if msg == WM_APP_WHEEL_START:
                self._begin_wheel_gesture(int(wparam))
                return 0
            if msg == WM_APP_WHEEL:
                self._panel_wheel(int(wparam))
                return 0
            if msg == WM_APP_SETTINGS:
                self._reload_settings()
                return 0
            if msg == WM_APP_SHOW:
                self._show_from_second_instance()
                return 0
            if msg == WM_DROPFILES:
                self._on_drop(hwnd, wparam)
                return 0
            if msg == WM_LBUTTONDOWN:
                self._on_lbutton_down(hwnd)
                return 0
            if msg == WM_LBUTTONUP:
                self._on_lbutton_up(hwnd)
                return 0
            if msg == WM_RBUTTONUP:
                self._on_rbutton_up(hwnd)
                return 0
            if msg == WM_MOUSEMOVE:
                self._on_mouse_move(hwnd)
                return 0
            if msg == WM_MOUSELEAVE:
                self._on_mouse_leave(hwnd)
                return 0
            if msg == WM_MOUSEWHEEL:
                delta = (int(wparam) >> 16) & 0xFFFF
                if delta & 0x8000:
                    delta -= 0x10000
                self._panel_wheel(1 if delta > 0 else -1)
                return 0
            if msg == WM_CLOSE:
                if hwnd == self.host:
                    self._quit()
                else:
                    show_window(hwnd, SW_HIDE)
                return 0
            if msg == WM_DESTROY:
                if hwnd == self.host:
                    self._quit()
                return 0
            if self.taskbar_msg and msg == self.taskbar_msg:
                self._remove_tray()
                self._add_tray()
                return 0
        except Exception:
            log("window message failed:\n" + traceback.format_exc())
        return def_window_proc(hwnd, msg, wparam, lparam)

    def _on_set_cursor(self, hwnd: int) -> int:
        if hwnd == self.panel and self.panel_open and (
                self.panel_hover >= 0 or self.panel_center):
            set_cursor(self.cursor_hand)
        elif hwnd in (self.stage, self.toast):
            set_cursor(self.cursor_hand)
        else:
            set_cursor(self.cursor_arrow)
        return 1

    def _on_hotkey(self, hotkey_id: int) -> None:
        if hotkey_id == HOTKEY_MAIN:
            self._toggle_panel()
        elif hotkey_id == HOTKEY_ESC:
            self._close_panel()

    def _mouse_proc(self, ncode, wparam, lparam):
        try:
            if ncode == HC_ACTION:
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                message = int(wparam)
                if message == WM_LBUTTONDOWN:
                    ctrl = bool(get_async_key(VK_CONTROL) & 0x8000)
                    alt = bool(get_async_key(VK_MENU) & 0x8000)
                    if ctrl and alt:
                        self.swallow_next_up = True
                        post_message(self.host, WM_APP_CLICK_TRIGGER, 0, 0)
                        return 1
                    if self.panel_open:
                        inside = (self.panel_x - 6 <= info.pt.x
                                  <= self.panel_x + PANEL_W + 6
                                  and self.panel_y - 6 <= info.pt.y
                                  <= self.panel_y + PANEL_H + 6)
                        if not inside:
                            post_message(self.host, WM_APP_OUTSIDE_CLICK, 0, 0)
                elif message == WM_LBUTTONUP:
                    if self.swallow_next_up:
                        self.swallow_next_up = False
                        return 1
                elif message == WM_MOUSEWHEEL:
                    delta = (int(info.mouseData) >> 16) & 0xFFFF
                    if delta & 0x8000:
                        delta -= 0x10000
                    direction = 1 if delta > 0 else -1
                    ctrl = bool(get_async_key(VK_CONTROL) & 0x8000)
                    shift = bool(get_async_key(VK_SHIFT) & 0x8000)
                    if self.wheel_gesture_active:
                        post_message(self.host, WM_APP_WHEEL, direction, 0)
                        return 1
                    if self.wheel_enabled and ctrl and shift:
                        self.wheel_gesture_active = True
                        self.wheel_anchor = (int(info.pt.x), int(info.pt.y))
                        post_message(self.host, WM_APP_WHEEL_START, direction, 0)
                        return 1
                    if self.panel_open:
                        post_message(self.host, WM_APP_WHEEL, direction, 0)
                        return 1
        except Exception:
            log("mouse hook failed:\n" + traceback.format_exc())
        return call_next_hook(self.mouse_hook, ncode, wparam, lparam)

    def _on_timer(self) -> None:
        try:
            now = time.time()
            self._handle_events()
            if self.demo_until and now >= self.demo_until:
                self._quit()
                return
            if self.wheel_gesture_active:
                ctrl = bool(get_async_key(VK_CONTROL) & 0x8000)
                shift = bool(get_async_key(VK_SHIFT) & 0x8000)
                if not (ctrl and shift) and self.panel_open:
                    self.wheel_gesture_active = False
                    self._select_panel()
            if self.panel_open:
                if self.panel_dir > 0:
                    self.panel_alpha = min(255, self.panel_alpha + 46)
                    if self.panel_alpha >= 255:
                        self.panel_dir = 0
                    self._repaint_panel()
                self._tick_panel_focus()
                if not self.panel_wheel_mode:
                    self._poll_panel_hover()
                    self._poll_panel_keys()
            elif self.panel_dir < 0:
                self._tick_panel_close()
            if (not self.panel_open and self.panel_dir >= 0
                    and self.first_run_pending and now >= self.first_run_at):
                self._first_run_toast()

            if self.toast_visible:
                if self.toast_fade_in:
                    self.toast_alpha = min(255, self.toast_alpha + 80)
                    if self.toast_alpha >= 255:
                        self.toast_fade_in = False
                    img = self.toast_hover_img if self.toast_hover else self.toast_normal
                    if img is not None:
                        show_layered(self.toast, img, self.toast_x, self.toast_y,
                                     self.toast_alpha)
                if not self.toast_hover and now >= self.toast_until:
                    self._hide_toast()

            if self.progress_visible:
                self._tick_progress(now)
        except Exception:
            log("timer failed:\n" + traceback.format_exc())

    def _handle_events(self) -> None:
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                return
            try:
                kind = event[0]
                if kind == "progress":
                    self._set_progress(event[1], event[2], event[3])
                elif kind == "done":
                    self._job_done(event[1])
                elif kind == "error":
                    self._job_error(event[1], event[2])
            except Exception:
                log("job event failed:\n" + traceback.format_exc())

    def _poll_panel_hover(self) -> None:
        x, y = cursor_pos()
        center, hover = self._panel_hit(x, y)
        if center == self.panel_center and hover == self.panel_hover:
            return
        self.panel_center = center
        self.panel_hover = hover
        self.panel_focus = 0.0 if hover >= 0 else 1.0
        self._refresh_panel(self.panel_focus)

    def _poll_panel_keys(self) -> None:
        keys = (VK_ESCAPE, VK_TAB, VK_LEFT, VK_RIGHT, VK_UP, VK_DOWN, VK_RETURN)
        for key in keys:
            down = bool(get_async_key(key) & 0x8000)
            was_down = self.key_prev.get(key, False)
            self.key_prev[key] = down
            if not down or was_down:
                continue
            if key == VK_ESCAPE:
                self._close_panel()
                return
            if key == VK_TAB:
                shift = bool(get_async_key(VK_SHIFT) & 0x8000)
                self._panel_wheel(-1 if shift else 1)
            elif key == VK_RIGHT:
                self._panel_wheel(1)
            elif key == VK_LEFT:
                self._panel_wheel(-1)
            elif key == VK_DOWN:
                self._panel_wheel(render.GRID_COLS)
            elif key == VK_UP:
                self._panel_wheel(-render.GRID_COLS)
            elif key == VK_RETURN:
                self._select_panel()
                return

    def _outside_click(self) -> None:
        if not self.panel_open:
            return
        if time.time() - self.panel_open_at < 0.12:
            return
        self._close_panel()

    def _show_from_second_instance(self) -> None:
        self._launch_settings()

    # --------------------------------------------------------------- panel

    def _toggle_panel(self) -> None:
        if self.panel_open:
            self._close_panel()
        else:
            self._open_panel()

    def _open_panel(self, x: int | None = None, y: int | None = None,
                    use_clipboard: bool = True, wheel_mode: bool = False) -> None:
        if not self.panel:
            return
        if self.panel_open:
            self._close_panel(animate=False)
        if not self.staged and use_clipboard:
            clip = read_clipboard_files()
            if clip:
                self._set_staged(clip, quiet=True)
        if x is None or y is None:
            x, y = cursor_pos()
        work = monitor_work_at(x, y)
        self.panel_x, self.panel_y = clamp_rect(
            int(x) - PANEL_W // 2, int(y) - PANEL_H // 2,
            PANEL_W, PANEL_H, work)
        self.panel_center_at = (self.panel_x + PANEL_W // 2,
                                self.panel_y + PANEL_H // 2)
        self.panel_hover = 0 if wheel_mode else -1
        self.panel_center = False
        self.panel_wheel_mode = bool(wheel_mode)
        self.panel_focus = 1.0
        self.panel_alpha = 0
        self.panel_dir = 1
        self.panel_open_at = time.time()
        self.panel_open = True
        self.key_prev.clear()
        self.panel_img = render.render_panel(count=len(self.staged))
        show_layered(self.panel, self.panel_img, self.panel_x,
                     self.panel_y, 0)
        try:
            self.esc_registered = bool(
                register_hotkey(self.host, HOTKEY_ESC, 0, VK_ESCAPE))
        except Exception:
            self.esc_registered = False
        log(f"panel opened with {len(self.staged)} file(s)")

    def _close_panel(self, animate: bool = True) -> None:
        if self.esc_registered:
            try:
                unregister_hotkey(self.host, HOTKEY_ESC)
            except Exception:
                pass
            self.esc_registered = False
        if self.panel_open:
            log("panel closed")
        self.panel_open = False
        self.panel_hover = -1
        self.panel_center = False
        self.panel_wheel_mode = False
        self.key_prev.clear()
        if animate and self.panel and self.panel_img is not None:
            self.panel_dir = -1
        else:
            self.panel_dir = 0
            self.panel_img = None
            if self.panel:
                show_window(self.panel, SW_HIDE)

    def _tick_panel_close(self) -> None:
        self.panel_alpha = max(0, self.panel_alpha - 64)
        if self.panel_alpha <= 0:
            self.panel_dir = 0
            self.panel_img = None
            if self.panel:
                show_window(self.panel, SW_HIDE)
        else:
            self._repaint_panel()

    def _repaint_panel(self) -> None:
        if self.panel and self.panel_img is not None:
            show_layered(self.panel, self.panel_img, self.panel_x,
                         self.panel_y, self.panel_alpha)

    def _tick_panel_focus(self) -> None:
        """Ease the focused card in, so the highlight blooms instead of popping."""
        if self.panel_focus >= 1.0:
            return
        self.panel_focus = min(1.0, self.panel_focus + 0.38)
        self._refresh_panel(self.panel_focus)

    def _refresh_panel(self, focus: float | None = None) -> None:
        if not (self.panel_open or self.panel_dir < 0) or not self.panel:
            return
        self.panel_img = render.render_panel(
            count=len(self.staged), hover=self.panel_hover,
            focus=self.panel_focus if focus is None else focus)
        self._repaint_panel()

    def _panel_hit(self, x: int, y: int) -> tuple[bool, int]:
        inside = (self.panel_x <= x < self.panel_x + PANEL_W
                  and self.panel_y <= y < self.panel_y + PANEL_H)
        if not inside:
            return False, -1
        hit = render.panel_hit(x - self.panel_x, y - self.panel_y,
                              PANEL_W, PANEL_H)
        if hit == "close":
            return True, -1
        if isinstance(hit, int) and hit >= 0:
            center = self.panel_hover if self.panel_hover >= 0 else 0
            return False, (center + hit - 2) % len(render.OPTIONS)
        return False, -1

    def _begin_wheel_gesture(self, direction: int) -> None:
        files = read_explorer_selected_files()
        if not self.wheel_gesture_active or self.job_busy or not files:
            self.wheel_gesture_active = False
            if not files and not self.job_busy:
                self._show_toast("Select image files first",
                    "Select images in File Explorer, then Ctrl + Shift + scroll.",
                    "error")
            return
        if not self._set_staged(files, quiet=True):
            self.wheel_gesture_active = False
            return
        self._open_panel(*self.wheel_anchor, use_clipboard=False, wheel_mode=True)
        self._panel_wheel(direction)

    def _reload_settings(self) -> None:
        self.config = self._load_config()
        self.wheel_enabled = bool(self.config.get("wheel_enabled", True))
        folder = Path(str(self.config.get("output_dir") or engine.default_output_dir()))
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self.output_dir = folder
        except OSError:
            log("settings output folder unavailable")

    def _panel_wheel(self, direction: int) -> None:
        if not self.panel_open:
            return
        n = len(render.OPTIONS)
        if self.panel_hover < 0:
            self.panel_hover = 0
        else:
            self.panel_hover = (self.panel_hover - (1 if direction > 0 else -1)) % n
        self.panel_focus = 0.0
        self._refresh_panel(0.0)

    def _select_panel(self) -> None:
        if not self.panel_open:
            return
        if self.panel_center:
            self._close_panel()
            return
        if self.panel_hover < 0:
            return
        action = render.OPTIONS[self.panel_hover][0]
        if self.job_busy:
            self._close_panel()
            self._show_toast("One moment",
                             "Lustre is still finishing the last job.")
            return
        files = list(self.staged)
        if not files:
            cx = self.panel_x + PANEL_W // 2
            cy = self.panel_y + PANEL_H // 2
            self._close_panel(animate=False)
            files = pick_files(self.host)
            if not files:
                return
            if not self._set_staged(files):
                return
            self._open_panel(cx, cy, use_clipboard=False)
            return
        self._flash_panel_choice()
        self._close_panel()
        self._start_job(action, files)

    def _flash_panel_choice(self) -> None:
        """One lit frame of the chosen card, still visible through the fade."""
        if not self.panel or self.panel_hover < 0:
            return
        self.panel_img = render.render_panel(
            count=len(self.staged), hover=self.panel_hover, pressed=True)
        self._repaint_panel()

    # --------------------------------------------------------------- stage

    def _set_staged(self, files: list[Path], quiet: bool = False) -> bool:
        valid: list[Path] = []
        seen: set[str] = set()
        for raw in files:
            try:
                path = Path(raw)
                key = str(path.resolve()).lower()
            except OSError:
                continue
            if not path.is_file() or not is_image(path):
                continue
            if key in seen:
                continue
            seen.add(key)
            valid.append(path)
        if not valid:
            if not quiet:
                self._show_toast(
                    "No images here",
                    "Lustre works with PNG, JPG, WEBP, TIFF, BMP, ICO and HEIC.",
                    "error")
            return False
        self.staged = valid
        self.stage_cache.clear()
        self._refresh_stage()
        if self.panel_open:
            self._refresh_panel()
        return True

    def _refresh_stage(self) -> None:
        if not self.stage or not self.stage_visible:
            return
        n = len(self.staged)
        if self.stage_hover:
            sub = "Open menu"
        elif n:
            sub = f"{n} image{'s' if n != 1 else ''} ready"
        else:
            sub = "Drop files"
        sub = clip_text(sub, 24)
        key = (self.stage_hover, sub)
        img = self.stage_cache.get(key)
        if img is None:
            img = render.render_stage(STAGE_W, STAGE_H, self.stage_hover, sub)
            if len(self.stage_cache) > 16:
                self.stage_cache.clear()
            self.stage_cache[key] = img
        show_layered(self.stage, img, self.stage_x, self.stage_y)

    def _show_stage(self, visible: bool) -> None:
        self.stage_visible = bool(visible)
        self.config["stage_visible"] = self.stage_visible
        self.save_config()
        if self.stage_visible:
            self._refresh_stage()
        else:
            show_window(self.stage, SW_HIDE)

    def _on_drop(self, hwnd: int, hdrop: int) -> None:
        paths: list[Path] = []
        try:
            count = drag_query_file(hdrop, 0xFFFFFFFF, None, 0)
            for i in range(count):
                buf = ctypes.create_unicode_buffer(32768)
                drag_query_file(hdrop, i, buf, 32768)
                if buf.value:
                    paths.append(Path(buf.value))
        except Exception:
            log("drop failed:\n" + traceback.format_exc())
        finally:
            try:
                drag_finish(hdrop)
            except Exception:
                pass
        if not paths:
            return
        if not self._set_staged(paths):
            return
        if hwnd == self.panel:
            self._refresh_panel()
        elif hwnd == self.stage:
            self._open_panel(*cursor_pos(), use_clipboard=False)

    # ------------------------------------------------------------ mouse

    def _on_lbutton_down(self, hwnd: int) -> None:
        if hwnd == self.stage:
            x, y = cursor_pos()
            self.stage_drag = {
                "sx": x, "sy": y, "wx": self.stage_x, "wy": self.stage_y,
                "moved": False,
            }
            set_capture(self.stage)

    def _on_lbutton_up(self, hwnd: int) -> None:
        if hwnd == self.stage:
            drag = self.stage_drag
            self.stage_drag = None
            release_capture()
            if drag is not None:
                if drag["moved"]:
                    self.save_config()
                else:
                    self._open_panel(*cursor_pos())
        elif hwnd == self.panel:
            self._poll_panel_hover()
            self._select_panel()
        elif hwnd == self.toast:
            self._toast_click()

    def _on_rbutton_up(self, hwnd: int) -> None:
        if hwnd == self.stage:
            if self.panel_open:
                self._close_panel()
            self._stage_menu()
        elif hwnd == self.panel:
            self._close_panel()
        elif hwnd == self.toast:
            self._hide_toast()

    def _on_mouse_move(self, hwnd: int) -> None:
        if hwnd == self.stage:
            if not self.stage_hover:
                self.stage_hover = True
                self._refresh_stage()
                self._track_leave(self.stage)
            drag = self.stage_drag
            if drag is not None:
                x, y = cursor_pos()
                dx = x - drag["sx"]
                dy = y - drag["sy"]
                if abs(dx) + abs(dy) > 3:
                    drag["moved"] = True
                if drag["moved"]:
                    work = monitor_work_at(x, y)
                    nx, ny = clamp_rect(drag["wx"] + dx, drag["wy"] + dy,
                                        STAGE_W, STAGE_H, work)
                    if (nx, ny) != (self.stage_x, self.stage_y):
                        self.stage_x, self.stage_y = nx, ny
                        self._refresh_stage()
        elif hwnd == self.toast:
            if not self.toast_hover:
                self.toast_hover = True
                self.toast_until = time.time() + 6.5
                if self.toast_hover_img is not None:
                    show_layered(self.toast, self.toast_hover_img,
                                 self.toast_x, self.toast_y, self.toast_alpha)
                self._track_leave(self.toast)

    def _on_mouse_leave(self, hwnd: int) -> None:
        if hwnd == self.stage:
            if self.stage_hover:
                self.stage_hover = False
                self._refresh_stage()
        elif hwnd == self.toast:
            if self.toast_hover:
                self.toast_hover = False
                self.toast_until = time.time() + 4.0
                if self.toast_normal is not None:
                    show_layered(self.toast, self.toast_normal,
                                 self.toast_x, self.toast_y, self.toast_alpha)

    def _track_leave(self, hwnd: int) -> None:
        try:
            tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE,
                                  hwnd, 0)
            track_mouse_event(ctypes.byref(tme))
        except Exception:
            pass

    # ------------------------------------------------------------- menus

    def _popup_menu(self, owner: int, items: list) -> int:
        menu = create_popup_menu()
        if not menu:
            return 0
        try:
            for item in items:
                if item is None:
                    append_menu(menu, MF_SEPARATOR, 0, None)
                else:
                    item_id, label, flags = item
                    append_menu(menu, MF_STRING | flags, item_id, label)
            set_foreground(owner)
            x, y = cursor_pos()
            command = track_popup_menu(
                menu, TPM_RETURNCMD | TPM_RIGHTBUTTON | TPM_NONOTIFY,
                x, y, 0, owner, None)
            post_message(owner, WM_NULL, 0, 0)
            return int(command)
        finally:
            destroy_menu(menu)

    def _tray_menu(self) -> None:
        items = [
            (MENU_SETTINGS, "Settings…", 0),
            (MENU_OPEN, f"Open action wheel\t{self.hotkey_label}", 0),
            (MENU_CHOOSE, "Choose images…", 0),
            None,
            (MENU_STAGE, "Hide stage" if self.stage_visible else "Show stage", 0),
            (MENU_OUTPUT, "Open output folder", 0),
            (MENU_CHANGE_OUTPUT, "Change output folder…", 0),
            None,
            (MENU_AUTOSTART, "Start with Windows",
             MF_CHECKED if self._autostart_enabled() else 0),
            (MENU_HELP, "How it works", 0),
            None,
            (MENU_QUIT, "Quit Lustre", 0),
        ]
        command = self._popup_menu(self.host, items)
        if command:
            self._menu_command(command, from_stage=False)

    def _stage_menu(self) -> None:
        items = [
            (MENU_OPEN, "Open menu", 0),
            (MENU_CHOOSE, "Choose images…", 0),
            (MENU_CLEAR, "Clear files", 0 if self.staged else MF_GRAYED),
            None,
            (MENU_STAGE, "Hide stage" if self.stage_visible else "Show stage", 0),
            (MENU_OUTPUT, "Open output folder", 0),
            (MENU_CHANGE_OUTPUT, "Change output folder…", 0),
            None,
            (MENU_QUIT, "Quit Lustre", 0),
        ]
        command = self._popup_menu(self.stage, items)
        if command:
            self._menu_command(command, from_stage=True)

    def _menu_command(self, command: int, from_stage: bool) -> None:
        if command == MENU_SETTINGS:
            self._launch_settings()
        elif command == MENU_OPEN:
            self._open_panel()
        elif command == MENU_CHOOSE:
            self._choose_files(open_menu=True)
        elif command == MENU_STAGE:
            self._show_stage(not self.stage_visible)
        elif command == MENU_OUTPUT:
            self._open_output()
        elif command == MENU_CHANGE_OUTPUT:
            self._change_output()
        elif command == MENU_AUTOSTART:
            self._toggle_autostart()
        elif command == MENU_HELP:
            self._show_help()
        elif command == MENU_CLEAR:
            self.staged = []
            self.stage_cache.clear()
            self._refresh_stage()
            if self.panel_open:
                self._refresh_panel()
        elif command == MENU_QUIT:
            self._quit()

    def _choose_files(self, open_menu: bool = True) -> None:
        files = pick_files(self.host)
        if not files:
            return
        if self._set_staged(files) and open_menu:
            self._open_panel(*cursor_pos(), use_clipboard=False)

    def _launch_settings(self) -> None:
        script = ROOT / "settings.py"
        try:
            subprocess.Popen([pythonw_path().as_posix(), str(script)], cwd=str(ROOT),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                             close_fds=True)
        except OSError as exc:
            self._show_toast("Couldn’t open settings", str(exc), "error")

    def _change_output(self) -> None:
        folder = pick_folder(self.host)
        if folder is None:
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self._show_toast("Can't use that folder", str(exc), "error")
            return
        self.output_dir = folder
        self.config["output_dir"] = str(folder)
        self.save_config()
        self._show_toast("Output folder changed", friendly_dir(folder))

    def _open_output(self) -> None:
        try:
            os.startfile(str(self.output_dir))
        except OSError as exc:
            self._show_toast("Can't open the folder", str(exc), "error")

    def _show_help(self) -> None:
        self._show_toast(
            "Lustre is in your tray",
            f"Press {self.hotkey_label} anywhere, or drop images on the stage.")

    def _first_run_toast(self) -> None:
        self.first_run_pending = False
        self.config["first_run"] = False
        self.save_config()
        if not self.hotkey_ok:
            self._show_toast(
                "Shortcut unavailable",
                "Ctrl+Alt+Space is taken. Use the tray icon instead.",
                "error")
        elif self.hotkey_notice:
            self._show_toast(
                "Shortcut is ready",
                f"Ctrl+Alt+Space was taken, so use {self.hotkey_label}.")
        else:
            self._show_toast(
                "Lustre is ready",
                f"Press {self.hotkey_label} anywhere, or drop images on the stage.")

    def _autostart_enabled(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                value, _ = winreg.QueryValueEx(key, "Lustre")
                return bool(value)
        except OSError:
            return False

    def _set_autostart(self, enabled: bool) -> None:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, "Lustre", 0, winreg.REG_SZ,
                                  autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, "Lustre")
                except FileNotFoundError:
                    pass

    def _toggle_autostart(self) -> None:
        enabled = self._autostart_enabled()
        try:
            self._set_autostart(not enabled)
        except OSError as exc:
            self._show_toast("Couldn't change autostart", str(exc), "error")
            return
        if enabled:
            self._show_toast("Autostart off",
                             "Open Lustre from the tray or its shortcut.")
        else:
            self._show_toast("Starts with Windows",
                             "Lustre will be ready after you sign in.")

    # ------------------------------------------------------------ tray

    def _on_tray(self, event: int) -> None:
        event &= 0xFFFF
        if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
            self._launch_settings()
        elif event == WM_RBUTTONUP:
            self._tray_menu()

    # ----------------------------------------------------------- progress

    def _progress_position(self) -> tuple[int, int]:
        work = primary_work()
        if self.progress_center is not None:
            cx, cy = self.progress_center
            x, y = cx - PROGRESS_W // 2, cy - PROGRESS_H // 2
        elif self.stage_visible:
            x = self.stage_x + (STAGE_W - PROGRESS_W) // 2
            y = self.stage_y - PROGRESS_H - 12
        else:
            x = work.right - PROGRESS_W - 24
            y = work.bottom - PROGRESS_H - 24
        return clamp_rect(x, y, PROGRESS_W, PROGRESS_H, work)

    def _show_progress(self, action: str = "") -> None:
        if not self.progress:
            return
        self.progress_visible = True
        self.progress_state = "running"
        self.progress_action = render.action_title(action) if action else ""
        self.progress_pct = 0.0
        self.progress_stage = "Preparing"
        self.progress_detail = ""
        self.progress_foot = "0%"
        if len(self.job_files) > 1:
            self.progress_foot += f" · {len(self.job_files)} files"
        self.progress_phase = 0.0
        self.progress_dirty = False
        self.progress_hold_until = 0.0
        self.progress_dir = 1
        self.progress_alpha = 0
        # The card appears where the panel was, so the two read as one surface.
        self.progress_center = self.panel_center_at
        self.progress_x, self.progress_y = self._progress_position()
        self._render_progress()
        self.progress_last_render = time.time()
        show_layered(self.progress, self.progress_img,
                     self.progress_x, self.progress_y, 0)

    def _set_progress(self, pct: float, stage: str, detail: str = "") -> None:
        if not self.progress_visible:
            self._show_progress(self.job_action)
        self.progress_pct = max(0.0, min(100.0, float(pct)))
        self.progress_stage = clip_text(stage, 30)
        self.progress_detail = clip_text(detail, 40)
        if self.progress_state == "running":
            self.progress_foot = f"{self.progress_pct:.0f}%"
            if len(self.job_files) > 1:
                self.progress_foot += f" · {len(self.job_files)} files"
        self.progress_dirty = True

    def _render_progress(self) -> None:
        self.progress_img = render.render_progress(
            pct=self.progress_pct, stage=self.progress_stage,
            detail=self.progress_detail, state=self.progress_state,
            action=self.progress_action, foot=self.progress_foot,
            phase=self.progress_phase)

    def _refresh_progress(self) -> None:
        if not self.progress_visible or not self.progress:
            return
        self._render_progress()
        show_layered(self.progress, self.progress_img,
                     self.progress_x, self.progress_y, self.progress_alpha)
        self.progress_dirty = False
        self.progress_last_render = time.time()

    def _repaint_progress(self) -> None:
        if self.progress and self.progress_img is not None:
            show_layered(self.progress, self.progress_img,
                         self.progress_x, self.progress_y,
                         self.progress_alpha)

    def _tick_progress(self, now: float) -> None:
        """Fade in, animate from real progress, hold the result, fade out."""
        if self.progress_dir > 0:
            self.progress_alpha = min(255, self.progress_alpha + 60)
            if self.progress_alpha >= 255:
                self.progress_dir = 0
            self._repaint_progress()
        elif self.progress_dir < 0:
            self.progress_alpha = max(0, self.progress_alpha - 52)
            if self.progress_alpha <= 0:
                self._hide_progress()
                if self.pending_toast is not None:
                    title, sub, kind = self.pending_toast
                    self.pending_toast = None
                    self._show_toast(title, sub, kind)
                return
            self._repaint_progress()
        elif self.progress_state == "running":
            self.progress_phase += 0.045
            if self.progress_dirty or now - self.progress_last_render >= 0.09:
                self._refresh_progress()
        elif self.progress_dirty:
            self._refresh_progress()
        if (self.progress_hold_until and now >= self.progress_hold_until
                and self.progress_dir >= 0):
            self.progress_hold_until = 0.0
            self.progress_dir = -1

    def _hide_progress(self) -> None:
        if self.progress:
            show_window(self.progress, SW_HIDE)
        self.progress_visible = False
        self.progress_dirty = False
        self.progress_dir = 0
        self.progress_hold_until = 0.0
        self.progress_alpha = 255

    # -------------------------------------------------------------- toast

    def _toast_position(self) -> tuple[int, int]:
        work = primary_work()
        if self.stage_visible:
            x = self.stage_x + (STAGE_W - TOAST_W) // 2
            y = self.stage_y - TOAST_H - 12
        else:
            x = work.right - TOAST_W - 24
            y = work.bottom - TOAST_H - 24
        return clamp_rect(x, y, TOAST_W, TOAST_H, work)

    def _show_toast(self, title: str, sub: str, kind: str = "ok") -> None:
        if not self.toast:
            return
        self.toast_title = clip_text(title, 30)
        self.toast_sub = clip_text(sub, 54)
        self.toast_kind = kind
        self.toast_normal = render.render_toast(
            TOAST_W, TOAST_H, self.toast_title, self.toast_sub, kind, False)
        self.toast_hover_img = render.render_toast(
            TOAST_W, TOAST_H, self.toast_title, self.toast_sub, kind, True)
        self.toast_x, self.toast_y = self._toast_position()
        self.toast_alpha = 0
        self.toast_fade_in = True
        self.toast_hover = False
        self.toast_until = time.time() + 6.5
        self.toast_visible = True
        show_layered(self.toast, self.toast_normal,
                     self.toast_x, self.toast_y, 0)

    def _hide_toast(self) -> None:
        if self.toast:
            show_window(self.toast, SW_HIDE)
        self.toast_visible = False
        self.toast_hover = False
        self.toast_fade_in = False

    def _toast_click(self) -> None:
        kind = self.toast_kind
        self._hide_toast()
        if kind == "error":
            target = LOG_PATH if LOG_PATH.exists() else LOG_DIR
        else:
            target = self.output_dir
        try:
            os.startfile(str(target))
        except OSError as exc:
            self._show_toast("Can't open that", str(exc), "error")

    # ---------------------------------------------------------------- jobs

    def _start_job(self, action: str, files: list[Path]) -> None:
        if self.job_busy:
            return
        if action not in engine.ACTIONS:
            self._show_toast("Unknown action", action, "error")
            return
        files = [Path(p) for p in files if Path(p).is_file()]
        if not files:
            self._show_toast("No images here", "Choose at least one image.")
            return
        self.job_busy = True
        self.job_action = action
        self.job_files = list(files)
        output_mode = str(self.config.get("output_mode", "source"))
        self.job_output_dir = (Path(files[0]).parent if output_mode == "source"
                               else Path(self.output_dir))
        self.pending_toast = None
        self._hide_toast()
        self._show_progress(action)
        log(f"job start: {action} on {len(files)} file(s)")
        threading.Thread(
            target=self._job_worker,
            args=(action, list(files), self.job_output_dir,
                  output_mode == "source"),
            daemon=True, name="lustre-job",
        ).start()

    def _job_worker(self, action: str, files: list[Path],
                    output_dir: Path, preserve_source_dirs: bool = False) -> None:
        try:
            def emit(pct, stage, detail=""):
                self.events.put(("progress", float(pct), str(stage), str(detail)))
                post_message(self.host, WM_APP_JOB, 0, 0)

            results = engine.process(files, action, output_dir, emit,
                                     preserve_source_dirs=preserve_source_dirs)
            self.events.put(("done", results))
        except Exception as exc:
            self.events.put(("error", str(exc), traceback.format_exc()))
        finally:
            post_message(self.host, WM_APP_JOB, 0, 0)

    def _job_done(self, results: list[Path]) -> None:
        self.job_busy = False
        results = list(results or [])
        self.progress_state = "done"
        self.progress_pct = 100.0
        self.progress_stage = (f"Saved to {friendly_dir(self.job_output_dir)}"
                               if results else "Nothing to save")
        self.progress_detail = (f"{len(results)} file"
                                f"{'s' if len(results) != 1 else ''}"
                                if results else "")
        self.progress_foot = (f"{friendly_dir(self.job_output_dir)} · click to open"
                              if results else "Check the source images")
        self.progress_dirty = True
        if self.progress_visible:
            self._refresh_progress()
            self.progress_hold_until = time.time() + 1.2

        titles = {
            "cutout": "Background removed",
            "png": "PNG ready",
            "jpg": "JPG ready",
            "webp": "WEBP ready",
            "pdf": "PDF ready",
            "ico": "ICO ready",
            "bmp": "BMP ready",
            "tiff": "TIFF ready",
        }
        if results:
            title = (f"{len(results)} files ready" if len(results) > 1
                     else titles.get(self.job_action, "Done"))
            sub = f"Saved to {friendly_dir(self.job_output_dir)} · click to open"
            kind = "ok"
        else:
            title = "Nothing to save"
            sub = "Check the source images and try again."
            kind = "error"

        if self.progress_visible:
            self.pending_toast = (title, sub, kind)
        else:
            self.pending_toast = None
            self._show_toast(title, sub, kind)

        completed = {os.path.normcase(str(path.resolve())) for path in self.job_files}
        remaining = []
        for path in self.staged:
            try:
                key = os.path.normcase(str(path.resolve()))
            except OSError:
                key = os.path.normcase(str(path))
            if key not in completed:
                remaining.append(path)
        self.job_files = []
        self.staged = remaining
        self.stage_cache.clear()
        self._refresh_stage()
        log(f"job done: {self.job_action}, {len(results)} file(s)")

    def _job_error(self, message: str, details: str) -> None:
        self.job_busy = False
        self.job_files = []
        log("job failed:\n" + (details or message))
        short = clip_text(message or "Something went wrong.", 60)
        if self.progress_visible:
            self.progress_state = "error"
            self.progress_stage = short
            self.progress_detail = ""
            self.progress_foot = "Details in lustre.log"
            self.progress_dirty = True
            self._refresh_progress()
            self.progress_hold_until = time.time() + 2.4
            self.pending_toast = ("Couldn't finish", short, "error")
        else:
            self.pending_toast = None
            self._show_toast("Couldn't finish", short, "error")

    # ------------------------------------------------------------ shutdown

    def _quit(self) -> None:
        if self.cleaned:
            return
        self.cleaned = True
        log("Lustre stopping")
        try:
            self.save_config()
        except Exception:
            pass
        try:
            self._remove_tray()
        except Exception:
            pass
        try:
            if self.hotkey_ok:
                unregister_hotkey(self.host, HOTKEY_MAIN)
            if self.esc_registered:
                unregister_hotkey(self.host, HOTKEY_ESC)
                self.esc_registered = False
        except Exception:
            pass
        try:
            if self.mouse_hook:
                unhook(self.mouse_hook)
                self.mouse_hook = 0
        except Exception:
            pass
        try:
            if self.host:
                kill_timer(self.host, TIMER_UI)
        except Exception:
            pass
        for hwnd in (self.panel, self.progress, self.toast, self.stage):
            try:
                if hwnd:
                    destroy_window(hwnd)
            except Exception:
                pass
        try:
            if self.host:
                destroy_window(self.host)
        except Exception:
            pass
        try:
            if self.icon_owned and self.icon:
                destroy_icon(self.icon)
        except Exception:
            pass
        try:
            if self.mutex:
                close_handle(self.mutex)
                self.mutex = 0
        except Exception:
            pass
        try:
            if self.com_initialized:
                co_uninitialize()
                self.com_initialized = False
        except Exception:
            pass
        post_quit(0)

    def run(self) -> None:
        self._run_demo()
        msg = MSG()
        while True:
            result = get_message(ctypes.byref(msg), None, 0, 0)
            if result <= 0:
                break
            translate_message(ctypes.byref(msg))
            dispatch_message(ctypes.byref(msg))
        self._quit()

    def _run_demo(self) -> None:
        if self.demo == "menu":
            work = primary_work()
            cx = (work.left + work.right) // 2
            cy = (work.top + work.bottom) // 2
            self._open_panel(cx, cy, use_clipboard=False)
            set_cursor_pos(cx + 40, cy - PANEL_H // 2 + 140)
        elif self.demo == "progress":
            self._show_progress("cutout")
            self._set_progress(62, "Removing background", "portrait.jpg")
            self._refresh_progress()
        elif self.demo == "toast":
            self._show_toast("3 files ready",
                             "Saved to Pictures\\Lustre · click to open")
        if self.demo_job is not None:
            action, path = self.demo_job
            if self._set_staged([path]):
                self._start_job(action, [path])


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    demo: str | None = None
    demo_job: tuple[str, Path] | None = None
    demo_seconds = 0.0
    test_action: str | None = None
    test_paths: list[Path] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--demo-menu", "--demo-progress", "--demo-toast"):
            demo = arg[len("--demo-"):]
        elif arg == "--demo-job" and i + 2 < len(args):
            demo_job = (args[i + 1], Path(args[i + 2]))
            i += 2
        elif arg == "--demo-seconds" and i + 1 < len(args):
            try:
                demo_seconds = max(0.0, float(args[i + 1]))
            except ValueError:
                pass
            i += 1
        elif arg == "--test-engine" and i + 1 < len(args):
            test_action = args[i + 1]
            test_paths = [Path(p) for p in args[i + 2:]]
            break
        elif arg in ("-h", "--help"):
            print("Lustre — glossy local image tools\n"
                  "  python lustre.py                 run in the tray\n"
                  "  python lustre.py --demo-menu     preview the selection panel\n"
                  "  python lustre.py --demo-progress preview the progress ring\n"
                  "  python lustre.py --demo-toast    preview a toast\n"
                  "  python lustre.py --demo-job ACTION IMAGE\n"
                  "  python lustre.py --test-engine ACTION IMAGE...")
            return 0
        i += 1

    if test_action is not None:
        if not test_paths:
            print("Choose at least one image.")
            return 2
        outdir = engine.default_output_dir()

        def emit(pct, stage, detail=""):
            print(f"{pct:3.0f}%  {stage}  {detail}".rstrip(), flush=True)

        try:
            results = engine.process(test_paths, test_action, outdir, emit)
        except Exception:
            traceback.print_exc()
            return 1
        for path in results:
            print(path)
        return 0

    dpi_aware()
    app = LustreApp(demo=demo, demo_job=demo_job)
    if demo_seconds:
        app.demo_until = time.time() + demo_seconds
    if not app.setup():
        return 0
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

