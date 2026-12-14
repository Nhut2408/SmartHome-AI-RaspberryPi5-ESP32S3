"""Known ASR spellings of Vietnamese wake words, kept separate from commands.

Extend this catalog from observed transcripts; do not match arbitrary words
containing 'lý', or isolated syllables such as 'ê'/'ơi'.
"""
import re

FIRST_WORDS = (
    "trợ", "trơ", "trờ", "trớ", "trở", "trỡ", "tro", "trò", "tró", "trỏ", "trõ", "trọ",
    "tra", "trà", "trá", "trả", "trã", "trạ",
    "trô", "trồ", "trố", "trổ", "trỗ", "trộ",
    "chợ", "chơ", "chờ", "chớ", "chở", "chỡ", "cho", "chò", "chó", "chỏ", "chõ", "chọ",
    "cha", "chà", "chá", "chả", "chã", "chạ", "chơi", "chào",
    "chô", "chồ", "chố", "chổ", "chỗ", "chộ",
)
SECOND_WORDS = ("lý", "lí", "lì", "lỉ", "lĩ", "lị", "lỵ", "ly", "li")
NAME_PATTERNS = (
    r"char\s*(?:lie|ley|ly|li)",  # Charlie, Charley, Charly, Charli.
    r"ch[aàáảãạ]\s*l(?:i|y)",    # Chali, chaly, cha li, chá li, chà li.
    r"at\s+jolly",           # Previously observed English phonetic output.
    r"y\s+ai\s+đây",
    r"ch[àa]\s+l[êe]",
    r"chào\s+lấy",
    r"chói\s+lý",
    r"chua\s+li",
    r"ch[ởờảỗ]\s+lấy",
    r"chờ\s+li[ờơ]i",
)

first = "|".join(re.escape(word) for word in sorted(FIRST_WORDS, key=len, reverse=True))
second = "|".join(re.escape(word) for word in SECOND_WORDS)
names = "|".join((rf"(?:{first})\s*(?:{second})", *NAME_PATTERNS))
WAKE_NAME = re.compile(
    rf"(?<!\w)(?:(?:ê|e|hê|hey|này|ơi|alo|chào|rồi|ơ|ờ|à)\s*[,.;!\-]*\s*)?"
    rf"(?:{names})(?!\w)(?:\s*(?:ơi|à|nhé|nha)(?!\w))?",
    re.IGNORECASE,
)
WAKE_COMMAND = re.compile(r"^(?:thức dậy|dậy đi|mở mắt|tỉnh dậy)\b", re.IGNORECASE)
# Tiny's complete wake-only transcripts from W001 and W002.
OBSERVED_WAKE_ONLY = re.compile(
    r"(?:a\s*,?\s*(?:chào|chò) lý|ai chào lý|(?:chào (?:lý|li)|chá lý) ai|chào lý ai chào lý)",
    re.IGNORECASE,
)
# Confirmed recordings whose transcripts are also ordinary speech. Accept
# these as whole Tiny captures and require the existing Medium verification.
TINY_WAKE_ONLY = frozenset({"ai chào đi", "chào nơi", "ý chào đi", "chào đi", "chào đi ơi"})


def is_tiny_wake_only(text):
    words = re.sub(r"[,.;!?-]", " ", text.casefold())
    return " ".join(words.split()) in TINY_WAKE_ONLY


def strip_wake_word(text):
    text = re.sub(r"\s+", " ", text).strip()
    if OBSERVED_WAKE_ONLY.fullmatch(text.strip(" ,.;!?-")):
        return True, ""
    match = WAKE_NAME.search(text) or WAKE_COMMAND.search(text)
    if match is None:
        return False, text.strip(" .,!?-")
    remainder = (text[:match.start()] + " " + text[match.end():]).strip(" ,.;!?-\n\t")
    remainder = re.sub(r"\b(?:đi|nhé|nha|với|giúp|cho tôi|me)\s*$", "", remainder).strip()
    remainder = remainder.strip(" ,.;!?-\n\t")
    return True, re.sub(r"\s+", " ", remainder).strip()
