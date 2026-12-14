#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Điều phối giao dịch ESP, PCM theo độ dài và ảnh gắn mã yêu cầu.

Giữ nguyên xác nhận req_id của thiết bị và đồng bộ trạng thái ThingSpeak.
"""

import os
import re
import time
import json
import uuid
import math
from collections import deque
from functools import wraps
from urllib.parse import urlencode
import socket
import logging
import threading
import queue
import subprocess
import shutil
import tempfile
from pathlib import Path
from datetime import datetime
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn

try:
    import cv2
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False

try:
    import paho.mqtt.client as mqtt
    MQTT_AVAILABLE = True
except ImportError:
    MQTT_AVAILABLE = False

from manual_mode import ManualModeController
from app_assistant import execute_assistant
from private_mqtt import PrivateMqtt, load_config as load_private_mqtt_config
from ai_mode import AIModeController
from wire_protocol import EspStreamParser
from speech_cache import edge_cached, varied_reply
from conversation import ConversationSession
from sensor_average import SensorAverage

# =====================================================
# 1. CẤU HÌNH HỆ THỐNG
# =====================================================
CONFIG = {
    "TCP_PORT": 5000,
    "HTTP_CAM_PORT": 8000,
    "OLLAMA_URL": "http://127.0.0.1:11434/api/generate",
    "OLLAMA_CHAT_URL": "http://127.0.0.1:11434/api/chat",
    "OLLAMA_MODEL": "smart-home-qwen-v2",

    "WAKE_SIZE": "tiny",
    "WAKE_TIMEOUT_SEC": 6.0,
    "REQUIRE_WAKE_EACH_TURN": True,
    "TINY_FAST_COMMANDS": True,
    "VOICE_ML_ENABLED": True,  # Retrained Tiny/Small text models; wake may precede or follow the command.
    "SMALL_FALLBACK_ENABLED": True,  # Independent wake/command rescue before Medium.
    "ACOUSTIC_GATE_ENABLED": True,  # Only reject validated noise after Tiny misses wake; follow-ups bypass.
    "WHISPER_SIZE": "medium",
    "CPU_THREADS": 4,
    "STT_TIMEOUT_SEC": 25.0,
    "LLM_CONTEXT_TOKENS": 4096,
    "LLM_MAX_TOKENS": 160,
    "LLM_TIMEOUT_SEC": 30.0,
    "SESSION_IDLE_SECONDS": 180.0,
    "ESP_RX_IDLE_TIMEOUT_SEC": 45.0,
    "REPORTED_DEVICE_STATE_MAX_AGE_SEC": 10.0,

    "DIRECT_RECORD_SECONDS": 4,
    "VAD_LISTEN_WINDOW_SEC": 6,
    "MIN_MIC_PEAK": 1800,
    "MIN_MIC_RMS": 220,
    "WAKE_ENERGY_GATE": (3357, 478),  # Minimum peak and floored RMS from W001-W010 speech samples.
    "MAX_AUDIO_SEGMENT_BYTES": 88000,
    "ESP32_CAM_RESET_GPIO": 17,

    "FOLLOWUP_WINDOW_SEC": 15.0,

    "YOLO_ONNX_PATH": os.path.expanduser("~/smart_home_ai/best.onnx"),
    "YOLO_PT_PATH": os.path.expanduser("~/smart_home_ai/best.pt"),
    "YOLO_IMGSZ": 640,
    "EMOTION_CONF_THRESHOLD": 0.25,
    "EMOTION_SCAN_SECONDS": 15.0,
    "EMOTION_MAX_FRAMES": 15,
    "EMOTION_MIN_VOTES": 2,
    "SHOW_GUI_WINDOW": True,
    "IMAGE_SAVE_DIR": os.path.expanduser("~/received_images"),

    "MUSIC_BASE_DIR": os.path.expanduser("~/smart_home_ai/music"),
    "MUSIC_FALLBACK_DIR": os.path.expanduser("~/Music"),
    "PIPER_MODEL_HQ": os.path.expanduser("~/smart_home_ai/tts_model/vi_VN-25hours_single-low.onnx"),
    "PIPER_MODEL_VIVOS": os.path.expanduser("~/smart_home_ai/tts_model/vi_VN-vivos-x_low.onnx"),
    "PIPER_BIN": shutil.which("piper") or os.path.expanduser("~/.local/bin/piper"),
    "EDGE_TTS_VOICE": "vi-VN-HoaiMyNeural",
    "EDGE_TTS_BIN": shutil.which("edge-tts") or str(
        Path.home() / "smart_home_ai" / ".venv-edge-tts" / "bin" / "edge-tts"
    ),

    "SECRETS_FILE": os.path.expanduser("~/smart_home_ai/mqtt_secrets.json"),
    "MQTT_MIN_PUBLISH_INTERVAL": 20.0,
    "MQTT_HEARTBEAT_INTERVAL": 20.0,
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
# Persist runtime diagnostics even when started from Thonny.
from logging.handlers import RotatingFileHandler
runtime_log = Path(__file__).resolve().parent / "logs" / "voice_runtime.log"
runtime_log.parent.mkdir(parents=True, exist_ok=True)
root_logger = logging.getLogger()
if not any(getattr(handler, "baseFilename", None) == str(runtime_log)
           for handler in root_logger.handlers):
    voice_handler = RotatingFileHandler(
        runtime_log, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    voice_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    root_logger.addHandler(voice_handler)
root_logger.setLevel(logging.INFO)

logging.getLogger("faster_whisper").setLevel(logging.WARNING)


def load_mqtt_secrets():
    secrets = {
        "broker": os.environ.get("TS_MQTT_BROKER", "mqtt3.thingspeak.com"),
        "port": int(os.environ.get("TS_MQTT_PORT", "1883")),
        "telemetry_channel_id": os.environ.get("TS_TELE_CHANNEL", ""),
        "command_channel_id": os.environ.get("TS_CMD_CHANNEL", ""),
        "client_id": os.environ.get("TS_MQTT_CLIENT_ID", ""),
        "username": os.environ.get("TS_MQTT_USERNAME", ""),
        "password": os.environ.get("TS_MQTT_PASSWORD", ""),
    }
    if os.path.exists(CONFIG["SECRETS_FILE"]):
        try:
            with open(CONFIG["SECRETS_FILE"], "r", encoding="utf-8") as f:
                file_data = json.load(f)
                secrets.update({k: v for k, v in file_data.items() if v})
        except Exception as e:
            logging.error(f"Lỗi đọc file mqtt_secrets.json: {e}")
    return secrets


class CommandResult(str):
    def __new__(cls, message, ok=False, req_id=None, evidence=None):
        value = super().__new__(cls, message)
        value.ok = ok
        value.req_id = req_id
        value.evidence = evidence or {}
        return value


def bus_transaction(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        with self.cmd_exec_lock:
            return method(self, *args, **kwargs)
    return run


class SharedSmartHomeContext:
    def __init__(self):
        self.lock = threading.Lock()
        self.sensor_average = SensorAverage()
        self.session = ConversationSession(CONFIG["SESSION_IDLE_SECONDS"])
        self.temp = 27.0
        self.hum = 50.0
        self.radar_detected = False
        self.last_person_seen_time = 0.0

        self.fan = 0
        self.light = 0
        self.ac_power = 0
        self.ac_temp = 25
        self.auto_mode = 1

        self.esp_connected = False
        self.has_real_sensor = False
        self.last_esp_rx_time = 0.0
        self.last_esp_rx_monotonic = 0.0
        self.reported_state_times = {}

        self.prev_fan = 170
        self.prev_light = 180

        self.detected_emotion = None
        self.emotion_conf = 0.0
        self.emotion_scanned_for_session = False
        self.force_emotion_scan = False

        self.last_interaction_time = time.monotonic()
        self.active_conversation_until = 0.0
        self.awaiting_command_after_wake = False
        self.consecutive_silence_count = 0

        self.last_device = None
        self.pending_action = None
        self.action_log = []
        self.chat_history = []

    def pwm_to_fan_level(self, pwm_val=None):
        v = self.fan if pwm_val is None else pwm_val
        if v <= 0: return 0
        if v <= 95: return 1
        if v <= 185: return 2
        return 3

    def fan_level_to_pwm(self, value):
        v = float(value)
        if not math.isfinite(v) or not v.is_integer() or not 0 <= v <= 3:
            raise ValueError("Quạt chỉ nhận mức 0, 1, 2, 3")
        return (0, 85, 170, 255)[int(v)]

    def light_pct_to_pwm(self, value):
        v = float(value)
        if not math.isfinite(v) or not 0 <= v <= 100:
            raise ValueError("Độ sáng cần nằm trong 0–100%")
        return int(round(v * 255 / 100))

    def touch_activity(self):
        now = time.monotonic()
        self.last_interaction_time = now
        self.session.touch()
        self.consecutive_silence_count = 0

    def open_direct_command_window(self, duration=15.0):
        now = time.monotonic()
        self.last_interaction_time = now
        self.session.touch()
        self.active_conversation_until = now + duration
        self.consecutive_silence_count = 0

    def record_device_action(self, device, description):
        now_str = datetime.now().strftime("%H:%M")
        self.action_log.append(f"Lúc {now_str}: Đã {description}")
        if len(self.action_log) > 10:
            self.action_log.pop(0)
        if device in ["fan", "light", "ac", "music"]:
            self.last_device = device

    def get_action_log_summary(self):
        if not self.action_log:
            return "Từ lúc khởi động đến giờ bạn chưa bật hay tắt thiết bị nào."
        return "Các thao tác bạn vừa thực hiện gồm: " + "; ".join(self.action_log[-4:]) + "."

    def add_chat_turn(self, user_msg, bot_msg):
        with self.lock:
            self.chat_history.append({"user": str(user_msg)[:800], "bot": str(bot_msg)[:1000]})
            self.chat_history = self.chat_history[-12:]

    def chat_messages_for_llm(self, max_chars=6500):
        with self.lock:
            turns = list(self.chat_history)
        selected = []
        used = 0
        for turn in reversed(turns):
            size = len(turn["user"]) + len(turn["bot"])
            if used + size > max_chars:
                break
            selected.append(turn)
            used += size
        return [message for turn in reversed(selected) for message in (
            {"role": "user", "content": turn["user"]},
            {"role": "assistant", "content": turn["bot"]},
        )]

    def format_chat_history_for_llm(self):
        if not self.chat_history:
            return "Chưa có lượt trò chuyện nào trước đó."
        return "\n".join([f"- Người dùng: {t['user']}\n- Trợ lý: {t['bot']}" for t in self.chat_history[-4:]])

    def update_from_hardware(self, data):
        if isinstance(data, dict) and (data.get("sensor_valid") is False or data.get("sensor_valid") == 0):
            data = {key: value for key, value in data.items() if key not in ("temp", "hum")}

        if not isinstance(data, dict):
            raise ValueError("Telemetry phải là JSON object")
        # Validate the whole packet before changing UI-visible state.
        ranges = {"temp": (-40, 85), "hum": (0, 100), "fan": (0, 255),
                  "light": (0, 255), "ac_power": (0, 1), "ac_temp": (16, 30), "radar": (0, 1)}
        for key, (low, high) in ranges.items():
            if key not in data:
                continue
            value = float(data[key])
            if not math.isfinite(value) or not low <= value <= high:
                raise ValueError(f"Telemetry {key} ngoài khoảng hợp lệ")
            if key not in ("temp", "hum") and not value.is_integer():
                raise ValueError(f"Telemetry {key} phải nguyên")
        self.sensor_average.observe(data)
        if data.get("sensor_valid") and "temp" in data and "hum" in data:
            self.sensor_measured_at = time.monotonic()
        with self.lock:
            changed = (not self.esp_connected) or (not self.has_real_sensor)
            self.esp_connected = True
            self.last_esp_rx_time = time.time()
            self.last_esp_rx_monotonic = time.monotonic()

            if "temp" in data:
                val = float(data["temp"])
                if abs(val - self.temp) >= 0.2 or not self.has_real_sensor:
                    changed = True
                self.temp = val
                self.has_real_sensor = True
            if "hum" in data:
                val = float(data["hum"])
                if abs(val - self.hum) >= 0.5 or not self.has_real_sensor:
                    changed = True
                self.hum = val
                self.has_real_sensor = True

            if "radar" in data:
                self.radar_detected = bool(int(data["radar"]) == 1)
                if self.radar_detected:
                    self.last_person_seen_time = time.time()
            elif "dist" in data:
                self.radar_detected = (2.0 < float(data["dist"]) < 100.0)
                if self.radar_detected:
                    self.last_person_seen_time = time.time()

            if "fan" in data:
                new_f = int(data["fan"])
                if new_f != self.fan: changed = True
                if new_f > 0: self.prev_fan = new_f
                self.fan = new_f
            if "light" in data:
                new_l = int(data["light"])
                if new_l != self.light: changed = True
                if new_l > 0: self.prev_light = new_l
                self.light = new_l
            if "ac_power" in data:
                new_acp = int(data["ac_power"])
                if new_acp != self.ac_power: changed = True
                self.ac_power = new_acp
            if "ac_temp" in data:
                new_act = int(data["ac_temp"])
                if new_act != self.ac_temp: changed = True
                self.ac_temp = new_act

            for key in ("fan", "light", "ac_power", "ac_temp"):
                if key in data:
                    self.reported_state_times[key] = self.last_esp_rx_monotonic

            return changed

    def unchanged_pwm_reply(self, device, payload, max_age=10.0):
        """Only fresh hardware-reported PWM can prove an unchanged request.

        IR AC is intentionally excluded: a remembered transmit state does not
        prove the physical air conditioner received the preceding IR command.
        """
        if device not in ("light", "fan") or set(payload) != {device}:
            return None
        desired = payload[device]
        if type(desired) is not int or not 0 <= desired <= 255:
            return None
        with self.lock:
            reported_at = self.reported_state_times.get(device)
            if not self.esp_connected or reported_at is None or time.monotonic()-reported_at > max_age:
                return None
            if getattr(self, device) != desired:
                return None
            self.last_device = device
            label = "Đèn" if device == "light" else "Quạt"
            if desired == 0:
                return f"{label} đang tắt rồi."
            return f"{label} đang bật ở mức {round(desired*100/255)} phần trăm rồi."

    def full_context_for_llm(self, music_player):
        fan_pct = int((self.fan * 100) / 255)
        fan_str = f"ĐANG BẬT ({fan_pct}%)" if self.fan > 0 else "ĐANG TẮT"
        light_pct = int((self.light * 100) / 255)
        light_str = f"ĐANG BẬT ({light_pct}%)" if self.light > 0 else "ĐANG TẮT"
        ac_str = f"ĐANG BẬT ({self.ac_temp} độ C)" if self.ac_power > 0 else "ĐANG TẮT"
        music_str = f"ĐANG PHÁT ({music_player.current_mood})" if music_player.is_playing else "ĐANG TẮT"
        emo_str = f"{self.detected_emotion} ({int(self.emotion_conf*100)}%)" if self.detected_emotion else "chưa quét"
        radar_str = "CÓ NGƯỜI" if self.radar_detected else "KHÔNG CÓ NGƯỜI"
        actions_str = "; ".join(self.action_log[-4:]) if self.action_log else "Chưa có thao tác nào"

        return (
            f"- Nhiệt độ: {self.temp} độ C | Độ ẩm: {self.hum}% | Cảm biến RD-04: {radar_str}\n"
            f"- Thiết bị: Quạt={fan_str}, Đèn={light_str}, Máy lạnh={ac_str}, Nhạc={music_str}\n"
            f"- Cảm xúc người dùng: {emo_str}\n"
            f"- Lịch sử thao tác: {actions_str}"
        )


class ThingSpeakBridge:
    def __init__(self, coordinator, secrets):
        self.coord = coordinator
        self.ctx = coordinator.ctx
        self.secrets = secrets
        self.client = None
        self.connected = False
        self.publish_event = threading.Event()
        self.immediate_flag = False
        self.last_publish_time = time.time()
        self.last_published_snap = None
        self.seen_commands = deque(maxlen=1024)

    def start(self):
        if not MQTT_AVAILABLE or not all(self.secrets.get(key) for key in (
                "client_id", "username", "password", "telemetry_channel_id", "command_channel_id")):
            logging.warning("[THINGSPEAK] Chưa cấu hình đủ thông tin MQTT trong mqtt_secrets.json!")
            return

        if hasattr(mqtt, "CallbackAPIVersion"):
            try:
                self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.secrets["client_id"], clean_session=True)
            except Exception:
                self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION1, client_id=self.secrets["client_id"], clean_session=True)
        else:
            self.client = mqtt.Client(client_id=self.secrets["client_id"], clean_session=True)

        self.client.username_pw_set(self.secrets["username"], self.secrets["password"])
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message

        threading.Thread(target=self._mqtt_loop, daemon=True).start()
        threading.Thread(target=self._publisher_worker, daemon=True).start()

    def _mqtt_loop(self):
        while True:
            try:
                self.client.connect(self.secrets["broker"], self.secrets["port"], keepalive=60)
                self.client.loop_forever()
            except Exception:
                self.connected = False
                time.sleep(5.0)

    def _on_connect(self, client, userdata, flags, rc, *args, **kwargs):
        self.connected = (rc == 0)
        if not self.connected:
            logging.error("MQTT từ chối kết nối: %s", rc)
            return
        client.subscribe(f"channels/{self.secrets['command_channel_id']}/subscribe", qos=0)
        self.request_publish(immediate=True)

    def _on_disconnect(self, client, userdata, *args, **kwargs):
        self.connected = False

    def request_publish(self, immediate=False):
        if immediate:
            self.immediate_flag = True
        self.publish_event.set()

    def _on_message(self, client, userdata, msg):
        try:
            if getattr(self.coord, "private_mqtt", None):
                return  # Dedicated transport owns commands; no cross-broker replay.
            if msg.topic != f"channels/{self.secrets['command_channel_id']}/subscribe":
                return
            data = json.loads(msg.payload.decode("utf-8"))
            status = str(data.get("status") or "")
            if not status.startswith("CMD_APP:"):
                return
            meta = json.loads(status[len("CMD_APP:"):])
            target = meta.get("target")
            if target not in ("fan", "light", "ac", "mode", "scenario", "assistant"):
                return
            timestamp = float(meta["ts"]) / 1000.0
            if not math.isfinite(timestamp) or not -30 <= time.time() - timestamp <= 120:
                return
            command_id = str(meta.get("id") or data.get("entry_id") or "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,24}", command_id):
                return
            if command_id in self.seen_commands:
                self.request_publish(immediate=True)
                return
            fields = {"fan_level": "field1", "light_pct": "field2", "ac_power": "field4", "ac_temp": "field6", "auto_mode": "field7"}
            payload = {key: data[field] for key, field in fields.items() if data.get(field) not in (None, "")}
            self.coord.enqueue_app_command(target, payload, command_id)
            self.seen_commands.append(command_id)
        except Exception as exc:
            logging.warning("Bản tin lệnh không hợp lệ: %s", exc)

    def _publish_now(self):
        if not self.connected or not self.client:
            return False

        tele_topic = f"channels/{self.secrets['telemetry_channel_id']}/publish"
        hw_tag = "ONLINE" if self.ctx.esp_connected else "OFFLINE"
        fan_lv = self.ctx.pwm_to_fan_level(self.ctx.fan)
        light_pct = int(round((self.ctx.light * 100.0) / 255.0))
        ac_pwr = 1 if self.ctx.ac_power > 0 else 0
        ac_tmp = int(self.ctx.ac_temp)
        mode_int = 1 if self.coord.get_mode() == "ai" else 0

        average = self.ctx.sensor_average.snapshot()
        fields = {
            "field3": fan_lv, "field4": light_pct, "field5": ac_pwr,
            "field6": ac_tmp, "field7": mode_int,
            "status": f"SRC_PI5|hw:{hw_tag}|mode:{self.coord.get_mode()}|emo:{self.ctx.detected_emotion or 'none'}|caps:assistant_v1|acks:{self.coord.ack_summary()}"
        }
        if average[2]:
            fields["field1"] = f"{average[0] / average[2]:.1f}"
            fields["field2"] = f"{average[1] / average[2]:.1f}"
        payload = urlencode(fields)

        try:
            info = self.client.publish(tele_topic, payload=payload, qos=0)
            if info.rc == mqtt.MQTT_ERR_SUCCESS:
                self.ctx.sensor_average.commit(average)
                self.last_publish_time = time.time()
                self.last_published_snap = (self.ctx.esp_connected, round(self.ctx.temp, 1), round(self.ctx.hum, 1), fan_lv, light_pct, ac_pwr, ac_tmp, mode_int)
                logging.info(f"[THINGSPEAK PUBLISH ({hw_tag} | Mode={self.coord.get_mode().upper()})] -> {payload}")
                return True
        except Exception as e:
            logging.error(f"[THINGSPEAK] Lỗi Publish: {e}")
        return False

    def _publisher_worker(self):
        min_interval = CONFIG["MQTT_MIN_PUBLISH_INTERVAL"]
        heartbeat = CONFIG["MQTT_HEARTBEAT_INTERVAL"]

        while True:
            self.publish_event.wait(timeout=1.0)
            if not self.connected:
                time.sleep(1.0)
                continue

            now = time.time()
            elapsed = now - self.last_publish_time
            mode_int = 1 if self.coord.get_mode() == "ai" else 0
            cur_snap = (self.ctx.esp_connected, round(self.ctx.temp, 1), round(self.ctx.hum, 1), self.ctx.pwm_to_fan_level(self.ctx.fan), int(round((self.ctx.light * 100.0) / 255.0)), 1 if self.ctx.ac_power > 0 else 0, int(self.ctx.ac_temp), mode_int)

            changed = (cur_snap != self.last_published_snap)
            if elapsed >= max(20.0, min_interval):
                self.immediate_flag = False
                self.publish_event.clear()
                self._publish_now()
            else:
                time.sleep(0.4)


class SystemCoordinator:
    def __init__(self):
        self.config = CONFIG
        self.ctx = SharedSmartHomeContext()
        self.secrets = load_mqtt_secrets()

        self._mode = "manual" if os.environ.get("SMARTHOME_START_MODE") == "manual" else "ai"
        self.ctx.auto_mode = int(self._mode == "ai")
        self.mode_lock = threading.Lock()
        self.mode_changed_event = threading.Event()

        self.client_socket = None
        self.socket_lock = threading.Lock()

        self.cmd_exec_lock = threading.RLock()
        self.pending_acks = {}
        self.pending_acks_lock = threading.Lock()
        self.app_cmd_queue = queue.Queue(maxsize=64)
        self.app_results = deque(maxlen=5)
        self.result_lock = threading.Lock()

        self.voice_queue = queue.Queue(maxsize=2)
        self.state_queue = queue.Queue(maxsize=8)
        self.camera_lock = threading.Lock()
        self.camera_result_lock = threading.Lock()
        self.camera_request_id = None
        self.camera_result = None
        self.camera_event = threading.Event()
        self.gui_frame_queue = queue.Queue(maxsize=2)

        self.ack_rec_event = threading.Event()
        self.ack_vad_event = threading.Event()
        self.vad_timeout_event = threading.Event()
        self.person_near_event = threading.Event()
        self.audio_ready_event = threading.Event()
        self.play_done_event = threading.Event()

        self.receiving_voice_active = False
        self.esp_in_vad = False

        self.piper_model = CONFIG["PIPER_MODEL_HQ"] if os.path.exists(CONFIG["PIPER_MODEL_HQ"]) else CONFIG["PIPER_MODEL_VIVOS"]

        self.thingspeak = ThingSpeakBridge(self, self.secrets)
        self.manual_controller = ManualModeController(self)
        self.ai_controller = AIModeController(self)
        private_config = load_private_mqtt_config()
        self.private_mqtt = PrivateMqtt(self, private_config) if private_config else None

    def get_mode(self):
        with self.mode_lock:
            return self._mode

    def set_mode(self, new_mode):
        new_mode = "ai" if new_mode == "ai" else "manual"
        with self.mode_lock:
            old_mode = self._mode
            if old_mode == new_mode:
                return True
            self._mode = new_mode
            self.ctx.auto_mode = 1 if new_mode == "ai" else 0
            self.mode_changed_event.set()

        logging.info(f"===> [CHUYỂN CHẾ ĐỘ] {old_mode.upper()} -> {new_mode.upper()} <===")
        if new_mode == "manual":
            self.person_near_event.clear()
            self.ai_controller.on_exit_ai_mode()
            result = self.execute_hardware_command("ui", "chế độ thủ công", {"mode": "MANUAL", "ui_state": "[MANUAL] DIEU KHIEN QUA APP"})
        else:
            self.ctx.touch_activity()
            self.ctx.emotion_scanned_for_session = False
            self.ctx.session.end()
            self.ctx.session.presence_armed = True
            self.person_near_event.clear()
            result = self.execute_hardware_command("ui", "chế độ AI tự động", {"mode": "AI", "ui_state": "[AI SAN SANG] GOI 'E TRO LY' NGAY"})

        if not result.ok:
            with self.mode_lock:
                self._mode = old_mode
                self.ctx.auto_mode = 1 if old_mode == "ai" else 0
        self.thingspeak.request_publish(immediate=True)
        return result.ok

    def enqueue_app_command(self, target, data_dict, command_id):
        self.app_cmd_queue.put_nowait({"target": target, "data": data_dict, "id": command_id})

    def ack_summary(self):
        with self.result_lock:
            return ",".join(f"{key}={value}" for key, value in self.app_results)

    def record_app_result(self, command_id, ok):
        if self.private_mqtt:
            self.private_mqtt.finish(command_id, ok)
        with self.result_lock:
            self.app_results.append((command_id, "OK" if ok else "ERROR"))
        self.thingspeak.request_publish(immediate=True)

    def _app_command_worker(self):
        while True:
            cmd = self.app_cmd_queue.get()
            ok = False
            try:
                if cmd.get("expires_at", float("inf")) < time.time():
                    raise ValueError("Expired app command")
                if cmd["target"] == "mode":
                    value = float(cmd["data"]["auto_mode"])
                    if value not in (0, 1):
                        raise ValueError("Sai chế độ")
                    ok = self.set_mode("ai" if value == 1 else "manual")
                elif cmd["target"] == "assistant":
                    ok = execute_assistant(self, cmd["data"])
                else:
                    ok = self.manual_controller.handle_app_command(cmd)
            except Exception:
                logging.exception("Lỗi thực thi lệnh App")
            finally:
                self.record_app_result(cmd["id"], ok)
                self.app_cmd_queue.task_done()

    def wait_for_esp_connection(self, timeout=2.0):
        t0 = time.monotonic()
        while (time.monotonic() - t0) < timeout:
            with self.socket_lock:
                if self.client_socket is not None and self.ctx.esp_connected:
                    return True
            time.sleep(0.08)
        return False

    def set_display(self, state):
        if self.get_mode() == "ai":
            self.send_line_to_esp("[UI:" + state + "]")

    def send_line_to_esp(self, line_str):
        failed_socket = None
        with self.socket_lock:
            if not self.client_socket:
                return False
            try:
                clean_msg = line_str.strip() + "\n"
                self.client_socket.sendall(clean_msg.encode("utf-8"))
                return True
            except OSError as e:
                logging.error(f"Lỗi gửi TCP: {e}")
                failed_socket = self.client_socket
        self.disconnect_esp("Gửi TCP thất bại; chờ ESP kết nối lại",
                            expected_socket=failed_socket)
        return False

    def execute_hardware_command(self, device, action_desc, payload_dict, required_mode=None):
        with self.cmd_exec_lock:
            if required_mode and self.get_mode() != required_mode:
                return CommandResult("Đã đổi chế độ; lệnh chưa thực hiện.")
            if not self.ctx.esp_connected:
                return CommandResult(f"Đang mất kết nối ESP32 nên chưa thể {action_desc}.")

            unchanged = self.ctx.unchanged_pwm_reply(device, payload_dict,
                self.config.get("REPORTED_DEVICE_STATE_MAX_AGE_SEC", 10.0))
            if unchanged:
                logging.info("[GIỮ TRẠNG THÁI] %s", unchanged)
                return CommandResult(unchanged, True, evidence={"source": "fresh_reported_state"})

            req_id = f"req_{uuid.uuid4().hex[:6]}"
            cmd_obj = {"req_id": req_id, "device": device}
            cmd_obj.update(payload_dict)

            ack_evt = threading.Event()
            with self.pending_acks_lock:
                self.pending_acks[req_id] = {"event": ack_evt, "data": None}

            logging.info(f"[GỬI LỆNH PHẦN CỨNG] {action_desc} -> {cmd_obj}")
            started = time.monotonic()
            expected_state = {k: payload_dict[k] for k in ("fan", "light", "mode") if k in payload_dict}
            if "ac" in payload_dict:
                expected_state.update(ac_power=payload_dict["ac"]["power"], ac_temp=payload_dict["ac"]["temp"])

            try:
                for attempt in range(1, 3):
                    if required_mode and self.get_mode() != required_mode:
                        return CommandResult("Đã đổi chế độ; lệnh chưa được xác nhận.", req_id=req_id)
                    sent = self.send_line_to_esp(f"[CMD:{json.dumps(cmd_obj)}]")
                    logging.info("[CMD TX] req_id=%s attempt=%d sent=%s target=%s", req_id, attempt, sent, expected_state)
                    if not sent:
                        time.sleep(0.15)
                        continue

                    if ack_evt.wait(timeout=2.5):
                        with self.pending_acks_lock:
                            ack_data = self.pending_acks.get(req_id, {}).get("data") or {}
                        evidence = {"source": "mcu_ack", "status": ack_data.get("status"),
                                    "reported": {k: ack_data.get(k) for k in expected_state},
                                    "target": expected_state, "elapsed_sec": round(time.monotonic()-started, 3)}
                        logging.info("[CMD ACK] req_id=%s evidence=%s", req_id, evidence)
                        if ack_data.get("status") == "OK":
                            if any(ack_data.get(k) != v for k, v in expected_state.items()):
                                logging.warning("[CMD UNCONFIRMED] req_id=%s ACK state missing or mismatched", req_id)
                                return CommandResult("ESP32 đã phản hồi nhưng chưa xác nhận đúng trạng thái yêu cầu.",
                                                     req_id=req_id, evidence=evidence)
                            if device in ["fan", "light", "ac"]:
                                self.ctx.record_device_action(device, action_desc)
                                self.thingspeak.request_publish(immediate=True)
                            return CommandResult(f"Đã {action_desc}.", True, req_id=req_id, evidence=evidence)
                        if ack_data.get("status") == "ERROR":
                            return CommandResult(f"ESP32 từ chối lệnh {action_desc}.", req_id=req_id, evidence=evidence)
                    logging.warning("[CMD WAIT] req_id=%s attempt=%d no valid ACK", req_id, attempt)
            finally:
                with self.pending_acks_lock:
                    self.pending_acks.pop(req_id, None)

            logging.warning("[CMD TIMEOUT] req_id=%s elapsed=%.3fs", req_id, time.monotonic()-started)
            return CommandResult(f"Chưa nhận được xác nhận ESP32 cho lệnh {action_desc}.", req_id=req_id)

    def sync_sensor_state(self):
        if not self.cmd_exec_lock.acquire(blocking=False):
            return False
        try:
            return self._sync_sensor_state()
        finally:
            self.cmd_exec_lock.release()

    def _sync_sensor_state(self):
        while not self.state_queue.empty():
            try:
                self.state_queue.get_nowait()
            except Exception:
                pass
        if not self.send_line_to_esp("[GET_STATE]"):
            return False
        try:
            self.state_queue.get(timeout=0.6)
            return True
        except queue.Empty:
            return False

    @bus_transaction
    def request_single_camera_snap(self, timeout=2.5):
        with self.camera_lock:
            request_id = uuid.uuid4().hex[:12]
            logging.info('[CAM SNAP TX] req_id=%s', request_id)
            with self.camera_result_lock:
                self.camera_request_id = request_id
                self.camera_result = None
                self.camera_event.clear()
            try:
                if not self.send_line_to_esp(f"[SNAP:{request_id}]"):
                    return None
                if self.camera_event.wait(timeout=timeout):
                    with self.camera_result_lock:
                        return self.camera_result
                logging.warning("Camera quá thời gian cho yêu cầu %s", request_id)
                # A timed-out camera may still own the gateway's SPI loop.
                # Drain that one request before audio/another SNAP can queue up.
                self.camera_event.wait(timeout=max(0.0, 7.5 - timeout))
                return None
            finally:
                with self.camera_result_lock:
                    self.camera_request_id = None

    def accept_camera_result(self, request_id, filepath):
        with self.camera_result_lock:
            if request_id != self.camera_request_id or request_id is None:
                return False
            if self.camera_event.is_set():
                return False
            self.camera_result = filepath
            self.camera_event.set()
            return True

    def push_gui_frame(self, frame):
        if not self.gui_frame_queue.full():
            self.gui_frame_queue.put(frame)

    @edge_cached
    def synthesize_edge_pcm(self, text):
        voice = self.config.get("EDGE_TTS_VOICE")
        edge_bin = self.config.get("EDGE_TTS_BIN")
        ffmpeg = shutil.which("ffmpeg")
        if not voice or not edge_bin or not os.path.isfile(edge_bin) or not ffmpeg:
            return b""

        try:
            with tempfile.TemporaryDirectory(prefix="smarthome-tts-") as directory:
                text_path = Path(directory) / "speech.txt"
                audio_path = Path(directory) / "speech.mp3"
                text_path.write_text(text, encoding="utf-8")
                subprocess.run(
                    [edge_bin, "--voice", voice, "--file", str(text_path),
                     "--write-media", str(audio_path)],
                    check=True, timeout=12, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                )
                result = subprocess.run(
                    [ffmpeg, "-nostdin", "-loglevel", "error", "-i", str(audio_path),
                     "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1"],
                    check=True, timeout=3, capture_output=True,
                )
                if result.stdout and len(result.stdout) % 2 == 0:
                    logging.info("[TTS] Edge TTS: %s", voice)
                    return result.stdout
        except (OSError, subprocess.SubprocessError) as exc:
            error = getattr(exc, "stderr", None) or b""
            if isinstance(error, bytes):
                error = error.decode("utf-8", errors="replace")
            logging.warning("[TTS] Edge TTS failed (%s), code=%s, detail=%s; using Piper",
                            type(exc).__name__, getattr(exc, "returncode", None),
                            str(error)[-3000:] or str(exc))
        return b""

    def synthesize_speech_pcm(self, text):
        """AI-only synthesis; no hardware or transport access."""
        if not text:
            return b""
        t = re.sub(r"°\s*[cC]", " độ C", text).replace("°", " độ ").replace("%", " phần trăm ")
        t = re.sub(r"(\d+)\.(\d+)", r"\1 phẩy \2", t)
        t = re.sub(r"(\d+),(\d+)", r"\1 phẩy \2", t)
        t = re.sub(r"[\*\"\'_#\[\]\(\)\{\}]", " ", t)
        clean_txt = re.sub(r"\s+", " ", t).strip()

        logging.info(f"[TTS] Tổng hợp câu: '{clean_txt}'")
        if not clean_txt:
            return b""
        pcm = self.synthesize_edge_pcm(clean_txt)
        if pcm:
            return pcm
        cmd = [self.config.get("PIPER_BIN", CONFIG["PIPER_BIN"]), "--model", self.piper_model, "--output-raw"]
        try:
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:
            logging.exception("Không chạy được Piper tại %s", cmd[0])
            return b""
        self.tts_process = p
        try:
            pcm_bytes, _ = p.communicate(input=clean_txt.encode("utf-8"), timeout=10.0)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            return b""
        finally:
            self.tts_process = None

        return pcm_bytes if p.returncode == 0 else b""

    @bus_transaction
    def speak_to_esp_speaker(self, text):
        if not text or not self.ctx.esp_connected or self.get_mode() != "ai":
            return
        self.set_display("SYNTHESIS")
        text = varied_reply(text)
        pcm_bytes = self.synthesize_speech_pcm(text)

        if not pcm_bytes:
            return

        self.set_display("SPEAKING")
        streaming = getattr(self, "audio_stream_capable", False)
        max_seg = 256000 if streaming else CONFIG["MAX_AUDIO_SEGMENT_BYTES"]
        for offset in range(0, len(pcm_bytes), max_seg):
            if self.get_mode() != "ai":
                return
            seg = pcm_bytes[offset:offset + max_seg]
            if len(seg) % 2 != 0:
                seg = seg[:-1]
            seg_len = len(seg)
            if seg_len == 0:
                continue

            self.audio_ready_event.clear()
            self.play_done_event.clear()
            # Retrying a header while an MCU expects PCM would play text as sound.
            if not self.send_line_to_esp(f"[AUDIO:{seg_len}]") or not self.audio_ready_event.wait(timeout=3.0):
                self.disconnect_esp("Không nhận READY_AUDIO; cần đồng bộ lại luồng")
                return

            with self.socket_lock:
                if not self.client_socket:
                    return
                try:
                    transfer_started = time.monotonic()
                    for i in range(0, seg_len, 2048):
                        if streaming:
                            delay = transfer_started + max(0, i - 16384) / 32000.0 - time.monotonic()
                            if delay > 0: time.sleep(delay)
                        self.client_socket.sendall(seg[i:i + 2048])
                        if not streaming: time.sleep(0.010)
                except Exception as e:
                    logging.error(f"Lỗi truyền audio: {e}")
                    # Shutdown directly while holding socket_lock.
                    try:
                        self.client_socket.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return

            play_time = (seg_len / 32000.0) + 2.5
            if not self.play_done_event.wait(timeout=play_time):
                self.disconnect_esp("Không nhận PLAY_DONE")
                return
            if not streaming: time.sleep(0.30)

        self.ctx.touch_activity()

    @bus_transaction
    def record_direct_pcm(self):
        sec = CONFIG["DIRECT_RECORD_SECONDS"]
        while not self.voice_queue.empty():
            try:
                self.voice_queue.get_nowait()
            except Exception:
                pass

        self.set_display("WAIT_COMMAND")
        self.ack_rec_event.clear()
        if not (self.send_line_to_esp(f"[RECORD:{sec}]") and self.ack_rec_event.wait(timeout=2.5)):
            time.sleep(0.3)
            return b""

        try:
            return self.voice_queue.get(timeout=sec + 5.0)
        except queue.Empty:
            return b""

    @bus_transaction
    def listen_continuous_vad_pcm(self):
        if self.get_mode() != "ai":
            return b""
        while not self.voice_queue.empty():
            try:
                self.voice_queue.get_nowait()
            except queue.Empty:
                break
        self.ack_vad_event.clear()
        self.vad_timeout_event.clear()
        self.set_display("WAIT_COMMAND" if self.ctx.awaiting_command_after_wake else "WAIT_WAKE")
        win_sec = CONFIG["VAD_LISTEN_WINDOW_SEC"]
        if not self.send_line_to_esp(f"[LISTEN_VAD:{win_sec}]"):
            return b""
        if not self.ack_vad_event.wait(timeout=3.0):
            self.disconnect_esp("VAD không xác nhận bắt đầu")
            return b""
        deadline = time.monotonic() + win_sec + 7.5
        cancelled = False
        while time.monotonic() < deadline:
            # A command/mode change must not race the next VAD request.
            if not cancelled and (self.get_mode() != "ai" or (
                self.person_near_event.is_set() and not self.ctx.emotion_scanned_for_session
            )):
                self.send_line_to_esp("[CANCEL_LISTEN]")
                cancelled = True
            try:
                pcm = self.voice_queue.get(timeout=0.04)
                self.esp_in_vad = False
                return pcm if not cancelled and self.get_mode() == "ai" else b""
            except queue.Empty:
                pass
            if self.vad_timeout_event.is_set() and not self.receiving_voice_active:
                self.esp_in_vad = False
                return b""
        self.disconnect_esp("VAD quá thời gian; cần đồng bộ lại luồng")
        return b""

    def disconnect_esp(self, reason, expected_socket=None):
        with self.socket_lock:
            sock = self.client_socket
            if expected_socket is not None and sock is not expected_socket:
                return
            self.client_socket = None
        if sock is not None:
            logging.warning("[TCP] %s", reason)
            with self.ctx.lock:
                self.ctx.esp_connected = False
                self.ctx.radar_detected = False
            self.person_near_event.clear()
            self.esp_in_vad = False
            self.vad_timeout_event.set()
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            # The TCP reader owns close() and parser cleanup in its finally block.

    @staticmethod
    def _put_latest(target_queue, item):
        try:
            target_queue.put_nowait(item)
        except queue.Full:
            try:
                target_queue.get_nowait()
            except queue.Empty:
                pass
            target_queue.put_nowait(item)

    def _handle_esp_line(self, line):
        if line == "[ACK_REC]":
            self.esp_in_vad = False
            self.ack_rec_event.set()
        elif line == "[ACK_VAD]":
            self.esp_in_vad = True
            self.ack_vad_event.set()
        elif line == "[VAD_TIMEOUT]":
            self.esp_in_vad = False
            self.vad_timeout_event.set()
        elif line == "[READY_AUDIO]":
            self.audio_ready_event.set()
        elif line == "[PLAY_DONE]":
            self.play_done_event.set()
        elif line == "[AUDIO_ERR]":
            self.disconnect_esp("MCU 2 từ chối hoặc nhận thiếu âm thanh")
        elif line.startswith("[SNAP_ERR:") and line.endswith("]"):
            logging.warning('[CAM SNAP ERROR] ESP refused capture/upload req_id=%s', line[10:-1])
            self.accept_camera_result(line[10:-1], None)
        elif line == "[PERSON_NEAR]":
            self.ctx.radar_detected = True
            self.ctx.last_person_seen_time = time.time()
            self.person_near_event.set()
        elif line.startswith(("[STATE:", "[TELE:", "[ACK:")) and line.endswith("]"):
            prefix, body = line[1:-1].split(":", 1)
            try:
                data = json.loads(body)
                self.audio_stream_capable = data.get("audio_stream") == 1
                if self.ctx.update_from_hardware(data):
                    self.thingspeak.request_publish(immediate=False)
                if prefix in ("STATE", "TELE"):
                    self._put_latest(self.state_queue, data)
                else:
                    req_id = data.get("req_id")
                    with self.pending_acks_lock:
                        if req_id in self.pending_acks:
                            self.pending_acks[req_id]["data"] = data
                            self.pending_acks[req_id]["event"].set()
                        else:
                            logging.info("[CMD LATE ACK] req_id=%s status=%s", req_id, data.get("status"))
            except (ValueError, TypeError, AttributeError):
                logging.warning("Bỏ qua telemetry/ACK không hợp lệ")

    def tcp_server_thread(self, srv):
        logging.info("[TCP SERVER] Chờ ESP32 tại cổng %s", CONFIG["TCP_PORT"])
        while True:
            sock, addr = srv.accept()
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(0.5)
            logging.info("[TCP] ESP32 kết nối từ %s", addr)
            with self.socket_lock:
                self.client_socket = sock
            self.ctx.sensor_average.sequence = None
            # A gateway TCP handshake alone does not confirm MCU 2 is online.
            with self.ctx.lock:
                self.ctx.esp_connected = False
                self.ctx.has_real_sensor = False
                self.ctx.reported_state_times.clear()
                self.ctx.radar_detected = False
            self.person_near_event.clear()
            self.esp_in_vad = False
            self.receiving_voice_active = False
            startup_mode = "AI" if self.get_mode() == "ai" else "MANUAL"
            self.send_line_to_esp("[CMD:" + json.dumps({
                "req_id": "mode_" + uuid.uuid4().hex[:12],
                "mode": startup_mode,
                "ui_state": "[AI SAN SANG] GOI E TRO LY" if startup_mode == "AI" else "[MANUAL] DIEU KHIEN QUA APP",
            }) + "]")
            self.send_line_to_esp(f"[CLOCK:{int(time.time())}]")
            self.send_line_to_esp("[GET_STATE]")
            self.audio_stream_capable = False
            parser = EspStreamParser()
            last_rx = time.monotonic()
            try:
                while True:
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        parser.check_timeout()
                        if time.monotonic() - last_rx > CONFIG["ESP_RX_IDLE_TIMEOUT_SEC"]:
                            raise TimeoutError("ESP32 không gửi dữ liệu trong 45 giây")
                        if self.ctx.esp_connected and time.monotonic() - self.ctx.last_esp_rx_monotonic > CONFIG["ESP_RX_IDLE_TIMEOUT_SEC"]:
                            raise TimeoutError("MCU 2 không còn gửi STATE/ACK")
                        continue
                    if not chunk:
                        break
                    last_rx = time.monotonic()
                    for kind, value in parser.feed(chunk):
                        if kind == "voice":
                            self._put_latest(self.voice_queue, value)
                            self.esp_in_vad = False
                        else:
                            self._handle_esp_line(value)
                    self.receiving_voice_active = parser.receiving_voice
                    # Gateway bytes do not prove MCU 2 is healthy: require STATE/ACK.
                    if self.ctx.esp_connected and time.monotonic() - self.ctx.last_esp_rx_monotonic > CONFIG["ESP_RX_IDLE_TIMEOUT_SEC"]:
                        raise TimeoutError("MCU 2 không còn gửi STATE/ACK")
            except (OSError, ValueError, TimeoutError) as exc:
                logging.warning("[TCP] Kết thúc kết nối: %s", exc)
            finally:
                self.receiving_voice_active = False
                self.esp_in_vad = False
                self.vad_timeout_event.set()
                with self.socket_lock:
                    if self.client_socket == sock:
                        self.client_socket = None
                with self.ctx.lock:
                    self.ctx.esp_connected = False
                    self.ctx.radar_detected = False
                self.person_near_event.clear()
                self.thingspeak.request_publish(immediate=True)
                sock.close()

    def gui_viewer_worker(self):
        if not CONFIG["SHOW_GUI_WINDOW"] or not CV2_AVAILABLE:
            return
        # Qt can abort the entire process before Python can catch an exception.
        # Headless operation must keep camera inference and control running.
        if not os.environ.get("DISPLAY"):
            logging.info("[GUI] No DISPLAY; camera inference runs without preview")
            return
        window_name = "Camera Nhan Dien Cam Xuc YOLOv8 (Raspberry Pi 5)"
        window_opened = False
        while True:
            try:
                frame = self.gui_frame_queue.get(timeout=0.1)
                if not window_opened:
                    try:
                        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)
                        cv2.resizeWindow(window_name, 640, 480)
                        window_opened = True
                    except Exception:
                        return
                cv2.imshow(window_name, frame)
                cv2.waitKey(1)
            except queue.Empty:
                if window_opened:
                    try:
                        cv2.waitKey(20)
                    except Exception:
                        pass

    def keyboard_debug_worker(self):
        while True:
            try:
                cmd = input().strip().lower()
                if cmd == "ai":
                    self.set_mode("ai")
                elif cmd == "manual":
                    self.set_mode("manual")
                elif cmd == "cam":
                    self.ctx.force_emotion_scan = True
                    self.set_mode("ai")
                elif cmd == "exit":
                    self.ai_controller.music_player.stop_music()
                    os._exit(0)
            except Exception:
                break

    def run_forever(self):
        os.makedirs(CONFIG["IMAGE_SAVE_DIR"], exist_ok=True)

        # Fail before starting workers if another server owns the TCP port.
        tcp_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tcp_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            tcp_srv.bind(("0.0.0.0", CONFIG["TCP_PORT"]))
            tcp_srv.listen(1)
        except OSError:
            tcp_srv.close()
            raise

        self.thingspeak.start()
        if self.private_mqtt:
            self.private_mqtt.start()
        threading.Thread(target=self.tcp_server_thread, args=(tcp_srv,), daemon=True).start()
        threading.Thread(target=self._app_command_worker, daemon=True).start()
        threading.Thread(target=self.gui_viewer_worker, daemon=True).start()
        threading.Thread(target=self.keyboard_debug_worker, daemon=True).start()

        coord_ref = self

        class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        class CameraUploadHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path == "/upload":
                    try:
                        content_len = int(self.headers.get("Content-Length", 0))
                    except ValueError:
                        self.send_response(400); self.end_headers(); return
                    request_id = self.headers.get("X-Request-ID", "")
                    if not re.fullmatch(r"[a-f0-9]{12}", request_id):
                        self.send_response(400); self.end_headers(); return
                    img_num = re.sub(r"[^0-9]", "", self.headers.get("X-Image-Number", "0"))[:12] or "0"
                    self.connection.settimeout(5.0)
                    if not 0 < content_len <= 2 * 1024 * 1024:
                        self.send_response(400); self.end_headers(); return
                    img_bytes = bytearray()
                    while len(img_bytes) < content_len:
                        chunk = self.rfile.read(min(4096, content_len - len(img_bytes)))
                        if not chunk: break
                        img_bytes.extend(chunk)
                    if len(img_bytes) == content_len and len(img_bytes) >= 4 and img_bytes[:2] == b"\xff\xd8" and img_bytes[-2:] == b"\xff\xd9":
                        os.makedirs(CONFIG["IMAGE_SAVE_DIR"], exist_ok=True)
                        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                        filepath = os.path.join(CONFIG["IMAGE_SAVE_DIR"], f"snap_{request_id}_{img_num}_{ts}.jpg")
                        with open(filepath, "wb") as f:
                            f.write(img_bytes)
                        coord_ref.accept_camera_result(request_id, filepath)
                        self.send_response(200); self.end_headers(); self.wfile.write(b"OK")
                    else:
                        self.send_response(400); self.end_headers(); self.wfile.write(b"Invalid JPEG")
                else:
                    self.send_response(404); self.end_headers()

            def log_message(self, format, *args):
                return

        http_srv = ThreadedHTTPServer(("0.0.0.0", CONFIG["HTTP_CAM_PORT"]), CameraUploadHandler)
        threading.Thread(target=http_srv.serve_forever, daemon=True).start()

        print("=" * 78)
        print("  HỆ THỐNG ĐIỀU PHỐI TRUNG TÂM ĐÃ SẴN SÀNG (server.py)")
        print("  - Chế độ hiện tại : THỦ CÔNG (manual_mode.py)")
        print(f"  - Tầng 1 (Wake)   : Faster-Whisper {CONFIG['WAKE_SIZE'].upper()} (chỉ lọc từ khóa)")
        print(f"  - Mỗi lượt mới   : {'CẦN WAKE WORD' if CONFIG['REQUIRE_WAKE_EACH_TURN'] else 'CHO PHÉP NÓI TIẾP'}")
        print("  - Tầng 2 (Lệnh)   : Faster-Whisper MEDIUM (4 Threads CPU)")
        print("  - Cổng giao tiếp  : TCP 5000 (ESP32) | HTTP 8000 (Camera) | ThingSpeak MQTT")
        print("=" * 78)

        def _bg_load_ai():
            print(f"\n[AI SETUP] Đang nạp Faster-Whisper ({CONFIG['WAKE_SIZE']} & {CONFIG['WHISPER_SIZE']}) và YOLO vào RAM...")
            try:
                coord_ref.ai_controller.ensure_models_loaded()
                print("[AI SETUP] Đã khởi tạo worker Whisper; mỗi worker báo ready khi model thực sự nạp xong.")
            except Exception as e:
                logging.error(f"[AI SETUP] Lỗi nạp mô hình: {e}")

        threading.Thread(target=_bg_load_ai, daemon=True).start()

        while True:
            try:
                self.mode_changed_event.clear()
                current_mode = self.get_mode()
                if current_mode == "manual":
                    self.manual_controller.run_step()
                else:
                    self.ai_controller.run_step()
            except Exception as e:
                logging.error(f"Lỗi vòng lặp chính: {e}")
                time.sleep(0.5)


def main():
    coordinator = SystemCoordinator()
    try:
        coordinator.run_forever()
    finally:
        if coordinator.private_mqtt:
            coordinator.private_mqtt.close()


if __name__ == "__main__":
    main()
