#!/usr/bin/env python3
"""Manual control. No microphone, camera, models, or TTS are activated here."""
import math
import time


def integer(value, low, high):
    number = float(value)
    if not math.isfinite(number) or not number.is_integer() or not low <= number <= high:
        raise ValueError(f"Giá trị cần nằm trong {low}–{high}")
    return int(number)


class ManualModeController:
    def __init__(self, coordinator):
        self.coord = coordinator
        self.ctx = coordinator.ctx

    def handle_app_command(self, cmd_item):
        if not self.ctx.esp_connected or self.coord.get_mode() != "manual":
            return False
        target, data = cmd_item.get("target"), cmd_item.get("data", {})
        commands = []
        if target in ("fan", "scenario") and "fan_level" in data:
            pwm = self.ctx.fan_level_to_pwm(integer(data["fan_level"], 0, 3))
            commands.append(("fan", "đặt quạt từ App", {"fan": pwm}))
        if target in ("light", "scenario") and "light_pct" in data:
            pwm = self.ctx.light_pct_to_pwm(integer(data["light_pct"], 0, 100))
            commands.append(("light", "đặt đèn từ App", {"light": pwm}))
        if target == "ac" or target == "scenario" and any(k in data for k in ("ac_power", "ac_temp")):
            power = integer(data.get("ac_power", self.ctx.ac_power), 0, 1)
            temp = integer(data.get("ac_temp", self.ctx.ac_temp), 16, 30)
            commands.append(("ac", "đặt điều hòa từ App", {"ac": {"power": power, "temp": temp}}))
        if not commands:
            return False
        # Validate the whole scenario first; do not apply a partial invalid request.
        with self.coord.cmd_exec_lock:
            for device, desc, payload in commands:
                result = self.coord.execute_hardware_command(device, desc, payload, required_mode="manual")
                if not result.ok:
                    return False
        return True

    def run_step(self):
        if not self.coord.wait_for_esp_connection(timeout=1.0):
            time.sleep(0.5)
            return
        self.coord.sync_sensor_state()
        self.coord.mode_changed_event.wait(timeout=2.0)
