"""Offline regression checks. No sockets, user credentials, models or GPIO access."""
import importlib
import json
import logging
from pathlib import Path
import shutil
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "raspberry-pi"


def setUpModule():
    global server, parser, averages, acoustic, frontend, wake
    # server.py sets up a log handler at import. Keep all writes in a temporary copy.
    temp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(temp.cleanup)
    for module in SOURCE.glob("*.py"):
        shutil.copyfile(module, Path(temp.name) / module.name)
    sys.path.insert(0, temp.name)
    unittest.addModuleCleanup(sys.path.remove, temp.name)
    root = logging.getLogger()
    original = (root.handlers[:], root.level)

    def restore():
        for handler in root.handlers[:]:
            if handler not in original[0]:
                root.removeHandler(handler)
                handler.close()
        root.setLevel(original[1])

    unittest.addModuleCleanup(restore)
    server, parser, averages, acoustic, frontend, wake = (
        importlib.import_module(name) for name in (
            "server", "wire_protocol", "sensor_average", "acoustic_gate",
            "audio_frontend", "wake_words"))


class Framing(unittest.TestCase):
    def test_pcm_survives_every_split_including_embedded_tags(self):
        pcm = b"\x00\n[ACK_REC]\n\xff\x00"
        packet = b"[ACK_VAD]\n[VOICE:14]\n" + pcm + b"[PLAY_DONE]\r\n"
        for pos in range(len(packet) + 1):
            p = parser.EspStreamParser()
            self.assertEqual(p.feed(packet[:pos]) + p.feed(packet[pos:]),
                             [("line", "[ACK_VAD]"), ("voice", pcm), ("line", "[PLAY_DONE]")])

    def test_reject_invalid_length(self):
        for size in ("0", "1", "-2", "480002", "x"):
            with self.subTest(size=size), self.assertRaises(ValueError):
                parser.EspStreamParser().feed(f"[VOICE:{size}]\n".encode())

    def test_overlong_text(self):
        with self.assertRaises(ValueError):
            parser.EspStreamParser().feed(b"a" * 513)

    def test_stalled_recording(self):
        t = [0.0]
        p = parser.EspStreamParser(lambda: t[0])
        self.assertEqual(p.feed(b"[VOICE:8]\n\x00\x01"), [])
        t[0] = 3.1
        with self.assertRaises(TimeoutError):
            p.check_timeout()


class Audio(unittest.TestCase):
    @staticmethod
    def tone():
        t = np.arange(16000) / 16000.0
        return (5000 * np.sin(2 * np.pi * 440 * t)).astype("<i2").tobytes()

    def test_logmel_scale_and_shape(self):
        x = frontend.logmel_input(self.tone())
        self.assertEqual(x.shape, (1, 32, 128))
        self.assertEqual(x.dtype, np.float32)
        self.assertTrue(np.isfinite(x).all() and np.max(np.abs(x)) <= 6)
        self.assertGreater(float(x.std()), 0)

    def test_handcrafted_features(self):
        values, labels = acoustic.extract_features(self.tone())
        self.assertEqual(len(labels), len(values))
        self.assertEqual(len(values), 163)
        self.assertTrue(np.isfinite(values).all())

    def test_reject_short_or_unaligned_pcm(self):
        for fn in (frontend.logmel_input, acoustic.extract_features):
            for size in (0, 15998, 16001):
                with self.subTest(fn=fn.__name__, size=size), self.assertRaises(ValueError):
                    fn(bytes(size))

    def test_silence_is_finite(self):
        self.assertTrue(np.isfinite(frontend.logmel_input(bytes(16000))).all())

    def test_missing_model_passes_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            gate = acoustic.AcousticGate(Path(folder) / "absent.json")
            self.assertFalse(gate.decide(self.tone())["reject"])

    def test_peak_and_rms_are_independent(self):
        ai = SimpleNamespace(cfg=server.CONFIG)
        for pcm in (np.full(8000, 3000, dtype="<i2"), np.eye(1, 8000, dtype="<i2")[0] * 5000):
            result = server.AIModeController._recognize_voice_capture(ai, pcm.tobytes())
            self.assertEqual(result[2], "below_energy_gate")

    def test_wake_phrase(self):
        self.assertEqual(wake.strip_wake_word("Ê trợ lý, bật đèn nhé"), (True, "bật đèn"))
        self.assertEqual(wake.strip_wake_word("bật đèn"), (False, "bật đèn"))


class Control(unittest.TestCase):
    def test_sensor_window_deduplicates_and_skips_invalid(self):
        clock = [0.0]
        avg = averages.SensorAverage(lambda: clock[0])
        for seq, valid, temp in [(1, 1, 20), (1, 1, 50), (2, 0, 40), (3, 1, 26)]:
            avg.observe(dict(sample_seq=seq, sensor_valid=valid, temp=temp, hum=65))
        clock[0] = 20.1
        snap = avg.snapshot()
        self.assertEqual(snap[:3], (46, 130, 2))
        avg.commit(snap)
        self.assertEqual(avg.snapshot()[2], 0)

    def test_manual_pwm_and_range(self):
        ctx = server.SharedSmartHomeContext()
        self.assertEqual([ctx.fan_level_to_pwm(i) for i in range(4)], [0, 85, 170, 255])
        self.assertEqual([ctx.light_pct_to_pwm(i) for i in (0, 50, 100)], [0, 128, 255])
        for v in (-1, 4, 1.1, float("nan")):
            with self.assertRaises(ValueError):
                ctx.fan_level_to_pwm(v)

    def test_scenario_validates_before_dispatch(self):
        coord = Mock()
        coord.ctx = server.SharedSmartHomeContext()
        coord.ctx.esp_connected = True
        coord.get_mode.return_value = "manual"
        ctl = server.ManualModeController(coord)
        with self.assertRaises(ValueError):
            ctl.handle_app_command({"target": "scenario", "data": {"fan_level": 1, "ac_temp": 31}})
        coord.execute_hardware_command.assert_not_called()

    def test_ack_requires_matching_state(self):
        for returned, expected in [(0, False), (128, True)]:
            coord = server.SystemCoordinator.__new__(server.SystemCoordinator)
            coord.ctx = server.SharedSmartHomeContext()
            coord.ctx.esp_connected = True
            coord.config = server.CONFIG
            coord.cmd_exec_lock = threading.RLock()
            coord.pending_acks_lock = threading.RLock()
            coord.pending_acks = {}
            coord.thingspeak = Mock()

            def reply(line):
                cmd = json.loads(line[5:-1])
                ack = dict(req_id=cmd["req_id"], status="OK", light=returned)
                coord._handle_esp_line("[ACK:" + json.dumps(ack) + "]")
                return True

            coord.send_line_to_esp = reply
            result = coord.execute_hardware_command("light", "lamp", {"light": 128})
            self.assertEqual(result.ok, expected)
            self.assertFalse(coord.pending_acks)

    def test_mqtt_defaults_do_not_contact_a_broker(self):
        with patch.dict("os.environ", {}, clear=True), patch.dict(
                server.CONFIG, SECRETS_FILE=str(ROOT / "tests/no-local-secret.json")):
            secrets = server.load_mqtt_secrets()
            for k in ("command_channel_id", "telemetry_channel_id", "username", "client_id", "password"):
                self.assertEqual(secrets[k], "")
            with patch.object(server, "MQTT_AVAILABLE", True):
                bridge = server.ThingSpeakBridge(Mock(), secrets)
                bridge.start()
                self.assertIsNone(bridge.client)


if __name__ == "__main__":
    unittest.main()
