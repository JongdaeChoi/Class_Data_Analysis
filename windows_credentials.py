import ctypes
import os
from ctypes import wintypes
from functools import lru_cache

TARGET = "Class_Data_Analysis/OpenAI"
GENERIC = 1
PERSIST_LOCAL_MACHINE = 2
NOT_FOUND = 1168
MAX_BLOB_BYTES = 2560


class Credential(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


CredentialPointer = ctypes.POINTER(Credential)


@lru_cache(maxsize=1)
def credential_api():
    if os.name != "nt":
        raise OSError("Windows 자격 증명 관리자를 사용할 수 없습니다.")
    api = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    api.CredReadW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(CredentialPointer))
    api.CredReadW.restype = wintypes.BOOL
    api.CredWriteW.argtypes = (CredentialPointer, wintypes.DWORD)
    api.CredWriteW.restype = wintypes.BOOL
    api.CredDeleteW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD)
    api.CredDeleteW.restype = wintypes.BOOL
    api.CredFree.argtypes = (ctypes.c_void_p,)
    api.CredFree.restype = None
    return api


def read_api_key():
    api = credential_api()
    pointer = CredentialPointer()
    if not api.CredReadW(TARGET, GENERIC, 0, ctypes.byref(pointer)):
        error = ctypes.get_last_error()
        if error == NOT_FOUND:
            return ""
        raise ctypes.WinError(error)
    try:
        data = pointer.contents
        return ctypes.string_at(data.CredentialBlob, data.CredentialBlobSize).decode("ascii")
    finally:
        api.CredFree(pointer)


def write_api_key(key):
    if not key or len(key) > MAX_BLOB_BYTES or not key.isascii() or not key.isprintable() or any(ch.isspace() for ch in key):
        raise ValueError("OpenAI API 키 형식을 확인해 주세요.")
    blob = (ctypes.c_ubyte * len(key)).from_buffer_copy(key.encode("ascii"))
    data = Credential(Type=GENERIC, TargetName=TARGET, CredentialBlobSize=len(blob), CredentialBlob=blob,
                      Persist=PERSIST_LOCAL_MACHINE, UserName="OpenAI")
    api = credential_api()
    try:
        if not api.CredWriteW(ctypes.byref(data), 0):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        ctypes.memset(blob, 0, len(blob))


def delete_api_key():
    if not credential_api().CredDeleteW(TARGET, GENERIC, 0):
        error = ctypes.get_last_error()
        if error != NOT_FOUND:
            raise ctypes.WinError(error)
