"""Conversation sleep is independent of the microphone's wake listener."""
import time


class ConversationSession:
    def __init__(self, idle_seconds=180.0, clock=time.monotonic):
        self.clock = clock
        self.idle_seconds = idle_seconds
        self.active = False
        self.emotion_scanned = False
        self.presence_armed = True
        self.last_activity = self.clock()

    def begin(self):
        if not self.active:
            self.emotion_scanned = False
        self.active = True
        self.touch()

    def touch(self):
        self.last_activity = self.clock()

    def observe_presence(self, present):
        if not present:
            self.presence_armed = True
            return False
        if not self.presence_armed:
            return False
        self.presence_armed = False
        return not self.emotion_scanned

    def expire(self):
        if self.active and self.clock() - self.last_activity >= self.idle_seconds:
            self.end()
            return True
        return False

    def end(self):
        self.active = False
        self.emotion_scanned = False
