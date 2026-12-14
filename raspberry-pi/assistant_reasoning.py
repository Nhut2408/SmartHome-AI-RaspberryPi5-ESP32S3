"""Validate Qwen replies. A model proposal is not a hardware execution."""
import json
import logging
import re
import time

COMMANDS = {
    "reading_light": "bật đèn 100 phần trăm",
    "light_on": "bật đèn", "light_off": "tắt đèn",
    "fan_on": "bật quạt", "fan_off": "tắt quạt",
    "ac_on": "bật máy lạnh", "ac_off": "tắt máy lạnh",
    "music_on": "bật nhạc", "music_off": "tắt nhạc",
}
REPLY_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "intent": {"type": "string", "enum": ["none", *COMMANDS]},
        "reply": {"type": "string"},
    },
    "required": ["intent", "reply"],
}
COMPLETION = re.compile(
    r"\b(?:đã|vừa)\s+(?:được\s+)?(?:(?:giúp\s+)?(?:bạn|tôi)\s+)?"
    r"(?:bật|tắt|mở|đóng|chỉnh|điều chỉnh|tăng|giảm|dừng|thực hiện|gửi lệnh)\b", re.I
)


def validate_reply(content):
    """Return (spoken reply, pending proposal); never execute model output."""
    data = json.loads(content)
    if not isinstance(data, dict) or set(data) != {"intent", "reply"}:
        raise ValueError("Qwen reply must contain exactly intent and reply")
    intent, reply = data["intent"], data["reply"]
    if not isinstance(intent, str) or intent not in ("none", *COMMANDS):
        raise ValueError("Unsupported Qwen intent")
    if not isinstance(reply, str) or len(reply) > 2000 or "<think>" in reply:
        raise ValueError("Invalid Qwen spoken reply")
    if intent != "none":
        command = COMMANDS[intent]
        logging.info("[LLM PROPOSAL] intent=%s command=%r; waiting for clarification", intent, command)
        return (f"Bạn muốn tôi {command} không?", {
            "type": "llm_command", "command": command,
            "expires_at": time.monotonic() + 90.0,
        })
    reply = reply.strip()
    if not reply:
        raise ValueError("Empty Qwen reply")
    if COMPLETION.search(reply):
        logging.warning("[LLM CLAIM BLOCKED] No command executed in this reasoning call")
        return "Tôi chưa thực hiện thao tác nào. Bạn muốn điều khiển thiết bị nào?", None
    logging.info("[LLM ANSWER] %s", reply)
    return reply, None
