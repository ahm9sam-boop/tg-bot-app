#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
بوت سكريبتات بايثون — نسخة Render (خدمة ويب) مع تخزين على Hugging Face.

متغيرات البيئة المطلوبة:
  TELEGRAM_BOT_TOKEN  توكن البوت من BotFather
  OWNER_ID            رقم تيليجرام بتاع صاحب البوت
  HF_TOKEN            توكن Hugging Face بصلاحية كتابة على الداتاسيت
  HF_REPO             الداتاسيت الخاص بالسكريبتات، بالشكل: user/dataset
  HF_BRANCH           (اختياري) اسم الفرع، الافتراضي main
  PUBLIC_URL          رابط الخدمة، لتشغيل وضع الويبهوك
  WEBHOOK_SECRET      سر عشوائي بيحمي مسار الويبهوك

السكريبتات بتتخزن في داتاسيت خاص على Hugging Face في فولدر scripts/، فمفيش حاجة
بتضيع لو الخدمة عملت ريستارت. البوت بيرد على صاحب البوت بس، وأي حد تاني بيتجاهله.
"""

import base64
import builtins
import html
import io
import json
import os
import re
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request

# ================== الإعدادات ==================

TELEGRAM_BOT_TOKEN = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
HF_TOKEN = (os.environ.get("HF_TOKEN") or "").strip()
HF_REPO = (os.environ.get("HF_REPO") or "").strip()
HF_BRANCH = (os.environ.get("HF_BRANCH") or "main").strip() or "main"

# وضع الويبهوك: تيليجرام يصحّي الخدمة النايمة لما تيجي رسالة
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or "").strip().rstrip("/")
WEBHOOK_SECRET = (os.environ.get("WEBHOOK_SECRET") or "").strip()

# رقم صاحب البوت. لو مش متظبط، البوت بيفضل ساكت وما بيشغّلش أي حاجة.
try:
    OWNER_ID = int((os.environ.get("OWNER_ID") or "0").strip())
except ValueError:
    OWNER_ID = 0

TIMEOUT = 60          # أقصى مدة لتشغيل السكريبت (ثانية)
MAX_OUTPUT = 3000     # أقصى عدد حروف ترجع من كل سكريبت
MAX_SOURCE = 200000   # أقصى حجم للسكريبت الواحد
MAX_LIST = 40         # أقصى عدد أسماء في /list
STALE_SECONDS = 900   # نسيبه الرسايل الأقدم من كده بعد أي ريستارت

SCRIPTS_DIR = "scripts"
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")

START_TS = int(time.time())
LAST = {"name": None, "code": None, "output": ""}
RUNNING = False

INPUT_WAIT = 180      # أقصى انتظار لرد على سؤال من السكريبت (ثانية)
MAX_SESSION = 600     # أقصى عمر لجلسة تفاعل واحدة (ثانية)
ASK_MARK = "__TG_ASK__"

SESSION = {"active": False, "waiting": False, "chat_id": None,
           "answer": None, "event": None, "started": 0.0,
           "proc": None, "deadline": 0.0, "killed": None}


def say(*parts):
    """طباعة في لوج Render."""
    try:
        print(*parts, flush=True)
    except Exception:
        pass


# ================== تخزين السكريبتات على Hugging Face ==================

HF_API = "https://huggingface.co/api/datasets/%s"
HF_FILES = "https://huggingface.co/datasets/%s/resolve/%s/%s"


def hf_request(url, data=None, headers=None, method=None):
    """نداء واحد على Hugging Face Hub. بيرجع البايتات أو None لو مش موجود."""
    hdrs = {"Authorization": "Bearer %s" % HF_TOKEN,
            "User-Agent": "tg-scripts-bot"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise


def list_scripts():
    raw = hf_request(HF_API % HF_REPO + "/tree/%s?recursive=true" % HF_BRANCH)
    if not raw:
        return []
    try:
        items = json.loads(raw.decode("utf-8"))
    except ValueError:
        return []
    prefix = SCRIPTS_DIR + "/"
    out = []
    for item in items or []:
        if not isinstance(item, dict) or item.get("type") != "file":
            continue
        path = item.get("path") or ""
        if path.startswith(prefix) and path.endswith(".py"):
            out.append(path[len(prefix):-3])
    return sorted(out)


def read_script(name):
    """بيرجع (الكود، مسار الملف) أو (None, None)."""
    path = "%s/%s.py" % (SCRIPTS_DIR, name)
    raw = hf_request(HF_FILES % (HF_REPO, HF_BRANCH, path))
    if raw is None:
        return None, None
    return raw.decode("utf-8", "replace"), path


def commit_files(lines, summary):
    """كوميت واحد على الداتاسيت (إنشاء/تعديل/حذف)."""
    body = json.dumps({"key": "header",
                       "value": {"summary": summary}}).encode("utf-8") + b"\n"
    for line in lines:
        body += json.dumps(line).encode("utf-8") + b"\n"
    hf_request(HF_API % HF_REPO + "/commit/%s" % HF_BRANCH, data=body,
               headers={"Content-Type": "application/x-ndjson"}, method="POST")
    return True


def write_script(name, code):
    path = "%s/%s.py" % (SCRIPTS_DIR, name)
    commit_files([{"key": "file",
                   "value": {"path": path, "encoding": "base64",
                             "content": base64.b64encode(
                                 code.encode("utf-8")).decode("ascii")}}],
                 "script: %s" % name)


def delete_script(name):
    path = "%s/%s.py" % (SCRIPTS_DIR, name)
    if read_script(name)[0] is None:
        return False
    commit_files([{"key": "deletedFile", "value": {"path": path}}],
                 "delete: %s" % name)
    return True


# ================== تيليجرام ==================

def api(method, **params):
    url = "https://api.telegram.org/bot%s/%s" % (TELEGRAM_BOT_TOKEN, method)
    body = json.dumps(params).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT + 40) as resp:
        out = json.loads(resp.read().decode("utf-8"))
    if not out.get("ok"):
        raise RuntimeError(out.get("description") or "Telegram error")
    return out["result"]


def send(chat_id, text, keyboard=None, markdown_html=False):
    params = {"chat_id": chat_id, "text": text[:4000],
              "disable_web_page_preview": True}
    if keyboard:
        params["reply_markup"] = keyboard
    if markdown_html:
        params["parse_mode"] = "HTML"
    api("sendMessage", **params)


def react(chat_id, message_id, emoji):
    """ريأكشن على رسالة: 👀 بداية التشغيل، ✅ أو ❌ في الآخر."""
    if not message_id:
        return
    try:
        api("setMessageReaction", chat_id=chat_id, message_id=message_id,
            reaction=[{"type": "emoji", "emoji": emoji}])
    except Exception as exc:
        say("setMessageReaction:", exc)


def start_card():
    """كارت /start: عنوان، سطر واحد، لستة السكريبتات، وبعدها الأزرار."""
    names = list_scripts()
    lines = ["🤖 <b>بوت سكريبتاتي</b>",
             "بشغّل سكريبتات بايثون اللي تبعتهم، وبوريك النتيجة هنا."]
    if names:
        lines.append("")
        lines.append("<b>السكريبتات</b>")
        for name in names[:10]:
            lines.append("%s %s" % (script_emoji(name), html.escape(name)))
        lines.append("")
        lines.append("دوس على اللي عايزه تحت 👇")
    else:
        lines.append("")
        lines.append("مفيش سكريبتات لسه. ابعت ملف .py وحط الاسم في الكابشن.")
    return "\n".join(lines)


def result_card(name, code, secs, body):
    """كارت النتيجة: ✅/❌، الاسم، المدة، والمخرجات في بلوك مونوسبيس."""
    ok = code == 0
    head = "%s <b>%s</b> — %sث" % ("✅" if ok else "❌", html.escape(name), secs)
    if code == "timeout":
        head += "\n⏱ وقف بعد %d ثانية" % TIMEOUT
    elif code == "input_timeout":
        head += "\n⏱ مفيش رد على السؤال"
    elif code == "cancelled":
        head += "\n🛑 اتلغى"
    elif not ok:
        head += "\nكود %s" % html.escape(str(code))
    if body:
        return head + "\n<pre>" + html.escape(body[:3200]) + "</pre>"
    return head + "\n<i>مفيش مخرجات</i>"


def result_keyboard(name):
    """زرارين تحت النتيجة: تشغيل تاني، ومسح السكريبت."""
    return {"inline_keyboard": [[
        {"text": "🔁 تاني", "callback_data": "run:" + name[:56]},
        {"text": "🗑 مسح", "callback_data": "del:" + name[:56]}]]}


MAX_BUTTONS = 30   # أقصى عدد أزرار في الكيبورد


ADD_BUTTON = {"text": "\u2795 \u0625\u0636\u0627\u0641\u0629 \u0633\u0643\u0631\u0628\u062a", "callback_data": "add"}
PAGE_SIZE = 8   # عدد السكريبتات في كل صفحة
SCRIPT_EMOJIS = ["\U0001F4D8", "\U0001F4D7", "\U0001F4D9", "\U0001F4D5",
                 "\U0001F4D2", "\U0001F4D3", "\U0001F9E9", "\u2699\ufe0f",
                 "\U0001F3AF", "\U0001F680"]
LABEL_MAX = 14


def script_emoji(name):
    """ايموجي ثابت لكل سكريبت، ومش بيتكرر لو الإسمين طلعوا نفس الإيموجي."""
    fixed = {"kero": "\U0001F4D5", "Tofas": "\U0001F680", "gemini": "\U0001F9E0"}
    if name in fixed:
        return fixed[name]
    return SCRIPT_EMOJIS[sum(ord(ch) for ch in name) % len(SCRIPT_EMOJIS)]


def script_label(name):
    """ايموجي ثابت لكل سكريبت + اسم مقصوص عشان الأزرار تبقى قد بعض."""
    emoji = script_emoji(name)
    short = name if len(name) <= LABEL_MAX else name[:LABEL_MAX - 1] + "\u2026"
    return "%s %s" % (emoji, short)


def scripts_keyboard(page=0):
    """كيبورد: اتنين سكريبت في كل صف، تنقّل لو فيه صفحات، وزرار الإضافة تحت."""
    names = list_scripts()
    pages = max(1, (len(names) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(int(page), pages - 1))
    chunk = names[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    rows, row = [], []
    for name in chunk:
        row.append({"text": script_label(name), "callback_data": "run:" + name[:56]})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append({"text": "\u25c0", "callback_data": "page:%d" % (page - 1)})
        nav.append({"text": "%d/%d" % (page + 1, pages), "callback_data": "noop"})
        if page < pages - 1:
            nav.append({"text": "\u25b6", "callback_data": "page:%d" % (page + 1)})
        rows.append(nav)
    rows.append([ADD_BUTTON])
    return {"inline_keyboard": rows}


def send_with_scripts(chat_id, text, markdown_html=False):
    """رسالة ومعاها كيبورد السكريبتات (لو فيه سكريبتات)."""
    send(chat_id, text, keyboard=scripts_keyboard(), markdown_html=markdown_html)


NUMBER_RE = re.compile(r"\[\s*(\d{1,2})\s*\]|^\s*(\d{1,2})[.)\-]\s", re.M)


def numbered_options(prompt):
    """أرقام القائمة لو السكريبت طبع قائمة مرقّمة (زي 1 2 3 4)."""
    found = []
    for match in NUMBER_RE.finditer(prompt or ""):
        number = int(match.group(1) or match.group(2))
        if 1 <= number <= 10 and number not in found:
            found.append(number)
    return sorted(found) if len(found) >= 2 else []


def answer_keyboard(prompt):
    """أزرار بأرقام القائمة، لو فيه قائمة. غير كده None."""
    numbers = numbered_options(prompt)
    if not numbers:
        return None
    rows, row = [], []
    for number in numbers:
        row.append({"text": str(number), "callback_data": "ans:%d" % number})
        if len(row) == 5:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return {"inline_keyboard": rows}


def download(file_id):
    info = api("getFile", file_id=file_id)
    url = "https://api.telegram.org/file/bot%s/%s" % (
        TELEGRAM_BOT_TOKEN, info["file_path"])
    with urllib.request.urlopen(url, timeout=60) as resp:
        return resp.read()


# ================== مساعدات ==================

def clean_name(raw):
    """اسم سكريبت آمن: حروف إنجليزي وأرقام و _ و - بس."""
    text = (raw or "").strip()
    name = text.splitlines()[0].strip() if text else ""
    name = name.lstrip("/").strip()
    if name.lower().startswith("save "):
        name = name[5:].strip()
    if name.lower().endswith(".py"):
        name = name[:-3]
    return name if NAME_RE.match(name) else ""


def cap(text):
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + "\n… (الباقي اتقص)"
    return text


# ================== البث الحيّ للمخرجات ==================

LIVE_INTERVAL = 3.0    # أقل مدة بين تحديثين للرسالة الواحدة (ثانية)
LIVE_LINES = 12        # آخر كام سطر يظهروا في رسالة التحديث
LIVE_CHARS = 2800      # أقصى عدد حروف في رسالة التحديث
LIVE_LOCK = threading.Lock()
LIVE = {"active": False, "call": None, "chat_id": None, "msg_id": None,
        "last": "", "at": 0.0, "lines": [], "cur": [], "overwrite": False,
        "thread": None}


def live_push(text):
    """بنجمع اللي السكريبت طبعه. \r معناها السطر بيتكتب من الأول (شريط تقدم)."""
    if not text:
        return
    with LIVE_LOCK:
        for char in text:
            if char == "\n":
                line = "".join(LIVE["cur"]).rstrip()
                LIVE["cur"] = []
                if LIVE["overwrite"]:
                    LIVE["overwrite"] = False
                else:
                    LIVE["lines"].append(line)
            elif char == "\r":
                line = "".join(LIVE["cur"]).rstrip()
                LIVE["cur"] = []
                if line:
                    LIVE["lines"].append(line)
                    LIVE["overwrite"] = True
            else:
                if LIVE["overwrite"]:
                    LIVE["overwrite"] = False
                    if LIVE["lines"]:
                        LIVE["lines"].pop()
                LIVE["cur"].append(char)
        if len(LIVE["lines"]) > 200:
            del LIVE["lines"][:-200]


def live_body():
    """آخر الكلام اللي هيتحط في رسالة التحديث."""
    with LIVE_LOCK:
        lines = list(LIVE["lines"])
        tail = "".join(LIVE["cur"]).rstrip()
    if tail:
        lines.append(tail)
    lines = [line for line in lines if line.strip()][-LIVE_LINES:]
    body = "\n".join(lines)
    if len(body) > LIVE_CHARS:
        body = "…" + body[-LIVE_CHARS:]
    return "⏳ شغّال…\n\n" + body if body else "⏳ شغّال…"


def clean_output(text):
    """\r معناها السطر اتكتب من الأول، فبناخد آخر نسخة منه في النتيجة النهائية."""
    out = []
    for line in (text or "").replace("\r\n", "\n").split("\n"):
        if "\r" in line:
            parts = [piece for piece in line.split("\r") if piece.strip()]
            line = parts[-1] if parts else ""
        out.append(line)
    return "\n".join(out)


def live_tick(force=False):
    """تحديث الرسالة، مرة كل LIVE_INTERVAL ثانية بحد أقصى، ولو الكلام اتغيّر بس."""
    if not LIVE["active"]:
        return
    body = live_body()
    if body == LIVE["last"]:
        return
    if not force and time.time() - LIVE["at"] < LIVE_INTERVAL:
        return
    LIVE["at"] = time.time()
    try:
        if not LIVE["msg_id"]:
            result = LIVE["call"]("sendMessage",
                                  {"chat_id": LIVE["chat_id"], "text": body,
                                   "disable_web_page_preview": True})
            LIVE["msg_id"] = (result or {}).get("message_id")
        else:
            LIVE["call"]("editMessageText",
                         {"chat_id": LIVE["chat_id"], "message_id": LIVE["msg_id"],
                          "text": body, "disable_web_page_preview": True})
        LIVE["last"] = body
    except Exception:
        pass


def live_loop():
    while LIVE["active"]:
        time.sleep(0.5)
        try:
            live_tick()
        except Exception:
            pass


def live_start(call, chat_id):
    """رسالة واحدة بتتعدّل أول بأول، وبالآخر بتتمسح وبتيجي رسالة النتيجة."""
    LIVE.update({"active": True, "call": call, "chat_id": chat_id,
                 "msg_id": None, "last": "", "at": 0.0,
                 "lines": [], "cur": [], "overwrite": False})
    try:
        result = call("sendMessage", {"chat_id": chat_id, "text": "⏳ شغّال…",
                                      "disable_web_page_preview": True})
        LIVE["msg_id"] = (result or {}).get("message_id")
        LIVE["last"] = "⏳ شغّال…"
        LIVE["at"] = time.time()
    except Exception:
        pass
    thread = threading.Thread(target=live_loop, daemon=True)
    LIVE["thread"] = thread
    thread.start()


def live_stop():
    """بنمسح رسالة التحديث، وبعدها بتيجي رسالة النتيجة النهائية زي الأول."""
    LIVE["active"] = False
    thread = LIVE["thread"]
    if thread is not None:
        thread.join(timeout=1.5)
    chat_id, msg_id, call = LIVE["chat_id"], LIVE["msg_id"], LIVE["call"]
    LIVE.update({"msg_id": None, "thread": None, "call": None, "chat_id": None})
    if msg_id and call:
        try:
            call("deleteMessage", {"chat_id": chat_id, "message_id": msg_id})
        except Exception:
            pass


def stream_output(stream):
    """بيقرأ المخرجات حرف حرف: التحديث يبان فورًا حتى جوه السطر (شريط تقدم)."""
    import queue

    items = queue.Queue()

    def reader():
        try:
            while True:
                char = stream.read(1)
                if not char:
                    break
                items.put(char)
        except Exception:
            pass
        finally:
            items.put(None)

    threading.Thread(target=reader, daemon=True).start()
    buffer = []
    while True:
        try:
            char = items.get(timeout=0.3)
        except queue.Empty:
            if buffer:
                yield "".join(buffer), False
                del buffer[:]
            continue
        if char is None:
            if buffer:
                yield "".join(buffer), False
            return
        buffer.append(char)
        if char in ("\n", "\r"):
            yield "".join(buffer), char == "\n"
            del buffer[:]


def _interrupt(thread):
    """محاولة إيقاف ثريد عالق — أفضل جهد، مش مضمونة."""
    try:
        import ctypes
        ctypes.pythonapi.PyThreadState_SetAsyncExc(
            ctypes.c_ulong(thread.ident), ctypes.py_object(SystemExit))
    except Exception:
        pass


def hide_secrets():
    """بنشيل التوكنات من البيئة ومن متغيرات الموديول وقت تشغيل السكريبت."""
    global TELEGRAM_BOT_TOKEN, HF_TOKEN
    saved = {
        "token": TELEGRAM_BOT_TOKEN,
        "hf": HF_TOKEN,
        "env_token": os.environ.pop("TELEGRAM_BOT_TOKEN", None),
        "env_hf": os.environ.pop("HF_TOKEN", None),
    }
    TELEGRAM_BOT_TOKEN = ""
    HF_TOKEN = ""
    return saved


def restore_secrets(saved):
    global TELEGRAM_BOT_TOKEN, HF_TOKEN
    TELEGRAM_BOT_TOKEN = saved["token"]
    HF_TOKEN = saved["hf"]
    if saved["env_token"] is not None:
        os.environ["TELEGRAM_BOT_TOKEN"] = saved["env_token"]
    if saved["env_hf"] is not None:
        os.environ["HF_TOKEN"] = saved["env_hf"]


BOOTSTRAP = r"""# -*- coding: utf-8 -*-
import builtins, sys

# --- stdlib stand-ins for requests / rich, so scripts run without pip ---
def _has_module(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _requests_ok():
    # requests يبقى موجود بس لو هو ومكتبته urllib3 شغالين مع بعض.
    try:
        import requests  # noqa: F401
        import urllib3  # noqa: F401
        requests.Session()
        return True
    except Exception:
        return False


class _PoolResponse(object):
    # رد بشكل urllib3.HTTPResponse مبني على urllib.request.
    def __init__(self, status, data, headers):
        self.status = status
        self.code = status
        self.data = data
        self.headers = dict(headers or {})
        self.reason = ""

    def read(self):
        return self.data

    def json(self):
        import json as _json
        return _json.loads(self.data.decode("utf-8", "replace"))

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _Urllib3Warning(Warning):
    pass


class _Retry(object):
    # بديل urllib3.util.retry.Retry.
    def __init__(self, *args, **kwargs):
        self.total = kwargs.get("total", args[0] if args else 3)

    def increment(self, *args, **kwargs):
        return self


class _PoolManager(object):
    # بديل urllib3.PoolManager بالـstdlib عشان import urllib3 ما يكسرش السكريبت.
    def __init__(self, *args, **kwargs):
        pass

    def request(self, method, url, body=None, headers=None, timeout=None, **kwargs):
        import urllib.request as _u
        import urllib.error as _ue
        request = _u.Request(url, data=body, method=(method or "GET").upper(),
                             headers=headers or {})
        try:
            with _u.urlopen(request, timeout=timeout or 30) as response:
                return _PoolResponse(response.status, response.read(), response.headers)
        except _ue.HTTPError as error:
            return _PoolResponse(error.code, error.read(), error.headers)

    def urlopen(self, method, url, **kwargs):
        return self.request(method, url, **kwargs)


def _install_stand_ins():
    import json as _json
    import types as _types
    import urllib.request as _u
    import urllib.parse as _p
    import urllib.error as _ue
    import http.cookiejar as _cj
    import socket as _sk
    import ssl as _ssl
    import re as _re

    class RequestException(Exception):
        pass

    class Timeout(RequestException):
        pass

    class _H(dict):
        def get(self, key, default=None):
            for name, value in self.items():
                if name.lower() == str(key).lower():
                    return value
            return default

    class _R(object):
        def __init__(self, code, headers, body, url=""):
            self.status_code = code
            self.headers = headers
            self.content = body
            self.url = url
            self.text = body.decode("utf-8", "replace")

        def json(self):
            return _json.loads(self.text)

    class _Cookies(object):
        def __init__(self, jar):
            self._jar = jar

        def set(self, name, value, domain=None, path="/"):
            self._jar.set_cookie(_cj.Cookie(0, name, str(value), None, False,
                                           domain or "", bool(domain), False,
                                           path, True, False, None, False, None, None, {}))

        def get(self, name, default=None):
            for cookie in self._jar:
                if cookie.name == name:
                    return cookie.value
            return default

    class _NoRedir(_u.HTTPRedirectHandler):
        def redirect_request(self, *a):
            return None

    class Session(object):
        def __init__(self):
            self.headers = _H()
            self.proxies = {}
            self._jar = _cj.CookieJar()
            self.cookies = _Cookies(self._jar)

        def _open(self, handlers, request, timeout, url):
            opener = _u.build_opener(*handlers)
            try:
                with opener.open(request, timeout=timeout) as response:
                    return _R(response.getcode(), _H(dict(response.headers)),
                              response.read(), response.geturl())
            except _ue.HTTPError as error:
                return _R(error.code, _H(dict(error.headers)), error.read(), url)

        def _send(self, method, url, json_body=None, data=None, headers=None,
                  timeout=20, allow_redirects=True, **kw):
            sent = _H(self.headers)
            if headers:
                sent.update(headers)
            body = None
            if json_body is not None:
                body = _json.dumps(json_body).encode("utf-8")
                if not sent.get("Content-Type"):
                    sent["Content-Type"] = "application/json"
            elif data is not None:
                if isinstance(data, dict):
                    body = _p.urlencode(data).encode("utf-8")
                elif isinstance(data, str):
                    body = data.encode("utf-8")
                else:
                    body = data
            request = _u.Request(url, data=body, method=method)
            for name, value in sent.items():
                request.add_header(name, value)
            handlers = [_u.HTTPCookieProcessor(self._jar)]
            if self.proxies:
                handlers.append(_u.ProxyHandler(dict(self.proxies)))
            if not allow_redirects:
                handlers.append(_NoRedir())
            try:
                return self._open(handlers, request, timeout, url)
            except _sk.timeout:
                raise Timeout()
            except _ue.URLError as error:
                reason = getattr(error, "reason", None)
                if isinstance(reason, _sk.timeout):
                    raise Timeout()
                if isinstance(reason, _ssl.SSLError) and "CERTIFICATE_VERIFY_FAILED" in str(reason):
                    handlers.append(_u.HTTPSHandler(context=_ssl._create_unverified_context()))
                    return self._open(handlers, request, timeout, url)
                raise RequestException(str(error))

        def get(self, url, **kw):
            return self._send("GET", url, **kw)

        def post(self, url, **kw):
            return self._send("POST", url, **kw)

        def put(self, url, **kw):
            return self._send("PUT", url, **kw)

        def delete(self, url, **kw):
            return self._send("DELETE", url, **kw)

        def close(self):
            pass

    if "requests" not in sys.modules and not _requests_ok():
        if True:
            module = _types.ModuleType("requests")
            module.Session = Session
            module.RequestException = RequestException
            module.Timeout = Timeout
            module.exceptions = _types.SimpleNamespace(
                Timeout=Timeout, RequestException=RequestException)
            module.get = lambda u, **k: Session().get(u, **k)
            module.post = lambda u, **k: Session().post(u, **k)
            sys.modules["requests"] = module

    if "urllib3" not in sys.modules and not _has_module("urllib3"):
        pool = _types.ModuleType("urllib3")
        pool.PoolManager = _PoolManager
        pool.HTTPConnectionPool = _PoolManager
        pool.ProxyManager = _PoolManager
        pool.Timeout = Timeout
        pool.exceptions = _types.SimpleNamespace(
            InsecureRequestWarning=_Urllib3Warning, SecurityWarning=_Urllib3Warning,
            HTTPError=Exception, MaxRetryError=Exception, TimeoutError=Exception,
            ConnectionError=Exception, SSLError=Exception, ProtocolError=Exception,
            NewConnectionError=Exception, ProxyError=Exception, ReadTimeoutError=Exception)
        pool.disable_warnings = lambda *a, **k: None
        pool.__version__ = "stdlib"
        pool.__path__ = []
        pool.util = _types.ModuleType("urllib3.util")
        pool.util.__path__ = []
        pool.util.retry = _types.ModuleType("urllib3.util.retry")
        pool.util.retry.Retry = _Retry
        pool.util.Timeout = Timeout
        sys.modules["urllib3.util"] = pool.util
        sys.modules["urllib3.util.retry"] = pool.util.retry
        sys.modules["urllib3"] = pool

    def _plain(value):
        if not isinstance(value, str):
            return str(value)
        return _re.sub(r"\[/?[a-zA-Z0-9 #_.:\-]*\]", "", value)

    class Text(object):
        def __init__(self, text=""):
            self._parts = [str(text)] if text else []

        def append(self, text, style=None):
            self._parts.append(str(text))
            return self

        def __str__(self):
            return "".join(self._parts)

    class Console(object):
        def print(self, *args, **kwargs):
            print(" ".join(_plain(a) for a in args), flush=True)

        def status(self, *args, **kwargs):
            class _Status(object):
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False
            return _Status()

    class Panel(object):
        @staticmethod
        def fit(text, **kwargs):
            return text

    class _Task(object):
        def __init__(self, desc, total, status):
            self.description = desc
            self.total = total
            self.completed = 0
            self.fields = {"status": status}

    class Progress(object):
        def __init__(self, *args, **kwargs):
            self.tasks = []

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def add_task(self, desc, total=None, completed=0, status="", **kw):
            task = _Task(desc, total, status)
            task.completed = completed
            self.tasks.append(task)
            return task

        def update(self, task, advance=None, completed=None, total=None, status=None, **kw):
            if advance is not None:
                task.completed += advance
            if completed is not None:
                task.completed = completed
            if total is not None:
                task.total = total
            if status is not None:
                task.fields["status"] = status

        def advance(self, task, n=1):
            task.completed += n

    class _Widget(object):
        def __init__(self, *args, **kwargs):
            pass

    class Prompt(object):
        @staticmethod
        def ask(question, choices=None, default=None, password=False, **kw):
            while True:
                answer = input(_plain(question) + " ").strip()
                if not answer and default is not None:
                    return default
                if choices is None or answer in choices:
                    return answer
                print("Choose one of: " + ", ".join(choices), flush=True)

    if "rich" not in sys.modules:
        try:
            import rich  # noqa: F401
        except ImportError:
            rich = _types.ModuleType("rich")
            console = _types.ModuleType("rich.console")
            console.Console = Console
            panel = _types.ModuleType("rich.panel")
            panel.Panel = Panel
            text = _types.ModuleType("rich.text")
            text.Text = Text
            prompt = _types.ModuleType("rich.prompt")
            prompt.Prompt = Prompt
            progress = _types.ModuleType("rich.progress")
            for name in ("SpinnerColumn", "BarColumn", "TextColumn", "TaskProgressColumn",
                         "MofNCompleteColumn", "TimeElapsedColumn", "TimeRemainingColumn"):
                setattr(progress, name, _Widget)
            progress.Progress = Progress
            for name, module in (("console", console), ("panel", panel), ("text", text),
                                 ("prompt", prompt), ("progress", progress)):
                sys.modules["rich." + name] = module
                setattr(rich, name, module)
            sys.modules["rich"] = rich

    # لو rich الحقيقي متحمل، بنستبدل Prompt.ask بس عشان يسأل عن طريق الشات
    try:
        import rich.prompt as _real_prompt
        _real_prompt.Prompt.ask = staticmethod(Prompt.ask)
    except Exception:
        pass


_install_stand_ins()


def _ask(prompt=""):
    if prompt:
        sys.stdout.write(str(prompt))
        sys.stdout.flush()
    sys.stdout.write("\n__TG_ASK__\n")
    sys.stdout.flush()
    line = sys.stdin.readline()
    if not line:
        raise EOFError("مفيش رد على السؤال")
    return line.rstrip("\n")

builtins.input = _ask

target = sys.argv[1]
with open(target, "r", encoding="utf-8") as fh:
    source = fh.read()
ns = {"__name__": "__main__", "__file__": target}
exec(compile(source, target, "exec"), ns)
"""


def _watch(proc):
    """يقتل العملية لو عدّى الوقت، وبيتمدد طول ما هو مستني رد."""
    while proc.poll() is None:
        if SESSION.get("waiting"):
            SESSION["deadline"] = time.time() + TIMEOUT
        elif time.time() > SESSION.get("deadline", 0):
            SESSION["killed"] = "timeout"
            try:
                proc.kill()
            except Exception:
                pass
            return
        time.sleep(0.2)


def run_code(name, source, chat_id=None):
    """يشغّل السكريبت في عملية منفصلة: مخرجاته مقصوصة، وinput بيترد من الشات."""
    import shutil
    import subprocess
    import tempfile

    tmpdir = tempfile.mkdtemp(prefix="tgscript_")
    script_path = os.path.join(tmpdir, "script.py")
    boot_path = os.path.join(tmpdir, "boot.py")
    with io.open(script_path, "w", encoding="utf-8") as fh:
        fh.write(source)
    with io.open(boot_path, "w", encoding="utf-8") as fh:
        fh.write(BOOTSTRAP)

    env = {k: v for k, v in os.environ.items()
           if k not in ("TELEGRAM_BOT_TOKEN", "HF_TOKEN", "WEBHOOK_SECRET")}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    proc = subprocess.Popen(
        [sys.executable, "-u", boot_path, script_path],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, bufsize=0,
        env=env, cwd=tmpdir)
    proc.stdin = io.TextIOWrapper(proc.stdin, encoding="utf-8", newline="\n")
    output = io.TextIOWrapper(proc.stdout, encoding="utf-8",
                              errors="replace", newline="")
    SESSION["proc"] = proc
    SESSION["deadline"] = time.time() + TIMEOUT
    SESSION["killed"] = None
    threading.Thread(target=_watch, args=(proc,), daemon=True).start()

    chunks = []
    live_start(lambda method, params: api(method, **params), chat_id)
    try:
        for segment, ended in stream_output(output):
            live_push(segment)
            if ended and segment.strip() == ASK_MARK:
                prompt = clean_output("".join(chunks)).strip()
                del chunks[:]
                if prompt:
                    send(chat_id, prompt, keyboard=answer_keyboard(prompt))
                else:
                    send(chat_id, "السكريبت بيسأل (مفيش نص):")
                ev = threading.Event()
                SESSION["event"] = ev
                SESSION["answer"] = None
                SESSION["waiting"] = True
                got = ev.wait(INPUT_WAIT)
                SESSION["waiting"] = False
                SESSION["event"] = None
                ans = SESSION.get("answer") if got else None
                SESSION["answer"] = None
                if ans is None:
                    SESSION["killed"] = "cancelled" if got else "input_timeout"
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    break
                try:
                    proc.stdin.write(ans + "\n")
                    proc.stdin.flush()
                except Exception:
                    break
                SESSION["deadline"] = time.time() + TIMEOUT
                continue
            chunks.append(segment)
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
        rc = proc.wait(timeout=5)
        SESSION["proc"] = None
        shutil.rmtree(tmpdir, ignore_errors=True)
        live_stop()

    killed = SESSION.get("killed")
    if killed == "timeout":
        code = "timeout"
    elif killed == "cancelled":
        code = "cancelled"
    elif killed == "input_timeout":
        code = "input_timeout"
    else:
        code = 0 if rc == 0 else rc
    return code, clean_output("".join(chunks)), ""


# ================== الأوامر ==================

def cmd_help(chat_id):
    send_with_scripts(chat_id, "ابعت ملف .py وهشغّله على طول وارجّعلك النتيجة.\n"
                  "لو عايز تحفظه: ابعت الملف والكابشن فيه الاسم.\n"
                  "لو السكريبت سأل (input) هيسألك هنا، ابعت الرد عادي.\n"
                  "/cancel يوقف التشغيل.\n"
                  "/save اسم + الكود تحته\n"
                  "/list  /run اسم  /del اسم  /last")


def cmd_list(chat_id):
    names = list_scripts()
    if not names:
        return send_with_scripts(chat_id, "مفيش سكريبتات لسه.")
    shown = ", ".join(names[:MAX_LIST])
    more = "" if len(names) <= MAX_LIST else "\nو%s كمان" % (len(names) - MAX_LIST)
    send_with_scripts(chat_id, "عندك %d:\n%s%s\n\nدوس على الاسم تشغّله."
                      % (len(names), shown, more))


def cmd_save(chat_id, rest):
    name = clean_name(rest)
    code = rest.split("\n", 1)[1] if "\n" in rest else ""
    if not name:
        return send(chat_id, "اكتب الاسم صح: /save اسم")
    if not code.strip():
        return send(chat_id, "مفيش كود. اكتب الاسم في أول سطر والكود تحته.")
    if len(code) > MAX_SOURCE:
        return send(chat_id, "الكود كبير أوي.")
    write_script(name, code)
    send_with_scripts(chat_id, "تم، حفظت: %s" % name)


def cmd_document(chat_id, doc, caption):
    size = int(doc.get("file_size") or 0)
    if size > MAX_SOURCE:
        return send(chat_id, "الملف كبير أوي.")
    name = clean_name(caption)
    raw = download(doc["file_id"])
    try:
        code = raw.decode("utf-8")
    except UnicodeDecodeError:
        return send(chat_id, "الملف مش نص UTF-8.")
    if name:
        write_script(name, code)
        return send_with_scripts(chat_id, "تم، حفظت: %s" % name)
    # مفيش كابشن: بنشغّله على طول من غير ما نحفظه
    label = clean_name(os.path.splitext(doc.get("file_name") or "")[0]) or "script"
    run_source(chat_id, label, code)


def run_source(chat_id, name, source):
    """يشغّل كود جاهز ويبعت النتيجة بنفس شكل /run."""
    global RUNNING
    if RUNNING:
        return send(chat_id, "فيه سكريبت شغال دلوقتي. استنى يخلص أو ابعت /cancel.")
    RUNNING = True
    SESSION.update({"active": True, "waiting": False, "chat_id": chat_id,
                    "answer": None, "event": None, "started": time.time(),
                    "killed": None})
    started = time.time()
    try:
        code, stdout, stderr = run_code(name, source, chat_id)
    finally:
        SESSION.update({"active": False, "waiting": False, "event": None,
                        "answer": None, "chat_id": None, "proc": None,
                        "started": 0.0})
        RUNNING = False
    secs = round(time.time() - started, 1)

    body = cap("\n".join(p.strip() for p in (stdout, stderr) if p.strip()))
    LAST.update({"name": name, "code": code, "output": body})

    react_msg = SESSION.get("react_msg")
    SESSION["react_msg"] = None
    if react_msg:
        react(react_msg[0], react_msg[1], "✅" if code == 0 else "❌")

    send(chat_id, result_card(name, code, secs, body),
         keyboard=result_keyboard(name), markdown_html=True)


def cancel_run(chat_id):
    """يلغي تشغيل شغال أو سؤال مستني رد."""
    if not RUNNING:
        return send(chat_id, "مفيش حاجة شغالة.")
    ev = SESSION.get("event")
    if ev is not None:
        SESSION["answer"] = None
        ev.set()
    proc = SESSION.get("proc")
    if proc is not None:
        try:
            proc.kill()
        except Exception:
            pass
    SESSION["killed"] = "cancelled"
    send(chat_id, "بوّقف.")


def cmd_run(chat_id, rest):
    name = clean_name(rest)
    if not name:
        return send(chat_id, "اكتب اسم السكريبت: /run اسم")
    source, _sha = read_script(name)
    if source is None:
        return send(chat_id, "مفيش سكريبت اسمه %s. /list" % name)
    run_source(chat_id, name, source)


def cmd_del(chat_id, rest):
    name = clean_name(rest)
    if not name:
        return send(chat_id, "اكتب اسم السكريبت: /del اسم")
    if not delete_script(name):
        return send(chat_id, "مفيش سكريبت اسمه %s." % name)
    send_with_scripts(chat_id, "تمسح: %s" % name)


def cmd_last(chat_id):
    if not LAST["name"]:
        return send(chat_id, "لسه مفيش تشغيل.")
    body = LAST["output"] or "مفيش مخرجات"
    send(chat_id, "آخر تشغيل: %s (كود %s)\n%s"
         % (LAST["name"], LAST["code"], cap(body)))


# ================== استقبال الرسائل ==================

def handle_callback(cb):
    """لمسة على زرار سكريبت."""
    user = cb.get("from") or {}
    if OWNER_ID and int(user.get("id") or 0) != OWNER_ID:
        return
    cb_id = cb.get("id")
    if cb_id:
        try:
            api("answerCallbackQuery", callback_query_id=cb_id)
        except Exception as exc:
            say("answerCallbackQuery:", exc)
    data = (cb.get("data") or "").strip()
    message = cb.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id") or OWNER_ID
    if data == "noop":
        return
    if data.startswith("ans:"):
        if not (SESSION.get("active") and SESSION.get("waiting")):
            return send(chat_id, "مفيش سؤال مستني رد دلوقتي.")
        SESSION["answer"] = data[4:]
        event = SESSION.get("event")
        if event is not None:
            event.set()
        return
    if data.startswith("page:"):
        try:
            page = int(data[5:])
        except ValueError:
            page = 0
        kb = scripts_keyboard(page)
        message_id = message.get("message_id")
        if message_id:
            try:
                return api("editMessageReplyMarkup", chat_id=chat_id,
                           message_id=message_id, reply_markup=kb)
            except Exception as exc:
                say("editMessageReplyMarkup:", exc)
        return send(chat_id, "عندك %d سكريبت." % len(list_scripts()), keyboard=kb)
    if data.startswith("del:"):
        name = clean_name(data[4:])
        if not name:
            return send(chat_id, "اسم السكريبت مش صح.")
        if delete_script(name):
            return send_with_scripts(chat_id, "🗑 اتشال: <b>%s</b>" % html.escape(name),
                                     markdown_html=True)
        return send(chat_id, "مفيش سكريبت اسمه %s." % html.escape(name))
    if data == "add":
        return send(chat_id,
                    "ابعت ملف .py هنا، وحط الاسم في الكابشن.\n"
                    "مثال: الكابشن يكون Tofas، وبعدها هيتحفظ ويزوّد زرار باسمه.")
    if not data.startswith("run:"):
        return
    name = clean_name(data[4:])
    if not name:
        return send(chat_id, "اسم السكريبت مش صح.")
    source, _sha = read_script(name)
    if source is None:
        return send(chat_id, "مفيش سكريبت اسمه %s. /list" % name)
    if RUNNING:
        return send(chat_id, "فيه سكريبت شغال دلوقتي. استنى يخلص أو ابعت /cancel.")
    react(chat_id, message.get("message_id"), "👀")
    SESSION["react_msg"] = (chat_id, message.get("message_id"))
    threading.Thread(target=run_source, args=(chat_id, name, source),
                     daemon=True).start()


def _safe_handle_callback(cb):
    try:
        handle_callback(cb)
    except Exception as exc:
        say("خطأ في زرار:", exc)


def handle(msg):
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}

    if chat.get("type") != "private":
        return
    chat_id = chat.get("id")
    user_id = user.get("id")

    # مفيش مالك متظبط: بنسجّل رقم اللي كلّمنا في اللوج وبنسكت
    if not OWNER_ID:
        say("OWNER_CANDIDATE", user_id, (user.get("username") or "-"))
        if (msg.get("text") or "").strip().lower().startswith("/start"):
            return send(chat_id, "البوت لسه بيتظبط. جرّب /start تاني بعد شوية.")
        return

    # أي حد غير المالك: تجاهل تام، مفيش أي رد
    if user_id != OWNER_ID:
        return

    text = (msg.get("text") or "").strip()

    # فيه سؤال من السكريبت مستني رد: الرسالة دي هي الإجابة
    if SESSION["active"] and SESSION["waiting"] and chat_id == SESSION["chat_id"]:
        low = text.lower()
        if low in ("/cancel", "/stop", "الغاء", "إلغاء", "الغي"):
            return cancel_run(chat_id)
        if not text:
            return send(chat_id, "مستني رد على السؤال. ابعت /cancel لو عايز تلغي.")
        SESSION["answer"] = text
        ev = SESSION.get("event")
        if ev is not None:
            ev.set()
        return

    doc = msg.get("document")
    if doc:
        return cmd_document(chat_id, doc, msg.get("caption") or "")

    if not text.startswith("/"):
        return send(chat_id, "ابعت ملف .py أو /save اسم والكود تحته. /help")

    cmd, _, rest = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    rest = rest.strip()

    if cmd == "/start":
        send_with_scripts(chat_id, start_card(), markdown_html=True)
    elif cmd == "/help":
        cmd_help(chat_id)
    elif cmd == "/list":
        cmd_list(chat_id)
    elif cmd == "/save":
        cmd_save(chat_id, rest)
    elif cmd == "/run":
        cmd_run(chat_id, rest)
    elif cmd == "/del":
        cmd_del(chat_id, rest)
    elif cmd == "/last":
        cmd_last(chat_id)
    elif cmd in ("/cancel", "/stop"):
        cancel_run(chat_id)
    else:
        send(chat_id, "مش فاهم. /help")


# ================== سيرفر صغير عشان Render يفتكرنا شغالين ==================

def start_web_server():
    """سيرفر صغير: صفحة صحّة + مسار الويبهوك بتاع تيليجرام."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    hook_path = "/tg/%s" % WEBHOOK_SECRET if WEBHOOK_SECRET else "/tg"

    class Handler(BaseHTTPRequestHandler):
        def _ok(self, body=b"ok"):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path.split("?")[0] in ("/kero_bot.py", "/phone_bot.py"):
                return self._send_file(os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), "kero_bot.py"))
            self._ok()

        def _send_file(self, path):
            try:
                with open(path, "rb") as fh:
                    data = fh.read()
            except OSError:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/x-python; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="kero_bot.py"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if not self.path.startswith(hook_path):
                self.send_response(404)
                self.end_headers()
                return
            if WEBHOOK_SECRET and self.headers.get(
                    "X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
                self.send_response(403)
                self.end_headers()
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except Exception:
                self._ok()
                return
            self._ok()  # نرد بسرعة وتيليجرام ما يعيدش
            msg = payload.get("message")
            if msg:
                threading.Thread(target=_safe_handle, args=(msg,), daemon=True).start()
            cb = payload.get("callback_query")
            if cb:
                threading.Thread(target=_safe_handle_callback, args=(cb,),
                                 daemon=True).start()

        def log_message(self, *args):
            pass

    port = int(os.environ.get("PORT") or "10000")
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    say("web server على البورت", port, "| وضع الويبهوك:", bool(PUBLIC_URL and WEBHOOK_SECRET))


def _safe_handle(msg):
    try:
        handle(msg)
    except Exception as exc:
        say("خطأ في رسالة:", exc)


def poll_loop():
    offset = None
    while True:
        params = {"timeout": 50, "allowed_updates": ["message", "callback_query"]}
        if offset:
            params["offset"] = offset
        try:
            updates = api("getUpdates", **params)
        except Exception as exc:
            say("مشكلة في الاتصال:", exc)
            time.sleep(5)
            continue

        for upd in updates:
            offset = upd["update_id"] + 1
            cb = upd.get("callback_query")
            if cb:
                _safe_handle_callback(cb)
                continue
            msg = upd.get("message")
            if not msg:
                continue
            # بعد أي ريستارت نتجاهل الرسايل القديمة عشان ما ننفذش أمر قديم
            if int(msg.get("date") or 0) < START_TS - STALE_SECONDS:
                continue
            try:
                handle(msg)
            except Exception as exc:
                say("خطأ في رسالة:", exc)


def main():
    missing = []
    if not TELEGRAM_BOT_TOKEN:
        missing.append("TELEGRAM_BOT_TOKEN")
    if not HF_TOKEN:
        missing.append("HF_TOKEN")
    if not HF_REPO:
        missing.append("HF_REPO")

    start_web_server()
    if missing:
        say("ناقص متغيرات:", ", ".join(missing), "— البوت مش هيرد على حد لحد ما تتظبط.")
        while True:
            time.sleep(3600)

    if PUBLIC_URL and WEBHOOK_SECRET:
        # وضع الويبهوك: مفيش polling، والخدمة بتصحى لما تيجي رسالة
        try:
            api("setWebhook",
                url="%s/tg/%s" % (PUBLIC_URL, WEBHOOK_SECRET),
                secret_token=WEBHOOK_SECRET,
                allowed_updates=["message", "callback_query"])
            say("الويبهوك متظبط على", PUBLIC_URL)
        except Exception as exc:
            say("مش عرفت أظبط الويبهوك، هشتغل polling:", exc)
            threading.Thread(target=poll_loop, daemon=True).start()
    else:
        say("البوت شغال بالـ polling، صاحب البوت:", OWNER_ID)
        threading.Thread(target=poll_loop, daemon=True).start()

    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
