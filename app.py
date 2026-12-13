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
بتضيع لو الخدمة عملت ريستارت. البوت مابيبعتش للمالك أي نص رسالة ولا إشعار استخدام؛
فيه قسم «المستخدمين» للأدمن بس، فيه رقم كل واحد واسمه وأول مرة دخل.
"""

import ast
import base64
import builtins
import datetime
import html
import importlib.util
import io
import json
import os
import re
import sys
import subprocess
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
API_BASE = (os.environ.get("TG_API_BASE") or "https://api.telegram.org").rstrip("/")
WEBHOOK_SECRET = (os.environ.get("WEBHOOK_SECRET") or "").strip()

# رقم صاحب البوت. لو مش متظبط، البوت بيفضل ساكت وما بيشغّلش أي حاجة.
try:
    OWNER_ID = int((os.environ.get("OWNER_ID") or "0").strip())
except ValueError:
    OWNER_ID = 0

# توقيت مصر لعرض تاريخ أول دخول في قسم المستخدمين
try:
    from zoneinfo import ZoneInfo

    CAIRO_TZ = ZoneInfo("Africa/Cairo")
except Exception:      # لو السيرفر مفيهوش بيانات توقيت
    CAIRO_TZ = datetime.timezone(datetime.timedelta(hours=2))

# بصمة النسخة: بتظهر على /version عشان نتأكد إن النشر وصل
VERSION = "etisalat-info-1"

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


# ================== سكريبتات البوت نفسه ==================
# الهدايا دي متخزنة جوه الملف نفسه، وأول ما البوت يقوم بيتحفظوا في الداتاسيت
# لو مش موجودين، فبيظهروا في لستة السكريبتات من غير ما حد يرفعهم بإيده.
# لو الداتاسيت فيه سكريبت بنفس الاسم، مش بنلمسه ومش بنكتب فوقه.

BUILTIN_SCRIPTS = {
    # هدية السوشيال (اتصالات)
    "DOWNLOAD_GIFT_1_SOCIAL_UNITS": r'''import os
import sys
import time
try:
    import requests
    import base64
    from colorama import Fore, Back, init
    from pyfiglet import Figlet
except:
    os.system('pip install requests')
    os.system('pip install pyfiglet')
    os.system('pip install colorama')

# تفعيل الألوان على كل الأنظمة
init(autoreset=True)

G = Fore.GREEN
R = Fore.RED

# دالة للطباعة حرف حرف
def slow_print(text, delay=0.05, color=Fore.GREEN):
    for char in text:
        sys.stdout.write(color + char + Fore.RESET)
        sys.stdout.flush()
        time.sleep(delay)
    print()

# دالة تعمل صندوق بحواف خضرا
def green_box(message):
    border = G + "═" * (len(message) + 4)
    print(G + "╔" + border + "╗")
    print(G + "║  " + Fore.RESET + message + G + "  ║")
    print(G + "╚" + border + "╝" + Fore.RESET)

def flag():
    logo_text = "ETISALAT"
    f = Figlet(font='slant', width=100)

    # اللوجو بلون أخضر
    print(Back.BLACK + G + f.renderText(logo_text) + Back.RESET + Fore.RESET)

    # إدخال البيانات
    slow_print("📱 أدخل رقمك :", 0.05)
    number = input(G + "> ")

    slow_print("🔑 أدخل كلمة السر :", 0.05)
    password = input(G + "> ")

    slow_print("📧 أدخل الإيميل :", 0.05)
    email = input(G + "> ")

    if "011" in number:
        num = number[+1:]
    else:
        num = number

    code = email + ":" + password
    base64_bytes = base64.b64encode(code.encode("ascii"))
    auth = base64_bytes.decode("ascii")
    xauth = "Basic " + auth

    urllog = "https://mab.etisalat.com.eg:11003/Saytar/rest/authentication/loginWithPlan"
    headerslog = {
        "applicationVersion": "2",
        "applicationName": "MAB",
        "Accept": "text/xml",
        "Authorization": xauth,
        "APP-BuildNumber": "964",
        "APP-Version": "27.0.0",
        "OS-Type": "Android",
        "OS-Version": "12",
        "APP-STORE": "GOOGLE",
        "Is-Corporate": "false",
        "Content-Type": "text/xml; charset=UTF-8",
        "Host": "mab.etisalat.com.eg:11003",
        "Connection": "Keep-Alive",
        "User-Agent": "okhttp/5.0.0-alpha.11",
    }

    datalog = "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><loginRequest><deviceId></deviceId><firstLoginAttempt>true</firstLoginAttempt><modelType></modelType><osVersion></osVersion><platform>Android</platform><udid></udid></loginRequest>"
    log = requests.post(urllog, headers=headerslog, data=datalog)

    if "true" in log.text:
        st = log.headers["Set-Cookie"]
        ck = st.split(";")[0]
        br = log.headers["auth"]

        urlsub = "https://mab.etisalat.com.eg:11003/Saytar/rest/servicemanagement/submitOrderV2"
        datasub = "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><submitOrderRequest><mabOperation></mabOperation><msisdn>%s</msisdn><operation>REDEEM</operation><productName>DOWNLOAD_GIFT_1_SOCIAL_UNITS</productName></submitOrderRequest>" % (num)

        headerssub = {
            'applicationVersion': '2',
            'applicationName': 'MAB',
            'Accept': 'text/xml',
            'Cookie': ck,
            'Language': 'ar',
            'APP-BuildNumber': '10501',
            'APP-Version': '30.2.0',
            'OS-Type': 'Android',
            'OS-Version': '7.1.2',
            'APP-STORE': 'GOOGLE',
            'auth': "Bearer " + br,
            'Is-Corporate': 'false',
            'Content-Type': 'text/xml; charset=UTF-8',
            'Host': 'mab.etisalat.com.eg:11003',
            'Connection': 'Keep-Alive',
            'User-Agent': 'okhttp/5.0.0-alpha.11',
        }

        subs = requests.post(urlsub, headers=headerssub, data=datasub).text

        if "true" in subs:
            green_box("✅ تم تفعيل هديتك من اتصالات بنجاح ✅")
        else:
            green_box("⚠️ البيانات غير صحيحة أو العرض متفعل بالفعل ⚠️")
    else:
        green_box("❌ الرقم أو كلمة السر غير صحيحة ❌")


flag()''',
    # هدية الاستريمنج (اتصالات)
    "DOWNLOAD_GIFT_2_STREAMING_UNITS": r'''import os
import sys
import time
try:
    import requests
    import base64
    from colorama import Fore, Back, init
    from pyfiglet import Figlet
except:
    os.system('pip install requests')
    os.system('pip install pyfiglet')
    os.system('pip install colorama')
    import requests
    import base64
    from colorama import Fore, Back, init
    from pyfiglet import Figlet

# تفعيل الألوان على كل الأنظمة
init(autoreset=True)

G = Fore.GREEN
R = Fore.RED

# دالة للطباعة حرف حرف
def slow_print(text, delay=0.05, color=Fore.GREEN):
    for char in text:
        sys.stdout.write(color + char + Fore.RESET)
        sys.stdout.flush()
        time.sleep(delay)
    print()

# دالة تعمل صندوق بحواف خضرا
def green_box(message):
    border = G + "═" * (len(message) + 4)
    print(G + "╔" + border + "╗")
    print(G + "║  " + Fore.RESET + message + G + "  ║")
    print(G + "╚" + border + "╝" + Fore.RESET)

def flag():
    logo_text = "ETISALAT"
    f = Figlet(font='slant', width=100)

    # اللوجو بلون أخضر
    print(Back.BLACK + G + f.renderText(logo_text) + Back.RESET + Fore.RESET)

    # إدخال البيانات
    slow_print("📱 أدخل رقمك :", 0.05)
    number = input(G + "> ")

    slow_print("🔑 أدخل كلمة السر :", 0.05)
    password = input(G + "> ")

    slow_print("📧 أدخل الإيميل :", 0.05)
    email = input(G + "> ")

    if "011" in number:
        num = number[1:]
    else:
        num = number

    code = email + ":" + password
    base64_bytes = base64.b64encode(code.encode("ascii"))
    auth = base64_bytes.decode("ascii")
    xauth = "Basic " + auth

    urllog = "https://mab.etisalat.com.eg:11003/Saytar/rest/authentication/loginWithPlan"
    headerslog = {
        "applicationVersion": "2",
        "applicationName": "MAB",
        "Accept": "text/xml",
        "Authorization": xauth,
        "APP-BuildNumber": "964",
        "APP-Version": "27.0.0",
        "OS-Type": "Android",
        "OS-Version": "12",
        "APP-STORE": "GOOGLE",
        "Is-Corporate": "false",
        "Content-Type": "text/xml; charset=UTF-8",
        "Host": "mab.etisalat.com.eg:11003",
        "Connection": "Keep-Alive",
        "User-Agent": "okhttp/5.0.0-alpha.11",
    }

    datalog = "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><loginRequest><deviceId></deviceId><firstLoginAttempt>true</firstLoginAttempt><modelType></modelType><osVersion></osVersion><platform>Android</platform><udid></udid></loginRequest>"
    log = requests.post(urllog, headers=headerslog, data=datalog)

    if "true" in log.text:
        st = log.headers["Set-Cookie"]
        ck = st.split(";")[0]
        br = log.headers["auth"]

        urlsub = "https://mab.etisalat.com.eg:11003/Saytar/rest/servicemanagement/submitOrderV2"
        datasub = "<?xml version='1.0' encoding='UTF-8' standalone='yes'?><submitOrderRequest><mabOperation></mabOperation><msisdn>%s</msisdn><operation>REDEEM</operation><productName>DOWNLOAD_GIFT_2_STREAMING_UNITS</productName></submitOrderRequest>" % (num)

        headerssub = {
            'applicationVersion': '2',
            'applicationName': 'MAB',
            'Accept': 'text/xml',
            'Cookie': ck,
            'Language': 'ar',
            'APP-BuildNumber': '10501',
            'APP-Version': '30.2.0',
            'OS-Type': 'Android',
            'OS-Version': '7.1.2',
            'APP-STORE': 'GOOGLE',
            'auth': "Bearer " + br,
            'Is-Corporate': 'false',
            'Content-Type': 'text/xml; charset=UTF-8',
            'Host': 'mab.etisalat.com.eg:11003',
            'Connection': 'Keep-Alive',
            'User-Agent': 'okhttp/5.0.0-alpha.11',
        }

        subs = requests.post(urlsub, headers=headerssub, data=datasub).text

        if "true" in subs:
            green_box("✅ تم تفعيل هديتك من اتصالات بنجاح ✅")
        else:
            green_box("⚠️ البيانات غير صحيحة أو العرض متفعل بالفعل ⚠️")
    else:
        green_box("❌ الرقم أو كلمة السر غير صحيحة ❌")


flag()''',
}


def seed_builtin_scripts(attempts=3, wait=15):
    """بيحفظ سكريبتات البوت في الداتاسيت لو مش موجودة، وما بيكسرش البوت لو الداتاسيت مش متاح."""
    if not HF_TOKEN or not HF_REPO:
        return
    attempts = max(1, int(attempts))
    for attempt in range(1, attempts + 1):
        try:
            existing = set(list_scripts())
            missing = [name for name in BUILTIN_SCRIPTS if name not in existing]
            for name in missing:
                write_script(name, BUILTIN_SCRIPTS[name])
                say("سكريبت البوت اتحفظ:", name)
            if not missing:
                say("سكريبتات البوت موجودة في الداتاسيت.")
            return
        except Exception as exc:
            say("حفظ سكريبتات البوت فشل (محاولة %d/%d):" % (attempt, attempts), exc)
            if attempt < attempts:
                time.sleep(wait)


# ================== تيليجرام ==================

def api(method, **params):
    url = "%s/bot%s/%s" % (API_BASE, TELEGRAM_BOT_TOKEN, method)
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


BOT_COMMANDS = [
    ("start", "ابدأ من هنا"),
    ("help", "طريقة الاستخدام"),
    ("cancel", "إيقاف التشغيل"),
]

BOT_ABOUT = "بشغّل سكريبتات بايثون من الشات وبوريك النتيجة."
BOT_DESCRIPTION = ("ابعت ملف .py وهشغّله على السيرفر وأرجّعلك النتيجة هنا. "
                   "تقدر تحفظ سكريبت وتبقى ليه زرار تشغله في أي وقت.")


def set_commands():
    """قائمة الأوامر اللي بتظهر لما يكتب / + وصف البوت."""
    try:
        api("setMyCommands",
            commands=[{"command": name, "description": text} for name, text in BOT_COMMANDS])
    except Exception as exc:
        say("setMyCommands:", exc)
    try:
        api("setMyShortDescription", short_description=BOT_ABOUT)
    except Exception as exc:
        say("setMyShortDescription:", exc)
    try:
        api("setMyDescription", description=BOT_DESCRIPTION)
    except Exception as exc:
        say("setMyDescription:", exc)


def is_admin(user_id):
    """الأدمن بس هو اللي يضيف أو يمسح أو يظبط."""
    try:
        return bool(OWNER_ID) and int(user_id or 0) == OWNER_ID
    except (TypeError, ValueError):
        return False


def remember_user(user):
    """بنسجّل مين دخل البوت: رقمه واسمه ويوزره وأول وآخر مرة شفناه.

    مفيش أي نص رسالة ولا محتوى بيتسجّل هنا، ومفيش حاجة بتتبعت للمالك.
    """
    if not isinstance(user, dict):
        return
    try:
        uid = int(user.get("id") or 0)
    except (TypeError, ValueError):
        return
    if not uid:
        return
    gate_load()
    rec, fresh = gate_record(uid)
    changed = bool(fresh)
    name = " ".join(part for part in ((user.get("first_name") or ""),
                                      (user.get("last_name") or "")) if part).strip()
    handle = (user.get("username") or "").strip()
    if name and rec.get("name") != name[:64]:
        rec["name"] = name[:64]
        changed = True
    if handle and rec.get("uname") != handle[:32]:
        rec["uname"] = handle[:32]
        changed = True
    now = int(time.time())
    seen = int(rec.get("seen") or 0)
    if not seen or now - seen > 3600:      # مش بنكتب على الداتاسيت مع كل رسالة
        rec["seen"] = now
        changed = True
    if changed:
        gate_save()


START_PHOTO_B64 = (
    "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"
    "YzdOjHWVTpjLXRzaHTrza509M7mtbzvOqqGuqmV5+3jaTjPfZjtomqJyNcs4rHBc95ejWIvLrhodbz0zvTfDdHQayTU3MjQpaslM"
    "uUnFimpEqhJTLJVSSmqlVMLu4e+XgGpUmkSaoQ0WuWi0qU1AyyqFmg2R0c3XKWjGquaXT1PK7sa9Hw/Z8W58e8tvVw6HNCjeSHLN"
    "dc9V4Of1PKjpvOpajTOUIZtpz6ZvVWGmda3hpNavPSaoM15cZrWbvr1m/Lz9vlt8qPT2s8Xf33J4fD7Hla59OKhFpj0JvudWek0U"
    "SaOzKdosyWomS0myVauc5uLJVIiblJHNimpJTRKqRd/B6GbwK4lJaskZSTSG2O8rmpmpAsb0mUYEdfH2S0h407m5a7OT0M67PE97"
    "wbjxd8ej1cdKioclWxesl6RZXl+pEebpz7SuRSxUtLrNy66c7l6b57l69ubWdNufTKa96bE85vCdOq+BHe+DO30OHizuejh6MLxi"
    "Nc9Ynrx3Tu359sdY1N1yW2ZE0JKb1mZouYi5qVUpM0rJVTZM3KTNSKakU1IvQ8/0c3gmpUm5JGrEALfDeWs9JlkZYrUloJV2cfZn"
    "TaedO5qL9Pz/AFMb6vn/AKL53XLyNs9PTyqotauLNHFjY6vXO45PL+i8teV51CGxDiGSzTTBy9l8emd9W/B7+euwsZviOLvuebn9"
    "SE8Z+njrOW86xwRD1zTnTWb1Wp0Sts7quac761zidBy6WakKy5hWOXNhDEkpWTFTcqWiZqRS0KakXo+d6Wb55USuBUCdiTQt8N5b"
    "innWJRZOmWtlwEs9nJ151QLOrauN/T870+e+n5/6H5/py8ipr0cqqaKuKW7iq0vOy7zuWstZPL5vT4IkkHDqJYAiRubPT9zLp5en"
    "Hy/Y8ea870fL6d8vWPPM66/Pvk1nowebOVRWuelTVdGvPsaeh5/XN9mHbR48+vzS8T1hZSSCasIc2JtMkubJmpJTmxS0SmiU0L0/"
    "M9OXhgMamaWoimROiszsDonG86AC5A0hqF18vVLTTzuqmpen1fJ9Xnro+f8AoPn98vIqX6eV1FF1FLpedl3na6VFVUuInDeTz8u7"
    "lkyqBWggGC9Lzfo5v0Lyrl6Mvn/T8C4rTO98aecmuLmwEJbzqtLz0Naztd9Obol9To87tLmpsibk5+buyl5lpkslKxRSuZmoJTST"
    "LVkpolORJoXqeV6ub5xU51FJ0SIEKwEUORLMyXcrONE0r6ubpzqgM6qpuOn1fJ9Tnvq+e+g+f3y8epfp5XUUXUUXedrdxRpedl52"
    "l5zXMjHowjHn7YOV1ICcdH0Xje5jtotKxvyvn/rfldZzaOnKlIzSEgmKNBpphoa7cnSuumuS93VydZqhClqyIuTPPWIwnfGoSEUO"
    "RS0kpqyZqRS0KWhet5PrZvFlcZ2kKwQgEUpasECAg6blZ1pDUV0c/TNUBnVXNy9Hp+Z6fPXT897/AIG+fjtP08aqWXUUXedrd52a"
    "XnRdRSmW+ZnhtJypqNePrxlzjozPX9Xg7+fbWs1Lj8x9Hmvz0/V8m+fzxpnrmAkYgaAdTZW+Wy9emHpLn0ZbmyTqZqElOUmKkjLX"
    "MwHIoqSVUopqbJTkU1Ik0L1/I9jN87PfHOw0qXB3Fhl38Jnrl2Wc+etVgdIQtiFDRXVydWdFxedVcXL0+hwd/PfT4H0Hz++XjNP0"
    "8ac0VUsuoqtLzqXS87LqKW0BhOmZzzrlFZaTKkuua9Dr5HjrulrnRtDNIelnB4H1fJc/LrXPpxQyxNBdxpB047rt1Ybr0bc2xqxU"
    "pcooqEmagmKgzy3wITSIaslORS5EnIS0L2fG9rN4ufXLG98tNJqHz7mEdGGs5bY9NiNeRQ6g5jRXM2Ep0YbZ1oRUumi6c607surn"
    "rT576D5/fLxmn6eVOWW5ZdRRd52ulZ0aXnS6OWTltJhj1c0QLplrrm89NLyrPTWsazqkNZ6uVp2xNXHkeL9V8zrOQ1viAx6xoaXn"
    "a9W/J6BGytdjO6UuGSHIocEy5FlpmmbFSlpJlyJORJoSEHteL7eb5aaxvVvXO8dHmmcd3n6mPRz92oufo0zeU3K5nauZYGt4mddG"
    "nLcvVpx9Gb1deG3Pe/j+34m+fjCfp405ZTmiqii6ilu86NLzo0qGtNMnk7eWOfs5uqa2vO8bu5ubdqodRY8dspY3501pwbutc+rS"
    "4+Wx+i+f1zdxWsVthsbdfJub9fn9a3UOwhyky4FLgUuUmKilLlCSQlyKWhJoSEHueH7udeWt8Mb21WmNcx2KsuL0eKzm6+X0NZ5p"
    "9bzs6DpDlHOs0Jw2CupcXtjc10ev4PbjXrfP+p5Vx4wHp405ZTllVFFVLNKzpdKzsu86XSs7HloS8m2Wk1rcVnVubmndkmFWTV3w"
    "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"
    "kXTckhybLCZcvi7GSI6cTy4nlxMkTKlybS5kvsR9VDr9rHbuL3YLGktYDV3GObiuMln4rpLoXJ1Oi0WLFh80/ctuS42Zi5fB/ToP"
    "1zVpdZb217x1ER9y5aWhDCHoXOuRC5bkqiRncuaxbGTsOoeYeYeYXb5Z7ReF8bFi3Lf6SdpV16um8Vv3szZkfctse1LUgM4t5OC5"
    "0+RCFhcc0ipxLI3bjyrkuXRaJliZYmWJpg8ZbRdps7IkLB7IfIvpP1cP1k3a4y18I7rFYUN4olt4nL+XnuLBCxzFStYcpVHFJESI"
    "uaxlMo1jcbLFuRkvydhYPo3xv1qOsOt/Xv3wjvisKBHdfk4yWbi+a+EduRyKlYiru2ESPNbkeLM2sXo2PBvCa9XZYvC32KH5JK0+"
    "roLfNh2jvisKJAp/lk80+hB8kpWKlS+EdFKRe5TFihC5bl8JDIv0tlzMSmZtW7vkeCH9en+Sr+Tqohudu0N8VhS0ILS+Wh0YvVCJ"
    "zspzcsEN2VymiKtyLCUzzTzTzTzEOoZi5LDYnIlMz3L4R93MiX2K+/ViW0S1sdo81IiV3l4DlfLBj0JSbeLeFNcqJVEiVRt31zMz"
    "szszMixPGbJSHghWO8dU+TbB/Yqa0+ruIuM7R5qRE4x24DoogPaW/JFENsb2J1DWbjTMkRwiS0xRHGo8LF8qzknct6ab9KLYIf2n"
    "rw/V/rHeyHbCHNAjc4/08J0Y4zXLSiLkm2KIrJOpcUJyMsIJ1KQ8jEjKQFtlKqFG8p0rUrEY/wAcKdycbU6a9C3uZjMLnb+mteH6"
    "qTN0SWEOamRR4n+PoxxaJRxW9PkezMw22Z1FKVSZLNm7qinSjBpxinCUbOA0TQopPOi1O85IpolrGLsZTIZTKLTG/wBeHx0d30+y"
    "d8HsQ25EimtIK54nP1dGI0LCTxiU+TKeUx0WOkZCnop0IzFwyTkRVmSRHBrSSHhl1SsSO6ZcsZTKWHEyiX1qOtOGrfufURlHs9ob"
    "ctPaG/ifyujez7PROXIinihYtEo3Emi7G28IIfLIaLCjhI72LYXMxmLl+S30+HE7HfkfO2biY9EyG3IrEIxKa18U+V0XvTZNekto"
    "1giniiOFjKZDKyzLCjctZPlYt7YMeCfRX1eH6y1T0FuxkNuWltHfxT5XQQ96e61VVZZp6NYIjyIvhcvikJEtFe7EIsNEt08GM743"
    "sXL/AGeH62w3pYlqMhtgsEUyHu8U+VzxV3GNir76e8ZWJJSJRym5bVIWKwuJ4IsWxrT1gi2CwZLFj2/sLGxsWLFsbfT4frMRf1MZ"
    "DbvjHeJD3+J/K5bEYEdMKvvjv/WJPbCIsVydkLGTsSf8yEMc9cxcqTseaQd8JbL3pGUsWwsL7HD9bs9kPdkfad8IkN4e7xP5XJFX"
    "FyVPcUtVaxItzJ8qxuVGThljGpo6ySlxJ51yFU8wqzzOBT0ZLb+0GMtjYy62LfW4br3OzGR2XIiJD8nifyuRacs/cUHq8Hghci5V"
    "g2R9U6kM0JZoDuzIxxaE7Dk8KS9UtJD27xlZ50ZkOaM8TOjMjMjMXLly5f6PDdbQsXuPVsj7eSPugR9/ifyujNakXZqV0Tdzshci"
    "5FjUZSVouRUtJ2Vio9LCjdtaq8ZbiHt3SLGU8tHligZDKWLFi30+G6S5GbkTvIWy5Ie5aEPd4p8oXQy3J+4g2XLEmLC+HdC5XtvN"
    "7Slru1BshTMkTJAcImSJVhaTZBktu/fCP2+G6Xbl1t3YhckfdH3Q93inyhb8ywq+9YLkTwT6DNjNcfqKcUo5jMZ0OojzdZVEidS+"
    "FHaq9ELdYRX2+F6XbG2ttNxbsXLEpv0R9/inyiO+FuRYV1quZFxdBkmXFJI8655o6kjM3hqRpTkSo5V3p+2o8IiERGL7PC9JbPG6"
    "L6o/sxcqKbKfv8U+UQ5HisKkbw7rF8qZcTFvjOWiU5tU35i4aKPKp3fDpk+EFwp/yohRjAnoSdyW6HhAsRWmCLFixYsW+nwvSjtj"
    "Ye62/s91yq5Ap7+K/KIY3L4rGtG0o7c9y5cTFjLV0YRjCpTUldpilY8wzGYcypIvpLcYiG52SLFi32OE6Ufbj/W+p3e65VvAhv4p"
    "8oWO4kWLck4Zo+2XQuJiYsGQ1qRelyru3r5h5qPOQ66JV7ibbb5EiCIjEJD5L/V4TpR9uOttlHbv3HyR3iQ38U+UumjiKV0t+gi4"
    "mJkpHDxLjekn62MlEysUG1CkOAztghC1HoIzGdGczIujQ0Lov9LhMe3I8Ie174f37o7/ANuWHuiiG/inyl1O1amX6NxSExeuUI6F"
    "SVkpXqLUykojistLZSyynLSb1jghHaKHBmuGUsWEi31eD6Ufb3eHf+wt+/LAiRPE/ldWROPJfnucJDWxIq3tT3ixPRyuStlho5De"
    "gsVstoEXdZE1KiOLX2eD6Ub3Htg9lshe5ctMgR38T+V1WSROPSgs0qUcsRnEOyiZjNpnJSL6uQ3pyIR3ixbDRKmh0y31uC5bc1zN"
    "jfSKEL3Llp7wI7+J/K6zGiccVzcJC8lhNnETvJF9LlyXOhbYRIS5pRLWf0+C6D5GJiZZPBC9y5ae8SJ4n8rqvFko8/fh45YFyvPR"
    "u7O2F+ZC5IkSPM0NF+Z9TgelfksbHZbL3LkRTIkd/E/ldWRIQxjjfmoRvUjtYcCtS0e/VRl0pkSPQsNfR4E06D5b3w/qtl7uWn7o"
    "i38U+V1WNFsHhJGXk4RarGrtP3dWDP6x3gLpP6HAdawtVrZbL3ctP3IXu8U+V1njJYv2lsOHhZRxqvSXusy3TQjsoiRF9KX0OAGt"
    "RJss7tNPI8qiPcyGRiWri00d3uto+7lpboj7vFPldd4MeHbCPvp7LBsfqcaKv5cStRTjKLj00U9HuoqzF0n1/Dx64f1/+alY7yV2"
    "9WJ3jZk5XSeWCN2z+sfdy0xEfd4p8rrvF78kdZQMxmNxIWDRVoqcatJ030YkcELpy6/h52IZUu8nHJUs1ck80mZkiKkxSE8NDt2j"
    "7hclLZEfd4p8r6DWD5JFCOKiWwuXxr088JRyy5VjEWCekOo+t4dio+mnbzJe6ntT9SlbMzIvIv8A+eO8kvOx/rHc0Ll8KVsqsxe7"
    "xT5X0Hi8FqRp6oWFy5cuZtYvHi6WnOsIsWotBaCfTfW8OxizNapUytZ1CCadOrHJNnpU4zioxyqd4zn6TQ0Ha0cbEcpGdMpTjMsi"
    "K9XinyvpNDwh0LDiLQTwmrxmrS5VgiJDZ7i+z4bjBOSUVbh4KUlH+RU41XN3kKMY0K0HBV4qNN04QWUymUykdC5cTRoWIK0s8iE3"
    "n8U+V9JjwhyW5pCZckOkpyVGBU4aDVSm6b5EIW0Hd/a8NLPCEnlc5xgs1/xS/lmVPeylnZJzlWzZlGpJx5ljCFSRClM8uZThaXin"
    "yvpywjiuS+LwuTkU2IucRBSjyRwUtIvW/wBrwzGEf4/zVa6ySo0lUhGpKlTqwyTZrSjwsfRR1rt/89foJ2PMkeYRalBe7xX5f05L"
    "BcquM1FJoU8ZDdyGFypL0bya5ULBfZ8MxpNuEV5Naf8ANVoyVJUqX/Q6+bzGUYedQhW8qk6XlUqn/prdGxYhK0IT9fivyvqd1yxJ"
    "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"
)
START_PHOTO = {"data": None}


def start_photo():
    """صورة الترحيب جوه الملف نفسه (مفيش استضافة خارجية)."""
    if START_PHOTO["data"] is None:
        try:
            START_PHOTO["data"] = base64.b64decode("".join(START_PHOTO_B64.split()))
        except Exception as exc:
            say("start photo:", exc)
            START_PHOTO["data"] = b""
    return START_PHOTO["data"]


def send_photo(chat_id, photo, caption, keyboard=None):
    """بنبعت الصورة مع الكابشن والكيبورد في رسالة واحدة."""
    boundary = "----tgbot%s" % int(time.time() * 1000)
    chunks = []

    def field(name, value):
        chunks.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                       % (boundary, name, value)).encode("utf-8"))

    field("chat_id", chat_id)
    field("caption", caption[:1024])
    field("parse_mode", "HTML")
    if keyboard:
        field("reply_markup", json.dumps(keyboard))
    head = ("--%s\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"start.jpg\"\r\n"
            "Content-Type: image/jpeg\r\n\r\n" % boundary).encode("utf-8")
    body = b"".join(chunks) + head + photo + ("\r\n--%s--\r\n" % boundary).encode("utf-8")
    request = urllib.request.Request(
        "%s/bot%s/sendPhoto" % (API_BASE, TELEGRAM_BOT_TOKEN), data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(request, timeout=TIMEOUT + 40) as response:
        return json.loads(response.read().decode("utf-8"))


LAST_QUESTION = {"text": ""}


def last_question_line():
    """آخر سؤال اتسأل، عشان رسالة المهلة تقول هو كان بيسأل عن إيه."""
    text = (LAST_QUESTION.get("text") or "").strip()
    if not text:
        return ""
    line = [part for part in text.splitlines() if part.strip()][-1]
    return line.strip()[:120]


def start_card():
    """كارت /start: عنوان، سطر واحد، لستة السكريبتات، وبعدها الأزرار."""
    return ("🤖 <b>بوت سكريبتاتي</b>\n"
            "بشغّل سكريبتات بايثون اللي تبعتهم، وبوريك النتيجة هنا.")


def result_card(name, code, secs, body):
    """كارت النتيجة: ✅/❌، الاسم، المدة، والمخرجات في بلوك مونوسبيس."""
    ok = code == 0
    head = "%s <b>%s</b> — %sث" % ("✅" if ok else "❌", html.escape(name), secs)
    if code == "timeout":
        head += "\n⏱ وقف بعد %d ثانية" % TIMEOUT
    elif code == "input_timeout":
        asked = last_question_line()
        head += "\n⏱ مفيش رد على السؤال" + (": %s" % html.escape(asked) if asked else "")
    elif code == "cancelled":
        head += "\n🛑 اتلغى"
    elif not ok:
        head += "\nكود %s" % html.escape(str(code))
    if body:
        return head + "\n<pre>" + html.escape(strip_ansi(body[:3200])) + "</pre>"
    return head + "\n<i>مفيش مخرجات</i>"


def result_keyboard(name):
    """زرارين تحت النتيجة: تشغيل تاني، ومسح السكريبت."""
    return {"inline_keyboard": [[
        {"text": "🔁 تاني", "callback_data": "run:" + name[:56]},
        {"text": "🗑 مسح", "callback_data": "del:" + name[:56]}]]}


MAX_BUTTONS = 30   # أقصى عدد أزرار في الكيبورد


CONTACT_URL = "https://t.me/ahmedsa_y"
CONTACT_BUTTON = {"text": "📞 تواصل مع الأدمن", "url": CONTACT_URL}
ADD_BUTTON = {"text": "\u2795 \u0625\u0636\u0627\u0641\u0629 \u0633\u0643\u0631\u0628\u062a", "callback_data": "add"}
PAGE_SIZE = 8   # عدد السكريبتات في كل صفحة
SCRIPT_EMOJIS = ["\U0001F4D8", "\U0001F4D7", "\U0001F4D9", "\U0001F4D5",
                 "\U0001F4D2", "\U0001F4D3", "\U0001F9E9", "\u2699\ufe0f",
                 "\U0001F3AF", "\U0001F680"]
LABEL_MAX = 14


SCRIPT_LABELS = {
    "kero": "كيرو",
    "Tofas": "توفاس",
    "etisalat": "خدمة العملاء",
    "my_etisalat": "إنشاء حساب",
    "del_accounts": "حذف حساب",
    "Twist_Music_Kemo_v4": "موسيقى تويست",
    "DOWNLOAD_GIFT_1_SOCIAL_UNITS": "سوشيال",
    "DOWNLOAD_GIFT_2_STREAMING_UNITS": "استريمنج",
}


def script_name(name):
    """الاسم اللي بيظهر في الشات. اسم الملف بيفضل زي ما هو."""
    return SCRIPT_LABELS.get(name, name)


def script_emoji(name):
    """ايموجي ثابت لكل سكريبت، ومش بيتكرر لو الإسمين طلعوا نفس الإيموجي."""
    fixed = {"kero": "\U0001F4D5", "Tofas": "\U0001F680", "gemini": "\U0001F9E0",
             "Twist_Music_Kemo_v4": "\U0001F3B5",
             "DOWNLOAD_GIFT_1_SOCIAL_UNITS": "\U0001F381", "DOWNLOAD_GIFT_2_STREAMING_UNITS": "\U0001F3AC"}
    if name in fixed:
        return fixed[name]
    return SCRIPT_EMOJIS[sum(ord(ch) for ch in name) % len(SCRIPT_EMOJIS)]


def script_label(name):
    """ايموجي ثابت لكل سكريبت + اسم مقصوص عشان الأزرار تبقى قد بعض."""
    emoji = script_emoji(name)
    shown = script_name(name)
    short = shown if len(shown) <= LABEL_MAX else shown[:LABEL_MAX - 1] + "\u2026"
    return "%s %s" % (emoji, short)


# ================== الأقسام ==================

# قسم -> (سكريبتات على طول) أو (مشغّلين وكل مشغّل ليه سكريبتاته)
MENU = [
    {"key": "platform", "label": "\U0001F9E9 المنصة",
     "items": [{"script": "kero"}, {"script": "Tofas"}]},
    {"key": "net", "label": "\U0001F310 النت المجاني",
     "items": [
         {"key": "etisalat", "label": "اتصالات",
          "scripts": ["etisalat", "my_etisalat", "del_accounts", "Twist_Music_Kemo_v4"]},
         {"key": "vodafone", "label": "فودافون", "scripts": []},
         {"key": "orange", "label": "اورنج", "scripts": []},
         {"key": "we", "label": "we", "scripts": []},
     ]},
]

BACK_BUTTON = {"text": "\u2b05 رجوع", "callback_data": "back:home"}
ALL_BUTTON = {"text": "\U0001F4DA كل السكريبتات", "callback_data": "all:0"}
NO_SCRIPTS_BUTTON = {"text": "مفيش سكريبتات هنا لسه", "callback_data": "noop"}

# أزرار زيادة بتظهر جوّه مشغّل معيّن. الزرار بيشغّل سكريبت البوت اللي اسمه
# مكتوب بعد run: (نفس طريق التشغيل العادي)، أو بيقول إن الخدمة مش مفعّلة هنا
# لو الكولباك بيبدأ بـ soon:.
INFO_BUTTONS = {
    "etisalat": [
        {"text": "إيمو سوشيال", "callback_data": "run:DOWNLOAD_GIFT_1_SOCIAL_UNITS"},
        {"text": "استريمنج", "callback_data": "run:DOWNLOAD_GIFT_2_STREAMING_UNITS"},
    ],
}
SOON_TEXT = "الخدمة مش مفعّلة هنا."


def find_section(key):
    for section in MENU:
        if section.get("key") == key:
            return section
    return None


def find_operator(key):
    for section in MENU:
        for item in section.get("items") or []:
            if item.get("key") == key and "scripts" in item:
                return item
    return None


def operator_scripts(item, available):
    """سكريبتات المشغّل اللي موجودة فعلاً في الداتاسيت."""
    names = []
    for name in item.get("scripts") or []:
        if name in available and name not in names:
            names.append(name)
    key = item.get("key") or ""
    for name in available:
        if key and (name == key or name.startswith(key + "_") or name.endswith("_" + key)):
            if name not in names:
                names.append(name)
    return names


def two_per_row(buttons):
    rows, row = [], []
    for button in buttons:
        row.append(button)
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return rows


def home_keyboard(admin=False):
    """قائمة الأقسام: الأقسام، كل السكريبتات، تواصل، إضافة، ورجوع للترحيب."""
    rows = [[{"text": section["label"], "callback_data": "sec:" + section["key"]}]
            for section in MENU]
    rows.append([ALL_BUTTON])
    rows.append([CONTACT_BUTTON])
    rows.append([ADD_BUTTON])
    if admin:
        rows.append([ADMIN_BUTTON])
    return {"inline_keyboard": rows}


def section_keyboard(section):
    """جوه قسم: سكريبتات أو مشغّلين، وزرار رجوع."""
    available = list_scripts()
    buttons = []
    for item in section.get("items") or []:
        if "scripts" in item:
            buttons.append({"text": item.get("label") or item["key"],
                            "callback_data": "op:" + item["key"]})
        elif item.get("script"):
            name = item["script"]
            if name in available:
                buttons.append({"text": script_label(name),
                                "callback_data": "run:" + name[:56]})
    rows = two_per_row(buttons)
    rows.append([BACK_BUTTON])
    return {"inline_keyboard": rows}


def operator_keyboard(item):
    """جوه مشغّل: سكريبتاته، أو سطر إن مفيش، وزرار رجوع."""
    names = operator_scripts(item, list_scripts())
    rows = two_per_row([{"text": script_label(n), "callback_data": "run:" + n[:56]}
                        for n in names])
    extra = INFO_BUTTONS.get(item.get("key") or "") or []
    if extra:
        rows.extend(two_per_row([dict(button) for button in extra]))
    if not rows:
        rows.append([NO_SCRIPTS_BUTTON])
    rows.append([BACK_BUTTON])
    return {"inline_keyboard": rows}


def scripts_keyboard(page=0, with_back=True, hide=None):
    """كيبورد: اتنين سكريبت في كل صف، تنقّل لو فيه صفحات، وزرار الإضافة تحت."""
    names = [name for name in list_scripts() if not hide or name not in hide]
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
    if with_back:
        rows.append([BACK_BUTTON])
    else:
        rows.append([CONTACT_BUTTON])
        rows.append([ADD_BUTTON])
    return {"inline_keyboard": rows}


def send_with_scripts(chat_id, text, markdown_html=False):
    """رسالة ومعاها القائمة الرئيسية (الأقسام)."""
    send(chat_id, text, keyboard=home_keyboard(True), markdown_html=markdown_html)


# ================== بوابة الاشتراك ==================
# صاحب البوت وأي حد في قائمة الصلاحيات بيدخلوا على طول.
# أي حد تاني: لازم يكون عضو في الجروب، ويجيب ٣ من صحابه يدخلوا من لينكه.

GATE_GROUP = (os.environ.get("GATE_GROUP") or "@Quero0000").strip()
GATE_GROUP_URL = "https://t.me/" + GATE_GROUP.lstrip("@")
GATE_TARGET = 3
GATE_STATE_PATH = "gate/state.json"
GATE_LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gate_state.json")
GATE_CACHE = 300        # ثانية قبل ما نسأل تيليجرام تاني على العضوية
GATE_ADMINS = {7210224752}
GATE = {"loaded": False, "users": {}, "allowed": [], "paid": [], "bot": "",
        "pending": {}}
AR_DIGITS = str.maketrans("0123456789", "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669")

JOIN_BUTTON = {"text": "\U0001F6AA انضم للجروب", "url": GATE_GROUP_URL}
CHECK_BUTTON = {"text": "\u2705 تحقق", "callback_data": "gate:check"}
REFRESH_BUTTON = {"text": "\U0001F504 تحديث", "callback_data": "gate:check"}
ADMIN_BUTTON = {"text": "\U0001F465 الصلاحيات", "callback_data": "adm:list"}


def ar_num(value):
    """أرقام عربية للعد: ١ من ٣."""
    return str(value).translate(AR_DIGITS)


def gate_whitelist():
    """صاحب البوت + أي رقم في GATE_WHITELIST (بينهم فاصلة)."""
    ids = set(GATE_ADMINS)
    if OWNER_ID:
        ids.add(int(OWNER_ID))
    for part in re.split(r"[,\s]+", os.environ.get("GATE_WHITELIST") or ""):
        part = part.strip()
        if part.lstrip("-").isdigit():
            ids.add(int(part))
    return ids


def gate_key(entry):
    """شكل موحّد للصلاحية: @username أو رقم."""
    text = (entry or "").strip()
    if text.startswith("@"):
        text = text[1:]
    if text.isdigit():
        return text
    if re.match(r"^[A-Za-z][A-Za-z0-9_]{3,31}$", text):
        return "@" + text
    return ""


def gate_admin(user):
    """الأدمن أو حد في قائمة الصلاحيات: بيدخل من غير أي شرط."""
    if isinstance(user, dict):
        user_id = user.get("id")
        username = (user.get("username") or "").strip().lower()
    else:
        user_id, username = user, ""
    try:
        uid = int(user_id or 0)
    except (TypeError, ValueError):
        uid = 0
    if uid and uid in gate_whitelist():
        return True
    if not uid and not username:
        return False
    gate_load()
    allowed = [str(item).lower() for item in GATE["allowed"]]
    if uid and str(uid) in allowed:
        return True
    return bool(username) and ("@" + username) in allowed


def gate_load():
    """بنقرا العدادات والصلاحيات مرة واحدة: من الهجينج فيس، ولو مش موجودة من الملف."""
    if GATE["loaded"]:
        return
    GATE["loaded"] = True
    data = None
    try:
        raw = hf_request(HF_FILES % (HF_REPO, HF_BRANCH, GATE_STATE_PATH))
        if raw:
            data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        say("gate load hf:", exc)
        data = None
    if not data:
        try:
            with open(GATE_LOCAL, encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            data = None
    users = (data or {}).get("users")
    if isinstance(users, dict):
        GATE["users"] = users
    allowed = (data or {}).get("allowed")
    if isinstance(allowed, list):
        GATE["allowed"] = [str(item) for item in allowed]
    paid = (data or {}).get("paid")
    if isinstance(paid, list):
        GATE["paid"] = [str(item) for item in paid]


def gate_save():
    """بنحفظ على الهجينج فيس (ونسخة محلية) عشان تعيش بعد أي ريستارت."""
    payload = json.dumps({"users": GATE["users"], "allowed": GATE["allowed"],
                          "paid": GATE["paid"]},
                         ensure_ascii=False).encode("utf-8")
    try:
        with open(GATE_LOCAL, "wb") as fh:
            fh.write(payload)
    except OSError:
        pass
    try:
        commit_files([{"key": "file",
                       "value": {"path": GATE_STATE_PATH, "encoding": "base64",
                                 "content": base64.b64encode(payload).decode("ascii")}}],
                     "gate: users")
    except Exception as exc:
        say("gate save:", exc)


def gate_record(user_id):
    """سجل المستخدم، وبيرجع (السجل، أول مرة نشوفه ولا لأ)."""
    key = str(user_id)
    rec = GATE["users"].get(key)
    if rec is None:
        rec = {"first": int(time.time()), "ref": 0, "member": False,
               "checked": 0, "credited": False, "invited": []}
        GATE["users"][key] = rec
        return rec, True
    return rec, False


def gate_ref(text):
    """لينك الدعوة بيوصل في /start ref_123."""
    parts = (text or "").split()
    if not parts or not parts[0].lower().startswith("/start"):
        return 0
    for part in parts[1:]:
        if part.lower().startswith("ref_"):
            num = part[4:].strip()
            if num.isdigit():
                return int(num)
    return 0


def gate_member(user_id, force=False):
    """True عضو، False مش عضو، None مش عارفين (تيليجرام مردّش)."""
    rec, _fresh = gate_record(user_id)
    now = int(time.time())
    checked = int(rec.get("checked") or 0)
    if not force and checked and now - checked < GATE_CACHE:
        return bool(rec.get("member"))
    try:
        info = api("getChatMember", chat_id=GATE_GROUP, user_id=int(user_id)) or {}
    except Exception as exc:
        say("getChatMember:", exc)
        return None
    status = info.get("status") or ""
    joined = status in ("creator", "administrator", "member") or (
        status == "restricted" and bool(info.get("is_member")))
    rec["member"] = bool(joined)
    rec["checked"] = now
    return bool(joined)


def gate_invites(user_id):
    rec = GATE["users"].get(str(user_id)) or {}
    return len(rec.get("invited") or [])


def gate_credit(user_id, rec):
    """لو المستخدم ده جه من لينك حد، بنحسبه لصاحبه مرة واحدة بس."""
    if rec.get("credited") or not rec.get("member"):
        return
    ref = int(rec.get("ref") or 0)
    if not ref or ref == int(user_id) or str(ref) not in GATE["users"]:
        rec["credited"] = True     # مش هيتحسب لحد، مش محتاجين نحاول تاني
        return
    inviter = GATE["users"][str(ref)]
    invited = inviter.get("invited") or []
    if int(user_id) not in invited:
        invited.append(int(user_id))
    inviter["invited"] = invited
    rec["credited"] = True
    gate_save()
    if len(invited) == GATE_TARGET:
        try:
            send(ref, "✅ <b>البوت اتفتح لك</b>\n"
                      "%s من صحابك دخلوا من لينكك. اختار القسم اللي تحبه."
                 % ar_num(GATE_TARGET),
                 keyboard=home_keyboard(), markdown_html=True)
        except Exception as exc:
            say("gate unlock msg:", exc)


def gate_username():
    """اسم البوت، عشان نبني لينك الدعوة."""
    if GATE["bot"]:
        return GATE["bot"]
    try:
        me = api("getMe") or {}
        GATE["bot"] = (me.get("username") or "").strip()
    except Exception as exc:
        say("getMe:", exc)
    if not GATE["bot"]:
        GATE["bot"] = (os.environ.get("BOT_USERNAME") or "").strip()
    return GATE["bot"]


def gate_link(user_id):
    bot = gate_username()
    if not bot:
        return ""
    return "https://t.me/%s?start=ref_%s" % (bot, int(user_id))


def gate_share_url(user_id):
    """لينك بيفتح شيت المشاركة بتاع تيليجرام."""
    link = gate_link(user_id)
    if not link:
        return ""
    text = "ادخل البوت من اللينك ده وجربه"
    return ("https://t.me/share/url?url=%s&text=%s"
            % (urllib.parse.quote(link, safe=""), urllib.parse.quote(text, safe="")))


def gate_group_card():
    return ("\U0001F512 <b>البوت لأعضاء جروب كيرو</b>\n"
            "ادخل الجروب الأول، وبعدها اضغط «تحقق».")


def gate_group_keyboard():
    return {"inline_keyboard": [[JOIN_BUTTON], [CHECK_BUTTON]]}


def gate_share_card(user_id):
    return ("\U0001F381 <b>خطوة كمان وتفتح البوت</b>\n"
            "التقدّم: %s من %s\n"
            "ابعت لينكك لصحابك، وكل واحد يدخل من اللينك وينضم للجروب بيتحسب لك."
            % (ar_num(gate_invites(user_id)), ar_num(GATE_TARGET)))


def gate_share_keyboard(user_id):
    rows = []
    share = gate_share_url(user_id)
    if share:
        rows.append([{"text": "\U0001F4E4 شارك اللينك", "url": share}])
    rows.append([REFRESH_BUTTON])
    return {"inline_keyboard": rows}


def gate_open(user):
    """البوت فتح للمستخدم ده ولا لأ."""
    if gate_admin(user):
        return True
    user_id = user.get("id") if isinstance(user, dict) else user
    gate_load()
    rec = GATE["users"].get(str(user_id)) or {}
    return bool(rec.get("member")) and gate_invites(user_id) >= GATE_TARGET


def gate_welcome(chat_id, user):
    """أول ما البوت يفتح: نفس كارت الترحيب والأقسام زي الأول."""
    photo = start_photo()
    if photo:
        try:
            send_photo(chat_id, photo, start_card(), home_keyboard(gate_admin(user)))
            return
        except Exception as exc:
            say("sendPhoto:", exc)
    send(chat_id, start_card(), keyboard=home_keyboard(gate_admin(user)),
         markdown_html=True)


def gate_screen(chat_id, user_id):
    """شاشة البوابة المناسبة: الجروب، أو عدّاد الدعوات."""
    if gate_member(user_id):
        send(chat_id, gate_share_card(user_id),
             keyboard=gate_share_keyboard(user_id), markdown_html=True)
    else:
        send(chat_id, gate_group_card(),
             keyboard=gate_group_keyboard(), markdown_html=True)


def gate_block(chat_id, user, text):
    """بيرجع True لو البوابة مسكت الرسالة (يعني منكملش على البوت)."""
    user_id = (user or {}).get("id")
    if not user_id or gate_admin(user):
        return False
    start = (text or "").strip().lower().startswith("/start")
    gate_load()
    rec, fresh = gate_record(user_id)
    ref = gate_ref(text)
    if fresh and ref:
        rec["ref"] = ref
    joined = gate_member(user_id, force=start)
    if joined:
        gate_credit(user_id, rec)
    if joined and gate_invites(user_id) >= GATE_TARGET:
        return False
    gate_screen(chat_id, user_id)
    return True


def gate_check(chat_id, user):
    """زرار «تحقق»: بنسأل تيليجرام تاني ونوريه اللي بعده."""
    user_id = (user or {}).get("id")
    if not user_id:
        return
    if gate_admin(user):
        return gate_welcome(chat_id, user)
    gate_load()
    rec, _fresh = gate_record(user_id)
    joined = gate_member(user_id, force=True)
    if joined:
        gate_credit(user_id, rec)
    if not joined:
        return send(chat_id, "لسه مش شايفك في الجروب.\n"
                             "ادخل من الزرار الأول وبعدها اضغط «تحقق».",
                    keyboard=gate_group_keyboard())
    if gate_invites(user_id) >= GATE_TARGET:
        return gate_welcome(chat_id, user)
    send(chat_id, gate_share_card(user_id), keyboard=gate_share_keyboard(user_id),
         markdown_html=True)


# ================== المستخدمين (للأدمن بس) ==================
# بنسجّل بس مين دخل: الرقم والاسم واليوزر وأول وآخر مرة.
# مفيش أي نص رسالة ولا محتوى بيتسجّل، ومفيش حاجة بتتبعت للمالك.

USERS_PER_PAGE = 10


def users_rows():
    """كل المستخدمين، الأحدث دخولًا الأول."""
    gate_load()
    rows = []
    for key, rec in (GATE["users"] or {}).items():
        if not isinstance(rec, dict):
            continue
        try:
            uid = int(key)
        except (TypeError, ValueError):
            continue
        rows.append((int(rec.get("first") or 0), uid, rec))
    rows.sort(key=lambda row: (-row[0], row[1]))
    return rows


def users_day(ts):
    """تاريخ أول دخول بتوقيت مصر."""
    value = int(ts or 0)
    if not value:
        return "-"
    try:
        return datetime.datetime.fromtimestamp(value, CAIRO_TZ).strftime("%Y-%m-%d")
    except Exception:
        return datetime.datetime.utcfromtimestamp(value).strftime("%Y-%m-%d")


def users_card(page):
    rows = users_rows()
    total = len(rows)
    pages = max(1, (total + USERS_PER_PAGE - 1) // USERS_PER_PAGE)
    page = max(0, min(int(page or 0), pages - 1))
    chunk = rows[page * USERS_PER_PAGE:(page + 1) * USERS_PER_PAGE]
    lines = ["\U0001F465 <b>المستخدمين</b>",
             "اللي دخلوا البوت: %s" % ar_num(total)]
    if not chunk:
        lines.append("لسه مفيش حد دخل.")
    for first, uid, rec in chunk:
        name = (rec.get("name") or "").strip() or "بدون اسم"
        handle = (rec.get("uname") or "").strip()
        parts = [html.escape(name)]
        if handle:
            parts.append("@" + html.escape(handle))
        parts.append("<code>%s</code>" % uid)
        parts.append(users_day(first))
        lines.append("\u2022 " + " \u2014 ".join(parts))
    if pages > 1:
        lines.append("صفحة %s من %s" % (ar_num(page + 1), ar_num(pages)))
    return "\n".join(lines), page, pages


def users_keyboard(page, pages):
    nav = []
    if page > 0:
        nav.append({"text": "\u25c0 السابق", "callback_data": "usr:%d" % (page - 1)})
    if page + 1 < pages:
        nav.append({"text": "التالي \u25b6", "callback_data": "usr:%d" % (page + 1)})
    rows = []
    if nav:
        rows.append(nav)
    rows.append([{"text": "\u2b05 رجوع", "callback_data": "adm:list"}])
    return {"inline_keyboard": rows}


def users_show(chat_id, page=0):
    text, page, pages = users_card(page)
    send(chat_id, text, keyboard=users_keyboard(page, pages), markdown_html=True)


# ================== الصلاحيات (للأدمن بس) ==================

def gate_allowed_lines():
    lines = ["\u2022 %s \u2014 صاحب البوت" % OWNER_ID] if OWNER_ID else []
    for entry in GATE["allowed"]:
        lines.append("\u2022 %s" % entry)
    if len(lines) <= 1:
        lines.append("مفيش حد مضاف غيرك.")
    return "\n".join(lines)


def gate_admin_card():
    text = ("\U0001F465 <b>الصلاحيات</b>\nالناس اللي البوت فاتح لهم من غير شروط:\n"
            + gate_allowed_lines())
    if GATE["paid"]:
        text += "\n\n\U0001F4B3 دفعوا قسم المنصة: " + "، ".join(GATE["paid"])
    return text


def gate_admin_keyboard():
    rows = [[{"text": "\U0001F465 المستخدمين", "callback_data": "usr:0"}],
            [{"text": "\u2705 إضافة حد", "callback_data": "adm:add"}],
            [{"text": "\u274c شيل حد", "callback_data": "adm:del"}],
            [{"text": "\U0001F4B3 تأكيد دفع", "callback_data": "adm:pay"}],
            [BACK_BUTTON]]
    return {"inline_keyboard": rows}


def gate_del_keyboard():
    rows = [[{"text": "\u274c " + entry, "callback_data": "adm:rm:" + entry}]
            for entry in GATE["allowed"]]
    if not rows:
        rows.append([{"text": "مفيش حد مضاف", "callback_data": "noop"}])
    rows.append([{"text": "\u2b05 رجوع", "callback_data": "adm:list"}])
    return {"inline_keyboard": rows}


def gate_admin_show(chat_id):
    send(chat_id, gate_admin_card(), keyboard=gate_admin_keyboard(),
         markdown_html=True)


def gate_admin_prompt_add(chat_id):
    GATE["pending"][str(chat_id)] = "add"
    send(chat_id, "ابعت رقم تيليجرام أو @اليوزر، وأنا أضيفه على طول.\n"
                  "/cancel للإلغاء")


def gate_admin_add(chat_id, text):
    """إضافة حد للصلاحيات برقم أو @يوزر."""
    GATE["pending"].pop(str(chat_id), None)
    key = gate_key(text)
    if not key:
        return send(chat_id, "مش عارف ده. ابعت رقم زي 123456789 أو @username.")
    if key not in GATE["allowed"]:
        GATE["allowed"].append(key)
        gate_save()
    send(chat_id, "✅ اتضاف: %s\nهيدخل البوت من غير جروب ولا دعوات." % key)
    gate_admin_show(chat_id)


def gate_admin_del(chat_id, entry):
    key = gate_key(entry)
    if key in GATE["allowed"]:
        GATE["allowed"] = [item for item in GATE["allowed"] if item != key]
        gate_save()
        send(chat_id, "\U0001F5D1 اتشال: %s" % key)
    else:
        send(chat_id, "مش موجود في القائمة.")
    gate_admin_show(chat_id)


def gate_admin_route(chat_id, action):
    """زرار من شاشة الصلاحيات."""
    action = (action or "").strip()
    if action == "add":
        return gate_admin_prompt_add(chat_id)
    if action == "del":
        return send(chat_id, "اختار اللي عايز تشيله:",
                    keyboard=gate_del_keyboard())
    if action == "pay":
        return pay_admin_prompt(chat_id)
    if action.startswith("rm:"):
        return gate_admin_del(chat_id, action[3:])
    gate_admin_show(chat_id)


def gate_admin_pending(chat_id):
    return bool(GATE["pending"].get(str(chat_id)))


def gate_admin_cancel(chat_id):
    if GATE["pending"].pop(str(chat_id), None):
        send(chat_id, "اتلغى.")
        return True
    return False

# ================== قسم المنصة: أول استخدام مجاني وبعدها ٥٠ جنيه ==================
PAY_AMOUNT = "٥٠ جنيه"
PAY_SECTION = "platform"
PAY_TRIAL_MINUTES = 30   # أول استخدام مجاني: الجلسة الأولى بتفضل مفتوحة المدة دي


def pay_scripts():
    """كل السكريبتات اللي جوه قسم المنصة."""
    section = find_section(PAY_SECTION) or {}
    names = []
    for item in section.get("items") or []:
        if item.get("script"):
            names.append(item["script"])
        for name in item.get("scripts") or []:
            names.append(name)
    return set(names)


def pay_paid_entry(user):
    """هل المستخدم نفسه في قايمة المدفوعين؟"""
    if isinstance(user, dict):
        user_id = user.get("id")
        username = (user.get("username") or "").strip().lower()
    else:
        user_id, username = user, ""
    entries = [str(item).lower() for item in GATE.get("paid") or []]
    if user_id and str(user_id) in entries:
        return True
    return bool(username) and ("@" + username) in entries


def pay_state(user):
    """paid / free / locked."""
    gate_load()
    if gate_admin(user):
        return "paid"
    if pay_paid_entry(user):
        return "paid"
    user_id = user.get("id") if isinstance(user, dict) else user
    rec = GATE["users"].get(str(user_id)) or {}
    if int(rec.get("uses") or 0) == 0:
        return "free"
    last = int(rec.get("last_use") or 0)
    if last and time.time() - last < PAY_TRIAL_MINUTES * 60:
        return "free"      # لسه في نفس الجلسة المجانية
    return "locked"


def pay_count(user):
    """بنحسب أول استخدام للقسم (مرة واحدة) وبنجدد وقت الجلسة."""
    user_id = user.get("id") if isinstance(user, dict) else user
    if not user_id:
        return
    rec, _fresh = gate_record(user_id)
    rec["uses"] = int(rec.get("uses") or 0) + 1
    rec["last_use"] = int(time.time())
    gate_save()


def pay_guard(chat_id, user):
    """بيرجع True لو لازم يشوف شاشة الدفع بدل القسم."""
    state = pay_state(user)
    if state == "paid":
        return False
    if state == "locked":
        pay_screen(chat_id)
        return True
    pay_count(user)
    return False


def pay_hidden(user):
    """السكريبتات اللي تتخفي عن اللي خلص استخدامه المجاني."""
    return pay_scripts() if pay_state(user) == "locked" else set()


def pay_card():
    return ("\U0001F4B3 <b>قسم المنصة</b>\n"
            "الاستخدام الأول كان مجاني.\n"
            "القسم ده بيفتح مرة واحدة بـ %s.\n"
            "كلّم الأدمن وهو يظبط معاك الدفع ويفتحه لك."
            % PAY_AMOUNT)


def pay_dm_url():
    """لينك بيفتح شات الأدمن برسالة جاهزة."""
    text = "السلام عليكم، عايز أشترك في قسم المنصة بـ %s." % PAY_AMOUNT
    return "%s?text=%s" % (CONTACT_URL, urllib.parse.quote(text, safe=""))


def pay_keyboard():
    return {"inline_keyboard": [
        [{"text": "\U0001F4AC كلّم الأدمن", "url": pay_dm_url()}],
        [BACK_BUTTON]]}


def pay_screen(chat_id):
    send(chat_id, pay_card(), keyboard=pay_keyboard(), markdown_html=True)


def pay_mark(entry, paid=True):
    """بنعلّم حد إنه دفع (أو بنشيل العلامة)."""
    key = gate_key(str(entry))
    if not key:
        return ""
    paid_list = GATE.setdefault("paid", [])
    low = [str(item).lower() for item in paid_list]
    if paid and key.lower() not in low:
        paid_list.append(key)
        gate_save()
    if not paid and key.lower() in low:
        GATE["paid"] = [item for item in paid_list if str(item).lower() != key.lower()]
        gate_save()
    return key


def pay_admin_prompt(chat_id):
    GATE["pending"][str(chat_id)] = "payok"
    send(chat_id, "ابعت رقم أو @اليوزر اللي دفع، وأنا أفتح له قسم المنصة.")


def pay_admin_mark(chat_id, text):
    GATE["pending"].pop(str(chat_id), None)
    key = pay_mark(text)
    if not key:
        return send(chat_id, "مش عارف ده. ابعت رقم أو @username.")
    send(chat_id, "\u2705 قسم المنصة اتفتح لـ %s" % key)
    if key.isdigit():
        try:
            section = find_section(PAY_SECTION)
            send(int(key), "\u2705 <b>تم الدفع</b>\nقسم المنصة اتفتح لك.",
                 keyboard=section_keyboard(section) if section else home_keyboard(),
                 markdown_html=True)
        except Exception as exc:
            say("pay notify:", exc)
    gate_admin_show(chat_id)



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

LIVE_INTERVAL = 2.0    # أقل مدة بين تحديثين لرسالة التقدم (ثانية)
LIVE_LINES = 3         # آخر كام سطر جزئي يظهر في رسالة التقدم
LIVE_CHARS = 2800      # أقصى عدد حروف في رسالة التقدم
LIVE_BATCH_CHARS = 3000
LIVE_IDLE_SECONDS = 2.0
LIVE_BATCH = 10        # لو الكلام كتير، بنجمع كذا سطر في رسالة
LIVE_LOCK = threading.Lock()
LIVE = {"active": False, "call": None, "chat_id": None, "msg_id": None,
        "last": "", "at": 0.0, "partial": [], "redraw": "",
        "queue": [], "thread": None}


ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"                 # SGR وأوامر الشاشة
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"   # OSC
    r"|\x1b[@-Z\\-_]"                          # أوامر بحرف واحد
)


def strip_ansi(text):
    """بنشيل أكواد الألوان والتحكم، ونسيب الرسم نفسه."""
    if not text:
        return text
    return ANSI_RE.sub("", text)


def live_push(text):
    """بنجمع السطور الكاملة بدل ما نبعت كل سطر في رسالة منفصلة."""
    if not text:
        return
    text = strip_ansi(text)
    with LIVE_LOCK:
        LIVE["last_output_at"] = time.time()
        for char in text:
            if char == "\n":
                line = "".join(LIVE["partial"]).rstrip()
                LIVE["partial"] = []
                LIVE["redraw"] = ""
                LIVE["queue"].append(line + "\n")
            elif char == "\r":
                line = "".join(LIVE["partial"]).rstrip()
                LIVE["partial"] = []
                if line.strip():
                    LIVE["redraw"] = line
            else:
                LIVE["partial"].append(char)

def live_progress_text():
    """نص رسالة التقدم: السطر اللي بيتكتب دلوقتي أو شريط التقدم."""
    with LIVE_LOCK:
        tail = "".join(LIVE["partial"]).rstrip()
        redraw = LIVE["redraw"]
    lines = [line for line in (redraw, tail) if line.strip()][-LIVE_LINES:]
    body = "\n".join(lines)
    if len(body) > LIVE_CHARS:
        body = "…" + body[-LIVE_CHARS:]
    return "⏳ شغّال…\n\n" + body if body else "⏳ شغّال…"


def live_send_chunk(text):
    """بنبعت كتل قريبة من 3000 حرف مع الحفاظ على حدود السطور."""
    if not text or not text.strip():
        return
    parts = []
    current = ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > LIVE_BATCH_CHARS and current:
            parts.append(current)
            current = ""
        while len(line) > 3800:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:3800])
            line = line[3800:]
        current += line
        if len(current) >= LIVE_BATCH_CHARS:
            parts.append(current)
            current = ""
    if current:
        parts.append(current)
    for part in parts:
        try:
            LIVE["call"]("sendMessage", {"chat_id": LIVE["chat_id"],
                                         "text": part[:3800],
                                         "disable_web_page_preview": True})
        except Exception:
            pass

def live_tick(force=False):
    """نبعت الكتل عند بلوغ 3000 حرف أو بعد ثانيتين من الهدوء."""
    if not LIVE["active"]:
        return
    now = time.time()
    with LIVE_LOCK:
        pending = LIVE["queue"]
        queued_chars = sum(map(len, pending))
        idle = bool(LIVE.get("last_output_at") and
                    now - LIVE["last_output_at"] >= LIVE_IDLE_SECONDS)
        batch = ""
        if pending and (queued_chars >= LIVE_BATCH_CHARS or idle or force):
            batch = "".join(pending)
            pending.clear()
        if (idle or force) and LIVE["partial"]:
            batch += "".join(LIVE["partial"])
            LIVE["partial"] = []
    if batch:
        live_send_chunk(batch)
        return
    body = live_progress_text()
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
    """رسالة تقدم واحدة بتتعدّل، وكل سطر جديد بيتبعت لوحده."""
    LIVE.update({"active": True, "call": call, "chat_id": chat_id,
                 "msg_id": None, "last": "", "at": 0.0, "partial": [],
                 "redraw": "", "queue": [], "last_output_at": 0.0})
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
    """بنبعت الكتلة الأخيرة، ونمسح رسالة التقدم، وبعدها تيجي بطاقة النتيجة."""
    LIVE["active"] = False
    thread = LIVE["thread"]
    if thread is not None:
        thread.join(timeout=1.5)
    with LIVE_LOCK:
        leftover = "".join(LIVE["queue"])
        partial = "".join(LIVE["partial"]).rstrip()
        LIVE["queue"] = []
        LIVE["partial"] = []
    if partial:
        leftover += partial
    if leftover:
        live_send_chunk(leftover)
    chat_id, msg_id, call = LIVE["chat_id"], LIVE["msg_id"], LIVE["call"]
    LIVE.update({"msg_id": None, "thread": None, "call": None, "chat_id": None})
    if msg_id and call:
        try:
            call("deleteMessage", {"chat_id": chat_id, "message_id": msg_id})
        except Exception:
            pass

def clean_output(text):
    """\r معناها السطر اتكتب من الأول، فبناخد آخر نسخة منه في النتيجة النهائية."""
    out = []
    for line in strip_ansi(text or "").replace("\r\n", "\n").split("\n"):
        if "\r" in line:
            parts = [piece for piece in line.split("\r") if piece.strip()]
            line = parts[-1] if parts else ""
        out.append(line)
    return "\n".join(out)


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


# Pip installs are deliberately allow-listed: imports from user scripts are
# never passed as arbitrary distribution names to pip.
_SAFE_DISTRIBUTIONS = {
    "requests": "requests", "bs4": "beautifulsoup4", "PIL": "Pillow",
    "yaml": "PyYAML", "Crypto": "pycryptodome", "dateutil": "python-dateutil",
    "websocket": "websocket-client", "rich": "rich", "numpy": "numpy",
    "pandas": "pandas", "lxml": "lxml", "selenium": "selenium",
    "playwright": "playwright", "dotenv": "python-dotenv",
    "fake_useragent": "fake-useragent", "colorama": "colorama",
}


def ensure_script_dependencies(source):
    """Install only known missing imports, and never block script execution on checks."""
    try:
        tree = ast.parse(source)
    except Exception:
        return
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module.split(".", 1)[0])
    missing = []
    stdlib = getattr(sys, "stdlib_module_names", set())
    for module in sorted(modules):
        if module in stdlib or module in sys.modules:
            continue
        package = _SAFE_DISTRIBUTIONS.get(module)
        if not package:
            continue
        try:
            found = importlib.util.find_spec(module)
        except Exception:
            # Some on-device stand-ins are loaded in sys.modules without __spec__.
            if module in sys.modules:
                continue
            found = None
        if found is None:
            missing.append(package)
    packages = list(dict.fromkeys(missing))
    if not packages:
        return
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--user",
             "--disable-pip-version-check"] + packages,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=120, check=False)
        if result.returncode != 0:
            say("تعذر تثبيت بعض مكتبات السكريبت، هحاول أشغله عادي.")
    except Exception:
        try:
            say("فحص مكتبات السكريبت فشل، هحاول أشغله عادي.")
        except Exception:
            pass


def run_code(name, source, chat_id=None):
    """يشغّل السكريبت في عملية منفصلة: مخرجاته مقصوصة، وinput بيترد من الشات."""
    ensure_script_dependencies(source)
    import shutil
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
                LAST_QUESTION["text"] = prompt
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


def cmd_list(chat_id, hide=None):
    names = [name for name in list_scripts() if not hide or name not in hide]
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
    """لمسة على زرار: تنقّل بين الأقسام، تشغيل سكريبت، وإدارة للأدمن بس."""
    user = cb.get("from") or {}
    user_id = user.get("id")
    cb_id = cb.get("id")
    if cb_id:
        try:
            api("answerCallbackQuery", callback_query_id=cb_id)
        except Exception as exc:
            say("answerCallbackQuery:", exc)
    data = (cb.get("data") or "").strip()
    message = cb.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id") or OWNER_ID or user_id
    message_id = message.get("message_id")
    admin = is_admin(user_id)
    remember_user(user)
    if data == "gate:check":
        return gate_check(chat_id, user)
    if data.startswith("adm:"):
        if not gate_admin(user):
            return send(chat_id, "الصلاحيات للأدمن بس.")
        return gate_admin_route(chat_id, data[4:])
    if data.startswith("usr:"):
        if not is_admin(user_id):
            return send(chat_id, "المستخدمين للأدمن بس.")
        try:
            page = int(data[4:])
        except ValueError:
            page = 0
        return users_show(chat_id, page)
    if not gate_open(user):
        return gate_screen(chat_id, user_id)

    def show(keyboard):
        if message_id:
            try:
                return api("editMessageReplyMarkup", chat_id=chat_id,
                           message_id=message_id, reply_markup=keyboard)
            except Exception as exc:
                say("editMessageReplyMarkup:", exc)
        return send(chat_id, "اختار من القائمة:", keyboard=keyboard)

    if data == "noop":
        return
    if data.startswith("soon:"):
        return send(chat_id, SOON_TEXT)
    if data.startswith("sec:"):
        section = find_section(data[4:])
        if section is None:
            return
        if section.get("key") == PAY_SECTION and pay_guard(chat_id, user):
            return
        return show(section_keyboard(section))
    if data.startswith("op:"):
        item = find_operator(data[3:])
        if item is None:
            return
        return show(operator_keyboard(item))
    if data.startswith("back:"):
        return show(home_keyboard(admin))
    if data.startswith("all:"):
        try:
            page = int(data[4:])
        except ValueError:
            page = 0
        return show(scripts_keyboard(page, hide=pay_hidden(user)))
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
        return show(scripts_keyboard(page, hide=pay_hidden(user)))
    if data.startswith("del:"):
        if not admin:
            return send(chat_id, "المسح للأدمن بس.")
        name = clean_name(data[4:])
        if not name:
            return send(chat_id, "اسم السكريبت مش صح.")
        if delete_script(name):
            return send_with_scripts(chat_id, "🗑 اتشال: <b>%s</b>" % html.escape(name),
                                     markdown_html=True)
        return send(chat_id, "مفيش سكريبت اسمه %s." % html.escape(name))
    if data == "contact":
        return send(chat_id,
                    "📞 <b>تواصل مع الأدمن</b>\n"
                    "كلّمه على طول من الزرار ده.",
                    keyboard={"inline_keyboard": [[CONTACT_BUTTON]]},
                    markdown_html=True)
    if data == "add":
        if not admin:
            return send(chat_id, "الإضافة للأدمن بس.")
        return send(chat_id,
                    "ابعت ملف .py هنا، وحط الاسم في الكابشن.\n"
                    "مثال: الكابشن يكون Tofas، وبعدها هيتحفظ ويزوّد زرار باسمه.")
    if not data.startswith("run:"):
        return
    name = clean_name(data[4:])
    if not name:
        return send(chat_id, "اسم السكريبت مش صح.")
    if name in pay_scripts() and pay_guard(chat_id, user):
        return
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

    # مفيش أدمن متظبط: بنسجّل رقم اللي كلّمنا في اللوج عشان نعرفه
    if not OWNER_ID:
        say("OWNER_CANDIDATE", user_id, (user.get("username") or "-"))

    # كل الناس تقدر تفتح البوت وتشغّل أي سكريبت؛ الأدمن بس يضيف ويمسح ويظبط
    admin = is_admin(user_id)
    text = (msg.get("text") or "").strip()
    remember_user(user)
    if not admin:
        # بوابة الاشتراك: الجروب + ٣ دعوات، وبعدها البوت يفتح
        if gate_block(chat_id, user, text):
            return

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

    # الأدمن بيضيف حد للصلاحيات أو بيأكد دفع: الرسالة الجاية هي الرقم أو اليوزر
    if admin and gate_admin_pending(chat_id):
        if text.lower() in ("/cancel", "/stop"):
            gate_admin_cancel(chat_id)
            return
        if text:
            if GATE["pending"].get(str(chat_id)) == "payok":
                return pay_admin_mark(chat_id, text)
            return gate_admin_add(chat_id, text)


    doc = msg.get("document")
    if doc:
        if not admin:
            return send(chat_id, "الإضافة والمسح للأدمن بس. تقدر تشغّل أي سكريبت من القائمة.")
        return cmd_document(chat_id, doc, msg.get("caption") or "")

    if not text.startswith("/"):
        return send(chat_id, "ابعت ملف .py أو /save اسم والكود تحته. /help")

    cmd, _, rest = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    rest = rest.strip()

    if cmd == "/start":
        photo = start_photo()
        if photo:
            try:
                send_photo(chat_id, photo, start_card(), home_keyboard(admin))
                return
            except Exception as exc:
                say("sendPhoto:", exc)
        send(chat_id, start_card(), keyboard=home_keyboard(admin), markdown_html=True)
    elif cmd == "/help":
        cmd_help(chat_id)
    elif cmd == "/list":
        cmd_list(chat_id, pay_hidden(user))
    elif cmd == "/save":
        if not admin:
            return send(chat_id, "الحفظ للأدمن بس.")
        cmd_save(chat_id, rest)
    elif cmd == "/run":
        if clean_name(rest) in pay_scripts() and pay_guard(chat_id, user):
            return
        cmd_run(chat_id, rest)
    elif cmd == "/del":
        if not admin:
            return send(chat_id, "المسح للأدمن بس.")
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
            path = self.path.split("?")[0]
            if path in ("/kero_bot.py", "/phone_bot.py"):
                return self._send_file(os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), "kero_bot.py"))
            if path == "/version":
                return self._ok(VERSION.encode("utf-8"))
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

    set_commands()

    # سكريبتات البوت بتتحفظ في الداتاسيت في الخلفية، عشان الويبهوك مايتأخرش
    threading.Thread(target=seed_builtin_scripts, daemon=True).start()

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
