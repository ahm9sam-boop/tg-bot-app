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

# قسم الحساب والدعوات (account_panel) — لو pyTelegramBotAPI مش متثبتة
# البوت بيكمّل عادي من غير القسم ده، مايقفش خالص.
try:
    import acc_bridge
except Exception as _acc_error:      # noqa: BLE001
    acc_bridge = None
    _ACC_ERROR = _acc_error
else:
    _ACC_ERROR = None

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
VERSION = "clean-ui-4"

TIMEOUT = 60          # أقصى مدة لتشغيل السكريبت (ثانية)
# سكريبتات محتاجة وقت أطول (بتشتغل خطوة خطوة وبتبعت تقدمها)
SCRIPT_TIMEOUTS = {"spx_solve": 240}
# سكريبتات ليها كارت إثبات في قناة الإثباتات لما تخلص
PROOF_SCRIPTS = {"spx_solve": "SPX — الثقافة المالية"}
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
    # ===== سكريبتات «🧩 المنصة» من بوت الموبايل (platform_bot_v2) =====
    # كيرو (الحل الكامل): بيدخل بحساب الطالب ويحل دروس المنصة كلها.
    "qureo_full_solve": r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""حل مواد منصة كيرو كاملة (JavaScript / Python) — ملف واحد يشتغل في بوتك.

الكود متاخد من كلاس QureoClient في مستودع marwan646-glitch/qureo-telegram-bot
(ملف main.py، فرع main): اختيار المادة، الأقسام، الفصول، المحاضرات، الأسئلة
اللي جوه المحاضرات، الاختبارات، ومسار المراجعة. نفس الطلبات والترتيب.

الفرق عن سكربت الحل اللي عندك في بوتك: ده بيمشي على كل المواد اللي على الحساب
لوحده، وبيطبع سطر تقدم لكل مادة ولكل فصل ولكل محاضرة، وفي الآخر خلاصة.

محتاج: Student ID وباسورد منصة كيرو.
لازم نت مصري والـ VPN مقفول، لأن كيرو بترفض الاتصال من برة مصر.
"""

import json
import sys
import time

try:
    import requests
except Exception:
    print("محتاج مكتبة requests. شغّل الأمر: pip install requests")
    sys.exit(0)

TIMEOUT = 25
BASE = "https://me-tp.qureo.education/api/study"
LOGIN = "https://me-portal.qureo.education/oauth2/password-login"
USERINFO = "https://me-portal.qureo.education/oauth2/userinfo"
TP_HOME = "https://me-tp.qureo.education/"

BLOCKED_TEXT = ("كيرو رافضة الاتصال من الشبكة دي. لازم نت مصري والـ VPN مقفول.")
NETWORK_TEXT = "مش قادر أوصل لمنصة كيرو. اتأكد إن النت شغال وإن الـ VPN مقفول."


class Fail(Exception):
    """خطأ بنطبع للمستخدم بالعربي بدل ما السكربت يقع."""


def ask(text):
    try:
        return input(text + " ").strip()
    except EOFError:
        raise Fail("مفيش إدخال.")


def safe_json(response):
    try:
        return response.json()
    except Exception:
        return None


def short(value, limit=44):
    text = str(value or "").replace("\n", " ").strip()
    return text[:limit] or "بدون اسم"


# ════════════════════════════════════════════════════════════════
#  منطق منصة كيرو (زي ما هو في المصدر)
# ════════════════════════════════════════════════════════════════
class QureoClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36"),
            "Content-Type": "application/json",
            "origin": "https://me-portal.qureo.education",
            "referer": "https://me-portal.qureo.education/login",
            "accept-language": "en-US,en;q=0.9,ar;q=0.8",
        })
        self.userinfo = {}
        self.courses = []

    def _get(self, url, allow_redirects=True):
        try:
            return self.session.get(url, timeout=TIMEOUT, allow_redirects=allow_redirects)
        except requests.exceptions.RequestException:
            raise Fail(NETWORK_TEXT)

    def _put(self, url, body=None):
        try:
            return self.session.put(url, json=(body if body is not None else {}),
                                    timeout=TIMEOUT)
        except requests.exceptions.RequestException:
            raise Fail(NETWORK_TEXT)

    def login(self, student_id, password):
        try:
            r = self.session.post(LOGIN,
                                  data=json.dumps({"student_id": student_id,
                                                   "password": password}),
                                  allow_redirects=False, timeout=TIMEOUT)
        except requests.exceptions.RequestException:
            raise Fail(NETWORK_TEXT)
        if r.status_code not in (200, 302):
            if r.status_code in (401, 403):
                raise Fail("الـ Student ID أو الباسورد غلط، أو كيرو رافضة الشبكة دي.")
            raise Fail("فشل تسجيل الدخول لكيرو (HTTP %s)." % r.status_code)

        u = self._get(USERINFO)
        if safe_json(u) is None:
            raise Fail(BLOCKED_TEXT)
        self.userinfo = safe_json(u) or {}
        if not self.userinfo.get("id"):
            raise Fail("بيانات الطالب غلط أو الحساب مش موجود.")
        raw = self.userinfo.get("available_courses") or []
        real = [c for c in raw if isinstance(c, dict)
                and "trial" not in str(c.get("course_code") or "").lower()
                and "trial" not in str(c.get("content_id") or "").lower()]
        self.courses = real or [c for c in raw if isinstance(c, dict)]
        return self.userinfo

    def is_grade_two(self):
        has_python = any(
            "python" in str(c.get("course_code") or c.get("content_id") or "").lower()
            for c in self.courses
        )
        return len(self.courses) >= 2 or has_python

    def find_course(self, keyword):
        kw = keyword.lower()
        for c in self.courses:
            text = ("%s %s" % (c.get("course_code", ""), c.get("content_id", ""))).lower()
            if kw == "javascript" and ("javascript" in text
                                       or ("java" in text and "python" not in text)):
                return c
            if kw == "python" and "python" in text:
                return c
        return None

    def _select_course(self, content_id):
        self.session.headers.update({"referer": TP_HOME})
        self.session.cookies.set("student_selected_content_id", content_id,
                                 domain="me-tp.qureo.education")
        self._get("%s?content_id=%s" % (TP_HOME, content_id), allow_redirects=False)
        self._get(BASE + "/students/me")

    def _get_section_id(self, content_id):
        data = safe_json(self._get(BASE + "/courses/%s" % content_id)) or {}
        basic = data.get("basic_section")
        if isinstance(basic, dict) and basic.get("id") is not None:
            return basic["id"]
        sections = data.get("sections")
        if isinstance(sections, list) and sections:
            if isinstance(sections[0], dict) and sections[0].get("id") is not None:
                return sections[0]["id"]
        return 5 if content_id == "javascript_ar" else None

    def _get_test_result(self, cid, is_review):
        path = "review/result" if is_review else "test/result"
        data = safe_json(self._get(BASE + "/students/chapters/%s/%s" % (cid, path)))
        if isinstance(data, dict) and "result" in data:
            return data["result"]
        return data or {}

    def _extract_answers(self, result):
        answers = {}
        for c in result.get("choice_results", []):
            correct = next((ch["choice"]["id"] for ch in c.get("choices", [])
                            if ch.get("correct")), None)
            if correct:
                answers[c["question_id"]] = ("choice", correct)
        for d in result.get("description_results", []):
            if d.get("model_answer"):
                answers[d["question_id"]] = ("desc", d["model_answer"])
        return answers

    def _solve_try_talk(self, talk, default_lang):
        talk_type = talk.get("type", "try")
        body = talk.get("body") or {}
        codes = body.get("codes", [])
        if not codes:
            return
        code = next((c for c in codes if c.get("editable")), codes[0])
        editor_type = body.get("editor_type", "code")
        lang = code.get("lang") or default_lang
        url = "%s/students/lecture-talks/%s" % (BASE, talk["id"])

        if editor_type == "demo":
            self._put(url, {"value": {("%s_demo" % talk_type):
                                      {"lang": lang, "answer": code.get("code") or ""}}})
            return

        if editor_type in ("part", "line"):
            placeholders = code.get("placeholders") or []
            if not placeholders:
                return
            partial = [{"name": p.get("name", ""), "code": p.get("model_answer", "")}
                       for p in placeholders]
            r = self._put(url, {"value": {("%s_partial" % talk_type):
                                          {"lang": lang, "answers": partial}}})
            if r.status_code != 200:
                values = [p.get("model_answer", "") for p in placeholders]
                self._put(url, {"value": {talk_type: {"lang": lang,
                                                      "answer": json.dumps({"parts": values})}}})
            return

        answer = code.get("model_answer") or ""
        if answer:
            self._put(url, {"value": {talk_type: {"lang": lang, "answer": answer}}})

    def _solve_talk(self, talk, default_lang):
        ttype = talk.get("type")
        body = talk.get("body") or {}
        url = "%s/students/lecture-talks/%s" % (BASE, talk["id"])

        if ttype in ("choice_question", "choice_survey"):
            choices = body.get("choices", [])
            if choices:
                self._put(url, {"value": {ttype: {"value": choices[0]["value"]}}})
        elif ttype == "puzzle":
            model = body.get("model_answer") or [
                c.get("id", "") for c in (body.get("cards") or [])
                if isinstance(c, dict) and c.get("id")
            ]
            if model:
                self._put(url, {"value": {"puzzle": {"answer": model}}})
        elif ttype in ("try", "try_large"):
            self._solve_try_talk(talk, default_lang)

    def _solve_lectures(self, lectures, default_lang, label, chapter_index, chapter_total):
        for i, lec in enumerate(lectures, 1):
            lid = lec["id"]
            print("    محاضرة %s من %s" % (i, len(lectures)), flush=True)
            self._put("%s/students/lectures/%s" % (BASE, lid))
            lec_data = safe_json(self._get(BASE + "/lectures/%s" % lid)) or {}
            for talk in lec_data.get("talks", []):
                self._solve_talk(talk, default_lang)
            self._put("%s/students/lectures/%s/complete" % (BASE, lid))
            time.sleep(0.05)

    def _answer_question(self, qid, typ, val, is_review):
        path = "review-questions" if is_review else "test-questions"
        if typ == "choice":
            self._put("%s/students/%s/%s/answer/choice" % (BASE, path, qid),
                      {"choice_id": val})
        else:
            self._put("%s/students/%s/%s/answer/description" % (BASE, path, qid),
                      {"answer_code": val})

    def _fill_dummy(self, questions, is_review, default_lang):
        for q in questions:
            if not isinstance(q, dict) or "question" not in q:
                continue
            qid = q["question"]["id"]
            choices = q.get("choices")
            if choices:
                self._answer_question(qid, "choice", choices[0]["id"], is_review)
            elif q.get("descriptions") is not None:
                descs = q.get("descriptions") or []
                editable = next((d for d in descs if isinstance(d, dict) and d.get("editable")),
                                descs[0] if descs else {})
                lang = (editable.get("lang") if isinstance(editable, dict) else None) or default_lang
                dummy = "print()" if "python" in lang.lower() else "console.log();"
                self._answer_question(qid, "desc", dummy, is_review)

    def _submit_answers(self, questions, answers, is_review):
        for q in questions:
            if not isinstance(q, dict) or "question" not in q:
                continue
            qid = q["question"]["id"]
            if qid in answers:
                typ, val = answers[qid]
                self._answer_question(qid, typ, val, is_review)

    def _solve_chapter(self, cid, is_review, default_lang, label, chapter_index, chapter_total):
        ch = safe_json(self._get(BASE + "/chapters/%s" % cid)) or {}
        if not ch:
            return False
        lectures = sorted(ch.get("lectures", []), key=lambda x: x["seq"])
        total = (ch.get("chapter") or {}).get("question_count", 0)
        state = safe_json(self._get("%s/students/chapters/%s/test" % (BASE, cid))) or {}
        result = self._get_test_result(cid, is_review)
        correct = result.get("correct_count", 0) or 0

        if not state.get("work_in_process") and state.get("visible_result") and correct >= total:
            print("  [%s من %s] خلصان من قبل، بعديه" % (chapter_index, chapter_total), flush=True)
            return True

        print("  [%s من %s] بسجّل المحاضرات وأحل الأسئلة اللي جواها" %
              (chapter_index, chapter_total), flush=True)
        self._solve_lectures(lectures, default_lang, label, chapter_index, chapter_total)

        if total == 0 or correct >= total:
            return True

        print("  [%s من %s] بفتح الاختبار" % (chapter_index, chapter_total), flush=True)
        self._put("%s/students/chapters/%s/test" % (BASE, cid))
        time.sleep(0.3)

        questions = safe_json(self._get("%s/chapters/%s/test" % (BASE, cid)))
        if not isinstance(questions, list) or not questions:
            return False

        answers = self._extract_answers(result)
        if len(answers) < len(questions):
            self._fill_dummy(questions, is_review, default_lang)
            time.sleep(1.2)
            result = self._get_test_result(cid, is_review)
            correct = result.get("correct_count", 0) or 0
            answers = self._extract_answers(result)
            if correct >= total:
                return True
            self._put("%s/students/chapters/%s/test" % (BASE, cid))
            time.sleep(0.5)
            questions = safe_json(self._get("%s/chapters/%s/test" % (BASE, cid)))
            if not isinstance(questions, list) or not questions:
                return False

        self._submit_answers(questions, answers, is_review)
        time.sleep(1.2)

        result = self._get_test_result(cid, is_review)
        correct = result.get("correct_count", 0) or 0
        if 0 < correct < total:
            answers = self._extract_answers(result)
            if len(answers) >= total:
                self._put("%s/students/chapters/%s/test" % (BASE, cid))
                time.sleep(0.5)
                questions = safe_json(self._get("%s/chapters/%s/test" % (BASE, cid)))
                if isinstance(questions, list) and questions:
                    self._submit_answers(questions, answers, is_review)
                    time.sleep(1.2)
        return True

    def run_course(self, course, label, stats):
        content_id = course["content_id"]
        default_lang = "python" if "python" in content_id.lower() else "javascript"
        self._select_course(content_id)
        section_id = self._get_section_id(content_id)
        if section_id is None:
            raise Fail("مالقيتش قسم المادة: %s" % label)

        chapters = (safe_json(self._get(BASE + "/sections/%s" % section_id)) or {}).get("chapters", [])
        if not chapters:
            raise Fail("مفيش فصول متاحة في %s" % label)

        chapters.sort(key=lambda c: c.get("seq", 0))
        total_ch = len(chapters)
        for idx, ch in enumerate(chapters, 1):
            is_review = ch.get("test_type", "review") == "review"
            kind = "مراجعة" if is_review else "اختبار"
            print("\n  فصل %s من %s (%s): %s" % (idx, total_ch, kind,
                                                short(ch.get("name") or "بدون اسم")), flush=True)
            if self._solve_chapter(ch["id"], is_review, default_lang, label, idx, total_ch):
                stats["chapters"] = stats.get("chapters", 0) + 1
                print("  فصل %s من %s: تم ✅" % (idx, total_ch), flush=True)
            else:
                print("  فصل %s من %s: متوقف" % (idx, total_ch), flush=True)
            time.sleep(0.1)
        return total_ch


def main():
    print("حل مواد كيرو (JavaScript / Python)")
    student_id = ask("اكتب Student ID بتاع منصة كيرو:")
    if not student_id:
        raise Fail("من غير Student ID مش هعرف أدخل.")
    password = ask("اكتب باسورد منصة كيرو:")
    if not password:
        raise Fail("من غير باسورد مش هعرف أدخل.")

    client = QureoClient()
    print("\nبسجل الدخول...", flush=True)
    userinfo = client.login(student_id, password)

    name = (userinfo.get("name") or userinfo.get("student_name")
            or userinfo.get("full_name") or userinfo.get("username"))
    if name:
        print("أهلاً %s ✅" % short(name, 50), flush=True)
    else:
        print("دخلت ✅", flush=True)

    if not client.courses:
        raise Fail("الحساب فاتح بس مفيش مواد متاحة عليه.")

    print("على الحساب %s مادة: %s" % (
        len(client.courses),
        "، ".join(short(c.get("course_code") or c.get("content_id") or "مادة", 20)
                  for c in client.courses)), flush=True)

    stats = {}
    started = time.monotonic()
    done_courses = 0

    for idx, course in enumerate(client.courses, 1):
        content_id = course.get("content_id") or course.get("course_code")
        if not content_id:
            continue
        label = short(course.get("course_code") or content_id, 20)
        print("\nالمادة %s من %s: %s" % (idx, len(client.courses), label), flush=True)
        try:
            client.run_course(course, label, stats)
            done_courses += 1
        except Fail as problem:
            print("  المادة دي وقفت: %s" % problem, flush=True)

    minutes = int((time.monotonic() - started) // 60)
    print("\nالخلاصة:", flush=True)
    print("  المواد: %s من %s" % (done_courses, len(client.courses)), flush=True)
    print("  الفصول اللي خلصت: %s" % stats.get("chapters", 0), flush=True)
    if minutes:
        print("  الوقت: حوالي %s دقيقة." % minutes, flush=True)
    if done_courses == 0:
        raise Fail("مفيش ولا مادة خلصت. اتأكد من بيانات الدخول وحالة الحساب.")


if __name__ == "__main__":
    try:
        main()
    except Fail as problem:
        print("\nمش هينفع: %s" % problem)
    except KeyboardInterrupt:
        print("\nاتوقف.")
    except Exception as problem:
        print("\nحصل خطأ مش متوقع: %s" % str(problem)[:200])
''',
    # توفاس (بنك الأسئلة): بيجمع بنك إجابات من الاختبارات ويحلها.
    "tofas_solve": r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""حل اختبارات منصة TOFAS (JavaScript) — ملف واحد يشتغل في بوتك.

الكود متاخد من كلاس TofasClient في مستودع marwan646-glitch/qureo-telegram-bot
(ملف main.py، فرع main). نفس الاختبارات العشرة ونفس خطوة المحاولتين:
المحاولة الأولى بتجمع الإجابات الصح في بنك إجابات، والمحاولة التانية بتسلّمها.

البنك بيتحفظ في ملف tofas_answers.json جنب السكربت، فكل مرة بتشغّل فيها
السكربت بيبقى معاه الإجابات اللي جمعها قبل كده، وبيجمع الزيادة بس.

محتاج: اسم المستخدم/كود الطالب وباسورد منصة TOFAS.
لازم نت مصري والـ VPN مقفول، لأن المنصة بترفض الاتصال من برة مصر (403).
"""

import json
import os
import sys
import time

try:
    import requests
except Exception:
    print("محتاج مكتبة requests. شغّل الأمر: pip install requests")
    sys.exit(0)

TIMEOUT = 25
BASE = "https://egy.learning.programming-sc.com"
MODE = "practice"
TESTS = ([("t-js-l1-ar-%s" % i) for i in range(1, 6)]
         + [("t-js-l1-en-%s" % i) for i in range(1, 6)])

HERE = os.path.dirname(os.path.abspath(__file__))
BANK_FILE = os.path.join(HERE, "tofas_answers.json")

BLOCKED_TEXT = ("المنصة رافضة الاتصال من الشبكة دي (403). "
                "لازم نت مصري والـ VPN مقفول.")
NETWORK_TEXT = "مش قادر أوصل لمنصة TOFAS. اتأكد إن النت شغال."


class Fail(Exception):
    """خطأ بنطبع للمستخدم بالعربي بدل ما السكربت يقع."""


def ask(text):
    try:
        return input(text + " ").strip()
    except EOFError:
        raise Fail("مفيش إدخال.")


def safe_json(response):
    try:
        return response.json()
    except Exception:
        return None


def load_bank():
    try:
        with open(BANK_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_bank(bank):
    try:
        with open(BANK_FILE, "w", encoding="utf-8") as fh:
            json.dump(bank, fh, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


# ════════════════════════════════════════════════════════════════
#  منطق منصة TOFAS (زي ما هو في المصدر)
# ════════════════════════════════════════════════════════════════
class TofasClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "accept": "application/json, text/plain, */*",
            "content-type": "application/json",
            "origin": BASE,
            "user-agent": ("Mozilla/5.0 (Linux; Android 14; Infinix X6531B) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/158.0.0.0 Mobile Safari/537.36"),
        })

    def login(self, username, password):
        self.session.headers["referer"] = BASE + "/login"
        try:
            r = self.session.post(BASE + "/api/auth/login",
                                  json={"username": username, "password": password},
                                  timeout=TIMEOUT)
        except requests.exceptions.RequestException:
            raise Fail(NETWORK_TEXT)

        if r.status_code == 403:
            raise Fail(BLOCKED_TEXT)
        if r.status_code == 401:
            raise Fail("اسم المستخدم أو الباسورد غلط في TOFAS.")
        if r.status_code != 200:
            raise Fail("فشل تسجيل الدخول في TOFAS (HTTP %s) — اتأكد من البيانات."
                       % r.status_code)

        body = safe_json(r) or {}
        token = self.session.cookies.get("auth_token") or body.get("token")
        if not token:
            raise Fail("مالقيتش رمز الجلسة في TOFAS.")
        self.session.headers["cookie"] = "auth_token=%s" % token

    def _end_existing_attempt(self, attempt_id):
        for endpoint in ("/api/attempts/%s/cancel" % attempt_id,
                         "/api/attempts/%s/submit" % attempt_id):
            try:
                if self.session.post(BASE + endpoint, timeout=TIMEOUT).status_code == 200:
                    return True
            except requests.exceptions.RequestException:
                pass
        return False

    def _start_attempt(self, test_id):
        try:
            r = self.session.get(BASE + "/api/attempts/current?test_id=%s&mode=%s"
                                 % (test_id, MODE), timeout=TIMEOUT)
            data = safe_json(r)
            if r.status_code == 200 and isinstance(data, dict) and data.get("id"):
                self._end_existing_attempt(data["id"])
        except requests.exceptions.RequestException:
            pass

        self.session.headers["referer"] = ("%s/practice/%s?mode=%s&questionIndex=0"
                                           % (BASE, test_id, MODE))
        try:
            r = self.session.post(BASE + "/api/attempts/start",
                                  json={"test_id": test_id, "mode": MODE},
                                  timeout=TIMEOUT)
            if r.status_code == 200:
                data = safe_json(r) or {}
                return (data.get("id") or data.get("attempt_id")
                        or (data.get("data") or {}).get("id"))
        except requests.exceptions.RequestException:
            pass
        return None

    def _get_questions(self, test_id):
        try:
            r = self.session.get(BASE + "/api/tests/%s/questions" % test_id, timeout=TIMEOUT)
            if r.status_code == 200:
                data = safe_json(r)
                if isinstance(data, list):
                    return data
                if isinstance(data, dict):
                    return data.get("questions") or data.get("data") or []
        except requests.exceptions.RequestException:
            pass
        return []

    def _submit_answer(self, attempt_id, question_id, answer_id):
        try:
            return self.session.post(BASE + "/api/attempts/%s/answers" % attempt_id,
                                     json={"question_id": question_id,
                                           "selected_answer_id": answer_id},
                                     timeout=TIMEOUT)
        except requests.exceptions.RequestException:
            return None


# ════════════════════════════════════════════════════════════════
#  الواجهة: سطر تقدم لكل اختبار وفي الآخر خلاصة
# ════════════════════════════════════════════════════════════════
def run_all(client, bank):
    total_tests = len(TESTS)
    completed = 0
    new_total = 0

    for idx, test_id in enumerate(TESTS, 1):
        print("\nاختبار %s من %s: %s" % (idx, total_tests, test_id), flush=True)
        print("  بفتح المحاولة وبجمع الإجابات...", flush=True)

        attempt_1 = client._start_attempt(test_id)
        if not attempt_1:
            print("  متوقف: المحاولة مش بتفتح.", flush=True)
            continue

        questions = client._get_questions(test_id)
        if not questions:
            print("  متوقف: مفيش أسئلة راجعة من المنصة.", flush=True)
            continue

        new_found = 0
        for q in questions:
            qid = q.get("id") or q.get("question_id")
            if qid in bank:
                continue
            options = q.get("options") or q.get("answers") or []
            if not options:
                continue

            res = client._submit_answer(attempt_1, qid, options[0].get("id"))
            if res is not None and res.status_code == 200:
                res_data = safe_json(res) or {}
                if res_data.get("is_correct"):
                    bank[qid] = options[0]["id"]
                    new_found += 1
                elif res_data.get("correct_answer_id"):
                    bank[qid] = res_data["correct_answer_id"]
                    new_found += 1
            time.sleep(0.15)

        if new_found:
            save_bank(bank)
            new_total += new_found
            print("  لقيت %s إجابة جديدة (البنك بقى %s)." % (new_found, len(bank)), flush=True)

        print("  بسجّل المحاولة التانية وبسلّم الإجابات...", flush=True)
        attempt_2 = client._start_attempt(test_id)
        if not attempt_2:
            print("  متوقف: المحاولة التانية مش بتفتح.", flush=True)
            continue

        questions_2 = client._get_questions(test_id)
        for q in questions_2:
            qid = q.get("id") or q.get("question_id")
            if qid in bank:
                client._submit_answer(attempt_2, qid, bank[qid])
            time.sleep(0.15)
        completed += 1
        print("  تم ✅ (%s من %s)" % (completed, total_tests), flush=True)
        time.sleep(0.3)

    return completed, new_total


def main():
    print("حل اختبارات TOFAS (JavaScript)")
    username = ask("اكتب اسم المستخدم / كود الطالب بتاع TOFAS:")
    if not username:
        raise Fail("من غير كود الطالب مش هعرف أدخل.")
    password = ask("اكتب باسورد TOFAS:")
    if not password:
        raise Fail("من غير باسورد مش هعرف أدخل.")

    bank = load_bank()
    print("\nالبنك فيه %s إجابة محفوظة من مرات قبل كده." % len(bank), flush=True)
    print("بسجل الدخول...", flush=True)

    client = TofasClient()
    client.login(username, password)
    print("دخلت ✅\nعندي %s اختبار." % len(TESTS), flush=True)

    completed, new_total = run_all(client, bank)

    print("\nالخلاصة:", flush=True)
    print("  الاختبارات اللي اتسلّمت: %s من %s" % (completed, len(TESTS)), flush=True)
    print("  إجابات جديدة انضافت للبنك: %s (البنك بقى %s)" % (new_total, len(bank)), flush=True)
    if save_bank(bank):
        print("  البنك محفوظ في tofas_answers.json جنب السكربت.", flush=True)
    else:
        print("  مش قادر أحفظ ملف البنك جنب السكربت (مفيش صلاحية كتابة).", flush=True)
    if completed == 0:
        raise Fail("مفيش ولا اختبار خلص في TOFAS. اتأكد إن الحساب فاتح عليه الاختبارات.")


if __name__ == "__main__":
    try:
        main()
    except Fail as problem:
        print("\nمش هينفع: %s" % problem)
    except KeyboardInterrupt:
        print("\nاتوقف.")
    except Exception as problem:
        print("\nحصل خطأ مش متوقع: %s" % str(problem)[:200])
''',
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
    # حل مادة الثقافة المالية على منصة SPX
    "spx_solve": r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""حل مادة الثقافة المالية على منصة SPX — ملف واحد يشتغل في بوتك.

الكود متاخد من كلاس SPXClient في مستودع marwan646-glitch/qureo-telegram-bot
(ملف main.py، فرع main). نفس الطلبات والـ endpoints والترتيب، والفَرْق بس في
الواجهة: بيسأل بالعربي، بيطبع سطر تقدم لكل مادة ولكل بند، وفي الآخر خلاصة.

محتاج: login id وباسورد منصة SPX (نفس بيانات دخول الطالب).
لازم نت مصري والـ VPN مقفول، لأن المنصة بترفض أي اتصال من برة مصر (403).

مفيش توكن ولا بيانات محفوظة في أي ملف، كل دخول بيسأل من جديد.
المصدر والتحذيرات في ملف spx_notes.md جنبه.
"""

import sys
import time

try:
    import requests
except Exception:
    print("محتاج مكتبة requests. شغّل الأمر: pip install requests")
    sys.exit(0)

TIMEOUT = 20
RUN_SECONDS = 55
BASE = "https://egy.app.spx-learning-square.com/api/v1"
ORIGIN = "https://egy.app.spx-learning-square.com"

BLOCKED_TEXT = ("المنصة رافضة الاتصال من الشبكة دي (403). "
                "لازم نت مصري والـ VPN مقفول.")
NETWORK_TEXT = "مش قادر أوصل لمنصة SPX. اتأكد إن النت شغال."


class Fail(Exception):
    """خطأ بنطبع للمستخدم بالعربي بدل ما السكربت يقع."""


class TimeUp(Exception):
    """خلص الوقت المسموح للسكربت، بنوقف ونطبع الخلاصة."""


def ask(text):
    try:
        return input(text + " ").strip()
    except EOFError:
        raise Fail("مفيش إدخال.")


def safe_json(response):
    try:
        return response.json()
    except Exception:
        return None


def short(value, limit=40):
    text = str(value or "").replace("\n", " ").strip()
    return text[:limit] or "بدون اسم"


# ════════════════════════════════════════════════════════════════
#  منطق منصة SPX (زي ما هو في المصدر)
# ════════════════════════════════════════════════════════════════
class SPXClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:159.0) Gecko/20100101 Firefox/159.0",
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": ORIGIN,
            "Referer": ORIGIN + "/login",
            "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
        })
        self.subjects = []

    def _get(self, path):
        try:
            return self.session.get(BASE + path, timeout=TIMEOUT)
        except requests.exceptions.RequestException:
            raise Fail(NETWORK_TEXT)

    def _post(self, path, body=None):
        try:
            return self.session.post(BASE + path, json=(body if body is not None else {}),
                                     timeout=TIMEOUT)
        except requests.exceptions.RequestException:
            raise Fail(NETWORK_TEXT)

    def _put(self, path, body=None):
        try:
            return self.session.put(BASE + path, json=(body if body is not None else {}),
                                    timeout=TIMEOUT)
        except requests.exceptions.RequestException:
            raise Fail(NETWORK_TEXT)

    def login(self, login_id, password):
        try:
            r = self.session.post(BASE + "/auth/login",
                                  json={"login_id": login_id, "password": password},
                                  timeout=TIMEOUT)
        except requests.exceptions.RequestException:
            raise Fail(NETWORK_TEXT)
        if r.status_code == 403:
            raise Fail(BLOCKED_TEXT)
        if r.status_code == 401:
            raise Fail("الـ login id أو الباسورد غلط.")
        body = safe_json(r)
        if r.status_code != 200 or body is None:
            raise Fail("فشل الدخول لمنصة SPX (HTTP %s)." % r.status_code)
        if not body.get("success"):
            raise Fail("فشل الدخول لمنصة SPX: %s" %
                       short(body.get("message") or body.get("error") or "بيانات غير مقبولة", 60))

        me = safe_json(self._get("/auth/me")) or {}
        userinfo = me.get("data") or body.get("data") or {}
        if not userinfo.get("id"):
            raise Fail("ملف الطالب مش متاح في SPX.")

        listed = safe_json(self._get("/subjects")) or {}
        if not isinstance(listed, dict):
            raise Fail(BLOCKED_TEXT)
        raw = listed.get("data") or []
        valid = [s for s in raw if isinstance(s, dict)
                 and s.get("kind") != "game" and (s.get("total_items") or 0) > 0]
        self.subjects = valid or [s for s in raw
                                 if isinstance(s, dict) and s.get("kind") != "game"]
        return userinfo

    def _get_curriculum(self, subject_id):
        data = (safe_json(self._get("/subjects/%s/curriculum" % subject_id)) or {}).get("data")
        return data if isinstance(data, list) else []

    def _solve_chapter(self, subject_id, chapter_id, time_left):
        r = self._get("/chapters/%s/blocks" % chapter_id)
        if r.status_code != 200:
            return False
        data = (safe_json(r) or {}).get("data") or {}
        chapter_info = data.get("chapter") or {}
        if chapter_info.get("is_completed"):
            return True

        cleared = set(chapter_info.get("cleared_block_ids") or [])
        q_blocks = [b for b in (data.get("blocks") or [])
                    if b.get("type") == "question" and b.get("id") not in cleared]

        for block in q_blocks:
            for opt in (block.get("options") or []):
                if time_left() <= 0:
                    raise TimeUp()
                ans_r = self._post("/chapters/%s/answer" % chapter_id,
                                   {"block_id": block["id"],
                                    "selected_option_id": opt["id"],
                                    "hint_used": 0})
                ans_data = (safe_json(ans_r) or {}).get("data") or {}
                if ans_r.status_code == 200 and ans_data.get("is_correct"):
                    break
                time.sleep(0.03)

        comp_r = self._post("/chapters/%s/complete" % chapter_id, {})
        comp_body = safe_json(comp_r) or {}
        if comp_r.status_code == 200 and comp_body.get("success"):
            self._post("/subjects/%s/achievements/unlock" % subject_id, {})
            return True
        return False

    def _complete_review(self, review_id):
        self._get("/reviews/%s/items" % review_id)
        r = self._post("/reviews/%s/complete" % review_id, {})
        return r.status_code == 200 and bool((safe_json(r) or {}).get("success"))

    def _solve_test(self, test_id, time_left):
        known_correct = {}
        tried_wrong = {}
        best_passed = False

        for _ in range(1, 11):
            if time_left() <= 0:
                raise TimeUp()
            start_r = self._post("/tests/%s/start" % test_id, {})
            if start_r.status_code != 200:
                return best_passed

            data = (safe_json(start_r) or {}).get("data") or {}
            test_questions = data.get("test_questions") or []
            options_dict = data.get("options") or {}
            if not test_questions:
                return False

            chosen_map = {}
            for tq in test_questions:
                tq_id = tq["id"]
                q_id = str(tq["question_id"])
                opts = options_dict.get(q_id) or []
                if not opts:
                    continue
                if q_id in known_correct:
                    selected_id = known_correct[q_id]
                else:
                    bad = tried_wrong.get(q_id, set())
                    selected_id = next((o["id"] for o in opts if o["id"] not in bad),
                                       opts[0]["id"])
                chosen_map[tq_id] = (q_id, selected_id)
                self._put("/tests/%s/questions/%s/answer" % (test_id, tq_id),
                          {"selected_option_id": selected_id})

            sub_r = self._post("/tests/%s/submit" % test_id, {})
            sub_body = safe_json(sub_r) or {}
            if sub_r.status_code != 200 or not sub_body.get("success"):
                return best_passed

            sub_data = sub_body.get("data") or {}
            resp_info = sub_data.get("response") or {}
            score = resp_info.get("total_score", 0) or 0
            if resp_info.get("passed"):
                best_passed = True

            for qr in sub_data.get("question_responses") or []:
                tq_id = qr.get("test_question_id")
                if tq_id not in chosen_map:
                    continue
                q_id, opt_id = chosen_map[tq_id]
                if qr.get("correct_option_id") is not None:
                    known_correct[q_id] = qr["correct_option_id"]
                elif qr.get("is_correct"):
                    known_correct[q_id] = opt_id
                else:
                    tried_wrong.setdefault(q_id, set()).add(opt_id)

            if score >= 100:
                return True
            time.sleep(0.3)

        return best_passed


# ════════════════════════════════════════════════════════════════
#  الواجهة: سطر تقدم لكل مادة ولكل بند
# ════════════════════════════════════════════════════════════════
TYPE_NAMES = {"chapter": "درس", "review": "مراجعة", "test": "اختبار"}


def run_subject(client, subject, index, total_subjects, time_left, stats):
    sid = subject["id"]
    label = subject.get("name") or "الثقافة المالية"
    print("\nالمادة %s من %s: %s" % (index, total_subjects, label), flush=True)
    client.session.headers.update({"Referer": "%s/subjects/%s/curriculum" % (ORIGIN, sid)})
    client._post("/subjects/%s/media-cookie" % sid, {})

    guard = 0
    total = 0
    done_now = 0
    attempts = {}
    while True:
        guard += 1
        if time_left() <= 0:
            raise TimeUp()
        if guard > 500:
            print("  وقفت المادة دي: عدد الخطوات كتر عن الحد.", flush=True)
            return False

        curriculum = client._get_curriculum(sid)
        if not curriculum:
            break
        all_items = [item for unit in curriculum for item in (unit.get("items") or [])]
        done_now = sum(1 for item in all_items if item.get("is_completed"))
        total = len(all_items)

        next_item = None
        for unit in curriculum:
            for item in unit.get("items") or []:
                if item.get("is_unlocked") and not item.get("is_completed"):
                    next_item = item
                    break
            if next_item:
                break

        if not next_item:
            break

        item_id = next_item["id"]
        item_type = next_item.get("item_type", "")
        kind = TYPE_NAMES.get(item_type)
        if not kind:
            print("  وقفت المادة دي: بند نوعه مش معروف (%s)." % short(item_type, 20), flush=True)
            return False

        attempts[item_id] = attempts.get(item_id, 0) + 1
        if attempts[item_id] > 2:
            print("  وقفت المادة دي: المنصة مش بتعلّم نفس البند إنه خلص بعد الحل.", flush=True)
            return False

        print("  [%s من %s] %s" % (done_now + 1, total, kind), flush=True)

        if item_type == "chapter":
            ok = client._solve_chapter(sid, item_id, time_left)
        elif item_type == "review":
            ok = client._complete_review(item_id)
        else:
            ok = client._solve_test(item_id, time_left)

        if not ok:
            print("  [%s من %s] %s: متوقف — المنصة مردّتش بإتمام." %
                  (done_now + 1, total, kind), flush=True)
            return False

        stats[item_type] = stats.get(item_type, 0) + 1
        print("  [%s من %s] %s: تم" % (done_now + 1, total, kind), flush=True)
        time.sleep(0.1)

    print("  خلصت المادة: %s من %s بند." % (done_now, total), flush=True)
    return True


def main():
    print("حل مادة الثقافة المالية على منصة SPX")
    login_id = ask("اكتب login id بتاع منصة SPX:")
    if not login_id:
        raise Fail("من غير login id مش هعرف أدخل.")
    password = ask("اكتب باسورد منصة SPX:")
    if not password:
        raise Fail("من غير باسورد مش هعرف أدخل.")

    client = SPXClient()
    print("\nبسجل الدخول...", flush=True)
    userinfo = client.login(login_id, password)

    name = (userinfo.get("name") or userinfo.get("student_name")
            or userinfo.get("full_name") or userinfo.get("display_name")
            or userinfo.get("username"))
    if name:
        print("أهلاً %s ✅" % short(name, 50), flush=True)
    else:
        print("دخلت ✅", flush=True)

    if not client.subjects:
        raise Fail("الحساب فاتح بس مفيش مواد متاحة عليه.")

    started = time.monotonic()

    def time_left():
        return RUN_SECONDS - (time.monotonic() - started)

    stats = {}
    subjects_done = 0
    stopped_all = False
    total_subjects = len(client.subjects)

    for index, subject in enumerate(client.subjects, 1):
        if time_left() <= 0:
            stopped_all = True
            break
        try:
            if run_subject(client, subject, index, total_subjects, time_left, stats):
                subjects_done += 1
            else:
                stopped_all = True
                break
        except TimeUp:
            stopped_all = True
            break
        except Fail as problem:
            print("  وقفت هنا: %s" % problem, flush=True)
            stopped_all = True
            break

    print("\nالخلاصة:", flush=True)
    print("  المواد: %s من %s خلصت" % (subjects_done, total_subjects), flush=True)
    print("  الدروس: %s | المراجعات: %s | الاختبارات: %s" % (
        stats.get("chapter", 0), stats.get("review", 0), stats.get("test", 0)), flush=True)
    if stopped_all:
        print("  الشغل وقف قبل ما يخلص (وقت أو مشكلة). شغّل السكربت تاني وكمّل من المكان اللي وقف فيه.",
              flush=True)
    else:
        print("  خلصت كل المواد المتاحة ✅", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Fail as problem:
        print("\nمش هينفع: %s" % problem)
    except KeyboardInterrupt:
        print("\nاتوقف.")
    except Exception as problem:
        print("\nحصل خطأ مش متوقع: %s" % str(problem)[:200])
''',
    "vf_quota_check": r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""كشف باقي باقة الإنترنت على فودافون مصر.

سكربت واحد بيشتغل لوحده، من غير أي ملفات مساعدة.
المنطق متجمّع من مشروع grimpy/ispapi العام على جيتهب
(providers/vodafoneegypt.py) ومكتوب بالشكل اللي بوتك بيشغّل بيه السكربتات.

محتاج: رقم الموبايل (010/011/012/015) وباسورد حساب My Vodafone
ناتج: المتبقي والمستخدم ونسبة الاستهلاك وتاريخ التجديد.
"""

import json
import os
import re
import sys
from datetime import datetime

try:
    import requests
except Exception:
    print("محتاج مكتبة requests. شغّل الأمر: pip install requests")
    sys.exit(0)

TIMEOUT = 15
SITE = "https://web.vodafone.com.eg"
LOGIN = SITE + "/services/security/oauth/oauth/token"
QUOTA = SITE + "/services/mi/getQuota"

HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else "."
CREDS = os.path.join(HERE, "vf_quota_creds.json")


class Fail(Exception):
    """خطأ بنعرضه للمستخدم بالعربي بدل ما السكربت يقع."""


def normalize(number):
    """بيخلي الرقم أرقام بس ويبدأ بـ 01، ويشيل +20 لو اتكتبت."""
    digits = re.sub(r"\D", "", number or "")
    if digits.startswith("0020"):
        digits = digits[4:]
    elif digits.startswith("20") and len(digits) >= 11:
        digits = digits[2:]
    if digits and not digits.startswith("0") and len(digits) in (9, 10):
        digits = "0" + digits
    return digits


def ask(text):
    try:
        return input(text + " ").strip()
    except EOFError:
        raise Fail("مفيش إدخال.")


def fmt_num(value):
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return str(value)
    if abs(number - round(number)) < 0.05:
        return str(int(round(number)))
    return ("%.1f" % number).rstrip("0").rstrip(".")


def to_gb(value):
    """فودافون بترجّع الرقم من غير ما تقول الوحدة. بنقسّم على أساس إنه
    كيلو بايت، وميجا بايت، أو جيجا حسب حجم الرقم (الفرق بينهم 1000×)."""
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None, ""
    if number <= 0:
        return 0.0, "جيجا"
    if number >= 100000:
        return number / (1024.0 * 1024.0), "جيجا"
    if number >= 1000:
        return number / 1024.0, "جيجا"
    return number, "جيجا"


def fmt_date(text):
    if not text:
        return ""
    for pattern in ("%d-%b-%y", "%d-%b-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(str(text).strip(), pattern).strftime("%d/%m/%Y")
        except ValueError:
            continue
    return str(text)


def headers():
    return {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
        "Origin": SITE,
        "Referer": SITE + "/en/redmanagement",
        "User-Agent": ("Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/125.0.0.0 Mobile Safari/537.36"),
    }


def login(session, number, password):
    payload = {
        "username": number,
        "password": password,
        "grant_type": "password",
        "client_id": "my-trusted-client",
        "client_secret": "secret",
    }
    head = headers()
    head["api-host"] = "token"
    head["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        response = session.post(LOGIN, data=payload, headers=head, timeout=TIMEOUT)
    except requests.exceptions.Timeout:
        raise Fail("سيرفر فودافون ماردّش. جرّب تاني بعد شوية.")
    except requests.exceptions.RequestException:
        raise Fail("مش قادر أوصل لسيرفر فودافون. اتأكد إن النت شغال.")

    if response.status_code in (400, 401, 403):
        raise Fail("الرقم أو الباسورد غلط. (HTTP %s)" % response.status_code)
    if response.status_code != 200:
        raise Fail("فودافون رفضت الدخول (HTTP %s)." % response.status_code)
    try:
        data = response.json()
    except Exception:
        raise Fail("فودافون رجّعت رد غير مفهوم في الدخول.")
    token = data.get("access_token")
    if not token:
        reason = data.get("error_description") or data.get("error") or ""
        raise Fail("فودافون مارجّعتش توكن.%s" % (" " + str(reason) if reason else ""))
    session.headers["access-token"] = token
    session.headers["msisdn"] = number
    return data


def get_quota(session, number):
    head = headers()
    head["api-host"] = "MobileInternetHost"
    try:
        response = session.post(QUOTA, json={"msisdn": number}, headers=head, timeout=TIMEOUT)
    except requests.exceptions.RequestException:
        raise Fail("مش قادر أوصل لسيرفر فودافون عشان أجيب الباقة.")

    if response.status_code in (401, 403):
        raise Fail("فودافون رفضت قراءة الباقة بهذا الحساب (HTTP %s)." % response.status_code)
    if response.status_code != 200:
        raise Fail("فودافون رفضت طلب الباقة (HTTP %s)." % response.status_code)
    try:
        data = response.json()
    except Exception:
        raise Fail("فودافون رجّعت رد غير مفهوم في الباقة.")

    renew = ""
    packages = data.get("quotaDTO") or []
    for package in packages:
        if isinstance(package, dict):
            renew = fmt_date(package.get("renewalDate"))
            if renew:
                break

    total = data.get("totalBalance")
    used = data.get("totalConsumption")
    if total in (None, "") and used in (None, ""):
        raise Fail("فودافون مارجّعتش أرقام الباقة. يمكن الخط مش عليه باقة إنترنت.")

    total_gb, unit = to_gb(total)
    used_gb, _ = to_gb(used)
    remain_gb = None
    if total_gb is not None and used_gb is not None:
        remain_gb = max(total_gb - used_gb, 0.0)

    return {"total": total_gb, "used": used_gb, "remain": remain_gb,
            "unit": unit, "renew": renew}


def show(result, number):
    lines = ["تم ✅", "الرقم: %s" % number]
    unit = result.get("unit") or "جيجا"
    if result.get("remain") is not None and result.get("total") is not None:
        lines.append("المتبقي: %s من %s %s"
                     % (fmt_num(result["remain"]), fmt_num(result["total"]), unit))
    elif result.get("total") is not None:
        lines.append("الباقة: %s %s" % (fmt_num(result["total"]), unit))
    if result.get("used") is not None:
        text = "المستخدم: %s %s" % (fmt_num(result["used"]), unit)
        total = result.get("total")
        try:
            if total:
                text += " (%s%%)" % fmt_num(float(result["used"]) / float(total) * 100)
        except (TypeError, ValueError, ZeroDivisionError):
            pass
        lines.append(text)
    if result.get("renew"):
        lines.append("التجديد: %s" % result["renew"])
    print("\n".join(lines))


def load_creds():
    try:
        with open(CREDS, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if data.get("number") and data.get("password"):
            return data["number"], data["password"]
    except (IOError, ValueError):
        pass
    return None, None


def save_creds(number, password):
    try:
        with open(CREDS, "w", encoding="utf-8") as handle:
            json.dump({"number": number, "password": password}, handle)
        print("حفظت الرقم والباسورد في ملف %s جنب السكربت." % os.path.basename(CREDS))
    except IOError:
        pass


def main():
    number, password = load_creds()
    saved = bool(number)
    if not saved:
        number = normalize(ask("اكتب رقم فودافون (زي 01012345678):"))
        if not number.isdigit() or len(number) != 11 or not number.startswith("01"):
            raise Fail("الرقم مش شكله صح. لازم 11 رقم ويبدأ بـ 01.")
        password = ask("اكتب باسورد My Vodafone:")
        if not password:
            raise Fail("من غير باسورد مش هعرف أدخل.")

    session = requests.Session()
    login(session, number, password)
    result = get_quota(session, number)
    show(result, number)

    # البوت مبيحفظش بيانات دخول في أي ملف — كل مرة بيسأل من جديد.
    print("مش بحفظ الباسورد في أي ملف — هسألك تاني المرة الجاية.")


if __name__ == "__main__":
    try:
        main()
    except Fail as problem:
        print("مش هينفع: %s" % problem)
    except KeyboardInterrupt:
        print("اتوقف.")
    except Exception as problem:
        print("حصل خطأ مش متوقع: %s" % str(problem)[:200])
''',
    "vf_line_report": r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""تقرير خط فودافون كامل من موقع My Vodafone نفسه.

سكربت واحد بيشتغل لوحده، من غير أي ملفات مساعدة.
المسارات والمنطق متجمّعين من مشروع karimawi/Klue العام على جيتهب
(crates/klue-core/src/carriers/vodafone.rs، آخر تحديث ديسمبر 2026)،
ومكتوب بالشكل اللي بوتك بيشغّل بيه السكربتات.

محتاج: رقم فودافون (010/011/012/015) وباسورد حساب My Vodafone
ناتج: اسم صاحب الخط، نوع الخط، الباقة، الرصيد، المديونية، تاريخ التجديد،
      الإنترنت والفليكس والدقائق والرسائل المتبقي، ملخّص المكالمات،
      وآخر عمليات الشحن.

ملحوظة: ده قراءة بس. مفيش شراء ولا تفعيل ولا خصم رصيد.
"""

import base64
import json
import re
import sys

try:
    import requests
except Exception:
    print("محتاج مكتبة requests. شغّل الأمر: pip install requests")
    sys.exit(0)

TIMEOUT = 20
BASE = "https://web.vodafone.com.eg"
OIDC = BASE + "/auth/realms/vf-realm/protocol/openid-connect"
REDIRECT_URI = BASE + "/ar/KClogin"
HTML_ACCEPT = ("text/html,application/xhtml+xml,application/xml;q=0.9,"
               "image/webp,image/apng,*/*;q=0.8")
BROWSER_UA = ("Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/125.0.0.0 Mobile Safari/537.36")

MONEY_UNITS = ("PT", "PTS", "PIASTER", "PIASTERS", "PIASTRES", "MONEY")


class Fail(Exception):
    """خطأ بنعرضه بالعربي بدل ما السكربت يقع."""


def ask(text):
    try:
        return input(text + " ").strip()
    except EOFError:
        raise Fail("مفيش إدخال. شغّل السكربت من البوت واكتب البيانات.")


def normalize(number):
    """بيخلي الرقم أرقام بس ويبدأ بـ 01، ويشيل +20 لو اتكتبت."""
    digits = re.sub(r"\D", "", number or "")
    if digits.startswith("0020"):
        digits = digits[4:]
    elif digits.startswith("20") and len(digits) >= 11:
        digits = digits[2:]
    if digits and not digits.startswith("0") and len(digits) in (9, 10):
        digits = "0" + digits
    return digits


def blocked_hint():
    return ("الظاهر الاتصال جاي من بره مصر، وفودافون بترفض الدخول كده. "
            "شغّل السكربت من موبايلك على خط مصري والـ VPN مقفول.")


def browser_headers(extra=None):
    head = {
        "Accept": HTML_ACCEPT,
        "Accept-Language": "en-US,en;q=0.9",
        "User-Agent": BROWSER_UA,
        "Origin": BASE,
        "Referer": BASE,
    }
    if extra:
        head.update(extra)
    return head


def dxl_headers(token, msisdn):
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
        "User-Agent": BROWSER_UA,
        "Origin": BASE,
        "Referer": REDIRECT_URI,
        "Authorization": "Bearer %s" % token,
        "msisdn": msisdn,
        "clientId": "WebsiteConsumer",
    }


def call(session, method, url, what, **kwargs):
    try:
        if method == "GET":
            return session.get(url, timeout=TIMEOUT, **kwargs)
        return session.post(url, timeout=TIMEOUT, **kwargs)
    except requests.exceptions.Timeout:
        raise Fail("فودافون ماردّت على طلب %s. جرّب تاني بعد شوية." % what)
    except requests.exceptions.RequestException:
        raise Fail("مش قادر أوصل لموقع فودافون. اتأكد إن النت شغال.\n" + blocked_hint())


def login_action(html):
    """بيرجّع عنوان الفورم اللي فيه خانة الرقم والباسورد."""
    form = re.search(r"<form[^>]*id\s*=\s*[\"']kc-form-login[\"'][^>]*>", html or "", re.I | re.S)
    if not form:
        return None
    action = re.search(r"action\s*=\s*[\"']([^\"']+)[\"']", form.group(0), re.I | re.S)
    if not action:
        return None
    return action.group(1).replace("&amp;", "&")


def login_page_error(html):
    text = re.search(r"<span[^>]*(?:id\s*=\s*[\"']input-error[\"']|kc-feedback-text)[^>]*>(.*?)</span>",
                     html or "", re.I | re.S)
    if not text:
        return ""
    clean = re.sub(r"<[^>]+>", "", text.group(1)).strip()
    return clean


def sign_in(number, password):
    """دخول حساب My Vodafone ويرجّع التوكن وبيانات صاحب الخط."""
    session = requests.Session()
    state = base64.urlsafe_b64encode(bytes(str(number) + "state", "utf-8")).decode("ascii").rstrip("=")
    auth_url = ("%s/auth?client_id=website&redirect_uri=%s&state=%s"
                "&response_mode=query&response_type=code&scope=openid"
                "&nonce=%s&kc_locale=en"
                % (OIDC, requests.utils.quote(REDIRECT_URI, safe=""), state, state))

    page = call(session, "GET", auth_url, "صفحة الدخول", headers=browser_headers(), allow_redirects=True)
    action = login_action(page.text)
    if not action:
        if page.status_code in (401, 403) or "<html" in (page.text or "").lower():
            raise Fail("فودافون رجّعت صفحة مش صفحة دخول.\n" + blocked_hint())
        raise Fail("صفحة دخول فودافون مش زي المتوقع. يمكن الموقع اتغيّر.")

    posted = call(session, "POST", action, "الدخول",
                  data={"username": number, "password": password},
                  headers=browser_headers({"Content-Type": "application/x-www-form-urlencoded"}),
                  allow_redirects=False)
    if posted.status_code not in (301, 302, 303):
        reason = login_page_error(posted.text)
        if reason and ("invalid" in reason.lower() or "password" in reason.lower()):
            raise Fail("الرقم أو الباسورد غلط.")
        if posted.status_code in (401, 403):
            raise Fail("فودافون رفضت الدخول (كود %s).\n%s" % (posted.status_code, blocked_hint()))
        raise Fail("الدخول مكملش. فودافون مارجّعتش تحويل للتوكن.")

    location = posted.headers.get("Location", "")
    code = ""
    found = re.search(r"[?&]code=([^&]+)", location)
    if found:
        code = found.group(1)
    if not code:
        raise Fail("الرقم أو الباسورد غلط، أو الحساب مقفول. فودافون مارجّعتش كود دخول.")

    token_response = call(session, "POST", OIDC + "/token", "التوكن",
                          data={"code": code, "grant_type": "authorization_code",
                                "client_id": "website", "redirect_uri": REDIRECT_URI},
                          headers={"Accept": "*/*", "Origin": BASE, "Referer": REDIRECT_URI,
                                   "User-Agent": BROWSER_UA,
                                   "Content-Type": "application/x-www-form-urlencoded"})
    try:
        token_data = token_response.json()
    except Exception:
        raise Fail("فودافون مارجّعتش توكن مفهوم.")
    access = token_data.get("access_token")
    if not access:
        raise Fail("فودافون ماردّتش توكن دخول. جرّب تاني.")
    return session, access, claims(access)


def claims(token):
    """بيقرا بيانات صاحب الخط من جوه التوكن (من غير ما يتحقق من التوقيع)."""
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        data = json.loads(base64.urlsafe_b64decode(part.encode("ascii")).decode("utf-8"))
    except Exception:
        return {}
    return data.get("userInfo") or {}


def get_json(session, token, msisdn, url, what, extra=None):
    head = dxl_headers(token, msisdn)
    if extra:
        head.update(extra)
    response = call(session, "GET", url, what, headers=head)
    if response.status_code in (401, 403):
        raise Fail("فودافون رفضت قراءة %s (كود %s)." % (what, response.status_code))
    if response.status_code != 200:
        raise Fail("فودافون رفضت طلب %s (كود %s)." % (what, response.status_code))
    try:
        return response.json()
    except Exception:
        raise Fail("رد فودافون في %s مش مفهوم. يمكن الموقع اتغيّر." % what)


def unit_of(units):
    """بيرجّع (اسم الوحدة بالعربي، معامل التحويل)."""
    name = (units or "").strip().upper()
    if name in ("GB", "GBS", "GIGABYTE", "GIGABYTES"):
        return "جيجا", 1.0
    if name in ("MB", "MBS", "MEGABYTE", "MEGABYTES", "MEGA"):
        return "ميجا", 1.0
    if name in ("KB", "KBS"):
        return "ميجا", 1.0 / 1024.0
    if name in ("MIN", "MINS", "MINUTE", "MINUTES"):
        return "دقيقة", 1.0
    if name in ("SMS", "MESSAGE", "MESSAGES"):
        return "رسالة", 1.0
    if "FLEX" in name:
        return "فليكس", 1.0
    return "وحدة", 1.0


def fmt_num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(number - round(number)) < 0.05:
        return str(int(round(number)))
    return ("%.1f" % number).rstrip("0").rstrip(".")


def fmt_money(value):
    """فلوس بخانتين عشريتين لو محتاجة، من غير أصفار زيادة."""
    try:
        return ("%.2f" % float(value)).rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(value)


def fmt_date(text):
    if not text:
        return ""
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(text))
    if match:
        return "%s/%s/%s" % (match.group(3), match.group(2), match.group(1))
    return str(text)[:16]


def product_names(bucket):
    product = bucket.get("product")
    if isinstance(product, list):
        return [p.get("name") for p in product if isinstance(p, dict) and p.get("name")]
    if isinstance(product, dict) and product.get("name"):
        return [product["name"]]
    if bucket.get("name"):
        return [bucket["name"]]
    return []


def read_report(report):
    """بيقرا تقرير الاستهلاك: الباقة، الرصيد، المديونية، وكل باقة متبقية."""
    rows = []
    plan = ""
    balance = None
    owed = 0.0
    renew = ""
    start = ""

    if not isinstance(report, list):
        raise Fail("تقرير فودافون مش بالشكل المتوقع. يمكن الموقع اتغيّر.")

    for item in report:
        kind = str(item.get("@type") or "").lower()
        for bucket in item.get("bucket") or []:
            balances = bucket.get("bucketBalance") or [{}]
            first = balances[0] if isinstance(balances, list) and balances else {}
            remaining_value = (first.get("remainingValue") or {})
            units = remaining_value.get("units") or ""
            usage_type = str(bucket.get("usageType") or "").lower()

            if kind == "tariff":
                plan = plan or (product_names(bucket)[0] if product_names(bucket) else "")
                for bal in balances:
                    if str(bal.get("@type") or "").lower() == "remaining":
                        amount = (bal.get("remainingValue") or {}).get("amount")
                        if amount is not None:
                            balance = float(amount)
                continue

            if usage_type == "negativebalance":
                amount = remaining_value.get("amount")
                if amount is not None and float(amount) < 0:
                    factor = 0.01 if units.strip().upper() in MONEY_UNITS else 1.0
                    owed += -float(amount) * factor
                continue

            if units.strip().upper() in MONEY_UNITS or usage_type in ("monetary", "money"):
                continue

            amount = remaining_value.get("amount")
            if amount is None:
                continue
            remaining = float(amount)
            counters = bucket.get("bucketCounter") or [{}]
            used = 0.0
            if counters and isinstance(counters, list):
                used_value = ((counters[0] or {}).get("value") or {}).get("amount")
                if used_value is not None:
                    used = float(used_value)
            total = remaining + used
            valid = bucket.get("validFor") or first.get("validFor") or {}
            unit_name, factor = unit_of(units)
            name = product_names(bucket)
            rows.append({
                "name": name[0] if name else "",
                "kind": kind,
                "unit": unit_name,
                "remaining": max(remaining * factor, 0.0),
                "total": max(total * factor, 0.0),
                "ends": fmt_date(valid.get("endDateTime")),
                "starts": fmt_date(valid.get("startDateTime")),
            })

    if not rows and balance is None:
        raise Fail("فودافون مارجّعتش أي أرقام للخط ده. يمكن الخط مش عليه باقة.")
    for row in rows:
        if row["ends"] and not renew:
            renew = row["ends"]
        if row["starts"] and not start:
            start = row["starts"]
    return {"plan": plan, "balance": balance, "owed": owed, "rows": rows,
            "renew": renew, "start": start}


def read_calls(session, token, msisdn):
    """ملخّص المكالمات والرسائل من نفس الرقم اللي التطبيق بيعرضه."""
    url = ("%s/services/dxl/usagemng/usage?@type=DetailedAggregated&relatedParty.id=%s"
           % (BASE, msisdn))
    try:
        data = get_json(session, token, msisdn, url, "المكالمات")
    except Fail:
        return None
    if not isinstance(data, list):
        return None

    calls = 0.0
    onnet = 0.0
    sms = 0.0
    cost = 0.0
    for item in data:
        kind = str(item.get("type") or "").upper()
        quantity = None
        for characteristic in item.get("usageCharacteristic") or []:
            if str(characteristic.get("name") or "").lower() == "quantity":
                quantity = characteristic.get("value")
                break
        try:
            quantity = float(quantity)
        except (TypeError, ValueError):
            continue
        if quantity < 0:
            continue
        if kind.startswith("VOICE"):
            calls += quantity
            if kind.startswith("VOICE_ONNET"):
                onnet += quantity
            rated = item.get("ratedProductUsage") or [{}]
            amount = (rated[0] or {}).get("taxIncludedRatingAmount")
            try:
                cost += float(amount or 0)
            except (TypeError, ValueError):
                pass
        elif kind.startswith("SMS"):
            sms += quantity
    return {"calls": calls, "onnet": onnet, "sms": sms, "cost": round(cost, 2)}


def read_payments(session, token, payer):
    """آخر عمليات الشحن بالكارت من صفحة الفواتير."""
    url = ("%s/services/dxl/paymentmng/payment?payer.id=%s&@type=creditCardHistory"
           % (BASE, payer))
    try:
        data = get_json(session, token, payer, url, "المدفوعات",
                        extra={"useCase": "creditCardHistory", "api_id": "WEB"})
    except Fail:
        return []
    if not isinstance(data, list):
        return []
    out = []
    for payment in data:
        amount = ((payment.get("amount") or {}).get("value"))
        try:
            amount = float(amount) / 100.0
        except (TypeError, ValueError):
            continue
        out.append({"at": fmt_date(payment.get("paymentDate")), "amount": amount})
    out.sort(key=lambda p: p["at"], reverse=True)
    return out[:3]


def type_ar(info):
    kind = str(info.get("contractType") or info.get("customerType") or "").lower()
    if "prepaid" in kind or "control" in kind:
        return "كارت (مدفوع مقدماً)"
    if "postpaid" in kind:
        return "فاتورة"
    return ""


def show(number, info, report, calls, payments):
    lines = ["تم ✅", "الرقم: %s" % number]
    name = " ".join(x for x in [info.get("firstName"), info.get("lastName")] if x).strip()
    if name:
        lines.append("الاسم: %s" % name)
    kind = type_ar(info)
    if kind:
        lines.append("نوع الخط: %s" % kind)
    if report["plan"]:
        lines.append("الباقة: %s" % report["plan"])
    if report["balance"] is not None:
        lines.append("الرصيد: %s جنيه" % fmt_money(report["balance"]))
    if report["owed"] and report["owed"] > 0:
        lines.append("مستحق عليك (مديونية): %s جنيه" % fmt_money(report["owed"]))
    if report["renew"]:
        lines.append("التجديد: %s" % report["renew"])
    elif report["start"]:
        lines.append("بداية الباقة: %s" % report["start"])

    if report["rows"]:
        lines.append("— الباقات —")
        for row in report["rows"][:8]:
            kind_ar = {"data": "إنترنت", "flex": "فليكس", "voice": "دقائق",
                       "minutes": "دقائق", "mins": "دقائق", "sms": "رسائل"}.get(row["kind"], "")
            label = kind_ar or "باقة"
            if row["name"] and row["name"] != report["plan"]:
                label = "%s — %s" % (label, row["name"]) if kind_ar else row["name"]
            if row["total"] > 0:
                lines.append("• %s: %s من %s %s" % (label, fmt_num(row["remaining"]),
                                                     fmt_num(row["total"]), row["unit"]))
            else:
                lines.append("• %s: %s %s" % (label, fmt_num(row["remaining"]), row["unit"]))
            if row["ends"]:
                lines.append("   لحد %s" % row["ends"])

    if calls:
        text = "• المكالمات: %s دقيقة" % fmt_num(calls["calls"])
        if calls["onnet"]:
            text += " (%s على فودافون)" % fmt_num(calls["onnet"])
        if calls["cost"]:
            text += " بتكلفة %s جنيه" % fmt_money(calls["cost"])
        lines.append(text)
        if calls["sms"]:
            lines.append("• الرسائل: %s رسائل" % fmt_num(calls["sms"]))

    if payments:
        lines.append("— آخر شحن —")
        for payment in payments:
            lines.append("• %s: %s جنيه" % (payment["at"], fmt_money(payment["amount"])))
    print("\n".join(lines))


def main():
    number = normalize(ask("اكتب رقم فودافون (زي 01012345678):"))
    if not number.isdigit() or len(number) != 11 or not number.startswith("01"):
        raise Fail("الرقم مش شكله صح. لازم 11 رقم ويبدأ بـ 01.")
    password = ask("اكتب باسورد My Vodafone:")
    if not password:
        raise Fail("من غير باسورد مش هقدر أدخل.")

    session, token, info = sign_in(number, password)
    msisdn = str(info.get("msisdn") or number)
    payer = str(info.get("userId") or msisdn)

    report = read_report(get_json(
        session, token, msisdn,
        "%s/services/dxl/usage/usageConsumptionReport"
        "?bucket.product.publicIdentifier=%s&@type=aggregated" % (BASE, msisdn),
        "الباقة"))
    calls = read_calls(session, token, msisdn)
    payments = read_payments(session, token, payer)
    show(number, info, report, calls, payments)


if __name__ == "__main__":
    try:
        main()
    except Fail as problem:
        print("مش هينفع: %s" % problem)
    except KeyboardInterrupt:
        print("اتوقف.")
    except Exception as problem:
        print("حصل خطأ مش متوقع: %s" % str(problem)[:200])
''',
    "we_quota_check": r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""كشف باقي باقة WE (تي إي داتا).

سكربت واحد بيشتغل لوحده، من غير أي ملفات مساعدة.
المنطق متجمّع من مشروعين عامين على جيتهب:
  - paulasamir/We-Quota-Checker-
  - karimawi/TE-QuotaCheck
ومكتوب من الأول بالشكل اللي بوتك بيشغّل بيه السكربتات.

محتاج: رقم الأرضي (بيبدأ بـ 02) وباسورد حساب my.te.eg
لو الباسورد مش فاكره، اعمله استرجاع من my.te.eg

ناتج: الباقة، المتبقي، المستخدم، تاريخ التجديد، والرصيد.
"""

import json
import os
import re
import sys
from datetime import datetime

try:
    import requests
except Exception:
    print("محتاج مكتبة requests. شغّل الأمر: pip install requests")
    sys.exit(0)

TIMEOUT = 15

HOSTS = ["https://my.te.eg", "https://api-my.te.eg"]

P1 = "/echannel/service/besapp/base/rest/busiservice/v1/common/querySysParams"
P2 = "/echannel/service/besapp/base/rest/busiservice/v1/auth/userAuthenticate"
P3 = "/echannel/service/besapp/base/rest/busiservice/cz/v1/auth/getSubscribedOfferings"
P4 = "/echannel/service/besapp/base/rest/busiservice/cz/cbs/bb/queryFreeUnit"
P5 = "/echannel/service/besapp/base/rest/busiservice/cbs/ar/queryBalance"

HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else "."
CREDS = os.path.join(HERE, "we_quota_creds.json")


class Fail(Exception):
    """خطأ بنعرضه للمستخدم بالعربي بدل ما السكربت يقع.
    fatal يعني مفيش فايدة من تجربة طريق تاني (باسورد غلط مثلاً)."""

    def __init__(self, message, fatal=False, network=False):
        Exception.__init__(self, message)
        self.fatal = fatal
        self.network = network


def normalize(number):
    """بيخلي الرقم أرقام بس ويبدأ بـ 0، ويشيل +20 لو اتكتبت."""
    digits = re.sub(r"\D", "", number or "")
    if digits.startswith("0020"):
        digits = digits[4:]
    elif digits.startswith("20") and len(digits) >= 11:
        digits = digits[2:]
    if digits and not digits.startswith("0") and len(digits) in (8, 9, 10):
        digits = "0" + digits
    return digits


def ask(text):
    try:
        return input(text + " ").strip()
    except EOFError:
        raise Fail("مفيش إدخال.")


def fmt_num(value):
    """رقم بشكل مقروء: 45.2 أو 45."""
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return str(value)
    if abs(number - round(number)) < 0.05:
        return str(int(round(number)))
    return ("%.1f" % number).rstrip("0").rstrip(".")


def fmt_date(ms):
    try:
        stamp = float(ms) / 1000.0
        if stamp < 1000000000:
            return ""
        return datetime.fromtimestamp(stamp).strftime("%d/%m/%Y")
    except (TypeError, ValueError, OSError):
        return ""


def headers_for(host, token=None):
    data = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
        "Content-Type": "application/json",
        "User-Agent": ("Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/125.0.0.0 Mobile Safari/537.36"),
        "Origin": host,
        "Referer": host + "/echannel/",
        "channelId": "702",
        "isCoporate": "false",
        "isMobile": "false",
        "isSelfcare": "true",
        "languageCode": "en-US",
    }
    if token:
        data["csrftoken"] = token
    return data


def post(session, url, headers, payload):
    try:
        return session.post(url, headers=headers, json=payload, timeout=TIMEOUT)
    except requests.exceptions.Timeout:
        raise Fail("سيرفر WE ماردّش. جرّب تاني بعد شوية.", network=True)
    except requests.exceptions.RequestException:
        raise Fail("مش قادر أوصل لسيرفر WE. اتأكد إن النت شغال وإن الـ VPN مقفول.",
                   network=True)


def body_of(response, step):
    """بيرجّع الرد كـ dict ويتأكد إن WE قبلت الطلب."""
    try:
        data = response.json()
    except Exception:
        raise Fail("WE رجّعت رد غير مفهوم في خطوة %s (HTTP %s)."
                   % (step, response.status_code))
    header = data.get("header") or {}
    code = str(header.get("retCode", header.get("responseCode", "")))
    if code not in ("0", "0000", ""):
        message = (header.get("retMsg") or header.get("responseMessage")
                   or header.get("retMessage") or "").strip()
        explain(code, message)
    return data


def explain(code, message=None):
    """بيرمي Fail برسالة WE زي ما هي، مع تفسير بسيط."""
    low = (message or "").lower()
    if "captcha" in low or "recaptcha" in low or "verif" in low:
        raise Fail("WE طلبت تحقق (كابتشا) قبل الدخول، والسكربت مش بيقدر يعديها.\n"
                   "%s" % (message or "كود %s" % code))
    if "password" in low or "credential" in low or "auth" in low or code in ("1", "2", "100"):
        raise Fail("الرقم أو الباسورد غلط. (%s)" % (message or "كود %s" % code),
                   fatal=True)
    if message:
        raise Fail("WE رفضت الطلب: %s (كود %s)" % (message, code))
    raise Fail("WE رفضت الطلب بكود %s." % code)


def flow_besapp(host, number, password):
    """الطريق الجديد: الـ API اللي my.te.eg نفسه بيستخدمه."""
    session = requests.Session()
    acct = "FBB" + number.lstrip("0")
    base = headers_for(host)

    post(session, host + P1, base, {})
    auth = body_of(post(session, host + P2, base, {
        "acctId": acct,
        "appLocale": "en-US",
        "password": password,
        "isSelfcare": "Y",
        "isMobile": "N",
        "recaptchaToken": "",
    }), "الدخول")

    body = auth.get("body") or {}
    token = body.get("token") or ""
    subscriber = (body.get("subscriber") or {}).get("subscriberId") or ""
    acct_id = (body.get("account") or {}).get("acctId") or acct
    name = (body.get("customer") or {}).get("custName") or ""
    if not token or not subscriber:
        raise Fail("WE قبلت الدخول بس مارجّعتش بيانات الحساب كاملة.")

    head = headers_for(host, token)
    offers = body_of(post(session, host + P3, head, {
        "msisdn": acct, "numberServiceType": "FBB", "groupId": ""}), "الباقات")
    offer_list = (offers.get("body") or {}).get("offeringList") or []
    main = None
    for offer in offer_list:
        if offer.get("main"):
            main = offer
            break
    if main is None and offer_list:
        main = offer_list[0]
    offer_id = (main or {}).get("mainOfferingId") or ""
    plan_name = (main or {}).get("offeringName") or (main or {}).get("name") or ""

    unit = None
    quota = None
    if offer_id:
        units = body_of(post(session, host + P4, head, {
            "subscriberId": subscriber, "mainOfferId": offer_id}), "الباقة")
        rows = units.get("body")
        if isinstance(rows, list) and rows:
            row = rows[0]
            quota = {
                "plan": row.get("offerName") or plan_name,
                "total": row.get("total"),
                "used": row.get("used"),
                "remain": row.get("remain"),
                "unit": row.get("unit") or row.get("measureUnit") or row.get("unitOfMeasure"),
                "renew": fmt_date(row.get("effectiveTime")),
                "expire": fmt_date(row.get("expireTime")),
            }
            unit = quota["unit"]

    balance = ""
    try:
        money = body_of(post(session, host + P5, head, {"acctId": acct_id}), "الرصيد")
        info = ((money.get("body") or {}).get("balanceInfo") or [{}])[0]
        amount = info.get("totalAmount")
        if amount not in (None, ""):
            balance = "%.2f" % (float(str(amount)) / 10000.0)
    except Fail:
        balance = ""

    return {"name": name, "quota": quota, "balance": balance, "unit": unit}


def flow_old(number, password):
    """الطريق القديم (204): api-my.te.eg/api. بنجرّبه لو الجديد رفض."""
    session = requests.Session()
    acct = "FBB" + number.lstrip("0")
    try:
        token_response = session.get(
            "https://api-my.te.eg/api/user/generatetoken?channelId=WEB_APP",
            timeout=TIMEOUT)
        first = token_response.json()
        session.headers["Jwt"] = first["body"]["jwt"]

        login = session.post(
            "https://api-my.te.eg/api/user/login?channelId=WEB_APP",
            json={"header": {"msisdn": acct, "timestamp": str(int(datetime.now().timestamp())),
                             "locale": "en", "numberServiceType": "FBB"},
                  "body": {"password": password}},
            timeout=TIMEOUT)
        logged = login.json()
    except requests.exceptions.RequestException:
        raise Fail("مش قادر أوصل لسيرفر WE. اتأكد من النت.", network=True)

    header = logged.get("header") or {}
    if str(header.get("responseCode", "")) != "0":
        explain(str(header.get("responseCode", "")),
                header.get("responseMessage") or "")
    session.headers["Jwt"] = (logged.get("body") or {}).get("jwt") or session.headers["Jwt"]
    customer = header.get("customerId")

    usage = session.post("https://api-my.te.eg/api/line/freeunitusage", json={
        "header": {"customerId": customer, "msisdn": acct, "locale": "en",
                   "numberServiceType": "FBB"},
        "body": {}}, timeout=TIMEOUT)
    data = usage.json()
    if str((data.get("header") or {}).get("responseCode", "")) != "0":
        raise Fail("WE رفضت طلب الباقة.")

    total = 0.0
    used = 0.0
    renew = ""
    for bundle in (data.get("body") or {}).get("detailedLineUsageList") or []:
        total += float(bundle.get("initialTotalAmount") or 0)
        used += float(bundle.get("usedAmount") or 0)
        stamp = bundle.get("renewalDate") or ""
        if stamp and not renew:
            try:
                renew = datetime.strptime(stamp, "%Y-%m-%d").strftime("%d/%m/%Y")
            except ValueError:
                renew = stamp
    if not total:
        raise Fail("WE مارجّعتش أرقام الباقة. يمكن الباقة مش مترجلة على الرقم ده.")

    return {"name": "", "unit": "جيجا", "balance": "",
            "quota": {"plan": "", "total": total, "used": used,
                      "remain": max(total - used, 0), "renew": "", "expire": renew}}


def show(result, number):
    quota = result.get("quota") or {}
    lines = ["الرقم: %s" % number]
    if result.get("name"):
        lines.append("الاسم: %s" % result["name"])
    plan = quota.get("plan")
    if plan:
        lines.append("الباقة: %s" % plan)

    unit = quota.get("unit") or result.get("unit") or "جيجا"
    unit = str(unit).replace("GB", "جيجا").replace("gb", "جيجا")

    total = quota.get("total")
    remain = quota.get("remain")
    used = quota.get("used")
    if remain not in (None, ""):
        if total not in (None, ""):
            lines.append("المتبقي: %s من %s %s" % (fmt_num(remain), fmt_num(total), unit))
        else:
            lines.append("المتبقي: %s %s" % (fmt_num(remain), unit))
    if used not in (None, ""):
        try:
            percent = float(used) / float(total) * 100
            lines.append("المستخدم: %s %s (%s%%)" % (fmt_num(used), unit, fmt_num(percent)))
        except (TypeError, ValueError, ZeroDivisionError):
            lines.append("المستخدم: %s %s" % (fmt_num(used), unit))
    if quota.get("renew"):
        lines.append("بداية الباقة: %s" % quota["renew"])
    if quota.get("expire"):
        lines.append("التجديد: %s" % quota["expire"])
    if result.get("balance"):
        lines.append("الرصيد: %s جنيه" % result["balance"])
    if not quota:
        lines.append("الباقة اتفتحت بس مفيش أرقام استهلاك مترجلة على الرقم ده.")
    else:
        lines.insert(0, "تم ✅")
    print("\n".join(lines))


def load_creds():
    try:
        with open(CREDS, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        if data.get("number") and data.get("password"):
            return data["number"], data["password"]
    except (IOError, ValueError):
        pass
    return None, None


def save_creds(number, password):
    try:
        with open(CREDS, "w", encoding="utf-8") as handle:
            json.dump({"number": number, "password": password}, handle)
        print("حفظت الرقم والباسورد في ملف %s جنب السكربت." % os.path.basename(CREDS))
    except IOError:
        pass


def main():
    number, password = load_creds()
    saved = bool(number)
    if not saved:
        number = normalize(ask("اكتب رقم الأرضي (زي 0223456789):"))
        if not number.isdigit() or len(number) < 8:
            raise Fail("الرقم مش شكله صح. لازم يبقى أرقام بس وبيبدأ بـ 02.")
        password = ask("اكتب باسورد my.te.eg:")
        if not password:
            raise Fail("من غير باسورد مش هعرف أدخل.")

    last_error = None
    for host in HOSTS:
        try:
            result = flow_besapp(host, number, password)
            show(result, number)
            # البوت مبيحفظش بيانات دخول في أي ملف — كل مرة بيسأل من جديد.
            print("مش بحفظ الباسورد في أي ملف — هسألك تاني المرة الجاية.")
            return
        except Fail as error:
            if error.fatal or error.network:
                raise
            last_error = error

    try:
        show(flow_old(number, password), number)
        return
    except Fail as error:
        if last_error is not None:
            raise last_error
        raise error


if __name__ == "__main__":
    try:
        main()
    except Fail as problem:
        print("مش هينفع: %s" % problem)
    except KeyboardInterrupt:
        print("اتوقف.")
    except Exception as problem:
        print("حصل خطأ مش متوقع: %s" % str(problem)[:200])
''',
    "orange_line": r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""باقة ورصيد خط أورنج مصر من واجهة تطبيق My Orange نفسه.

سكربت واحد بيشتغل لوحده، من غير أي ملفات مساعدة.
المسارات متجمّعة من مشروع karimawi/Klue العام على جيتهب
(crates/klue-core/src/carriers/orange.rs، آخر تحديث ديسمبر 2026)،
ومكتوب بالشكل اللي بوتك بيشغّل بيه السكربتات.

محتاج: رقم أورنج (010/011/012/015) وباسورد حساب My Orange
ناتج: الاسم، الباقة، الرصيد، آخر يوم للخط (لو كارت)، والباقات المتبقية.

تحذير مهم: أورنج ورا جدار حماية (F5) بيرفض أي عميل مش شبه التطبيق
بالحرف، فممكن يرفض الطلب من أول مرة. لو حصل ده السكربت هيقولك بصراحة،
ووقتها البوابة الرسمية أو التطبيق نفسه هما الطريق.

ملحوظة: ده قراءة بس. مفيش شراء ولا تفعيل ولا خصم رصيد.
"""

import json
import re
import sys

try:
    import requests
except Exception:
    print("محتاج مكتبة requests. شغّل الأمر: pip install requests")
    sys.exit(0)

TIMEOUT = 20
SERVICES = "https://services.orange.eg"
BACKEND = "https://backend.orange.eg"
APP_VERSION = "10.4.3"
APP_VERSION_CODE = "1043"
OS_VERSION = "14"
# بيانات القناة اللي تطبيق My Orange نفسه بيعتمدها. مش باسورد حساب حد.
CHANNEL_NAME = "MobinilAndMe"
CHANNEL_PASSWORD = "ig3yh*mk5l42@oj7QAR8yF"


class Fail(Exception):
    """خطأ بنعرضه بالعربي بدل ما السكربت يقع."""


def ask(text):
    try:
        return input(text + " ").strip()
    except EOFError:
        raise Fail("مفيش إدخال. شغّل السكربت من البوت واكتب البيانات.")


def normalize(number):
    digits = re.sub(r"\D", "", number or "")
    if digits.startswith("0020"):
        digits = digits[4:]
    elif digits.startswith("20") and len(digits) >= 11:
        digits = digits[2:]
    if digits and not digits.startswith("0") and len(digits) in (9, 10):
        digits = "0" + digits
    return digits


def blocked_hint():
    return ("أورنج رفضت الطلب بجدار الحماية بتاعها، وده بيحصل مع أي عميل "
            "مش شبه التطبيق بالحرف. جرّب تاني بعد نص ساعة من موبايلك على نت "
            "مصري، ولو رفض برضه استخدم التطبيق أو بوابة أورنج.")


def headers(token=None, lang_header=False):
    head = {
        "Content-Type": "application/json; charset=UTF-8",
        "Accept": "application/json",
        "appversion": APP_VERSION,
        "osversion": OS_VERSION,
        "isandroid": "true",
        "iseasylogin": "false",
        "User-Agent": "okhttp/4.9.2",
    }
    if token:
        head["token"] = token
    if lang_header:
        head["lang"] = "en"
    return head


def channel():
    return {"ChannelName": CHANNEL_NAME, "ChannelPassword": CHANNEL_PASSWORD}


def post(url, body, head, what):
    try:
        response = requests.post(url, data=json.dumps(body), headers=head, timeout=TIMEOUT)
    except requests.exceptions.Timeout:
        raise Fail("أورنج ماردّت على طلب %s. جرّب تاني بعد شوية." % what)
    except requests.exceptions.RequestException:
        raise Fail("مش قادر أوصل لسيرفر أورنج. اتأكد إن النت شغال والـ VPN مقفول.")

    text = response.text or ""
    if "<title>Request Rejected</title>" in text or "The requested URL was rejected" in text:
        raise Fail(blocked_hint())
    if response.status_code in (401, 403):
        raise Fail("أورنج رفضت طلب %s (كود %s). جرّب تدخل تاني." % (what, response.status_code))
    try:
        return json.loads(text)
    except Exception:
        raise Fail("رد أورنج في %s مش مفهوم (كود %s). يمكن الخدمة اتغيّرت." % (what, response.status_code))


def inner(data, key):
    """رد أورنج بيلفّ الناتج في مفتاح اسمه اسم الدالة."""
    if isinstance(data, dict) and isinstance(data.get(key), dict):
        return data[key]
    return data


def error_code(payload):
    try:
        return int(payload.get("ErrorCode"))
    except (TypeError, ValueError, AttributeError):
        return None


def error_text(payload):
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("ErrorDescription") or payload.get("ErrorMessage") or "").strip()


def sign_in(number, password):
    body = {
        "dialNumber": number,
        "password": password,
        "channel": {"ChannelName": CHANNEL_NAME, "ChannelPassword": CHANNEL_PASSWORD},
        "lang": "en-US",
        "isAndroid": True,
        "appVersion": APP_VERSION,
    }
    data = post(SERVICES + "/SignIn.svc/SignInUser", body, headers(), "الدخول")
    result = inner(data, "SignInUserResult")
    token = result.get("AccessToken")
    if not token:
        code = error_code(result)
        message = error_text(result)
        low = message.lower()
        if code == 9 or "password" in low or "invalid" in low or "incorrect" in low:
            raise Fail("الرقم أو الباسورد غلط.")
        if "too many" in low or "locked" in low or "exceeded" in low:
            raise Fail("أورنج قافلة الدخول مؤقتاً بعد محاولات كتير. استنى نص ساعة.")
        if code == 7 or "mobinil" in low:
            raise Fail("الرقم ده مش خط أورنج موبايل.")
        raise Fail("الدخول مكملش.%s" % (" " + message if message else ""))
    return token, result.get("UserData") or {}


def dial_info(token, number, password):
    body = {
        "channel": channel(),
        "CurrentVersion": APP_VERSION_CODE,
        "dial": number,
        "isCoin": True,
        "lang": "en",
        "password": password,
        "isEasyLogin": False,
    }
    data = post(BACKEND + "/api/V2/Account/GetDialInfo", body, headers(token), "بيانات الخط")
    code = error_code(data)
    if code not in (None, 0):
        if code == 7 or data.get("IsMobinil") is False:
            raise Fail("الرقم ده مش خط أورنج موبايل.")
        raise Fail("أورنج رفضت قراءة بيانات الخط.%s"
                   % (" " + error_text(data) if error_text(data) else ""))
    return {
        "rp_code": data.get("RpCode") or "",
        "service_class": str(data.get("ServiceClassID") or ""),
        "plan": data.get("PlanName") or "",
        "package": data.get("DialPackage") or "",
        "balance": data.get("Balance"),
        "expiry": data.get("ExpiryDate") or "",
    }


def buckets(token, number, password, line):
    """الباقات المفتوحة على الخط: الأساسية والإضافات."""
    body = {
        "channel": channel(),
        "lang": "en",
        "Dial": number,
        "Password": password,
        "IsEasyLogin": False,
        "dial": number,
        "rPCode": line["rp_code"],
        "serviceClassId": line["service_class"],
    }
    data = post(BACKEND + "/APIs/CoreAPIs/Internet/api/InternetConsumption/GetActivatedBuckets",
                body, headers(token, lang_header=True), "الباقات")
    rows = []

    def one(bucket):
        if not isinstance(bucket, dict):
            return None
        name = bucket.get("bucketName")
        if not name:
            return None
        return {
            "name": name,
            "remaining": bucket.get("remainingSize"),
            "total": bucket.get("bucketSize"),
            "unit": bucket.get("sizeUnit") or "",
            "ends": bucket.get("expiryDate") or bucket.get("renewalDate") or "",
        }

    main = one(data.get("mainBucket"))
    if main:
        rows.append(main)
    for key in ("addOnBuckets", "extensionBuckets", "bonusBuckets", "kartElKebirBuckets"):
        for bucket in data.get(key) or []:
            row = one(bucket)
            if row:
                rows.append(row)
    return rows


def fmt_num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if abs(number - round(number)) < 0.05:
        return str(int(round(number)))
    return ("%.2f" % number).rstrip("0").rstrip(".")


def fmt_date(text):
    text = str(text or "")
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", text)
    if match:
        return "%s/%s/%s" % (match.group(3), match.group(2), match.group(1))
    return text[:16]


def fmt_size(value, unit):
    """أورنج بترجّع الحجم بالبايت في الغالب، بنحوّله لميجا/جيجا."""
    unit = str(unit or "").lower()
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value), unit.upper()
    if unit in ("gb", "giga", "gigabyte"):
        return fmt_num(number), "جيجا"
    if unit in ("mb", "mega", "megabyte"):
        return fmt_num(number), "ميجا"
    if number >= 1024 ** 3:
        return fmt_num(number / (1024.0 ** 3)), "جيجا"
    if number >= 1024 ** 2:
        return fmt_num(number / (1024.0 ** 2)), "ميجا"
    if number >= 1024:
        return fmt_num(number / 1024.0), "كيلو"
    return fmt_num(number), "بايت"


def show(number, user, line, rows):
    lines = ["تم ✅", "الرقم: %s" % number]
    name = " ".join(x for x in [user.get("FirstName"), user.get("LastName")] if x).strip()
    if name:
        lines.append("الاسم: %s" % name)
    package = str(line["package"] or "").lower()
    if package in ("prepaid", "postpaid"):
        lines.append("نوع الخط: %s" % ("كارت (مدفوع مقدماً)" if package == "prepaid" else "فاتورة"))
    if line["plan"]:
        lines.append("الباقة: %s" % line["plan"])
    if line["balance"] is not None:
        lines.append("الرصيد: %s جنيه" % fmt_num(line["balance"]))
    if line["expiry"]:
        lines.append("الخط صالح لحد: %s" % fmt_date(line["expiry"]))

    if rows:
        lines.append("— الباقات —")
        for row in rows[:8]:
            size, unit = fmt_size(row["remaining"], row["unit"])
            total, total_unit = fmt_size(row["total"], row["unit"])
            unit = total_unit if total_unit in ("جيجا", "ميجا") else unit
            if row["total"]:
                text = "• %s: %s من %s %s" % (row["name"], size, total, unit)
            else:
                text = "• %s: %s %s" % (row["name"], size, unit)
            lines.append(text)
            if row["ends"]:
                lines.append("   لحد %s" % fmt_date(row["ends"]))
    print("\n".join(lines))


def main():
    number = normalize(ask("اكتب رقم أورنج (زي 01012345678):"))
    if not number.isdigit() or len(number) != 11 or not number.startswith("01"):
        raise Fail("الرقم مش شكله صح. لازم 11 رقم ويبدأ بـ 01.")
    password = ask("اكتب باسورد My Orange:")
    if not password:
        raise Fail("من غير باسورد مش هقدر أدخل.")

    token, user = sign_in(number, password)
    line = dial_info(token, number, password)
    try:
        rows = buckets(token, number, password, line)
    except Fail:
        rows = []
    show(number, user, line, rows)


if __name__ == "__main__":
    try:
        main()
    except Fail as problem:
        print("مش هينفع: %s" % problem)
    except KeyboardInterrupt:
        print("اتوقف.")
    except Exception as problem:
        print("حصل خطأ مش متوقع: %s" % str(problem)[:200])
''',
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


def _acc_edit(chat_id, message_id, text, keyboard):
    """تعديل رسالة من قسم الحساب.

    لو الرسالة صورة (كارت /start مثلًا) مش فيها نص يتعدّل، بنحاول نعدّل الكابشن،
    ولو ده فشل كمان بنبعت شاشة جديدة — عشان الزرار مايبقاش شكله ميّت.
    """
    params = {"chat_id": chat_id, "message_id": message_id, "text": text[:4000],
              "parse_mode": "HTML", "disable_web_page_preview": True}
    if keyboard:
        params["reply_markup"] = keyboard
    try:
        api("editMessageText", **params)
        return
    except Exception as exc:
        say("قسم الحساب editMessageText:", exc)
        if "not modified" in str(exc).lower():
            return
    caption = {"chat_id": chat_id, "message_id": message_id, "caption": text[:1000],
               "parse_mode": "HTML"}
    if keyboard:
        caption["reply_markup"] = keyboard
    try:
        api("editMessageCaption", **caption)
        return
    except Exception:
        pass
    try:
        send(chat_id, text, keyboard=keyboard, markdown_html=True)
    except Exception as exc:
        say("قسم الحساب send:", exc)


def _acc_answer(callback_query_id, text, show_alert):
    try:
        api("answerCallbackQuery", callback_query_id=callback_query_id,
            text=text or "", show_alert=bool(show_alert))
    except Exception as exc:
        say("قسم الحساب answerCallbackQuery:", exc)


def _acc_member(chat_id, user_id):
    try:
        return api("getChatMember", chat_id=chat_id, user_id=user_id)
    except Exception:
        return {}


def acc_pull():
    """بننزّل ملف قسم الحساب من الداتاسيت قبل ما القسم يقوم."""
    if not (HF_TOKEN and HF_REPO):
        return
    try:
        raw = hf_request(HF_FILES % (HF_REPO, HF_BRANCH, ACC_STATE_PATH))
        if not raw:
            return
        json.loads(raw.decode("utf-8"))      # نتأكد إنه JSON سليم قبل ما نكتبه
        with open(ACC_LOCAL, "wb") as fh:
            fh.write(raw)
    except Exception as exc:      # noqa: BLE001
        say("قسم الحساب pull:", exc)


def acc_watch(interval=60):
    """بنرفع ملف قسم الحساب على الداتاسيت لما يتغيّر، عشان مايضيعش مع ريستارت."""
    last = None
    while True:
        time.sleep(interval)
        try:
            with open(ACC_LOCAL, "rb") as fh:
                payload = fh.read()
        except OSError:
            continue
        if not payload or payload == last:
            continue
        try:
            commit_files([{"key": "file",
                           "value": {"path": ACC_STATE_PATH, "encoding": "base64",
                                     "content": base64.b64encode(payload).decode("ascii")}}],
                         "acc: users")
            last = payload
        except Exception as exc:      # noqa: BLE001
            say("قسم الحساب save:", exc)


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

BOT_ABOUT = ("بشغّل سكريبتات بايثون من الشات وبوريك النتيجة، ومعاها مساعد ذكي "
             "وقسم طالب وخدمات وإسلاميات.")
BOT_DESCRIPTION = ("ابعت ملف .py وهشغّله على السيرفر وأرجّعلك النتيجة هنا. "
                   "تقدر تحفظ سكريبت وتبقى ليه زرار تشغله في أي وقت. "
                   "وفيه كمان مساعد ذكي وقسم طالب وخدمات وإسلاميات.")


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
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHCAkIBgoJCAkMCwoMDxoRDw4ODx8WGBMaJSEnJiQhJCMpLjsyKSw4LCMkM0Y0OD0/"
    "QkNCKDFITUhATTtBQj//2wBDAQsMDA8NDx4RER4/KiQqPz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/Pz8/"
    "Pz8/Pz8/Pz//wgARCAOEAycDASIAAhEBAxEB/8QAGgAAAwEBAQEAAAAAAAAAAAAAAAECAwQFBv/EABgBAQEBAQEAAAAAAAAAAAAA"
    "AAABAgME/9oADAMBAAIQAxAAAAH5Mt5sOyWRgmAhsQ6Ot49OdFlyz1PTLCdcz55M9HFAUA4QwQwTGIYJhAMEMExiGCGAqBDBDBAx"
    "KkIYIaEMpDCRghqgAAJENUAAAAAACYACGAAANMGqDu4uvnvU15M6n0fG6bOo5yOVtaJgDQAVKMRSCXXTODu387bLtOfU6cq8yzz0"
    "125gwQ0MHCBiYxDFQxAYqGQDBDBDBMAAEMBMEMENCGUhiJMENCGqABDQAWAAACAAAEwTTAAAAaYxMe2DxrSUTUb83TZmAtNTFmar"
    "QxSbGQavBnQ+bSXuxjrzrmrpyjPtniFg105oHYhgAAwVMYmMQyExiGCZ0S856ukvj7ernZzbLM3fOzoOdHQcwdC5xd4yEWHZoeSe"
    "xB5J6PImKpaIYiTBJghlIAQ0ACCaoAAAAAAAAGgYAVMTWkyQgVlEhbTlYpLaJUJ2MAW2W8tTXZm8nfv5EpizeEqVIYiYKDBMYmEA"
    "NQGJ9fdl5nfXIdscr1GN0mykUQikqVISpCVIkpJJSJmkG/OjqyxJcI9NR5ptjYhqxDQJlIaENAAgmqAAAAAAAAAAFVy4u4mknKMR"
    "ZsgzqjLUhNWWglVKqXVy9eb0dHB2Y31+J7vhXOY1vKVFkjBMYhuEMUGCevqZcHoYcldfK3qDdWKmxOhZByjTBFElogtEqwgoIm4F"
    "NCTNzUzaIVSnRXIs0y7meeVNACICkNAmCARDVAAAAAAAABUg4p51mqmwANLiZdCUWRcqJ0sTmpZ7OXulPU4vR570+d+k+cuc1a3m"
    "VSpDZLGIYDLiPR6OOXq89VvI3ViooKKE25UmKmAJiyxDSIYnQAiTQpoEqklUiVUpKpVCpJDEvZz5a5cx3cQkyxACGqQxEAICgAAA"
    "AAAABiedKKitAIAoqGS52rscl50OhZ6cay9Xv8frxrv+c9zxtZyVrUzKKkoSSglnbLl6OXnFBXTBRQUUFFCoJWhqgFEyEMWRsltk"
    "lCSNEqkIpWQqRKqSFQQqSTNzUqpSVSDr4iVx288ZJliApACGqExEDEAAAAAANDzomkIBLFU1NAZ2nYbZa50miWqmz1fS870eW+bx"
    "/Z8feYnRWQUGZSpM74QcGsulW8uigtWDAbHKTSVFomnouRvUcxtmqBqA0EIFSiClUqhIVIgpWKaRM1JKaSQKlNJKpE9XKGuPVnm4"
    "AWCZSTBAWAIGAhoAAAGhzSAhAVc6Tmw7KQiLudJUwlNI1j0/S8/0ueuXyfW8usip1EqRBW9lPTy7l0r6ZLVhRQWrFToG3KUUqbYm"
    "2IoErDKOgjme6XhfRjNJsM51kgqbJmkEiQSVKdEmapEppJVKpVSkqpF08yNc+vmlgBBNUJgk0NAA1YAAANNZ0JggB0StOLiKTNLm"
    "86TAe+OsvqejwdvLXN5no+bqSrKhaQPvvxNZVK+vMtWFFDoodK1KGNtg3SptibcIoENkqglUictol5pSmqJZMMEmkkFYRSoTSTNI"
    "mbRE3KKaVkphKpE9vGxLr5JRMRDVCesuJoiANZQ0AAwM6Q0IBLUaqJksUBtU1nQ0x65bS+r1cXVx6c/B38esksqe7m1ueDArvydK"
    "x0rHRQ6VqUUFFK22FFCbYm3CKCSglULKoIjRHBHTyZ20iKJlLlTVKSxw0kplSmkJqSVSJTSJMslVIlSNXh2S8ZUoAUgITCkBYJoA"
    "Bg86SAQFm2T0zpS0CaN7nTGoYK9c9Y9Hv5O/j04OPv4dSB9Gpv4Hbx9eTpXvLoodKx2qHRSuilKLBuhUUJtibcS2CGEjCVSWZuDL"
    "g9DlzvA0iWVYmZaTNXNSrVma0RCoTMoszVohXNiTQpqUSpVLRHXy755uYFgmKikSUrEBYJoGGdCAQBo6zlNIQ5qDqc1jZQw3w6pf"
    "T7uPs464OTs5ax7l5vTPHSrvxdqiqVjpWO1Su1alqiqVDpUDbBtibIQxZGCTkE0KLkyy6OWaieUzrpXMk6ZwE2WSrVZJNJhVahJS"
    "TqCkkqpRTSqVUolSJVKl2cfRm4LXMC1LDV2TOuSIa1AAAM6Q0IA1rIirx1VRSOkZjdCofRh0Zvq9HP08d8fL0xpfz/ped6ODpXvL"
    "ubHSoq5tapWrtUO1Suih0qCihMIZlyL35ePzHscnBKdSy1NQmW9sNZa24kuJrnEqxc1qkydUmS1msy0kFFRQkJqbEmkSapRcokwl"
    "MJGjs5OnDNd4i1pijXELkTWoAABnTloQBs1EtsUqmps6mjnt1Nj6ubrzr1ejl6ed87fne54TVeng7mxuaLqaq7ztdLjRbqbldq7X"
    "c2jpOKMufOujmjTG+fTelyy65PPw9POzzq61HNXSkwvSZpZXCQ8dLBMWSlZm3SOdJrJaSkq1ZKpJE2rJVImaSTNKkmkSYSqVHTy9"
    "mbyAAgEDQTViGUAs0TSoA2U7Z0pmqQEdLmsad52V1c3bnXp65dHO8fj+98p25lzfbm3LqnIa1nZd5aLtrjst6RpK7TW3nkdXNz1z"
    "26kx1Ynmu5q26nRnCdOdda5xNsZm5bCWU1ZzaKLjSkNySIsrm5lUrHpg7NImrInRJCoslUiVSJTLEqlEqRKpE9PMy46uXNFSpAWA"
    "AJqwTM6FUCANNZU0qm4kA6LmsbVJmvTydudentlfNy/Oez43o405fXNCEolVpry9NXplrNa65aS66YzL05ef50d8YdOddu3N08+z"
    "ZU2mqlbVIVFoQ8gBFGNJUUjBaTZnwd/m6x3qJV1GpMzKa5t2KWayotI3BY0lQhISMSYkqpsSaEmhJo7OXq5c6EnSabImqQ1Y01nS"
    "TQAGueyzZtNZao6AMboAv0fO9HGvR1z2w+a4nPr4No1G0rCVFzfXxdK9OmWmd63lMt+flzRp2Y3m6a8XZNdfRjeOuzyqb0qdYVVJ"
    "TkQzrNZxvFY7fM7LnoyiRznz3O/EquNbipt1ITBVg6nWVNJJY7Mp1iyChIWk2S2JI1YpqRTSqVSiU0dORrm8zCk1SJNUAIJqaE0q"
    "ATQLzYoQXLXoB42wZXo+d6GNejpOWZ8s5fr4UJ2EOLEg1HplR6F8+mOlebMZFwzfEUvV6XL1466uHndaZ1Ltnl59no148We7XgVL"
    "7B5HRL3nPuuG+eSLmnn1m5jTWU7hPQGY6kiBsudIh3MjVgkWOXNggRDLENIk1ZM0iU0JNCmkLt4u2XkAlTTsQ1YgATJUqlUAmzgz"
    "VZSy0zek8bbmyvR8/sxr1eXTDM+cafs4MkscNXKGUNaS9OvO+fXhnfBGgQ0jsl7dSsdiks6rjWaZdemdaQby+XPfjWWjca9XF3S4"
    "8nocVnAtereOaculMrfTNTtk8b0ms7NYTsk1dmJqrMlrNkTUsjTsBq5JqaUtIpqRTSJTVJNQu3i7ZeUpSwwsE1YAAmpRNSyBZugz"
    "pmdotIpd3NY27iorr5PRzrs5uzzpPCQvXwcisbl3NCdhrlrNO1py7ZYdnPLygaxfo+f35vZUXjsZ6uXgOzI5XvgVxe/Gs+B6evQn"
    "metn1Y6cPRVNXx90SeZ0rm1KzBF0US81ZaVUapMHorJnRWTU3Yo1hIZVyDLFNK5mampTSKakSaFNIlVIdvF2S5LScbxA1gTVgiKb"
    "i5QFLIFmjdZssFV56y6tGdVU3F+j5/djfp+J7Pi3HjoXr4CaBostxVlTWMvfpy9vLtwZVpNc5c3nfbydk11XFZ6a9HN0Y3qm5rDm"
    "9CTz9d4rFb1BtpiSwWhtObLqwOfTomzPHbnMLztKKBNTZRKssU2UldznVPWYKLnNVJM1KSNWSqkU1Ik0JNC7OPsjmlE0xKwrNo4a"
    "p3FSiolzGVox5sO0TrnrF0GdvTO4v0vO9LG+/wAP2/EuPGTPVwSapCKqo0q8PT4sl7Pi+nz68T6uSaOfpzZruw6F1JM70359M76r"
    "5dM66TK1ca0YbW0z4bS1WjCjS5y5e3kERUsc++FnBty7XOzyuVCLKkdibqxOzWJYXIkWENEqoRDSSmqlORJqkmoXZx9kcSZKJzQI"
    "AFYaRrKTUyyMpu1KyLid8OiWwM6upqXT0PO9HGu7xfc8O48cZ6uExc1Lrpty64cm3n9nDNL0PM7sa3Kia5LQb64axsBNXplpndNE"
    "1tthcvXeFGua464vS4rl9B8PHZ6FeJ0np8a8uzv28juk7MtMzy+7g7rLdTnTVzZnWk3LWj1nNaTrMqlczNwKWrJm5RTU2TNIlVIk"
    "0SmhdvF2y8IEpNTYgAQWG2WkpNzLIym7JXOmcLfn6JdAedOk5dPT8z1Ma7PE9vxLjyEHq4JXVU5a3cVFcPdyLj1ct5vrZCzrGKg2"
    "25+iXWouajfDXN0ac29sdJd6yFfKug08H6DzrPIforWfOnt5NZUaNNOnh7ZelZkvBrz6V33w643vMlmt463NoNYJCyU4saBFNFkT"
    "cIpqSVU2KakSaJVSLt4u6XgVKUTmwTQmJDbHZSaUsgVdys2lSJ6Obpltqs6KTl29Ty/U576/D93wdc/Hqb9XC1pmpU0NqlbNTzs9"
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
    """كارت /start: سطرين بس، والباقي أزرار — مفيش لستة في النص."""
    return ("\U0001F916 <b>بوت سكريبتاتي</b>\n"
            "بشغّل سكريبتات بايثون اللي تبعتهم، وبوريك النتيجة هنا.")


def result_card(name, code, secs, body=None):
    """كارت النتيجة: سطر واحد، وتحته بس اللي ماوصلش الشات (ومقصوص).

    المخرجات العادية بتبان في الشات وقت التشغيل، فمفيش تكرار.
    والفشل بيبقى سطر واحد فيه سبب الخطأ، مش تریسباك.
    """
    ok = code == 0
    head = "%s <b>%s</b> · %sث" % ("\u2705" if ok else "\u274c",
                                   html.escape(script_name(name)), secs)
    if code == "timeout":
        head += " · \u23f1 وقف بعد %dث" % TIMEOUT
    elif code == "input_timeout":
        asked = last_question_line()
        head += " · \u23f1 مفيش رد" + (": %s" % html.escape(asked) if asked else "")
    elif code == "cancelled":
        head += " · \U0001F6D1 اتلغى"
    elif not ok:
        reason = failure_reason(code)
        if reason:
            head += " · " + html.escape(reason)
    rest = leftover_output()
    if rest:
        head += "\n<pre>" + html.escape(rest) + "</pre>"
    return head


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
    "qureo_full_solve": "كيرو كامل",
    "spx_solve": "الثقافة المالية",
    "tofas_solve": "توفاس",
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
             "qureo_full_solve": "\U0001F393", "spx_solve": "\U0001F4B0",
             "tofas_solve": "\U0001F4BB",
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
     "items": [{"script": "kero", "label": "\U0001F4D5 كيرو"},
               {"script": "Tofas", "label": "\U0001F680 توفاس"},
               {"script": "qureo_full_solve", "label": "\U0001F393 كيرو كامل"},
               {"script": "spx_solve", "label": "\U0001F4B0 الثقافة المالية"},
               {"script": "tofas_solve", "label": "\U0001F4BB توفاس"}]},
    {"key": "net", "label": "\U0001F310 النت المجاني",
     "items": [
         {"key": "etisalat", "label": "اتصالات",
          "scripts": ["etisalat", "my_etisalat", "del_accounts", "Twist_Music_Kemo_v4"]},
         {"key": "vodafone", "label": "فودافون",
          "scripts": ["vf_quota_check", "vf_line_report"]},
         {"key": "orange", "label": "اورنج", "scripts": ["orange_line"]},
         {"key": "we", "label": "we", "scripts": ["we_quota_check"]},
     ]},
]

BACK_BUTTON = {"text": "\u2b05 رجوع", "callback_data": "back:home"}
# قسم -> (نص الزرار, كولباك) لشاشة الملف اللي بتخص القسم ده
SECTION_ACCOUNT_SCREEN = {
    "platform": ("\U0001F9E9 كل المنصات", "acc_scr_platforms"),
    "net": ("\U0001F310 كل الخدمات", "acc_scr_services"),
}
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
    """قايمة البوت بشكل بوت الموبايل: كل قسم في صف، وبعده أزرار الحساب."""
    rows = [[{"text": section["label"], "callback_data": "sec:" + section["key"]}]
            for section in MENU]
    rows.append([ALL_BUTTON])
    rows.append([CONTACT_BUTTON])
    if admin:
        # «إضافة سكريبت» و«المستخدمين» للأدمن بس: مش بتتبني خالص لقايمة حد تاني
        rows.append([ADD_BUTTON])
        rows.append([{"text": "\U0001F465 المستخدمين", "callback_data": "usr:0"}])
    if acc_bridge is not None:
        rows.append([acc_bridge.account_button(),
                     {"text": "\U0001F381 دعوة الأصدقاء", "callback_data": "acc_scr_invite"}])
        rows.append([{"text": "\U0001F4D6 طريقة الاستخدام", "callback_data": "acc_scr_help"},
                     {"text": "\U0001F468‍\U0001F4BB المطور", "callback_data": "acc_scr_dev"}])
    if admin:
        # لوحة التحكم بتظهر لصاحب البوت/الأدمن بس — القايمة بتتبني لكل واحد لوحده
        rows.append([{"text": "\U0001F451 لوحة التحكم", "callback_data": "kpanel_home"}])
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
                buttons.append({"text": item.get("label") or script_label(name),
                                "callback_data": "run:" + name[:56]})
    rows = two_per_row(buttons)
    # شاشة الملف الخاصة بالقسم: المنصات جوّه قسم المنصة، والخدمات جوّه قسم الخدمات
    extra = SECTION_ACCOUNT_SCREEN.get(str(section.get("key") or ""))
    if extra and acc_bridge is not None and acc_bridge.ready():
        rows.append([{"text": extra[0], "callback_data": extra[1]}])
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


# ================== بوابة العضوية ==================
# صاحب البوت وأي حد في قائمة الصلاحيات بيدخلوا على طول.
# أي حد تاني: لازم يكون عضو في القناتين. مفيش دعوات ومفيش عدّاد بيمنع حد.

GATE_CHANNELS = [part.strip() for part in
                 re.split(r"[,\s]+", os.environ.get("GATE_CHANNELS") or "")
                 if part.strip()]
if not GATE_CHANNELS:
    GATE_CHANNELS = ["@xiIlfsu", "@Quero0000"]
GATE_STATE_PATH = "gate/state.json"
GATE_LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gate_state.json")

# ملف قسم الحساب والدعوات: محلي + نسخة على الداتاسيت عشان تعيش بعد الريستارت
ACC_STATE_PATH = "gate/acc_users.json"
ACC_LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "acc_users.json")
GATE_CACHE = 300        # ثانية قبل ما نسأل تيليجرام تاني على العضوية
GATE_ADMINS = {7210224752}
GATE_EXEMPT = {123679730}      # صاحب البوت: بيدخل من غير أي شرط
GATE = {"loaded": False, "users": {}, "allowed": [], "paid": [], "bot": "",
        "pending": {}}
GATE_MEMBERS = {}       # user_id -> {"ts": وقت الفحص, "states": {}, "reasons": {}}
AR_DIGITS = str.maketrans("0123456789", "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669")

CHECK_BUTTON = {"text": "\u2705 تحققت", "callback_data": "gate:check"}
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


def gate_exempt(user):
    """صاحب البوت أو الأدمن: بيعدّي من غير فحص عضوية."""
    uid = (user or {}).get("id") if isinstance(user, dict) else user
    try:
        uid = int(uid or 0)
    except (TypeError, ValueError):
        uid = 0
    if not uid:
        return False
    return uid in GATE_EXEMPT or gate_admin(user)


def gate_states(user_id, force=False):
    """حالة العضوية في كل قناة: (states, reasons, من الكاش؟).

    states[القناة] = True عضو / False مش عضو / None مش قادرين نقرا.
    """
    uid = int(user_id)
    now = int(time.time())
    cached = GATE_MEMBERS.get(uid)
    if not force and cached and now - int(cached.get("ts") or 0) < GATE_CACHE:
        states = dict(cached.get("states") or {})
        if set(states) == set(GATE_CHANNELS):
            return states, dict(cached.get("reasons") or {}), True
    states, reasons = {}, {}
    for channel in GATE_CHANNELS:
        try:
            info = api("getChatMember", chat_id=channel, user_id=uid) or {}
        except Exception as exc:      # noqa: BLE001
            states[channel] = None
            reasons[channel] = str(exc) or exc.__class__.__name__
            say("بوابة: فحص فشل | user=%s | %s | %s" % (uid, channel, reasons[channel]))
            continue
        status = str(info.get("status") or "").strip().lower()
        if status in ("creator", "administrator", "member"):
            states[channel] = True
        elif status == "restricted":
            states[channel] = bool(info.get("is_member"))
        else:
            states[channel] = False
    GATE_MEMBERS[uid] = {"ts": now, "states": dict(states), "reasons": dict(reasons)}
    return states, reasons, False


def gate_state_text(state, reason=""):
    """نص حالة القناة للوج."""
    if state is True:
        return "عضو"
    if state is False:
        return "مش عضو"
    return "مش معروف (%s)" % (reason or "مفيش رد من تيليجرام")


def gate_log(user_id, states, reasons, decision, where=""):
    """سطر واحد لكل فحص: الآيدي، حالة كل قناة، والقرار."""
    parts = ["%s=%s" % (channel, gate_state_text(states.get(channel),
                                                 reasons.get(channel, "")))
             for channel in GATE_CHANNELS]
    line = "بوابة: user=%s | %s | القرار=%s" % (user_id, " | ".join(parts), decision)
    if where:
        line += " | %s" % where
    say(line)


def gate_allowed_states(states):
    """عضو في كل القناتين؟"""
    return all(states.get(channel) is True for channel in GATE_CHANNELS)


def gate_channel_url(channel):
    name = str(channel or "").strip().lstrip("@")
    return "https://t.me/" + name


def gate_join_card():
    """شاشة الانضمام: القناتين بس، ومفيش أي حاجة تانية."""
    lines = ["\U0001F512 <b>لازم تشترك الأول</b>",
             "علشان البوت يشتغل، اشترك في القناتين دول:"]
    for channel in GATE_CHANNELS:
        lines.append("\u2022 %s" % channel)
    lines.append("بعد ما تشترك اضغط «\u2705 تحققت».")
    return "\n".join(lines)


def gate_join_keyboard():
    rows = [[{"text": "\U0001F4E3 " + channel, "url": gate_channel_url(channel)}]
            for channel in GATE_CHANNELS]
    rows.append([CHECK_BUTTON])
    return {"inline_keyboard": rows}


def gate_screen(chat_id, user_id=None):
    """بنسجّل السبب في اللوج لو مش عارفين العضوية، وبعدها شاشة الانضمام."""
    send(chat_id, gate_join_card(), keyboard=gate_join_keyboard(),
         markdown_html=True)


def membership_gate(chat_id, user, where="رسالة"):
    """بوابة العضوية: بتشتغل قبل أي هاندلر (رسالة، أمر، زرار، ملف، /start).

    مش عضو في القناتين -> شاشة الانضمام بس. ومش قادرين نقرا العضوية ->
    نفس الشاشة والسبب في اللوج. بترجع True لو منعت الرسالة.
    """
    user_id = (user or {}).get("id")
    if not user_id:
        return False
    if gate_exempt(user):
        say("بوابة: user=%s | استثناء صاحب البوت/الأدمن | القرار=مسموح | %s"
            % (user_id, where))
        return False
    states, reasons, cached = gate_states(user_id)
    allowed = gate_allowed_states(states)
    gate_log(user_id, states, reasons,
             ("مسموح" if allowed else "ممنوع") + (" (من الكاش)" if cached else ""),
             where)
    if allowed:
        return False
    gate_screen(chat_id, user_id)
    return True


def gate_open(user):
    """البوت فتح للمستخدم ده ولا لأ (من غير ما نبعت حاجة)."""
    if gate_exempt(user):
        return True
    user_id = (user or {}).get("id") if isinstance(user, dict) else user
    if not user_id:
        return False
    states, _reasons, _cached = gate_states(user_id)
    return gate_allowed_states(states)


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


def gate_check(chat_id, user):
    """زرار «تحققت»: بنسأل تيليجرام تاني، وندخّله لو بقى عضو في القناتين."""
    user_id = (user or {}).get("id")
    if not user_id:
        return
    if gate_exempt(user):
        say("بوابة: user=%s | استثناء صاحب البوت/الأدمن | القرار=مسموح | تحققت"
            % user_id)
        return gate_welcome(chat_id, user)
    states, reasons, _cached = gate_states(user_id, force=True)
    allowed = gate_allowed_states(states)
    gate_log(user_id, states, reasons, "مسموح" if allowed else "ممنوع", "تحققت")
    if allowed:
        return gate_welcome(chat_id, user)
    gate_screen(chat_id, user_id)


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
            [{"text": "\U0001F39B إظهار وإخفاء الأقسام", "callback_data": "adm:mh"}]]
    # لوحة قسم الحساب والأكواد (account_panel) بتتفتح من هنا
    if acc_bridge is not None and acc_bridge.ready():
        rows.append([{"text": "\U0001F464 لوحة الحساب والأكواد", "callback_data": "kpanel_home"}])
    rows.append([BACK_BUTTON])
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


# ================== قوائم الاختيارات كأزرار ==================
# لما السكريبت يطبع لستة اختيارات، بتتحوّل لأزرار تحت سطر واحد قصير،
# ومش بنبعت اللستة المرقّمة نفسها في الشات.

OPTION_MAX = 12           # أقصى عدد اختيارات في القائمة الواحدة
OPTION_LINE_MAX = 60      # أقصى طول لسطر الاختيار
OPTION_LABEL_MAX = 40     # أقصى طول لنص الزرار
OPTION_TWO_PER_ROW = 16   # لو نص الزرار قصير، بنحط اتنين في الصف
BOX_CHARS = "│┃║╭╮╰╯┌┐└┘├┤┬┴┼╔╗╚╝╠╣╦╩╬─═"
BOX_ONLY_RE = re.compile(r"^[\s" + re.escape(BOX_CHARS) + r"|_\-=]+$")
BOX_WRAP_RE = re.compile(r"^[\s│┃║|]+(.+?)[\s│┃║|]+$")
OPTION_NUMBER_RE = re.compile(r"^\[?\s*(\d{1,2})\s*[\)\].:\-]\s*(.+)$")
CHOICE_WORDS_RE = re.compile(r"(select|choose|choice|option|اختر|اختيار|اختار)", re.I)
SELECT_LINE_RE = re.compile(
    r"^\s*(select|choose|choice|option|prompt)\b[\s:\[\]\(\)0-9/|,.\-]{0,24}$"
    r"|^\s*(اختر|اختار|اختيار|القائمة)\s*[:：?؟]?\s*$", re.I)
CONTINUE_RE = re.compile(r"(اضغط|دوس|press)\s*(على)?\s*(enter|إدخال|انتر)", re.I)
NUMBER_RE = re.compile(r"\[\s*(\d{1,2})\s*\]|^\s*(\d{1,2})[.)\-]\s", re.M)


def numbered_options(prompt):
    """أرقام القائمة لو السكريبت طبع قائمة مرقّمة (زي 1 2 3 4)."""
    found = []
    for match in NUMBER_RE.finditer(prompt or ""):
        number = int(match.group(1) or match.group(2))
        if 1 <= number <= 10 and number not in found:
            found.append(number)
    return sorted(found) if len(found) >= 2 else []


def _option_line(raw):
    """سطر الاختيار من غير ألوان وإطار صندوق."""
    line = strip_ansi(raw or "")
    return line.strip().strip(BOX_CHARS).strip()


def _is_border(raw):
    """سطر رسم صندوق بس، مفيش كلام فيه."""
    line = strip_ansi(raw or "").strip()
    return bool(line) and bool(BOX_ONLY_RE.match(line))


def _block_options(block, allow_plain):
    """(اختيارات البلوك، سطور القائمة) أو ([], []) لو مش قائمة اختيارات."""
    lines = []
    for raw in (block or "").splitlines():
        if _is_border(raw):
            continue
        line = _option_line(raw)
        if line:
            lines.append(line)
    # سطر «Select:» أو «اختار:» في الآخر علامة على قائمة، مش اختيار
    while len(lines) > 2 and not OPTION_NUMBER_RE.match(lines[-1]):
        if SELECT_LINE_RE.match(lines[-1]) or lines[-1].endswith((":", "؟", "?")):
            lines = lines[:-1]
        else:
            break
    if len(lines) < 2 or len(lines) > OPTION_MAX:
        return [], []
    if any(len(line) > OPTION_LINE_MAX or "://" in line for line in lines):
        return [], []
    matches = [OPTION_NUMBER_RE.match(line) for line in lines]
    numbered = [match for match in matches if match]
    if len(numbered) >= 2:
        # الترقيم لازم يبدأ من أول سطر، أو بعد سطر/سطرين عنوان
        first = matches.index(numbered[0])
        run_end = first
        while run_end < len(matches) and matches[run_end]:
            run_end += 1
        tail = lines[run_end:]
        if first <= 2 and (not tail or all(line.endswith((":", "?", "؟"))
                                           for line in tail)):
            options = [(match.group(2).strip(), match.group(1))
                       for match in matches[first:run_end]]
            options = [(label, answer) for label, answer in options if label and answer]
            if len(options) >= 2:
                return options, lines[first:run_end]
        return [], []
    if not allow_plain:
        return [], []
    if len(lines) > 2 and CHOICE_WORDS_RE.search(lines[0]):
        lines = lines[1:]                      # سطر عنوان مش اختيار
    if len(lines) < 2:
        return [], []
    if any(line.endswith((":", "?", "؟")) for line in lines):
        return [], []
    if any("|" in line for line in lines):
        return [], []                          # سطور تقرير/تقدّم مش اختيارات
    options = [(line, str(index)) for index, line in enumerate(lines, 1)]
    return options, lines


def menu_options(prompt):
    """(اختيارات، سطور القائمة) من نص سؤال السكريبت."""
    text = strip_ansi(prompt or "")
    blocks = [block for block in re.split(r"\n\s*\n", text) if block.strip()]
    if not blocks:
        return [], []
    allow_plain = bool(CHOICE_WORDS_RE.search(text)) or bool(SELECT_LINE_RE.search(text))
    candidates = blocks[:-1] if len(blocks) > 1 else blocks
    for block in reversed(candidates):
        options, lines = _block_options(block, allow_plain)
        if options:
            return options, lines
    return [], []


def option_keyboard(options):
    """زرار لكل اختيار بنفس الترتيب، في شبكة نضيفة."""
    if not options:
        return None
    two = all(len(label) <= OPTION_TWO_PER_ROW for label, _ in options)
    rows, row = [], []
    for label, answer in options:
        shown = label if len(label) <= OPTION_LABEL_MAX else label[:OPTION_LABEL_MAX - 1] + "…"
        row.append({"text": shown, "callback_data": "ans:" + answer})
        if not two or len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return {"inline_keyboard": rows}


def answer_keyboard(prompt):
    """كيبورد السؤال: أزرار الاختيارات، أو متابعة، أو أرقام القائمة."""
    options, _lines = menu_options(prompt)
    keyboard = option_keyboard(options)
    if keyboard:
        keyboard["inline_keyboard"].append([BACK_BUTTON])
        return keyboard
    if CONTINUE_RE.search(strip_ansi(prompt or "")):
        return {"inline_keyboard": [[{"text": "\u25b6\ufe0f متابعة", "callback_data": "ans:"}],
                                    [BACK_BUTTON]]}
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
    rows.append([BACK_BUTTON])
    return {"inline_keyboard": rows}


def prompt_view(prompt):
    """(نص قصير، كيبورد) لسؤال السكريبت: سطر واحد بدل لستة مرقّمة."""
    options, drop = menu_options(prompt)
    dropped = set(tidy_line(line) for line in drop)
    keep = [line for line in tidy_lines(prompt) if line not in dropped]
    keyboard = answer_keyboard(prompt)
    if options:
        text = keep[-1][:140] if keep else "اختار من الأزرار \U0001F447"
    else:
        text = "\n".join(keep)[:350] or "السكريبت مستني ردك \U0001F447"
    return text, keyboard


def send_prompt(chat_id, prompt):
    """سؤال السكريبت بيتبعت مرة واحدة: سطر قصير + أزرار."""
    text, keyboard = prompt_view(prompt)
    return send(chat_id, text, keyboard=keyboard)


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


# ================== تنضيف شكل المخرجات ==================

CARD_OUTPUT_MAX = 600      # أقصى عدد حروف تظهر في كارت النتيجة
TRACEBACK_RE = re.compile(
    r"^\s*(Traceback \(most recent call last\):|File \"[^\"]*\", line \d+|"
    r"During handling of the above exception|The above exception)")
ERROR_LINE_RE = re.compile(
    r"^([A-Za-z_][\w.]*(?:Error|Exception)|SystemExit|KeyboardInterrupt|EOFError|"
    r"AssertionError)\b\s*:?\s*(.*)$")

# حالة التنضيف لكل تشغيل: السطور النضيفة، ونصها الأصلي (عشان نعرف
# الاختيارات المرقّمة)، وكام سطر منهم وصل الشات فعلاً.
TIDY = {"lines": [], "raw": [], "sent": 0, "tb": False, "error": ""}


def tidy_line(raw):
    """سطر واحد نضيف: من غير ألوان، ولا إطار صندوق، ولا ترقيم، ولا سطر «Select»."""
    line = strip_ansi(raw or "").replace("\t", "  ").rstrip()
    if not line.strip():
        return ""
    if line.strip() == ASK_MARK:
        return ""
    if BOX_ONLY_RE.match(line):
        return ""
    wrap = BOX_WRAP_RE.match(line)
    if wrap:
        line = wrap.group(1)
    line = line.strip().strip(BOX_CHARS).strip()
    if not line or SELECT_LINE_RE.match(line):
        return ""
    numbered = OPTION_NUMBER_RE.match(line)
    if numbered:
        line = numbered.group(2).strip()
    return line


def tidy_lines(text):
    """سطور نضيفة من نص كامل، من غير المتكرر ورا بعضه."""
    out = []
    for raw in (text or "").replace("\r\n", "\n").split("\n"):
        if "\r" in raw:
            pieces = [piece for piece in raw.split("\r") if piece.strip()]
            raw = pieces[-1] if pieces else ""
        line = tidy_line(raw)
        if not line or (out and out[-1] == line):
            continue
        out.append(line)
    return out


def _repeated_block(lines, raw):
    """بلوك كامل اتطبع مرتين ورا بعض: بنسيب نسخة واحدة."""
    count = len(lines)
    for size in range(min(40, count // 2), 1, -1):
        if lines[count - 2 * size:count - size] == lines[count - size:]:
            del lines[count - size:]
            del raw[count - size:]
            return True
    return False


def tidy_feed(raw):
    """بينضّف سطر جديد ويشيل المتكرر، ويرجّع السطر لو لازم يتعرض."""
    text = strip_ansi(raw or "")
    stripped = text.strip()
    if TIDY.get("tb"):
        if not stripped or text.startswith((" ", "\t")):
            return ""                          # سطر جوه الـ traceback
        TIDY["tb"] = False
        if ERROR_LINE_RE.match(stripped):
            TIDY["error"] = stripped[:200]     # آخر سطر خطأ: بيظهر في الكارت
            return ""
    if TRACEBACK_RE.match(stripped):
        TIDY["tb"] = True
        return ""
    line = tidy_line(text)
    if not line:
        return ""
    lines = TIDY["lines"]
    if lines and line == lines[-1]:
        return ""
    lines.append(line)
    TIDY["raw"].append(stripped)
    dropped = False
    while _repeated_block(lines, TIDY["raw"]):
        dropped = True
    if TIDY["sent"] > len(lines):
        TIDY["sent"] = len(lines)
    if dropped:
        return ""                              # البلوك المتكرر اتشال، مش بنبعته
    return line


def tidy_reset():
    """أول تشغيل جديد: بنصفّر السطور والعداد."""
    TIDY["lines"] = []
    TIDY["raw"] = []
    TIDY["sent"] = 0
    TIDY["tb"] = False
    TIDY["error"] = ""


def clean_output(text):
    """نسخة نضيفة من نص كامل (بنستخدمها في الأسئلة والملخصات)."""
    return "\n".join(tidy_lines(text))


def error_line(lines):
    """آخر سطر خطأ حقيقي في المخرجات (زي KeyError: 'x')، مش تریسباك."""
    for line in reversed(list(lines)):
        text = (line or "").strip()
        if not text or TRACEBACK_RE.match(text):
            continue
        if ERROR_LINE_RE.match(text):
            return text[:200]
    return ""


def failure_reason(code):
    """سبب الفشل في سطر واحد، من غير أي تریسباك."""
    err = (LAST.get("error") or "").strip()
    if err:
        return err[:160]
    return "فشل بكود %s" % code


def leftover_output():
    """المخرجات اللي ماوصلتش الشات، من غير التریسباك، ومقصوصة."""
    with LIVE_LOCK:
        sent = TIDY["sent"]
        lines = list(TIDY["lines"])
    rest = lines[sent:]
    has_tb = any(TRACEBACK_RE.match(line) for line in rest)
    err = (LAST.get("error") or "").strip()
    kept = []
    for line in rest:
        if TRACEBACK_RE.match(line):
            continue
        if has_tb and line.startswith("  "):
            continue
        if err and line.strip() == err:
            continue
        kept.append(line)
    text = "\n".join(kept).strip()
    if not text:
        return ""
    if len(text) > CARD_OUTPUT_MAX:
        text = text[:CARD_OUTPUT_MAX].rstrip() + "…"
    return text


# ================== البث الحيّ للمخرجات ==================

LIVE_INTERVAL = 5.0        # أقل مدة بين تحديثين لسطر الحالة (ثانية)
LIVE_BATCH_CHARS = 3000    # أقصى حجم للكتلة اللي بتتبعت مرة واحدة
LIVE_IDLE_SECONDS = 1.5    # هدوء السكريبت: بنبعت اللي متجمّع
LIVE_HOLD_LINES = 12       # بنمسك آخر كام سطر لحد ما نتأكد إنهم مش سؤال
LIVE_LOCK = threading.Lock()
LIVE = {"active": False, "call": None, "chat_id": None, "msg_id": None,
        "last": "", "at": 0.0, "started": 0.0, "partial": [],
        "last_output_at": 0.0, "thread": None}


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
    """بننضّف كل سطر أول ما ييجي، ونمسك آخر كام سطر (يمكن يطلعوا سؤال)."""
    if not text:
        return
    text = strip_ansi(text)
    with LIVE_LOCK:
        LIVE["last_output_at"] = time.time()
        for char in text:
            if char == "\n":
                tidy_feed("".join(LIVE["partial"]))
                LIVE["partial"] = []
            elif char == "\r":
                LIVE["partial"] = []          # شريط تقدّم بيكتب نفسه من الأول
            else:
                LIVE["partial"].append(char)


def live_progress_text():
    """سطر حالة واحد قصير، بيتعدّل في مكانه، وبيتمسح في آخر التشغيل."""
    started = LIVE.get("started") or 0.0
    secs = int(time.time() - started) if started else 0
    if secs >= 3:
        return "⏳ شغّال… %dث" % secs
    return "⏳ شغّال…"


def live_send_lines(lines):
    """بيبعت سطور كاملة في كتل قريبة من 3000 حرف، ويحسب اللي وصل الشات."""
    if not lines:
        return
    parts, current = [], ""
    for line in lines:
        piece = line + "\n"
        while len(piece) > 3800:
            if current:
                parts.append(current)
                current = ""
            parts.append(piece[:3800])
            piece = piece[3800:]
        if current and len(current) + len(piece) > LIVE_BATCH_CHARS:
            parts.append(current)
            current = ""
        current += piece
    if current:
        parts.append(current)
    for part in parts:
        try:
            LIVE["call"]("sendMessage", {"chat_id": LIVE["chat_id"],
                                         "text": part[:3800],
                                         "disable_web_page_preview": True})
            TIDY["sent"] += part.count("\n")
        except Exception:
            pass


def live_tick(force=False):
    """بيبعت السطور اللي عدّت، وبيسيب آخر كام سطر عشان السؤال."""
    if not LIVE["active"]:
        return
    now = time.time()
    batch = []
    with LIVE_LOCK:
        partial = "".join(LIVE["partial"])
        last_out = LIVE.get("last_output_at") or 0.0
        idle = bool(last_out) and now - last_out >= LIVE_IDLE_SECONDS and not partial
        unsent = TIDY["lines"][TIDY["sent"]:]
        if idle or force:
            batch = list(unsent)
            if partial:
                clean = tidy_feed(partial)
                LIVE["partial"] = []
                if clean:
                    batch.append(clean)
        elif len(unsent) > LIVE_HOLD_LINES:
            batch = unsent[:len(unsent) - LIVE_HOLD_LINES]
    if batch:
        live_send_lines(batch)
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
    """سطر حالة واحد بيتعدّل، والمخرجات بتتبعت سطور نضيفة."""
    tidy_reset()
    LIVE.update({"active": True, "call": call, "chat_id": chat_id,
                 "msg_id": None, "last": "", "at": 0.0, "started": time.time(),
                 "partial": [], "last_output_at": 0.0})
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


def live_take_question():
    """سطور السؤال اللي لسه ماوصلتش الشات (بنشيلها قبل ما تتبعت لوحدها)."""
    with LIVE_LOCK:
        partial = "".join(LIVE["partial"]).rstrip()
        LIVE["partial"] = []
        if partial:
            tidy_feed(partial)
        sent = TIDY["sent"]
        lines = TIDY["raw"][sent:]             # النص الأصلي: فيه الترقيم
        TIDY["sent"] = len(TIDY["lines"])      # السؤال بيتبعت رسالة لوحده
    return lines


def live_stop():
    """بنبعت اللي فاضل، ونمسح سطر الحالة، وبعدها تيجي بطاقة النتيجة."""
    LIVE["active"] = False
    thread = LIVE["thread"]
    if thread is not None:
        thread.join(timeout=1.5)
    batch = []
    with LIVE_LOCK:
        partial = "".join(LIVE["partial"]).rstrip()
        LIVE["partial"] = []
        if partial:
            tidy_feed(partial)
        batch = TIDY["lines"][TIDY["sent"]:]
    if batch:
        live_send_lines(batch)
    chat_id, msg_id, call = LIVE["chat_id"], LIVE["msg_id"], LIVE["call"]
    LIVE.update({"msg_id": None, "thread": None, "call": None, "chat_id": None,
                 "partial": []})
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

# websocket-client بيتركّب باسم موديول websocket، وباكدج قديمة اسمها websocket
# (من غير WebSocketApp) بتغطي عليه لو اتحطت في نفس المكان. والبيلد على Render
# ممكن يبقى كاش قديم، فبنفحص بنفسنا ونصلّح قبل ما أي سكريبت فيه websocket يشتغل.
WEBSOCKET_PIN = "websocket-client==1.9.2"
WEBSOCKET_TARGET = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".pydeps")


def websocket_status():
    """(شغالة؟، وصف سريع للموديول اللي اتحمّل فعلاً)."""
    try:
        import websocket as ws_mod
    except Exception as exc:
        return False, "import فشل: %r" % (exc,)
    ok = hasattr(ws_mod, "WebSocketApp")
    return ok, "نسخة %s | %s" % (getattr(ws_mod, "__version__", "?"),
                                 getattr(ws_mod, "__file__", "?"))


def _pip_run(args, timeout=180):
    """pip بصيغة آمنة، وبيرجّع (كود الخروج، آخر سطرين من المخرجات)."""
    try:
        done = subprocess.run(
            [sys.executable, "-m", "pip", "--disable-pip-version-check"] + args,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=timeout, check=False)
        tail = " / ".join((done.stdout or "").strip().splitlines()[-2:])
        return done.returncode, tail
    except Exception as exc:
        return 1, str(exc)


def _forget_websocket():
    for name in [n for n in list(sys.modules)
                 if n == "websocket" or n.startswith("websocket.")]:
        sys.modules.pop(name, None)
    try:
        importlib.invalidate_caches()
    except Exception:
        pass


def _pip_ready():
    """يتأكد إن pip متاح، ولو مش متاح بيجرّب ensurepip مرة واحدة."""
    if _pip_run(["--version"], timeout=60)[0] == 0:
        return True
    try:
        subprocess.run([sys.executable, "-m", "ensurepip", "--upgrade"],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=180, check=False)
    except Exception:
        pass
    return _pip_run(["--version"], timeout=60)[0] == 0


def ensure_websocket_client():
    """بيضمن إن websocket-client شغالة، وبيشيل مكتبة websocket القديمة لو موجودة."""
    ok, info = websocket_status()
    if ok:
        return True
    say("websocket-client مش مظبوطة:", info)
    if not _pip_ready():
        say("pip مش متاح، فمش هعرف أصلّح websocket-client أوتوماتيك.")
        return False
    # المكتبة القديمة بتكتب فوق ملفات websocket-client، فلازم نشيل الاتنين
    # وبعدها نعيد التثبيت بالإجبار عشان الملفات ترجع تاني.
    _pip_run(["uninstall", "-y", "websocket"], timeout=90)
    _pip_run(["uninstall", "-y", "websocket-client"], timeout=90)
    _forget_websocket()
    if websocket_status()[0]:
        say("اتصلحت بعد شيل مكتبة websocket القديمة.")
        return True
    _pip_run(["install", "--upgrade", "--no-cache-dir", "--force-reinstall",
              WEBSOCKET_PIN])
    _forget_websocket()
    ok, info = websocket_status()
    if ok:
        say("websocket-client اتثبتت:", info)
        return True
    _pip_run(["install", "--upgrade", "--no-cache-dir", "--force-reinstall",
              "--target", WEBSOCKET_TARGET, WEBSOCKET_PIN])
    if WEBSOCKET_TARGET not in sys.path:
        sys.path.insert(0, WEBSOCKET_TARGET)
    _forget_websocket()
    ok, info = websocket_status()
    say("تثبيت websocket-client في مجلد خاص:",
        "نجح" if ok else "فشل", "|", info)
    return ok


def script_env():
    """بيئة تشغيل السكريبت: من غير توكنات، ومعاها مجلد المكتبات اللي صلّحناها."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("TELEGRAM_BOT_TOKEN", "HF_TOKEN", "WEBHOOK_SECRET")}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    if os.path.isdir(WEBSOCKET_TARGET):
        env["PYTHONPATH"] = os.pathsep.join(
            [WEBSOCKET_TARGET] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    return env


def websocket_selftest():
    """نفس فحص سكريبت اتصالات، بس في عملية منفصلة زي التشغيل الحقيقي."""
    code = ("import websocket\n"
            "assert hasattr(websocket, 'WebSocketApp'), 'WebSocketApp مش موجود'\n"
            "print('websocket ok', getattr(websocket, '__version__', '?'))\n")
    try:
        done = subprocess.run([sys.executable, "-c", code],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, timeout=60, check=False, env=script_env())
        lines = (done.stdout or "").strip().splitlines()
        last = lines[-1] if lines else "مفيش مخرج"
        say("فحص websocket-client في عملية منفصلة:", last, "| كود", done.returncode)
        return done.returncode == 0, last
    except Exception as exc:
        say("فحص websocket-client فشل:", exc)
        return False, str(exc)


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
    if "websocket" in modules and not websocket_status()[0]:
        # مكتبة websocket القديمة أو بيلد قديم: بنصلّح قبل ما السكريبت يشتغل
        ensure_websocket_client()
        _forget_websocket()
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

    env = script_env()

    proc = subprocess.Popen(
        [sys.executable, "-u", boot_path, script_path],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, bufsize=0,
        env=env, cwd=tmpdir)
    proc.stdin = io.TextIOWrapper(proc.stdin, encoding="utf-8", newline="\n")
    output = io.TextIOWrapper(proc.stdout, encoding="utf-8",
                              errors="replace", newline="")
    SESSION["proc"] = proc
    SESSION["deadline"] = time.time() + SCRIPT_TIMEOUTS.get(name, TIMEOUT)
    SESSION["killed"] = None
    threading.Thread(target=_watch, args=(proc,), daemon=True).start()

    live_start(lambda method, params: api(method, **params), chat_id)
    try:
        for segment, ended in stream_output(output):
            live_push(segment)
            if ended and segment.strip() == ASK_MARK:
                prompt = "\n".join(live_take_question()).strip()
                LAST_QUESTION["text"] = prompt
                send_prompt(chat_id, prompt)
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
                SESSION["deadline"] = time.time() + SCRIPT_TIMEOUTS.get(name, TIMEOUT)
                continue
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
    # المخرجات النضيفة هي نفسها اللي اتبعتت للشات، فالكارت مش بيكرّرها
    body = "\n".join(TIDY["lines"])
    LAST["error"] = ((TIDY.get("error") or error_line(TIDY["lines"]))
                     if code != 0 else "")
    return code, body, ""


# ================== الأوامر ==================

def cmd_help(chat_id):
    send_with_scripts(chat_id,
                      "\U0001F4DA <b>السكريبتات</b>\n"
                      "ابعت ملف .py وهشغّله على طول وارجّعلك النتيجة.\n"
                      "لو عايز تحفظه: ابعت الملف والكابشن فيه الاسم.\n"
                      "لو السكريبت سأل (input) هيسألك هنا، ابعت الرد عادي.\n"
                      "/cancel يوقف التشغيل.\n"
                      "/save اسم + الكود تحته\n"
                      "/list  /run اسم  /del اسم  /last\n\n"
                      "\U0001F916 <b>المساعد الذكي</b> — اكتب سؤالك عادي "
                      "وأنا أشرح وأوضح لك بالعامية.\n"
                      "\U0001F393 <b>قسم الطالب</b> — امتحانات تدريبية، تلخيص محاضرات، "
                      "تفريغ صوت، حاسبة مجموع وجدول مذاكرة.\n"
                      "\U0001F9F0 <b>خدمات أخرى</b> — طقس، عملات، ترجمة، ويكيبيديا، "
                      "قرآن وأذكار، QR، صور AI وغيرهم كتير.\n"
                      "\U0001F54C <b>إسلاميات</b> — آية قرآنية، أذكار، مواقيت الصلاة، "
                      "استماع للقرآن، وعداد رمضان.")


def cmd_list(chat_id, hide=None):
    """لستة السكريبتات: سطر واحد، والأسماء على الأزرار مش في النص."""
    names = [name for name in list_scripts() if not hide or name not in hide]
    if not names:
        return send_with_scripts(chat_id, "مفيش سكريبتات لسه.")
    send_with_scripts(chat_id, "عندك %d سكريبت. دوس على الاسم تشغّله \U0001F447"
                      % len(names))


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
    if raw[:5] == b"%PDF-" or (doc.get("mime_type") or "") == "application/pdf":
        return send_with_scripts(
            chat_id, "ده ملف PDF مش سكريبت. عايز تلخصه؟ افتح قسم الطالب ← "
                      "\U0001F4DA تلخيص محاضرات.")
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


def acc_gate_guard(chat_id, user_id=None):
    """بوابة الاشتراك على التشغيل: اللي مش مشترك في القنوات مايشغّلش حاجة.

    الأدمن وصاحب البوت بيمرّوا على طول (من جوه الملف نفسه).
    """
    if acc_bridge is None or not acc_bridge.ready():
        return True
    uid = user_id or chat_id
    block = acc_bridge.gate_block(uid)
    if not block:
        return True
    try:
        send(chat_id, block["text"], keyboard=block.get("markup"), markdown_html=True)
    except Exception as exc:      # noqa: BLE001
        say("بوابة التشغيل:", exc)
    return False


def platform_scripts():
    """أسماء سكريبتات قسم «🧩 المنصة» بس — هي اللي بتستهلك محاولات."""
    section = find_section("platform") or {}
    return {str(item.get("script")) for item in (section.get("items") or [])
            if item.get("script")}


def acc_run_guard(chat_id, name, user_id=None):
    """بيخصم محاولة قبل تشغيل سكريبت من قسم المنصة بس.

    باقي الأقسام (النت المجاني وغيرها) بتشتغل مجانًا وما بتلمسش الرصيد.
    الأدمن والمالك مش بيتخصم منهم.
    """
    if acc_bridge is None or not acc_bridge.ready():
        return True
    if str(name) not in platform_scripts():
        return True
    uid = user_id or chat_id
    if is_admin(uid):
        return True
    state = acc_bridge.run_permission(uid)
    if state == "ok":
        return True
    if state == "maintenance":
        send(chat_id, "\U0001F6E0 البوت في صيانة دلوقتي، جرّب بعد شوية.")
    elif state == "banned":
        send(chat_id, "\U0001F6AB حسابك محظور. كلّم الأدمن.")
    else:
        send(chat_id, "\U0001F3AB مفيش محاولات عندك.\n"
                      "فعّل كود من «\U0001F464 حسابي ← \U0001F3AB تفعيل كود»\n"
                      "أو اعزم صاحبك من «\U0001F464 حسابي ← \U0001F381 دعوة الأصدقاء» — "
                      "كل واحد يفعّل بيجيبلك محاولة.")
    return False


def run_source(chat_id, name, source):
    """يشغّل كود جاهز ويبعت النتيجة بنفس شكل /run."""
    global RUNNING
    if RUNNING:
        return send(chat_id, "فيه سكريبت شغال دلوقتي. استنى يخلص أو ابعت /cancel.")
    if not acc_gate_guard(chat_id):
        return
    if not acc_run_guard(chat_id, name):
        return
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

    if code == 0 and str(name) in platform_scripts() \
            and acc_bridge is not None and acc_bridge.ready():
        try:
            acc_bridge.note_task_done(chat_id)
        except Exception as exc:      # noqa: BLE001
            say("عدّاد المهام:", exc)

    # كارت الإثبات: للسكريبتات اللي ليها قناة إثباتات، ولما الشغل يخلص كامل
    if code == 0 and name in PROOF_SCRIPTS and acc_bridge is not None and acc_bridge.ready():
        try:
            acc_bridge.post_run_proof(name, chat_id, body, secs)
        except Exception as exc:      # noqa: BLE001
            say("كارت الإثبات:", exc)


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
    data = (cb.get("data") or "").strip()
    # أزرار قسم الحساب بتجاوب بنفسها (بتطّلع تنبيهات)، فمش بنسبقها
    acc_own = acc_bridge is not None and acc_bridge.is_own_callback(data)
    if cb_id and not acc_own:
        try:
            api("answerCallbackQuery", callback_query_id=cb_id)
        except Exception as exc:
            say("answerCallbackQuery:", exc)
    message = cb.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id") or OWNER_ID or user_id
    message_id = message.get("message_id")
    admin = is_admin(user_id)
    remember_user(user)
    # زرار «تحققت» بيفحص من جديد، فبييجي قبل البوابة عشان اللي اشترك للتو يعدّي
    if data == "gate:check":
        return gate_check(chat_id, user)
    # ===== بوابة العضوية: قبل أي زرار =====
    if membership_gate(chat_id, user, "زرار " + (data[:24] or "-")):
        return
    # ===== ميدو: أزرار الأقسام الجديدة + إظهار/إخفاء الأقسام للأدمن =====
    if mido_callback(data, chat_id, user_id, message_id, admin, user):
        return
    # ===== قسم الحساب والدعوات: أزرار acc_* و kpanel_* =====
    if acc_own:
        try:
            acc_bridge.handle_callback(cb)
        except Exception as exc:      # noqa: BLE001
            say("قسم الحساب زرار:", exc)
        return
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

    def show(keyboard, text=None):
        """بيغيّر الشاشة كلها: النص والأزرار، مش الأزرار بس."""
        if message_id:
            try:
                if text:
                    return api("editMessageText", chat_id=chat_id,
                               message_id=message_id, text=text[:4000],
                               reply_markup=keyboard, parse_mode="HTML",
                               disable_web_page_preview=True)
                return api("editMessageReplyMarkup", chat_id=chat_id,
                           message_id=message_id, reply_markup=keyboard)
            except Exception as exc:
                say("تعديل الشاشة:", exc)
        return send(chat_id, text or "اختار من القائمة:", keyboard=keyboard,
                    markdown_html=bool(text))

    if data == "noop":
        return
    # ===== زر «🏠 الرئيسية» اللي جوه قسم الحساب: بيرجع لكارت البوت =====
    if data == "menu":
        return send(chat_id, start_card(), keyboard=home_keyboard(admin), markdown_html=True)
    if data.startswith("soon:"):
        return send(chat_id, SOON_TEXT)
    if data.startswith("sec:"):
        section = find_section(data[4:])
        if section is None:
            return
        if section.get("key") == PAY_SECTION and pay_guard(chat_id, user):
            return
        return show(section_keyboard(section),
                    "<b>%s</b>\nاختار اللي عايزه من تحت:\n" % section.get("label"))
    if data.startswith("op:"):
        item = find_operator(data[3:])
        if item is None:
            return
        names = operator_scripts(item, list_scripts())
        title = item.get("label") or item.get("key") or "الخدمة"
        if not names and not (INFO_BUTTONS.get(item.get("key") or "")):
            return show(home_keyboard(admin),
                        "<b>%s</b>\nالخدمة دي لسه مفيهاش سكريبتات متظبطة.\n"
                        "اختار قسم تاني من تحت:" % title)
        return show(operator_keyboard(item),
                    "<b>%s</b>\n%s\n" % (title, "اختار السكريبت اللي عايزه:" if names
                                         else "اختار من تحت:"))
    if data.startswith("back:"):
        if SESSION.get("waiting"):
            cancel_run(chat_id)
        return show(home_keyboard(admin), start_card())
    if data.startswith("all:"):
        try:
            page = int(data[4:])
        except ValueError:
            page = 0
        return show(scripts_keyboard(page, hide=pay_hidden(user)),
                    "<b>\U0001F4DA كل السكريبتات</b>\nدوس على الاسم يشغّل:")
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

    # ===== بوابة العضوية: قبل أي هاندلر (رسالة، أمر، ملف، /start) =====
    if membership_gate(chat_id, user, "رسالة"):
        return

    # ===== قسم الحساب والدعوات: أوامره =====
    if acc_bridge is not None and acc_bridge.ready() and text.startswith("/"):
        handler = acc_bridge.command_handler(text)
        if handler is not None:
            try:
                acc_bridge.handle_command(msg, handler)
            except Exception as exc:      # noqa: BLE001
                say("قسم الحساب:", exc)
            return
    # فيه سؤال من السكريبت مستني رد: الرسالة دي هي الإجابة
    if SESSION["active"] and SESSION["waiting"] and chat_id == SESSION["chat_id"]:
        low = text.lower()
        if low in ("/cancel", "/stop", "الغاء", "إلغاء", "الغي"):
            return cancel_run(chat_id)
        if not text:
            return send(chat_id, "مستني رد على السؤال. ابعت /cancel لو عايز تلغي.")
        SESSION["answer"] = text
        # سؤال باسورد؟ بنمسح رسالة الباسورد من الشات عشان ما تفضلش متسجلة
        question = (LAST_QUESTION.get("text") or "").lower()
        if any(word in question for word in ("باسورد", "password", "pass")):
            try:
                api("deleteMessage", chat_id=chat_id, message_id=msg.get("message_id"))
            except Exception as exc:      # noqa: BLE001
                say("مسح رسالة الباسورد:", exc)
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


    # ===== ميدو: ملف لخدمة شغالة، أو رد على سؤال، أو كلام للمساعد الذكي =====
    # قسم الحساب بياخد النص الأول لو هو مستني رد (كود تفعيل مثلًا)
    if text and acc_bridge is not None and acc_bridge.ready():
        try:
            if acc_bridge.handle_text(msg):
                return
        except Exception as exc:      # noqa: BLE001
            say("قسم الحساب نص:", exc)
    if mido_file(msg, chat_id, user_id):
        return
    if text and mido_message(msg, chat_id, user, text, admin):
        return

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
        # قسم الحساب: تسجيل الدخول وربط لينك الدعوة لو جاي من ref_...
        if acc_bridge is not None and acc_bridge.ready():
            try:
                acc_bridge.on_start(msg)
            except Exception as exc:      # noqa: BLE001
                say("قسم الحساب start:", exc)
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
    elif cmd == "/menu":
        send(chat_id, start_card(), keyboard=home_keyboard(admin), markdown_html=True)
    elif cmd == "/prooftest":
        if not admin:
            return send(chat_id, "الأدمن بس.")
        if acc_bridge is None or not acc_bridge.ready():
            return send(chat_id, "قسم الحساب مش متاح.")
        result = acc_bridge.post_test_proof()
        say("prooftest:", result)
        if result.get("ok"):
            return send(chat_id, "✅ كارت تجريبي اتبعت على %s" % result.get("channel"))
        return send(chat_id, "❌ الكارت ماتبعتش: %s" % (result.get("error") or "مش معروف"))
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


# ==================================================================
# ميدو: المساعد الذكي + قسم الطالب + الخدمات + إسلاميات
# ==================================================================
# كل اللي تحت ده منقول من بوت ميدو (mido_core.py) بنفس نصه العربي، ومربوط
# على نفس عميل تيليجرام ونفس مشغّل السكريبتات اللي فوق. مفيش عميل تاني،
# ومفيش مشغّل تاني، ومفيش لوحة أدمن تانية.
#
# الأزرار بتاعة ميدو: menu / stu / svc / isl / quiz / svc_* / stu_* / flash_show
# / pdf_summary / transcribe / cancel_state / imgpdf_done، وكلها بتتوجّه من
# mido_callback تحت. مفتاح المساعد الذكي: GEMINI_API_KEY (وGEMINI_API_KEY_2 اختياري).

import base64
import html
import io
import json
import math
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib


def _btn(text, data=None, url=None):
    button = {"text": text}
    if data is not None:
        button["callback_data"] = data
    if url is not None:
        button["url"] = url
    return button


AI_MSG = "\n".join([
    "🤖 <b>مساعد ذكي</b>",
    "بفتكر آخر جزء من محادثتك لمدة لحد 24 ساعة من آخر رسالة، وزر محادثة جديدة بيمسح السياق ده.",
    "",
    "دي نفس المحادثة دي 🙂 اكتب أي سؤال على طول وأنا هجاوبك.",
    "أقدر كمان أشرحلك دروس، أترجملك، ألخصلك، وأنسقلك أكواد.",
    "جرب مثلًا: «اشرحلي الجاذبية ببساطة» أو «راجع الكود ده».",
])

QUIZ_ASK = "\n".join([
    "📝 <b>امتحانات تدريبية وحلولها</b>",
    "",
    "قولي المادة أو الموضوع اللي عايز تتدرب عليه.",
    "مثال: «رياضيات تفاضل» أو «تاريخ الحملة الفرنسية».",
    "",
    "هعملك ٥ أسئلة اختيار من متعدد بإجاباتها وشرحها 💪",
])

SVC_MENU_MSG = "\n".join([
    "🧰 <b>خدمات أخرى</b>",
    "",
    "اختار الخدمة اللي تحبها 👇",
])

AZKAR_MSG = "\n".join([
    "📿 <b>أذكار</b>",
    "",
    "🌅 <b>أذكار الصباح</b>",
    "• أصبحنا وأصبح الملك لله، والحمد لله، لا إله إلا الله وحده لا شريك له.",
    "• اللهم بك أصبحنا وبك أمسينا وبك نحيا وبك نموت وإليك النشور.",
    "• سبحان الله وبحمده (١٠٠ مرة).",
    "",
    "🌙 <b>أذكار المساء</b>",
    "• أمسينا وأمسى الملك لله، والحمد لله، لا إله إلا الله وحده لا شريك له.",
    "• اللهم بك أمسينا وبك أصبحنا وبك نحيا وبك نموت وإليك المصير.",
    "• أعوذ بكلمات الله التامات من شر ما خلق (٣ مرات).",
    "",
    "تقبل الله منا ومنك 🤲",
])

HID_MSG = ("🗑 <b>إدارة الأقسام والخدمات</b>\n\n✅ = ظاهر · 🚫 = مخفي\n"
           "دوس على أي عنصر عشان تشيله أو ترجعه. الإزالة بتخفيه من قوائم كل المستخدمين، "
           "وتقدر ترجعه في أي وقت من هنا.")


SERVICE_PROMPTS = {
    "weather": "🌤 <b>حالة الطقس</b>\n\nابعت اسم المدينة (عربي أو إنجليزي):",
    "wiki": "📖 <b>ويكيبيديا</b>\n\nابعت اللي عايز تدور عليه:",
    "tr": "🌐 <b>ترجمة</b>\n\nابعت النص اللي عايز تترجمه.\nالعربي بيترجم للإنجليزي والعكس تلقائيًا:",
    "short": "🔗 <b>اختصار رابط</b>\n\nابعت الرابط الطويل:",
    "qr": "🔳 <b>إنشاء QR</b>\n\nابعت النص أو الرابط اللي عايزه في الكود:",
    "age": "🧮 <b>حساب العمر</b>\n\nابعت تاريخ ميلادك بالشكل ده: ١٥/٦/٢٠٠٧ أو 2007-06-15",
    "wa": "📱 <b>رابط واتساب</b>\n\nابعت الرقم بالكود الدولي، مثال: 201221043832",
    "aiimg": "🎨 <b>صورة بالذكاء الاصطناعي</b>\n\nاوصف الصورة اللي عايزها (إنجليزي بيطلع أدق):",
    "dns": "🌍 <b>معلومات دومين</b>\n\nابعت اسم الدومين، مثال: google.com",
    "yt": "▶️ <b>معلومات يوتيوب</b>\n\nابعت لينك الفيديو:",
    "quiz": "📝 قولي المادة أو الموضوع:",
    "pray": "🕌 <b>مواقيت الصلاة</b>\n\nابعت اسم مدينتك (عربي أو إنجليزي):",
    "quran_audio": "🎧 <b>الاستماع للقرآن</b>\n\nابعت رقم السورة (من 1 لـ 114):",
    "tts": "🔊 <b>نص لصوت</b>\n\nابعت النص اللي عايز تسمعه (لحد 250 حرف):",
    "tiktok": "⬇️ <b>تحميل تيك توك</b>\n\nابعت لينك الفيديو من تيك توك:",
    "fb": "⬇️ <b>تحميل فيسبوك</b>\n\nابعت لينك الفيديو من فيسبوك (الفيديوهات العامة بس):",
    "ytdl": "⬇️ <b>تحميل يوتيوب</b>\n\nابعت لينك الفيديو من يوتيوب:",
    "article": "🧾 <b>استخراج نص مقال</b>\n\nابعت لينك المقال:",
    "cv": "💱 <b>تحويل عملة</b>\n\nابعت المبلغ والعملة، مثال: 100 USD أو 50 يورو:",
    "drug": "💊 <b>معلومات دواء</b>\n\nابعت اسم الدواء:\n(معلومات عامة فقط، مش بديل عن الطبيب أو الصيدلي)",
    "tginfo": "📱 <b>معلومات قناة تليجرام</b>\n\nابعت يوزر القناة أو الجروب العام، مثال: @durov",
    "emailcheck": "✉️ <b>فحص بريد إلكتروني</b>\n\nابعت عنوان البريد اللي عايز تفحصه:",
}



FACTS = [
    "الأخطبوط عنده 3 قلوب ودمه أزرق.",
    "العسل مبيعفسدش أبدًا، لقوا عسل صالح للأكل في مقابر الفراعنة عمره آلاف السنين.",
    "المخ بيستهلك حوالي 20% من طاقة الجسم رغم إنه 2% بس من وزنه.",
    "البرق أسخن من سطح الشمس بحوالي 5 مرات.",
    "سرعة الضوء حوالي 300 ألف كيلومتر في الثانية، الضوء بيوصلنا من الشمس في 8 دقايق.",
    "جسم الإنسان فيه حوالي 37 تريليون خلية.",
    "الحلزون ممكن ينام 3 سنين متواصلة.",
    "الحرف E هو أكتر حرف مستخدم في اللغة الإنجليزية.",
    "الدلافين بتنام بنص مخ بس عشان تفضل متنبهة.",
    "القمر بيبعد عن الأرض حوالي 3.8 سم كل سنة.",
    "الموز فاكهة بتتصنف نبات عشبي مش شجرة.",
    "نسبة المياه العذبة على الأرض حوالي 2.5% بس من كل المياه.",
]

TIPS = [
    "ذاكر في فترات قصيرة (25 دقيقة) وبعدها ريح 5 دقايق، أحسن من ساعات متواصلة.",
    "اشرح اللي ذاكرته لحد تاني بصوت عالي، لو عرفت تشرحه يبقى فهمته فعلًا.",
    "المراجعة قبل النوم بتثبت المعلومة أكتر.",
    "اكتب النقاط المهمة بإيدك، الكتابة بتثبت الذاكرة أكتر من القراية بس.",
    "حل امتحانات سابقة بتوقيت حقيقي عشان تتعود على ضغط الوقت.",
    "سيب موبايلك في أوضة تانية وقت المذاكرة.",
    "ابدأ بالمادة الأصعب وانت في أول نشاطك.",
    "راجع المعلومة بعد يوم وبعد أسبوع وبعد شهر، النسيان بيتهزم بالتكرار المتباعد.",
    "اشرب مياه كفاية، الجفاف الخفيف بيقلل التركيز.",
    "نوم 7-8 ساعات مش رفاهية، المخ بيرتب المعلومات وانت نايم.",
    "قسّم المنهج لأجزاء صغيرة وحدد لكل جزء معاد، الإنجازات الصغيرة بتشجع.",
    "متلخصش من غير ما تكون قريت وفهمت الأول، التلخيص مراجعة مش بديل.",
]

SURAH_NAMES = [
    "الفاتحة", "البقرة", "آل عمران", "النساء", "المائدة", "الأنعام", "الأعراف", "الأنفال",
    "التوبة", "يونس", "هود", "يوسف", "الرعد", "إبراهيم", "الحجر", "النحل", "الإسراء", "الكهف",
    "مريم", "طه", "الأنبياء", "الحج", "المؤمنون", "النور", "الفرقان", "الشعراء", "النمل",
    "القصص", "العنكبوت", "الروم", "لقمان", "السجدة", "الأحزاب", "سبأ", "فاطر", "يس", "الصافات",
    "ص", "الزمر", "غافر", "فصلت", "الشورى", "الزخرف", "الدخان", "الجاثية", "الأحقاف", "محمد",
    "الفتح", "الحجرات", "ق", "الذاريات", "الطور", "النجم", "القمر", "الرحمن", "الواقعة",
    "الحديد", "المجادلة", "الحشر", "الممتحنة", "الصف", "الجمعة", "المنافقون", "التغابن",
    "الطلاق", "التحريم", "الملك", "القلم", "الحاقة", "المعارج", "نوح", "الجن", "المزمل",
    "المدثر", "القيامة", "الإنسان", "المرسلات", "النبأ", "النازعات", "عبس", "التكوير",
    "الانفطار", "المطففين", "الانشقاق", "البروج", "الطارق", "الأعلى", "الغاشية", "الفجر",
    "البلد", "الشمس", "الليل", "الضحى", "الشرح", "التين", "العلق", "القدر", "البينة",
    "الزلزلة", "العاديات", "القارعة", "التكاثر", "العصر", "الهمزة", "الفيل", "قريش",
    "الماعون", "الكوثر", "الكافرون", "النصر", "المسد", "الإخلاص", "الفلق", "الناس",
]

WMO = {
    0: "صافي ☀️", 1: "صافي غالبًا 🌤", 2: "غائم جزئيًا ⛅", 3: "غائم ☁️",
    45: "ضباب 🌫", 48: "ضباب متجمد 🌫",
    51: "رذاذ خفيف 🌦", 53: "رذاذ 🌦", 55: "رذاذ كثيف 🌧",
    61: "مطر خفيف 🌦", 63: "مطر 🌧", 65: "مطر غزير 🌧",
    66: "مطر متجمد 🌧", 67: "مطر متجمد غزير 🌧",
    71: "ثلج خفيف 🌨", 73: "ثلج 🌨", 75: "ثلج كثيف ❄️", 77: "حبيبات ثلج ❄️",
    80: "زخات مطر خفيفة 🌦", 81: "زخات مطر 🌧", 82: "زخات مطر غزيرة ⛈",
    85: "زخات ثلج 🌨", 86: "زخات ثلج كثيفة ❄️",
    95: "عاصفة رعدية ⛈", 96: "عاصفة رعدية مع برد ⛈", 99: "عاصفة رعدية قوية ⛈",
}




def back_kb():
    return {"inline_keyboard": [[_btn("⬅ رجوع للقائمة", "menu")]]}


def stu_back_kb():
    return {"inline_keyboard": [[_btn("🎓 قسم الطالب", "stu")], [_btn("⬅ رجوع للقائمة", "menu")]]}


def svc_back_kb():
    return {"inline_keyboard": [[_btn("🧰 خدمات أخرى", "svc")], [_btn("⬅ رجوع للقائمة", "menu")]]}


def cancel_state_kb():
    return {"inline_keyboard": [[_btn("❌ إلغاء", "cancel_state")], [_btn("⬅ رجوع للقائمة", "menu")]]}



def track_kb(feature):
    return {"inline_keyboard": [
        [_btn("🇪🇬 ثانوية عامة", feature + "_th"), _btn("🇲🇦 باكالوريا", feature + "_bac")],
        [_btn("⬅ رجوع", "stu")],
    ]}


def isl_kb():
    return {"inline_keyboard": [
        [_btn("📖 آية قرآنية", "svc_ayah"), _btn("🎧 استمع لسورة", "svc_quran_audio")],
        [_btn("📿 أذكار", "svc_azkar"), _btn("🕌 مواقيت الصلاة", "svc_pray")],
        [_btn("🌙 عداد رمضان", "svc_ramadan"), _btn("🕌 نور الإسلام", url="https://ahm9sam-boop.github.io/noor-islam/")],
        [_btn("⬅ رجوع للقائمة", "menu")],
    ]}



SERVICE_ROWS = [
    [("🌤 حالة الطقس", "svc_weather"), ("💱 أسعار العملات", "svc_fx")],
    [("🪙 العملات الرقمية", "svc_crypto"), ("📰 آخر الأخبار", "svc_news")],
    [("📖 ويكيبيديا", "svc_wiki"), ("🌐 ترجمة", "svc_tr")],
    [("🔗 اختصار رابط", "svc_short"), ("🔳 إنشاء QR", "svc_qr")],
    [("🧮 حساب العمر", "svc_age"), ("📱 رابط واتساب", "svc_wa")],
    [("📖 آية قرآنية", "svc_ayah"), ("📿 أذكار", "svc_azkar")],
    [("🌙 عداد رمضان", "svc_ramadan"), ("🆔 ايدي حسابك", "svc_id")],
    [("🎨 صورة بالذكاء الاصطناعي", "svc_aiimg"), ("🖼 خلفية عشوائية", "svc_wall")],
    [("🌍 معلومات دومين", "svc_dns"), ("▶️ معلومات يوتيوب", "svc_yt")],
    [("⚽ ماتشات النهاردة", "svc_football"), ("🕌 مواقيت الصلاة", "svc_pray")],
    [("🎧 استمع لسورة", "svc_quran_audio"), ("🔊 نص لصوت", "svc_tts")],
    [("📄 صور لـ PDF", "svc_imgpdf"), ("🧾 استخراج نص مقال", "svc_article")],
    [("💱 تحويل عملة", "svc_cv"), ("💊 معلومات دواء", "svc_drug")],
    [("📱 معلومات قناة تليجرام", "svc_tginfo"), ("✉️ فحص بريد إلكتروني", "svc_emailcheck")],
    [("⬅ رجوع للقائمة", "menu")],
]

SERVICES_ALWAYS_HIDDEN = {"svc_ayah", "svc_azkar", "svc_ramadan", "svc_pray",
                          "svc_quran_audio", "svc_tiktok", "svc_fb", "svc_ytdl"}

KEEP_ALWAYS = {"menu", "tel", "stu", "svc", "admin", "new", "help"}


def filter_rows(rows, hidden):
    hidden = set(hidden or ())
    out = []
    for row in rows:
        kept = [b for b in row
                if b.get("callback_data") in KEEP_ALWAYS
                or b.get("callback_data") not in hidden]
        if kept:
            out.append(kept)
    return {"inline_keyboard": out}


def services_kb(hidden=None):
    hidden = set(hidden or ()) | SERVICES_ALWAYS_HIDDEN
    rows = [[_btn(text, data) for text, data in row] for row in SERVICE_ROWS]
    return filter_rows(rows, hidden)


STUDENT_ROWS = [
    [("🎙 تفريغ صوت", "transcribe"), ("📚 تلخيص محاضرات", "pdf_summary")],
    [("🧮 حاسبة المجموع", "stu_sum"), ("⏳ عداد الامتحانات", "stu_countdown")],
    [("📇 مراجعة سريعة", "stu_flash"), ("🗓 جدول مذاكرة", "stu_plan")],
    [("✍️ تصحيح إملائي", "stu_spell"), ("🔢 حاسبة علمية", "stu_calc")],
    [("📏 تحويل وحدات", "stu_units"), ("💡 معلومة اليوم", "stu_fact")],
    [("📝 امتحانات تدريبية", "quiz")],
    [("📌 نصيحة مذاكرة", "stu_tip")],
    [("⬅ رجوع للقائمة", "menu")],
]


def student_kb(hidden=None):
    rows = [[_btn(text, data) for text, data in row] for row in STUDENT_ROWS]
    return filter_rows(rows, hidden)



MODELS = ["gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-3.6-flash", "gemini-3.8-flash"]
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"

SYSTEM_PROMPT = (
    "انت مساعد ذكي ودود. بترد بالعامية المصرية بشكل طبيعي، "
    "ولو المستخدم كتب بلغة تانية بترد بنفس لغته. "
    "بتوضح وتشرح وتساعده يفهم، لكن مش بتحلله امتحانات أو واجبات جاهزة. "
    "ردودك مختصرة ومفيدة."
)

QUIZ_PROMPT = (
    "انت مدرّس شاطر بتعمل امتحانات تدريبية للمذاكرة. "
    "اعمل امتحان تدريبي قصير عن الموضوع اللي المستخدم طلبه: "
    "٥ أسئلة اختيار من متعدد بالعربية، وفي الآخر حط الإجابات الصح مع شرح قصير لكل إجابة. "
    "خلي الأسئلة متنوعة الصعوبة ومناسبة للمذاكرة."
)

SUMMARY_PROMPT = (
    "انت مساعد طالب مجتهد. المستخدم رفعلك نص محاضرة. "
    "لخصها بالعربية في نقاط منظمة: الأفكار الرئيسية، التفاصيل المهمة، والتعريفات لو فيه. "
    "خلي الملخص واضح ومرتب بعناوين صغيرة عشان المذاكرة."
)

TRANSCRIBE_PROMPT = (
    "فرّغ التسجيل ده نص حرفي. لو الكلام عربي اكتبه بالعربية، ولو بلغة تانية اكتب بيها. "
    "اكتب النص المفرغ بس من غير تعليقات. لو التسجيل مش واضح أو مفيش كلام، قول كده بصراحة."
)

DRUG_PROMPT = (
    "انت صيدلي بيقدم معلومات عامة. المستخدم هيديك اسم دواء. "
    "اشرح باختصار: بيستخدم في إيه، أشهر التحذيرات، وأهم النصايح العامة. "
    "ممنوع تحدد جرعات. وفي الآخر اكتب بوضوح: المعلومات دي عامة ومش بديل عن الطبيب أو الصيدلي."
)

FLASH_PROMPT = (
    "انت مدرّس بيعمل كروت مراجعة. اكتب 5 كروت بالشكل ده بالظبط: "
    "س: سؤال قصير\nج: إجابة قصيرة "
    "كل كارت سطرين، من غير مقدمات أو ترقيم زيادة. راعِ النظام التعليمي المذكور."
)

PLAN_PROMPT = (
    "انت خبير مذاكرة. اعمل جدول مذاكرة أسبوعي واقعي (السبت للجمعة) بناءً على المواد والساعات اللي المستخدم كتبها. "
    "وزّع المواد بعدالة، حط راحات، وراعِ النظام التعليمي المذكور. رد مختصر ومنظم بالأيام."
)

SPELL_PROMPT = (
    "انت مدقق لغوي عربي. صحح أخطاء النص الإملائية والنحوية. "
    "اكتب النص المصحح الأول، وبعدها قائمة قصيرة بالأخطاء اللي لقيتها."
)


def _keys():
    out = []
    for name in ("GEMINI_API_KEY", "GEMINI_API_KEY_2"):
        value = (os.environ.get(name) or "").strip()
        if value:
            out.append(value)
    return out


def have_keys():
    return bool(_keys())


def _post(model, api_key, payload, timeout):
    request = urllib.request.Request(
        ENDPOINT % model,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _text_of(data):
    candidates = data.get("candidates") or []
    if not candidates:
        return ""
    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    return "".join(part.get("text") or "" for part in parts).strip()


def ask(user_text, system=None, history=None, timeout=25):
    """نداء Gemini مع تبديل المفاتيح والموديلات زي الأصل."""
    keys = _keys()
    if not keys:
        raise RuntimeError("no gemini key configured")
    system_text = system or SYSTEM_PROMPT
    contents = list(history or [])
    contents.append({"role": "user", "parts": [{"text": user_text}]})
    payload = {
        "system_instruction": {"parts": [{"text": system_text}]},
        "contents": contents,
    }
    last_error = "none"
    for _round in range(2):
        for api_key in keys:
            for model in MODELS:
                try:
                    data = _post(model, api_key, payload, timeout)
                except urllib.error.HTTPError as error:
                    last_error = "%s HTTP %s" % (model, error.code)
                    continue
                except Exception as error:  # noqa: BLE001 - كل الأخطاء بتتحول لرسالة
                    last_error = "%s %s" % (model, error)
                    continue
                out = _text_of(data)
                if out:
                    return out
                last_error = model + " empty"
    raise RuntimeError("Gemini failed: " + last_error)


def ask_media(prompt, mime, base64_data, timeout=90):
    keys = _keys()
    if not keys:
        raise RuntimeError("no gemini key configured")
    payload = {
        "contents": [{
            "role": "user",
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": mime, "data": base64_data}},
            ],
        }]
    }
    last_error = "none"
    for api_key in keys:
        for model in MODELS:
            try:
                data = _post(model, api_key, payload, timeout)
            except urllib.error.HTTPError as error:
                last_error = "%s HTTP %s" % (model, error.code)
                continue
            except Exception as error:  # noqa: BLE001
                last_error = "%s %s" % (model, error)
                continue
            out = _text_of(data)
            if out:
                return out
            last_error = model + " blank"
    raise RuntimeError("Gemini media failed: " + last_error)



import io
import re
import struct
import zlib

PDF_ESCAPES = {
    "n": "\n", "r": "\r", "t": "\t", "b": "", "f": "",
    "(": "(", ")": ")", "\\": "\\",
}


def _unescape_pdf(text):
    text = re.sub(r"\\([nrtbf()\\])", lambda m: PDF_ESCAPES.get(m.group(1), m.group(1)), text)
    return re.sub(r"\\([0-7]{1,3})", lambda m: chr(int(m.group(1), 8)), text)


def pdf_reader_text(data, max_pages=60):
    """نص الـ PDF عبر pypdf. بيرجع "" لو مش متاح أو الملف مش مقروء."""
    try:
        import io as _io
        from pypdf import PdfReader
    except Exception as error:  # noqa: BLE001 - المكتبة مش متثبتة
        print("[pdf] pypdf مش متاح: %s" % error, flush=True)
        return ""
    try:
        reader = PdfReader(_io.BytesIO(data))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:  # noqa: BLE001
                pass
        pages = []
        for page in list(reader.pages)[:max_pages]:
            try:
                pages.append(page.extract_text() or "")
            except Exception:  # noqa: BLE001 - صفحة تالفة، نكمل غيرها
                continue
        text = "\n".join(pages)
    except Exception as error:  # noqa: BLE001 - ملف مش PDF أصلاً
        print("[pdf] قراية pypdf: %s" % error, flush=True)
        return ""
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_pdf_text(data):
    """احتياطي قديم: نص الـ PDF النصي بنفس منطق النسخة الأصلية."""
    out = []
    position = 0
    while True:
        match = re.compile(rb"stream\r?\n").search(data, position)
        if not match:
            break
        start = match.end()
        end = data.find(b"endstream", start)
        if end < 0:
            break
        position = end + 9
        raw = data[start:end]
        if raw.endswith(b"\n"):
            raw = raw[:-1]
        content = None
        if b"Tj" in raw or b"TJ" in raw:
            content = raw
        else:
            try:
                content = zlib.decompress(raw)
            except Exception:  # noqa: BLE001 - مش stream نصي
                content = None
        if not content:
            continue
        text = content.decode("latin-1", "replace")
        pieces = [_unescape_pdf(m.group(1)) for m in re.finditer(r"\(((?:\\.|[^\\()])*)\)", text)]
        out.append(" ".join(pieces))
    joined = "\n".join(out)
    cleaned = re.sub(r"[^\x20-\x7E\u0600-\u06FF\n ]+", " ", joined)
    cleaned = re.sub(r" {2,}", " ", cleaned)
    return cleaned.strip()


def jpeg_size(data):
    """أبعاد صورة JPEG من علامة SOF، وافتراضي A4 لو معرفناش."""
    try:
        index = 2
        length = len(data)
        while index < length - 9:
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[index + 5:index + 9])
                if width and height:
                    return width, height
            segment = struct.unpack(">H", data[index + 2:index + 4])[0]
            index += 2 + segment
    except Exception:  # noqa: BLE001
        pass
    return 595, 842


def build_pdf(images):
    """PDF متعدد الصفحات جواه صور JPEG (DCTDecode). images = [(bytes, (w,h))]."""
    parts = []
    offsets = {}
    length = 0

    def push(chunk):
        nonlocal length
        blob = chunk.encode("latin-1") if isinstance(chunk, str) else chunk
        parts.append(blob)
        length += len(blob)

    count = len(images)
    push("%PDF-1.4\n")
    offsets[1] = length
    push("1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n")
    offsets[2] = length
    kids = "".join("%d 0 R " % (3 + i * 3) for i in range(count))
    push("2 0 obj<</Type/Pages/Kids[%s]/Count %d>>endobj\n" % (kids, count))
    for i, (blob, (width, height)) in enumerate(images):
        page = 3 + i * 3
        image_obj = page + 1
        content_obj = page + 2
        offsets[page] = length
        push("%d 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 %d %d]"
             "/Resources<</XObject<</Im%d %d 0 R>>/ProcSet[/PDF/ImageC]>>"
             "/Contents %d 0 R>>endobj\n" % (page, width, height, i, image_obj, content_obj))
        offsets[image_obj] = length
        push("%d 0 obj<</Type/XObject/Subtype/Image/Width %d /Height %d "
             "/ColorSpace/DeviceRGB/BitsPerComponent 8/Filter/DCTDecode/Length %d>>stream\n"
             % (image_obj, width, height, len(blob)))
        push(blob)
        push("\nendstream\nendobj\n")
        content = "q %d 0 0 %d 0 0 cm /Im%d Do Q" % (width, height, i)
        offsets[content_obj] = length
        push("%d 0 obj<</Length %d>>stream\n%s\nendstream\nendobj\n"
             % (content_obj, len(content), content))
    xref_start = length
    total = 2 + count * 3
    xref = ["xref\n0 %d\n0000000000 65535 f \n" % (total + 1)]
    for i in range(1, total + 1):
        xref.append("%010d 00000 n \n" % offsets[i])
    push("".join(xref))
    push("trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (total + 1, xref_start))
    return b"".join(parts)


def tts_mp3(text, arabic):
    """صوت من Google Translate TTS."""
    import urllib.parse
    import urllib.request

    url = ("https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob&tl=%s&q=%s"
           % ("ar" if arabic else "en", urllib.parse.quote(text)))
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


UA = {"User-Agent": "MidoBot/1.0"}
ARABIC_RE = re.compile(r"[\u0600-\u06FF]")


def esc(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def get(url, headers=None, timeout=25):
    request = urllib.request.Request(url, headers=headers or UA)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


BROWSER_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                            "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"}


def get_json(url, timeout=25, headers=None):
    return json.loads(get(url, headers=headers, timeout=timeout))


def get_bytes(url, headers=None, timeout=60):
    request = urllib.request.Request(url, headers=headers or UA)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()



def svc_weather(tg, chat_id, city):
    geo = get_json("https://geocoding-api.open-meteo.com/v1/search?name=%s&count=1&language=ar"
                   % urllib.parse.quote(city))
    results = geo.get("results") or []
    if not results:
        tg.send(chat_id, "مش لاقي المدينة دي، جرب اسم تاني 🙏", kb=svc_back_kb())
        return
    place = results[0]
    forecast = get_json(
        "https://api.open-meteo.com/v1/forecast?latitude=%s&longitude=%s"
        "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,"
        "wind_speed_10m&timezone=auto" % (place["latitude"], place["longitude"]))
    current = forecast.get("current") or {}
    desc = WMO.get(current.get("weather_code"), "غير معروف")
    name = place.get("name", "")
    if place.get("country"):
        name += "، " + place["country"]
    body = ("🌤 <b>الطقس في %s</b>\n\n"
            "🌡 الحرارة: <b>%s°</b> (الإحساس: %s°)\n"
            "🌥 الحالة: %s\n"
            "💧 الرطوبة: %s%%\n"
            "💨 الرياح: %s كم/س" % (
                esc(name), current.get("temperature_2m"), current.get("apparent_temperature"),
                desc, current.get("relative_humidity_2m"), current.get("wind_speed_10m")))
    tg.send(chat_id, body, html=True, kb=svc_back_kb())


# ---------------- عملات ----------------
def svc_fx(tg, chat_id, message_id):
    data = get_json("https://open.er-api.com/v6/latest/USD")
    rates = data.get("rates") or {}
    egp = rates.get("EGP")
    if not egp:
        raise RuntimeError("no EGP")

    def line(code, name):
        if not rates.get(code):
            return ""
        return "%s: <b>%.2f</b> جنيه\n" % (name, egp / rates[code])

    body = ("💱 <b>أسعار العملات مقابل الجنيه</b>\n\n"
            "🇺🇸 دولار: <b>%.2f</b> جنيه\n" % egp
            + line("EUR", "🇪🇺 يورو") + line("GBP", "🇬🇧 إسترليني")
            + line("SAR", "🇸🇦 ريال سعودي") + line("AED", "🇦🇪 درهم")
            + line("KWD", "🇰🇼 دينار كويتي"))
    tg.edit(chat_id, message_id, body, html=True, kb=svc_back_kb())


def svc_crypto(tg, chat_id, message_id):
    data = get_json("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin,ethereum,"
                    "binancecoin,solana,ripple&vs_currencies=usd&include_24hr_change=true")
    names = [("bitcoin", "بيتكوين ₿"), ("ethereum", "إيثيريوم Ξ"), ("binancecoin", "BNB"),
             ("solana", "سولانا ◎"), ("ripple", "ريبل XRP")]
    body = "🪙 <b>أسعار العملات الرقمية</b>\n\n"
    for key, label in names:
        coin = data.get(key)
        if not coin:
            continue
        change = coin.get("usd_24h_change") or 0
        arrow = "🟢 +" if change >= 0 else "🔴 "
        body += "%s: <b>$%s</b> (%s%.1f%%)\n" % (
            label, "{:,.0f}".format(coin.get("usd") or 0), arrow, change)
    tg.edit(chat_id, message_id, body, html=True, kb=svc_back_kb())


def svc_news(tg, chat_id, message_id):
    xml = get("https://news.google.com/rss?hl=ar&gl=EG&ceid=EG:ar")
    items = re.findall(r"<item>[\s\S]*?</item>", xml)
    if not items:
        raise RuntimeError("no items")
    body = "📰 <b>آخر الأخبار</b>\n\n"
    for index, item in enumerate(items[:6]):
        title_match = re.search(r"<title>([\s\S]*?)</title>", item)
        link_match = re.search(r"<link>([\s\S]*?)</link>", item)
        title = (title_match.group(1) if title_match else "").replace("<![CDATA[", "").replace("]]>", "").strip()
        link = (link_match.group(1) if link_match else "").replace("<![CDATA[", "").replace("]]>", "").strip()
        body += '%d• <a href="%s">%s</a>\n\n' % (index + 1, esc(link), esc(title))
    tg.edit(chat_id, message_id, body, html=True, kb=svc_back_kb(), no_preview=True)


# ---------------- إسلاميات ----------------
def svc_ayah(tg, chat_id, message_id):
    data = get_json("https://api.alquran.cloud/v1/ayah/random/quran-uthmani")
    ayah = data.get("data") or {}
    surah = (ayah.get("surah") or {}).get("name") or ""
    body = ("📖 <b>آية قرآنية</b>\n\n" + esc(ayah.get("text") or "")
            + "\n\n🕌 سورة " + esc(surah) + " — آية " + str(ayah.get("numberInSurah") or ""))
    tg.edit(chat_id, message_id, body, html=True, kb=svc_back_kb())


def svc_ramadan(tg, chat_id, message_id):
    import datetime

    now = datetime.datetime.utcnow()
    today = "%02d-%02d-%d" % (now.day, now.month, now.year)
    hijri = get_json("https://api.aladhan.com/v1/gToH/" + today)
    hijri_data = hijri["data"]["hijri"]
    year = int(hijri_data["year"])
    month = int(hijri_data["month"]["number"])
    target = year if month < 9 else year + 1
    greg = get_json("https://api.aladhan.com/v1/hToG/01-09-%d" % target)
    day, mon, yr = [int(x) for x in greg["data"]["gregorian"]["date"].split("-")]
    ramadan = datetime.date(yr, mon, day)
    days = (ramadan - datetime.date(now.year, now.month, now.day)).days
    hijri_today = "%s %s %dهـ" % (hijri_data["day"], hijri_data["month"]["ar"], year)
    body = "🌙 <b>عداد رمضان</b>\n\n📅 النهاردة: " + esc(hijri_today) + "\n\n"
    if days > 0:
        body += "فاضل على رمضان %dهـ حوالي <b>%d يوم</b> 🕌" % (target, days)
    else:
        body += "رمضان %dهـ بدأ أو على الأبواب، تقبل الله طاعتكم 🤲" % target
    tg.edit(chat_id, message_id, body, html=True, kb=svc_back_kb())


def svc_pray(tg, chat_id, city):
    data = get_json("https://api.aladhan.com/v1/timingsByCity?city=%s&country=Egypt&method=5"
                    % urllib.parse.quote(city))
    timings = (data.get("data") or {}).get("timings") or {}
    if not timings.get("Fajr"):
        raise RuntimeError("no timings")
    body = ("🕌 <b>مواقيت الصلاة في %s</b>\n\n" % esc(city)
            + "🌅 الفجر: " + timings["Fajr"] + "\n"
            + "☀️ الشروق: " + timings["Sunrise"] + "\n"
            + "🕛 الظهر: " + timings["Dhuhr"] + "\n"
            + "🌤 العصر: " + timings["Asr"] + "\n"
            + "🌇 المغرب: " + timings["Maghrib"] + "\n"
            + "🌙 العشاء: " + timings["Isha"])
    tg.send(chat_id, body, html=True, kb=svc_back_kb())


def svc_quran_audio(tg, chat_id, text):
    try:
        number = int(str(text).strip())
    except (TypeError, ValueError):
        number = 0
    if not 1 <= number <= 114:
        tg.send(chat_id, "ابعت رقم من 1 لـ 114 🙏", kb=svc_back_kb())
        return
    name = SURAH_NAMES[number - 1]
    tg.call("sendAudio", {
        "chat_id": chat_id,
        "audio": "https://download.quranicaudio.com/quran/mishaari_raashid_al_3afaasee/%03d.mp3" % number,
        "title": "سورة " + name,
        "performer": "مشاري راشد العفاسي",
        "caption": "🎧 سورة " + name + " — بصوت مشاري راشد العفاسي",
        "reply_markup": svc_back_kb(),
    })


# ---------------- نصوص ----------------
def svc_wiki(tg, chat_id, query):
    try:
        data = get_json("https://ar.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(query))
    except Exception:  # noqa: BLE001
        search = get_json("https://ar.wikipedia.org/w/api.php?action=opensearch&format=json&search="
                          + urllib.parse.quote(query) + "&limit=1")
        if not search[1]:
            tg.send(chat_id, "مش لاقي نتيجة عن ده في ويكيبيديا 🙏", kb=svc_back_kb())
            return
        data = get_json("https://ar.wikipedia.org/api/rest_v1/page/summary/"
                        + urllib.parse.quote(search[1][0]))
    body = "📖 <b>%s</b>\n\n%s" % (esc(data.get("title") or query),
                                   esc(data.get("extract") or "مفيش ملخص متاح."))
    url = (((data.get("content_urls") or {}).get("desktop")) or {}).get("page")
    if url:
        body += "\n\n🔗 " + url
    tg.send(chat_id, body, html=True, kb=svc_back_kb())


def svc_translate(tg, chat_id, text):
    target = "en" if ARABIC_RE.search(text) else "ar"
    data = get_json("https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=%s"
                    "&dt=t&q=%s" % (target, urllib.parse.quote(text)))
    out = "".join((segment[0] or "") for segment in (data[0] or []))
    body = "🌐 <b>الترجمة (%s)</b>\n\n%s" % ("إنجليزي" if target == "en" else "عربي", esc(out))
    tg.send(chat_id, body, html=True, kb=svc_back_kb())


def svc_short(tg, chat_id, url):
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    short = get("https://is.gd/create.php?format=simple&url=" + urllib.parse.quote(url)).strip()
    if not short.startswith("https://is.gd/"):
        tg.send(chat_id, "الرابط ده مش شغال، اتأكد منه وجرب تاني 🙏", kb=svc_back_kb())
        return
    tg.send(chat_id, "🔗 <b>الرابط المختصر:</b>\n\n" + short, html=True, kb=svc_back_kb())


def svc_qr(tg, chat_id, text):
    tg.call("sendPhoto", {
        "chat_id": chat_id,
        "photo": "https://api.qrserver.com/v1/create-qr-code/?size=400x400&data="
                 + urllib.parse.quote(text),
        "caption": "🔳 الـ QR بتاعك جاهز ✅",
        "reply_markup": svc_back_kb(),
    })


def svc_ai_image(tg, chat_id, prompt):
    tg.call("sendPhoto", {
        "chat_id": chat_id,
        "photo": "https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt)
                 + "?width=1024&height=1024&nologo=true",
        "caption": "🎨 " + prompt[:200],
        "reply_markup": svc_back_kb(),
    })


def svc_wallpaper(tg, chat_id):
    import random
    tg.call("sendPhoto", {
        "chat_id": chat_id,
        "photo": "https://picsum.photos/1080/1920?random=%d" % random.randint(1, 100000),
        "caption": "🖼 خلفية عشوائية ليك ✅",
        "reply_markup": svc_back_kb(),
    })


def svc_dns(tg, chat_id, domain):
    domain = re.sub(r"^https?://", "", domain, flags=re.I).split("/")[0].strip()
    if not re.match(r"^[a-z0-9.-]+\.[a-z]{2,}$", domain, re.I):
        tg.send(chat_id, "الدومين ده مش مظبوط، مثال صح: google.com 🙏", kb=svc_back_kb())
        return
    data = get_json("https://dns.google/resolve?name=%s&type=A" % urllib.parse.quote(domain))
    ips = [answer["data"] for answer in (data.get("Answer") or []) if answer.get("type") == 1]
    if not ips:
        tg.send(chat_id, "مش لاقي الدومين ده، اتأكد من الاسم 🙏", kb=svc_back_kb())
        return
    body = ("🌍 <b>%s</b>\n\nعناوين IP:\n" % esc(domain)
            + "\n".join("• <code>%s</code>" % ip for ip in ips))
    tg.send(chat_id, body, html=True, kb=svc_back_kb())


def svc_email_check(tg, chat_id, text):
    email = text.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", email):
        tg.send(chat_id, "العنوان ده مش مكتوب صح 🙏", kb=svc_back_kb())
        return
    domain = email.split("@")[1]
    data = get_json("https://dns.google/resolve?name=%s&type=MX" % urllib.parse.quote(domain))
    mx = [re.sub(r"^\d+\s+", "", answer["data"]).rstrip(".")
          for answer in (data.get("Answer") or []) if answer.get("type") == 15]
    body = "✉️ <b>%s</b>\n\n✅ الصيغة سليمة\n" % esc(email)
    if mx:
        body += "✅ الدومين بيستقبل بريد (MX): " + esc("، ".join(mx[:2]))
    else:
        body += "❌ الدومين مش مضبوط لاستقبال بريد"
    tg.send(chat_id, body, html=True, kb=svc_back_kb())


def svc_youtube(tg, chat_id, url):
    if not re.search(r"(youtube\.com|youtu\.be)", url, re.I):
        tg.send(chat_id, "ده مش لينك يوتيوب، ابعت لينك فيديو 🙏", kb=svc_back_kb())
        return
    data = get_json("https://www.youtube.com/oembed?url=%s&format=json" % urllib.parse.quote(url))
    body = ("▶️ <b>معلومات الفيديو</b>\n\n"
            "📹 العنوان: " + esc(data.get("title") or "") + "\n"
            "👤 القناة: " + esc(data.get("author_name") or "") + "\n"
            "🔗 " + url)
    tg.send(chat_id, body, html=True, kb=svc_back_kb(), no_preview=True)


LEAGUES = [("eng.1", "الدوري الإنجليزي"), ("esp.1", "الدوري الإسباني"),
           ("ita.1", "الدوري الإيطالي"), ("ger.1", "الدوري الألماني"),
           ("uefa.champions", "دوري الأبطال")]


def svc_football(tg, chat_id, message_id):
    import datetime

    body = "⚽ <b>ماتشات النهاردة</b> (بتوقيت القاهرة)\n\n"
    found = 0
    for code, label in LEAGUES:
        try:
            board = get_json("https://site.api.espn.com/apis/site/v2/sports/soccer/%s/scoreboard" % code,
                             headers=BROWSER_UA)
        except Exception:  # noqa: BLE001
            continue
        events = (board or {}).get("events") or []
        if not events:
            continue
        found += 1
        body += "🏆 <b>%s</b>\n" % label
        for event in events[:6]:
            status = (event.get("status") or {}).get("type") or {}
            comps = ((event.get("competitions") or [{}])[0].get("competitors")) or []
            home = next((c for c in comps if c.get("homeAway") == "home"), {})
            away = next((c for c in comps if c.get("homeAway") == "away"), {})
            if status.get("state") == "pre":
                try:
                    when = datetime.datetime.fromisoformat(
                        (event.get("date") or "").replace("Z", "+00:00"))
                    when = when.astimezone(datetime.timezone(datetime.timedelta(hours=2)))
                    prefix = "🕐 %s — " % when.strftime("%H:%M")
                except Exception:  # noqa: BLE001
                    prefix = "🕐 — "
            elif status.get("state") == "in":
                prefix = "🔴 لايف — "
            else:
                prefix = "✅ انتهت — "
            line = prefix + ((home.get("team") or {}).get("shortDisplayName")
                             or (home.get("team") or {}).get("name") or "?")
            line += " × " + ((away.get("team") or {}).get("shortDisplayName")
                             or (away.get("team") or {}).get("name") or "?")
            if status.get("state") != "pre":
                line += " (%s - %s)" % (home.get("score", 0), away.get("score", 0))
            body += line + "\n"
        body += "\n"
    if not found:
        body += "مفيش ماتشات النهاردة في الدوريات الكبيرة 📅"
    tg.edit(chat_id, message_id, body, html=True, kb=svc_back_kb())


def svc_article(tg, chat_id, url):
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    text = get("https://r.jina.ai/" + url, timeout=45)
    text = re.sub(r"^Title:.*\n", "", text)
    text = re.sub(r"^URL Source:.*\n", "", text).strip()
    if not text:
        tg.send(chat_id, "مقدرتش أستخرج نص من الصفحة دي 🙏", kb=svc_back_kb())
        return
    for chunk in tg.split_text("🧾 " + text[:10000]):
        tg.send(chat_id, chunk, kb=svc_back_kb(), no_preview=True)


CURRENCY_ALIASES = {"دولار": "USD", "يورو": "EUR", "ريال": "SAR", "درهم": "AED",
                    "إسترليني": "GBP", "استرليني": "GBP", "جنيه": "EGP",
                    "دينار": "KWD", "ريال سعودي": "SAR"}


def svc_convert(tg, chat_id, text):
    amount_match = re.search(r"(\d+(?:[.,]\d+)?)", text)
    amount = float(amount_match.group(1).replace(",", ".")) if amount_match else None
    code_match = re.search(r"[A-Za-z]{3}", text)
    code = code_match.group(0).upper() if code_match else None
    if not code:
        for alias, value in CURRENCY_ALIASES.items():
            if alias in text:
                code = value
                break
    if not amount or not code:
        tg.send(chat_id, "مش فاهم المطلوب، ابعت مثلًا: 100 USD أو 50 يورو 🙏", kb=svc_back_kb())
        return
    data = get_json("https://open.er-api.com/v6/latest/" + code)
    egp = (data.get("rates") or {}).get("EGP")
    if not egp:
        tg.send(chat_id, "العملة دي مش معروفة عندي 🙏", kb=svc_back_kb())
        return
    tg.send(chat_id, "💱 <b>%s %s = %.2f جنيه مصري</b>" % (amount, code, amount * egp),
            html=True, kb=svc_back_kb())


def svc_tg_info(tg, chat_id, text):
    uname = text.strip()
    match = re.search(r"t\.me/(@?[A-Za-z0-9_]{4,})", uname, re.I)
    if match:
        uname = "@" + match.group(1).lstrip("@")
    if not re.match(r"^@[A-Za-z0-9_]{4,}$", uname):
        tg.send(chat_id, "ابعت يوزر عام بالشكل @username 🙏", kb=svc_back_kb())
        return
    result = tg.call("getChat", {"chat_id": uname})
    if not result or not result.get("ok"):
        tg.send(chat_id, "مش قادر أجيب معلومات اليوزر ده، لازم يكون قناة أو جروب عام 🙏",
                kb=svc_back_kb())
        return
    chat = result.get("result") or {}
    count = tg.call("getChatMemberCount", {"chat_id": uname})
    types = {"channel": "قناة", "supergroup": "جروب", "group": "جروب"}
    body = "📱 <b>%s</b>\n\nالنوع: %s\n" % (esc(chat.get("title") or uname),
                                            types.get(chat.get("type"), chat.get("type")))
    if chat.get("username"):
        body += "اليوزر: @" + chat["username"] + "\n"
    if count and count.get("ok"):
        body += "الأعضاء: %s\n" % "{:,}".format(int(count["result"]))
    if chat.get("description"):
        body += "\n" + esc(chat["description"][:500])
    tg.send(chat_id, body, html=True, kb=svc_back_kb())


def daily(tg, chat_id, message_id, items, title):
    import time
    index = int(time.time() // 86400) % len(items)
    tg.edit(chat_id, message_id, title + "\n\n" + items[index], html=True, kb=stu_back_kb())


def countdown(tg, chat_id, message_id):
    import datetime

    now = datetime.datetime.utcnow()
    today = datetime.date(now.year, now.month, now.day)
    thanaweya = datetime.date(2027, 6, 12)
    bac = datetime.date(2027, 6, 8)
    days_th = (thanaweya - today).days
    days_bac = (bac - today).days

    def fmt(days):
        return "<b>%d يوم</b>" % days if days > 0 else "بدأت أو خلصت بالفعل"

    body = ("⏳ <b>عداد الامتحانات</b> (مواعيد متوقعة)\n\n"
            "🇪🇬 امتحانات الثانوية العامة 2027: " + fmt(days_th) + "\n"
            "🇲🇦 امتحانات الباكالوريا 2027: " + fmt(days_bac) + "\n\n"
            "بالتوفيق يا بطل 💪")
    tg.edit(chat_id, message_id, body, html=True, kb=stu_back_kb())


def sum_calc(tg, chat_id, text, track):
    numbers = [float(n.replace(",", ".")) for n in re.findall(r"\d+(?:[.,]\d+)?", text)]
    if len(numbers) < 2:
        tg.send(chat_id, "ابعت درجات المواد أرقام، مثال: 70 60 55 60 🙏", kb=stu_back_kb())
        return
    total = sum(numbers)
    if track == "th":
        body = ("🧮 <b>مجموعك: %.1f من 410</b>\nالنسبة: <b>%.2f%%</b>"
                % (total, total / 410 * 100))
    else:
        body = "🧮 <b>معدلك: %.2f من 20</b>\n(%d مادة)" % (total / len(numbers), len(numbers))
    tg.send(chat_id, body, html=True, kb=stu_back_kb())


def quiz(tg, chat_id, text, key):
    system = "ثانوية عامة مصرية" if key == "quiz_th" else "باكالوريا مغربية"
    tg.typing(chat_id)
    reply = ask("النظام التعليمي: %s. الموضوع المطلوب: %s" % (system, text), QUIZ_PROMPT)
    for chunk in tg.split_text(reply):
        tg.send(chat_id, chunk, kb=stu_back_kb())


def flash(tg, chat_id, text, key, store):
    system = "ثانوية عامة مصرية" if key == "flash_th" else "باكالوريا مغربية"
    tg.typing(chat_id)
    reply = ask("النظام: %s. المادة/الدرس: %s" % (system, text), FLASH_PROMPT)
    questions, answers = [], []
    for line in [l.strip() for l in reply.split("\n") if l.strip()]:
        if re.match(r"^س\d*[:：]", line):
            questions.append(re.sub(r"^س\d*[:：]\s*", "", line))
        elif re.match(r"^ج\d*[:：]", line):
            answers.append(re.sub(r"^ج\d*[:：]\s*", "", line))
    if not questions or not answers:
        for chunk in tg.split_text("📇 " + reply):
            tg.send(chat_id, chunk, kb=stu_back_kb())
        return
    q_text = "📇 <b>كروت مراجعة: %s</b>\n\n" % esc(text)
    a_text = ""
    for index in range(min(len(questions), len(answers), 6)):
        q_text += "%d• %s\n\n" % (index + 1, esc(questions[index]))
        a_text += "%d• %s\n\n" % (index + 1, esc(answers[index]))
    store.set("flash:%s" % chat_id, a_text.strip(), 900)
    tg.send(chat_id, q_text.strip(), html=True, kb={"inline_keyboard": [
        [{"text": "👀 إظهار الإجابات", "callback_data": "flash_show"}],
        [{"text": "🎓 قسم الطالب", "callback_data": "stu"}],
    ]})


def plan(tg, chat_id, text, key):
    system = "ثانوية عامة مصرية" if key == "plan_th" else "باكالوريا مغربية"
    tg.typing(chat_id)
    reply = ask("النظام: %s. طلب المستخدم: %s" % (system, text), PLAN_PROMPT)
    for chunk in tg.split_text("🗓 <b>جدولك:</b>\n\n" + esc(reply)):
        tg.send(chat_id, chunk, html=True, kb=stu_back_kb())


def spell(tg, chat_id, text):
    tg.typing(chat_id)
    reply = ask(text, SPELL_PROMPT)
    for chunk in tg.split_text("✍️ " + esc(reply)):
        tg.send(chat_id, chunk, html=True, kb=stu_back_kb())


# ---------------- الحاسبة العلمية ----------------
FUNCS = {
    "sqrt": math.sqrt,
    "sin": lambda x: math.sin(math.radians(x)),
    "cos": lambda x: math.cos(math.radians(x)),
    "tan": lambda x: math.tan(math.radians(x)),
    "log": math.log10,
    "ln": math.log,
    "abs": abs,
}
CONSTS = {"pi": math.pi, "e": math.e}
PREC = {"+": 1, "-": 1, "*": 2, "/": 2, "%": 2, "^": 3, "u": 4}


def calc_eval(expr):
    tokens = re.findall(r"\d+(?:\.\d+)?|[a-zA-Z]+|[+\-*/^%()]", expr.replace(" ", ""))
    out, ops = [], []
    previous = None

    def apply_op():
        op = ops.pop()
        if op in FUNCS:
            out.append(FUNCS[op](out.pop()))
            return
        if op == "u":
            out.append(-out.pop())
            return
        b = out.pop()
        a = out.pop()
        if op == "+":
            out.append(a + b)
        elif op == "-":
            out.append(a - b)
        elif op == "*":
            out.append(a * b)
        elif op == "/":
            out.append(a / b)
        elif op == "%":
            out.append(a % b)
        else:
            out.append(a ** b)

    for token in tokens:
        low = token.lower()
        if token[0].isdigit():
            out.append(float(token))
            previous = "num"
        elif low in CONSTS:
            out.append(CONSTS[low])
            previous = "num"
        elif low in FUNCS:
            ops.append(low)
            previous = "fn"
        elif token == "(":
            ops.append(token)
            previous = "lp"
        elif token == ")":
            while ops and ops[-1] != "(":
                apply_op()
            if not ops:
                raise ValueError("قوس ناقص")
            ops.pop()
            if ops and ops[-1] in FUNCS:
                apply_op()
            previous = "num"
        else:
            op = token
            if token == "-" and (previous is None or previous in ("op", "lp", "fn")):
                op = "u"
            while (ops and ops[-1] != "(" and PREC.get(ops[-1], 0) >= PREC[op]
                   and op not in ("^", "u")):
                apply_op()
            ops.append(op)
            previous = "op"
    while ops:
        apply_op()
    if len(out) != 1:
        raise ValueError("صيغة غلط")
    return out[0]


def calc(tg, chat_id, text):
    try:
        result = calc_eval(text)
        pretty = 0 if abs(result) < 1e-10 else round(result, 10)
        if isinstance(pretty, float) and pretty == int(pretty):
            pretty = int(pretty)
        tg.send(chat_id, "🔢 <b>النتيجة: %s</b>" % pretty, html=True, kb=stu_back_kb())
    except Exception:  # noqa: BLE001
        tg.send(chat_id, "مش قادر أفهم المسألة دي، جرب صيغة تانية زي (5+3)*2 🙏",
                kb=stu_back_kb())


# ---------------- تحويل الوحدات ----------------
UNIT_ALIASES = {
    "km": "km", "كم": "km", "كيلو": "km", "mile": "mile", "ميل": "mile",
    "m": "m", "متر": "m", "ft": "ft", "قدم": "ft",
    "cm": "cm", "سم": "cm", "inch": "in", "بوصة": "in", "in": "in",
    "kg": "kg", "كجم": "kg", "كيلوجرام": "kg", "lb": "lb", "باوند": "lb", "رطل": "lb",
    "g": "g", "جرام": "g", "oz": "oz", "أونصة": "oz",
    "l": "l", "لتر": "l", "gal": "gal", "جالون": "gal",
    "c": "c", "مئوية": "c", "f": "f", "فهرنهايت": "f",
}
UNIT_RATES = {"km_mile": 0.621371, "mile_km": 1.60934, "m_ft": 3.28084, "ft_m": 0.3048,
              "cm_in": 0.393701, "in_cm": 2.54, "kg_lb": 2.20462, "lb_kg": 0.453592,
              "g_oz": 0.035274, "oz_g": 28.3495, "l_gal": 0.264172, "gal_l": 3.78541}


def units(tg, chat_id, text):
    number = re.search(r"(\d+(?:[.,]\d+)?)", text)
    words = re.findall(r"[a-z]+|[\u0600-\u06FF]+", text.lower())
    if not number or len(words) < 2:
        tg.send(chat_id, "ابعت مثلًا: 10 km mile 🙏", kb=stu_back_kb())
        return
    value = float(number.group(1).replace(",", "."))
    mapped = [UNIT_ALIASES[w] for w in words if w in UNIT_ALIASES]
    if len(mapped) < 2:
        tg.send(chat_id, "الوحدات دي مش معروفة عندي 🙏", kb=stu_back_kb())
        return
    source, target = mapped[0], mapped[1]
    if source == "c" and target == "f":
        result = value * 9 / 5 + 32
    elif source == "f" and target == "c":
        result = (value - 32) * 5 / 9
    elif UNIT_RATES.get("%s_%s" % (source, target)) is not None:
        result = value * UNIT_RATES["%s_%s" % (source, target)]
    else:
        tg.send(chat_id, "التحويل ده مش مدعوم، المدعوم: km mile, m قدم, cm بوصة, kg باوند, "
                         "g أونصة, l جالون, c f 🙏", kb=stu_back_kb())
        return
    tg.send(chat_id, "📏 <b>%s %s = %s %s</b>" % (value, source, round(result, 4), target),
            html=True, kb=stu_back_kb())


# ---------------- عمر + واتساب ----------------
def age(tg, chat_id, text):
    import datetime

    match = re.search(r"(\d{1,4})[/\-.](\d{1,2})[/\-.](\d{1,4})", text)
    if not match:
        tg.send(chat_id, "مش فاهم التاريخ، ابعته بالشكل ده: 15/6/2007 🙏", kb=svc_back_kb())
        return
    if len(match.group(1)) == 4:
        year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    else:
        day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    try:
        birth = datetime.date(year, month, day)
    except ValueError:
        tg.send(chat_id, "التاريخ ده مش مظبوط، جرب تاني 🙏", kb=svc_back_kb())
        return
    today = datetime.date.today()
    if year < 1900 or birth > today:
        tg.send(chat_id, "التاريخ ده مش مظبوط، جرب تاني 🙏", kb=svc_back_kb())
        return
    years = today.year - birth.year
    months = today.month - birth.month
    days = today.day - birth.day
    if days < 0:
        months -= 1
        previous_month = today.replace(day=1) - datetime.timedelta(days=1)
        days += previous_month.day
    if months < 0:
        years -= 1
        months += 12
    tg.send(chat_id, "🧮 <b>عمرك:</b>\n\n<b>%d سنة و %d شهر و %d يوم</b> 🎂"
            % (years, months, days), html=True, kb=svc_back_kb())


def whatsapp(tg, chat_id, text):
    digits = re.sub(r"\D", "", text)
    if digits.startswith("00"):
        digits = digits[2:]
    if not 8 <= len(digits) <= 15:
        tg.send(chat_id, "الرقم ده مش مظبوط، ابعته بالكود الدولي زي 201221043832 🙏",
                kb=svc_back_kb())
        return
    tg.send(chat_id, "📱 <b>رابط واتساب:</b>\n\nhttps://wa.me/" + digits,
            html=True, kb=svc_back_kb())


def drug(tg, chat_id, text):
    tg.typing(chat_id)
    reply = ask(text, DRUG_PROMPT)
    for chunk in tg.split_text("💊 " + reply):
        tg.send(chat_id, chunk, kb=svc_back_kb())


def fact_of_day(tg, chat_id, message_id):
    daily(tg, chat_id, message_id, FACTS, "💡 <b>معلومة اليوم</b>")


def tip_of_day(tg, chat_id, message_id):
    daily(tg, chat_id, message_id, TIPS, "📌 <b>نصيحة مذاكرة</b>")




import re



def pdf_retry_state(user_id):
    """نرجّع حالة «تلخيص محاضرات» عشان يبعت الملف تاني من غير ما يبدأ من الأول."""
    if user_id:
        try:
            MIDO_STORE.set("state:%s" % user_id, "pdf_summary", 600)
        except Exception:  # noqa: BLE001
            pass


def pdf_summary(tg, chat_id, document, user_id=None):
    try:
        name = document.get("file_name") or "file.pdf"
        mime = (document.get("mime_type") or "").lower()
        looks_pdf = mime == "application/pdf" or name.lower().endswith(".pdf")
        # تلجرام بيبعت كتير من الـ PDF بنوع application/octet-stream، فبنقبل النوع
        # الغامض ونأكد من أول بايتات الملف نفسها (%PDF-).
        vague = (not mime) or "octet-stream" in mime or mime == "binary/octet-stream"
        if not looks_pdf and not vague:
            tg.send(chat_id, "ده مش ملف PDF، ابعت ملف PDF 🙏", kb=back_kb())
            pdf_retry_state(user_id)
            return
        if (document.get("file_size") or 0) > 10000000:
            tg.send(chat_id, "الملف كبير أوي (الحد 10 ميجا) 🙏", kb=back_kb())
            pdf_retry_state(user_id)
            return
        tg.send(chat_id, "📚 بقرا الملف... ثانية واحدة")
        data = tg.get_file_bytes(document["file_id"])
        if not looks_pdf and data[:5] != b"%PDF-":
            tg.send(chat_id, "ده مش ملف PDF، ابعت ملف PDF 🙏", kb=back_kb())
            pdf_retry_state(user_id)
            return
        text = pdf_reader_text(data)
        if len(text) < 100:
            tg.send(chat_id, "مقدرتش أطلع نص كفاية من الملف ده. غالبًا سكان (صور مش نص) "
                             "أو بصيغة مش مدعومة. جرب ملف PDF نصي 🙏", kb=back_kb())
            pdf_retry_state(user_id)
            return
        tg.typing(chat_id)
        reply = ask(text[:30000], SUMMARY_PROMPT)
        for chunk in tg.split_text("📚 <b>ملخص %s</b>\n\n%s" % (esc(name), esc(reply))):
            tg.send(chat_id, chunk, html=True)
    except Exception as error:  # noqa: BLE001
        print("[pdf] %s" % error, flush=True)
        tg.send(chat_id, "حصلت مشكلة في قراية الملف، جرب تاني 🙏", kb=back_kb())


def transcribe(tg, chat_id, file_id, mime, size):
    try:
        if size > 19000000:
            tg.send(chat_id, "الملف كبير أوي (الحد 19 ميجا) 🙏", kb=back_kb())
            return
        tg.send(chat_id, "🎙 بسمع التسجيل وبفرّغه... استنى شوية")
        data = tg.get_file_bytes(file_id)
        encoded = base64.b64encode(data).decode("ascii")
        reply = ask_media(TRANSCRIBE_PROMPT, mime, encoded)
        for chunk in tg.split_text("🎙 <b>التفريغ:</b>\n\n" + esc(reply)):
            tg.send(chat_id, chunk, html=True)
    except Exception as error:  # noqa: BLE001
        print("[transcribe] %s" % error, flush=True)
        tg.send(chat_id, "مقدرتش أفرّغ التسجيل ده، جرب تسجيل أوضح أو أقصر 🙏", kb=back_kb())


def transcribe_url(tg, chat_id, link):
    import urllib.request

    try:
        url = link
        drive = re.search(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:[^ ]*&)?id=)([\w-]+)", link)
        if drive:
            url = ("https://drive.usercontent.google.com/download?export=download&confirm=t&id="
                   + drive.group(1))
        tg.send(chat_id, "🎙 بحمّل الملف من اللينك وبفرّغه... ممكن ياخد شوية")
        request = urllib.request.Request(url, headers={"User-Agent": "MidoBot/1.0"})
        with urllib.request.urlopen(request, timeout=120) as response:
            content_type = (response.headers.get("Content-Type") or "").split(";")[0].strip()
            data = response.read(40000000)
        if content_type == "text/html" or not data:
            tg.send(chat_id, "اللينك مش رابط مباشر لملف صوت/فيديو (لازم يكون مشارك لأي حد "
                             "باللينك) 🙏", kb=back_kb())
            return
        mime = content_type if content_type and content_type != "application/octet-stream" else "video/mp4"
        encoded = base64.b64encode(data).decode("ascii")
        reply = ask_media(TRANSCRIBE_PROMPT, mime, encoded, timeout=180)
        for chunk in tg.split_text("🎙 <b>التفريغ:</b>\n\n" + esc(reply)):
            tg.send(chat_id, chunk, html=True)
    except Exception as error:  # noqa: BLE001
        print("[transcribe-url] %s" % error, flush=True)
        tg.send(chat_id, "مقدرتش أفرّغ الملف ده 🙏", kb=back_kb())


def imgpdf_start(tg, chat_id, message_id, user_id, store):
    store.set("state:%s" % user_id, "imgpdf", 900)
    store.set("imgpdf:%s" % user_id, [], 900)
    tg.edit(chat_id, message_id,
            "📄 <b>صور إلى PDF</b>\n\nابعت الصور واحدة ورا التانية (لحد 10)، "
            "ولما تخلص دوس «تم إنشاء PDF».",
            html=True,
            kb={"inline_keyboard": [
                [{"text": "✅ تم إنشاء PDF", "callback_data": "imgpdf_done"}],
                [{"text": "❌ إلغاء", "callback_data": "cancel_state"}],
            ]})


def imgpdf_done(tg, chat_id, user_id, store):
    files = store.get("imgpdf:%s" % user_id) or []
    store.delete("imgpdf:%s" % user_id)
    store.delete("state:%s" % user_id)
    if not files:
        tg.send(chat_id, "مفيش صور اتبعتت، جرب تاني من الخدمات 🙏", kb=svc_back_kb())
        return
    try:
        images = []
        for file_id in files:
            data = tg.get_file_bytes(file_id)
            images.append((data, jpeg_size(data)))
        pdf = build_pdf(images)
        tg.upload("sendDocument", chat_id, "document", "images.pdf", pdf,
                  "application/pdf",
                  caption="📄 الـ PDF بتاعك جاهز (%d صفحة) ✅" % len(images))
    except Exception as error:  # noqa: BLE001
        print("[imgpdf] %s" % error, flush=True)
        tg.send(chat_id, "حصلت مشكلة في إنشاء الـ PDF، جرب تاني 🙏", kb=svc_back_kb())


def tts(tg, chat_id, text):
    if len(text) > 250:
        tg.send(chat_id, "النص طويل، خليه أقل من 250 حرف 🙏", kb=svc_back_kb())
        return
    arabic = bool(re.search(r"[\u0600-\u06FF]", text))
    audio = tts_mp3(text, arabic)



# ==================================================================
# ربط ميدو بالبوت: عميل تيليجرام واحد، مشغّل سكريبتات واحد، لوحة أدمن واحدة
# ==================================================================

class MidoTG(object):
    """نفس عميل تيليجرام اللي فوق بس بالشكل اللي كود ميدو بيتعامل بيه."""

    def call(self, method, params=None, timeout=30):
        try:
            return {"ok": True, "result": api(method, **(params or {}))}
        except Exception as exc:
            say("ميدو —", method, exc)
            return {"ok": False, "description": str(exc)}

    @staticmethod
    def split_text(text):
        chunks = []
        rest = text or ""
        while len(rest) > 4000:
            cut = rest.rfind("\n", 0, 4000)
            if cut < 2000:
                cut = 4000
            chunks.append(rest[:cut])
            rest = rest[cut:]
        if rest:
            chunks.append(rest)
        return chunks

    def send(self, chat_id, text, html=False, kb=None, no_preview=False):
        text = (text or "").strip("\n")
        if not chat_id or not text:
            return None
        markup = kb
        for chunk in self.split_text(text):
            params = {"chat_id": chat_id, "text": chunk}
            if html:
                params["parse_mode"] = "HTML"
            if no_preview:
                params["link_preview_options"] = {"is_disabled": True}
            if markup is not None:
                params["reply_markup"] = markup
            try:
                api("sendMessage", **params)
            except Exception as exc:
                say("ميدو sendMessage:", exc)
                break
            markup = None
        return None

    def edit(self, chat_id, message_id, text, html=False, kb=None, no_preview=False):
        if message_id:
            params = {"chat_id": chat_id, "message_id": message_id,
                      "text": (text or "")[:4000]}
            if html:
                params["parse_mode"] = "HTML"
            if no_preview:
                params["link_preview_options"] = {"is_disabled": True}
            if kb is not None:
                params["reply_markup"] = kb
            try:
                api("editMessageText", **params)
                return
            except Exception as exc:
                say("ميدو editMessageText:", exc)
        self.send(chat_id, text, html=html, kb=kb, no_preview=no_preview)

    def answer_callback(self, callback_id, text=None, alert=False):
        params = {"callback_query_id": callback_id}
        if text:
            params["text"] = text
            params["show_alert"] = bool(alert)
        try:
            api("answerCallbackQuery", **params)
        except Exception as exc:
            say("ميدو answerCallbackQuery:", exc)

    def typing(self, chat_id):
        try:
            api("sendChatAction", chat_id=chat_id, action="typing")
        except Exception:
            pass

    def get_file_bytes(self, file_id):
        return download(file_id)

    def upload(self, method, chat_id, field, filename, blob, content_type,
               caption=None, extra=None):
        boundary = "----mido%d" % int(time.time() * 1000)
        parts = []
        for key, value in (extra or {}).items():
            parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                          % (boundary, key, value)).encode("utf-8"))
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n%s\r\n"
                      % (boundary, chat_id)).encode("utf-8"))
        if caption:
            parts.append(("--%s\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n%s\r\n"
                          % (boundary, caption)).encode("utf-8"))
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                      "Content-Type: %s\r\n\r\n"
                      % (boundary, field, filename, content_type)).encode("utf-8"))
        parts.append(blob)
        parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
        request = urllib.request.Request(
            "%s/bot%s/%s" % (API_BASE, TELEGRAM_BOT_TOKEN, method),
            data=b"".join(parts),
            headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
        with urllib.request.urlopen(request, timeout=TIMEOUT + 60) as response:
            return json.loads(response.read().decode("utf-8"))


MIDO_TG = MidoTG()


class MidoInline(MidoTG):
    """نفس عميل ميدو، بس أول رد بيستبدل رسالة معيّنة بدل ما يبعت رسالة جديدة.

    كده اللمسة بتحوّل الرسالة لـ«جاري…» والنتيجة بتحل مكانها في نفس الرسالة.
    """

    MEDIA = ("sendPhoto", "sendAudio", "sendVoice", "sendDocument",
             "sendVideo", "sendAnimation")

    def __init__(self, chat_id, message_id):
        self.chat_id = chat_id
        self.message_id = message_id
        self.done = False

    def send(self, chat_id, text, html=False, kb=None, no_preview=False):
        if not self.done and self.message_id and chat_id == self.chat_id:
            self.done = True
            return self.edit(self.chat_id, self.message_id, text, html=html,
                             kb=kb, no_preview=no_preview)
        return MidoTG.send(self, chat_id, text, html=html, kb=kb,
                           no_preview=no_preview)

    def call(self, method, params=None, timeout=30):
        params = params or {}
        if (not self.done and self.message_id and method in self.MEDIA
                and params.get("chat_id") == self.chat_id):
            self.done = True
            self.edit(self.chat_id, self.message_id, "✅ <b>تم</b>", html=True,
                      kb=params.get("reply_markup"))
        return MidoTG.call(self, method, params, timeout)


MIDO_AREA_EMOJI = {"ai": "🤖", "stu": "🎓", "svc": "🧰", "isl": "🕌"}

MIDO_STUDENT_KEYS = {"quiz", "quiz_th", "quiz_bac", "flash_th", "flash_bac",
                     "plan_th", "plan_bac", "spell"}
MIDO_ISLAM_KEYS = {"pray", "quran_audio", "ayah", "azkar", "ramadan"}
MIDO_SLOW_KEYS = {"weather", "wiki", "tr", "short", "qr", "aiimg", "dns", "yt",
                  "pray", "quran_audio", "tts", "article", "cv", "drug", "tginfo",
                  "emailcheck", "quiz", "quiz_th", "quiz_bac", "flash_th",
                  "flash_bac", "plan_th", "plan_bac", "spell"}


def mido_area_of(key):
    if key in MIDO_STUDENT_KEYS:
        return "stu"
    if key in MIDO_ISLAM_KEYS:
        return "isl"
    if key == "ai":
        return "ai"
    return "svc"


def mido_busy_text(area):
    return "%s ⏳ <b>جاري...</b>" % MIDO_AREA_EMOJI.get(area, "⏳")


def mido_busy_run(chat_id, message_id, area, work):
    """يحوّل الرسالة لـ«جاري…» ويشغّل الشغل في الخلفية، وأول نتيجة بتحل مكانها."""
    tg = MidoInline(chat_id, message_id)
    if message_id:
        tg.edit(chat_id, message_id, mido_busy_text(area), html=True,
                kb={"inline_keyboard": [[_btn("⬅ رجوع", "menu")]]})

    def run():
        try:
            work(tg)
        except Exception as exc:
            say("ميدو جاري:", exc)
            tg.send(chat_id, "حصلت مشكلة بسيطة 🙏\nجرّب تاني، أو اختار من القائمة.",
                    kb=back_kb())

    threading.Thread(target=run, daemon=True).start()


def mido_busy_message(chat_id, area, text=None):
    """رسالة «جاري…» جديدة، وبترجع رقمها عشان النتيجة تحل مكانها."""
    try:
        result = api("sendMessage", chat_id=chat_id, text=text or mido_busy_text(area),
                     parse_mode="HTML")
        return (result or {}).get("message_id")
    except Exception as exc:
        say("ميدو جاري sendMessage:", exc)
        return None


def mido_slow_message(chat_id, area, work):
    mido_busy_run(chat_id, mido_busy_message(chat_id, area), area, work)


class MidoStore(object):
    """تخزين مؤقت بحياة محددة (زي store بتاع ميدو): سياق المحادثة وحالة الخدمة."""

    def __init__(self, path=None):
        self.path = path
        self.lock = threading.Lock()
        self.data = {}

    def _purge(self):
        now = time.time()
        for key in list(self.data):
            value = self.data[key]
            if isinstance(value, dict) and value.get("exp") and value["exp"] < now:
                self.data.pop(key, None)

    def _flush(self):
        if not self.path:
            return
        try:
            with self.lock:
                snapshot = dict(self.data)
            with open(self.path + ".tmp", "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, ensure_ascii=False)
            os.replace(self.path + ".tmp", self.path)
        except Exception:
            pass

    def get(self, key, default=None):
        with self.lock:
            self._purge()
            item = self.data.get(key)
            if not item:
                return default
            return item.get("value", default)

    def set(self, key, value, ttl=None):
        with self.lock:
            self.data[key] = {"value": value,
                              "exp": time.time() + ttl if ttl else None}
        self._flush()

    def delete(self, key):
        with self.lock:
            self.data.pop(key, None)
        self._flush()


MIDO_HOME = os.path.dirname(os.path.abspath(__file__))
MIDO_STORE = MidoStore(os.path.join(MIDO_HOME, "mido_state.json"))
MIDO_HIDDEN_FILE = os.path.join(MIDO_HOME, "mido_hidden.json")
MIDO_HIDDEN = set()

MIDO_KEYS = ("mido_ai", "mido_stu", "mido_svc", "mido_isl")

MIDO_SECTIONS = [
    {"key": "mido_ai", "label": "🤖 المساعد الذكي", "items": []},
    {"key": "mido_stu", "label": "🎓 قسم الطالب", "items": []},
    {"key": "mido_svc", "label": "🧰 خدمات أخرى", "items": []},
    {"key": "mido_isl", "label": "🕌 إسلاميات", "items": []},
]

MIDO_ADMIN_ITEMS = [
    ("mido_ai", "المساعد الذكي"),
    ("mido_stu", "قسم الطالب"),
    ("mido_svc", "خدمات أخرى"),
    ("mido_isl", "إسلاميات"),
]


def mido_hidden():
    return set(MIDO_HIDDEN)


def mido_apply_hidden():
    """أقسام ميدو بتتضاف لآخر القائمة الرئيسية، والمخفي منها بيختفي."""
    MENU[:] = [section for section in MENU if section.get("key") not in MIDO_KEYS]
    MENU.extend([section for section in MIDO_SECTIONS
                 if section["key"] not in MIDO_HIDDEN])


def mido_save_hidden(hidden):
    global MIDO_HIDDEN
    MIDO_HIDDEN = set(hidden)
    mido_apply_hidden()
    try:
        with open(MIDO_HIDDEN_FILE, "w", encoding="utf-8") as handle:
            json.dump(sorted(MIDO_HIDDEN), handle, ensure_ascii=False)
    except Exception as exc:
        say("حفظ إخفاء أقسام ميدو:", exc)


def mido_load_hidden():
    global MIDO_HIDDEN
    try:
        with open(MIDO_HIDDEN_FILE, encoding="utf-8") as handle:
            loaded = json.load(handle)
        if isinstance(loaded, list):
            MIDO_HIDDEN = {str(item) for item in loaded if item in MIDO_KEYS}
    except Exception:
        MIDO_HIDDEN = set()
    mido_apply_hidden()


# ---------------- حالة الخدمة والمساعد ----------------

def mido_set_state(user_id, chat_id, message_id, key, prompt=None):
    MIDO_STORE.set("state:%s" % user_id, key, 600)
    MIDO_TG.edit(chat_id, message_id, prompt or SERVICE_PROMPTS.get(key, ""),
                 html=True, kb=cancel_state_kb())


def mido_clear_state(user_id):
    """خروج من وضع ميدو: نشيل حالة الخدمة وسياق المساعد."""
    MIDO_STORE.delete("state:%s" % user_id)
    MIDO_STORE.delete("imgpdf:%s" % user_id)
    MIDO_STORE.delete("ai:%s" % user_id)


def mido_ai_kb():
    return {"inline_keyboard": [[_btn("🆕 محادثة جديدة", "m:new")],
                                [_btn("⬅ رجوع", "menu")]]}


MIDO_AI_FORMAT = (
    "تنظيم الرد: أول سطر يكون إجابة مباشرة وقصيرة، وملفوف بين <b> و</b> عشان يطلع عريض. "
    "بعد كده فقرات قصيرة، وبين كل فقرة والتانية سطر فاضي. "
    "لو الرد فيه قايمة، كل عنصر في سطر لوحده وبادئ بـ «• ». "
    "ممنوع خالص تستخدم نجوم ** أو ## أو أي علامات ماركداون، استخدم وسوم <b> و<i> بس. "
    "وفي آخر الرد، وبعد سطر فاضي، اكتب من ٢ لـ ٣ أسئلة متابعة قصيرة (أقل من ٣٥ حرف) "
    "تناسب اللي اتكلمتوا فيه، وكل سؤال في سطر لوحده وبالشكل ده بالظبط: "
    "[[SUGGEST]] السؤال"
)

MIDO_AI_SYSTEM = SYSTEM_PROMPT + "\n" + MIDO_AI_FORMAT


def mido_split_suggestions(reply):
    """نفصل أسئلة المتابعة اللي الموديل بيرجعها عن نص الرد."""
    body, suggestions = [], []
    for line in (reply or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("[[SUGGEST]]"):
            question = stripped[len("[[SUGGEST]]"):].strip(" :-–\t")
            if question:
                suggestions.append(question[:60])
            continue
        body.append(line)
    return "\n".join(body).strip(), suggestions[:3]


def mido_format_answer(raw):
    """تنسيق مناسب للموبايل: عنوان عريض، فقرات قصيرة، نقاط، ومن غير ماركداون باين."""
    text = html.escape(raw or "", quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<b>\1</b>", text)
    text = re.sub(r"__(.+?)__", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"(?m)^\s*#{1,6}\s*", "", text)
    text = re.sub(r"(?m)^\s*[\*\-–]\s+", "• ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        if "<b>" not in line and len(lines) > 1 and len(line.strip()) <= 90:
            lines[index] = "<b>%s</b>" % line.strip()
        break
    return "\n".join(lines)


def mido_suggest_kb(suggestions):
    rows = [[_btn("💡 " + question, "m:sug:%d" % index)]
            for index, question in enumerate((suggestions or [])[:3])]
    rows.append([_btn("🆕 محادثة جديدة", "m:new"), _btn("⬅ رجوع", "menu")])
    return {"inline_keyboard": rows}


def mido_ai_reply(chat_id, user_id, text):
    tg = MIDO_TG
    if not have_keys():
        return tg.send(chat_id,
                       "المساعد الذكي مش متظبط دلوقتي 🙏\n"
                       "المالك محتاج يضيف متغير GEMINI_API_KEY في إعدادات الخدمة.",
                       kb=back_kb())
    history = MIDO_STORE.get("chat:%s" % user_id) or []
    if not isinstance(history, list):
        history = []
    history = [item for item in history if isinstance(item, dict)][-12:]

    box = {}

    def work():
        try:
            box["reply"] = ask(text, MIDO_AI_SYSTEM, history)
        except Exception as exc:
            box["error"] = exc

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    tg.typing(chat_id)
    waited = 0.0
    while worker.is_alive() and waited < 5.0:
        time.sleep(0.5)
        waited += 0.5
        tg.typing(chat_id)
    busy_id = None
    if worker.is_alive():
        busy_id = mido_busy_message(chat_id, "ai", "🤖 <b>لسه بفكر...</b>")
        while worker.is_alive():
            time.sleep(0.8)
            tg.typing(chat_id)
    worker.join(timeout=1)

    if "error" in box:
        say("ميدو مساعد:", box["error"])
        line = ("المساعد مش قادر يرد دلوقتي 🙏\n"
                "جرّب تاني بعد شوية، أو اختار من القائمة.")
        if busy_id:
            tg.edit(chat_id, busy_id, line, html=True, kb=back_kb())
        else:
            tg.send(chat_id, line, kb=back_kb())
        return

    body, suggestions = mido_split_suggestions(box.get("reply") or "")
    body = mido_format_answer(body)
    if not body:
        body = "مفيش رد واضح من المساعد 🙏\nجرّب تصيغ السؤال بطريقة تانية."
    if suggestions:
        MIDO_STORE.set("sug:%s" % user_id, suggestions, 3600)
    keyboard = mido_suggest_kb(suggestions)

    history.append({"role": "user", "parts": [{"text": text[:6000]}]})
    history.append({"role": "model",
                    "parts": [{"text": (box.get("reply") or "")[:6000]}]})
    history = history[-12:]
    while len(history) > 2 and len(str(history)) > 18000:
        history = history[2:]
    MIDO_STORE.set("chat:%s" % user_id, history, 86400)

    chunks = tg.split_text(body)
    if busy_id:
        tg.edit(chat_id, busy_id, chunks[0], html=True,
                kb=keyboard if len(chunks) == 1 else None)
        chunks = chunks[1:]
    for index, chunk in enumerate(chunks):
        tg.send(chat_id, chunk, html=True,
                kb=keyboard if index == len(chunks) - 1 else None)


# ---------------- شاشات الأقسام ----------------

def mido_open_section(key, chat_id, user_id, message_id, admin=False):
    tg = MIDO_TG
    hidden = mido_hidden()
    if key in hidden:
        return tg.send(chat_id, "القسم ده مش متاح حاليًا 🙏")
    if key == "mido_ai":
        MIDO_STORE.set("ai:%s" % user_id, "1", 86400)
        return tg.edit(chat_id, message_id, AI_MSG, html=True, kb=mido_ai_kb())
    if key == "mido_stu":
        return tg.edit(chat_id, message_id,
                       "🎓 <b>قسم الطالب</b>\n\nأدوات للمذاكرة والامتحانات، "
                       "ثانوية عامة وباكالوريا 👇", html=True, kb=student_kb(hidden))
    if key == "mido_svc":
        return tg.edit(chat_id, message_id, SVC_MENU_MSG, html=True,
                       kb=services_kb(hidden))
    if key == "mido_isl":
        return tg.edit(chat_id, message_id, "🕌 <b>إسلاميات</b>\n\nاختار اللي عايزه:",
                       html=True, kb=isl_kb())


def mido_home(chat_id, message_id, admin):
    MIDO_TG.edit(chat_id, message_id, start_card(), html=True,
                 kb=home_keyboard(admin))


# ---------------- لوحة الأدمن (جوّه قسم الصلاحيات) ----------------

def mido_admin_kb(hidden):
    rows = []
    for key, label in MIDO_ADMIN_ITEMS:
        mark = "🚫" if key in hidden else "✅"
        rows.append([_btn("%s %s" % (mark, label), "adm:mt:" + key)])
    rows.append([_btn("⬅ رجوع", "adm:list")])
    return {"inline_keyboard": rows}


def mido_admin_show(chat_id):
    send(chat_id, HID_MSG, keyboard=mido_admin_kb(mido_hidden()),
         markdown_html=True)


# ---------------- الأزرار ----------------

MIDO_DATA = {
    "menu", "m:new", "ai", "stu", "svc", "isl", "quiz", "quiz_th", "quiz_bac",
    "stu_sum", "sum_th", "sum_bac", "stu_countdown", "stu_flash", "flash_th",
    "flash_bac", "flash_show", "stu_plan", "plan_th", "plan_bac", "stu_spell",
    "stu_calc", "stu_units", "stu_fact", "stu_tip", "pdf_summary", "transcribe",
    "cancel_state", "imgpdf_done",
}


def mido_callback(data, chat_id, user_id, message_id, admin, user):
    """بيرجع True لو الزرار بتاع ميدو، وغير كده البوت بيكمّل عادي."""
    tg = MIDO_TG
    hidden = mido_hidden()

    # لوحة الأدمن: إظهار وإخفاء أقسام ميدو (جوّه قسم الصلاحيات)
    if data == "adm:mh" or data.startswith("adm:mt:"):
        if not gate_admin(user):
            send(chat_id, "الصلاحيات للأدمن بس.")
            return True
        if data == "adm:mh":
            mido_admin_show(chat_id)
            return True
        key = data[7:]
        if key not in MIDO_KEYS:
            mido_admin_show(chat_id)
            return True
        if key in hidden:
            hidden.discard(key)
        else:
            hidden.add(key)
        mido_save_hidden(hidden)
        mido_admin_show(chat_id)
        return True

    # قسم من القائمة الرئيسية
    if data.startswith("sec:") and data[4:] in MIDO_KEYS:
        if not gate_open(user):
            return False
        mido_open_section(data[4:], chat_id, user_id, message_id, admin)
        return True

    # سؤال متابعة اتختار من زراير المساعد
    if data.startswith("m:sug:"):
        if not gate_open(user):
            return False
        try:
            index = int(data[6:])
        except ValueError:
            index = 0
        suggestions = MIDO_STORE.get("sug:%s" % user_id) or []
        if index >= len(suggestions):
            tg.edit(chat_id, message_id,
                    "الاقتراح ده خلص 🙏\nاكتب سؤالك عادي، أو اختار من القائمة.",
                    html=True, kb=mido_ai_kb())
            return True
        question = suggestions[index]
        try:
            api("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
                reply_markup=mido_ai_kb())
        except Exception as exc:
            say("ميدو اقتراح:", exc)
        threading.Thread(target=mido_ai_reply, args=(chat_id, user_id, question),
                         daemon=True).start()
        return True

    if not (data in MIDO_DATA or data.startswith("svc_")):
        return False
    if not gate_open(user):
        return False

    if data == "menu":
        mido_clear_state(user_id)
        mido_home(chat_id, message_id, admin)
        return True
    if data == "m:new":
        MIDO_STORE.delete("chat:%s" % user_id)
        MIDO_STORE.delete("state:%s" % user_id)
        tg.edit(chat_id, message_id,
                "🆕 <b>محادثة جديدة</b>\n\nتمام، مسحت سياق المحادثة ونبدأ من جديد 🙂",
                html=True, kb=mido_ai_kb())
        return True
    if data == "ai":
        mido_open_section("mido_ai", chat_id, user_id, message_id, admin)
        return True
    if data == "stu":
        mido_open_section("mido_stu", chat_id, user_id, message_id, admin)
        return True
    if data == "svc":
        mido_open_section("mido_svc", chat_id, user_id, message_id, admin)
        return True
    if data == "isl":
        mido_open_section("mido_isl", chat_id, user_id, message_id, admin)
        return True
    if data == "cancel_state":
        MIDO_STORE.delete("state:%s" % user_id)
        MIDO_STORE.delete("imgpdf:%s" % user_id)
        mido_home(chat_id, message_id, admin)
        return True
    if data == "quiz":
        tg.edit(chat_id, message_id, "📝 <b>امتحانات تدريبية وحلولها</b>\n\n"
                "اختار نظامك الأول 👇", html=True, kb=track_kb("quiz"))
        return True
    if data in ("quiz_th", "quiz_bac"):
        system = "ثانوية عامة مصرية" if data == "quiz_th" else "باكالوريا مغربية"
        mido_set_state(user_id, chat_id, message_id, data,
                       QUIZ_ASK + "\n\n(النظام: " + system + ")")
        return True
    if data == "stu_sum":
        tg.edit(chat_id, message_id, "🧮 <b>حاسبة المجموع</b>\n\nاختار نظامك 👇",
                html=True, kb=track_kb("sum"))
        return True
    if data == "sum_th":
        mido_set_state(user_id, chat_id, message_id, data,
                       "🧮 <b>حاسبة مجموع الثانوية العامة</b>\n\nابعت درجاتك بالشكل ده:\n"
                       "عربي 70 انجليزي 60 فيزيا 55 كيمياء 60 أحياء 55 جبر 30 هندسة 30\n"
                       "(المجموع الكلي 410)")
        return True
    if data == "sum_bac":
        mido_set_state(user_id, chat_id, message_id, data,
                       "🧮 <b>حاسبة معدل الباكالوريا</b>\n\nابعت نقط المواد من 20 بالشكل ده:\n"
                       "رياضيات 15 فيزياء 14 عربية 12 فرنسية 13")
        return True
    if data == "stu_countdown":
        countdown(tg, chat_id, message_id)
        return True
    if data == "stu_flash":
        tg.edit(chat_id, message_id, "📇 <b>مراجعة سريعة</b>\n\nاختار نظامك 👇",
                html=True, kb=track_kb("flash"))
        return True
    if data in ("flash_th", "flash_bac"):
        mido_set_state(user_id, chat_id, message_id, data,
                       "📇 <b>مراجعة سريعة</b>\n\nقولي المادة أو الدرس، "
                       "مثال: «فيزياء - الكهربية» أو «تاريخ - الحملة الفرنسية»")
        return True
    if data == "flash_show":
        answers = MIDO_STORE.get("flash:%s" % chat_id)
        MIDO_STORE.delete("flash:%s" % chat_id)
        if answers:
            tg.send(chat_id, "✅ <b>الإجابات:</b>\n\n" + answers, html=True,
                    kb=stu_back_kb())
        else:
            tg.send(chat_id, "مفيش مراجعة شغالة، ابدأ واحدة من قسم الطالب 🙂",
                    kb=stu_back_kb())
        return True
    if data == "stu_plan":
        tg.edit(chat_id, message_id, "🗓 <b>جدول مذاكرة</b>\n\nاختار نظامك 👇",
                html=True, kb=track_kb("plan"))
        return True
    if data in ("plan_th", "plan_bac"):
        mido_set_state(user_id, chat_id, message_id, data,
                       "🗓 <b>جدول مذاكرة</b>\n\nابعت موادك وعدد ساعاتك في اليوم، "
                       "مثال: «فيزياء وكيمياء وعربي، 6 ساعات يوميًا»")
        return True
    if data == "stu_spell":
        mido_set_state(user_id, chat_id, message_id, "spell",
                       "✍️ <b>تصحيح إملائي ولغوي</b>\n\nابعت النص اللي عايز يتصحح:")
        return True
    if data == "stu_calc":
        mido_set_state(user_id, chat_id, message_id, "calc",
                       "🔢 <b>حاسبة علمية</b>\n\nابعت المسألة، مثال: (5+3)*2^3 أو sqrt(144) + sin(30)\n"
                       "المدعوم: + - * / ^ % أقواس sqrt sin cos tan log ln abs pi e "
                       "(الزوايا بالدرجات)")
        return True
    if data == "stu_units":
        mido_set_state(user_id, chat_id, message_id, "units",
                       "📏 <b>تحويل وحدات</b>\n\nابعت مثلًا: 10 km mile أو 70 kg باوند أو 36 c f\n"
                       "المدعوم: km mile, m قدم, cm بوصة, kg باوند, g أونصة, l جالون, c f")
        return True
    if data == "stu_fact":
        fact_of_day(tg, chat_id, message_id)
        return True
    if data == "stu_tip":
        tip_of_day(tg, chat_id, message_id)
        return True
    if data == "pdf_summary":
        mido_set_state(user_id, chat_id, message_id, "pdf_summary",
                       "📚 <b>تلخيص محاضرات</b>\n\nابعت ملف الـ PDF دلوقتي وهطلعلك ملخص "
                       "منظم بالنقاط.\n(الملفات النصية بس، الاسكان الممسوح مش مدعوم، ولحد 10 ميجا)")
        return True
    if data == "transcribe":
        mido_set_state(user_id, chat_id, message_id, "transcribe",
                       "🎙 <b>تفريغ محاضرات</b>\n\nابعت رسالة صوتية أو ملف صوت/فيديو دلوقتي "
                       "وأنا أفرغهولك نص.\n(لحد 19 ميجا)")
        return True
    if data == "imgpdf_done":
        imgpdf_done(tg, chat_id, user_id, MIDO_STORE)
        return True
    if data.startswith("svc_"):
        mido_service_tap(data[4:], user_id, chat_id, message_id)
        return True
    return False


def mido_service_tap(key, user_id, chat_id, message_id):
    tg = MIDO_TG
    if key in SERVICE_PROMPTS:
        mido_set_state(user_id, chat_id, message_id, key)
        return
    # الخدمات اللي بتاخد وقت: «جاري…» وبعدين النتيجة في نفس الرسالة
    slow = {
        "fx": lambda work: svc_fx(work, chat_id, message_id),
        "crypto": lambda work: svc_crypto(work, chat_id, message_id),
        "news": lambda work: svc_news(work, chat_id, message_id),
        "ayah": lambda work: svc_ayah(work, chat_id, message_id),
        "ramadan": lambda work: svc_ramadan(work, chat_id, message_id),
        "football": lambda work: svc_football(work, chat_id, message_id),
        "wall": lambda work: svc_wallpaper(work, chat_id),
    }
    if key in slow:
        area = "isl" if key in ("ayah", "ramadan") else "svc"
        return mido_busy_run(chat_id, message_id, area, slow[key])
    if key == "azkar":
        tg.edit(chat_id, message_id, AZKAR_MSG, html=True, kb=svc_back_kb())
    elif key == "id":
        tg.edit(chat_id, message_id,
                "🆔 <b>الايدي بتاعك:</b> <code>%s</code>" % user_id,
                html=True, kb=svc_back_kb())
    elif key == "imgpdf":
        imgpdf_start(tg, chat_id, message_id, user_id, MIDO_STORE)
    else:
        tg.edit(chat_id, message_id, "الخدمة دي مش متاحة دلوقتي 🙏", kb=svc_back_kb())


# ---------------- الرسايل والملفات ----------------

def mido_service_input(chat_id, key, text, user_id):
    """رد المستخدم على سؤال خدمة. الخدمات اللي بتاخد وقت بتشتغل في الخلفية."""
    if key in MIDO_SLOW_KEYS:
        return mido_slow_message(
            chat_id, mido_area_of(key),
            lambda work: mido_input_run(work, chat_id, key, text, user_id))
    return mido_input_run(MIDO_TG, chat_id, key, text, user_id)


def mido_input_run(tg, chat_id, key, text, user_id):
    try:
        if key == "weather":
            svc_weather(tg, chat_id, text)
        elif key == "wiki":
            svc_wiki(tg, chat_id, text)
        elif key == "tr":
            svc_translate(tg, chat_id, text)
        elif key == "short":
            svc_short(tg, chat_id, text)
        elif key == "qr":
            svc_qr(tg, chat_id, text)
        elif key == "age":
            age(tg, chat_id, text)
        elif key == "wa":
            whatsapp(tg, chat_id, text)
        elif key == "aiimg":
            svc_ai_image(tg, chat_id, text)
        elif key == "dns":
            svc_dns(tg, chat_id, text)
        elif key == "yt":
            svc_youtube(tg, chat_id, text)
        elif key == "pray":
            svc_pray(tg, chat_id, text)
        elif key == "quran_audio":
            svc_quran_audio(tg, chat_id, text)
        elif key == "tts":
            tts(tg, chat_id, text)
        elif key == "article":
            svc_article(tg, chat_id, text)
        elif key == "cv":
            svc_convert(tg, chat_id, text)
        elif key == "drug":
            drug(tg, chat_id, text)
        elif key == "tginfo":
            svc_tg_info(tg, chat_id, text)
        elif key == "emailcheck":
            svc_email_check(tg, chat_id, text)
        elif key in ("quiz", "quiz_th", "quiz_bac"):
            quiz(tg, chat_id, text, key)
        elif key in ("sum_th", "sum_bac"):
            sum_calc(tg, chat_id, text, "th" if key == "sum_th" else "bac")
        elif key in ("flash_th", "flash_bac"):
            flash(tg, chat_id, text, key, MIDO_STORE)
        elif key in ("plan_th", "plan_bac"):
            plan(tg, chat_id, text, key)
        elif key == "spell":
            spell(tg, chat_id, text)
        elif key == "calc":
            calc(tg, chat_id, text)
        elif key == "units":
            units(tg, chat_id, text)
        elif key == "ai":
            threading.Thread(target=mido_ai_reply, args=(chat_id, user_id, text),
                             daemon=True).start()
        elif key == "transcribe":
            link = (text or "").strip()
            if re.match(r"^https?://\S+$", link):
                transcribe_url(tg, chat_id, link)
            else:
                tg.send(chat_id, "ابعت رسالة صوتية أو ملف صوت/فيديو، أو لينك مباشر "
                                 "للملف 🙏", kb=back_kb())
        elif key == "pdf_summary":
            tg.send(chat_id, "ابعت ملف الـ PDF نفسه وأنا ألخصه 🙏", kb=back_kb())
        elif key == "imgpdf":
            tg.send(chat_id, "ابعت الصور واحدة ورا التانية 👆", kb=cancel_state_kb())
        else:
            tg.send(chat_id, "الخدمة دي خلصت، اختار من القائمة 🙂")
    except Exception as error:
        say("ميدو خدمة %s:" % key, error)
        tg.send(chat_id, "مقدرتش أنفذ الخدمة دي دلوقتي، جرب تاني 🙏", kb=svc_back_kb())


def mido_message(msg, chat_id, user, text, admin):
    """الرسايل النصية: رد على سؤال خدمة، أو كلام للمساعد الذكي."""
    user_id = (user or {}).get("id")
    if not user_id:
        return False
    text = (text or "").strip()
    if text.startswith("/"):
        mido_clear_state(user_id)
        return False
    state = MIDO_STORE.get("state:%s" % user_id)
    if state:
        MIDO_STORE.delete("state:%s" % user_id)
        mido_service_input(chat_id, state, text, user_id)
        return True
    if MIDO_STORE.get("ai:%s" % user_id):
        threading.Thread(target=mido_ai_reply, args=(chat_id, user_id, text),
                         daemon=True).start()
        return True
    return False


def mido_file(msg, chat_id, user_id):
    """الملفات: تلخيص PDF، تفريغ صوت، وتجميع صور في PDF."""
    state = MIDO_STORE.get("state:%s" % user_id)
    if not state:
        return False
    tg = MIDO_TG
    if state == "imgpdf":
        if not msg.get("photo"):
            return False
        photos = MIDO_STORE.get("imgpdf:%s" % user_id) or []
        if len(photos) >= 10:
            tg.send(chat_id, "وصلت للحد الأقصى (10 صور)، دوس «تم إنشاء PDF» 👆")
            return True
        best = msg["photo"][-1]
        if (best.get("file_size") or 0) > 8000000:
            tg.send(chat_id, "الصورة دي كبيرة أوي، ابعتها أصغر 🙏")
            return True
        photos.append(best["file_id"])
        MIDO_STORE.set("imgpdf:%s" % user_id, photos, 900)
        MIDO_STORE.set("state:%s" % user_id, "imgpdf", 900)
        tg.send(chat_id, "📸 وصلت الصورة %d (من 10)" % len(photos))
        return True
    if state == "pdf_summary":
        if not msg.get("document"):
            return False
        MIDO_STORE.delete("state:%s" % user_id)
        pdf_summary(tg, chat_id, msg["document"], user_id)
        return True
    if state == "transcribe":
        source = (msg.get("voice") or msg.get("audio") or msg.get("video_note")
                  or msg.get("video") or msg.get("document"))
        if not source:
            return False
        mime = "audio/mpeg"
        if msg.get("voice"):
            mime = "audio/ogg"
        elif msg.get("video") or msg.get("video_note"):
            mime = "video/mp4"
        elif source.get("mime_type"):
            mime = source["mime_type"]
        MIDO_STORE.delete("state:%s" % user_id)
        transcribe(tg, chat_id, source["file_id"], mime, source.get("file_size") or 0)
        return True
    return False


mido_load_hidden()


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
            if path == "/diag":
                ok, info = websocket_status()
                test_ok, test_out = websocket_selftest()
                return self._ok(json.dumps({
                    "python": sys.version.split()[0],
                    "websocket": ok,
                    "websocket_info": info,
                    "script_check": test_ok,
                    "script_output": test_out,
                }, ensure_ascii=False).encode("utf-8"))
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

    # نتأكد من websocket-client قبل أي تشغيل، ونسجّل الفحص في لوج Render
    ensure_websocket_client()
    websocket_selftest()

    if missing:
        say("ناقص متغيرات:", ", ".join(missing), "— البوت مش هيرد على حد لحد ما تتظبط.")
        while True:
            time.sleep(3600)

    set_commands()

    # قسم الحساب والدعوات (account_panel) على نفس عميل تيليجرام بتاعنا
    if acc_bridge is not None:
        acc_pull()
        try:
            acc_bridge.setup(
                send=lambda chat_id, text, kb, html: send(
                    chat_id, text, keyboard=kb, markdown_html=html),
                edit=_acc_edit,
                answer=_acc_answer,
                member=_acc_member,
                photo=lambda chat_id, photo, caption, kb: send_photo(
                    chat_id, photo, caption, kb),
                owner_id=OWNER_ID or None,
                store_path=ACC_LOCAL,
                me=lambda: api("getMe"),
                menu=MENU,
                available=list_scripts(),
            )
            say("قسم الحساب والدعوات اتظبط.")
            try:
                acc_bridge.gate_selftest(OWNER_ID or None)
            except Exception as exc:      # noqa: BLE001
                say("فحص البوابة:", exc)
            threading.Thread(target=acc_watch, daemon=True).start()
        except Exception as exc:      # noqa: BLE001
            say("قسم الحساب والدعوات مش اتظبط:", exc)
    elif _ACC_ERROR is not None:
        say("قسم الحساب والدعوات مش متاح:", _ACC_ERROR)

    # سكريبتات البوت بتتحفظ في الداتاسيت في الخلفية، عشان الويبهوك مايتأخرش
    def _seed_then_catalog():
        try:
            seed_builtin_scripts()
            names = list_scripts()
            say("سكريبتات الداتاسيت: %d — %s" % (len(names), ", ".join(names) or "مفيش"))
            try:
                raw = hf_request(HF_API % HF_REPO + "/tree/%s?recursive=true" % HF_BRANCH)
                items = json.loads(raw.decode("utf-8")) if raw else []
                paths = [i.get("path") for i in items
                         if isinstance(i, dict) and i.get("type") == "file"]
                say("ملفات الداتاسيت: %d — %s" % (len(paths), ", ".join(sorted(paths))[:1500]))
            except Exception as exc:      # noqa: BLE001
                say("قايمة ملفات الداتاسيت فشلت:", exc)
        finally:
            if acc_bridge is not None:
                try:
                    acc_bridge.set_catalog(MENU, list_scripts())
                except Exception as exc:      # noqa: BLE001
                    say("قايمة شاشات الحساب:", exc)

    threading.Thread(target=_seed_then_catalog, daemon=True).start()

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
