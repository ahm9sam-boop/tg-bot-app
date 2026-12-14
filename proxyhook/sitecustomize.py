# -*- coding: utf-8 -*-
"""بيتظبط لوحده مع بداية app.py: بيوصّل بروكسي مصري للسكربتات اللي البوت بيشغّلها.

ليه: بعض السكربتات (خدمات اتصالات، بوابة التعليم) بترفض أي IP مش مصري. الملف ده
بيتحمل تلقائياً مع أي عملية بايثون، وبينفّذ حاجة واحدة بس لما تكون العملية هي
البوت نفسه (app.py): بيجيب بروكسي شغال من قوائم بروكسيات مصرية مجانية، بيتأكد إن
الخروج منه من مصر، وبيحطه في متغيرات البيئة. السكربتات بتتولد في عمليات منفصلة
وبتاخد نسخة من البيئة، فالبروكسي بيوصلها؛ اتصالات البوت بتيليجرام تفضل مباشرة
لأنها اتجهّزت قبل ما أي بروكسي يدخل.

لو البروكسي وقع، المتغيرات بتتشال تلقائياً فالطلبات الجديدة تخرج مباشرة بدل ما تقف.
"""

import json
import os
import re
import sys
import threading
import time
import urllib.request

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


def _log(*parts):
    try:
        print("[proxy]", *parts, flush=True)
    except Exception:
        pass


def _fetch(url):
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


def _candidates():
    out, seen = [], set()
    for url in SOURCES:
        try:
            for ip, port in _fetch(url):
                key = (ip, port)
                if key not in seen and key not in _bad:
                    seen.add(key)
                    out.append(key)
        except Exception as exc:
            _log("مصدر مش راضي يرد:", url.split("/")[2], exc)
        if len(out) >= MAX_CANDIDATES:
            break
    return out


def _country(ip, port):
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


def _pick():
    for ip, port in _candidates():
        if _country(ip, port) == "EG":
            return (ip, port)
        _bad.add((ip, port))
    return None


def _apply(found):
    if found:
        url = "http://%s:%s" % found
        for key in PROXY_KEYS:
            os.environ[key] = url
    else:
        for key in PROXY_KEYS:
            os.environ.pop(key, None)


def _loop():
    while True:
        try:
            with _lock:
                current = _state["proxy"]
                checked = _state["checked"]
            if current and (time.time() - checked < REFRESH_EVERY * 2):
                if _country(current[0], current[1]) == "EG":
                    with _lock:
                        _state["checked"] = time.time()
                else:
                    _log("البروكسي وقع:", "%s:%s" % current)
                    _bad.add(current)
                    with _lock:
                        _state["proxy"] = None
                        _state["checked"] = 0.0
                    _apply(None)
            else:
                found = _pick()
                with _lock:
                    _state["proxy"] = found
                    _state["checked"] = time.time() if found else 0.0
                _apply(found)
                _log("بروكسي مصري:", "%s:%s" % found if found else "مفيش دلوقتي")
            if len(_bad) > 400:
                _bad.clear()
        except Exception as exc:
            _log("خطأ:", exc)
        time.sleep(REFRESH_EVERY if _state["proxy"] else 20)


def _install():
    name = os.path.basename(sys.argv[0] or "")
    if name != "app.py":
        return
    try:
        urllib.request._opener = urllib.request.build_opener()
    except Exception:
        pass
    _log("اتحمّل مع app.py")
    threading.Thread(target=_loop, name="egypt-proxy", daemon=True).start()


_install()
