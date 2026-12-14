#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""نقطة تشغيل بديلة للبوت على ريندر: بتشغّل app.py زي ما هو + بروكسي مصري.

ليه؟ بعض السكربتات (خدمات اتصالات، بوابة التعليم) بترفض أي IP مش مصري. الملف ده
بيشغّل البوت نفسه زي ما هو، وبيوصّل بروكسي شغال من قوائم بروكسيات مصرية مجانية
للسكربتات بس — اتصالات البوت بتيليجرام تفضل مباشرة.

طريقة الاستخدام على ريندر: Start Command = python start_kero.py
ولو عايز ترجع زي الأول: Start Command = python app.py

ملحوظة: البروكسيات المجانية بتقع كتير، فالحل ده مجاني بس مش مضمون ١٠٠٪.
"""

import json
import os
import re
import runpy
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "app.py")

# 1) اتصالات البوت نفسه تتجهّز الأول وقبل أي بروكسي، فتفضل مباشرة ومستقرة
try:
    urllib.request._opener = urllib.request.build_opener()
except Exception:
    pass

CHECK_URL = "http://ip-api.com/json/?fields=status,countryCode,country,query"
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
SOURCES = (
    "https://proxio.io/api/list?cc=Egypt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/countries/EG/data.txt",
    "https://databay.com/free-proxy-list/egypt.txt",
)
IP_PORT = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})[:\s\t\"']+(\d{2,5})")
PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy")

REFRESH_EVERY = 180
CHECK_TIMEOUT = 8
MAX_CANDIDATES = 40

_bad = set()
_state = {"proxy": None, "checked": 0.0}
_lock = threading.Lock()


def log(*parts):
    try:
        print("[proxy]", *parts, flush=True)
    except Exception:
        pass


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8", "ignore")
    text = raw
    if raw.strip()[:1] in ("[", "{"):
        try:
            data = json.loads(raw)
            items = data if isinstance(data, list) else (
                data.get("data") or data.get("proxies") or data.get("list") or [])
            lines = []
            for item in items:
                if isinstance(item, dict):
                    ip = item.get("ip") or item.get("host") or item.get("proxy")
                    port = item.get("port")
                    if ip and port:
                        lines.append("%s:%s" % (ip, port))
                elif isinstance(item, str):
                    lines.append(item)
            if lines:
                text = "\n".join(lines)
        except Exception:
            pass
    return IP_PORT.findall(text)


def candidates():
    out, seen = [], set()
    for url in SOURCES:
        try:
            for ip, port in fetch(url):
                key = (ip, port)
                if key not in seen and key not in _bad:
                    seen.add(key)
                    out.append(key)
        except Exception as exc:
            log("مصدر مش راضي يرد:", url.split("/")[2], exc)
        if len(out) >= MAX_CANDIDATES:
            break
    return out


def exit_country(ip, port):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({
        "http": "http://%s:%s" % (ip, port),
        "https": "http://%s:%s" % (ip, port),
    }))
    try:
        req = urllib.request.Request(CHECK_URL, headers={"User-Agent": USER_AGENT})
        with opener.open(req, timeout=CHECK_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
        if data.get("status") == "success":
            return (data.get("countryCode") or "").upper()
    except Exception:
        return None
    return None


def pick():
    for ip, port in candidates():
        if exit_country(ip, port) == "EG":
            return (ip, port)
        _bad.add((ip, port))
    return None


def apply(found):
    if found:
        url = "http://%s:%s" % found
        for key in PROXY_KEYS:
            os.environ[key] = url
    else:
        for key in PROXY_KEYS:
            os.environ.pop(key, None)


def loop():
    while True:
        try:
            with _lock:
                current = _state["proxy"]
                checked = _state["checked"]
            if current and (time.time() - checked < REFRESH_EVERY * 2):
                if exit_country(current[0], current[1]) == "EG":
                    with _lock:
                        _state["checked"] = time.time()
                else:
                    log("البروكسي وقع:", "%s:%s" % current)
                    _bad.add(current)
                    with _lock:
                        _state["proxy"] = None
                        _state["checked"] = 0.0
                    apply(None)
            else:
                found = pick()
                with _lock:
                    _state["proxy"] = found
                    _state["checked"] = time.time() if found else 0.0
                apply(found)
                log("بروكسي مصري:", "%s:%s" % found if found else "مفيش دلوقتي")
            if len(_bad) > 400:
                _bad.clear()
        except Exception as exc:
            log("خطأ:", exc)
        time.sleep(REFRESH_EVERY if _state["proxy"] else 20)


def main():
    if not os.path.exists(APP):
        log("مش لاقي app.py جانب الملف:", APP)
        return 1
    log("ببدأ، وهجيب بروكسي مصري للسكربتات")
    threading.Thread(target=loop, name="egypt-proxy", daemon=True).start()
    time.sleep(2)          # فرصة أولى سريعة قبل أول سكربت
    runpy.run_path(APP, run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
