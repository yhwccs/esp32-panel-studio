"""Win32 desktop window backed by the Microsoft Edge WebView2 Win32 SDK."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import threading
from uuid import UUID


P = C.c_void_p
PP = C.POINTER(P)
HRESULT = C.c_long
WNDPROC = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WindowClass(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", WNDPROC), ("classExtra", C.c_int), ("windowExtra", C.c_int),
                ("instance", W.HINSTANCE), ("icon", W.HICON), ("cursor", W.HANDLE), ("background", W.HBRUSH),
                ("menu", W.LPCWSTR), ("name", W.LPCWSTR)]


user = C.WinDLL("user32", use_last_error=True)
kernel = C.WinDLL("kernel32", use_last_error=True)
ole = C.WinDLL("ole32")


def _api(dll, name, result, *parameters):
    function = getattr(dll, name)
    function.restype, function.argtypes = result, parameters
    return function


register_class = _api(user, "RegisterClassW", W.ATOM, C.POINTER(WindowClass))
unregister_class = _api(user, "UnregisterClassW", W.BOOL, W.LPCWSTR, W.HINSTANCE)
create_window = _api(user, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                     C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, P)
default_proc = _api(user, "DefWindowProcW", C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
post = _api(user, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
show_window = _api(user, "ShowWindow", W.BOOL, W.HWND, C.c_int)
is_visible = _api(user, "IsWindowVisible", W.BOOL, W.HWND)
is_minimized = _api(user, "IsIconic", W.BOOL, W.HWND)
foreground = _api(user, "SetForegroundWindow", W.BOOL, W.HWND)
set_title = _api(user, "SetWindowTextW", W.BOOL, W.HWND, W.LPCWSTR)
client_rect = _api(user, "GetClientRect", W.BOOL, W.HWND, C.POINTER(W.RECT))
system_parameters = _api(user, "SystemParametersInfoW", W.BOOL, W.UINT, W.UINT, P, W.UINT)
set_position = _api(user, "SetWindowPos", W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT)
window_dpi = _api(user, "GetDpiForWindow", W.UINT, W.HWND) if hasattr(user, "GetDpiForWindow") else None
set_thread_dpi = _api(user, "SetThreadDpiAwarenessContext", P, P) if hasattr(user, "SetThreadDpiAwarenessContext") else None
load_icon = _api(user, "LoadImageW", W.HANDLE, W.HINSTANCE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT)
load_cursor = _api(user, "LoadCursorW", W.HANDLE, W.HINSTANCE, P)
destroy_icon = _api(user, "DestroyIcon", W.BOOL, W.HICON)
destroy_window = _api(user, "DestroyWindow", W.BOOL, W.HWND)
module_handle = _api(kernel, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)
get_message = _api(user, "GetMessageW", C.c_int, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
translate = _api(user, "TranslateMessage", W.BOOL, C.POINTER(W.MSG))
dispatch = _api(user, "DispatchMessageW", C.c_ssize_t, C.POINTER(W.MSG))
post_quit = _api(user, "PostQuitMessage", None, C.c_int)
com_initialize = _api(ole, "CoInitializeEx", HRESULT, P, W.DWORD)
com_uninitialize = _api(ole, "CoUninitialize", None)
free_string = _api(ole, "CoTaskMemFree", None, P)


def _method(slot, *parameters, result=HRESULT):
    """A method on the stable SDK interface in WebView2.h, including IUnknown."""
    prototype = C.WINFUNCTYPE(result, P, *parameters)

    def invoke(obj, *args):
        table = C.cast(obj, C.POINTER(PP)).contents
        return prototype(table[slot])(obj, *args)

    return invoke


add_ref, release = _method(1, result=W.ULONG), _method(2, result=W.ULONG)
create_controller = _method(3, W.HWND, P)  # ICoreWebView2Environment
set_visible = _method(4, W.BOOL)            # ICoreWebView2Controller
set_bounds = _method(6, W.RECT)
move_focus = _method(12, C.c_int)
parent_moved = _method(23)
close_controller = _method(24)
get_core = _method(25, PP)
navigate = _method(5, W.LPCWSTR)            # ICoreWebView2
add_title_changed = _method(46, P, C.POINTER(C.c_int64))
remove_title_changed = _method(47, C.c_int64)
get_title = _method(48, PP)


def _check(hr, action):
    if hr < 0:
        raise OSError(f"{action}失败 (HRESULT 0x{hr & 0xffffffff:08X})")


UNKNOWN = UUID("00000000-0000-0000-c000-000000000046").bytes_le
ENV_READY = "4e8a3389-c9d8-4bd2-b6b5-124fee6cc14d"
CONTROLLER_READY = "6c4819f3-c9b7-4260-8127-c9f5bde7f68c"
TITLE_CHANGED = "f5f2b923-953e-4042-9f95-f3a118e1afd4"
Query = C.WINFUNCTYPE(HRESULT, P, P, PP)
Ref = C.WINFUNCTYPE(W.ULONG, P)


class Handler:
    """Four methods shared by the WebView2 completion and notification interfaces."""
    live = {}  # A native AddRef owns the Python callback and its vtable.

    def __init__(self, iid, first_type, callback, failed):
        invoke_type = C.WINFUNCTYPE(HRESULT, P, first_type, P)
        accepted = (UNKNOWN, UUID(iid).bytes_le)
        self.references = 1

        def query(this, requested, dest):
            dest[0] = None
            if C.string_at(requested, 16) not in accepted:
                return -2147467262  # E_NOINTERFACE
            dest[0] = this
            retain(this)
            return 0

        def retain(_):
            self.references += 1
            return self.references

        def drop(_):
            self.references -= 1
            if self.references == 0:
                Handler.live.pop(self.pointer, None)
            return self.references

        def invoke(_, first, second):
            try:
                callback(first, second)
            except Exception as exc:
                failed(exc)
            return 0

        self.methods = Query(query), Ref(retain), Ref(drop), invoke_type(invoke)
        self.table = (P * 4)(*(C.cast(m, P).value for m in self.methods))
        self.vtable = C.cast(self.table, P)
        self.pointer = C.addressof(self.vtable)
        Handler.live[self.pointer] = self


WM_SHOW_APP, WM_EXIT_APP = 0x8001, 0x8002


class WebViewHost:
    def __init__(self, url, directory, background, icon_path):
        self.url, self.profile, self.icon_path = url, Path(directory) / "WebView2", icon_path
        self.wants_show, self.closing = not background, False
        self.lock = threading.Lock()
        self.hwnd = self.controller = self.core = self.loader = self.error = None
        self.title_token = C.c_int64()
        self.title_registered = False

    def show(self):
        with self.lock:
            if not self.closing:
                self.wants_show = True
                if self.hwnd:
                    post(self.hwnd, WM_SHOW_APP, 0, 0)

    def close(self):
        with self.lock:
            self.closing = True
            if self.hwnd:
                post(self.hwnd, WM_EXIT_APP, 0, 0)

    def _failed(self, exc):
        self.error = exc
        self.close()

    def _subscribe(self, iid, first_type, callback, attach):
        handler = Handler(iid, first_type, callback, self._failed)
        try:
            _check(attach(handler.pointer), "初始化 WebView2")
        finally:
            release(handler.pointer)

    def _open_browser(self):
        loader_path = Path(__file__).resolve().parent / "win64" / "WebView2Loader.dll"
        self.loader = C.WinDLL(str(loader_path))
        create_environment = _api(self.loader, "CreateCoreWebView2EnvironmentWithOptions", HRESULT,
                                  W.LPCWSTR, W.LPCWSTR, P, P)
        self.profile.mkdir(parents=True, exist_ok=True)
        self._subscribe(ENV_READY, HRESULT, self._environment_ready,
                        lambda handler: create_environment(None, str(self.profile), None, handler))

    def _environment_ready(self, hr, environment):
        if self.closing:
            return
        _check(hr, "打开 Microsoft Edge WebView2 运行时")
        self._subscribe(CONTROLLER_READY, HRESULT, self._controller_ready,
                        lambda handler: create_controller(environment, self.hwnd, handler))

    def _controller_ready(self, hr, controller):
        if self.closing:
            return
        _check(hr, "创建工作台浏览器")
        add_ref(controller)
        self.controller = controller
        core = P()
        _check(get_core(controller, C.byref(core)), "读取工作台浏览器")
        self.core = core
        self._subscribe(TITLE_CHANGED, P, self._title_changed,
                        lambda handler: add_title_changed(core, handler, C.byref(self.title_token)))
        self.title_registered = True
        self._size_browser()
        set_visible(controller, bool(is_visible(self.hwnd) and not is_minimized(self.hwnd)))
        _check(navigate(core, self.url), "打开小屏工作台")

    def _title_changed(self, sender, _):
        title = P()
        if not self.closing and get_title(sender, C.byref(title)) >= 0 and title:
            try:
                set_title(self.hwnd, C.wstring_at(title) or "小屏工作台")
            finally:
                free_string(title)

    def _size_browser(self):
        rect = W.RECT()
        if self.controller and client_rect(self.hwnd, C.byref(rect)):
            set_bounds(self.controller, rect)

    def _dispose_browser(self):
        if self.core:
            if self.title_registered:
                remove_title_changed(self.core, self.title_token)
            release(self.core)
            self.core = None
        if self.controller:
            close_controller(self.controller)
            release(self.controller)
            self.controller = None

    def _procedure(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_SHOW_APP and not self.closing:
                show_window(hwnd, 9 if is_minimized(hwnd) else 5)
                # The first ShowWindow can honour a hidden STARTUPINFO from a
                # login launcher. An explicit user activation must still open it.
                if not is_visible(hwnd):
                    show_window(hwnd, 5)
                foreground(hwnd)
                if self.loader is None:
                    self._open_browser()
                elif self.controller:
                    move_focus(self.controller, 0)
                return 0
            if msg == 0x0010:  # WM_CLOSE from the title bar or Alt+F4
                self.wants_show = False
                show_window(hwnd, 0)
                return 0
            if msg == WM_EXIT_APP:
                self._dispose_browser()
                destroy_window(hwnd)
                return 0
            if msg == 0x0011:  # WM_QUERYENDSESSION
                return 1
            if msg == 0x0016 and wparam:  # WM_ENDSESSION after Windows confirms shutdown
                self.close()
                return 0
            if msg == 0x0002:  # WM_DESTROY
                post_quit(0)
                return 0
            if msg == 0x02e0:  # WM_DPICHANGED: Windows provides the new bounds in physical pixels.
                rect = C.cast(lparam, C.POINTER(W.RECT)).contents
                set_position(hwnd, None, rect.left, rect.top, rect.right-rect.left, rect.bottom-rect.top, 0x14)
                if self.controller:
                    parent_moved(self.controller)
                    self._size_browser()
                return 0
            if self.controller:
                if msg == 0x0005:  # WM_SIZE
                    set_visible(self.controller, wparam != 1 and bool(is_visible(hwnd)))
                    self._size_browser()
                elif msg == 0x0018:  # WM_SHOWWINDOW
                    set_visible(self.controller, bool(wparam))
                elif msg == 0x0003:  # WM_MOVE
                    parent_moved(self.controller)
                elif msg == 0x0007:  # WM_SETFOCUS
                    move_focus(self.controller, 0)
        except Exception as exc:
            self._failed(exc)
        return default_proc(hwnd, msg, wparam, lparam)

    def run(self):
        # Python's executable can have a different manifest from PanelStudio.exe.
        # A window inherits the creating thread's awareness for its entire lifetime.
        previous_dpi = set_thread_dpi(-4) if set_thread_dpi else None
        if set_thread_dpi and not previous_dpi and C.get_last_error() == 87:
            previous_dpi = set_thread_dpi(-3)  # Per-monitor v1 on Windows 10 1607.
        if set_thread_dpi and not previous_dpi:
            raise C.WinError(C.get_last_error())
        try:
            self._run_window()
        finally:
            if previous_dpi:
                set_thread_dpi(previous_dpi)

    def _run_window(self):
        _check(com_initialize(None, 2), "初始化 Windows 桌面窗口")
        instance = module_handle(None)
        name = f"PanelStudioWebView{id(self):x}"
        icon = load_icon(None, str(self.icon_path), 1, 0, 0, 0x50)
        cls = WindowClass(0, WNDPROC(self._procedure), 0, 0, instance, icon, load_cursor(None, 32512),
                          6, None, name)
        registered = False
        try:
            if not register_class(C.byref(cls)):
                raise C.WinError(C.get_last_error())
            registered = True
            work = W.RECT()
            if not system_parameters(0x30, 0, C.byref(work), 0):  # SPI_GETWORKAREA (primary monitor)
                raise C.WinError(C.get_last_error())
            hwnd = create_window(0, name, "小屏工作台", 0x02cf0000, work.left, work.top,
                                 1, 1, None, None, instance, None)
            if not hwnd:
                raise C.WinError(C.get_last_error())
            with self.lock:
                self.hwnd = hwnd
            scale = window_dpi(hwnd) / 96 if window_dpi else 1
            available_w, available_h = work.right-work.left, work.bottom-work.top
            width = min(round(1280*scale), max(1, available_w-round(48*scale)))
            height = min(round(920*scale), max(1, available_h-round(48*scale)))
            if not set_position(hwnd, None, work.left+(available_w-width)//2, work.top+(available_h-height)//2,
                                width, height, 0x14):  # SWP_NOZORDER | SWP_NOACTIVATE
                raise C.WinError(C.get_last_error())
            with self.lock:
                if self.closing or self.wants_show:
                    post(hwnd, WM_EXIT_APP if self.closing else WM_SHOW_APP, 0, 0)
            message = W.MSG()
            while True:
                result = get_message(C.byref(message), None, 0, 0)
                if result <= 0:
                    if result < 0:
                        raise C.WinError(C.get_last_error())
                    break
                translate(C.byref(message))
                dispatch(C.byref(message))
            if self.error:
                raise self.error
        finally:
            with self.lock:
                self.closing = True
                hwnd, self.hwnd = self.hwnd, None
            self._dispose_browser()
            if hwnd and user.IsWindow(W.HWND(hwnd)):
                destroy_window(hwnd)
            if registered:
                unregister_class(name, instance)
            if icon:
                destroy_icon(icon)
            com_uninitialize()
