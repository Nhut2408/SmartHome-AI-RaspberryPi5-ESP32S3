#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI sessions: Tiny wake detection, Medium commands, bounded emotion scan."""

import os
import re
import glob
import time
import json
import logging
import subprocess
import urllib.request
import threading
from array import array
from collections import defaultdict
from datetime import datetime
from voice_intents import parse_device_actions, is_question, is_confirmation, NEGATIVE, ADVICE, ACTIONS, ELLIPTIC_TAIL
from speech_worker import SpeechRecognizer
from wake_words import is_tiny_wake_only, strip_wake_word
from assistant_tools import InformationTools
from assistant_reasoning import REPLY_SCHEMA, validate_reply
from acoustic_gate import AcousticGate
from tiny_commands import OBSERVED_WAKE_EDGE, canonical_direct_command, match_simple_spoken_command, match_tiny_command
from voice_ml import classify_fast, blocked as fast_command_blocked, COMMANDS as ML_COMMANDS
from voice_ml import conflicts as fast_command_conflicts

YOLO_AVAILABLE = False


class BluetoothMusicPlayer:
    def __init__(self, config):
        self.config = config
        self.process = None
        self.current_mood = None
        self.is_playing = False

    def get_playlist(self, mood="neutral"):
        exts = ("*.mp3", "*.wav", "*.flac", "*.m4a", "*.ogg")
        files = []
        mood_dir = os.path.join(self.config["MUSIC_BASE_DIR"], mood)
        if os.path.exists(mood_dir):
            for ext in exts:
                files.extend(glob.glob(os.path.join(mood_dir, ext)))
        if not files:
            for base in (self.config["MUSIC_BASE_DIR"], self.config["MUSIC_FALLBACK_DIR"]):
                if os.path.exists(base):
                    for ext in exts:
                        files.extend(glob.glob(os.path.join(base, "**", ext), recursive=True))
        return sorted(list(set(files)))

    def play_music(self, mood="neutral"):
        self.stop_music()
        playlist = self.get_playlist(mood)
        if not playlist:
            return False, "thư mục nhạc hiện đang trống nên chưa thể phát nhạc"
        self.current_mood = mood
        self.is_playing = True
        cmd = ["mpv", "--no-video", "--shuffle", "--loop-playlist=inf"] + playlist
        try:
            self.process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            logging.info(f"[BLUETOOTH MUSIC] Đang phát {len(playlist)} bài nhạc (List: {mood}).")
            return True, f"bật danh sách nhạc {mood} qua loa Bluetooth"
        except Exception as e:
            self.is_playing = False
            logging.error(f"Lỗi mpv: {e}")
            return False, "gặp lỗi khi gọi trình phát nhạc Bluetooth"

    def stop_music(self):
        if self.process:
            try:
                self.process.terminate()
            except Exception:
                pass
        self.process = None
        self.current_mood = None
        self.is_playing = False


EMOTION_VI_MAP = {
    "happy": "VUI VẺ (HAPPY)",
    "sad": "BUỒN (SAD)",
    "neutral": "BÌNH THƯỜNG (NEUTRAL)"
}

COLOR_MAP = {
    "happy": (0, 255, 0),
    "sad": (255, 0, 0),
    "neutral": (0, 255, 255)
}

FALLBACK_UNCLEAR_MSG = "Tôi nghe không rõ, bạn vui lòng nói lại nhé."

HALLUCINATION_PHRASES = [
    "xin chào bạn, tôi là trợ lý nhà thông minh",
    "hãy đăng ký kênh",
    "cảm ơn các bạn đã theo dõi",
    "subtitles by",
    "amara.org",
    "thank you for watching"
]

class AIModeController:
    def __init__(self, coordinator):
        self.coord = coordinator
        self.ctx = coordinator.ctx
        self.info_tools = InformationTools()
        self.cfg = coordinator.config
        self.music_player = BluetoothMusicPlayer(self.cfg)

        self.stt_model = None
        self.yolo_model = None
        self._models_loaded = False
        self._model_lock = threading.Lock()
        self._turn_hardware_results = []
        self.acoustic_gate = AcousticGate()

    def ensure_models_loaded(self):
        with self._model_lock:
            self._ensure_models_loaded()

    def _ensure_models_loaded(self):
        global YOLO_AVAILABLE, cv2, np, YOLO
        if self._models_loaded:
            if self.stt_model is not None:
                self.stt_model.warmup()
            return
        self.stt_model = SpeechRecognizer(
            wake_size=self.cfg.get("WAKE_SIZE", "tiny"),
            cmd_size=self.cfg.get("WHISPER_SIZE", "medium"),
            threads=self.cfg.get("CPU_THREADS", 4),
            min_peak=self.cfg.get("MIN_MIC_PEAK", 1800),
            min_rms=self.cfg.get("MIN_MIC_RMS", 220),
            wake_energy_gate=self.cfg.get("WAKE_ENERGY_GATE"),
            timeout=self.cfg.get("STT_TIMEOUT_SEC", 25.0),
            wake_timeout=self.cfg.get("WAKE_TIMEOUT_SEC", 6.0)
        )
        self.stt_model.warmup()
        try:
            import numpy as np
            import cv2
            from ultralytics import YOLO
            YOLO_AVAILABLE = True
        except ImportError:
            YOLO_AVAILABLE = False
        path = self.cfg["YOLO_ONNX_PATH"] if os.path.exists(self.cfg["YOLO_ONNX_PATH"]) else self.cfg["YOLO_PT_PATH"]
        if YOLO_AVAILABLE and os.path.exists(path):
            try:
                self.yolo_model = YOLO(path, task="detect")
            except Exception:
                logging.exception("Không nạp được YOLO; vẫn cho phép điều khiển bằng giọng nói")
        self._models_loaded = True

    def is_ai_mode_active(self):
        return self.coord.get_mode() == "ai"

    def _requires_wake_each_turn(self):
        return self.cfg.get("REQUIRE_WAKE_EACH_TURN", True)

    def _finish_reply(self):
        if not self.is_ai_mode_active():
            return
        # A request may have completed while TTS/ASR was busy. Deliver now,
        # before another blocking microphone capture, on this same audio owner.
        ready = self.info_tools.poll()
        if isinstance(ready, str) and ready:
            self.ctx.add_chat_turn("Kết quả tra cứu", ready)
            self.coord.speak_to_esp_speaker(ready)
            if not self.is_ai_mode_active():
                return
            if self.info_tools.waiting_place_until > time.monotonic():
                self.ctx.awaiting_command_after_wake = True
        if self._requires_wake_each_turn() and not self.ctx.awaiting_command_after_wake:
            self.ctx.active_conversation_until = 0.0
            logging.info("[LISTEN] Trả lời xong; quay về chờ wake word")
        else:
            self.ctx.open_direct_command_window(duration=self.cfg["FOLLOWUP_WINDOW_SEC"])
        self.coord.set_display("LISTEN" if self.ctx.awaiting_command_after_wake else
                               "LOOKUP" if self.info_tools.future is not None else "WAKE")

    def on_exit_ai_mode(self):
        if hasattr(self, "info_tools"):
            self.info_tools.cancel()
        tts = getattr(self.coord, "tts_process", None)
        if tts is not None and tts.poll() is None:
            tts.terminate()
        self.music_player.stop_music()
        self.ctx.pending_action = None
        self.ctx.awaiting_command_after_wake = False
        self.ctx.active_conversation_until = 0.0
        self.ctx.emotion_scanned_for_session = False
        self.ctx.session.end()
        logging.info("[AI MODE] Đã tạm dừng chu trình hội thoại AI, nhường quyền cho Chế độ Thủ công.")

    def transcribe_wake_bytes(self, pcm_data):
        self.coord.set_display("SMALL" if self.cfg.get("WAKE_SIZE", "tiny") == "small" else "TINY")
        if not self.is_ai_mode_active() or not pcm_data or self.stt_model is None:
            return ""
        try:
            return self.stt_model.recognize_wake(pcm_data)
        except Exception:
            logging.exception("Lỗi tại Wake Engine")
            return ""

    def transcribe_command_bytes(self, pcm_data):
        self.coord.set_display("MEDIUM")
        if not self.is_ai_mode_active() or not pcm_data or self.stt_model is None:
            return ""

        try:
            t0 = time.monotonic()
            text = self.stt_model.recognize_command(pcm_data)
            elapsed = time.monotonic() - t0
            if text:
                logging.info(f"[WHISPER MEDIUM ({elapsed:.2f}s)]: '{text}'")
                self.ctx.touch_activity()
            return text
        except Exception:
            logging.exception("STT Medium quá thời gian hoặc gặp lỗi")
            return ""

    def transcribe_small_bytes(self, pcm_data):
        self.coord.set_display("SMALL")
        if not self.is_ai_mode_active() or not pcm_data or self.stt_model is None:
            return ""
        try:
            text = self.stt_model.recognize_small(pcm_data)
            return text if isinstance(text, str) else ""
        except (OSError, RuntimeError, TimeoutError, EOFError):
            logging.exception("[SMALL] Không nhận dạng được; giữ đường Medium")
            return ""

    def capture_one_emotion_snap(self):
        """One bounded scan per session: up to fifteen fresh images in fifteen seconds.

        Keep the public method name for existing callers. Confidence is a model
        score, not a calibrated probability of the person's emotional state.
        """
        if not self.is_ai_mode_active() or not self.ctx.radar_detected:
            return None, 0.0, None
        self.coord.set_display("EMOTION")
        self.ctx.session.begin()
        self.ctx.emotion_scanned_for_session = True
        self.ctx.session.emotion_scanned = True
        self.ctx.detected_emotion = None
        self.ctx.emotion_conf = 0.0
        self.coord.thingspeak.request_publish(immediate=False)
        if not self.is_ai_mode_active() or not self.ctx.radar_detected:
            return None, 0.0, None
        self._execute_hardware_command("ui", "cập nhật màn hình", {"emotion": "CHUA QUET", "ui_state": "QUET CAM XUC TOI DA 15 GIAY"}, required_mode="ai")
        if self.yolo_model is None or "cv2" not in globals():
            logging.warning("Bỏ qua quét cảm xúc: chưa nạp được OpenCV/YOLO/model")
            return None, 0.0, None
        started = time.monotonic()
        duration = self.cfg.get("EMOTION_SCAN_SECONDS", 15.0)
        deadline = started + duration
        scores = defaultdict(list)
        best_images = {}
        for i in range(self.cfg.get("EMOTION_MAX_FRAMES", 15)):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not self.is_ai_mode_active() or not self.ctx.radar_detected:
                break
            img_path = self.coord.request_single_camera_snap(timeout=min(1.5, remaining))
            if img_path is None:
                logging.warning("Dừng lượt quét vì camera không trả ảnh; tiếp tục dùng giọng nói")
                break
            if img_path and time.monotonic() < deadline and self.is_ai_mode_active() and self.ctx.radar_detected:
                try:
                    emo, conf, annotated = self._infer_emotion_image(img_path)
                except Exception:
                    logging.exception("Không suy luận được ảnh cảm xúc")
                    break
                if emo in EMOTION_VI_MAP:
                    scores[emo].append(conf)
                    if emo not in best_images or conf > best_images[emo][0]:
                        best_images[emo] = (conf, annotated)
            # One request per second at most; missed slots are never caught up.
            delay = min(deadline, started + i + 1) - time.monotonic()
            if delay > 0:
                self.coord.mode_changed_event.wait(timeout=delay)
        if not self.is_ai_mode_active() or not self.ctx.radar_detected or not scores:
            return None, 0.0, None
        # Require agreement from separate images, rather than the first box.
        emo = max(scores, key=lambda label: (len(scores[label]), sum(scores[label])))
        conf = sum(scores[emo]) / len(scores[emo])
        self.ctx.detected_emotion = emo
        self.ctx.emotion_conf = conf
        self.coord.thingspeak.request_publish(immediate=False)
        tft_emo = f"{emo.upper()} {int(conf * 100)}%"
        self._execute_hardware_command("ui", "hiển thị cảm xúc", {"emotion": tft_emo, "ui_state": f"CAM XUC: {tft_emo}"}, required_mode="ai")
        self.ctx.touch_activity()
        return emo, conf, best_images[emo][1]

    def _infer_emotion_image(self, img_path):
        if not img_path or not os.path.exists(img_path):
            return None, 0.0, None

        if "cv2" not in globals():
            logging.warning("Đã nhận ảnh nhưng chưa có OpenCV/YOLO để nhận diện")
            return None, 0.0, img_path
        frame = cv2.imread(img_path)
        if frame is None:
            return None, 0.0, None

        if self.yolo_model is None:
            self.coord.push_gui_frame(frame)
            return None, 0.0, img_path
        t0 = time.monotonic()
        results = self.yolo_model.predict(
            source=frame,
            imgsz=self.cfg["YOLO_IMGSZ"],
            conf=self.cfg["EMOTION_CONF_THRESHOLD"],
            verbose=False
        )
        infer_ms = (time.monotonic() - t0) * 1000.0

        if results and len(results[0].boxes) > 0:
            boxes = results[0].boxes
            # Prefer the largest visible face when several people are in view.
            areas = (boxes.xyxy[:, 2] - boxes.xyxy[:, 0]) * (boxes.xyxy[:, 3] - boxes.xyxy[:, 1])
            best_idx = int(areas.argmax())
            cls_id = int(boxes.cls[best_idx])
            conf = float(boxes.conf[best_idx])
            names = self.yolo_model.names
            emo_label = (names.get(cls_id, "unknown") if isinstance(names, dict) else names[cls_id]).lower()
            if emo_label not in EMOTION_VI_MAP:
                logging.warning("Nhãn model không đúng ba cảm xúc của dự án: %s", emo_label)
                return None, 0.0, img_path
            xyxy = boxes.xyxy[best_idx].cpu().numpy().astype(int)

            color = COLOR_MAP.get(emo_label, (0, 255, 0))
            cv2.rectangle(frame, (xyxy[0], xyxy[1]), (xyxy[2], xyxy[3]), color, 2)
            caption = f"{emo_label.upper()} {conf * 100:.1f}% ({infer_ms:.0f}ms)"
            cv2.putText(frame, caption, (xyxy[0], max(25, xyxy[1] - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.75, color, 2, cv2.LINE_AA)

            annotated_path = os.path.splitext(img_path)[0] + "_emotion.jpg"
            cv2.imwrite(annotated_path, frame)
            self.coord.push_gui_frame(frame)

            return emo_label, conf, annotated_path

        self.coord.push_gui_frame(frame)
        return None, 0.0, None

    def run_emotion_priority_flow(self):
        if not self.is_ai_mode_active():
            return
        if self._requires_wake_each_turn():
            self.ctx.awaiting_command_after_wake = False
            self.ctx.active_conversation_until = 0.0
        emo, conf, _ = self.capture_one_emotion_snap()
        if not self.is_ai_mode_active():
            return

        if emo == "sad":
            self.ctx.pending_action = {"type": "emotion_combo", "light": 255, "music_mood": "sad"}
            proposal = (
                "Trông bạn có vẻ buồn. "
                "Bạn có muốn tôi tăng độ sáng đèn lên 100 phần trăm cho ấm áp và bật nhạc thư giãn qua loa Bluetooth không?"
            )
        elif emo == "happy":
            self.ctx.pending_action = {"type": "emotion_combo", "light": 255, "music_mood": "happy"}
            proposal = (
                "Trông bạn hôm nay có vẻ vui vẻ! "
                "Bạn có muốn tôi bật đèn sáng rực rỡ và mở danh sách nhạc sôi động qua loa Bluetooth không?"
            )
        elif emo == "neutral":
            self.ctx.pending_action = {"type": "emotion_combo", "light": 150, "music_mood": "neutral"}
            proposal = (
                "Trông bạn có vẻ bình thản. "
                "Bạn có muốn tôi chỉnh độ sáng đèn mức dịu nhẹ 60 phần trăm và mở nhạc nhẹ qua loa Bluetooth không?"
            )
        else:
            self.coord.speak_to_esp_speaker("Tôi đã sẵn sàng. Bạn cần điều khiển thiết bị gì ạ?")
            self._finish_reply()
            return

        if self._requires_wake_each_turn():
            proposal += " Để đồng ý, bạn hãy nói: Ê trợ lý, đồng ý."
        self.coord.speak_to_esp_speaker(proposal)
        if not self.is_ai_mode_active():
            return
        if self._requires_wake_each_turn():
            self.ctx.awaiting_command_after_wake = False
            self._finish_reply()
            return
        self.ctx.open_direct_command_window(duration=20.0)

        pcm = self.coord.listen_continuous_vad_pcm()
        ans = self.transcribe_command_bytes(pcm)
        if ans and self.is_ai_mode_active():
            reply_out = self.process_user_speech(ans)
            self.coord.speak_to_esp_speaker(reply_out)
            self.ctx.open_direct_command_window(duration=self.cfg["FOLLOWUP_WINDOW_SEC"])
        else:
            self.ctx.pending_action = None

    def clean_and_normalize_speech(self, raw_text):
        if not raw_text:
            return ""
        t = raw_text.lower().strip(" .,!?-\n\t")

        for hp in HALLUCINATION_PHRASES:
            if t == hp or (len(t) < len(hp) + 5 and hp in t):
                return ""

        t = re.sub(r"nh[iị][tệ][\s_]*(?:đ[oồổọôơ]|độ)", "nhiệt độ", t)
        t = re.sub(r"đ[oỏọôơ][\s_,]*(?:[aẩẫấậ]|ẩm|ấm)", "độ ẩm", t)
        t = t.replace("bởi quạt", "bật quạt").replace("bởi đèn", "bật đèn")
        t = t.replace("mấy lần", "máy lạnh").replace("máy lần", "máy lạnh")
        t = t.replace("mấy lạnh", "máy lạnh").replace("máy lạng", "máy lạnh")
        t = t.replace("mấy lạm", "máy lạnh")
        t = t.replace("điều chính", "điều chỉnh").replace("điều khiến", "điều khiển")
        t = t.replace("tối ra", "tối đa").replace("tóc độ", "tốc độ")
        t = t.replace("dảm", "giảm").replace("giảm nhị", "giảm nhẹ")
        t = t.replace("chữ đường tắt", "chứ đừng tắt").replace("chứ đường tắt", "chứ đừng tắt")
        t = t.replace("đường tắt", "đừng tắt")
        t = re.sub(r"\btất(?=\s+(?:đèn|quạt|máy lạnh|điều hòa|nhạc)\b)", "tắt", t)
        t = t.replace("đó ạ", "độ ẩm")
        t = t.replace("nhẹn", "nhạc").replace("nhẹc", "nhạc").replace("đã nhẹc", "tắt nhạc")
        t = t.replace("bật nền", "bật đèn").replace("tắt nền", "tắt đèn")
        t = re.sub(r"\s+", " ", t).strip()
        return t

    def check_and_strip_wake_word(self, raw_text):
        text = self.clean_and_normalize_speech(raw_text)
        return strip_wake_word(text) if text else (False, "")

    def is_meaningful_input(self, norm_text):
        if not norm_text or len(norm_text.strip()) < 2:
            return False
        return any(ch.isalpha() or ch.isdigit() for ch in norm_text)

    def ask_qwen_contextual_smart(self, user_text):
        self.coord.set_display("THINKING")
        clean_q = re.sub(r"\s+", " ", user_text).strip()
        system = f"""
Bạn là trợ lý AI nhà thông minh tiếng Việt.
[TRẠNG THÁI HIỆN TẠI]:
{self.ctx.full_context_for_llm(self.music_player)}
QUY TẮC:
1. Trả lời đúng trọng tâm dựa trên trạng thái thiết bị thực tế.
2. Dựa vào hội thoại để hiểu đại từ, sở thích và câu hỏi tiếp nối; không bịa thông tin bị thiếu.
3. Chỉ trả lời và đề xuất; không khẳng định đã điều khiển thiết bị nếu không có xác nhận trong trạng thái/lịch sử thao tác.
4. Trả lời tiếng Việt ngắn, mặc định 1 đến 2 câu. Chỉ giải thích thêm khi được yêu cầu.
6. Nếu thiếu thông tin để trả lời chính xác, hỏi tối đa một câu ngắn, không hỏi lại dữ kiện đã có.
7. Không bịa thời tiết hoặc thông tin thời gian thực; chỉ dùng dữ liệu công cụ được cung cấp.
8. Không nói đang tìm kiếm hay sẽ tra cứu: việc đó chỉ do công cụ thực hiện. Nếu chưa có dữ liệu công cụ, nói rõ chưa có thông tin.
5. Không xuất mã GPIO/IR. Không hiển thị suy nghĩ nội bộ.
9. Xuất JSON đúng schema gồm intent và reply. intent=none cho câu trả lời/câu hỏi làm rõ.
10. Nếu người dùng muốn thay đổi thiết bị hoặc bày tỏ nhu cầu có thể giải quyết bằng thiết bị,
chọn một intent light_on/light_off/fan_on/fan_off/ac_on/ac_off/music_on/music_off phù hợp.
Đây chỉ là đề xuất để hỏi lại, tuyệt đối chưa được nói đã thực hiện.
Ví dụ: 'tôi muốn đi ngủ' -> intent=light_off; 'giải thích học máy' -> intent=none.
Ví dụ đầu ra cho 'Tôi muốn đọc sách': {{"intent":"reading_light","reply":""}}.
reading_light nghĩa là đề xuất chỉnh đèn lên 100 phần trăm để đọc sách.
Ví dụ đầu ra cho 'Tôi muốn đi ngủ': {{"intent":"light_off","reply":""}}.
Khi chọn intent khác none, để reply trống vì hệ thống tự hỏi xác nhận.
Không trả lời 'cảm ơn' hoặc 'bạn muốn điều chỉnh gì khác' thay cho việc hiểu nhu cầu hiện tại.
Nếu chưa xác định được thiết bị/hành động, intent=none và hỏi một câu ngắn.
"""
        messages = [{"role": "system", "content": system}]
        messages.extend(self.ctx.chat_messages_for_llm())
        messages.append({"role": "user", "content": clean_q[:2000]})
        payload = {
            "model": self.cfg["OLLAMA_MODEL"],
            "messages": messages,
            "stream": False,
            "format": REPLY_SCHEMA,
            "think": False,
            "keep_alive": -1,
            "options": {
                "num_thread": self.cfg["CPU_THREADS"],
                "num_ctx": self.cfg.get("LLM_CONTEXT_TOKENS", 4096),
                "num_predict": self.cfg.get("LLM_MAX_TOKENS", 160),
                "temperature": 0.3
            }
        }
        req = urllib.request.Request(
            self.cfg.get("OLLAMA_CHAT_URL", self.cfg["OLLAMA_URL"].replace("/generate", "/chat")),
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=self.cfg.get("LLM_TIMEOUT_SEC", 30.0)) as resp:
                body = resp.read().decode("utf-8")
                for line in body.splitlines():
                    if line.strip():
                        data = json.loads(line)
                        reply = data.get("message", {}).get("content", "").strip()
                        if reply:
                            reply, proposal = validate_reply(reply)
                            self.ctx.pending_action = proposal
                            logging.info("[LLM] reply_type=%s", "proposal" if proposal else "answer")
                            if reply.rstrip().endswith("?"):
                                self.ctx.awaiting_command_after_wake = True
                            return reply
        except Exception as e:
            logging.error(f"[AI MODE] Lỗi gọi Qwen: {e}")
        return FALLBACK_UNCLEAR_MSG

    def handle_relative_adjust(self, text):
        clean_t = re.sub(r"(?:chứ\s*)?(?:đừng|không|ko|có\s*bảo|đâu\s*có)\s*tắt(?:\s*đâu)?", "", text).strip()

        has_decrease = bool(re.search(r"\b(?:giảm|hạ|nhỏ xuống|nhẹ xuống|bớt)\b", clean_t))
        has_increase = bool(re.search(r"\b(?:tăng|mạnh lên|sáng lên|to lên)\b", clean_t))

        if not has_decrease and not has_increase:
            return None

        if re.search(r"\b(?:nhạc|bài hát|âm lượng)\b", clean_t):
            return "Tôi chưa hỗ trợ chỉnh âm lượng nhạc. Bạn có thể yêu cầu bật hoặc tắt nhạc."

        target_dev = None
        if "quạt" in clean_t:
            target_dev = "fan"
        elif "đèn" in clean_t or "sáng" in clean_t:
            target_dev = "light"
        elif "máy lạnh" in clean_t or "điều hòa" in clean_t:
            target_dev = "ac"
        else:
            tail = re.sub(r"\b(?:giảm|hạ|nhỏ xuống|nhẹ xuống|bớt|tăng|mạnh lên|sáng lên|to lên)\b", "", clean_t).strip(" ,.;!?")
            if not ELLIPTIC_TAIL.fullmatch(tail):
                # An unknown noun must reach reasoning, not inherit a remembered device.
                return None
            target_dev = self.ctx.last_device
            if not target_dev:
                if self.ctx.fan > 0:
                    target_dev = "fan"
                elif self.ctx.light > 0:
                    target_dev = "light"

        if target_dev == "fan":
            cur_lv = self.ctx.pwm_to_fan_level(self.ctx.fan)
            if has_decrease:
                new_lv = max(1, cur_lv - 1) if cur_lv > 1 else 1
                pwm = self.ctx.fan_level_to_pwm(new_lv)
                res = self._execute_hardware_command("fan", f"giảm quạt xuống mức {new_lv}", {"fan": pwm}, required_mode="ai")
                return str(res)
            else:
                new_lv = min(3, cur_lv + 1) if cur_lv > 0 else 2
                pwm = self.ctx.fan_level_to_pwm(new_lv)
                res = self._execute_hardware_command("fan", f"tăng quạt lên mức {new_lv}", {"fan": pwm}, required_mode="ai")
                return str(res)

        if target_dev == "light":
            cur_pct = int(round((self.ctx.light * 100.0) / 255.0))
            new_pct = max(20, cur_pct - 40) if has_decrease else min(100, cur_pct + 40)
            pwm = self.ctx.light_pct_to_pwm(new_pct)
            action_word = "giảm" if has_decrease else "tăng"
            res = self._execute_hardware_command("light", f"{action_word} độ sáng đèn {new_pct} phần trăm", {"light": pwm}, required_mode="ai")
            return str(res)

        if target_dev == "ac":
            new_temp = min(30, self.ctx.ac_temp + 2) if has_decrease else max(16, self.ctx.ac_temp - 2)
            res = self._execute_hardware_command("ac", f"chỉnh điều hòa {new_temp} độ C", {"ac": {"power": 1, "temp": new_temp}}, required_mode="ai")
            return str(res)

        return None

    def _execute_hardware_command(self, device, description, payload, **kwargs):
        result = self.coord.execute_hardware_command(device, description, payload, **kwargs)
        evidence = getattr(result, "evidence", {})
        self._turn_hardware_results.append({
            "device": device, "target": payload, "ok": bool(getattr(result, "ok", False)),
            "req_id": getattr(result, "req_id", None),
            "evidence": evidence if isinstance(evidence, dict) else {}, "reply": str(result),
        })
        self._turn_hardware_results = self._turn_hardware_results[-16:]
        return result

    def process_user_speech(self, raw_text):
        if not self.is_ai_mode_active():
            return "Đang ở chế độ thủ công."
        self._turn_hardware_results = []
        self.ctx.session.begin()
        self.ctx.touch_activity()
        t = self.clean_and_normalize_speech(raw_text)
        if not t:
            return FALLBACK_UNCLEAR_MSG

        has_wake, stripped_cmd = self.check_and_strip_wake_word(t)
        if has_wake and not stripped_cmd:
            self.ctx.awaiting_command_after_wake = True
            return "Dạ, tôi đang nghe, bạn cần điều khiển gì ạ?"
        if has_wake and stripped_cmd:
            t = stripped_cmd

        if "?" not in raw_text:
            t = canonical_direct_command(t) or t

        logging.info(f"[AI XỬ LÝ CÂU LỆNH]: '{t}'")
        self.coord.set_display("EXECUTING")
        if self.ctx.pending_action is not None and t in {"không", "thôi", "đừng", "hủy", "khỏi", "giữ nguyên"}:
            self.ctx.pending_action = None
            rep = "Vâng, tôi đã hủy đề xuất và giữ nguyên trạng thái thiết bị."
            self.ctx.add_chat_turn(raw_text, rep)
            return rep
        if not hasattr(self, "info_tools"):
            self.info_tools = InformationTools()
        if re.search(r"thời tiết|có mưa|dự báo", t):
            self.coord.set_display("LOOKUP")
        tool_reply = self.info_tools.answer(t, self.ctx)
        if tool_reply is not None:
            self.ctx.add_chat_turn(raw_text, tool_reply)
            if self.info_tools.waiting_place_until > time.monotonic():
                self.ctx.awaiting_command_after_wake = True
                self.ctx.open_direct_command_window(duration=self.cfg["FOLLOWUP_WINDOW_SEC"])
            return tool_reply


        if not is_question(t) and (any(p in t for p in ["đừng tắt", "có bảo tắt đâu", "không tắt"]) or (
            re.search(r"\b(?:giảm|hạ)\b", t) and not re.search(r"\b\d+\b", t)
        )):
            adj_reply = self.handle_relative_adjust(t)
            if adj_reply:
                self.ctx.pending_action = None
                self.ctx.add_chat_turn(raw_text, adj_reply)
                return adj_reply

        if self.ctx.pending_action is not None:
            act = self.ctx.pending_action
            self.ctx.pending_action = None
            if act.get("expires_at", float("inf")) < time.monotonic():
                act = None

            no_keywords = ["không", "thôi", "đừng", "hủy", "khỏi", "giữ nguyên"]
            has_specific_device = any(d in t for d in ["quạt", "đèn", "máy lạnh", "điều hòa"])

            if t in no_keywords or (not is_question(t) and (NEGATIVE.search(t) or any(w in t for w in no_keywords))):
                rep = "Vâng, tôi đã hủy đề xuất và giữ nguyên trạng thái thiết bị."
                self.ctx.add_chat_turn(raw_text, rep)
                return rep
            if act and not has_specific_device and not is_question(t) and is_confirmation(t):
                if act.get("type") == "llm_command":
                    # The existing command executor owns req_id, ACK and success speech.
                    return self.process_user_speech(act["command"])
                elif act.get("type") == "emotion_combo":
                    light_val = act.get("light", 255)
                    mood = act.get("music_mood", "neutral")
                    pct = int((light_val * 100) / 255)
                    light_result = self._execute_hardware_command("light", f"chỉnh độ sáng đèn {pct}%", {"light": light_val}, required_mode="ai")
                    if not light_result.ok or not self.is_ai_mode_active():
                        return str(light_result)
                    music_ok, music_msg = self.music_player.play_music(mood)
                    if music_ok:
                        self.ctx.record_device_action("music", f"bật nhạc {mood} qua loa Bluetooth")
                    rep = str(light_result) + " " + music_msg + "."
                else:
                    rep = self._execute_hardware_command(act["device"], act["desc"], act["payload"], required_mode="ai")
                self.ctx.add_chat_turn(raw_text, rep)
                return rep

        if not self.is_meaningful_input(t):
            return FALLBACK_UNCLEAR_MSG

        control_target = any(d in t for d in ["quạt", "đèn", "máy lạnh", "điều hòa", "nhạc"])
        if NEGATIVE.search(t) and not is_question(t) and control_target:
            return "Tôi giữ nguyên trạng thái thiết bị."

        if ADVICE.search(t):
            rep = self.ask_qwen_contextual_smart(t)
            self.ctx.add_chat_turn(raw_text, rep)
            return rep

        if is_question(t) and any(x in t for x in ("quạt", "đèn", "máy lạnh", "điều hòa")):
            parts = []
            if "quạt" in t:
                parts.append(f"Quạt đang bật ở mức {self.ctx.pwm_to_fan_level()}" if self.ctx.fan else "Quạt đang tắt")
            if "đèn" in t:
                parts.append(f"đèn {round(self.ctx.light * 100 / 255)} phần trăm")
            if "máy lạnh" in t or "điều hòa" in t:
                parts.append(f"điều hòa {'bật' if self.ctx.ac_power else 'tắt'}, {self.ctx.ac_temp} độ C")
            rep = "; ".join(parts) + "."
            self.ctx.add_chat_turn(raw_text, rep)
            return rep

        try:
            actions = parse_device_actions(t, self.ctx)
        except ValueError as exc:
            return str(exc)
        if actions:
            replies = []
            for device, desc, payload in actions:
                result = self._execute_hardware_command(device, desc, payload, required_mode="ai")
                replies.append(str(result))
                if not result.ok:
                    break
            rep = " ".join(replies)
            self.ctx.add_chat_turn(raw_text, rep)
            return rep

        if any(k in t for k in ["nãy giờ", "vừa rồi", "bật gì", "tắt gì", "đã làm gì", "lịch sử"]):
            rep = self.ctx.get_action_log_summary()
            self.ctx.add_chat_turn(raw_text, rep)
            return rep

        if any(k in t for k in ["nhận diện cảm xúc", "kiểm tra cảm xúc", "tâm trạng", "nhìn tôi xem", "quét cảm xúc", "chụp ảnh"]):
            emo, conf, _ = self.capture_one_emotion_snap()
            if emo:
                emo_vi = EMOTION_VI_MAP.get(emo, emo)
                rep = f"Tôi nhận thấy cảm xúc hiện tại của bạn là {emo_vi} với độ tin cậy {int(conf*100)} phần trăm."
            else:
                rep = "Tôi chưa nhìn rõ khuôn mặt của bạn trước camera."
            self.ctx.add_chat_turn(raw_text, rep)
            return rep

        if "nhạc" in t or "bài hát" in t or "hát" in t:
            if re.search(r"\b(?:tăng|giảm|hạ|nhỏ xuống|nhẹ xuống|bớt|mạnh lên|to lên)\b", t):
                rep = "Tôi chưa hỗ trợ chỉnh âm lượng nhạc. Bạn có thể yêu cầu bật hoặc tắt nhạc."
                self.ctx.add_chat_turn(raw_text, rep)
                return rep
            if any(k in t for k in ["tắt", "dừng", "ngừng", "ngưng", "cắt", "thôi", "dẹp", "nghỉ", "stop"]):
                self.music_player.stop_music()
                self.ctx.record_device_action("music", "dừng phát nhạc Bluetooth")
                rep = "Đã dừng phát nhạc trên loa Bluetooth."
            else:
                mood = self.ctx.detected_emotion if self.ctx.detected_emotion else "neutral"
                if "vui" in t or "sôi động" in t: mood = "happy"
                elif "buồn" in t or "tâm trạng" in t: mood = "sad"
                elif "nhẹ" in t or "thư giãn" in t: mood = "neutral"
                music_ok, m_desc = self.music_player.play_music(mood)
                if music_ok:
                    self.ctx.record_device_action("music", m_desc)
                rep = f"Đã {m_desc}." if music_ok else f"Tôi {m_desc}."
            self.ctx.add_chat_turn(raw_text, rep)
            return rep

        if any(k in t for k in ["mấy giờ", "thời gian", "bây giờ là"]):
            rep = self.info_tools.answer("mấy giờ", self.ctx)
            self.ctx.add_chat_turn(raw_text, rep)
            return rep

        status_target = control_target or any(k in t for k in ["nhiệt độ", "độ ẩm", "trạng thái"])
        is_status_question = status_target and not ADVICE.search(t) and any(k in t for k in ["bao nhiêu", "nhiệt độ", "độ ẩm", "bật chưa", "còn bật không", "trạng thái", "tắt chưa"])
        is_direct_action = bool(ACTIONS.search(t))

        if is_status_question and (not is_direct_action or is_question(t)):
            if "máy lạnh" in t or "điều hòa" in t:
                st = f"đang bật ở mức {self.ctx.ac_temp} độ C" if self.ctx.ac_power > 0 else "đang tắt"
                rep = f"Máy lạnh hiện tại {st}."
            elif "quạt" in t:
                pct = int((self.ctx.fan * 100) / 255)
                st = f"đang bật ở mức {pct} phần trăm" if self.ctx.fan > 0 else "đang tắt"
                rep = f"Quạt phòng khách hiện tại {st}."
            elif "đèn" in t or "sáng" in t:
                pct = int((self.ctx.light * 100) / 255)
                st = f"đang bật ở độ sáng {pct} phần trăm" if self.ctx.light > 0 else "đang tắt"
                rep = f"Đèn phòng khách hiện tại {st}."
            elif "độ ẩm" in t and "nhiệt độ" not in t:
                rep = f"Độ ẩm trong phòng hiện tại là {self.ctx.hum} phần trăm."
            else:
                rep = f"Nhiệt độ phòng hiện tại là {self.ctx.temp} độ C và độ ẩm là {self.ctx.hum} phần trăm."
            self.ctx.add_chat_turn(raw_text, rep)
            return rep

        if not is_direct_action or is_question(t):
            if "buồn" in t or "chán" in t:
                self.ctx.pending_action = {"type": "emotion_combo", "light": 255, "music_mood": "sad"}
                rep = "Bạn đang buồn sao? Bạn có muốn tôi tăng độ sáng đèn và mở nhạc thư giãn qua loa Bluetooth không?"
            elif "nóng" in t:
                self.ctx.pending_action = {"device": "fan", "desc": "bật quạt phòng khách", "payload": {"fan": 255}}
                self.ctx.last_device = "fan"
                rep = f"Nhiệt độ phòng đang là {self.ctx.temp} độ C. Bạn có muốn tôi bật quạt để làm mát không?"
            elif "tối" in t:
                self.ctx.pending_action = {"device": "light", "desc": "bật đèn phòng khách", "payload": {"light": 255}}
                self.ctx.last_device = "light"
                rep = "Phòng đang hơi tối, bạn có muốn tôi bật đèn sáng lên không?"
            elif "lạnh" in t:
                if self.ctx.fan > 0:
                    self.ctx.pending_action = {"device": "fan", "desc": "tắt quạt", "payload": {"fan": 0}}
                    self.ctx.last_device = "fan"
                    rep = "Bạn đang thấy lạnh phải không, có muốn tôi tắt quạt đi không?"
                else:
                    self.ctx.pending_action = {"device": "ac", "desc": "tắt máy lạnh", "payload": {"ac": {"power": 0, "temp": 25}}}
                    self.ctx.last_device = "ac"
                    rep = "Bạn đang thấy lạnh phải không, có muốn tôi tắt máy lạnh đi không?"
            else:
                rep = self.ask_qwen_contextual_smart(t)
            self.ctx.add_chat_turn(raw_text, rep)
            return rep

        rep = self.ask_qwen_contextual_smart(t)
        self.ctx.add_chat_turn(raw_text, rep)
        return rep

    def _fast_voice_command(self, text, model, has_wake, followup=False):
        """Same command policy for Tiny and Small; explicit follow-up grants one turn."""
        if not text or not (has_wake or followup):
            return None, {}, "no_wake"
        if followup and self.ctx.pending_action and (
                is_confirmation(self.clean_and_normalize_speech(text)) or
                self.clean_and_normalize_speech(text) in {"không", "thôi", "hủy", "đừng", "khỏi"}):
            return text, {}, "confirmation_" + model
        if fast_command_blocked(text):
            return None, {}, "complex_or_question"
        decision = (classify_fast(text, model=model, has_wake=has_wake or followup)
                    if self.cfg.get("VOICE_ML_ENABLED", True) else {"command": None})
        command = decision.get("command")
        route = "voice_ml_" + model
        if not command and (self.cfg.get("TINY_FAST_COMMANDS", False) or model == "small"):
            command = match_tiny_command(text) if model == "tiny" else None
            route = "tiny_direct" if model == "tiny" else "small_verified_command"
            if not command:
                command = match_simple_spoken_command(text)
                if model == "tiny":
                    route = "tiny_simple"
            if not command and followup:
                command = canonical_direct_command(self.clean_and_normalize_speech(text))
            expected = ML_COMMANDS.get(decision.get("intent"))
            if expected and decision.get("score", 0) >= 0.7 and command != expected:
                command = None
        logging.info("[VOICE ML] model=%s decision=%s", model, json.dumps(decision, ensure_ascii=False))
        return command, decision, route

    def _recognize_voice_capture(self, pcm, followup=False):
        """One capture, independent fast wake/command decoders, Medium last."""
        details = dict(tiny=None, small=None, medium=None, tiny_sec=0.0, small_sec=0.0,
                       medium_sec=0.0, small_status="not_run", medium_status="not_run",
                       followup=followup)
        peak, rms = (self.cfg.get("WAKE_ENERGY_GATE") if not followup else None) or (
            self.cfg.get("MIN_MIC_PEAK", 1800), self.cfg.get("MIN_MIC_RMS", 220))
        samples = array("h", pcm[:len(pcm) & ~1])
        measured_peak = max(map(abs, samples), default=0)
        measured_rms = (sum(x*x for x in samples)/len(samples))**0.5 if samples else 0.0
        details.update(audio_peak=measured_peak, audio_rms=round(measured_rms, 1),
                       energy_gate=[peak, rms])
        if not samples or measured_peak < peak or measured_rms < rms:
            return "rejected", "", "below_energy_gate", details

        wake_model = self.cfg.get("WAKE_SIZE", "tiny")
        engines = [(wake_model, self.transcribe_wake_bytes)]
        if wake_model == "tiny" and self.cfg.get("SMALL_FALLBACK_ENABLED", True):
            engines.append(("small", self.transcribe_small_bytes))
        wake_hits, bodies = {}, {}
        for model, decode in engines:
            if not self.is_ai_mode_active():
                return "rejected", "", "cancelled_mode", details
            stamp = time.monotonic()
            text = decode(pcm)
            details[model] = text
            details[model + "_sec"] = round(time.monotonic() - stamp, 3)
            if model == "small":
                details["small_status"] = "decoded" if text else "empty_or_unavailable"
            has_wake, body = self.check_and_strip_wake_word(text)
            if is_tiny_wake_only(text):
                has_wake, body = True, ""
            words = " ".join(re.sub(r"[^\w\s]", " ", text.casefold()).split())
            extra_wake = OBSERVED_WAKE_EDGE.search(words)
            if not has_wake and extra_wake:
                has_wake = True
                body = (words[:extra_wake.start()] + " " + words[extra_wake.end():]).strip()
            wake_hits[model], bodies[model] = has_wake, body
            details[model + "_wake"] = has_wake
            logging.info("[ASR %s] %.3fs wake=%s text=%r", model.upper(),
                         details[model + "_sec"], has_wake, text)
            if not self.is_ai_mode_active():
                return "rejected", "", "cancelled_mode", details
            if model == "tiny" and not has_wake and not followup and self.cfg.get("ACOUSTIC_GATE_ENABLED", True):
                decision = self.acoustic_gate.decide(pcm)
                details["acoustic"] = decision
                logging.info("[ACOUSTIC GATE] %s", json.dumps(decision, ensure_ascii=False))
                if decision.get("reject"):
                    details["small_status"] = "skipped_acoustic_background"
                    details["medium_status"] = "skipped_acoustic_background"
                    return "rejected", "", "acoustic_background", details
            command, decision, route = self._fast_voice_command(text, model, has_wake, followup)
            if command and model == "small" and details.get("tiny"):
                intent = next((k for k,v in ML_COMMANDS.items() if v == command), "unknown")
                if fast_command_conflicts(details["tiny"], intent):
                    command = None
                    details["small_status"] = "conflict_with_tiny"
            if command:
                details["ml"] = decision
                details["medium_status"] = "skipped_fast_command"
                if model == "tiny":
                    details["small_status"] = "skipped_fast_command"
                return "command", command, route, details
            # Both fast decoders must hear only wake before a quick greeting.
            # A possible command in either transcript keeps the original PCM for Medium.
            if (not followup and model == "small" and has_wake and not body
                    and wake_hits.get("tiny") and not bodies.get("tiny")):
                details["medium_status"] = "skipped_agreed_wake_only"
                return "wake", "", "tiny_small_wake_only", details

        if not followup and not any(wake_hits.values()):
            details["medium_status"] = "skipped_no_wake"
            return "rejected", "", "tiny_small_rejected_wake", details
        logging.info("[ASR FALLBACK] Medium same PCM; tiny_wake=%s small_wake=%s followup=%s",
                     wake_hits.get("tiny"), wake_hits.get("small"), followup)
        stamp = time.monotonic()
        medium = self.transcribe_command_bytes(pcm)
        details.update(medium=medium, medium_sec=round(time.monotonic()-stamp, 3),
                       medium_status="decoded" if medium else "empty_or_unavailable")
        if not self.is_ai_mode_active():
            return "rejected", "", "cancelled_mode", details
        if not medium:
            return "rejected", "", "medium_empty", details
        medium_wake, body = self.check_and_strip_wake_word(medium)
        details["medium_wake"] = medium_wake
        if not followup and self._requires_wake_each_turn() and not medium_wake:
            return "rejected", "", "medium_rejected_wake", details
        if medium_wake and not body:
            return "wake", "", "medium_wake_only", details
        return "command", body if medium_wake else medium, (
            "medium_followup" if followup else "medium_command"), details

    def _log_voice_test(self, pcm, started, route, **details):
        record = {
            "timestamp": datetime.now().astimezone().isoformat(),
            "route": route,
            "audio_sec": round(len(pcm) / 32000, 3),
            "processing_sec": round(time.monotonic() - started, 3),
            **details,
        }
        if "reply" in details:
            record["hardware"] = list(self._turn_hardware_results)
        logging.info("[VOICE TEST] %s", json.dumps(record, ensure_ascii=False))
        if "tiny" not in details and "medium" not in details:
            return
        record.setdefault("tiny", None)
        record.setdefault("small", None)
        record.setdefault("medium", None)
        try:
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "logs", "voice_transcripts.jsonl")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            logging.exception("[VOICE DATA] Cannot save transcript")
    def run_step(self):
        self.ensure_models_loaded()

        if not self.coord.wait_for_esp_connection(timeout=1.0):
            time.sleep(0.5)
            return

        if not self.is_ai_mode_active():
            return

        lookup_reply = self.info_tools.poll()
        if lookup_reply:
            if self.info_tools.waiting_place_until > time.monotonic():
                self.ctx.awaiting_command_after_wake = True
            self.ctx.add_chat_turn("Kết quả tra cứu", lookup_reply)
            self.coord.speak_to_esp_speaker(lookup_reply)
            if self.is_ai_mode_active():
                self._finish_reply()
            return

        if self.ctx.session.expire():
            self.ctx.emotion_scanned_for_session = False
            self.ctx.pending_action = None
            self.ctx.awaiting_command_after_wake = False
            self.ctx.active_conversation_until = 0.0
            logging.info("[SESSION] Hết thời gian tương tác; vẫn nghe wake word")
            self._execute_hardware_command("ui", "trạng thái ngủ", {"ui_state": "[SLEEP] VAN NGHE 'E TRO LY'"}, required_mode="ai")

        # 1. XÁC NHẬN CÓ NGƯỜI TỪ RD-04 & CHỈ CHỤP 1 LẦN TRONG 1 PHIÊN TRÒ CHUYỆN
        person_present = self.coord.person_near_event.is_set() or self.ctx.radar_detected
        if self.coord.person_near_event.is_set():
            self.ctx.session.presence_armed = True
            self.coord.person_near_event.clear()

        presence_trigger = self.ctx.session.observe_presence(person_present)
        if self.ctx.radar_detected and ((presence_trigger and not self.ctx.emotion_scanned_for_session) or self.ctx.force_emotion_scan):
            self.ctx.force_emotion_scan = False
            self.run_emotion_priority_flow()
            return

        # 2. CỬA SỔ HỘI THOẠI TRỰC TIẾP
        # A live session retains context, but does not keep the microphone
        # accepting commands after the follow-up window has closed.
        if self._requires_wake_each_turn():
            if self.ctx.awaiting_command_after_wake and time.monotonic() >= self.ctx.active_conversation_until:
                self.ctx.awaiting_command_after_wake = False
                self.ctx.active_conversation_until = 0.0
            in_direct_window = self.ctx.awaiting_command_after_wake
        else:
            in_direct_window = (
                self.ctx.pending_action is not None
                or self.ctx.awaiting_command_after_wake
                or (time.monotonic() < self.ctx.active_conversation_until)
            )

        pcm = self.coord.listen_continuous_vad_pcm()
        if not self.is_ai_mode_active() or not pcm:
            return
        started = time.monotonic()
        if in_direct_window:
            self.ctx.awaiting_command_after_wake = False
        kind, text, route, details = self._recognize_voice_capture(pcm, followup=in_direct_window)
        if not self.is_ai_mode_active():
            self._log_voice_test(pcm, started, "cancelled_mode", **details)
            return
        if kind == "rejected":
            self._log_voice_test(pcm, started, route, **details)
            if in_direct_window:
                self.ctx.pending_action = None
                self.ctx.active_conversation_until = 0.0
            self.coord.set_display("WAKE")
            return
        self.ctx.session.begin()
        self.ctx.touch_activity()
        if kind == "wake":
            self._log_voice_test(pcm, started, route, **details)
            if self.ctx.radar_detected and not self.ctx.emotion_scanned_for_session:
                self.run_emotion_priority_flow()
                return
            self.coord.speak_to_esp_speaker("Dạ, tôi nghe?")
            if self.is_ai_mode_active():
                self.ctx.awaiting_command_after_wake = True
                self.ctx.open_direct_command_window(duration=self.cfg["FOLLOWUP_WINDOW_SEC"])
                self.coord.set_display("LISTEN")
            return
        reply = self.process_user_speech(text)
        self._log_voice_test(pcm, started, route, command=text, reply=str(reply), **details)
        self.coord.speak_to_esp_speaker(reply)
        if self.is_ai_mode_active():
            self._finish_reply()
