"""Match complete Tiny transcripts to explicit commands from labeled recordings."""
import json
import logging
import re
import unicodedata
from pathlib import Path

from wake_words import strip_wake_word


def transcript_key(text):
    # Keep Vietnamese tones and punctuation that can indicate a question.
    return ' '.join(unicodedata.normalize('NFC', text).casefold().split()).rstrip('.! ')


def load_commands():
    try:
        return json.loads(Path(__file__).with_name('tiny_command_samples.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        logging.warning('[TINY] Không đọc được bảng lệnh nhanh: %s', exc)
        return {}


COMMANDS = load_commands()
DIRECT = re.compile(r'(bật|tắt|dừng(?: bật)?|ngừng(?: bật)?) (nhạc|đèn|quạt|máy lạnh|điều hòa)')
OBSERVED_COMMANDS = {
    "bật quạch": "bật quạt",
    "bật quay": "bật quạt",
    "tặc máy lạnh": "tắt máy lạnh",
    "bật đẹg": "bật đèn",
    "tất đẹg": "tắt đèn",
    "tạc quai": "tắt quạt",
    "tắc máy lạnh": "tắt máy lạnh",
    "bật quái": "bật quạt",
}
WAKE_VARIANTS = r"(?:cho lấy|cho liời|chờ liơi|chỗ lấy|chờ lấy)"
OBSERVED_WAKE_EDGE = re.compile(rf"^(?:ê |e |ở |ai )?{WAKE_VARIANTS}\b|\b{WAKE_VARIANTS}$")


def match_simple_spoken_command(text):
    """Preview a command from one wake phrase and one short command."""
    if "?" in text:
        return None
    if transcript_key(text) == "e chờ lý tắt quay":
        return "tắt quạt"
    if transcript_key(text) == "tặc quay đây chờ liơi":
        return "tắt quạt"
    if transcript_key(text) == "ai chá lấy bật nền đi":
        return "bật đèn"
    words = " ".join(re.sub(r"[^\w\s]", " ", transcript_key(text)).split())
    extra_wake = OBSERVED_WAKE_EDGE.search(words)
    if extra_wake:
        body = (words[:extra_wake.start()] + " " + words[extra_wake.end():]).strip()
    else:
        has_wake, body = strip_wake_word(words.removeprefix("ở "))
        if not has_wake:
            return None
    body = re.sub(r"^hãy\s+", "", body)
    body = re.sub(r"(?:\s+(?:đi|nhé|nha|ạ|giúp tôi|cho tôi))+$", "", body)
    return OBSERVED_COMMANDS.get(body) or canonical_direct_command(body)


def canonical_direct_command(text):
    match = DIRECT.fullmatch(text)
    if not match:
        return None
    verb, device = match.groups()
    return f"{'bật' if verb == 'bật' else 'tắt'} {device}"


def match_tiny_command(text):
    key = transcript_key(text)
    if '?' in key:
        return None
    has_wake, remainder = strip_wake_word(key)
    if not has_wake:
        return None
    observed = COMMANDS.get(key)
    if observed:
        return observed
    return canonical_direct_command(remainder)
