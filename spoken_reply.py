"""Turn streamed display text into speech without reading markup or code blocks."""
import re


FENCE = re.compile(r"`{3,}|~{3,}")
BOUNDARY = re.compile(r"""[.!?]['"”’)]*\s+|\n+""")
ORDERED_LIST = re.compile(r"^\s*\d+[.)][ \t]+")
INLINE = re.compile(r"`([^`\n]+)`")
COMPLEXITY = re.compile(r"\bO\s*\(\s*(1|n|n\s*log\s*n|log\s*n|n\s*\^\s*2|n²)\s*\)", re.I)
COMPLEXITY_SPEECH = {"1": "one", "n": "en", "nlogn": "en log en",
                     "logn": "log en", "n^2": "en squared", "n²": "en squared"}


def speakable(text):
    text = text.strip()
    if re.match(r"^(?:#{1,6}\s|\|)", text):
        return ""
    text = re.sub(r"^(?:>\s*|(?:[-+*]|\d+[.)])\s+)", "", text)
    text = re.sub(r"!?\[([^\]]+)\]\(https?://[^\s)]+\)", r"\1", text)
    text = re.sub(r"https?://[^\s<>]+", "", text)
    def inline(match):
        code = match[1].replace("_", " ")
        code = re.sub(r"\b(\w+)\[([\w ]+)\]", r"\1 at index \2", code)
        return code.replace("!=", " does not equal ").replace("==", " equals ")

    text = INLINE.sub(inline, text)
    text = re.sub(r"\[\d+\]", "", text)
    text = COMPLEXITY.sub(lambda m: "big O of " + COMPLEXITY_SPEECH[re.sub(r"\s+", "", m[1].lower())], text)
    text = re.sub(r"(?<!\w)[*_~]+(?=\S)|(?<=\S)[*_~]+(?!\w)|`", "", text)
    return " ".join(text.split())


class SpokenReply:
    """Keep fence state across token boundaries and emit ready sentences."""

    def __init__(self):
        self.pending = ""
        self.fence = None
        self.skipped_code = False
        self.spoke = False

    def add(self, text="", *, final=False):
        self.pending += text
        output = []
        while self.pending:
            fence = FENCE.search(self.pending)
            if self.fence:
                if not fence:
                    self.pending = self.pending[-2:] if not final else ""
                    break
                self.pending = self.pending[fence.end():]
                if fence[0][0] == self.fence:
                    self.fence = None
                continue
            if fence and fence.start() == 0:
                end = self.pending.find("\n", fence.end())
                if end < 0 and not final:
                    break
                self.fence = fence[0][0]
                self.skipped_code = True
                self.pending = self.pending[end + 1:] if end >= 0 else ""
                continue
            prose = self.pending[:fence.start()] if fence else self.pending
            prefix = ORDERED_LIST.match(prose)
            ends = (
                match.end() for match in BOUNDARY.finditer(prose)
                if (not prefix or match.end() > prefix.end()) and prose[:match.end()].count("`") % 2 == 0
            )
            end = next(ends, 0)
            if not end and (fence or final):
                end = len(prose)
            if not end and len(prose) >= 260:
                end = prose.rfind(" ", 0, 260) + 1 or 260
            if not end:
                break
            fragment = speakable(self.pending[:end])
            self.pending = self.pending[end:]
            if fragment:
                output.append(fragment)
                self.spoke = True
        if final and self.skipped_code and not self.spoke:
            output.append("The code is in the chat.")
        return output
