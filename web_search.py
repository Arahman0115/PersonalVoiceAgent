"""Search public web indexes on turns that need current or external information."""
import json
import os
import re
import urllib.request
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urlsplit

MAX_RESULTS = 5
DUCKDUCKGO = "https://html.duckduckgo.com/html/"
EXPLICIT = re.compile(
    r"^(?:/search\s+|(?:search|browse|check) (?:the (?:web|internet)|online)(?: for)?\s+|"
    r"(?:search for|look up|google|find online)\s+)(.+)", re.I,
)
WEATHER = re.compile(
    r"^(?:(?:what(?:['’]s| is| will)|how(?:['’]s| is)|check|tell me|show me|give me|find out)\s+"
    r"(?:me\s+)?(?:about\s+)?(?:the\s+)?(?:current\s+)?(?:weather|forecast)\b.*|"
    r"(?:current\s+)?(?:weather|forecast)(?:\s+(?:in|for|near|today|tomorrow|this|at)\b.*)?[?!.]*)$",
    re.I,
)
LIVE_TOPIC = re.compile(
    r"\b(?:latest (?:news|updates?|releases?|versions?|results?|scores?|prices?|headlines?|"
    r"polls?|forecast|on)|breaking news|what(?:['’]s| is) new (?:in|with)|"
    r"current (?:price|rate|weather|forecast|score|standings|version|president|prime minister|"
    r"ceo|mayor|governor|schedule)|(?:news|price|exchange rate|stock|scores?|schedule|"
    r"flight status|traffic|standings|forecast)\b.{0,45}\b(?:right now|today|this week|tomorrow)|"
    r"(?:today|tomorrow|tonight)(?:['’]s)? (?:(?:[a-z0-9]+ ){0,3})(?:score|game|news|forecast|"
    r"weather|lineup|price|schedule|match|headlines)|"
    r"what(?:['’]s| is) (?:happening in|the (?:price|score|exchange rate) (?:of|for))|"
    r"(?:will it|is it going to) (?:rain|snow)\b|is .{1,65} open (?:today|now|right now)|"
    r"who (?:is|won) (?:the )?(?:president|prime minister|ceo|mayor|governor|election|"
    r"game|match)|how much (?:does|is) .{1,80} (?:cost )?(?:right now|now|today))\b",
    re.I,
)
LOCAL_TASK = re.compile(
    r"^(?:write|draft|rewrite|translate|summarize|summarise|proofread|edit|brainstorm|roleplay|"
    r"imagine|generate|compose|make up|format|convert|explain how|explain why|what (?:is|are) "
    r"(?:the basics of|the concept of))\b", re.I,
)
NO_SEARCH = re.compile(
    r"\b(?:(?:without|don['’]t|do not|never|no)\s+(?:a\s+)?(?:web search|browse|search|"
    r"look(?:ing)? (?:it )?up)|offline only)\b", re.I,
)


def search_query(text, has_page=False):
    """Use the current message alone. Shared pages and local tasks stay local."""
    text = text.strip()
    if NO_SEARCH.search(text):
        return None
    text = re.sub(
        r"^(?:(?:hey[, ]+)?jarvis[, ]+)?(?:(?:can|could|would) you\s+)?(?:please\s+)?",
        "", text, flags=re.I,
    )
    first_line = text.splitlines()[0] if text else ""
    explicit = EXPLICIT.match(first_line)
    if explicit:
        return explicit[1].strip()[:360] or None
    if has_page or len(text) > 360 or "\n" in text or LOCAL_TASK.match(text):
        return None
    if WEATHER.match(text) or LIVE_TOPIC.search(text):
        return text
    return None


def search_link(query):
    return "https://duckduckgo.com/?" + urlencode({"q": query})


def safe_url(value):
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\s\x00-\x20\x7f\\]", value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme in ("http", "https") and url.hostname and not url.username and not url.password:
            return value
    except ValueError:
        pass
    return None


class ResultHTML(HTMLParser):
    """Read result titles and snippets from DuckDuckGo's non-JavaScript page."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results = []
        self.field = None
        self.tag = ""
        self.text = []
        self.result = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = attributes.get("class", "").split()
        if "result__a" in classes:
            href = attributes.get("href", "")
            try:
                link = urlsplit("https:" + href if href.startswith("//") else href)
            except ValueError:
                return
            if link.path == "/l/" and link.hostname in ("duckduckgo.com", "www.duckduckgo.com", None):
                href = parse_qs(link.query).get("uddg", [""])[0]
            elif link.hostname in ("duckduckgo.com", "www.duckduckgo.com"):
                href = ""
            self.result = {"url": href, "title": "", "snippet": ""}
            self.results.append(self.result)
            self.field = "title"
        elif "result__snippet" in classes and self.result:
            self.field = "snippet"
        else:
            return
        self.tag, self.text = tag, []

    def handle_data(self, text):
        if self.field:
            self.text.append(text)

    def handle_endtag(self, tag):
        if tag == self.tag and self.field:
            self.result[self.field] = "".join(self.text)
            self.field = None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward search credentials to a redirect destination.
        return None


OPENER = urllib.request.build_opener(NoRedirect())


def download(url, headers=None):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
        **(headers or {}),
    })
    with OPENER.open(req, timeout=9) as response:
        return response.read(750_000).decode("utf-8", errors="replace")


def search_web(query):
    searx = os.getenv("JARVIS_SEARXNG_URL")
    brave_key = os.getenv("BRAVE_SEARCH_API_KEY")
    if searx:
        params = urlencode({"q": query, "format": "json", "categories": "general"})
        data = json.loads(download(searx.rstrip("/") + "/search?" + params))
        raw = [(item.get("title"), item.get("url"), item.get("content")) for item in data.get("results", [])]
    elif brave_key:
        params = urlencode({"q": query, "count": MAX_RESULTS, "text_decorations": "false"})
        data = json.loads(download("https://api.search.brave.com/res/v1/web/search?" + params, {
            "X-Subscription-Token": brave_key, "Accept": "application/json",
        }))
        raw = [(item.get("title"), item.get("url"), item.get("description"))
               for item in data.get("web", {}).get("results", [])]
    else:
        parser = ResultHTML()
        parser.feed(download(DUCKDUCKGO + "?" + urlencode({"q": query})))
        raw = [(item["title"], item["url"], item["snippet"]) for item in parser.results]

    results, seen = [], set()
    for title, url, snippet in raw:
        url = safe_url(url)
        if (not url or url in seen or not isinstance(title, str) or not title.strip()
                or not isinstance(snippet, str) or not snippet.strip()):
            continue
        results.append({
            "title": " ".join(title.split())[:150],
            "url": url,
            "snippet": " ".join(snippet.split())[:460],
        })
        seen.add(url)
        if len(results) == MAX_RESULTS:
            break
    return results
