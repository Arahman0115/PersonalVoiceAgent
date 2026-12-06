"""Short-lived, explicitly requested navigation jobs for paired browser add-ons."""
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

YOUTUBE_ORIGINS = ("https://www.youtube.com", "https://youtube.com")
VIDEO_PLAY_ACTIONS = ("media_play", "video_play", "video_title_play")
VIDEO_PLAY_RESULTS = ("Playing the video.", "The video is already playing.", "Played the video.")


def browser_media_action(intent):
    if intent.extra != "tab_target":
        return intent.extra
    try:
        return json.loads(intent.value).get("action")
    except (ValueError, TypeError, AttributeError):
        return None


def browser_playback_confirmed(intent, message):
    return bool(intent and isinstance(message, str) and intent.action == "browser_follow" and
                browser_media_action(intent) in VIDEO_PLAY_ACTIONS and message.strip() in VIDEO_PLAY_RESULTS)


def activate_focused_fullscreen_button():
    executable = shutil.which("ydotool")
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    socket = os.environ.get("YDOTOOL_SOCKET") or str(Path(runtime) / ".ydotool_socket")
    if not executable or not Path(socket).is_socket():
        return False
    try:
        result = subprocess.run([executable, "key", "28:1", "28:0"],
                                env={**os.environ, "YDOTOOL_SOCKET": socket}, timeout=2,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def quiet_browser_result(intent, message):
    """Browser successes are silent; questions, informational replies and errors are not.

    Only match known action acknowledgements, not arbitrary text from webpages.
    The same policy is used by the native orb and web console.
    """
    if not intent or not isinstance(message, str):
        return False
    message = message.strip()
    if intent.action in ('browser_open', 'browser_search'):
        # Any website, not just YouTube. Match the locally generated acknowledgement.
        expected = 'Sent ' + ('a search for ' if intent.action == 'browser_search' else '') + intent.value + ' to your default browser.'
        return message == expected or message == 'Sent to your default browser.'
    if intent.action != 'browser_follow':
        return False
    action = intent.extra
    if action in ('video', 'video_title', 'result', 'link', 'label', 'tab_new'):
        return bool(re.fullmatch(r'Opened .+ in the browser\.|Opened (?:the |a )?video\.', message, re.S))
    if action in ('tab_switch', 'tab_previous', 'tab_next', 'tab_adjacent_previous'):
        return bool(re.fullmatch(r'Switched to .+\.', message, re.S))
    if action == 'tab_close':
        return message == 'Closed the active tab.'
    if action == 'tab_duplicate':
        return message == 'Opened the current page in a new tab.'
    if action in ('up', 'down'):
        return message in ('Scrolled up.', 'Scrolled down.', 'The page did not scroll further.')
    if action in ('back', 'forward'):
        return message in ('Requested the previous page.', 'Requested the next page in browser history.')
    if action == 'tab_all':
        counts = re.fullmatch(r'Completed (\d+) of (\d+) authorized tab actions\.', message)
        return bool(counts and int(counts[1]) == int(counts[2]) and int(counts[1]) > 0)
    action = browser_media_action(intent)
    if action in VIDEO_PLAY_ACTIONS:
        return message in VIDEO_PLAY_RESULTS
    if action == 'media_pause':
        return message == 'Paused the video.'
    if action in ('media_mute', 'media_unmute'):
        return message in ('Muted the video.', 'Unmuted the video.')
    if action in ('media_volume', 'media_volume_delta'):
        return bool(re.fullmatch(r'Video volume is (?:[0-9]|[1-9][0-9]|100) percent\.', message))
    if action in ('media_fullscreen', 'media_fullscreen_exit'):
        return message in ('Video is fullscreen.', 'Exited video fullscreen.', 'Video is already out of fullscreen.')
    if action in ('media_seek', 'media_restart'):
        return bool(re.fullmatch(
            r'Skipped (?:forward|backward) \d+ seconds\. Video position is now \d+ seconds\.|'
            r'Restarted the video\.|The video is already at the requested position\.', message))
    return False


class BrowserActions:
    def __init__(self):
        self.token = secrets.token_urlsafe(32)
        self.condition = threading.Condition()
        self.job = None
        self.active_origin = None
        self.active_seen = 0.0

    def live_origin(self):
        """Only use a recently reported, authorized active browser tab."""
        with self.condition:
            return self.active_origin if time.monotonic() - self.active_seen < 5 else None

    def foreground_origin(self, timeout=1.8):
        """Wait for the paired extension to report the active authorized tab."""
        with self.condition:
            if time.monotonic() - self.active_seen < 0.25:
                return self.active_origin
            previous = self.active_seen
            if self.condition.wait_for(lambda: self.active_seen > previous, timeout=timeout):
                return self.active_origin
            return None

    def authorize(self, header):
        return hmac.compare_digest(header or '', 'Bearer '+self.token)

    def request(self, action, value='', origin=None):
        timeout = 28 if action == 'video_title_play' else 20 if action == 'video_play' else 8
        job = {'id': secrets.token_hex(16), 'action': action, 'value': value,
               'origin': origin, 'expires': time.monotonic()+timeout, 'claimed': False, 'result': None}
        with self.condition:
            if self.job is not None:
                return 'Another browser action is in progress. Try again.'
            self.job = job
            try:
                while job['result'] is None and time.monotonic()<job['expires']:
                    self.condition.wait(max(0,job['expires']-time.monotonic()))
                if job['result'] is not None:
                    return job['result']
                if job['claimed']:
                    return 'The browser received the action, but I could not verify the result.'
                return 'No paired browser responded. Keep the JARVIS console open and enable tab management or voice navigation in the browser add-on.'
            finally:
                self.job = None

    def claim(self, origin, *, active_origin=None, browser_connected=False):
        with self.condition:
            if browser_connected is True:
                self.remember_origin(active_origin)
            job = self.job
            if not job or job['claimed'] or time.monotonic()>=job['expires']:
                return None
            if job['origin'] and job['origin'] != origin:
                return None
            if not isinstance(origin,str) or urlsplit(origin).scheme != 'https':
                # Paired console can service tab inventory and return permission errors
                # even if no authorized page is open. Page access is checked in the add-on.
                if browser_connected is not True or job['origin']:
                    return None
            job['claimed'] = True
            job['claimed_active_origin'] = self.active_origin if browser_connected else None
            return {k:job[k] for k in ('id','action','value')}

    def activate_fullscreen(self, id):
        with self.condition:
            job = self.job
            if (not job or job['id'] != id or not job['claimed'] or job['result'] is not None
                    or job['action'] not in ('media_fullscreen', 'media_fullscreen_exit')
                    or job.get('claimed_active_origin') not in YOUTUBE_ORIGINS
                    or self.live_origin() != job['claimed_active_origin']
                    or job.get('activated') or time.monotonic() >= job['expires']):
                return False
            job['activated'] = True
        return activate_focused_fullscreen_button()

    def remember_origin(self, origin):
        self.active_origin = origin if isinstance(origin, str) and origin.startswith('https://') and len(origin) <= 512 else None
        self.active_seen = time.monotonic()
        self.condition.notify_all()

    def finish(self, id, message, *, active_origin=False):
        with self.condition:
            job = self.job
            if job and job['id']==id and job['claimed'] and job['result'] is None and time.monotonic()<job['expires']:
                if active_origin is not False:
                    self.remember_origin(active_origin)
                job['result'] = message
                self.condition.notify_all()


BROWSER = BrowserActions()
