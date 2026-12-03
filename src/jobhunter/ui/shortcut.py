"""Graba el AppUserModelID en un acceso directo (`.lnk`) de Windows.

Si el acceso directo lleva el mismo identificador que el proceso, la barra de tareas toma el icono
del `.lnk` en vez de depender de que la ventana lo entregue a tiempo. Se hace con `ctypes` (COM)
porque `WScript.Shell` no expone la propiedad y no hay pywin32.

Uso: `python -m jobhunter.ui.shortcut ruta1.lnk [ruta2.lnk ...]`
"""

from __future__ import annotations

import ctypes
import sys
import uuid
from ctypes import wintypes
from pathlib import Path

from jobhunter.ui.app import APP_ID

IID_PROPERTY_STORE = "886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"
FMTID_APP_USER_MODEL = "9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3"
PID_APP_USER_MODEL_ID = 5
GPS_READWRITE = 2
VT_LPWSTR = 31
# Posiciones en la vtable de IPropertyStore (tras las tres de IUnknown).
RELEASE, GET_VALUE, SET_VALUE, COMMIT = 2, 5, 6, 7


class GUID(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_ubyte * 16)]

    @classmethod
    def parse(cls, text: str) -> GUID:
        return cls((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", wintypes.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("reserved", ctypes.c_ushort * 3),
        ("pwsz", ctypes.c_void_p),
        ("padding", ctypes.c_void_p),
    ]


def _method(store: ctypes.c_void_p, index: int, *argtypes: type):  # noqa: ANN202
    vtable = ctypes.cast(store, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    restype = ctypes.c_ulong if index == RELEASE else ctypes.HRESULT
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])


def _open_store(lnk: Path, flags: int) -> ctypes.c_void_p:
    open_store = ctypes.windll.shell32.SHGetPropertyStoreFromParsingName
    open_store.argtypes = [
        wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_int,
        ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p),
    ]  # fmt: skip
    open_store.restype = ctypes.HRESULT
    store = ctypes.c_void_p()
    iid = GUID.parse(IID_PROPERTY_STORE)
    open_store(str(lnk.resolve()), None, flags, ctypes.byref(iid), ctypes.byref(store))
    return store


def _app_id_key() -> PROPERTYKEY:
    return PROPERTYKEY(GUID.parse(FMTID_APP_USER_MODEL), PID_APP_USER_MODEL_ID)


def set_app_id(lnk: Path, app_id: str = APP_ID) -> None:
    ctypes.windll.ole32.CoInitialize(None)
    store = _open_store(lnk, GPS_READWRITE)
    try:
        text = ctypes.create_unicode_buffer(app_id)
        value = PROPVARIANT(vt=VT_LPWSTR, pwsz=ctypes.addressof(text))
        key = _app_id_key()
        _method(store, SET_VALUE, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(
            store, ctypes.byref(key), ctypes.byref(value)
        )
        _method(store, COMMIT)(store)
    finally:
        _method(store, RELEASE)(store)


def get_app_id(lnk: Path) -> str | None:
    ctypes.windll.ole32.CoInitialize(None)
    store = _open_store(lnk, 0)
    try:
        value = PROPVARIANT()
        key = _app_id_key()
        _method(store, GET_VALUE, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))(
            store, ctypes.byref(key), ctypes.byref(value)
        )
        result = ctypes.wstring_at(value.pwsz) if value.vt == VT_LPWSTR else None
        ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))
        return result
    finally:
        _method(store, RELEASE)(store)


def main(argv: list[str]) -> int:
    for arg in argv:
        set_app_id(Path(arg))
        print(f"{arg}: {get_app_id(Path(arg))}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
