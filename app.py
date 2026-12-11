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


def send(chat_id, text):
    api("sendMessage", chat_id=chat_id, text=text[:4000],
        disable_web_page_preview=True)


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


def run_code(name, source):
    """يشغّل السكريبت جوه البوت في ثريد، بمخرجات مقصوصة ووقت محدد."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    state = {"code": 0}
    namespace = {"__name__": "__main__", "__file__": "%s.py" % name,
                 "__builtins__": builtins}

    def worker():
        try:
            exec(compile(source, "%s.py" % name, "exec"), namespace)
        except SystemExit as exc:
            state["code"] = exc.code if isinstance(exc.code, int) else 0
        except BaseException:
            traceback.print_exc(file=err_buf)
            state["code"] = 1

    thread = threading.Thread(target=worker, daemon=True)
    old_out, old_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = out_buf, err_buf
    timed_out = False
    try:
        thread.start()
        thread.join(TIMEOUT)
        if thread.is_alive():
            timed_out = True
            _interrupt(thread)
            thread.join(2)
    finally:
        sys.stdout, sys.stderr = old_out, old_err

    code = "timeout" if timed_out else state["code"]
    return code, out_buf.getvalue(), err_buf.getvalue()


# ================== الأوامر ==================

def cmd_help(chat_id):
    send(chat_id, "ابعت ملف .py وهشغّله على طول وارجّعلك النتيجة.\n"
                  "لو عايز تحفظه: ابعت الملف والكابشن فيه الاسم.\n"
                  "/save اسم + الكود تحته\n"
                  "/list  /run اسم  /del اسم  /last")


def cmd_list(chat_id):
    names = list_scripts()
    if not names:
        return send(chat_id, "مفيش سكريبتات لسه.")
    shown = ", ".join(names[:MAX_LIST])
    more = "" if len(names) <= MAX_LIST else "\nو%s كمان" % (len(names) - MAX_LIST)
    send(chat_id, "عندك %d:\n%s%s" % (len(names), shown, more))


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
    send(chat_id, "تم، حفظت: %s" % name)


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
        return send(chat_id, "تم، حفظت: %s" % name)
    # مفيش كابشن: بنشغّله على طول من غير ما نحفظه
    label = clean_name(os.path.splitext(doc.get("file_name") or "")[0]) or "script"
    run_source(chat_id, label, code)


def run_source(chat_id, name, source):
    """يشغّل كود جاهز ويبعت النتيجة بنفس شكل /run."""
    started = time.time()
    saved = hide_secrets()
    try:
        code, stdout, stderr = run_code(name, source)
    finally:
        restore_secrets(saved)
    secs = round(time.time() - started, 1)

    body = cap("\n".join(p.strip() for p in (stdout, stderr) if p.strip()))
    LAST.update({"name": name, "code": code, "output": body})

    if code == "timeout":
        send(chat_id, "وقف بعد %d ثانية (timeout)%s"
             % (TIMEOUT, "\n" + body if body else ""))
    elif code == 0:
        if body:
            send(chat_id, "تم (%sث)\n%s" % (secs, body))
        else:
            send(chat_id, "تم (%sث)، مفيش مخرجات" % secs)
    else:
        send(chat_id, "غلط، كود %s (%sث)\n%s"
             % (code, secs, body if body else "مفيش تفاصيل"))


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
    send(chat_id, "تمسح: %s" % name)


def cmd_last(chat_id):
    if not LAST["name"]:
        return send(chat_id, "لسه مفيش تشغيل.")
    body = LAST["output"] or "مفيش مخرجات"
    send(chat_id, "آخر تشغيل: %s (كود %s)\n%s"
         % (LAST["name"], LAST["code"], cap(body)))


# ================== استقبال الرسائل ==================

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

    doc = msg.get("document")
    if doc:
        return cmd_document(chat_id, doc, msg.get("caption") or "")

    text = (msg.get("text") or "").strip()
    if not text.startswith("/"):
        return send(chat_id, "ابعت ملف .py أو /save اسم والكود تحته. /help")

    cmd, _, rest = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    rest = rest.strip()

    if cmd in ("/start", "/help"):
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
            self._ok()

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
        params = {"timeout": 50, "allowed_updates": ["message"]}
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
                allowed_updates=["message"])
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
