"""Desktop actions requested directly from the JARVIS console."""
import os
import selectors
import shlex
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

SEARCH_URL = "https://www.google.com/search?"
SITE_SEARCH = {
    "youtube": ("https://www.youtube.com/results", "search_query"),
    "reddit": ("https://www.reddit.com/search/", "q"),
    "github": ("https://github.com/search", "q"),
    "wikipedia": ("https://en.wikipedia.org/w/index.php", "search"),
}
DESKTOP_APPS = {
    "zen": ("Zen Browser", "zen-browser.desktop"),
    "wezterm": ("WezTerm", "org.wezfurlong.wezterm.desktop"),
    "settings": ("Settings", "org.gnome.Settings.desktop"),
    "files": ("Files", "org.gnome.Nautilus.desktop"),
}
OUTPUT_LIMIT = 32_768
COMMAND_TIMEOUT = 300


def browser_url(target):
    if not target or len(target) > 2048 or any(c.isspace() or ord(c) < 32 for c in target):
        raise ValueError("Enter an HTTP or HTTPS web address.")
    if "://" not in target:
        target = "https://" + target
    url = urlsplit(target)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
        raise ValueError("Enter an HTTP or HTTPS web address.")
    try:
        url.port
    except ValueError as exc:
        raise ValueError("Enter a valid port in the web address.") from exc
    return target


def launch_browser(kind, target, site=None):
    opener = shutil.which("xdg-open")
    if not opener:
        raise ValueError("xdg-open is missing. Install xdg-utils to open your browser.")
    if kind == "search":
        if not target or len(target) > 1000:
            raise ValueError("Enter a search of up to 1,000 characters.")
        if site:
            if not isinstance(site, str) or site not in SITE_SEARCH:
                raise ValueError("Choose a supported site search.")
            endpoint, parameter = SITE_SEARCH[site]
            url = endpoint + "?" + urlencode({parameter: target})
        else:
            url = SEARCH_URL + urlencode({"q": target})
    else:
        url = browser_url(target or "https://www.google.com/")
    _launch_desktop([opener, url], "Couldn't open your default browser from this desktop session.")
    return {"message": "Sent to your default browser.", "url": url}


def launch_app(app):
    if app not in DESKTOP_APPS:
        raise ValueError("Choose Zen Browser, WezTerm, Settings, or Files.")
    name, desktop_id = DESKTOP_APPS[app]
    launcher = shutil.which("gtk-launch")
    if not launcher:
        raise ValueError(f"Couldn't open {name} because gtk-launch is unavailable.")
    _launch_desktop([launcher, desktop_id], f"Couldn't open {name} from this desktop session.", cwd=Path.home())
    return f"Opening {name}."


def _launch_desktop(argv, failure, *, cwd=None):
    process = subprocess.Popen(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True, cwd=cwd,
    )
    try:
        if process.wait(timeout=0.3):
            raise ValueError(failure)
    except subprocess.TimeoutExpired:
        # The desktop launcher may remain attached to the app it just started.
        threading.Thread(target=process.wait, daemon=True).start()


def command_args(target, admin):
    if not target or len(target) > 3000 or "\0" in target:
        raise ValueError("Enter a command of up to 3,000 characters.")
    try:
        argv = shlex.split(target)
    except ValueError as exc:
        raise ValueError("Check the command's quotes and try again.") from exc
    if argv and argv[0] == "sudo":
        argv.pop(0)
        admin = True
        if argv and argv[0] == "--":
            argv.pop(0)
    if not argv or not argv[0] or argv[0].startswith("-"):
        raise ValueError("Enter a command name. Use the administrator option in place of sudo flags.")
    executable = shutil.which(os.path.expanduser(argv[0]))
    if executable is None:
        raise ValueError(f"Command not found: {argv[0]}")
    argv[0] = str(Path(executable).absolute())
    if admin:
        pkexec = shutil.which("pkexec")
        if not pkexec:
            raise ValueError("pkexec is missing. Install PolicyKit to use the native administrator prompt.")
        argv = [pkexec, "--disable-internal-agent", "--keep-cwd", *argv]
    return argv, admin


def run_command(target, admin, cwd):
    argv, elevated = command_args(target, admin)
    output = bytearray()
    discarded = False
    timed_out = False
    deadline = None if elevated else time.monotonic() + COMMAND_TIMEOUT
    with subprocess.Popen(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        cwd=cwd, start_new_session=True,
    ) as process, selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = None if deadline is None else max(0, deadline - time.monotonic())
            if remaining == 0 or not selector.select(remaining):
                timed_out = True
                break
            chunk = os.read(process.stdout.fileno(), 4096)
            if not chunk:
                break
            space = OUTPUT_LIMIT - len(output)
            output.extend(chunk[:space])
            discarded |= len(chunk) > space
        try:
            remaining = None if deadline is None else max(0, deadline - time.monotonic())
            if timed_out:
                raise subprocess.TimeoutExpired(argv, COMMAND_TIMEOUT)
            code = process.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            code = process.wait()
            timed_out = True
    if timed_out:
        message = "Command stopped after 5 minutes."
    elif elevated and code in (126, 127):
        message = "Administrator authorization was canceled or the command failed to start."
    elif code == 0:
        message = "Command completed."
    else:
        message = f"Command exited with status {code}."
    return {
        "message": message, "exit_code": code,
        "output": output.decode("utf-8", errors="replace"),
        "truncated": discarded,
    }


def perform_action(data, cwd):
    kind = data.get("kind")
    target = data.get("target")
    if not isinstance(target, str):
        raise ValueError("Enter an action to run.")
    target = target.strip()
    if kind in ("open", "search"):
        return launch_browser(kind, target, data.get("site"))
    if kind == "command":
        return run_command(target, data.get("admin") is True, cwd)
    raise ValueError("Choose a browser or terminal action.")
