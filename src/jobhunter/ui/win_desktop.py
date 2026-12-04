"""Ventana activa, atajos de teclado y foco en Windows (`ctypes`, sin dependencias)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from pathlib import PureWindowsPath

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
SW_RESTORE = 9
ASFW_ANY = -1
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


class MOUSEINPUT(ctypes.Structure):  # solo para que la unión tenga el tamaño que espera Windows
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p)]  # fmt: skip


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_void_p)]  # fmt: skip


class _UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]


class WindowsDesktop:
    def __init__(self) -> None:
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u, k = self.user32, self.kernel32
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.IsIconic.argtypes = [wintypes.HWND]
        u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.argtypes = [wintypes.HANDLE]

    def foreground(self) -> tuple[int, str, str]:
        hwnd = self.user32.GetForegroundWindow()
        if not hwnd:
            return 0, "", ""
        title = ctypes.create_unicode_buffer(512)
        self.user32.GetWindowTextW(hwnd, title, len(title))
        pid = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(hwnd), title.value, self._exe(pid.value)

    def _exe(self, pid: int) -> str:
        handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            path = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(path))
            if not self.kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                return ""
            return PureWindowsPath(path.value).name.lower()
        finally:
            self.kernel32.CloseHandle(handle)

    def send_ctrl(self, key: str) -> None:
        vk = ord(key.upper())
        strokes = [(VK_CONTROL, 0), (vk, 0), (vk, KEYEVENTF_KEYUP), (VK_CONTROL, KEYEVENTF_KEYUP)]
        events = (INPUT * len(strokes))()
        for event, (code, flags) in zip(events, strokes, strict=True):
            event.type = INPUT_KEYBOARD
            event.ki = KEYBDINPUT(code, 0, flags, 0, None)
        self.user32.SendInput(len(events), events, ctypes.sizeof(INPUT))

    def focus(self, hwnd: int) -> None:
        if self.user32.IsIconic(hwnd):
            self.user32.ShowWindow(hwnd, SW_RESTORE)
        if self.user32.SetForegroundWindow(hwnd):
            return
        # Windows se resiste a cambiar el foco: unirse un momento a la cola de la ventana activa.
        front = self.user32.GetWindowThreadProcessId(self.user32.GetForegroundWindow(), None)
        mine = self.kernel32.GetCurrentThreadId()
        self.user32.AttachThreadInput(mine, front, True)
        try:
            self.user32.SetForegroundWindow(hwnd)
        finally:
            self.user32.AttachThreadInput(mine, front, False)

    def allow_foreground(self) -> None:
        self.user32.AllowSetForegroundWindow(ASFW_ANY)
