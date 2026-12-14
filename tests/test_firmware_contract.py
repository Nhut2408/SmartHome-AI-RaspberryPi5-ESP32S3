"""Static comparisons against sketch text, not a substitute for compilation."""
from pathlib import Path
import re
import unittest

FW = Path(__file__).resolve().parents[1] / "firmware"
CAM = FW / "ESP32_S3_cam"
NODE = FW / "ESP32_S3_Sensor_Stream"


def sketch(folder):
    return (folder / (folder.name + ".ino")).read_text(encoding="utf-8-sig")


def defines(folder):
    return dict(re.findall(r"^#define\s+(\w+)\s+(-?\d+)\b", sketch(folder), re.M))


class FirmwareContract(unittest.TestCase):
    def test_crossed_uart(self):
        a, b = defines(CAM), defines(NODE)
        self.assertEqual((a["CAM_TX1_PIN"], a["CAM_RX1_PIN"]), ("43", "44"))
        self.assertEqual((b["UART1_TX_PIN"], b["UART1_RX_PIN"]), ("43", "44"))
        for board in (CAM, NODE):
            self.assertRegex(sketch(board), r"NodeSerial\.begin\(\s*2000000,\s*SERIAL_8N1,")

    def test_camera_upload(self):
        code = sketch(CAM)
        for marker in ("TCP_PORT = 5000", "HTTP_CAM_PORT = 8000", "X-Request-ID:",
                       "POST /upload HTTP/1.1", "PIXFORMAT_JPEG", "FRAMESIZE_XGA"):
            self.assertIn(marker, code)

    def test_sample_and_pwm_constants(self):
        cfg = defines(NODE)
        self.assertEqual([int(cfg[k]) for k in ("SAMPLE_RATE", "PREROLL_BYTES",
                          "VAD_SPEECH_THRESHOLD", "VAD_SILENCE_THRESH")], [16000, 16000, 600, 420])
        self.assertEqual([int(cfg[k]) for k in ("PIN_PWM_LIGHT", "PIN_PWM_FAN",
                          "PWM_FREQ", "PWM_RESOLUTION")], [18, 21, 5000, 8])

    def test_gui_assets_and_relative_includes(self):
        base = NODE / "src/gui"
        for idx in range(146):
            self.assertTrue((base / "generated" / f"ui_image_face_frame_{idx:03}.c").is_file())
        self.assertIn("#define LV_COLOR_DEPTH 16", (FW / "config/lv_conf.h").read_text())
        for path in NODE.rglob("*"):
            if path.suffix in {".ino", ".c", ".cpp", ".h", ".inc"}:
                text = path.read_text(encoding="utf-8-sig")
                for inc in re.findall(r'^\s*#\s*include\s*"([^"]+)"', text, re.M):
                    if inc not in ("lvgl.h", "lvgl/lvgl.h", "esp_system.h"):
                        self.assertTrue((path.parent / inc).is_file(), f"{path.name} needs {inc}")


if __name__ == "__main__":
    unittest.main()
