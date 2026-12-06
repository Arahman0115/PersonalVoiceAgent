"""Explicit local personal-assistant tools, independent of the chat model."""
import argparse
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from calendar_commands import parse_event, DATE_RE, TIME_RE
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from dataclasses import dataclass

from desktop import launch_app, launch_browser
from browser_actions import BROWSER

ROOT = Path(__file__).resolve().parent
MODEL = os.getenv('JARVIS_EMBED_MODEL', 'nomic-embed-text')
EXTENSIONS = {'.txt', '.md', '.rst', '.csv', '.pdf', '.docx'}
MAX_FILE = 5_000_000
MAX_FILES = 300
MAX_CHUNKS = 32
SKIP = {'.git', 'node_modules', 'data', 'models', '__pycache__', 'credentials', 'secrets', 'private'}
SECRET = re.compile(r'(^|[_. -])(secret|secrets|credentials?|passwords?|tokens?|api[_-]?keys?|oauth)([_. -]|$)', re.I)
SITES = {'youtube': 'https://www.youtube.com/', 'reddit': 'https://www.reddit.com/',
         'github': 'https://github.com/', 'wikipedia': 'https://www.wikipedia.org/',
         'gmail': 'https://mail.google.com/', 'google calendar': 'https://calendar.google.com/',
         'google': 'https://www.google.com/', 'twitch': 'https://www.twitch.tv/',
         'netflix': 'https://www.netflix.com/', 'amazon': 'https://www.amazon.com/'}


@dataclass(frozen=True)
class Intent:
    action: str
    value: str = ''
    extra: str = ''


@dataclass(frozen=True)
class Result:
    text: str
    evidence: object = None


def browser_media_intent(phrase, contextual=False):
    """Explicit video controls, or short controls on a live authorized browser tab."""
    s = phrase.strip().replace('’', "'").rstrip('?!., ')
    s = re.sub(r'\byou tube\b', 'youtube', s, flags=re.I)
    s = re.sub(r"\b(youtube|video|player|browser)'s\b", r'\1', s, flags=re.I)
    s = re.sub(r'^(?:hey[ ,]+)?jarvis[ ,:]+', '', s, flags=re.I)
    s = re.sub(r'^(?:please\s+|(?:can|could|would|will) you\s+(?:please\s+)?)', '', s, flags=re.I)
    s = re.sub(r'\s+please$', '', s, flags=re.I)
    if re.search(r'\b(?:spotify|song|music|track|system volume|microphone|(?:computer|desktop|speaker|master|system) (?:volume|sound|audio))\b', s, re.I):
        return None
    explicit = bool(re.search(r'\b(?:video|youtube|browser|webpage|page|player|playback)\b', s, re.I))
    s = re.sub(r'\s+(?:on|in) (?:(?:the|my|this|current) )?(?:youtube(?: video)?|browser|video(?: player)?|webpage|page)$', '', s, flags=re.I)
    # Normalize natural multiword targets before interpreting direction or numbers.
    s = re.sub(r'\b(volume|sound|audio) (?:of|for) (?:(?:the|this|current|my) )?(?:youtube(?: video)?|video(?: player)?|browser|player)\b', r'video \1', s, flags=re.I)
    s = re.sub(r'\byoutube video (volume|sound|audio)\b', r'video \1', s, flags=re.I)
    s = re.sub(r'^(turn|bring) (up|down) (?:(?:the|this|current|my) )?(?:youtube(?: video)?|video)(?=\s|$)', r'\1 \2 video volume', s, flags=re.I) if not re.search(r'\b(?:volume|sound|audio)\b',s,re.I) else s
    s = re.sub(r'^(turn|bring) (?:(?:the|this|current|my) )?(?:youtube(?: video)?|video) (up|down)(?=\s|$)', r'\1 video volume \2', s, flags=re.I)
    def match(pattern): return re.fullmatch(pattern, s, re.I)
    # Fullscreen is an explicit video action; no prior conversation is required.
    fs = r'full[ -]?screen'
    if re.search(rf'\b{fs}(?: mode)?$', s, re.I):
        s = re.sub(r'^(?:no[,\s]+)?(?:you change[,\s]+)?you (?=make|put|set)', '', s, flags=re.I)
    video = r'(?:(?:the|this|current|my) )?(?:youtube(?: video)?|video(?: player)?|player|it)'
    if match(rf'(?:exit|leave|quit|close|disable|turn off) (?:the )?(?:video )?{fs}(?: mode)?|(?:exit|leave|take) {video} (?:out of )?{fs}(?: mode)?|(?:minimi[sz]e|unfullscreen) {video}|unfullscreen'):
        return Intent('browser_follow', '', 'media_fullscreen_exit')
    if match(rf'{fs}(?: {video})?|(?:enter|enable|go|switch to|turn on) (?:the )?(?:video )?{fs}(?: mode)?|(?:make|put|show|play|watch|set) {video} (?:in |to )?{fs}(?: mode)?'):
        return Intent('browser_follow', '', 'media_fullscreen')
    # Seeking is unambiguous even if this conversation did not open the tab.
    # "Go forward" alone remains browser history navigation.
    seek = re.fullmatch(r'(fast[ -]?forward|rewind|skip (?:ahead|forwards?|back(?:wards?)?)|seek (?:ahead|forwards?|back(?:wards?)?)|jump (?:ahead|forwards?|back(?:wards?)?)|go (?:ahead|forwards?|back(?:wards?)?)|(?:skip|advance)(?=\s))'
                        r'(?: (?:the |this |current )?video)?(?: (?:it )?(?:by |about )?)?(?:\s*(\d+(?:\.\d+)?|[a-z]+(?:[ -][a-z]+){0,3})\s*(seconds?|secs?|minutes?|mins?))?(?: (?:in|on) (?:the |this )?video)?', s, re.I)
    if seek and (seek[2] or not seek[1].lower().startswith('go ')):
        amount = (seek[2] or '10').lower().replace('-', ' ')
        numbers = dict(zip('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(),range(20)))
        numbers.update(dict(zip('twenty thirty forty fifty sixty seventy eighty ninety'.split(),range(20,100,10))))
        if re.fullmatch(r'\d+(?:\.\d+)?',amount): n=float(amount)
        elif amount in ('a','an','one'): n=1
        elif amount in ('half','half a','half an'): n=.5
        elif amount in numbers: n=numbers[amount]
        elif amount == 'one hundred': n=100
        else:
            parts=amount.split()
            n=numbers[parts[0]]+numbers[parts[1]] if len(parts)==2 and numbers.get(parts[0],0) in range(20,100,10) and numbers.get(parts[1],0) in range(1,10) else None
        if n is None or not 0 < n <= 3600:
            return Intent('browser_follow','','media_seek_help')
        n=min(n*(60 if (seek[3] or '').lower().startswith('min') else 1),3600)
        if 'back' in seek[1].lower() or seek[1].lower()=='rewind': n=-n
        return Intent('browser_follow',format(n,'g'),'media_seek')
    # A volume request with an explicit volume noun can target the active
    # authorized tab even if JARVIS did not open it in this conversation.
    words = dict(zip('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(), range(20)))
    words.update(dict(zip('twenty thirty forty fifty sixty seventy eighty ninety'.split(), range(20,100,10))))
    words.update({'hundred':100,'one hundred':100,'half':50,'full':100})
    def volume_number(raw):
        raw = re.sub(r'\s*(?:%|percent|per cent|percentage points?)$', '', raw.strip().lower()).strip().replace('-', ' ')
        if raw.isdigit(): return int(raw)
        if raw in words: return words[raw]
        parts=raw.split()
        if len(parts)==2 and words.get(parts[0],0) in range(20,100,10) and words.get(parts[1],0) in range(1,10):
            return words[parts[0]]+words[parts[1]]
        return -1
    noun = r'(?:(?:the|this|current|my) )?(?:(?:video|player|youtube|browser|playback) )?(?:volume|sound|audio)'
    target = rf'(?:{noun}|it)' if contextual or explicit else noun
    if match(rf"(?:what(?: is|'s)|how high is|tell me|check|show me) (?:{noun})|(?:what(?: is|'s) (?:the |my )?current (?:video |youtube )?volume)"):
        return Intent('browser_follow','','media_volume_status')
    if m := match(rf'(?:set|turn|change|put|raise|lower|increase|decrease) (?:{target})(?: (?:up|down))? to (.+)|(?:turn|bring) (?:up|down) (?:{target}) to (.+)|(?:{noun}) (?:to|at) (.+)'):
        n=volume_number(next(v for v in m.groups() if v is not None))
        return Intent('browser_follow',str(n),'media_volume') if 0 <= n <= 100 else Intent('browser_follow','','media_volume_help')
    for direction, verbs, adjective, sign in [('up','increase|raise|boost','louder',1),('down','decrease|lower|reduce','quieter|softer',-1)]:
        patterns = rf'(?:(?:turn|bring) {target} {direction}|(?:turn|bring) {direction} {target}|(?:{verbs}) {target}|{noun} {direction}|make (?:{noun}|(?:the |this )?video|youtube) (?:{adjective}))'
        if contextual or explicit:
            patterns = rf'(?:{patterns}|make it (?:{adjective})|turn {direction})'
        if m := match(rf'{patterns}(?: (?:by )?(.+))?'):
            raw=m[1]
            n=10 if not raw or raw.lower() in ('a bit','a little','a little bit','slightly','some more','more') else volume_number(raw)
            return Intent('browser_follow',str(sign*n),'media_volume_delta') if 0 < n <= 100 else Intent('browser_follow','','media_volume_help')
    if not (explicit or contextual):
        return None
    if m := match(r'(play|resume|pause|stop) (?:the |this |current )?(?:video|playback|player)|(?:play|resume|pause|stop)(?: it)?|(?:continue|start) (?:playing|playback)(?: the video)?'):
        action = s.split()[0].lower()
        return Intent('browser_follow', '', 'media_play' if action in ('play','resume','continue','start') else 'media_pause')
    if match(r'(?:mute|unmute)(?: (?:the |this |current )?(?:video|sound|audio|player|volume|it))?'):
        return Intent('browser_follow', '', 'media_unmute' if s.lower().startswith('unmute') else 'media_mute')
    if match(r'(?:restart|start over)(?: (?:the |this )?video)?'):
        return Intent('browser_follow','','media_restart')
    return None


def scroll_direction(text):
    """An explicit standalone scroll command, not a report of manual scrolling."""
    if not isinstance(text, str):
        return None
    s = text.strip().rstrip('?!., ').replace('’', "'")
    s = re.sub(r'^(?:hey[ ,]+)?jarvis[ ,:]+', '', s, flags=re.I)
    s = re.sub(r'^(?:please\s+|(?:can|could|would|will) you\s+(?:please\s+)?)', '', s, flags=re.I)
    s = re.sub(r'\s+please$', '', s, flags=re.I)
    m = re.fullmatch(r'scroll\s*(?:(?:the |this |my )?(?:current )?(?:web\s?page|page|screen)\s+)?(?:back\s+)?(up|down|forwards?|backwards?|back)(?:\s+(?:the |this |my )?(?:current )?(?:web\s?page|page|screen))?(?:\s+(?:a bit|a little(?: bit)?|one page|some more|more|a page))?', s, re.I)
    if m:
        return 'down' if m[1].lower() in ('down', 'forward', 'forwards') else 'up'
    return None


APP_ALIASES = {
    'zen': 'zen',
    'zen browser': 'zen',
    'wezterm': 'wezterm',
    'wez term': 'wezterm',
    'wes term': 'wezterm',
    'west term': 'wezterm',
    'wezterm terminal': 'wezterm',
    'wez term terminal': 'wezterm',
    'settings': 'settings',
    'system settings': 'settings',
    'gnome settings': 'settings',
    'files': 'files',
    'file manager': 'files',
    'nautilus': 'files',
}


def parse_intent(text):
    if not isinstance(text, str) or not 0 < len(text) <= 3000:
        return None
    s = text.strip().replace('’', "'").rstrip('?!., ')
    s = re.sub(r'\byou tube\b', 'youtube', s, flags=re.I)
    s = re.sub(r'^(?:hey[ ,]+)?jarvis[ ,:]+', '', s, flags=re.I)
    s = re.sub(r'^(?:please\s+|(?:can|could|would|will) you\s+(?:please\s+)?)', '', s, flags=re.I)
    s = re.sub(r'\s+please$', '', s, flags=re.I)
    def match(pattern):
        return re.fullmatch(pattern, s, re.I)
    if m := match(r'(?:open(?: up)?\s*|(?:launch|start|bring up|pull up)\s+)(?:the |my )?(.+?)(?: app)?'):
        if app := APP_ALIASES.get(' '.join(m[1].casefold().split())):
            return Intent('desktop_app', app)
    if match(r'(?:confirm|yes,? confirm|yes,? (?:add|create|save) (?:it|the event)) (?:the )?calendar event') or match(r'(?:confirm|approve) calendar(?: event)?'):
        return Intent('calendar_confirm')
    if match(r'cancel (?:the )?(?:calendar event|calendar reminder|calendar request)'):
        return Intent('calendar_cancel')
    if re.search(r'\bcalendar\b', s, re.I) and re.match(r'^(?:add|create|schedule|set(?: up)?|put|make|remind me)\b', s, re.I):
        payload = re.sub(r'^(?:add|create|schedule|set(?: up)?|put|make|remind me)\s+', '', s, flags=re.I)
        return Intent('calendar_create', payload)
    if m := match(r'remember (?:that )?(.+)'):
        return Intent('remember', m[1])
    if match(r'(?:what do you remember(?: about me)?|(?:list|show)(?: me)? (?:my |your )?(?:saved )?memor(?:y|ies))'):
        return Intent('memories')
    if m := match(r'forget (?:memory )?(?:number |#)?(\d+)'):
        return Intent('forget', m[1])
    if m := match(r'forget (?:that )?(.+)'):
        return Intent('forget_text', m[1])
    if m := match(r'remind me in (\d+|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|sixty) (seconds?|minutes?|hours?|days?) (?:to |that |about )?(.+)'):
        return Intent('remind', m[3], m[1].lower()+' '+m[2].lower())
    if m := match(r'remind me to (.+) in (\d+|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|sixty) (seconds?|minutes?|hours?|days?)'):
        return Intent('remind', m[1], m[2].lower()+' '+m[3].lower())
    if match(r'remind me .+'):
        return Intent('reminder_help')
    if match(r'(?:list|show|what are)(?: me)? (?:my )?(?:pending )?reminders'):
        return Intent('reminders')
    if m := match(r'(?:cancel|delete) reminder (?:number |#)?(\d+)'):
        return Intent('cancel', m[1])
    if m := match(r'(?:notify|tell|let) me (?:know )?when (?:the file )?(.+?) (?:exists|appears|is created)'):
        return Intent('watch', m[1])
    if m := match(r'(?:index|scan) (?:the )?(?:folder |directory |files in )?(.+)'):
        return Intent('index', m[1])
    if m := match(r'(?:find|search(?: for)?|look for) (?:in )?(?:my |local )?(?:files|documents)(?: for| about| containing| related to| on)? (.+)'):
        return Intent('files', m[1])
    if m := match(r'find (?:my |a |the )?(?:file|document|pdf) (?:about|on|containing|related to|called|named) (.+)'):
        return Intent('files', m[1])
    if match(r'(?:clear|delete) (?:my |the )?file index'):
        return Intent('clear_index')
    if match(r'(?:summarize|summarise|read|check|show|list)(?: me)? (?:my )?(?:latest |recent |unread )?(?:emails?|inbox|gmail)(?: messages)?'):
        return Intent('email', 'is:unread' if 'unread' in s.lower() or 'inbox' in s.lower() else 'in:inbox', 'summary' if s.lower().startswith(('summarize','summarise')) else '')
    if m := match(r'(?:find|search(?: for)?) (?:my )?(?:emails?|gmail) (?:for|about|from) (.+)'):
        return Intent('email', ('from:' if re.search(r'\bfrom\b',s,re.I) else '') + m[1])
    if m := match(r'(?:what(?: is|\'s) (?:on )?my (?:schedule|calendar)|(?:show|check|read|list)(?: me)? (?:my )?(?:schedule|calendar|appointments|events)|what (?:meetings|appointments|events) do i have)(?: (?:for |on )?(today|tomorrow|this week|next 7 days))?'):
        period = (m[1] or 'today').lower()
        return Intent('calendar', 'week' if period in ('this week','next 7 days') else period)
    if m := match(r'(?:google|search google(?: for)?) (.+)'):
        return Intent('browser_search', m[1])
    # Explicit tab targeting is separate from active-page commands.
    if match(r'(?:what (?:browser )?tabs (?:do i have open|are open|are currently open|do i have)|which (?:browser )?tabs are (?:currently )?open|(?:list|show|tell me)(?: me)? (?:(?:all|my|the|currently|open|browser) )*tabs(?: (?:i have open|that are open|in (?:my|the) browser))?)'):
        return Intent('browser_follow', '', 'tab_list')
    if match(r'(?:what|which) (?:browser )?tab (?:am i on|is (?:currently )?(?:active|open|selected))|(?:show|tell) me (?:the |my )?(?:active|current) tab'):
        return Intent('browser_follow', '', 'tab_current')
    if match(r'(?:(?:switch|go|return|move) (?:back )?to (?:the )?(?:previous|last) tab|previous tab|last tab)'):
        return Intent('browser_follow', '', 'tab_previous')
    if match(r'(?:switch|cycle)(?: to)? (?:the )?(?:next tab|tabs?)|(?:go|move) to (?:the )?next tab|next tab'):
        return Intent('browser_follow', '', 'tab_next')
    if match(r'(?:switch|move|go) (?:one tab )?(?:to the )?left|(?:go|switch|move) to (?:the )?tab (?:on |to )?(?:the )?left'):
        return Intent('browser_follow', '', 'tab_adjacent_previous')
    if match(r'(?:switch|move|go) (?:one tab )?(?:to the )?right|(?:go|switch|move) to (?:the )?tab (?:on |to )?(?:the )?right'):
        return Intent('browser_follow', '', 'tab_next')
    if match(r'close (?:this|the current|the active) tab'):
        return Intent('browser_follow', '', 'tab_close')
    if m := match(r'open (?:the )?tab\b\s*(?:#\s*|(?:number|hash(?:tag)?)\s+)?(\d+|[a-z]+(?:[ -][a-z]+)?)'):
        return Intent('browser_follow', m[1], 'tab_switch')
    if m := match(r'(?:switch|jump|go|move|return) (?:tabs? )?to (?:the )?tab (?:called |named |titled |number |with the title )?(.+)'):
        return Intent('browser_follow', m[1], 'tab_switch')
    if m := match(r'(?:switch|jump|go|move|return) to (?:the )?(.+?) tab'):
        return Intent('browser_follow', m[1], 'tab_switch')
    if m := match(r'(?:switch|jump) (?:tabs? )?to (?:the )?(.+)'):
        return Intent('browser_follow', m[1], 'tab_switch')
    if m := match(r'(.+?) (?:on|in) (?:the )?(.+?) tab'):
        media = browser_media_intent(m[1], contextual=True)
        if media and media.extra not in ('media_seek_help','media_volume_help'):
            return Intent('browser_follow', json.dumps({'action':media.extra,'target':m[2],'value':media.value}), 'tab_target')
    if m := match(r'(pause|mute|unmute) all (?:(youtube|browser) )?(?:tabs|videos)'):
        return Intent('browser_follow', json.dumps({'action':'media_'+m[1].lower(), 'youtube': (m[2] or '').lower()=='youtube'}), 'tab_all')
    if m := match(r'(pause|play|resume|mute|unmute) (?:the )?other (?:video|tab)'):
        return Intent('browser_follow', json.dumps({'action':'media_'+('play' if m[1].lower()=='resume' else m[1].lower()), 'target':'other'}), 'tab_target')
    if m := match(r'(pause|play|resume|mute|unmute) (?:the )?(.+?) (?:video|tab)'):
        if m[2].lower() not in ('the','this','current','youtube','browser','active','first','second','third','fourth','fifth','sixth','seventh','eighth','ninth','tenth') and not re.fullmatch(r'\d+(?:st|nd|rd|th)?', m[2], re.I) and not re.search(r'\b(?:spotify|song|music)\b', m[2], re.I):
            if m[1].lower() == 'play' and s.lower().endswith(' video'):
                return Intent('browser_follow', m[2].strip('"“”'), 'video_title_play')
            return Intent('browser_follow', json.dumps({'action':'media_'+('play' if m[1].lower()=='resume' else m[1].lower()), 'target':m[2]}), 'tab_target')
    if m := match(r'(?:open|click) (?:the )?(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|[1-9]\d?(?:st|nd|rd|th)?) (video|link) in (?:a |another )?new tab'):
        ordinals = 'first second third fourth fifth sixth seventh eighth ninth tenth'.split()
        position = ordinals.index(m[1].lower())+1 if m[1].lower() in ordinals else int(re.match(r'\d+',m[1])[0])
        return Intent('browser_follow', json.dumps({'action':m[2].lower(),'value':str(position)}), 'tab_new')
    if match(r'open (?:this|the current page) in (?:a |another )?new tab'):
        return Intent('browser_follow', '', 'tab_duplicate')
    if media := browser_media_intent(s):
        return media
    if match(r'(?:pause|resume|mute|unmute)(?: it)?|(?:turn|bring) it (?:up|down)(?: a (?:bit|little))?|make it (?:louder|quieter|softer)|play it'):
        return browser_media_intent(s, contextual=True)
    # Explicit video titles select from the current authorized page, not a new search.
    if m := match(r'(?:open(?: up)?|play|watch|click(?: on)?|select|pull up) (?:the )?(?:youtube )?video (?:called|named|titled|with the title) (.+?)(?: (?:on|from) youtube| on (?:this|the) page)?'):
        return Intent('browser_follow', m[1].strip('"“”'), 'video_title_play' if re.match(r'(?:play|watch) ',s,re.I) else 'video_title')
    if m := match(r'(?:play|watch) (?:the )?(?:youtube )?video (.+?)(?: (?:on|from) youtube)?'):
        return Intent('browser_follow', m[1].strip('"“”'), 'video_title_play')
    if m := match(r'(?:(?:open(?: up)? )?(?:the )?youtube(?:\.com)? (?:and )?search(?: for)?|search(?: on)? (?:the )?youtube(?:\.com)?(?: for)?) (.+)'):
        return Intent('browser_search', m[1], 'youtube')
    if m := match(r'(?:open(?: up)?|launch|start|access|go to|navigate to|take me to|bring up|pull up|visit|load|show me|search(?: on)?) (?:the )?youtube(?:\.com)?(?:\s+(?:(?:to|for|and (?:search for|find|look up|open|go to|take me to)|search(?: for)?|channel|page|videos? (?:by|from))\s+)?(.+))?'):
        target = (m[1] or '').strip()
        target = re.sub(r'^(?:the )?channel (?:of |called |named )?', '', target, flags=re.I)
        target = re.sub(r'\s+(?:channel|on youtube|please)$', '', target, flags=re.I)
        if not target: return Intent('browser_open', SITES['youtube'])
        if target.lower() == 'nexpo' or re.fullmatch(r'@[\w.-]+', target):
            return Intent('browser_open', 'https://www.youtube.com/' + ('@Nexpo' if target.lower() == 'nexpo' else target))
        return Intent('browser_search', target, 'youtube')
    if m := match(r'(?:open(?: up)?|go to|take me to|pull up|show me|find|look up|search for|play|watch) (.+?) (?:on|from|in) youtube'):
        target = re.sub(r'\s+channel$', '', m[1], flags=re.I)
        if target.lower() == 'nexpo' or re.fullmatch(r'@[\w.-]+', target):
            return Intent('browser_open', 'https://www.youtube.com/' + ('@Nexpo' if target.lower() == 'nexpo' else target))
        return Intent('browser_search', target, 'youtube')
    if m := match(r'(?:search|open|go to|navigate to) (youtube|reddit|github|wikipedia|gmail|google calendar|google|twitch|netflix|amazon)(?:\s+(?:to|for|for a|and search for|search for|channel)\s+(.+))?'):
        site = m[1].lower(); target = m[2] or ''
        if not target:
            return Intent('browser_open', SITES[site])
        if site == 'youtube' and (target.lower() == 'nexpo' or re.fullmatch(r'@[\w.-]+', target)):
            return Intent('browser_open', 'https://www.youtube.com/' + ('@Nexpo' if target.lower() == 'nexpo' else target))
        if site in ('youtube','reddit','github','wikipedia','google'):
            return Intent('browser_search', target, '' if site == 'google' else site)
    if m := match(r'(?:open|play|watch|click(?: on)?|select) (?:the )?(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|[1-9]\d?(?:st|nd|rd|th)?) (video|result|link)(?: on (?:this|the) page)?'):
        ordinals = 'first second third fourth fifth sixth seventh eighth ninth tenth'.split()
        position = ordinals.index(m[1].lower())+1 if m[1].lower() in ordinals else int(re.match(r'\d+',m[1])[0])
        return Intent('browser_follow', str(position), 'video_play' if m[2].lower()=='video' and re.match(r'(?:play|watch) ',s,re.I) else m[2].lower())
    if m := match(r'(?:open|click(?: on)?|follow) (?:the )?link (?:called|named|that says) (.+)'):
        return Intent('browser_follow', m[1], 'label')
    if match(r'(?:(?:go|navigate) back(?: (?:a page|one page|to the previous page|in (?:the|my) browser))?|(?:go to|open|return to) the previous page|back a page)'):
        return Intent('browser_follow', '', 'back')
    if match(r'(?:(?:go|navigate) forward(?: (?:a page|one page|to the next page|in (?:the|my) browser))?|(?:go to|open) the next page|forward a page)'):
        return Intent('browser_follow', '', 'forward')
    if direction := scroll_direction(s):
        return Intent('browser_follow', '', direction)
    if match(r'open (?:my |the |a )?(?:default )?browser'):
        return Intent('browser_open', SITES['google'])
    if m := match(r'(?:open|go to|navigate to) ((?:https?://\S+)|(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?)'):
        if re.match(r'(?:https?://)?open\.spotify\.com/(?:intl-[a-z-]+/)?(?:embed/)?track/', m[1], re.I):
            return None  # preserve Spotify's native playback/track routing
        return Intent('browser_open', m[1])
    if m := match(r'(?:search for|find|look up) (.+) on (youtube|reddit|github|wikipedia)'):
        return Intent('browser_search', m[1], m[2].lower())
    return None


def embed(texts, query=False):
    prefix = ('search_query: ' if query else 'search_document: ') if MODEL.startswith('nomic-embed-text') else ''
    data = json.dumps({'model': MODEL, 'input': [prefix + t for t in texts]}).encode()
    req = urllib.request.Request('http://127.0.0.1:11434/api/embed', data, {'Content-Type':'application/json'})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=45) as resp:
            vectors = json.load(resp)['embeddings']
    except (OSError, KeyError, ValueError) as exc:
        raise ValueError(f'Embeddings unavailable. Start Ollama and run ollama pull {MODEL}.') from exc
    if len(vectors) != len(texts) or any(not v or not all(math.isfinite(x) for x in v) for v in vectors):
        raise ValueError('The embedding model returned invalid vectors.')
    return vectors


def cosine(a,b):
    if len(a) != len(b):
        return -1
    norm = math.sqrt(sum(x*x for x in a)*sum(x*x for x in b))
    return sum(x*y for x,y in zip(a,b))/norm if norm else -1


def file_text(path):
    if path.suffix.lower() == '.pdf':
        if not shutil.which('pdftotext'):
            raise ValueError('Install poppler-utils for PDF indexing.')
        return subprocess.run(['pdftotext','-l','50',str(path),'-'],capture_output=True,check=True,timeout=15).stdout.decode(errors='replace')[:100000]
    if path.suffix.lower() == '.docx':
        import zipfile
        import xml.etree.ElementTree as ET
        with zipfile.ZipFile(path) as z:
            info = z.getinfo('word/document.xml')
            if info.file_size > 5_000_000:
                return ''
            xml = ET.fromstring(z.read(info))
        return '\n'.join(''.join(p.itertext()) for p in xml.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p'))[:100000]
    return path.read_text(errors='replace')[:100000]


def chunks(text):
    text = ' '.join(text.split())
    return [text[i:i+1400] for i in range(0,len(text),1200)][:MAX_CHUNKS]


def notify(message):
    if not shutil.which('notify-send'):
        return False
    try:
        return subprocess.run(['notify-send','--','JARVIS reminder',message], timeout=5, capture_output=True).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class PersonalAssistant:
    def __init__(self, path=None):
        self.path = Path(path or os.getenv('JARVIS_PERSONAL_DB', ROOT/'data/personal.sqlite3'))
        self.stop = threading.Event()
        self.worker = None
        self.index_lock = threading.Lock()
        self.calendar_lock = threading.Lock()
        self.calendar_pending = {}
        self.calendar_drafts = {}

    @contextmanager
    def db(self):
        self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        fd = os.open(self.path, os.O_CREAT|os.O_RDWR, 0o600); os.close(fd)
        with closing(sqlite3.connect(self.path,timeout=10)) as c:
            c.row_factory = sqlite3.Row
            with c:
                yield c

    def initialize(self):
        with self.db() as c:
            c.executescript('''CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY, fact TEXT UNIQUE COLLATE NOCASE);
            CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, message TEXT NOT NULL, due REAL, watch TEXT, state TEXT NOT NULL DEFAULT 'pending');
            CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime INTEGER, size INTEGER, model TEXT);
            CREATE TABLE IF NOT EXISTS chunks(path TEXT, n INTEGER, text TEXT, vector TEXT, PRIMARY KEY(path,n));''')

    def context(self, text):
        words = set(re.findall(r'\w+', text.lower())) - {'the','a','i','my','me','is','what','do','you','to','of','in','and'}
        with self.db() as c:
            rows = c.execute('SELECT id,fact FROM memories ORDER BY id DESC LIMIT 200').fetchall()
        ranked = sorted(rows,key=lambda r: (len(words & set(re.findall(r'\w+',r['fact'].lower()))),r['id']),reverse=True)
        return [r['fact'][:500] for r in ranked[:5]]

    def start(self):
        self.initialize()
        if self.worker and self.worker.is_alive(): return
        self.stop.clear()
        self.worker = threading.Thread(target=self.loop,daemon=True,name='jarvis-reminders'); self.worker.start()

    def close(self):
        self.stop.set()
        if self.worker: self.worker.join(timeout=6)

    def loop(self):
        while not self.stop.is_set():
            try: self.tick()
            except (OSError,sqlite3.Error): pass
            self.stop.wait(2)

    def tick(self, now=None):
        now = time.time() if now is None else now
        with self.db() as c:
            rows = c.execute("SELECT * FROM jobs WHERE state='pending' ORDER BY id").fetchall()
        for r in rows:
            if not ((r['due'] is not None and r['due']<=now) or (r['watch'] and Path(r['watch']).is_file())): continue
            with self.db() as c:
                if not c.execute("UPDATE jobs SET state='due' WHERE id=? AND state='pending'",(r['id'],)).rowcount: continue
            ok = notify(r['message'])
            if ok:
                with self.db() as c: c.execute("UPDATE jobs SET state='delivered' WHERE id=? AND state='due'",(r['id'],))

    def index(self, root):
        root = Path(root).expanduser().resolve(strict=True)
        if not root.is_dir() or root == Path.home().resolve() or root == Path('/') or not root.is_relative_to(Path.home().resolve()):
            raise ValueError('Choose a specific folder inside your home directory, not your whole home directory.')
        if any(p.startswith('.') or p.lower() in SKIP or SECRET.search(p) for p in root.relative_to(Path.home().resolve()).parts):
            raise ValueError('Choose a non-hidden, non-sensitive document folder.')
        indexed = skipped = unchanged = 0
        with self.index_lock:
            count = 0
            for directory, dirs, files in os.walk(root, followlinks=False):
                dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d.lower() not in SKIP and not SECRET.search(d) and not (Path(directory)/d).is_symlink())
                for name in sorted(files):
                    p = Path(directory)/name
                    if p.is_symlink() or name.startswith('.') or SECRET.search(name) or p.suffix.lower() not in EXTENSIONS: continue
                    if count >= MAX_FILES: break
                    count += 1
                    try:
                        stat = p.stat()
                        if not p.is_file() or stat.st_size>MAX_FILE: skipped+=1; continue
                        with self.db() as c:
                            old = c.execute('SELECT mtime,size,model FROM files WHERE path=?',(str(p),)).fetchone()
                        if old and tuple(old)==(stat.st_mtime_ns,stat.st_size,MODEL): unchanged+=1; continue
                        parts = chunks(file_text(p))
                    except (OSError, ValueError, subprocess.SubprocessError, KeyError): skipped+=1; continue
                    if not parts: skipped+=1; continue
                    vecs = []
                    for i in range(0,len(parts),8): vecs += embed([p.name+'\n'+part for part in parts[i:i+8]])
                    with self.db() as c:
                        c.execute('DELETE FROM chunks WHERE path=?',(str(p),))
                        c.execute('INSERT OR REPLACE INTO files VALUES (?,?,?,?)',(str(p),stat.st_mtime_ns,stat.st_size,MODEL))
                        c.executemany('INSERT INTO chunks VALUES (?,?,?,?)',[(str(p),i,t,json.dumps(v)) for i,(t,v) in enumerate(zip(parts,vecs))])
                    indexed+=1
                if count>=MAX_FILES: break
        return f'Indexed {indexed} documents, {unchanged} unchanged, {skipped} skipped. Scanned up to {MAX_FILES} supported files.'

    def search(self, query):
        with self.db() as c:
            rows=c.execute('SELECT chunks.*,files.mtime,files.size FROM chunks JOIN files USING(path) WHERE model=?',(MODEL,)).fetchall()
        if not rows: return []
        vec=embed([query],query=True)[0]
        candidates=[]; valid={}
        for r in rows:
            p=r['path']
            if p not in valid:
                try:
                    st=Path(p).stat(); valid[p]=not Path(p).is_symlink() and st.st_mtime_ns==r['mtime'] and st.st_size==r['size']
                except OSError: valid[p]=False
            if valid[p]: candidates.append((cosine(vec,json.loads(r['vector'])),r))
        ranked=sorted(candidates,key=lambda a:a[0],reverse=True)
        found=[]; seen=set()
        for score,r in ranked:
            if r['path'] in seen: continue
            seen.add(r['path']); found.append({'path':r['path'],'excerpt':r['text'][:700],'similarity':round(score,3)})
            if len(found)==5: break
        return found

    def route(self, text, conversation=None, *, browser_context=True):
        intent = parse_intent(text)
        if conversation and isinstance(text, str):
            with self.calendar_lock:
                pending = self.calendar_pending.get(conversation)
                if pending and pending[0] > time.monotonic():
                    if intent and intent.action in ('calendar_confirm','calendar_cancel'):
                        return intent
                    phrase = text.lower().strip(' .!?')
                    if not intent and phrase in ('yes', 'yes please', 'confirm', 'go ahead', 'yes, add it', 'add it', 'yes, do it'):
                        return Intent('calendar_confirm')
                    if not intent and phrase in ('no', 'cancel', 'never mind', 'nevermind', 'no thanks'):
                        return Intent('calendar_cancel')
                self.calendar_pending.pop(conversation, None)
                draft = self.calendar_drafts.pop(conversation, None)
                if draft and draft[0] > time.monotonic() and not intent:
                    reply = text.strip(' .!?')
                    if len(reply) <= 120 and (DATE_RE.search(reply) or TIME_RE.search(reply)):
                        return Intent('calendar_create', draft[1]+' '+reply)
        if not browser_context or not isinstance(text, str):
            return intent
        youtube = ('https://www.youtube.com', 'https://youtube.com')
        if (intent and intent.action == 'browser_search' and intent.extra == 'youtube'
                and re.search(r'\b(?:play|watch)\s+', text, re.I)
                and BROWSER.foreground_origin() in youtube):
            return Intent('browser_follow', intent.value, 'video_title_play')
        if intent:
            return intent
        if BROWSER.live_origin() and (media := browser_media_intent(text, contextual=True)):
            return media
        phrase = text.strip().rstrip('?!., ')
        match = re.fullmatch(r'(?:(?:hey[ ,]+)?jarvis[ ,:]+)?(?:(?:can|could|would|will) you\s+)?(?:please\s+)?(open(?: up)?|watch|play|pull up) (.{1,240})', phrase, re.I)
        if not match:
            return None
        verb = match[1].lower()
        title = re.sub(r'\s+please$', '', match[2], flags=re.I).strip('"“” ')
        words = len(title.split())
        if (not words or re.search(r'\b(?:spotify|soundcloud|apple music)\b|https?://|spotify:', title, re.I)
                or re.match(r'^(?:(?:the|this|that|a|my) )?(?:song|track|music|game)\b', title, re.I)
                or (words <= 8 and re.search(r'\s+by\s+', title, re.I))
                or re.fullmatch(r'(?:(?:the|this|that|a|my) )?(?:video|browser|page|tab|file|folder|app|terminal|settings)', title, re.I)):
            return None
        if verb == 'watch' or (verb == 'play' and words > 7) or BROWSER.foreground_origin() in youtube:
            # The extension checks the active tab and site permissions again
            # before reading any links or trying to play them.
            return Intent('browser_follow', title, 'video_title_play' if verb in ('play', 'watch') else 'video_title')
        return None

    def execute(self, intent, conversation=None):
        a,v,x=intent.action,intent.value,intent.extra
        try:
            if a=='desktop_app':
                return Result(launch_app(v))
            if a=='browser_open' or a=='browser_search':
                launch_browser('open' if a=='browser_open' else 'search',v,x or None)
                return Result('Sent '+(v if a=='browser_open' else 'a search for '+v)+' to your default browser.')
            if a=='browser_follow':
                if x == 'media_seek_help':
                    return Result('Say how far to skip, for example skip forward thirty seconds.')
                if x == 'media_volume_help':
                    return Result('Choose a video volume between zero and one hundred percent.')
                # Active tab is authoritative; an earlier site must not pin later commands.
                origin = None
                print(f'[Browser] action={x} value={v!r} origin={origin or "active authorized tab"}', file=sys.stderr, flush=True)
                result = BROWSER.request(x, v, origin)
                print(f'[Browser] result={result!r}', file=sys.stderr, flush=True)
                return Result(result)
            if a=='index':
                # Indexing is explicitly initiated via CLI to avoid blocking the orb for minutes.
                return Result('To index that folder, run ./run.sh --personal-index '+__import__('shlex').quote(v)+' in your terminal. Then ask me to search your documents.')
            if a=='files':
                rows=self.search(v)
                if not rows: return Result('No indexed, current documents were found. Run ./run.sh --personal-index with a document folder first.')
                return Result('\n'.join(f'{i+1}. {r["path"]}\n{r["excerpt"][:220]}' for i,r in enumerate(rows)),rows)
            if a=='email':
                from google_personal import emails
                rows=emails(v)
                if not rows: return Result('No matching emails found.')
                text='\n'.join(f'{r["subject"]} — {r["from"]}. {r["snippet"]}' for r in rows)
                return Result(text,rows if x=='summary' else None)
            if a in ('calendar_create','calendar_confirm','calendar_cancel'):
                if not conversation: return Result('Start a conversation before creating a calendar event.')
                if a=='calendar_create':
                    with self.calendar_lock:
                        self.calendar_pending.pop(conversation, None)
                    try:
                        title,start,end = parse_event(v)
                    except ValueError as exc:
                        reason = str(exc)
                        # Only retain incomplete requests, not conflicting dates or invalid times.
                        if 'could not identify the date' in reason or 'could not identify the time' in reason:
                            with self.calendar_lock:
                                self.calendar_drafts = {k:p for k,p in self.calendar_drafts.items() if p[0]>time.monotonic()}
                                # Avoid preserving a bare ambiguous hour in the title when the user supplies a full time.
                                draft = re.sub(r'\bat\s+(?:[0-9]{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b(?!\s*[:\d])', '', v, flags=re.I) if 'could not identify the time' in reason else v
                                self.calendar_drafts[conversation] = (time.monotonic()+180, draft)
                            return Result(reason+' You can reply with just the missing information.')
                        return Result(reason)
                    with self.calendar_lock:
                        self.calendar_drafts.pop(conversation,None)
                    with self.calendar_lock:
                        self.calendar_pending = {k:p for k,p in self.calendar_pending.items() if p[0]>time.monotonic()}
                        self.calendar_pending[conversation] = (time.monotonic()+180, title, start, end, uuid.uuid4().hex)
                    return Result(f'Add {title} to your Google Calendar on {start.strftime("%A, %B %d at %I:%M %p %Z")} for 30 minutes, with a notification at the start? Say confirm calendar event or cancel calendar event.')
                with self.calendar_lock:
                    pending = self.calendar_pending.pop(conversation,None)
                if not pending or pending[0] <= time.monotonic(): return Result('No pending calendar event. Please ask me to add it again.')
                if a=='calendar_cancel': return Result('Calendar event cancelled. Nothing was added.')
                from google_personal import create_event
                _,title,start,end,event_id = pending
                if start <= datetime.now().astimezone(): return Result('The event time has passed. Please choose a new time.')
                create_event(title,start.isoformat(),end.isoformat(),event_id)
                return Result(f'Added {title} to your Google Calendar for {start.strftime("%B %d at %I:%M %p %Z")}.')
            if a=='calendar':
                from google_personal import events
                rows=events(v)
                return Result('\n'.join(f'{r["start"]}: {r["title"]}'+(f' at {r["location"]}' if r['location'] else '') for r in rows) or f'No events on your primary calendar for {v}.')
            with self.db() as c:
                if a=='remember':
                    if len(v)>1000: return Result('Please keep a memory under 1,000 characters.')
                    c.execute('INSERT OR IGNORE INTO memories(fact) VALUES (?)',(v,)); return Result('Saved to long-term memory: '+v)
                if a=='memories':
                    rows=c.execute('SELECT * FROM memories ORDER BY id').fetchall()
                    return Result('\n'.join(f'{r["id"]}. {r["fact"]}' for r in rows) or 'No saved memories.')
                if a in ('forget','forget_text'):
                    n=c.execute('DELETE FROM memories WHERE '+('id=?' if a=='forget' else 'fact=? COLLATE NOCASE'),(v,)).rowcount
                    return Result('Removed the saved memory. Its original chat history is unchanged.' if n else 'No exact memory matched. Say list memories, then forget memory followed by its number.')
                if a=='clear_index':
                    c.execute('DELETE FROM chunks'); c.execute('DELETE FROM files'); return Result('Cleared the local document index. Your files were not changed.')
                if a=='reminder_help': return Result('Say remind me in 30 minutes to stretch, or use seconds, hours, or days.')
                if a=='remind':
                    number,unit=x.split(); numbers={'one':1,'two':2,'three':3,'four':4,'five':5,'six':6,'seven':7,'eight':8,'nine':9,'ten':10,'fifteen':15,'twenty':20,'thirty':30,'sixty':60}
                    seconds=(int(number) if number.isdigit() else numbers[number])*{'second':1,'minute':60,'hour':3600,'day':86400}[unit.rstrip('s')]
                    if not 1<=seconds<=365*86400: return Result('Choose a delay from one second to 365 days.')
                    due=time.time()+seconds
                    i=c.execute('INSERT INTO jobs(message,due) VALUES (?,?)',(v,due)).lastrowid
                    return Result(f'Reminder {i} saved for {datetime.fromtimestamp(due).astimezone().strftime("%b %d at %I:%M %p")}: {v}.')
                if a=='watch':
                    p=Path(v).expanduser()
                    if not p.is_absolute() or not p.resolve().is_relative_to(Path.home().resolve()): return Result('Give me an absolute file path inside your home directory.')
                    i=c.execute('INSERT INTO jobs(message,watch) VALUES (?,?)',('File appeared: '+str(p),str(p))).lastrowid
                    return Result(f'File watch {i} saved. I will check while JARVIS is running.')
                if a=='reminders':
                    rows=c.execute("SELECT * FROM jobs WHERE state IN ('pending','due') ORDER BY id").fetchall()
                    return Result('\n'.join(f'{r["id"]}. {r["message"]} ({"due, notification unavailable" if r["state"]=="due" else datetime.fromtimestamp(r["due"]).astimezone().strftime("%b %d %I:%M %p") if r["due"] else "watching for file"})' for r in rows) or 'No pending reminders.')
                if a=='cancel':
                    n=c.execute("UPDATE jobs SET state='cancelled' WHERE id=? AND state IN ('pending','due')",(v,)).rowcount
                    return Result('Cancelled.' if n else 'No pending reminder with that number.')
            return Result('This action is not supported.')
        except (ValueError,OSError,sqlite3.Error) as exc:
            return Result('I could not complete that action. '+str(exc))
        except Exception as exc:
            # Do not print external API response bodies or OAuth tokens.
            return Result('The personal assistant action failed ('+type(exc).__name__+'). Check your local configuration or reauthorize Google if needed.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('action',choices=['index','search','browser','calendar-preview']); p.add_argument('value'); args=p.parse_args()
    app=PersonalAssistant(); app.initialize()
    try:
        if args.action=='calendar-preview':
            intent=parse_intent(args.value)
            title,start,end=parse_event(intent.value if intent and intent.action=='calendar_create' else args.value)
            print(json.dumps({'title':title,'start':start.isoformat(),'end':end.isoformat()},indent=2))
        elif args.action=='browser':
            intent=parse_intent(args.value)
            if not intent or intent.action not in ('browser_open','browser_search'):
                p.exit(1,'No browser intent matched.\n')
            print(intent)
            print(app.execute(intent).text)
        else:
            print(app.index(args.value) if args.action=='index' else json.dumps(app.search(args.value),indent=2,ensure_ascii=False))
    except (ValueError,OSError) as exc: p.exit(1,str(exc)+'\n')
