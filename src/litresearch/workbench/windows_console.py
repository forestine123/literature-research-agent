"""让 Windows 工作台随启动它的 PowerShell 退出，浏览器和日志窗口独立。"""

import ctypes
import msvcrt
import sys
from contextlib import contextmanager
from ctypes import wintypes
from threading import Event, Thread

SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 258
CLOSE_EVENTS = {2, 5, 6}  # 关闭控制台、注销、系统关机


@contextmanager
def console_owner(server, pid: int):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handler_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.SetConsoleCtrlHandler.argtypes = (handler_type, wintypes.BOOL)

    # 只观察这次启动的进程句柄，不根据端口或进程名终止其他实例。
    owner = kernel.OpenProcess(SYNCHRONIZE, False, pid)
    if not owner:
        raise ctypes.WinError(ctypes.get_last_error())
    stopped = Event()

    @handler_type
    def close(event):
        if event not in CLOSE_EVENTS:
            return False  # Ctrl+C 沿用 Uvicorn 的信号处理
        server.should_exit = True
        # 窗口关闭时 Windows 只给控制台程序很短的清理时间。
        stopped.wait(4)
        return True

    def watch():
        keyboard = bool(sys.stdin and sys.stdin.isatty())
        while not stopped.is_set():
            if kernel.WaitForSingleObject(owner, 200) != WAIT_TIMEOUT:
                server.should_exit = True
                return
            if keyboard:
                try:
                    if msvcrt.kbhit() and msvcrt.getwch() in ("q", "Q"):
                        server.should_exit = True
                        return
                except OSError:
                    keyboard = False

    try:
        if not kernel.SetConsoleCtrlHandler(close, True):
            raise ctypes.WinError(ctypes.get_last_error())
        watcher = Thread(target=watch, name="workbench-console", daemon=True)
        try:
            watcher.start()
            yield
        finally:
            stopped.set()
            watcher.join()
            kernel.SetConsoleCtrlHandler(close, False)
    finally:
        kernel.CloseHandle(owner)
