"""Open the app in its own window, without a terminal. Closing the window stops everything.

The page is the same as in the browser, shown with WebView2, which comes with Windows. It does not
depend on the browsers installed. On a PC without WebView2, the default browser is used instead.
Opening it twice brings back the first window. If the server is already running, this only opens
the window. If the interface has not been built yet, it builds it on the local disk automatically.
"""

import ctypes
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
import winreg
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
BUNDLE_FOLDER = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
PROJECT_FOLDER = Path(sys.executable).resolve().parent if FROZEN else BUNDLE_FOLDER
ICON_FILE = BUNDLE_FOLDER / "src" / "frontend" / "dist" / "icon.ico"
if not ICON_FILE.exists():
    ICON_FILE = BUNDLE_FOLDER / "src" / "frontend" / "public" / "icon.ico"
LOCAL_FOLDER = Path(os.environ["LOCALAPPDATA"]) / "No Risk, Full Push"
TITLE = "No Risk, Full Push"
PORT = 8000
URL = f"http://127.0.0.1:{PORT}"
SECONDS_TO_START = 40
PAGE_COLORS = {"dark": "#181818", "light": "#f1f4f3"}  # the same as --page in styles.css
DARK_TITLE_BAR, TITLE_BAR_COLOR = 20, 35  # attributes of the Windows window manager
RESTORE_WINDOW = 9
# Where Windows keeps the version of WebView2, as described in the Microsoft documentation.
WEBVIEW2_CLIENT = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_KEYS = [(winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{WEBVIEW2_CLIENT}"),
                 (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{WEBVIEW2_CLIENT}"),
                 (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\{WEBVIEW2_CLIENT}")]


def show_error(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x10)


def show_open_window() -> bool:
    """Bring the window to the front when it is already open."""
    user32 = ctypes.windll.user32
    user32.FindWindowW.restype = ctypes.c_void_p
    window = ctypes.c_void_p(user32.FindWindowW(None, TITLE))
    if not window:
        return False
    if user32.IsIconic(window):
        user32.ShowWindow(window, RESTORE_WINDOW)
    user32.SetForegroundWindow(window)
    return True


def is_running() -> bool:
    try:
        with urllib.request.urlopen(f"{URL}/api/status", timeout=1) as answer:
            return TITLE.encode() in answer.read()
    except (OSError, ValueError):
        return False


def start_server():
    """Start the server in the background and return it once it answers."""
    import uvicorn
    from src.main import app

    # No log configuration: without a terminal there is nowhere to write it.
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=PORT, log_config=None,
                                           timeout_graceful_shutdown=2))
    thread = threading.Thread(target=server.run)
    thread.start()
    deadline = time.monotonic() + SECONDS_TO_START
    while not is_running():
        if not thread.is_alive() or time.monotonic() > deadline:
            server.should_exit = True
            raise RuntimeError(f"The server did not start. Another program may be using port {PORT}.")
        time.sleep(0.1)
    return server


class PageBridge:
    """What the page can ask of the window."""

    def __init__(self):
        self._window = None  # the underscore keeps it out of the page

    def set_theme(self, theme: str) -> None:
        """Give the title bar the color of the page."""
        color = PAGE_COLORS.get(theme)
        if not color or not self._window:
            return
        red, green, blue = (int(color[start:start + 2], 16) for start in (1, 3, 5))
        for attribute, value in ((DARK_TITLE_BAR, theme == "dark"), (TITLE_BAR_COLOR, blue << 16 | green << 8 | red)):
            number = ctypes.c_int(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(self._window.native.Handle.ToInt64()), attribute, ctypes.byref(number), 4)


def has_webview2() -> bool:
    for root, path in WEBVIEW2_KEYS:
        try:
            with winreg.OpenKey(root, path) as key:
                if winreg.QueryValueEx(key, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            continue
    return False


def open_in_browser() -> None:
    """Use the default browser, and wait until the driver wants to stop the app."""
    webbrowser.open(URL)
    ctypes.windll.user32.MessageBoxW(
        None, "This PC does not have Microsoft WebView2, so the app opened in your browser.\n\n"
        "Press OK when you want to stop the app.\n\n"
        "To use its own window, install the WebView2 Runtime from the Microsoft site.", TITLE, 0x40)


def open_window() -> None:
    """Open the window and wait until it is closed."""
    import webview

    webview.settings["ALLOW_DOWNLOADS"] = True  # for Export
    bridge = PageBridge()
    window = webview.create_window(TITLE, URL, js_api=bridge, width=1536, height=920, min_size=(420, 600),
                                   maximized=True, text_select=True, background_color=PAGE_COLORS["dark"])
    bridge._window = window

    def set_icon() -> None:
        from System.Drawing import Icon
        window.native.Icon = Icon(str(ICON_FILE))

    window.events.before_show += set_icon
    # Not private, so the page remembers the theme.
    webview.start(private_mode=False, storage_path=str(LOCAL_FOLDER / "webview"))


def ensure_interface_built() -> None:
    """Build src/frontend on the local disk (outside Google Drive) if dist/index.html is missing."""
    dist_folder = PROJECT_FOLDER / "src" / "frontend" / "dist"
    if (dist_folder / "index.html").exists():
        return
    work_folder = Path(os.environ["LOCALAPPDATA"]) / "no-risk-full-push-build"
    frontend_folder = PROJECT_FOLDER / "src" / "frontend"
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["robocopy", str(frontend_folder), str(work_folder), "/MIR", "/XD", "node_modules", "dist", "/XF", "desktop.ini"],
        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=no_window,
    )
    subprocess.run(
        ["cmd", "/c", "npm ci --no-fund --no-audit --prefer-offline && npm run build"],
        cwd=work_folder, check=True, creationflags=no_window,
    )
    subprocess.run(
        ["robocopy", str(work_folder / "dist"), str(dist_folder), "/MIR"],
        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=no_window,
    )
    if not (dist_folder / "index.html").exists():
        raise RuntimeError("The interface could not be built. Install Node.js from https://nodejs.org.")


def main() -> None:
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if show_open_window():
        return
    server = None
    try:
        # Its own identity, so the taskbar shows the icon of the app and not the one of Python.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NoRiskFullPush")
        os.chdir(PROJECT_FOLDER)
        if not FROZEN:
            sys.path.insert(0, str(PROJECT_FOLDER))
            ensure_interface_built()
        if not is_running():
            server = start_server()
        if has_webview2():
            open_window()
        else:  # the window would fall back to the Internet Explorer engine, which cannot show the page
            open_in_browser()
    except ModuleNotFoundError as error:
        show_error(f"{error}\n\nRun: pip install -r requirements.txt")
    except Exception as error:
        LOCAL_FOLDER.mkdir(exist_ok=True)
        (LOCAL_FOLDER / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
        show_error(f"{error}\n\nDetails: {LOCAL_FOLDER / 'error.txt'}")
    finally:
        if server:
            server.should_exit = True


if __name__ == "__main__":
    main()
