import ctypes as ct
from ctypes import wintypes as wt
import logging
from pathlib import Path
import subprocess
import sys
import time

import win32api
import win32con
import win32security

ROOT = Path(__file__).resolve().parent
PYTHON = Path(sys.executable).with_name("python.exe")
GUARD = ROOT / "discover_guard.py"
LOCAL = ROOT / ".local"
PAUSED_LOGON = LOCAL / "guard-paused-logon.txt"
ALREADY_RUNNING = 77
kernel = ct.WinDLL("kernel32", use_last_error=True)


class JobLimits(ct.Structure):
    _fields_ = [
        ("per_process_time", ct.c_int64), ("per_job_time", ct.c_int64),
        ("flags", wt.DWORD), ("minimum_working_set", ct.c_size_t),
        ("maximum_working_set", ct.c_size_t), ("active_process_limit", wt.DWORD),
        ("affinity", ct.c_size_t), ("priority", wt.DWORD), ("scheduling", wt.DWORD),
    ]


class ExtendedJobLimits(ct.Structure):
    _fields_ = [
        ("basic", JobLimits), ("io_counters", ct.c_uint64 * 6),
        ("process_memory", ct.c_size_t), ("job_memory", ct.c_size_t),
        ("peak_process_memory", ct.c_size_t), ("peak_job_memory", ct.c_size_t),
    ]


kernel.CreateJobObjectW.argtypes = (wt.LPVOID, wt.LPCWSTR)
kernel.CreateJobObjectW.restype = wt.HANDLE
kernel.SetInformationJobObject.argtypes = (wt.HANDLE, ct.c_int, wt.LPVOID, wt.DWORD)
kernel.SetInformationJobObject.restype = wt.BOOL
kernel.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
kernel.OpenProcess.restype = wt.HANDLE
kernel.AssignProcessToJobObject.argtypes = (wt.HANDLE, wt.HANDLE)
kernel.AssignProcessToJobObject.restype = wt.BOOL
kernel.CloseHandle.argtypes = (wt.HANDLE,)
kernel.CloseHandle.restype = wt.BOOL


def start_guard(job, output):
    process = subprocess.Popen(
        [str(PYTHON), "-X", "utf8", "-u", str(GUARD)],
        cwd=ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    # The guard is owned by this supervisor and exits if the supervisor dies.
    handle = kernel.OpenProcess(0x0101, False, process.pid)  # SET_QUOTA | TERMINATE
    if not handle:
        error = ct.WinError(ct.get_last_error())
        if process.poll() is None:
            process.terminate()
            raise error
        return process
    try:
        if not kernel.AssignProcessToJobObject(job, handle):
            error = ct.WinError(ct.get_last_error())
            if process.poll() is None:
                process.terminate()
                raise error
    finally:
        kernel.CloseHandle(handle)
    return process


def logon_identifier():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        stats = win32security.GetTokenInformation(token, win32security.TokenStatistics)
    finally:
        token.Close()
    session = win32security.LsaGetLogonSessionData(stats["AuthenticationId"])
    return f'{stats["AuthenticationId"]} {session["LogonTime"].isoformat()}'


def main():
    LOCAL.mkdir(exist_ok=True)
    logging.basicConfig(
        filename=LOCAL / "watchdog.log", encoding="utf-8", level=logging.INFO,
        format="%(asctime)s %(message)s",
    )
    logon = logon_identifier()
    if PAUSED_LOGON.is_file() and PAUSED_LOGON.read_text(encoding="utf-8").strip() == logon:
        return 0

    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ct.WinError(ct.get_last_error())
    try:
        limits = ExtendedJobLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ct.byref(limits), ct.sizeof(limits)):
            raise ct.WinError(ct.get_last_error())
        delay = 2
        with (LOCAL / "guard-autostart.log").open("ab", buffering=0) as output:
            while True:
                started = time.monotonic()
                child = start_guard(job, output)
                logging.info("guard started pid=%d", child.pid)
                result = child.wait()
                if result == 0:
                    PAUSED_LOGON.write_text(logon, encoding="utf-8")
                    logging.info("guard stopped normally; paused for this Windows logon")
                    return 0
                if result == ALREADY_RUNNING:
                    logging.info("guard already active; checking again in 15s")
                    time.sleep(15)
                    continue
                if time.monotonic() - started >= 30:
                    delay = 2
                logging.warning("guard exited unexpectedly status=%s; restarting in %ds", result, delay)
                time.sleep(delay)
                delay = min(30, delay * 2)
    finally:
        kernel.CloseHandle(job)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        logging.exception("watchdog could not run")
        raise
