"""Resolve spoken song requests and hand them to the signed-in Spotify app."""
import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request

from web_search import OPENER, search_web


TRACK_ID = r"[0-9A-Za-z]{22}"
TRACK = re.compile(rf"(?:spotify:track:|https://open\.spotify\.com/(?:intl-[a-z-]+/)?(?:embed/)?track/)({TRACK_ID})(?:[?#][^\s]*)?")
LOG = logging.getLogger(__name__)
PREFIX = r"^(?:(?:hey[ ,.!:;-]+)?jarvis[ ,.!:;-]+)?(?:(?:can|could|would) you[ ,]+)?(?:please[ ,]+)?"
REQUEST = re.compile(PREFIX + r"play +(.{1,240})$", re.I)
OPEN_REQUEST = re.compile(PREFIX + r"(?:open|find|search for|look up) +(.{1,240})$", re.I)
SPOTIFY_FIRST = re.compile(PREFIX + r"(?:open|launch|start) (?:up )?spotify[ ,.!:;-]+(?:and (?:then )?)?(?:please )?play +(.{1,240})$", re.I)
OPEN_AND_PLAY = re.compile(PREFIX + r"(?:open|find|search for|look up) +(.{1,240}?)[ ,]+(?:and (?:then )?play (?:it|the song|the track))(?: for me)?$", re.I)
SERVICE = re.compile(r"\s+(?:on|in|using|from|via|through)\s+(?:my\s+)?spotify(?:\s+(?:app|desktop))?$", re.I)
HINDI_SPOTIFY = r"(?:spotify|स्प[ॉो]ट[िी]फ(?:ाई|ाइ))"
SPOTIFY_MENTION = re.compile(rf"(?<!\w){HINDI_SPOTIFY}(?!\w)", re.I)
HINDI_SERVICE = re.compile(
    rf"(?<!\S){HINDI_SPOTIFY}\s+(?:se(?=baj|chal)|(?:se|say|said|pe|p\.?|par|से|पे|पर)(?=\s|$))", re.I,
)
HINDI_PLAY = r"(?:baj(?:aao|ao|aa?\s*do)|chal(?:aao|ao|aa?\s*do)|बजा(?:ओ|\s+दो|\s+दीजिए)|चला(?:ओ|\s+दो|\s+दीजिए)|चलाइए|(?:प्ले|play)\s+(?:करो|karo))"
HINDI_PLAY_UNCLEAR = rf"(?:{HINDI_PLAY}|baj(?:aa?)?|बजा?)"
DEVANAGARI = re.compile(r"[\u0900-\u097f]")
OTHER_PLAY = re.compile(r"^(?:chess|a game|a role|(?:this|that|the) (?:video|clip|recording|game))\b", re.I)
LABEL = re.compile(r"^(.+?)\s+[-–—]\s+(?:song(?: and lyrics)? by|track by)\s+(.+)$", re.I)
PLAYER = "org.mpris.MediaPlayer2.Player"
PLAYING = re.compile(r"'PlaybackStatus':\s*<'Playing'>")
DATA = Path(__file__).resolve().parent / "data"
CLI_HOME = DATA / "spotify-player"
CLI_AUTH = CLI_HOME / "authorized"


def clean_play_query(query):
    query = re.sub(r"(?:[ ,]+(?:please|for me))+$", "", query.strip(), flags=re.I).strip()
    query = re.sub(r"^me +", "", query, flags=re.I)
    return re.sub(r"^(?:the\s+)?(?:song|track)\s+(?:called\s+|named\s+)?", "", query, flags=re.I).strip()


def spotify_request(text):
    if not isinstance(text, str):
        return None
    match = REQUEST.fullmatch(" ".join(text.split()).rstrip("?!.,"))
    if not match:
        return None
    raw_query = match[1]
    query = clean_play_query(raw_query)
    explicit = SERVICE.search(query)
    target = SERVICE.sub("", query).strip()
    if not target or re.search(r"\s+(?:on|in)\s+(?:youtube|soundcloud|apple music)\b", target, re.I):
        return None
    if explicit or TRACK.fullmatch(target) or re.search(r"\s+by\s+\S", target, re.I) or re.match(r"^(?:me +)?(?:the +)?(?:song|track) +", raw_query, re.I):
        return clean_play_query(target) or None
    return target if len(target.split()) <= 7 and not OTHER_PLAY.match(target) else None


def spotify_open_request(text):
    if not isinstance(text, str):
        return None
    match = OPEN_REQUEST.fullmatch(" ".join(text.split()).rstrip("?!.,"))
    if not match:
        return None
    target = re.sub(r"\s+please$", "", match[1], flags=re.I)
    if not SERVICE.search(target) and not TRACK.fullmatch(target):
        return None
    target = SERVICE.sub("", target).strip()
    return re.sub(r"^(?:the\s+)?song\s+", "", target, flags=re.I).strip() or None


def hindi_spotify_request(text):
    text = " ".join(text.split()).rstrip("?!.,।")
    text = re.sub(PREFIX, "", text, count=1, flags=re.I)
    text = re.sub(r"^(?:जार्विस|जारविस|जर्विस)[ ,।:]+", "", text)
    if re.search(r"youtube|यूट्यूब|soundcloud|apple music|\b(?:mat|don't|do not)\b|(?:^|\s)(?:मत|नहीं)(?:\s|$)", text, re.I):
        return None
    # Prefer the command clause if the recognizer also picked up a separate fragment.
    command = re.split(rf"[.!?।]\s+(?={HINDI_SPOTIFY}\s)", text, maxsplit=1, flags=re.I)[-1]
    explicit = bool(SPOTIFY_MENTION.search(command))
    query = " ".join(HINDI_SERVICE.sub(" ", SERVICE.sub("", command)).split()).strip(" ,।")
    query = re.sub(r"^(?:please|प्ली[ज़ज]|mujhe|मुझे)\s+", "", query, flags=re.I)
    query = re.sub(r"\s+(?:please|प्ली[ज़ज])$", "", query, flags=re.I)
    verb = HINDI_PLAY_UNCLEAR if explicit else HINDI_PLAY
    match = (re.fullmatch(rf"{verb}\s+(.{{1,240}})", query, re.I) or
             re.fullmatch(rf"(.{{1,240}}?)[ ,]+{verb}(?:\s+na|\s+ना)?", query, re.I))
    if match is None:
        return None
    target = re.sub(r"\s+(?:gaana|gana|गाना|गीत)$", "", match[1], flags=re.I).strip(" ,.।\"“”")
    return target or None


def parse_spotify_request(text):
    if not isinstance(text, str):
        return None
    text = " ".join(text.split()).rstrip("?!.,।")
    if query := hindi_spotify_request(text):
        return "play", canonical_song_query(query)
    if match := SPOTIFY_FIRST.fullmatch(text):
        query = clean_play_query(SERVICE.sub("", clean_play_query(match[1])))
        if query and not re.search(r"\s+(?:on|in)\s+(?:youtube|soundcloud|apple music)\b", query, re.I):
            return "play", canonical_song_query(query)
    if match := OPEN_AND_PLAY.fullmatch(text):
        target = clean_play_query(match[1])
        if SERVICE.search(target) or TRACK.fullmatch(target):
            query = clean_play_query(SERVICE.sub("", target))
            if query:
                return "play", canonical_song_query(query)
    query = spotify_request(text)
    if query:
        return ("play", canonical_song_query(query))
    query = spotify_open_request(text)
    return ("open", canonical_song_query(query)) if query else None


def normalized(text):
    folded = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(
        c if c.isalnum() or (DEVANAGARI.fullmatch(c) and unicodedata.category(c).startswith("M"))
        else "" if unicodedata.category(c).startswith("M") else " "
        for c in folded
    ).split())


def canonical_song_query(query):
    """Correct known speech-to-text variants of catalog titles and artists."""
    parts = re.split(r"\s+by\s+", query, maxsplit=1, flags=re.I)
    if normalized(parts[0]) in {
        "koi se", "koi si", "koi see", "koi said", "koi c", "koisi", "koe say",
        "goi c", "coe c", "cohesi", "कोई सी", "कोई से",
    }:
        artist = parts[1] if len(parts) == 2 else "Afsana Khan"
        return f"Koi Si by {artist}"
    # A spoken 'David' can also be a real artist; constrain this alias to a
    # verified d4vd title instead of globally rewriting every David request.
    if (len(parts) == 2 and normalized(parts[0]) == "my house is not a home"
            and normalized(parts[1]) in {"david", "d 4 v d", "d four v d", "d4vd"}):
        return f"{parts[0]} by d4vd"
    return query


@lru_cache(maxsize=128)
def romanized_hindi(text):
    if not DEVANAGARI.search(text) or not (transliterator := shutil.which("uconv")):
        return text
    try:
        result = subprocess.run(
            [transliterator, "-x", "Devanagari-Latin; Latin-ASCII"],
            input=text, capture_output=True, text=True, check=True, timeout=1,
        )
        return result.stdout.replace("'", "").strip() or text
    except (OSError, subprocess.SubprocessError):
        return text


def match_forms(text):
    """Retain original text and the Latin portion of bilingual catalog labels."""
    full = normalized(text)
    forms = {full} if full else set()
    if DEVANAGARI.search(full):
        forms.add(normalized(romanized_hindi(text)))
    latin = " ".join(re.findall(r"[a-z0-9]+", full))
    if latin and any(c.isalpha() and not c.isascii() for c in full):
        forms.add(latin)
    return forms


def match_score(requested, candidate, *, compact=False):
    scores = []
    for left in match_forms(requested):
        for right in match_forms(candidate):
            scores.append(SequenceMatcher(None, left, right).ratio())
            # Artist stylizations often join words (ISYOURGOD vs is your god).
            if compact and min(len(left.replace(" ", "")), len(right.replace(" ", ""))) >= 6:
                scores.append(SequenceMatcher(None, left.replace(" ", ""), right.replace(" ", "")).ratio())
    return max(scores, default=0)


def track_match(query, results):
    requested = re.split(r"\s+by\s+", query, maxsplit=1, flags=re.I)
    title = normalized(requested[0])
    artist = normalized(requested[1]) if len(requested) > 1 else ""
    hits = []
    for result in results:
        link = TRACK.fullmatch(result["url"])
        if not link:
            continue
        label = re.sub(r"\s*[|·]\s*Spotify\s*$", "", result["title"], flags=re.I)
        match = LABEL.fullmatch(label)
        if match:
            name, performer = match.groups()
        else:
            name, _, performer = label.partition(" - ")
        title_score = match_score(title, name)
        artist_score = match_score(artist, performer, compact=True) if artist else 1
        # Do not treat an unrequested remix/live/sped-up version as the original.
        version = re.compile(r"\b(?:remix|sped up|slowed|instrumental|karaoke|live|acoustic|nightcore)\b")
        if set(version.findall(normalized(name))) - set(version.findall(title)):
            continue
        if title_score >= (0.84 if artist else 1) and artist_score >= 0.8:
            hits.append((title_score + artist_score, link[1], name, performer))
    hits.sort(key=lambda item: item[0], reverse=True)
    if not hits:
        return None
    _, track, name, performer = hits[0]
    if not artist and any(normalized(other_artist) != normalized(performer) for _, _, _, other_artist in hits[1:]):
        return None
    if artist and any(other_track != track and normalized(other_artist) != normalized(performer)
                      and hits[0][0] - score < 0.04 for score, other_track, _, other_artist in hits[1:]):
        return None
    return track, f"{name} by {performer}" if performer else name


def catalog_match(query):
    """Resolve a title and artist using the public ListenBrainz catalog mapping."""
    parts = re.split(r"\s+by\s+", query, maxsplit=1, flags=re.I)
    if len(parts) != 2:
        return None
    title, artist = parts
    request = Request(
        "https://labs.api.listenbrainz.org/spotify-id-from-metadata/json",
        data=json.dumps([{"artist_name": artist, "track_name": title, "release_name": ""}]).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "JARVIS desktop assistant"},
    )
    try:
        with OPENER.open(request, timeout=4) as response:
            rows = json.loads(response.read(32_768))
        for row in rows:
            for track in row.get("spotify_track_ids", []):
                if isinstance(track, str) and re.fullmatch(TRACK_ID, track):
                    return track, f"{title} by {artist}"
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return None


def cli_args():
    bundled = DATA / "bin" / "spotify_player"
    executable = str(bundled) if bundled.is_file() else shutil.which("spotify_player")
    if not executable:
        return []
    return [executable, "--config-folder", str(CLI_HOME / "config"), "--cache-folder", str(CLI_HOME / "cache"),
            "-o", "enable_streaming=Never", "-o", "client_port=17894"]


def authenticate_spotify():
    command = cli_args()
    if not command:
        raise SystemExit("Install spotify_player or place the binary in data/bin/spotify_player.")
    for name in ("config", "cache"):
        (CLI_HOME / name).mkdir(parents=True, mode=0o700, exist_ok=True)
    result = subprocess.run([*command, "authenticate"])
    if result.returncode == 0:
        CLI_AUTH.touch(mode=0o600)
    return result.returncode


def cli_call(command, *args, timeout=12):
    try:
        result = subprocess.run([*command, *args], stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=timeout)
        if result.returncode == 0:
            return result.stdout
        detail = (result.stderr or result.stdout or "no error details").strip()
        # Keep useful error messages without dumping credentials or long tokens.
        detail = re.sub(r"(?i)\bBearer\s+[^\s,;]+", "Bearer [redacted]", detail)
        detail = re.sub(r"(?i)(?:access_token|refresh_token|client_secret|authorization|password|code)[\"']?\s*[:=]\s*[^\s,;]+", "[redacted credential]", detail)
        detail = re.sub(r"https?://[^\s\"']+", "[URL redacted]", detail)
        detail = re.sub(r"[A-Za-z0-9_+/=.-]{40,}", "[redacted]", detail)
        LOG.warning("spotify_player %s failed (exit %s): %s", args[0], result.returncode, " ".join(detail.split())[:500])
    except (OSError, subprocess.TimeoutExpired) as exc:
        LOG.warning("spotify_player %s failed (%s)", args[0], type(exc).__name__)
    return None


def cli_track_results(items):
    return [
        {"url": f"https://open.spotify.com/track/{item['id']}",
         "title": f"{item['name']} - song and lyrics by {artist['name']}"}
        for item in items if isinstance(item, dict) and item.get("id") and item.get("name")
        for artist in item.get("artists", []) if isinstance(artist, dict) and artist.get("name")
    ]


def cli_match(command, query, active=lambda: True):
    parts = re.split(r"\s+by\s+", query, maxsplit=1, flags=re.I)
    terms = " ".join(parts)

    def search(terms):
        try:
            results = json.loads(cli_call(command, "search", "--", terms) or "{}")
            tracks = cli_track_results(results.get("tracks", []))
            match = track_match(query, tracks)
            LOG.warning("Spotify search: %r returned %d artist/track candidates; match=%r", terms, len(tracks), match)
            return match
        except (AttributeError, KeyError, TypeError, ValueError):
            return None

    match = search(terms)
    if match or not active():
        return match
    romanized = romanized_hindi(terms)
    if romanized != terms:
        match = search(romanized)
        if match or not active():
            return match
    # A misspelled artist can prevent Spotify from finding any tracks at all.
    # Relax the search, not the validation: still compare the original artist.
    if len(parts) == 2:
        match = search(parts[0])
        if match or not active():
            return match
    try:
        item = json.loads(cli_call(command, "get", "item", "track", "--name=" + terms) or "{}")
        match = track_match(query, cli_track_results([item]))
        LOG.warning("Spotify track lookup: %r; match=%r", terms, match)
        return match
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def cli_state(command, *args, timeout=5):
    try:
        result = cli_call(command, *args, timeout=timeout)
        return json.loads(result) if result is not None else None
    except (TypeError, ValueError):
        return None


def cli_playing(command, track):
    state = cli_state(command, "get", "key", "playback")
    if not isinstance(state, dict):
        return False
    item = state.get("item")
    return state.get("is_playing") is True and isinstance(item, dict) and item.get("id") == track


def await_cli_track(command, track, active):
    # Spotify Connect may report the old track immediately after a successful start.
    for attempt in range(3):
        if not active():
            return False
        if cli_playing(command, track):
            return True
        if attempt < 2:
            time.sleep(0.5)
    return False


def cli_devices(command):
    state = cli_state(command, "get", "key", "devices", timeout=8)
    if isinstance(state, dict):
        state = state.get("devices")
    return [d for d in state if isinstance(d, dict) and isinstance(d.get("id"), str)
            and d["id"] and not d.get("is_restricted")] if isinstance(state, list) else []


def choose_device(devices, preferred=""):
    if preferred:
        matches = [d for d in devices if d.get("id") == preferred or
                   str(d.get("name", "")).casefold() == preferred.casefold()]
    else:
        if any(d.get("is_active") for d in devices):
            return None  # Never silently transfer an active session to another device.
        matches = [d for d in devices if str(d.get("type", "")).casefold() == "computer"]
    return matches[0] if len(matches) == 1 else None


def connect_device(command, device):
    return cli_call(command, "connect", "--id", device["id"]) is not None


def spotify_bus(method, *args):
    gdbus = shutil.which("gdbus")
    if not gdbus:
        return None
    try:
        result = subprocess.run(
            [gdbus, "call", "--session", "--timeout", "1", "--dest", "org.mpris.MediaPlayer2.spotify",
             "--object-path", "/org/mpris/MediaPlayer2", "--method", method, *args],
            capture_output=True, text=True, timeout=1.5,
        )
        return result.stdout if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def await_track(track, active, seconds):
    deadline = time.monotonic() + seconds
    sent_play = False
    marker = re.compile(rf"(?:/com/spotify/track/|spotify:track:|https://open\.spotify\.com/track/){track}\b")
    while active() and time.monotonic() < deadline:
        status = spotify_bus("org.freedesktop.DBus.Properties.GetAll", PLAYER)
        if status and marker.search(status):
            if PLAYING.search(status):
                return True
            if not sent_play and active():
                sent_play = spotify_bus(f"{PLAYER}.Play") is not None
        time.sleep(0.2)
    return False


def launch_spotify(uri):
    desktop = shutil.which("spotify")
    opener = shutil.which("xdg-open")
    gtk_launch = shutil.which("gtk-launch")
    commands = []
    if desktop and gtk_launch:
        commands.append([gtk_launch, "spotify", uri])
    if desktop:
        commands.append([desktop, f"--uri={uri}"])
    if opener:
        commands.append([opener, uri])
    flatpak = shutil.which("flatpak")
    if flatpak:
        commands.append([flatpak, "run", "com.spotify.Client", uri])
    for command in commands:
        try:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, start_new_session=True)
            if process.wait(timeout=0.5) == 0:
                return True
        except subprocess.TimeoutExpired:
            threading.Thread(target=process.wait, daemon=True).start()
            return True
        except OSError:
            continue
    return False


def play_spotify(query, active=lambda: True, *, open_only=False):
    """Return the outcome and whether the native orb should pause its microphone."""
    command = cli_args() if CLI_AUTH.is_file() else []
    if not active():
        return "", False
    query = canonical_song_query(clean_play_query(SERVICE.sub("", clean_play_query(query))))
    direct = TRACK.fullmatch(query)
    if direct:
        track, label = direct[1], "the requested track"
    else:
        match = cli_match(command, query, active) if command else None
        if not match and active():
            try:
                match = track_match(query, search_web(f"{query} site:open.spotify.com/track"))
            except (OSError, ValueError, KeyError, AttributeError, TypeError):
                pass
        if not active():
            return "", False
        if not match:
            match = catalog_match(query)
        if not match:
            if not active():
                return "", False
            if launch_spotify("spotify:search:" + quote(query, safe="")):
                return f"I sent Spotify a search request for {query}, but couldn't verify that it opened or played a song.", False
            return "I couldn't verify a track match. Try the song title with the artist's name.", False
        track, label = match
    if not active():
        return "", False
    uri = f"spotify:track:{track}"
    if open_only:
        if launch_spotify(uri):
            return f"I sent Spotify a request to open {label}. I can't verify that the app navigated to it.", False
        return "I couldn't open the Spotify desktop app.", False
    if command:
        preferred = os.getenv("JARVIS_SPOTIFY_DEVICE", "").strip()
        if preferred:
            device = choose_device(cli_devices(command), preferred)
            if not active():
                return "", False
            if not device:
                return f"I couldn't find the configured Spotify device {preferred}. Open Spotify on that device and try again.", False
            if not device.get("is_active") and not connect_device(command, device):
                return f"I couldn't connect to {preferred}.", False
        if not active():
            return "", False
        accepted = cli_call(command, "playback", "start", "track", "--id", track) is not None
        if accepted and await_cli_track(command, track, active):
            return f"Playing {label} on Spotify.", True
        if not active():
            return "", False
        # If Spotify has no active device, try the one unambiguous computer.
        # Do not move an existing phone/speaker session to the desktop.
        devices = cli_devices(command)
        if not active():
            return "", False
        device = choose_device(devices) if not preferred else None
        if device and connect_device(command, device) and active():
            accepted = cli_call(command, "playback", "start", "track", "--id", track) is not None or accepted
            if accepted and await_cli_track(command, track, active):
                return f"Playing {label} on Spotify.", True
        if not active():
            return "", False
        if accepted or preferred or any(d.get("is_active") for d in devices):
            return f"I couldn't confirm {label} is playing on Spotify. Check the active Spotify device and try again.", accepted

    opened = spotify_bus(f"{PLAYER}.OpenUri", uri) is not None
    if opened and await_track(track, active, 2):
        return f"Playing {label} on Spotify.", True
    if not active():
        return "", False
    launched = launch_spotify(uri)
    if launched and await_track(track, active, 4):
        return f"Playing {label} on Spotify.", True
    if not active():
        return "", False
    if opened or launched:
        return f"I sent {label} to Spotify, but couldn't confirm it opened or started playing. Check the Spotify device or run ./run.sh --spotify-status.", False
    return "I couldn't open the Spotify desktop app.", False


def spotify_status():
    command = cli_args()
    print("Spotify CLI:", "available" if command else "not installed")
    print("JARVIS authorization marker:", "present" if CLI_AUTH.is_file() else "missing (run ./run.sh --spotify-auth)")
    print("Desktop MPRIS:", "responding" if spotify_bus("org.freedesktop.DBus.Properties.GetAll", PLAYER) else "not responding")
    if command and CLI_AUTH.is_file():
        devices = cli_devices(command)
        print("Connect devices:")
        for device in devices:
            print(f"  {device.get('name', 'Unnamed')} ({device.get('type', '?')})" + (" [active]" if device.get("is_active") else ""))
        if not devices:
            print("  None available, or authentication/API request failed. Open Spotify and check your account.")
        state = cli_state(command, "get", "key", "playback")
        if isinstance(state, dict):
            item = state.get("item") or {}
            print("Playback:", "playing" if state.get("is_playing") else "not playing", item.get("name", ""))
        else:
            print("Playback: unavailable")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("status")
    for action in ("play", "open"):
        sub.add_parser(action).add_argument("query", nargs="+")
    args = parser.parse_args()
    if args.action == "status":
        spotify_status()
    else:
        message, _ = play_spotify(" ".join(args.query), open_only=args.action == "open")
        print(message)
