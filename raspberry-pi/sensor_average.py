"""Fixed 20-second buckets with constant memory and fresh-sample deduplication."""
import threading
import time


class SensorAverage:
    def __init__(self, clock=time.monotonic):
        self.lock = threading.Lock()
        self.clock = clock
        self.started = clock()
        self.sequence = None
        self.temp_sum = self.hum_sum = 0.0
        self.count = 0
        self.completed = (0.0, 0.0, 0, self.started)

    def _roll(self):
        now = self.clock()
        if now - self.started >= 20:
            elapsed_windows = int((now - self.started) // 20)
            self.completed = ((self.temp_sum, self.hum_sum, self.count, self.started)
                              if elapsed_windows == 1 else (0.0, 0.0, 0, self.started))
            self.temp_sum = self.hum_sum = 0.0
            self.count = 0
            self.started += elapsed_windows * 20

    def observe(self, data):
        sequence = data.get("sample_seq")
        with self.lock:
            self._roll()
            if sequence is None or not data.get("sensor_valid") or sequence == self.sequence:
                return
            self.sequence = sequence
            self.temp_sum += float(data["temp"])
            self.hum_sum += float(data["hum"])
            self.count += 1

    def snapshot(self):
        with self.lock:
            self._roll()
            return self.completed

    def commit(self, snapshot):
        with self.lock:
            if self.completed == snapshot:
                self.completed = (0.0, 0.0, 0, snapshot[3])
