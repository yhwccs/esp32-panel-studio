"""Store desktop API credentials with Windows current-user DPAPI."""

import ctypes
import json
import os
from pathlib import Path
import sys
import tempfile
import threading


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def _dpapi(payload, *, encrypt):
    if sys.platform != "win32":
        raise OSError("本地凭据需要 Windows 当前用户的数据保护服务（DPAPI）")
    try:
        crypt32 = ctypes.WinDLL("crypt32.dll", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
        operation = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
        blob_pointer = ctypes.POINTER(_DataBlob)
        operation.argtypes = [blob_pointer, ctypes.c_void_p, blob_pointer, ctypes.c_void_p,
                              ctypes.c_void_p, ctypes.c_uint32, blob_pointer]
        operation.restype = ctypes.c_int
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
    except (AttributeError, OSError):
        raise OSError("Windows 数据保护服务不可用，无法处理本地凭据") from None

    buffer = ctypes.create_string_buffer(payload)
    source = _DataBlob(len(payload), ctypes.addressof(buffer))
    output = _DataBlob()
    try:
        # CRYPTPROTECT_UI_FORBIDDEN only. Omitting LOCAL_MACHINE binds the blob to this user.
        if not operation(ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(output)):
            message = ("Windows 无法为当前用户加密本地凭据" if encrypt else
                       "当前 Windows 用户无法解密本地凭据，请重新连接")
            raise OSError(message)
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(ctypes.addressof(buffer), 0, ctypes.sizeof(buffer))
        if output.data:
            ctypes.memset(output.data, 0, output.size)
            kernel32.LocalFree(output.data)


def _validated(region, key):
    if region not in ("cn", "global"):
        raise ValueError("MiniMax 地区请选择中国站或国际站")
    if not isinstance(key, str):
        raise ValueError("请输入 MiniMax Token Plan Key")
    key = key.strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("请输入有效的 MiniMax Token Plan Key")
    return region, key


class ProtectedCredentials:
    def __init__(self, directory, name):
        self.path = Path(directory) / (name + "-credentials.dpapi")
        self.lock = threading.Lock()

    def _read(self):
        with self.lock:
            try:
                encrypted = self.path.read_bytes()
            except FileNotFoundError:
                return None
            except OSError:
                raise OSError("无法读取本地凭据文件") from None
            raw = _dpapi(encrypted, encrypt=False)
            try:
                values = json.loads(raw)
                if not isinstance(values, dict):
                    raise ValueError()
                return values
            except ValueError:
                raise OSError("本地凭据内容无效，请重新连接") from None

    def _write(self, values):
        payload = json.dumps(values, separators=(",", ":")).encode("utf-8")
        encrypted = _dpapi(payload, encrypt=True)
        with self.lock:
            temporary = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=".credential-",
                                                 suffix=".tmp", delete=False) as stream:
                    temporary = Path(stream.name)
                    stream.write(encrypted)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            except OSError:
                raise OSError("无法保存凭据，请检查工作台数据目录权限") from None
            finally:
                if temporary is not None:
                    try:
                        temporary.unlink(missing_ok=True)
                    except OSError:
                        raise OSError("无法清理工作台中的加密临时文件") from None

    def clear(self):
        with self.lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                raise OSError("无法清除本地凭据，请检查工作台数据目录权限") from None


class MiniMaxCredentials(ProtectedCredentials):
    def __init__(self, directory):
        super().__init__(directory, "minimax")

    def get(self):
        values = self._read()
        if values is None:
            return None
        try:
            return _validated(values["region"], values["key"])
        except (ValueError, KeyError, TypeError):
            raise OSError("本地 MiniMax 凭据内容无效，请重新连接") from None

    def save(self, region, key):
        region, key = _validated(region, key)
        self._write({"region": region, "key": key})
