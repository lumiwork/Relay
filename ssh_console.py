"""Pass a saved password to Plink over a user-restricted Windows pipe."""

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import subprocess
from threading import Event, Thread
import time
import uuid

from browser_login import VENDOR
from relay import RelayError


class SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p),
        ("inherit", wintypes.BOOL),
    ]


@contextmanager
def password_pipe(password):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
    ]
    kernel.CreateNamedPipeW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SecurityAttributes),
    ]
    kernel.CreateNamedPipeW.restype = wintypes.HANDLE
    kernel.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel.WriteFile.argtypes = [
        wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
    ]
    for name in ("CloseHandle", "FlushFileBuffers", "LocalFree"):
        getattr(kernel, name).argtypes = [wintypes.HANDLE]
    kernel.LocalFree.restype = ctypes.c_void_p

    descriptor = ctypes.c_void_p()
    if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        "D:P(A;;GA;;;OW)", 1, ctypes.byref(descriptor), None
    ):
        raise RelayError("Windows could not secure the SSH password pipe.")
    name = rf"\\.\pipe\RelaySSH-{uuid.uuid4().hex}"
    attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
    try:
        # Outbound only, first instance, nonblocking connect, and local clients only.
        handle = kernel.CreateNamedPipeW(name, 0x00080002, 0x00000009, 1, 4096, 0, 0,
                                         ctypes.byref(attributes))
    finally:
        kernel.LocalFree(descriptor)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise RelayError("Windows could not open the SSH password pipe.")

    stop = Event()
    supplied = Event()

    def send():
        try:
            while not stop.is_set():
                connected = kernel.ConnectNamedPipe(handle, None)
                error = ctypes.get_last_error()
                if connected or error == 535:
                    data = (password + "\n").encode("utf-8")
                    count = wintypes.DWORD()
                    if kernel.WriteFile(handle, data, len(data), ctypes.byref(count), None) and count.value == len(data):
                        supplied.set()
                        kernel.FlushFileBuffers(handle)
                    return
                if error != 536:
                    return
                time.sleep(0.03)
        finally:
            kernel.CloseHandle(handle)

    worker = Thread(target=send, daemon=True)
    worker.start()
    try:
        yield name, supplied
    finally:
        stop.set()
        worker.join(2)


def open_session(address, connection):
    client = VENDOR / "plink.exe"
    if not client.is_file():
        raise RelayError("Plink is missing. Install the official binary under vendor or use the packaged Relay EXE.")
    with password_pipe(connection["password"]) as (pipe, supplied):
        argv = [str(client), "-ssh", "-t", "-noagent", "-a", "-x",
                "-P", str(connection["port"]), "-l", connection["username"], "-pwfile", pipe, address]
        result = subprocess.run(argv, check=False)
        if not supplied.is_set():
            raise RelayError("The SSH client could not read the saved password.")
        return result.returncode
