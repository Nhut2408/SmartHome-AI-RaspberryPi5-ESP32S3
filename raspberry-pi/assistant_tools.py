"""Nonblocking weather and search. Workers never invoke models or device actions."""
import html
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")


class InformationTools:
    def __init__(self):
        self.place = None
        self.waiting_place_until = 0
        self.pending_day = 0
        self.cache = OrderedDict()
        self.future = None
        self.future_key = None
        self.started = 0
        self.discard = False
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lookup")
        self.endpoint = os.environ.get("SEARXNG_URL", "http://127.0.0.1:8080").rstrip("/")
        self.last_sources = []
        self.started_mode_generation = 0
        self.geo_cache = OrderedDict()
        self.last_weather_reply = None
        self.last_result = None

    @staticmethod
    def clean_place(text):
        text = re.sub(r"^(?:tôi (?:muốn|cần)(?: xem)?\s+)?(?:thời tiết\s+)?(?:tại|ở)\s+", "", text.strip(" .?!"))
        text = re.sub(r"^(?:thành phố|tỉnh|tp\.?)[\s.]+", "", text, flags=re.I)
        if re.fullmatch(r"(?:tp\.?\s*)?hcm|sài gòn|hồ chí minh", text, flags=re.I):
            return "Ho Chi Minh City"
        return text

    def _work(self, work):
        start = time.monotonic()
        try:
            return work()
        finally:
            logging.info("[LOOKUP NETWORK] seconds=%.3f", time.monotonic()-start)

    def _completed(self, work):
        try:
            result = self._work(work)
            return result, time.monotonic()
        except Exception:
            logging.exception("[LOOKUP NETWORK] request failed")
            return {"reply": "Tôi chưa tra cứu được thông tin. Bạn thử lại sau nhé."}, time.monotonic()

    @staticmethod
    def fetch(url, params):
        request = urllib.request.Request(
            url + "?" + urllib.parse.urlencode(params),
            headers={"User-Agent": "SmartHomePi/1.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            data = response.read(512001)
        if len(data) > 512000:
            raise ValueError("Response too large")
        return json.loads(data)

    def cancel(self):
        # A running network call finishes in its worker; its answer is discarded.
        if self.future is not None:
            self.discard = True
            self.future.cancel()
        self.waiting_place_until = 0

    def close(self):
        self.cancel()
        self.pool.shutdown(wait=False, cancel_futures=True)

    def poll(self):
        if self.future is None or not self.future.done():
            return None
        future, key = self.future, self.future_key
        self.future = None
        if self.discard:
            self.discard = False
            logging.info("[LOOKUP] Discarded cancelled/expired answer")
            return None
        try:
            result, completed_at = future.result()
            if time.monotonic() - completed_at > 120:
                return "Kết quả tra cứu đã quá cũ. Bạn yêu cầu lại giúp tôi nhé."
        except Exception:
            logging.exception("[LOOKUP] Worker failed")
            return "Tôi chưa tra cứu được thông tin. Bạn thử lại sau nhé."
        reply = result["reply"]
        self.last_sources = result.get("sources", [])
        self.last_result = (time.monotonic(), key[0], reply)
        logging.info("[LOOKUP DELIVERY] network_sec=%.3f ready_wait_sec=%.3f",
                     completed_at-self.started, time.monotonic()-completed_at)
        if result.get("clarify"):
            self.place = None
            self.waiting_place_until = time.monotonic() + 120
        if key[0] == "weather" and result.get("cache"):
            self.last_weather_reply = (time.monotonic(), reply)
        if result.get("cache"):
            self.cache[key] = (time.monotonic(), reply, list(self.last_sources))
            self.cache.move_to_end(key)
            while len(self.cache) > 24:
                self.cache.popitem(last=False)
        logging.info("[LOOKUP RESULT] kind=%s seconds=%.3f sources=%s reply=%s",
                     key[0], time.monotonic() - self.started, self.last_sources, reply)
        return reply

    def schedule(self, key, work):
        cached = self.cache.get(key)
        ttl = 300 if key[0] == "weather" else 120
        if cached and time.monotonic() - cached[0] < ttl:
            logging.info("[LOOKUP CACHE] kind=%s", key[0])
            self.last_sources = cached[2] if len(cached)>2 else []
            self.last_result = (time.monotonic(), key[0], cached[1])
            return cached[1]
        if self.future is not None:
            return "Tôi đang tra cứu yêu cầu trước. Bạn vẫn có thể ra lệnh thiết bị."
        self.future_key = key
        self.started = time.monotonic()
        self.discard = False
        self.future = self.pool.submit(self._completed, work)
        logging.info("[LOOKUP START] kind=%s", key[0])
        return "Tôi đang tra cứu, bạn chờ một chút nhé."

    def answer(self, text, ctx):
        text = re.sub(r"\s+", " ", text.casefold()).strip(" .?!")
        if re.fullmatch(r"(?:hủy|dừng|thôi)(?: tra cứu| tìm kiếm)?", text.strip(" .!?")):
            self.cancel()
            return "Đã hủy tra cứu."
        now = datetime.now(TIMEZONE)
        if re.search(r"mấy giờ|giờ hiện tại|giờ rồi", text):
            return f"Bây giờ là {now.hour} giờ {now.minute:02d} phút."
        if re.search(r"hôm nay.*(ngày|thứ)|ngày mấy|ngày bao nhiêu", text):
            weekday = ("thứ hai", "thứ ba", "thứ tư", "thứ năm",
                       "thứ sáu", "thứ bảy", "chủ nhật")[now.weekday()]
            return f"Hôm nay là {weekday}, ngày {now.day} tháng {now.month} năm {now.year}."
        if re.search(r"trạng thái nhà|nhà đang bật gì|thiết bị nào đang bật", text):
            if not ctx.esp_connected:
                return "Phần cứng đang mất kết nối, tôi chưa xác nhận được trạng thái nhà."
            return (f"Đèn {round(ctx.light * 100 / 255)} phần trăm, "
                    f"quạt {round(ctx.fan * 100 / 255)} phần trăm. "
                    f"Lệnh máy lạnh gần nhất là {'bật' if ctx.ac_power else 'tắt'}, {ctx.ac_temp} độ C.")
        if (re.search(r"nhiệt độ|độ ẩm", text)
                and re.search(r"phòng|trong nhà|bao nhiêu", text)
                and not re.search(r"thời tiết|ngoài trời", text)):
            measured = getattr(ctx, "sensor_measured_at", 0)
            if not ctx.esp_connected or not measured or time.monotonic() - measured > 15:
                return "Tôi chưa có số đo nhiệt độ và độ ẩm mới từ cảm biến."
            return f"Trong phòng hiện có {ctx.temp:g} độ C, độ ẩm {ctx.hum:g} phần trăm."
        weather = bool(re.search(r"thời tiết|trời.*mưa|có mưa|dự báo", text))
        if re.search(r"(?:tìm|tra cứu).*(?:được|xong|chưa)|(?:đã|có).*kết quả", text):
            if self.future is not None:
                return "Tôi vẫn đang tra cứu yêu cầu đó."
            requested = "weather" if weather else "search" if re.search(r"giá vàng|giá xăng|tỷ giá|tin tức", text) else None
            if (self.last_result and time.monotonic()-self.last_result[0]<300
                    and (requested is None or requested == self.last_result[1])):
                return self.last_result[2]
        followup = time.monotonic() < self.waiting_place_until
        search = bool(re.search(r"tìm kiếm|tra cứu|tìm trên mạng|tin tức|mới nhất|giá vàng|giá xăng|tỷ giá", text))
        if search and not weather:
            self.waiting_place_until = 0
            query = re.sub(r"^(?:hãy )?(?:tìm kiếm|tra cứu|tìm trên mạng)\s*", "", text).strip()
            if len(query) < 3:
                return "Bạn muốn tìm thông tin gì?"
            query = query[:300]
            return self.schedule(("search", query), lambda: self.web_search(query))
        if not weather and not followup:
            return None
        offset = (self.pending_day if followup and not re.search(r"hôm nay|ngày mai|ngày kia|\bmai\b", text) else
                  2 if "ngày kia" in text else 1 if "mai" in text else 0)
        match = re.search(r"(?:tại|ở|khu vực|thành phố)\s+(.+)", text)
        location = match.group(1).strip(" .?!") if match else None
        if location:
            location = re.sub(r"\s+(?:hôm nay|ngày mai|ngày kia|mai)(?:\s.*)?$", "", location)
        if followup and not weather:
            self.waiting_place_until = 0
            if re.search(r"bật|tắt|quạt|đèn|nhạc|máy lạnh", text):
                return None
            if not location:
                # A device/general question is not a new city name.
                if re.search(r"thế nào|bao nhiêu|tại sao|vì sao|giải thích|mấy giờ", text):
                    return None
                location = text.strip(" .?!")
        if location:
            self.place = self.clean_place(location)
        self.pending_day = offset
        if not self.place:
            self.waiting_place_until = time.monotonic() + 120
            return "Bạn muốn xem thời tiết ở tỉnh hoặc thành phố nào?"
        self.waiting_place_until = 0
        place = self.place
        date = (datetime.now(TIMEZONE).date() + timedelta(days=offset)).isoformat()
        return self.schedule(("weather", place.casefold(), date),
                             lambda: self.weather(place, offset, date))

    def weather(self, name, offset, date):
        geo = self.geo_cache.get(name.casefold())
        if geo is None:
            geo = self.fetch("https://geocoding-api.open-meteo.com/v1/search",
                             {"name": name, "count": 3, "language": "vi"})
            if geo.get("results"):
                self.geo_cache[name.casefold()] = geo
                while len(self.geo_cache)>32:
                    self.geo_cache.popitem(last=False)
        places = geo.get("results", [])
        if not places:
            return {"reply": "Tôi chưa tìm thấy địa điểm đó. Bạn nói tên tỉnh hoặc thành phố nhé?",
                    "clarify": True}
        place = places[0]
        if len(places) > 1 and place.get("country_code") != "VN":
            return {"reply": "Bạn nói địa điểm kèm quốc gia nhé?", "clarify": True}
        forecast = self.fetch("https://api.open-meteo.com/v1/forecast", {
            "latitude": place["latitude"], "longitude": place["longitude"],
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "Asia/Ho_Chi_Minh", "forecast_days": 3,
        })["daily"]
        index = forecast["time"].index(date)
        low, high, rain = (forecast[field][index] for field in (
            "temperature_2m_min", "temperature_2m_max", "precipitation_probability_max"))
        if any(value is None for value in (low, high, rain)):
            raise ValueError("Incomplete forecast")
        when = ("Hôm nay", "Ngày mai", "Ngày kia")[offset]
        reply = (f"{when} tại {place['name']}, nhiệt độ từ {low:g} đến {high:g} độ C, "
                 f"xác suất mưa cao nhất {rain:g} phần trăm.")
        return {"reply": reply, "cache": True, "sources": ["https://open-meteo.com/"]}

    def web_search(self, query):
        endpoint = urllib.parse.urlsplit(self.endpoint)
        if endpoint.scheme not in ("http", "https") or not endpoint.hostname:
            raise ValueError("Invalid SearXNG endpoint")
        results = self.fetch(self.endpoint + "/search",
                             {"q": query, "format": "json", "language": "vi",
                              "safesearch": 1, "categories": "general"})
        # Prefer Vietnamese snippets for spoken Vietnamese responses.
        results["results"] = sorted(results.get("results", []), key=lambda item: not bool(
            re.search(r"[ăâđêôơưĂÂĐÊÔƠƯ\u1ea0-\u1ef9]", item.get("content", ""))))
        items, domains = [], set()
        for result in results.get("results", [])[:12]:
            url = result.get("url", "")
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                continue
            if parsed.hostname in domains:
                continue
            content = html.unescape(re.sub(r"<[^>]*>", " ", result.get("content", "")))
            content = re.sub(r"\s+", " ", content).strip()
            if not content:
                continue
            domains.add(parsed.hostname)
            items.append({"url": url, "snippet": content[:260], "domain": parsed.hostname})
            if len(items) == 2:
                break
        if not items:
            return {"reply": "Tôi chưa tìm thấy kết quả phù hợp. Bạn nói cụ thể hơn nhé?"}
        # Search snippets are data only. Never feed them into command routing.
        reply = f"Theo kết quả từ {items[0]['domain']}: {items[0]['snippet']}"
        return {"reply": reply, "cache": True, "sources": [item["url"] for item in items]}
