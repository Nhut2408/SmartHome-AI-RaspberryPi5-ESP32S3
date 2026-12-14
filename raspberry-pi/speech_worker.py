#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TIẾN TRÌNH NHẬN DIỆN GIỌNG NÓI 2 TẦNG (speech_worker.py)
- Tầng 1 (Wake Engine): Whisper 'tiny' quét từ khóa đánh thức siêu tốc.
- Tầng 2 (Command Engine): Whisper 'medium' giải mã câu lệnh chính xác cao.
- Tinh chỉnh ngưỡng lọc nhiễu (min_peak=3200, min_rms=450) bắt nhạy giọng nói tự nhiên.
"""

import multiprocessing
import time
import threading
import logging

DEFAULT_COMMAND_PROMPT = "Ê trợ lý, bật quạt, tắt đèn, giảm quạt, máy lạnh, điều hòa, nhiệt độ, độ ẩm."

def _worker(pipe, size, threads, min_peak, min_rms, initial_prompt, energy_gate=None):
    try:
        import numpy as np
        from faster_whisper import WhisperModel

        model = WhisperModel(size, device="cpu", compute_type="int8", cpu_threads=threads)
        gate_peak, gate_rms = energy_gate or (min_peak, min_rms)

        pipe.send(("ready", None))

        while True:
            msg = pipe.recv()
            if msg is None:
                break

            mode, raw = msg
            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
            if audio.size == 0:
                pipe.send(("text", ""))
                continue

            abs_audio = np.abs(audio)
            peak = float(np.max(abs_audio))
            rms = float(np.sqrt(np.mean(audio * audio)))

            if mode == "wake":
                logging.info("[WAKE AUDIO] %.2fs | peak=%.0f (min %.0f) | rms=%.0f (min %.0f)",
                             len(raw)/32000.0, peak, gate_peak, rms, gate_rms)

            if peak < gate_peak or rms < gate_rms:
                if mode == "wake":
                    logging.info("[WAKE DROP] Âm thanh dưới ngưỡng năng lượng; chưa giải mã")
                pipe.send(("text", ""))
                continue

            active_idx = np.where(abs_audio > (min_rms * 0.8))[0]
            if active_idx.size > 0:
                pad = 3200
                start_i = max(0, int(active_idx[0]) - pad)
                end_i = min(int(audio.size), int(active_idx[-1]) + pad)
                audio = audio[start_i:end_i]

            audio = audio / 32768.0
            amp = float(np.max(np.abs(audio)))
            if amp > 0.01:
                audio = (audio / amp) * 0.95

            if mode == "wake":
                segments, _ = model.transcribe(
                    audio,
                    language="vi",
                    beam_size=1,
                    best_of=1,
                    temperature=0.0,
                    condition_on_previous_text=False,
                    without_timestamps=True,
                    no_speech_threshold=0.6,
                    repetition_penalty=1.2,
                    vad_filter=True,
                    vad_parameters={"min_silence_duration_ms": 200}
                )
            else:
                segments, _ = model.transcribe(
                    audio,
                    language="vi",
                    beam_size=1,
                    best_of=1,
                    temperature=0.0,
                    initial_prompt=initial_prompt,
                    condition_on_previous_text=False,
                    without_timestamps=True,
                    no_speech_threshold=0.6,
                    repetition_penalty=1.2,
                    vad_filter=True,
                    vad_parameters={"min_silence_duration_ms": 250}
                )

            text_out = " ".join(seg.text for seg in segments).strip()
            if mode == "wake" and not text_out:
                logging.info("[WAKE DROP] Không có transcript sau VAD/giải mã")
            pipe.send(("text", text_out))
    except Exception as exc:
        try:
            pipe.send(("error", str(exc)))
        except (EOFError, BrokenPipeError, OSError):
            pass
    finally:
        pipe.close()


class _ModelProcess:
    """One persistent model, one pipe, one owner at a time."""
    def __init__(self, size, threads, min_peak, min_rms, timeout, initial_prompt=None, energy_gate=None):
        self.args = (size, threads, min_peak, min_rms, initial_prompt, energy_gate)
        self.timeout = timeout
        self.lock = threading.RLock()
        self.process = None
        self.pipe = None
        self.ready = False
        self.started = 0.0

    def warmup(self, wait_timeout=0.0):
        with self.lock:
            return self._warmup(wait_timeout)

    def _warmup(self, wait_timeout):
        if self.process is not None and not self.process.is_alive():
            self.close()
        if self.process is None:
            ctx = multiprocessing.get_context("spawn")
            self.pipe, child = ctx.Pipe()
            self.process = ctx.Process(target=_worker, args=(child, *self.args), daemon=True)
            self.process.start()
            child.close()
            self.started = time.monotonic()
        if not self.ready and self.pipe.poll(wait_timeout):
            kind, value = self.pipe.recv()
            if kind != "ready":
                self.close()
                raise RuntimeError(value or "Không nạp được Whisper Engine")
            self.ready = True
            logging.info("[STT READY] Whisper %s đã nạp xong", self.args[0])
        if not self.ready and time.monotonic() - self.started > 180:
            self.close()
            raise TimeoutError("Nạp Whisper quá 180 giây; kiểm tra bộ nhớ RAM.")
        return self.ready

    def recognize(self, mode, raw):
        with self.lock:
            if not raw or len(raw) % 2 or not self._warmup(wait_timeout=2.0):
                return ""
            try:
                self.pipe.send((mode, raw))
                if not self.pipe.poll(self.timeout):
                    raise TimeoutError(f"Whisper {self.args[0]} vượt quá {self.timeout}s")
                kind, text = self.pipe.recv()
                if kind != "text":
                    raise RuntimeError(text)
                return text
            except (EOFError, BrokenPipeError, OSError, TimeoutError, RuntimeError):
                self.close()
                raise

    def close(self):
        with self.lock:
            self._close()

    def _close(self):
        if self.process is not None:
            if self.process.is_alive():
                try:
                    self.pipe.send(None)
                except (EOFError, BrokenPipeError, OSError, AttributeError):
                    pass
                self.process.join(timeout=1)
            if self.process.is_alive():
                self.process.terminate()
            self.process.join(timeout=1)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(timeout=1)
        if self.pipe is not None:
            self.pipe.close()
        self.process = self.pipe = None
        self.ready = False


class SpeechRecognizer:
    def __init__(self, size="medium", threads=4, min_peak=3200, min_rms=450,
                 timeout=25.0, wake_size="tiny", cmd_size=None, wake_timeout=None,
                 wake_energy_gate=None, **kwargs):
        if wake_timeout is None:
            wake_timeout = 6.0 if wake_size in ("tiny", "tiny.en") else 15.0
        self.wake = _ModelProcess(wake_size, 2, min_peak, min_rms, wake_timeout,
                                  energy_gate=wake_energy_gate)
        # Preserve the original Medium decoder until real microphone samples
        # justify a change: removing this prompt regressed Pi control tests.
        self.command = _ModelProcess(cmd_size or size, threads, min_peak, min_rms, timeout,
                                     kwargs.get("command_prompt", DEFAULT_COMMAND_PROMPT))
        self.small = self.wake if wake_size == "small" else _ModelProcess(
            "small", 2, min_peak, min_rms, kwargs.get("small_timeout", 12.0),
            energy_gate=wake_energy_gate)
        self._small_retry_after = 0.0

    def warmup(self, wait_timeout=0.0):
        # Start both even if one is still loading; never short-circuit here.
        wake_ready = self.wake.warmup(wait_timeout)
        command_ready = self.command.warmup(wait_timeout)
        if self.small is not self.wake and time.monotonic() >= self._small_retry_after:
            try:
                self.small.warmup(0.0)
            except (OSError, EOFError, RuntimeError, TimeoutError):
                self._small_retry_after = time.monotonic() + 60
                self.small.close()
                logging.exception("[SMALL] Warmup failed; Tiny/Medium remain available")
        return wake_ready and command_ready

    def recognize_wake(self, raw):
        try:
            return self.wake.recognize("wake", raw)
        except (EOFError, OSError, TimeoutError, RuntimeError) as exc:
            logging.warning("Wake engine sẽ tự nạp lại: %s", exc)
            return ""

    def recognize_command(self, raw):
        return self.command.recognize("cmd", raw)

    def recognize_small(self, raw):
        if time.monotonic() < self._small_retry_after:
            return ""
        try:
            return self.small.recognize("wake", raw)
        except (OSError, EOFError, RuntimeError, TimeoutError):
            self._small_retry_after = time.monotonic() + 60
            raise

    def recognize(self, raw):
        return self.recognize_command(raw)

    def close(self):
        self.wake.close()
        self.command.close()
        if self.small is not self.wake:
            self.small.close()
