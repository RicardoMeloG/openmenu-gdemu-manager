"""Run one unattended job inside Windows Sandbox without taking over the host desktop.

The host keeps the Sandbox window minimized and away from the foreground, waits
for the guest to write a completion marker in the writable output mapping, and
closes the Sandbox itself (a guest shutdown does not always close the host window).
Only one Windows Sandbox can run at a time; an already running instance is an error.
"""
import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

SANDBOX_EXE = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'WindowsSandbox.exe'
PROCESS_NAMES = ('WindowsSandbox.exe', 'WindowsSandboxClient.exe', 'WindowsSandboxRemoteSession.exe')
DONE = 'DONE'
DEBUG = bool(os.environ.get('OPENMENU_SANDBOX_DEBUG'))


class SandboxError(RuntimeError):
    pass


@dataclass(frozen=True)
class Mapping:
    host: Path
    guest: str
    read_only: bool = True


def available():
    return os.name == 'nt' and SANDBOX_EXE.is_file()


def running_processes():
    if os.name != 'nt':
        return []
    output = subprocess.run(['tasklist', '/FO', 'CSV', '/NH'], capture_output=True, text=True, check=False).stdout
    names = {name.lower() for name in PROCESS_NAMES}
    return [line.split('","')[0].strip('"') for line in output.splitlines() if line.split('","')[0].strip('"').lower() in names]


def write_config(path, mappings, command, networking=False, memory_mb=8192):
    folders = ''.join(
        f'<MappedFolder><HostFolder>{escape(str(Path(m.host).resolve()))}</HostFolder>'
        f'<SandboxFolder>{escape(m.guest)}</SandboxFolder><ReadOnly>{str(m.read_only).lower()}</ReadOnly></MappedFolder>'
        for m in mappings)
    text = ('<Configuration><VGpu>Enable</VGpu>'
            f"<Networking>{'Enable' if networking else 'Disable'}</Networking>"
            f'<MemoryInMB>{int(memory_mb)}</MemoryInMB>'
            '<ClipboardRedirection>Disable</ClipboardRedirection><AudioInput>Disable</AudioInput>'
            '<VideoInput>Disable</VideoInput><PrinterRedirection>Disable</PrinterRedirection>'
            f'<MappedFolders>{folders}</MappedFolders>'
            f'<LogonCommand><Command>{escape(command)}</Command></LogonCommand></Configuration>\n')
    Path(path).write_text(text, encoding='utf-8')
    return Path(path)


class _Desktop:
    """Keeps Sandbox windows minimized and out of the foreground while the job runs."""
    EVENT_SYSTEM_FOREGROUND = 0x0003
    EVENT_OBJECT_SHOW = 0x8002
    SW_MINIMIZE = 6
    WINEVENT_OUTOFCONTEXT = 0
    WM_QUIT = 0x0012

    def __init__(self, log):
        self.log = log
        self.user32 = ctypes.WinDLL('user32', use_last_error=True)
        self.kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        self.user32.GetAncestor.restype = wintypes.HWND
        self.user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        self.user32.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
        self.user32.IsIconic.argtypes = (wintypes.HWND,)
        self.user32.IsWindowVisible.argtypes = (wintypes.HWND,)
        self.user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        self.user32.IsWindow.argtypes = (wintypes.HWND,)
        self.user32.keybd_event.argtypes = (wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t)
        self.user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.kernel32.OpenProcess.restype = wintypes.HANDLE
        self.kernel32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        self.previous = self.user32.GetForegroundWindow()
        self.events = []
        self.foreground = []
        self.minimized = 0
        self.focus_returns = 0
        self.last_retry = 0.0
        self.thread_id = None
        self._lock = threading.Lock()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def process_name(self, hwnd):
        pid = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = self.kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ''
        try:
            size = wintypes.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not self.kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                return ''
            return Path(buffer.value).name
        finally:
            self.kernel32.CloseHandle(handle)

    def is_sandbox(self, hwnd):
        return bool(hwnd) and self.process_name(hwnd).lower() in {name.lower() for name in PROCESS_NAMES}

    def give_focus_back(self):
        """A minimized window can keep the keyboard focus; hand it back to the previous host window."""
        foreground = self.user32.GetForegroundWindow()
        if not self.is_sandbox(foreground):
            return
        target = self.previous if self.previous and self.user32.IsWindow(self.previous) and not self.is_sandbox(self.previous) else None
        if target is not None and self.user32.SetForegroundWindow(target) and self.user32.GetForegroundWindow() == target:
            self.focus_returns += 1
            return
        top = self.user32.GetAncestor(foreground, 2) or foreground  # GA_ROOT
        if time.monotonic() - self.last_retry < 0.15:
            return
        self.last_retry = time.monotonic()
        if DEBUG:
            self.events.append((time.monotonic(), f'debug target={bool(target)} visible={bool(self.user32.IsWindowVisible(top))} '
                                f'iconic={bool(self.user32.IsIconic(top))} same={top == foreground}', self.process_name(top)))
        if not self.user32.IsWindowVisible(top):
            # Activated before it is shown: show it minimized so the next pass can release the focus.
            self.user32.ShowWindowAsync(top, 7)  # SW_SHOWMINNOACTIVE
            self.events.append((time.monotonic(), 'show-minimized', self.process_name(top)))
            return
        if self.user32.IsIconic(top):
            # Hiding the active window makes Windows activate another one; show it again
            # minimized and inactive so it stays on the taskbar. Nothing appears on screen.
            self.user32.ShowWindowAsync(top, 0)  # SW_HIDE
            self.user32.ShowWindowAsync(top, 7)  # SW_SHOWMINNOACTIVE
            self.events.append((time.monotonic(), 'hide-reshow', self.process_name(top)))
            return
        # Windows only lets a background process change the foreground right after a key press.
        # The Sandbox owns the keyboard at this point, so a bare ALT tap only reaches the Sandbox.
        if target is None:
            return
        self.user32.keybd_event(0x12, 0, 0, 0)
        self.user32.keybd_event(0x12, 0, 2, 0)  # KEYEVENTF_KEYUP
        if self.user32.SetForegroundWindow(target):
            self.focus_returns += 1

    def hide(self, hwnd, reason):
        if not hwnd or not self.is_sandbox(hwnd):
            return
        top = self.user32.GetAncestor(hwnd, 2) or hwnd  # GA_ROOT
        if self.user32.IsWindowVisible(top) and not self.user32.IsIconic(top):
            active = self.user32.GetForegroundWindow() == top
            # SW_MINIMIZE also activates the next window; an inactive window is minimized without taking focus.
            self.user32.ShowWindowAsync(top, self.SW_MINIMIZE if active else 7)
            self.minimized += 1
            self.events.append((time.monotonic(), reason, self.process_name(top)))
        self.give_focus_back()

    def _loop(self):
        callback_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)

        def callback(_hook, event, hwnd, id_object, _child, _thread, _time):
            if id_object != 0:  # OBJID_WINDOW only
                return
            if event == self.EVENT_SYSTEM_FOREGROUND:
                self.record('sandbox' if self.is_sandbox(hwnd) else 'host')
            self.hide(hwnd, 'foreground' if event == self.EVENT_SYSTEM_FOREGROUND else 'shown')

        self._callback = callback_type(callback)
        self.user32.SetWinEventHook.restype = wintypes.HANDLE
        self.user32.SetWinEventHook.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, callback_type, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD)
        hooks = [self.user32.SetWinEventHook(event, event, None, self._callback, 0, 0, self.WINEVENT_OUTOFCONTEXT)
                 for event in (self.EVENT_SYSTEM_FOREGROUND, self.EVENT_OBJECT_SHOW)]
        self.thread_id = self.kernel32.GetCurrentThreadId()
        self._ready.set()
        message = wintypes.MSG()
        while self.user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            self.user32.TranslateMessage(ctypes.byref(message))
            self.user32.DispatchMessageW(ctypes.byref(message))
        for hook in hooks:
            self.user32.UnhookWinEvent(hook)

    def __enter__(self):
        self._thread.start()
        self._ready.wait(5)
        return self

    def record(self, state):
        """Record only whether the Sandbox, another app or nothing is in front: no host titles or app names."""
        with self._lock:
            if not self.foreground or self.foreground[-1][1] != state:
                self.foreground.append((time.monotonic(), state))

    def sweep(self):
        foreground = self.user32.GetForegroundWindow()
        if not foreground:
            # A Sandbox window that took the focus and closed leaves no foreground window. Any
            # process may set the foreground then, so give it back to the window that had it.
            self.record('none')
            if self.previous and self.user32.IsWindow(self.previous) and self.user32.SetForegroundWindow(self.previous):
                self.focus_returns += 1
            return
        if self.is_sandbox(foreground):
            self.record('sandbox')
        self.hide(foreground, 'poll')

    def seconds_in(self, state, end):
        total = 0.0
        for index, (at, current) in enumerate(self.foreground):
            if current == state:
                total += (self.foreground[index + 1][0] if index + 1 < len(self.foreground) else end) - at
        return total

    def __exit__(self, *_):
        if self.thread_id:
            self.user32.PostThreadMessageW(self.thread_id, self.WM_QUIT, 0, 0)
        self._thread.join(5)


def _close_sandbox():
    for name in PROCESS_NAMES:
        subprocess.run(['taskkill', '/F', '/IM', name], capture_output=True, check=False)
    deadline = time.monotonic() + 30
    while running_processes() and time.monotonic() < deadline:
        time.sleep(0.5)
    return not running_processes()


def run(mappings, command, output, timeout=3600, networking=False, memory_mb=8192, progress=print):
    """Run `command` at guest logon; the guest must create `<output>/DONE` when finished.

    `output` must be the host folder of a writable mapping. Returns a summary dict.
    The guest inherits the host DPI; Windows Sandbox picks the guest desktop size itself
    (about 80% of the host monitor) and it does not follow a minimized window's size.
    """
    if not available():
        raise SandboxError(f'Windows Sandbox is not available ({SANDBOX_EXE} missing).')
    if running_processes():
        raise SandboxError('A Windows Sandbox is already running; only one instance is allowed. Close it and retry.')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / DONE).unlink(missing_ok=True)
    config = write_config(output.parent / (output.name + '.wsb'), mappings, command, networking, memory_mb)
    start = time.monotonic()
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 7  # SW_SHOWMINNOACTIVE, honoured by the first window when the launcher passes it on
    timed_out = False
    with _Desktop(progress) as desktop:
        subprocess.Popen([str(SANDBOX_EXE), str(config)], startupinfo=startup, close_fds=True)
        progress('Windows Sandbox started (minimized); waiting for the guest job...')
        seen, checked = False, 0.0
        while True:
            desktop.sweep()
            if (output / DONE).exists():
                time.sleep(1)  # let the guest finish closing mapped files
                break
            if time.monotonic() - checked > 1:
                checked = time.monotonic()
                alive = bool(running_processes())
                seen = seen or alive
                if seen and not alive:
                    break
            if time.monotonic() - start > timeout:
                timed_out = True
                break
            time.sleep(0.05)
        closed = _close_sandbox()
    end = time.monotonic()
    summary = {'elapsed_seconds': round(end - start, 1), 'done': (output / DONE).exists(), 'timed_out': timed_out,
               'closed': closed, 'minimized': desktop.minimized, 'focus_returns': desktop.focus_returns,
               'sandbox_foreground_seconds': round(desktop.seconds_in('sandbox', end), 3),
               'sandbox_foreground_events': sum(1 for _at, state in desktop.foreground if state == 'sandbox'),
               'no_foreground_seconds': round(desktop.seconds_in('none', end), 3),
               'window_events': [(round(at - start, 2), reason, name) for at, reason, name in desktop.events],
               'foreground_timeline': [(round(at - start, 3), state) for at, state in desktop.foreground]}
    if not closed:
        raise SandboxError('Windows Sandbox did not close; close it manually before running again.')
    if timed_out:
        raise SandboxError(f'Windows Sandbox job timed out after {timeout} s.')
    if not summary['done']:
        raise SandboxError('Windows Sandbox closed before the guest job finished.')
    return summary


GUEST_PYTHON = r'C:\sbx\python'
GUEST_SITE = r'C:\sbx\site-packages'
GUEST_SOURCE = r'C:\sbx\source'
GUEST_OUT = r'C:\sbx\out'


def run_python_job(stage, root, entries, args, env=None, collect=(), timeout=3600, networking=False, progress=print):
    """Run `python <args>` in a local copy of `entries` from `root`, inside Windows Sandbox.

    The host interpreter and its site-packages are mapped read-only, so nothing is
    installed in the guest. Results land in `<stage>/out` (collected files,
    `command.log`, `result.json`). `stage` is deleted and recreated. Smart App Control
    is switched off inside the disposable guest first, because it blocks the unsigned
    extension modules (numpy, Pillow) of the mapped environment.
    """
    import json
    import shutil
    import sysconfig
    import sys
    stage, root = Path(stage).resolve(), Path(root).resolve()
    if not stage.is_relative_to(root / 'build'):
        raise SandboxError('The Sandbox stage must be inside the build folder.')
    if stage.exists():
        shutil.rmtree(stage)
    source, out = stage / 'source', stage / 'out'
    ignore = shutil.ignore_patterns('__pycache__', '.pytest_cache')
    for entry in entries:
        origin = root / entry
        if origin.is_dir():
            shutil.copytree(origin, source / entry, ignore=ignore)
        elif origin.is_file():
            (source / entry).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(origin, source / entry)
    out.mkdir(parents=True)
    mappings = [Mapping(Path(sys.base_prefix), GUEST_PYTHON), Mapping(source, GUEST_SOURCE), Mapping(out, GUEST_OUT, False)]
    python_path = []
    if Path(sys.prefix).resolve() != Path(sys.base_prefix).resolve():
        mappings.append(Mapping(Path(sysconfig.get_paths()['purelib']), GUEST_SITE))
        python_path.append(GUEST_SITE)
    job = {'source': GUEST_SOURCE, 'work': r'C:\work', 'args': list(args), 'env': dict(env or {}),
           'python_path': python_path, 'collect': list(collect), 'disable_smart_app_control': True}
    (out / 'job.json').write_text(json.dumps(job, indent=2) + '\n', encoding='utf-8')
    command = (f'cmd.exe /c {GUEST_PYTHON}\\python.exe -s -B {GUEST_SOURCE}\\scripts\\windows_sandbox_guest.py '
               f'{GUEST_OUT}\\job.json > {GUEST_OUT}\\guest.log 2>&1 & echo done> {GUEST_OUT}\\{DONE}')
    summary = run(mappings, command, out, timeout=timeout, networking=networking, progress=progress)
    result_file = out / 'result.json'
    summary['result'] = json.loads(result_file.read_text(encoding='utf-8')) if result_file.is_file() else {'error': 'no result.json'}
    return summary
