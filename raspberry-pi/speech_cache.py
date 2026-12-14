"""Bounded local HoaiMy PCM cache; never cache Piper under an Edge voice key."""
from functools import wraps
import hashlib
import logging
import os
from pathlib import Path
import random
import re
import threading

_lock = threading.RLock()
_last = {}

def varied_reply(text, voice="vi-VN-HoaiMyNeural"):
    groups = {
        'Dạ, tôi nghe?': ('Dạ, tôi nghe?', 'Dạ, bạn cần tôi giúp gì?', 'Tôi đang nghe bạn.'),
        'Đã tắt quạt.': ('Đã tắt quạt.', 'Tôi đã tắt quạt.', 'Quạt đã được tắt.'),
        'Đã tắt đèn.': ('Đã tắt đèn.', 'Tôi đã tắt đèn.', 'Đèn đã được tắt.'),
    }
    choices = groups.get(str(text))
    if not choices and re.fullmatch(r'Đã bật (?:đèn ở mức \d+ phần trăm|quạt(?: ở mức \d+)?|máy lạnh(?: ở mức \d+ độ C)?)\.', str(text)):
        choices = (str(text), 'Tôi ' + str(text)[0].lower() + str(text)[1:])
    if not choices: return text
    root = Path.home() / "smart_home_ai" / "tts_cache"
    cached = [v for v in choices if (root / (hashlib.sha256((voice + "|pcm16k-s16le-v1|" + v).encode()).hexdigest() + ".pcm")).is_file()]
    choices = cached or choices
    with _lock:
        selected = random.choice([v for v in choices if v != _last.get(str(text))] or list(choices))
        _last[str(text)] = selected
        return selected

def edge_cached(function):
    @wraps(function)
    def wrapper(self, text):
        root = Path.home() / 'smart_home_ai' / 'tts_cache'
        key = hashlib.sha256((str(self.config.get('EDGE_TTS_VOICE')) + '|pcm16k-s16le-v1|' + text).encode()).hexdigest()
        path = root / (key + '.pcm')
        with _lock:
            try:
                if path.exists() and 0 < path.stat().st_size <= 2000000 and path.stat().st_size % 2 == 0:
                    logging.info('[TTS CACHE] HoaiMy hit'); return path.read_bytes()
            except OSError: logging.warning('[TTS CACHE] Cannot read cached PCM')
        pcm = function(self, text)
        if not pcm:
            logging.info("[TTS] Retry Edge once before Piper fallback")
            pcm = function(self, text)
        if pcm and len(pcm) <= 2000000 and len(pcm) % 2 == 0:
            with _lock:
                try:
                    root.mkdir(parents=True, exist_ok=True, mode=0o700)
                    temporary = root / (key + '.tmp')
                    with temporary.open('wb') as output: output.write(pcm)
                    os.chmod(temporary, 0o600); temporary.replace(path)
                    entries = sorted(root.glob('*.pcm'), key=lambda p: p.stat().st_mtime, reverse=True)
                    total = 0
                    for index, item in enumerate(entries):
                        total += item.stat().st_size
                        if index >= 64 or total > 64000000: item.unlink()
                except OSError as exc: logging.warning('[TTS CACHE] Cannot save cached PCM: %s', exc)
        return pcm
    return wrapper

