"""Length-framed PCM: binary samples must never be searched for text tags."""
import re
import time


class EspStreamParser:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.buffer = bytearray()
        self.voice_size = None
        self.started = self.last_byte = 0.0

    @property
    def receiving_voice(self):
        return self.voice_size is not None

    def feed(self, chunk):
        self.last_byte = self.clock()
        self.buffer.extend(chunk)
        events = []
        while True:
            if self.voice_size is not None:
                if len(self.buffer) < self.voice_size:
                    break
                events.append(("voice", bytes(self.buffer[:self.voice_size])))
                del self.buffer[:self.voice_size]
                self.voice_size = None
                continue
            end = self.buffer.find(b"\n")
            if end < 0:
                if len(self.buffer) > 512:
                    raise ValueError("ESP text frame exceeds 512 bytes")
                break
            if end > 512:
                raise ValueError("ESP text frame exceeds 512 bytes")
            line = bytes(self.buffer[:end]).strip()
            del self.buffer[:end + 1]
            if line.startswith(b"[VOICE:"):
                match = re.fullmatch(rb"\[VOICE:(\d+)\]", line)
                size = int(match[1]) if match else 0
                if not 0 < size <= 480000 or size % 2:
                    raise ValueError("Invalid PCM length; reconnect to resynchronize")
                self.voice_size = size
                self.started = self.clock()
            elif line:
                events.append(("line", line.decode("utf-8", errors="replace")))
        self.check_timeout()
        return events

    def check_timeout(self):
        if self.receiving_voice and (
            self.clock() - self.last_byte > 3.0 or self.clock() - self.started > 15.0
        ):
            raise TimeoutError("Incomplete PCM frame; reconnect instead of transcribing partial audio")
