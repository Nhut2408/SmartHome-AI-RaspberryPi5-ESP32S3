"""Deterministic device intents. Qwen replies never become hardware commands."""
import re

DEVICES = re.compile(r"máy lạnh|điều hòa|quạt|đèn|độ sáng")
ACTIONS = re.compile(r"\b(?:bật lại|như cũ|bật|mở|tắt|cắt|chỉnh|đặt|tăng|giảm|hạ)\b")
NEGATIVE = re.compile(r"\b(?:không|đừng|chớ|hủy|huỷ|chưa)\b")
QUESTION = re.compile(r"trạng thái|bao nhiêu|bật chưa|tắt chưa|còn bật không|đang bật không|đã làm gì|lịch sử")
ADVICE = re.compile(r"\b(?:nên|tại sao|vì sao|giải thích|so sánh|tư vấn|gợi ý)\b")
ELLIPTIC_TAIL = re.compile(
    r"(?:(?:nó|đi|lên|xuống|lại|nữa|tiếp|thêm|nhé|nha|ạ|với|giúp|cho|tôi|một|chút|nhẹ|mạnh|mức|phần|trăm|-?\d+(?:[.,]\d+)?|%)\s*)*"
)


def is_question(text):
    return bool(QUESTION.search(text) or ADVICE.search(text)
                or re.search(r"\b(?:không|chưa|nhỉ)\s*[?.!]*$", text))


def is_confirmation(text):
    """A word such as 'có' inside an unrelated sentence is not consent."""
    text = re.sub(r"[,.!?]", " ", text.lower())
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+(?:nhé|nha|ạ)$", "", text)
    return text in {
        "có", "được", "ok", "okay", "ừ", "uh", "vâng", "dạ", "đồng ý", "nhất trí",
        "thực hiện", "hãy thực hiện", "như bạn vừa nói", "làm như vậy", "hãy làm như vậy",
        "làm đi", "làm cho tôi", "làm giúp tôi", "triển khai", "bật đi", "bật giúp tôi",
        "bật lên", "mở đi", "có bật đi", "vâng bật đi", "được bật đi", "có tôi đồng ý",
    }


def parse_device_actions(text, ctx):
    """Return ordered (device, description, payload), or [] for non-actions.

    Explicit device/action clauses keep their own numbers and verbs. A shared
    verb is allowed for 'bật quạt và đèn'; negated/ambiguous inputs do nothing.
    """
    text = text.lower().strip()
    if any(word in text for word in ('nhạc', 'bài hát')) and not DEVICES.search(text):
        return []
    if is_question(text) or NEGATIVE.search(text):
        return []
    matches = list(ACTIONS.finditer(text))
    if not matches:
        return []
    commands = []
    for i, match in enumerate(matches):
        action = match.group()
        clause = text[match.end(): matches[i + 1].start() if i + 1 < len(matches) else len(text)]
        found = list(DEVICES.finditer(clause))
        if not found:
            # A remembered target can resolve 'tắt nó' or 'giảm đi', not an
            # unknown noun such as ASR's 'bật ngạc' (intended 'bật nhạc').
            tail = re.sub(r"\s+", " ", clause).strip(" ,.;!?")
            if not ELLIPTIC_TAIL.fullmatch(tail):
                return []
            last = getattr(ctx, 'last_device', None)
            if last not in ('fan', 'light', 'ac'):
                continue
            segments = [(last, clause)]
        else:
            segments = []
            for j, dev in enumerate(found):
                key = 'fan' if dev.group() == 'quạt' else 'light' if dev.group() in ('đèn', 'độ sáng') else 'ac'
                part = clause[dev.end():found[j + 1].start() if j + 1 < len(found) else len(clause)]
                segments.append((key, part))
        for device, part in segments:
            nums = re.findall(r'(?<![\w.])-?\d+(?:[.,]\d+)?', part)
            number = float(nums[0].replace(',', '.')) if nums else None
            off = action in ('tắt', 'cắt')
            restore = action in ('bật lại', 'như cũ')
            if device == 'ac':
                temp = int(number) if number is not None else ctx.ac_temp
                if not 16 <= temp <= 30:
                    raise ValueError('Nhiệt độ điều hòa cần nằm trong 16–30 độ C.')
                payload = {'ac': {'power': 0 if off else 1, 'temp': temp}}
                desc = 'tắt điều hòa' if off else f'bật điều hòa {temp} độ C'
            else:
                old = ctx.fan if device == 'fan' else ctx.light
                if off:
                    pwm = 0
                elif restore:
                    pwm = ctx.prev_fan if device == 'fan' else ctx.prev_light
                elif number is not None:
                    if device == 'fan' and re.search(r'\bmức\b', part):
                        if number != int(number) or not 0 <= number <= 3:
                            raise ValueError('Quạt có các mức 0, 1, 2, 3.')
                        pwm = (0, 85, 170, 255)[int(number)]
                    else:
                        if not 0 <= number <= 100:
                            raise ValueError('Phần trăm cần nằm trong 0–100.')
                        pwm = int(round(number * 255 / 100))
                elif action in ('giảm', 'hạ'):
                    pwm = max(0, old - 80)
                elif action == 'tăng':
                    pwm = min(255, old + 80)
                elif action in ('bật', 'mở') and old > 0:
                    pwm = old
                else:
                    pwm = 255
                payload = {device: pwm}
                label = 'quạt' if device == 'fan' else 'đèn'
                desc = f"tắt {label}" if pwm == 0 else f"bật {label} ở mức {round(pwm * 100 / 255)} phần trăm"
            commands.append((device, desc, payload))
    return commands
