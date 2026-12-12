#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بوت تيليجرام بيشتغل على الموبايل، بنفس شكل بوت Render بالظبط.

ملف واحد. جواه السكربت الأصلي بتاعك، وأول مرة بيبدأ بيحفظه في فولدر scripts
جانبه عشان يبقى ليه زرار زيه زي أي سكربت تاني.

محتاج Python بس. مفيش أي حاجة تتحمل.
أول مرة بيسألك على توكن البوت في الكونسول ويحفظه في phone_bot_config.json
جانب الملف. التوكن مش مكتوب جوه الملف ومش بيتبعت في الشات.
"""

import base64
import builtins
import html
import ctypes
import io
import json
import os
import queue
import re
import sys
import threading
import time
import traceback
import types
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "phone_bot_config.json")
SCRIPTS_DIR = os.path.join(HERE, "scripts")
DEFAULT_SCRIPT = "kero"
API_BASE = os.environ.get("PHONE_BOT_API_BASE", "https://api.telegram.org")

MAX_MESSAGE = 3500
MAX_OUTPUT = 3000
MAX_SOURCE = 200000
MAX_LIST = 40
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
INPUT_TIMEOUT = 900
PAGE_SIZE = 8
SCRIPT_EMOJIS = ["\U0001F4D8", "\U0001F4D7", "\U0001F4D9", "\U0001F4D5",
                 "\U0001F4D2", "\U0001F4D3", "\U0001F9E9", "\u2699\ufe0f",
                 "\U0001F3AF", "\U0001F680"]
LABEL_MAX = 14
ADD_BUTTON = {"text": "\u2795 \u0625\u0636\u0627\u0641\u0629 \u0633\u0643\u0631\u0628\u062a",
              "callback_data": "add"}
NUMBER_RE = re.compile(r"\[\s*(\d{1,2})\s*\]|^\s*(\d{1,2})[.)\-]\s", re.M)

RUNNING = False
LAST = {"name": None, "code": None, "output": ""}
SESSION = {"active": False, "waiting": False, "chat_id": None,
           "answer": None, "event": None}


# =====================================================================
# بدائل من المكتبة القياسية: لو requests أو rich مش متحملين، بنحط بدالهم
# حاجة بنفس الأسماء علشان السكربتات تشتغل من غير pip.
# =====================================================================


class _Timeout(Exception):
    pass


class _RequestException(Exception):
    pass


class _Resp(object):
    def __init__(self, status, headers, body, url=""):
        self.status_code = status
        self.headers = headers
        self.content = body
        self.url = url
        self.text = body.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.text)


class _Headers(dict):
    def get(self, key, default=None):
        for name, value in self.items():
            if name.lower() == str(key).lower():
                return value
        return default


class _Cookies(object):
    def __init__(self, jar):
        self._jar = jar

    def set(self, name, value, domain=None, path="/"):
        import http.cookiejar

        self._jar.set_cookie(http.cookiejar.Cookie(
            0, name, str(value), None, False, domain or "", bool(domain), False,
            path, True, False, None, False, None, None, {}))

    def get(self, name, default=None):
        for cookie in self._jar:
            if cookie.name == name:
                return cookie.value
        return default


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Session(object):
    def __init__(self):
        import http.cookiejar

        self.headers = _Headers()
        self.proxies = {}
        self._jar = http.cookiejar.CookieJar()
        self.cookies = _Cookies(self._jar)

    def _open(self, handlers, request, timeout, url):
        opener = urllib.request.build_opener(*handlers)
        try:
            with opener.open(request, timeout=timeout) as response:
                return _Resp(response.getcode(), _Headers(dict(response.headers)),
                             response.read(), response.geturl())
        except urllib.error.HTTPError as error:
            return _Resp(error.code, _Headers(dict(error.headers)), error.read(), url)

    def _send(self, method, url, json_body=None, data=None, headers=None,
              timeout=20, allow_redirects=True, **kw):
        import socket
        import ssl

        sent = _Headers(self.headers)
        if headers:
            sent.update(headers)
        body = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            if not sent.get("Content-Type"):
                sent["Content-Type"] = "application/json"
        elif data is not None:
            if isinstance(data, dict):
                body = urllib.parse.urlencode(data).encode("utf-8")
            elif isinstance(data, str):
                body = data.encode("utf-8")
            else:
                body = data
        request = urllib.request.Request(url, data=body, method=method)
        for name, value in sent.items():
            request.add_header(name, value)
        handlers = [urllib.request.HTTPCookieProcessor(self._jar)]
        if self.proxies:
            handlers.append(urllib.request.ProxyHandler(dict(self.proxies)))
        if not allow_redirects:
            handlers.append(_NoRedirect())
        try:
            return self._open(handlers, request, timeout, url)
        except socket.timeout:
            raise _Timeout()
        except urllib.error.URLError as error:
            reason = getattr(error, "reason", None)
            if isinstance(reason, socket.timeout):
                raise _Timeout()
            if isinstance(reason, ssl.SSLError) and "CERTIFICATE_VERIFY_FAILED" in str(reason):
                handlers.append(urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
                return self._open(handlers, request, timeout, url)
            raise _RequestException(str(error))

    def _call(self, method, url, **kwargs):
        if "json" in kwargs:
            kwargs["json_body"] = kwargs.pop("json")
        return self._send(method, url, **kwargs)

    def get(self, url, **kw):
        return self._call("GET", url, **kw)

    def post(self, url, **kw):
        return self._call("POST", url, **kw)

    def put(self, url, **kw):
        return self._call("PUT", url, **kw)

    def delete(self, url, **kw):
        return self._call("DELETE", url, **kw)

    def close(self):
        pass


class _Requests(object):
    Session = _Session
    RequestException = _RequestException
    Timeout = _Timeout
    exceptions = types.SimpleNamespace(Timeout=_Timeout, RequestException=_RequestException)

    @staticmethod
    def get(url, **kw):
        return _Session().get(url, **kw)

    @staticmethod
    def post(url, **kw):
        return _Session().post(url, **kw)


def _strip_markup(value):
    if not isinstance(value, str):
        return str(value)
    return re.sub(r"\[/?[a-zA-Z0-9 #_.:\-]*\]", "", value)


class _Text(object):
    def __init__(self, text=""):
        self._parts = [str(text)] if text else []

    def append(self, text, style=None):
        self._parts.append(str(text))
        return self

    def __str__(self):
        return "".join(self._parts)


class _NullStatus(object):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Console(object):
    def print(self, *args, **kwargs):
        print(" ".join(_strip_markup(a) for a in args), flush=True)

    def status(self, *args, **kwargs):
        return _NullStatus()


class _Panel(object):
    @staticmethod
    def fit(text, **kwargs):
        return text


class _Task(object):
    def __init__(self, desc, total, status):
        self.description = desc
        self.total = total
        self.completed = 0
        self.fields = {"status": status}


class _Progress(object):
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


class _Prompt(object):
    @staticmethod
    def ask(question, choices=None, default=None, password=False, **kw):
        while True:
            answer = input(_strip_markup(question) + " ").strip()
            if not answer and default is not None:
                return default
            if choices is None or answer in choices:
                return answer
            print("Choose one of: " + ", ".join(choices), flush=True)


def _has_module(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _requests_ok():
    """requests يبقى موجود بس لو هو ومكتبته urllib3 شغالين مع بعض."""
    try:
        import requests  # noqa: F401
        import urllib3  # noqa: F401
        requests.Session()
        return True
    except Exception:
        return False


class _PoolResponse(object):
    """رد بشكل urllib3.HTTPResponse مبني على urllib.request."""

    def __init__(self, status, data, headers):
        self.status = status
        self.code = status
        self.data = data
        self.headers = dict(headers or {})
        self.reason = ""

    def read(self):
        return self.data

    def json(self):
        return json.loads(self.data.decode("utf-8", "replace"))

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
    """بديل urllib3.util.retry.Retry."""

    def __init__(self, *args, **kwargs):
        self.total = kwargs.get("total", args[0] if args else 3)

    def increment(self, *args, **kwargs):
        return self


class _PoolManager(object):
    """بديل urllib3.PoolManager بالـstdlib عشان import urllib3 ما يكسرش السكريبت."""

    def __init__(self, *args, **kwargs):
        pass

    def request(self, method, url, body=None, headers=None, timeout=None, **kwargs):
        request = urllib.request.Request(url, data=body, method=(method or "GET").upper(),
                                         headers=headers or {})
        try:
            with urllib.request.urlopen(request, timeout=timeout or 30) as response:
                return _PoolResponse(response.status, response.read(), response.headers)
        except urllib.error.HTTPError as error:
            return _PoolResponse(error.code, error.read(), error.headers)

    def urlopen(self, method, url, **kwargs):
        return self.request(method, url, **kwargs)


def _install_stand_ins():
    if "requests" not in sys.modules and not _requests_ok():
        sys.modules["requests"] = _Requests
    if "urllib3" not in sys.modules and not _has_module("urllib3"):
        pool = types.ModuleType("urllib3")
        pool.PoolManager = _PoolManager
        pool.HTTPConnectionPool = _PoolManager
        pool.ProxyManager = _PoolManager
        pool.Timeout = _Timeout
        pool.exceptions = types.SimpleNamespace(
            InsecureRequestWarning=_Urllib3Warning, SecurityWarning=_Urllib3Warning,
            HTTPError=Exception, MaxRetryError=Exception, TimeoutError=Exception,
            ConnectionError=Exception, SSLError=Exception, ProtocolError=Exception,
            NewConnectionError=Exception, ProxyError=Exception, ReadTimeoutError=Exception)
        pool.disable_warnings = lambda *a, **k: None
        pool.__version__ = "stdlib"
        pool.__path__ = []
        pool.util = types.ModuleType("urllib3.util")
        pool.util.__path__ = []
        pool.util.retry = types.ModuleType("urllib3.util.retry")
        pool.util.retry.Retry = _Retry
        pool.util.Timeout = _Timeout
        sys.modules["urllib3.util"] = pool.util
        sys.modules["urllib3.util.retry"] = pool.util.retry
        sys.modules["urllib3"] = pool
    if "rich" not in sys.modules:
        try:
            import rich  # noqa: F401
        except ImportError:
            rich = types.ModuleType("rich")
            console = types.ModuleType("rich.console")
            console.Console = _Console
            panel = types.ModuleType("rich.panel")
            panel.Panel = _Panel
            text = types.ModuleType("rich.text")
            text.Text = _Text
            prompt = types.ModuleType("rich.prompt")
            prompt.Prompt = _Prompt
            progress = types.ModuleType("rich.progress")
            for name in ("SpinnerColumn", "BarColumn", "TextColumn", "TaskProgressColumn",
                         "MofNCompleteColumn", "TimeElapsedColumn", "TimeRemainingColumn"):
                setattr(progress, name, _Widget)
            progress.Progress = _Progress
            for name, module in (("console", console), ("panel", panel), ("text", text),
                                 ("prompt", prompt), ("progress", progress)):
                sys.modules["rich." + name] = module
                setattr(rich, name, module)
            sys.modules["rich"] = rich
    try:
        import rich.prompt as _real_prompt
        _real_prompt.Prompt.ask = staticmethod(_Prompt.ask)
    except Exception:
        pass


# =====================================================================
# السكربت الأصلي بتاعك، زي ما هو بالحرف
# =====================================================================

EMBEDDED = r"""import importlib
import json
import subprocess
import sys
import time


def ensure_packages(packages):
    for pkg in packages:
        try:
            importlib.import_module(pkg)
        except ImportError:
            cmd = [sys.executable, "-m", "pip", "install", "-q", pkg]
            res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if res.returncode != 0:
                subprocess.check_call(
                    cmd + ["--break-system-packages"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )


ensure_packages(["requests", "rich"])

import requests
from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.prompt import Prompt

TIMEOUT = 20
console = Console()


def safe_json(response):
    try:
        return response.json()
    except Exception:
        return None


def make_progress():
    return Progress(
        SpinnerColumn("dots", style="bold cyan"),
        TextColumn("[bold white]{task.description}"),
        BarColumn(bar_width=24, style="grey37", complete_style="bold green", finished_style="bold bright_green"),
        TaskProgressColumn(style="bold yellow"),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        TextColumn("[dim cyan]{task.fields[status]}"),
        console=console,
        transient=False,
    )


class QureoClient:
    BASE = "https://me-tp.qureo.education/api/study"
    LOGIN = "https://me-portal.qureo.education/oauth2/password-login"
    USERINFO = "https://me-portal.qureo.education/oauth2/userinfo"
    TP_HOME = "https://me-tp.qureo.education/"

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/156.0.0.0 Safari/537.36",
            "Content-Type": "application/json",
            "origin": "https://me-portal.qureo.education",
            "referer": "https://me-portal.qureo.education/login",
            "accept-language": "en-US,en;q=0.9,ar;q=0.8",
        })
        self.userinfo = {}
        self.courses = []

    def login(self, student_id, password):
        r = self.session.post(
            self.LOGIN,
            data=json.dumps({"student_id": student_id, "password": password}),
            allow_redirects=False,
            timeout=TIMEOUT,
        )
        if r.status_code not in (200, 302):
            raise RuntimeError(f"Login failed (HTTP {r.status_code})")
        u = self.session.get(self.USERINFO, timeout=TIMEOUT)
        self.userinfo = safe_json(u) or {}
        if not self.userinfo.get("id"):
            raise RuntimeError("Invalid credentials or missing profile")
        raw = self.userinfo.get("available_courses") or []
        real = [
            c for c in raw
            if "trial" not in (c.get("course_code") or "").lower()
            and "trial" not in (c.get("content_id") or "").lower()
        ]
        self.courses = real or raw
        return self.userinfo

    def is_grade_two(self):
        has_python = any(
            "python" in ((c.get("course_code") or c.get("content_id") or "").lower())
            for c in self.courses
        )
        return len(self.courses) >= 2 or has_python

    def find_course(self, keyword):
        kw = keyword.lower()
        for c in self.courses:
            text = f"{c.get('course_code', '')} {c.get('content_id', '')}".lower()
            if kw == "javascript" and ("javascript" in text or ("java" in text and "python" not in text)):
                return c
            if kw == "python" and "python" in text:
                return c
        return None

    def _select_course(self, content_id):
        self.session.headers.update({"referer": self.TP_HOME})
        self.session.cookies.set("student_selected_content_id", content_id, domain="me-tp.qureo.education")
        self.session.get(f"{self.TP_HOME}?content_id={content_id}", allow_redirects=False, timeout=TIMEOUT)
        self.session.get(f"{self.BASE}/students/me", allow_redirects=True, timeout=TIMEOUT)

    def _get_section_id(self, content_id):
        data = safe_json(self.session.get(f"{self.BASE}/courses/{content_id}", timeout=TIMEOUT)) or {}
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
        data = safe_json(self.session.get(f"{self.BASE}/students/chapters/{cid}/{path}", timeout=TIMEOUT))
        if isinstance(data, dict) and "result" in data:
            return data["result"]
        return data or {}

    def _extract_answers(self, result):
        answers = {}
        for c in result.get("choice_results", []):
            correct = next((ch["choice"]["id"] for ch in c.get("choices", []) if ch.get("correct")), None)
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
        url = f"{self.BASE}/students/lecture-talks/{talk['id']}"

        if editor_type == "demo":
            self.session.put(
                url,
                json={"value": {f"{talk_type}_demo": {"lang": lang, "answer": code.get("code") or ""}}},
                timeout=TIMEOUT,
            )
            return

        if editor_type in ("part", "line"):
            placeholders = code.get("placeholders") or []
            if not placeholders:
                return
            partial = [{"name": p.get("name", ""), "code": p.get("model_answer", "")} for p in placeholders]
            r = self.session.put(
                url,
                json={"value": {f"{talk_type}_partial": {"lang": lang, "answers": partial}}},
                timeout=TIMEOUT,
            )
            if r.status_code != 200:
                values = [p.get("model_answer", "") for p in placeholders]
                self.session.put(
                    url,
                    json={"value": {talk_type: {"lang": lang, "answer": json.dumps({"parts": values})}}},
                    timeout=TIMEOUT,
                )
            return

        answer = code.get("model_answer") or ""
        if answer:
            self.session.put(url, json={"value": {talk_type: {"lang": lang, "answer": answer}}}, timeout=TIMEOUT)

    def _solve_talk(self, talk, default_lang):
        ttype = talk.get("type")
        body = talk.get("body") or {}
        url = f"{self.BASE}/students/lecture-talks/{talk['id']}"

        if ttype in ("choice_question", "choice_survey"):
            choices = body.get("choices", [])
            if choices:
                self.session.put(url, json={"value": {ttype: {"value": choices[0]["value"]}}}, timeout=TIMEOUT)
        elif ttype == "puzzle":
            model = body.get("model_answer") or [
                c.get("id", "") for c in (body.get("cards") or []) if isinstance(c, dict) and c.get("id")
            ]
            if model:
                self.session.put(url, json={"value": {"puzzle": {"answer": model}}}, timeout=TIMEOUT)
        elif ttype in ("try", "try_large"):
            self._solve_try_talk(talk, default_lang)

    def _solve_lectures(self, lectures, default_lang):
        for lec in lectures:
            lid = lec["id"]
            self.session.put(f"{self.BASE}/students/lectures/{lid}", timeout=TIMEOUT)
            lec_data = safe_json(self.session.get(f"{self.BASE}/lectures/{lid}", timeout=TIMEOUT)) or {}
            for talk in lec_data.get("talks", []):
                self._solve_talk(talk, default_lang)
            self.session.put(f"{self.BASE}/students/lectures/{lid}/complete", timeout=TIMEOUT)
            time.sleep(0.05)

    def _answer_question(self, qid, typ, val, is_review):
        path = "review-questions" if is_review else "test-questions"
        if typ == "choice":
            self.session.put(f"{self.BASE}/students/{path}/{qid}/answer/choice", json={"choice_id": val}, timeout=TIMEOUT)
        else:
            self.session.put(f"{self.BASE}/students/{path}/{qid}/answer/description", json={"answer_code": val}, timeout=TIMEOUT)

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
                editable = next((d for d in descs if isinstance(d, dict) and d.get("editable")), descs[0] if descs else {})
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

    def _solve_chapter(self, cid, is_review, default_lang, update_status):
        ch = safe_json(self.session.get(f"{self.BASE}/chapters/{cid}", timeout=TIMEOUT)) or {}
        if not ch:
            return
        lectures = sorted(ch.get("lectures", []), key=lambda x: x["seq"])
        total = (ch.get("chapter") or {}).get("question_count", 0)
        state = safe_json(self.session.get(f"{self.BASE}/students/chapters/{cid}/test", timeout=TIMEOUT)) or {}
        result = self._get_test_result(cid, is_review)
        correct = result.get("correct_count", 0) or 0

        if not state.get("work_in_process") and state.get("visible_result") and correct >= total:
            return

        update_status(f"Ch {cid} | Lectures")
        self._solve_lectures(lectures, default_lang)

        if total == 0 or correct >= total:
            return

        update_status(f"Ch {cid} | Test")
        self.session.put(f"{self.BASE}/students/chapters/{cid}/test", timeout=TIMEOUT)
        time.sleep(0.3)

        questions = safe_json(self.session.get(f"{self.BASE}/chapters/{cid}/test", timeout=TIMEOUT))
        if not isinstance(questions, list) or not questions:
            return

        answers = self._extract_answers(result)
        if len(answers) < len(questions):
            update_status(f"Ch {cid} | Probing")
            self._fill_dummy(questions, is_review, default_lang)
            time.sleep(1.2)
            result = self._get_test_result(cid, is_review)
            correct = result.get("correct_count", 0) or 0
            answers = self._extract_answers(result)
            if correct >= total:
                return
            self.session.put(f"{self.BASE}/students/chapters/{cid}/test", timeout=TIMEOUT)
            time.sleep(0.5)
            questions = safe_json(self.session.get(f"{self.BASE}/chapters/{cid}/test", timeout=TIMEOUT))
            if not isinstance(questions, list) or not questions:
                return

        update_status(f"Ch {cid} | Solving")
        self._submit_answers(questions, answers, is_review)
        time.sleep(1.2)

        result = self._get_test_result(cid, is_review)
        correct = result.get("correct_count", 0) or 0
        if 0 < correct < total:
            answers = self._extract_answers(result)
            if len(answers) >= total:
                update_status(f"Ch {cid} | Retry")
                self.session.put(f"{self.BASE}/students/chapters/{cid}/test", timeout=TIMEOUT)
                time.sleep(0.5)
                questions = safe_json(self.session.get(f"{self.BASE}/chapters/{cid}/test", timeout=TIMEOUT))
                if isinstance(questions, list) and questions:
                    self._submit_answers(questions, answers, is_review)
                    time.sleep(1.2)

    def run_course(self, course, label):
        content_id = course["content_id"]
        default_lang = "python" if "python" in content_id.lower() else "javascript"
        self._select_course(content_id)
        section_id = self._get_section_id(content_id)
        if section_id is None:
            console.print(f"[bold red]Section not found for {label}[/]")
            return

        chapters = (safe_json(self.session.get(f"{self.BASE}/sections/{section_id}", timeout=TIMEOUT)) or {}).get("chapters", [])
        if not chapters:
            console.print(f"[bold red]No chapters found for {label}[/]")
            return

        chapters.sort(key=lambda c: c.get("seq", 0))
        with make_progress() as progress:
            task = progress.add_task(label, total=len(chapters), status="Starting")
            for ch in chapters:
                is_review = ch.get("test_type", "review") == "review"
                try:
                    self._solve_chapter(
                        ch["id"],
                        is_review,
                        default_lang,
                        lambda st: progress.update(task, status=st),
                    )
                except KeyboardInterrupt:
                    raise
                except Exception as exc:
                    progress.update(task, status=f"Err: {str(exc)[:24]}")
                progress.advance(task)
                time.sleep(0.1)
            progress.update(task, status="Done")


class SPXClient:
    BASE = "https://egy.app.spx-learning-square.com/api/v1"
    ORIGIN = "https://egy.app.spx-learning-square.com"

    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:159.0) Gecko/20100101 Firefox/159.0",
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Origin": self.ORIGIN,
            "Referer": f"{self.ORIGIN}/login",
            "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
        })
        self.subjects = []

    def login(self, login_id, password):
        r = self.session.post(
            f"{self.BASE}/auth/login",
            json={"login_id": login_id, "password": password},
            timeout=TIMEOUT,
        )
        body = safe_json(r) or {}
        if r.status_code != 200 or not body.get("success"):
            raise RuntimeError(f"SPX login failed (HTTP {r.status_code})")
        me = safe_json(self.session.get(f"{self.BASE}/auth/me", timeout=TIMEOUT)) or {}
        userinfo = me.get("data") or body.get("data") or {}
        if not userinfo.get("id"):
            raise RuntimeError("SPX profile unavailable")
        raw = (safe_json(self.session.get(f"{self.BASE}/subjects", timeout=TIMEOUT)) or {}).get("data") or []
        valid = [s for s in raw if s.get("kind") != "game" and (s.get("total_items") or 0) > 0]
        self.subjects = valid or [s for s in raw if s.get("kind") != "game"]
        return userinfo

    def _get_curriculum(self, subject_id):
        data = (safe_json(self.session.get(f"{self.BASE}/subjects/{subject_id}/curriculum", timeout=TIMEOUT)) or {}).get("data")
        return data if isinstance(data, list) else []

    def _solve_chapter(self, subject_id, chapter_id):
        r = self.session.get(f"{self.BASE}/chapters/{chapter_id}/blocks", timeout=TIMEOUT)
        if r.status_code != 200:
            return False
        data = (safe_json(r) or {}).get("data") or {}
        chapter_info = data.get("chapter") or {}
        if chapter_info.get("is_completed"):
            return True

        cleared = set(chapter_info.get("cleared_block_ids") or [])
        q_blocks = [b for b in (data.get("blocks") or []) if b.get("type") == "question" and b.get("id") not in cleared]

        for block in q_blocks:
            for opt in (block.get("options") or []):
                ans_r = self.session.post(
                    f"{self.BASE}/chapters/{chapter_id}/answer",
                    json={"block_id": block["id"], "selected_option_id": opt["id"], "hint_used": 0},
                    timeout=TIMEOUT,
                )
                ans_data = (safe_json(ans_r) or {}).get("data") or {}
                if ans_r.status_code == 200 and ans_data.get("is_correct"):
                    break
                time.sleep(0.03)

        comp_r = self.session.post(f"{self.BASE}/chapters/{chapter_id}/complete", json={}, timeout=TIMEOUT)
        comp_body = safe_json(comp_r) or {}
        if comp_r.status_code == 200 and comp_body.get("success"):
            self.session.post(f"{self.BASE}/subjects/{subject_id}/achievements/unlock", json={}, timeout=TIMEOUT)
            return True
        return False

    def _complete_review(self, review_id):
        self.session.get(f"{self.BASE}/reviews/{review_id}/items", timeout=TIMEOUT)
        r = self.session.post(f"{self.BASE}/reviews/{review_id}/complete", json={}, timeout=TIMEOUT)
        return r.status_code == 200 and bool((safe_json(r) or {}).get("success"))

    def _solve_test(self, test_id, update_status):
        known_correct = {}
        tried_wrong = {}
        best_passed = False

        for rnd in range(1, 11):
            start_r = self.session.post(f"{self.BASE}/tests/{test_id}/start", json={}, timeout=TIMEOUT)
            if start_r.status_code != 200:
                return best_passed

            data = (safe_json(start_r) or {}).get("data") or {}
            test_questions = data.get("test_questions") or []
            options_dict = data.get("options") or {}
            if not test_questions:
                return False

            update_status(f"Test {test_id} | R{rnd}")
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
                    selected_id = next((o["id"] for o in opts if o["id"] not in bad), opts[0]["id"])
                chosen_map[tq_id] = (q_id, selected_id)
                self.session.put(
                    f"{self.BASE}/tests/{test_id}/questions/{tq_id}/answer",
                    json={"selected_option_id": selected_id},
                    timeout=TIMEOUT,
                )

            sub_r = self.session.post(f"{self.BASE}/tests/{test_id}/submit", json={}, timeout=TIMEOUT)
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

    def run_all(self):
        for sub in self.subjects:
            sid = sub["id"]
            label = sub.get("name") or f"Financial Literacy ({sid})"
            self.session.headers.update({"Referer": f"{self.ORIGIN}/subjects/{sid}/curriculum"})
            self.session.post(f"{self.BASE}/subjects/{sid}/media-cookie", json={}, timeout=TIMEOUT)

            curriculum = self._get_curriculum(sid)
            all_items = [item for unit in curriculum for item in (unit.get("items") or [])]
            total = len(all_items)
            completed = sum(1 for item in all_items if item.get("is_completed"))

            with make_progress() as progress:
                task = progress.add_task(label, total=max(total, 1), completed=completed, status="Starting")
                while True:
                    curriculum = self._get_curriculum(sid)
                    if not curriculum:
                        break
                    all_items = [item for unit in curriculum for item in (unit.get("items") or [])]
                    done_count = sum(1 for item in all_items if item.get("is_completed"))
                    progress.update(task, total=max(len(all_items), 1), completed=done_count)

                    next_item = None
                    unit_num = 0
                    for idx, unit in enumerate(curriculum, 1):
                        for item in unit.get("items") or []:
                            if item.get("is_unlocked") and not item.get("is_completed"):
                                next_item = item
                                unit_num = unit.get("unit_order") or idx
                                break
                        if next_item:
                            break

                    if not next_item:
                        break

                    item_id = next_item["id"]
                    item_type = next_item.get("item_type", "")
                    progress.update(task, status=f"U{unit_num} | {item_type.title()}")

                    try:
                        if item_type == "chapter":
                            ok = self._solve_chapter(sid, item_id)
                        elif item_type == "review":
                            ok = self._complete_review(item_id)
                        elif item_type == "test":
                            ok = self._solve_test(item_id, lambda st: progress.update(task, status=f"U{unit_num} | {st}"))
                        else:
                            break
                    except KeyboardInterrupt:
                        raise
                    except requests.exceptions.Timeout:
                        progress.update(task, status="Timeout, retrying")
                        time.sleep(1)
                        continue
                    except Exception:
                        break

                    if not ok:
                        progress.update(task, status="Stopped")
                        break
                    time.sleep(0.1)

                final_items = [item for unit in self._get_curriculum(sid) for item in (unit.get("items") or [])]
                progress.update(
                    task,
                    total=max(len(final_items), 1),
                    completed=sum(1 for item in final_items if item.get("is_completed")),
                    status="Done",
                )


def run_spx(student_id, password):
    spx = SPXClient()
    with console.status("[bold cyan]Signing in to Financial Literacy...[/]"):
        spx.login(student_id, password)
    if not spx.subjects:
        console.print("[bold yellow]No Financial Literacy subjects found.[/]")
        return
    spx.run_all()


def main():
    console.print(Panel.fit("[bold cyan]AUTO SOLVER[/]", border_style="bright_blue"))

    student_id = Prompt.ask("[bold yellow]Student ID[/]").strip()
    password = Prompt.ask("[bold yellow]Password[/]").strip()

    qureo = QureoClient()
    with console.status("[bold cyan]Signing in...[/]"):
        qureo.login(student_id, password)

    grade_two = qureo.is_grade_two()
    grade_label = "Grade 2" if grade_two else "Grade 1"
    console.print(f"[bold green]Logged in[/] | [bold magenta]{grade_label}[/]\n")

    if not grade_two:
        js_course = qureo.find_course("javascript") or (qureo.courses[0] if qureo.courses else None)
        if not js_course:
            console.print("[bold red]JavaScript course not found.[/]")
            sys.exit(1)
        qureo.run_course(js_course, "JavaScript")
    else:
        console.print(
            Panel.fit(
                "[cyan][1][/] JavaScript\n"
                "[cyan][2][/] Python\n"
                "[cyan][3][/] Financial Literacy\n"
                "[green][4][/] All",
                title="[bold white]Subjects[/]",
                border_style="cyan",
            )
        )
        choice = Prompt.ask("[bold yellow]Select[/]", choices=["1", "2", "3", "4"], default="4")

        if choice in ("1", "4"):
            js_course = qureo.find_course("javascript")
            if js_course:
                qureo.run_course(js_course, "JavaScript")
            else:
                console.print("[bold yellow]JavaScript course not found.[/]")

        if choice in ("2", "4"):
            py_course = qureo.find_course("python")
            if py_course:
                qureo.run_course(py_course, "Python")
            else:
                console.print("[bold yellow]Python course not found.[/]")

        if choice in ("3", "4"):
            run_spx(student_id, password)

    console.print("\n[bold bright_green]Done.[/]")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        console.print("\n[bold yellow]Stopped.[/]")
        sys.exit(0)
    except Exception as exc:
        console.print(f"\n[bold red]Error:[/] {exc}")
        sys.exit(1)"""

EMBEDDED_TOFAS = r"""import importlib
import json
import subprocess
import sys
import time
import os

def _init_deps():
    for pkg in ("requests", "rich"):
        try:
            importlib.import_module(pkg)
        except ImportError:
            cmd = [sys.executable, "-m", "pip", "install", "-q", pkg]
            if subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
                subprocess.check_call(cmd + ["--break-system-packages"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

_init_deps()

import requests
from rich.console import Console
from rich.progress import (
    BarColumn, Progress, SpinnerColumn, TaskProgressColumn,
    TextColumn, TimeRemainingColumn,
)
from rich.prompt import Prompt
from rich.text import Text

_API = "https://egy.learning.programming-sc.com"
_MODE = "practice"
_CACHE = ".tofas_cache"
# هنا ضفنا الانجليزي جنب العربي
_TESTS = [f"t-js-l1-ar-{i}" for i in range(1, 6)] + [f"t-js-l1-en-{i}" for i in range(1, 6)]
_TIMEOUT = 20
_OWNER = "vipx3_1"

_c = Console()

def _banner():
    t = Text()
    t.append("╭" + "─" * 52 + "╮\n", style="bold #2A2A2A")
    t.append("│" + " " * 52 + "│\n", style="bold #2A2A2A")
    t.append("│" + "TOFAS".center(52) + "│\n", style="bold #FF6B00")
    t.append("│" + "Advanced Practice Automator".center(52) + "│\n", style="dim #A0A0A0")
    t.append("│" + " " * 52 + "│\n", style="bold #2A2A2A")
    t.append("│" + f"by {_OWNER}".center(52) + "│\n", style="bold #00D9FF")
    t.append("╰" + "─" * 52 + "╯\n", style="bold #2A2A2A")
    _c.print(t)

def _progress():
    return Progress(
        SpinnerColumn("dots2", style="bold #FF6B00"),
        TextColumn("[bold #FFFFFF]{task.description}"),
        BarColumn(bar_width=28, style="bright_black", complete_style="bold #FF6B00", finished_style="bold #00D9FF"),
        TaskProgressColumn(style="bold #00D9FF"),
        TextColumn("[#A0A0A0]{task.completed}/{task.total}"),
        TimeRemainingColumn(),
        TextColumn("[#FF6B00]{task.fields[status]}"),
        console=_c,
        transient=False,
    )

class _Client:
    def __init__(self):
        self.s = requests.Session()
        self.s.headers.update({
            "accept": "application/json, text/plain, */*",
            "content-type": "application/json",
            "origin": _API,
            "user-agent": "Mozilla/5.0 (Linux; Android 14; Infinix X6531B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Mobile Safari/537.36",
        })

    def auth(self, user, pwd):
        self.s.headers["referer"] = f"{_API}/login"
        try:
            r = self.s.post(f"{_API}/api/auth/login", json={"username": user, "password": pwd}, timeout=_TIMEOUT)
        except requests.RequestException:
            return False
        if r.status_code != 200:
            return False
        tok = self.s.cookies.get("auth_token") or (r.json().get("token") if r.headers.get("content-type","").startswith("application/json") else None)
        if not tok:
            return False
        self.s.headers["cookie"] = f"auth_token={tok}"
        return True

    def _try_end(self, aid):
        for ep in (f"/api/attempts/{aid}/cancel", f"/api/attempts/{aid}/submit"):
            try:
                if self.s.post(f"{_API}{ep}", timeout=_TIMEOUT).status_code == 200:
                    return True
            except requests.RequestException:
                pass
        return False

    def begin(self, tid):
        try:
            r = self.s.get(f"{_API}/api/attempts/current?test_id={tid}&mode={_MODE}", timeout=_TIMEOUT)
            if r.status_code == 200 and isinstance(r.json(), dict) and r.json().get("id"):
                self._try_end(r.json()["id"])
        except requests.RequestException:
            pass
        self.s.headers["referer"] = f"{_API}/practice/{tid}?mode={_MODE}&questionIndex=0"
        try:
            r = self.s.post(f"{_API}/api/attempts/start", json={"test_id": tid, "mode": _MODE}, timeout=_TIMEOUT)
            if r.status_code == 200:
                d = r.json()
                return d.get("id") or d.get("attempt_id") or d.get("data", {}).get("id")
        except requests.RequestException:
            pass
        return None

    def questions(self, tid):
        try:
            r = self.s.get(f"{_API}/api/tests/{tid}/questions", timeout=_TIMEOUT)
            if r.status_code == 200:
                d = r.json()
                if isinstance(d, list): return d
                if isinstance(d, dict): return d.get("questions") or d.get("data") or []
        except requests.RequestException:
            pass
        return []

    def submit(self, aid, qid, ans):
        try:
            return self.s.post(f"{_API}/api/attempts/{aid}/answers", json={"question_id": qid, "selected_answer_id": ans}, timeout=_TIMEOUT)
        except requests.RequestException:
            return None

def _read(path):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {}

def _write(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass

def _run(client, tid, bank):
    a1 = client.begin(tid)
    if not a1:
        return False
    qs = client.questions(tid)
    if not qs:
        return False

    with _progress() as p:
        task = p.add_task(f"  {tid}", total=len(qs) * 2, status="Scanning")
        fresh = False
        for q in qs:
            qid = q.get("id") or q.get("question_id")
            if qid in bank:
                p.update(task, advance=2)
                continue
            opts = q.get("options") or q.get("answers") or []
            if not opts:
                p.update(task, advance=2)
                continue
            r = client.submit(a1, qid, opts[0].get("id"))
            if r is not None and r.status_code == 200:
                d = r.json()
                if d.get("is_correct"):
                    bank[qid] = opts[0]["id"]
                    fresh = True
                elif d.get("correct_answer_id"):
                    bank[qid] = d["correct_answer_id"]
                    fresh = True
            p.update(task, advance=1)
            time.sleep(0.18)
        if fresh:
            _write(_CACHE, bank)

        p.update(task, status="Resolving")
        a2 = client.begin(tid)
        if not a2:
            return False
        qs2 = client.questions(tid)
        if not qs2:
            return False
        for q in qs2:
            qid = q.get("id") or q.get("question_id")
            if qid in bank:
                client.submit(a2, qid, bank[qid])
            p.update(task, advance=1)
            time.sleep(0.18)
        p.update(task, status="[bold #00D9FF]Done[/]")
    return True

def main():
    _banner()
    u = Prompt.ask("[bold #FF6B00]User[/]").strip()
    pw = Prompt.ask("[bold #FF6B00]Pass[/]", password=True).strip()
    if not u or not pw:
        return
    client = _Client()
    with _c.status("[bold #00D9FF]Connecting...[/]"):
        if not client.auth(u, pw):
            _c.print("[bold #FF4444]Authentication rejected.[/]")
            return
    _c.print(f"[bold #00D9FF]Session established[/] [dim]·[/] [bold #FF6B00]{len(_TESTS)} modules queued[/]\n")

    bank = _read(_CACHE)
    _c.print(f"[dim]Cache: {len(bank)} entries loaded[/]\n")

    for tid in _TESTS:
        if not _run(client, tid, bank):
            _c.print(f"[bold #FFAA00]  {tid} skipped[/]")
        time.sleep(0.4)

    _c.print(f"\n[bold #00D9FF]Pipeline complete.[/] [dim]·[/] [bold #FF6B00]{_OWNER}[/]")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        _c.print("\n[dim]Interrupted.[/]")
        sys.exit(0)
    except Exception as e:
        _c.print(f"\n[bold #FF4444]Fatal:[/] {e}")
        sys.exit(1)

# LOCKED_OWNERSHIP
# Sig: 3a7f9c1e
# Auth: @vipx3_1
# Build: TFS-A1
# Integrity: 6d6173746572
# Any modification voids authorship.
# Unauthorized redistribution terminates license."""

EMBEDDED_ETISALAT = r'''import base64
import hashlib
import json
import random
import re
import threading
import time
import requests

try:
    import websocket as ws_mod
    if not hasattr(ws_mod, "WebSocketApp"):
        raise ImportError("WebSocketApp not found in websocket module")
except ImportError:
    raise SystemExit(
        "[-] مكتبة websocket-client غير مثبتة بشكل صحيح.\n"
        "ثبّتها عبر: pip uninstall -y websocket && pip install websocket-client"
    )

LOGIN_URL = "https://mab.etisalat.com.eg:11003/Saytar/rest/authentication/loginWithPlan"
CHAT_URL_API = "https://www.etisalat.eg/Saytar/rest/chatServices/chatUrlV2"
WS_URL = "wss://www.etisalat.eg/genesys/cometd"
CHANNEL = "/service/chatV2/request-EShop"

# ألوان الترمنال
RESET = "\033[0m"
CYAN = "\033[96m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
MAGENTA = "\033[95m"
WHITE = "\033[97m"
BOLD = "\033[1m"

print_lock = threading.Lock()
active_number = ""


def sanitize_text(text: str) -> str:
    """يمنع ظهور الرقم الذي أدخله المستخدم في أي مخرجات."""
    if not text:
        return ""
    cleaned = text
    if active_number:
        no_zero = active_number.lstrip("0")
        with_zero = f"0{no_zero}" if no_zero else ""
        for target in {active_number, no_zero, with_zero}:
            if target:
                cleaned = cleaned.replace(target, "*" * len(target))
    return cleaned


def make_box(lines: list[str], border_color: str = CYAN, text_color: str = WHITE) -> str:
    """يرسم شريطاً علوياً وسفلياً وأعمدة يمين ويسار بشكل نظيف."""
    line_len = 36
    top = f"{border_color}{BOLD}╔{'═' * (line_len + 2)}╗{RESET}"
    bottom = f"{border_color}{BOLD}╚{'═' * (line_len + 2)}╝{RESET}"
    rows = []
    for raw in lines:
        safe = sanitize_text(raw).strip()
        rows.append(f"{border_color}║{RESET} {text_color}{safe}{RESET} {border_color}║{RESET}")
    return "\n".join([top, *rows, bottom])


def show_incoming(line: str) -> None:
    box = make_box([line], border_color=GREEN, text_color=WHITE)
    with print_lock:
        print(f"\n{box}")


def signed_headers(body: str, url: str, extra: dict | None = None) -> dict:
    h = {
        "applicationVersion": "2",
        "applicationName": "MAB",
        "Language": "ar",
        "APP-BuildNumber": "10752",
        "APP-Version": "37.1.1",
        "OS-Type": "Android",
        "OS-Version": "15",
        "APP-STORE": "GOOGLE",
        "C-Type": "4G",
        "Is-Corporate": "false",
        "User-Agent": "okhttp/5.0.0-alpha.11",
        "Accept": "text/xml",
        "Content-Type": "text/xml; charset=UTF-8",
        "headerSignature": hashlib.sha512(str(random.random()).encode()).hexdigest(),
        "urlSignature": hashlib.sha512(url.encode()).hexdigest(),
        "bodySignature": hashlib.sha512(body.encode()).hexdigest(),
    }
    if extra:
        h.update(extra)
    return h


def login(email: str, password: str) -> requests.Response:
    login_body = (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        "<loginRequest><deviceId></deviceId><firstLoginAttempt>true</firstLoginAttempt>"
        "<modelType></modelType><osVersion></osVersion><platform>Android</platform>"
        "<udid></udid></loginRequest>"
    )
    basic = base64.b64encode(f"{email}:{password}".encode()).decode()
    headers = signed_headers(login_body, LOGIN_URL, {"Authorization": f"Basic {basic}"})
    return requests.post(LOGIN_URL, headers=headers, data=login_body, timeout=15)


def fetch_chat_session(subscriber_number: str, auth_header: str, cookie_header: str) -> dict:
    req_xml = (
        f"<chatUrlRequest><subscriberNumber>{subscriber_number}</subscriberNumber>"
        f"<language>2</language></chatUrlRequest>"
    )
    headers = {
        "Host": "www.etisalat.eg",
        "Connection": "keep-alive",
        "User-Agent": "Mozilla/5.0 (Linux; Android 16; Infinix X6895B Build/BP2A.250605.031.A3; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/157.0.8103.52 Mobile Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "text/xml",
        "X-Requested-With": "com.etisalat",
        "Referer": "https://www.etisalat.eg/StaticFiles/agentChatbot/",
        "Accept-Language": "ar,ar-EG;q=0.9,en-US;q=0.8,en;q=0.7",
        "applicationName": "MAB",
        "APP-Version": "31.8.0",
    }
    if auth_header:
        headers["Auth"] = auth_header
    if cookie_header:
        headers["Cookie"] = cookie_header

    resp = requests.get(CHAT_URL_API, params={"req": req_xml}, headers=headers, timeout=15)
    url_match = re.search(r"<url>(.*?)</url>", resp.text)
    chat_url = url_match.group(1).replace("&amp;", "&") if url_match else ""
    param_match = re.search(r"[?&]param=([^&]+)", chat_url)
    enc_param = param_match.group(1) if param_match else ""
    return {
        "enc_param": enc_param,
        "cookie": resp.headers.get("Set-Cookie", cookie_header),
    }


def start_terminal_chat(enc_param: str, cookie: str, nickname: str = "العميل") -> None:
    state = {
        "client_id": None,
        "secure_key": None,
        "msg_id": 1,
        "ready": threading.Event(),
        "closed": threading.Event(),
    }

    def next_id() -> str:
        val = str(state["msg_id"])
        state["msg_id"] += 1
        return val

    def send_cometd(ws, items: list[dict]) -> None:
        ws.send(json.dumps(items, ensure_ascii=False))

    def connect_loop(ws) -> None:
        while not state["closed"].is_set() and state["client_id"]:
            payload = [{
                "id": next_id(),
                "channel": "/meta/connect",
                "connectionType": "websocket",
                "clientId": state["client_id"],
            }]
            try:
                send_cometd(ws, payload)
            except Exception:
                break
            time.sleep(2)

    def on_open(ws) -> None:
        handshake = [{
            "id": next_id(),
            "version": "1.0",
            "minimumVersion": "1.0",
            "channel": "/meta/handshake",
            "supportedConnectionTypes": ["websocket", "long-polling", "callback-polling"],
            "advice": {"timeout": 60000, "interval": 0},
        }]
        send_cometd(ws, handshake)

    def on_message(ws, message: str) -> None:
        try:
            packets = json.loads(message)
        except json.JSONDecodeError:
            return

        if not isinstance(packets, list):
            return

        for pkt in packets:
            ch = pkt.get("channel")
            if ch == "/meta/handshake" and pkt.get("successful"):
                state["client_id"] = pkt.get("clientId")
                sub_and_req = [
                    {
                        "id": next_id(),
                        "channel": "/meta/subscribe",
                        "subscription": CHANNEL,
                        "clientId": state["client_id"],
                    },
                    {
                        "id": next_id(),
                        "channel": CHANNEL,
                        "data": {
                            "operation": "requestChat",
                            "nickname": nickname,
                            "firstName": nickname,
                            "lastName": "",
                            "userData": {
                                "interests": "javascript",
                                "Source": "MyEand_agent_web",
                                "MediaOrigin": "genesys-chat",
                                "_umsMsgType": "text",
                                "_msg_PlainText": "ChatStarting",
                                "_umsMsgPlainText": "ChatStarting",
                                "GCTI_Chat_AsyncMode": "true",
                                "Chat_Async_WorkflowDebug": "true",
                                "Chat_Async_RoutingTimeout": "5",
                                "lang": "ar",
                                "Channel": "MyEand_agent_web",
                                "Mobile Number": enc_param,
                            },
                        },
                        "clientId": state["client_id"],
                    },
                ]
                send_cometd(ws, sub_and_req)
                threading.Thread(target=connect_loop, args=(ws,), daemon=True).start()

            elif ch == CHANNEL and isinstance(pkt.get("data"), dict):
                data = pkt["data"]
                if data.get("secureKey"):
                    state["secure_key"] = data["secureKey"]
                    state["ready"].set()

                for msg in data.get("messages", []):
                    msg_type = msg.get("type")
                    sender = (msg.get("from") or {}).get("nickname", "خدمة العملاء")
                    sender_type = (msg.get("from") or {}).get("type", "")
                    text = msg.get("text", "")

                    if msg_type == "Message" and sender_type != "Client":
                        show_incoming(f"خدمة العملاء ({sender}): {text}")
                    elif msg_type == "ParticipantJoined" and sender_type == "Agent":
                        show_incoming(f"[انضم الممثل {sender} للمحادثة]")
                    elif msg_type == "ParticipantLeft" and sender_type == "Agent":
                        show_incoming(f"[غادر الممثل {sender} المحادثة]")

                if data.get("chatEnded"):
                    show_incoming("[انتهت الجلسة]")
                    state["closed"].set()
                    ws.close()

    def on_close(ws, code, reason) -> None:
        state["closed"].set()

    ws_headers = {
        "Origin": "https://www.etisalat.eg",
        "User-Agent": "Mozilla/5.0 (Linux; Android 16; Infinix X6895B Build/BP2A.250605.031.A3; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/157.0.8103.52 Mobile Safari/537.36",
    }
    if cookie:
        ws_headers["Cookie"] = cookie

    app = ws_mod.WebSocketApp(
        WS_URL,
        header=ws_headers,
        on_open=on_open,
        on_message=on_message,
        on_close=on_close,
    )

    threading.Thread(target=app.run_forever, daemon=True).start()

    if not state["ready"].wait(timeout=15):
        print(make_box(["[-] تعذر بدء جلسة الشات."], border_color=YELLOW, text_color=YELLOW))
        state["closed"].set()
        app.close()
        return

    print(make_box(["هنا بقي انا و خدمه العملاء (اكتب 'خروج')"], border_color=MAGENTA, text_color=CYAN))
    while not state["closed"].is_set():
        try:
            user_msg = input(f"\n{YELLOW}{BOLD}أنت: {RESET}").strip()
        except (EOFError, KeyboardInterrupt):
            user_msg = "خروج"

        if not user_msg:
            continue

        if user_msg == "خروج":
            disc = [{
                "id": next_id(),
                "channel": CHANNEL,
                "data": {
                    "operation": "disconnect",
                    "chatId": "deprecated",
                    "userId": "deprecated",
                    "secureKey": state["secure_key"],
                },
                "clientId": state["client_id"],
            }]
            try:
                send_cometd(app, disc)
            except Exception:
                pass
            state["closed"].set()
            app.close()
            break

        with print_lock:
            print(make_box([f"أنت: {user_msg}"], border_color=CYAN, text_color=YELLOW))

        send_payload = [{
            "id": next_id(),
            "channel": CHANNEL,
            "data": {
                "operation": "sendMessage",
                "message": user_msg,
                "chatId": "deprecated",
                "userId": "deprecated",
                "secureKey": state["secure_key"],
            },
            "clientId": state["client_id"],
        }]
        try:
            send_cometd(app, send_payload)
        except Exception as exc:
            show_incoming(f"[-] تعذر إرسال الرسالة: {exc}")
            break


def main() -> None:
    global active_number
    print(make_box(["خدمه العملاء اتصالات"], border_color=MAGENTA, text_color=GREEN))
    email = input(f"{CYAN}الايميل: {RESET}").strip()
    password = input(f"{CYAN}الباسورد: {RESET}").strip()
    raw_number = input(f"{CYAN}الرقم: {RESET}").strip()
    active_number = raw_number
    number = raw_number.lstrip("0")

    print(make_box(["يتم تسجيل الدخول.."], border_color=YELLOW, text_color=YELLOW))
    try:
        r = login(email, password)
    except requests.RequestException as exc:
        print(make_box([f"[-] خطأ أثناء تسجيل الدخول: {exc}"], border_color=YELLOW, text_color=YELLOW))
        return

    if "true" not in r.text:
        print(make_box(["[-] فشل تسجيل الدخول."], border_color=YELLOW, text_color=YELLOW))
        return

    print(make_box(["يتم الاتصال بخدمه العملاء.."], border_color=CYAN, text_color=CYAN))
    auth_token = r.headers.get("auth", "")
    if auth_token and not auth_token.startswith("Bearer "):
        auth_token = f"Bearer {auth_token}"
    cookie_val = r.headers.get("Set-Cookie", "").split(";")[0]

    session_info = fetch_chat_session(number, auth_token, cookie_val)
    start_terminal_chat(
        enc_param=session_info["enc_param"],
        cookie=session_info["cookie"],
    )


if __name__ == "__main__":
    main()
'''

EMBEDDED_MY_ETISALAT = r"""import requests
import hashlib
import json
import os
import time

# ============================================================
#   إعدادات
# ============================================================
BASE_URL = "https://mab.etisalat.com.eg:11003"
DEVICE_ID = "b61c90c58c612671"

BASE_HEADERS = {
    "applicationVersion": "2", "applicationName": "MAB",
    "Accept": "text/xml", "Language": "ar",
    "APP-BuildNumber": "10752", "APP-Version": "37.1.1",
    "OS-Type": "Android", "OS-Version": "16", "APP-STORE": "GOOGLE",
    "C-Type": "Unknown", "Is-Corporate": "false",
    "Content-Type": "text/xml; charset=UTF-8",
    "User-Agent": "okhttp/5.0.0-alpha.11",
}

# ============================================================
#   أدوات التوقيع
# ============================================================
def sign(url_path, body_xml):
    h = hashlib.sha256(f"{url_path}{DEVICE_ID}".encode()).hexdigest()
    u = hashlib.sha256(url_path.encode()).hexdigest()
    b = hashlib.sha256(body_xml.encode()).hexdigest() if body_xml else ""
    return h, u, b

def get_headers(url_path, body_xml):
    h, u, b = sign(url_path, body_xml)
    headers = BASE_HEADERS.copy()
    headers.update({"headerSignature": h, "urlSignature": u, "bodySignature": b})
    return headers

# ============================================================
#   دوال الانشاء
# ============================================================
def send_otp(phone, email):
    url_path = "/Saytar/rest/authentication/sendVerificationcode"
    xml_body = (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        "<sendVerificationCodeRequest>"
        "<broadBandNumber></broadBandNumber>"
        "<channel>MAB</channel>"
        f"<contactPhone>{phone}</contactPhone>"
        f"<email>{email}</email>"
        "<isBroadBand>false</isBroadBand>"
        "<msisdnType>1</msisdnType>"
        f"<subscriberNumber>{phone}</subscriberNumber>"
        "</sendVerificationCodeRequest>"
    )
    try:
        headers = get_headers(url_path, xml_body)
        r = requests.post(BASE_URL + url_path, headers=headers, data=xml_body.encode('utf-8'), timeout=15)
        
        if "<status>true</status>" not in r.text:
            print("\n" + "="*50)
            print(f"فشل الطلب! كود الاستجابة: {r.status_code}")
            print(f"الرد من السيرفر:\n{r.text}")
            print("="*50 + "\n")
            return False
            
        return True
    except Exception as e:
        print(f"\n[خطأ اتصال] {e}\n")
        return False

def verify_otp(phone, email, otp):
    url_path = "/Saytar/rest/authentication/verifyVerificationcode"
    xml_body = (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        "<verifyVrificationCodeRequest>"
        "<broadBandNumber></broadBandNumber>"
        "<channel>MAB</channel>"
        f"<contactPhone>{phone}</contactPhone>"
        f"<email>{email}</email>"
        "<isBroadBand>false</isBroadBand>"
        "<msisdnType>1</msisdnType>"
        f"<subscriberNumber>{phone}</subscriberNumber>"
        f"<verificationCode>{otp}</verificationCode>"
        "</verifyVrificationCodeRequest>"
    )
    try:
        headers = get_headers(url_path, xml_body)
        r = requests.post(BASE_URL + url_path, headers=headers, data=xml_body.encode('utf-8'), timeout=15)
        
        if "<status>true</status>" not in r.text:
            print("\n" + "="*50)
            print(f"فشل التحقق! كود الاستجابة: {r.status_code}")
            print(f"الرد من السيرفر:\n{r.text}")
            print("="*50 + "\n")
            return False
            
        return True
    except Exception as e:
        print(f"\n[خطأ اتصال] {e}\n")
        return False

def register_user(phone, email, password):
    url_path = "/Saytar/rest/authentication/register"
    xml_body = (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        "<registerRequest>"
        "<broadBandNumber></broadBandNumber>"
        "<channel>MAB</channel>"
        f"<contactPhone>{phone}</contactPhone>"
        f"<email>{email}</email>"
        "<identifier>1</identifier>"
        "<identifierType>1</identifierType>"
        "<imsi></imsi>"
        "<isBroadBand>false</isBroadBand>"
        "<msisdnType>1</msisdnType>"
        f"<password>{password}</password>"
        f"<subscriberNumber>{phone}</subscriberNumber>"
        f"<userName>{email}</userName>"
        "</registerRequest>"
    )
    try:
        headers = get_headers(url_path, xml_body)
        r = requests.post(BASE_URL + url_path, headers=headers, data=xml_body.encode('utf-8'), timeout=15)
        
        if "<status>true</status>" not in r.text:
            print("\n" + "="*50)
            print(f"فشل إنشاء الحساب! كود الاستجابة: {r.status_code}")
            print(f"الرد من السيرفر:\n{r.text}")
            print("="*50 + "\n")
            return False
            
        return True
    except Exception as e:
        print(f"\n[خطأ اتصال] {e}\n")
        return False

# ============================================================
#   التشغيل
# ============================================================
def main():
    print("=" * 50)
    print("مكرر حسابات اتصالات - Terminal Edition")
    print("المطور: Kemo")
    print("=" * 50)

    while True:
        phone = input("\nأدخل رقم الموبايل (أو 'q' للخروج): ").strip()
        if phone.lower() == 'q':
            break

        email = input("أدخل الإيميل: ").strip()

        print("\nجاري طلب كود التفعيل...")
        if not send_otp(phone, email):
            print("فشل إرسال الكود. راجع الرد فوق.")
            continue

        print("تم إرسال الكود!")
        otp = input("أدخل كود التفعيل اللي وصلك: ").strip()

        print("جاري التحقق من الكود...")
        if not verify_otp(phone, email, otp):
            print("الكود غلط أو منتهي الصلاحية.")
            continue

        print("تم التحقق!")
        password = input("أدخل الباسورد اللي عايز تحطه: ").strip()

        print("جاري إنشاء الحساب...")
        if register_user(phone, email, password):
            print("\nتم إنشاء الحساب بنجاح!")
            
            accounts = {}
            if os.path.exists("accounts.json"):
                with open("accounts.json", "r", encoding="utf-8") as f:
                    accounts = json.load(f)
            accounts[phone] = {"phone": phone, "email": email, "password": password}
            with open("accounts.json", "w", encoding="utf-8") as f:
                json.dump(accounts, f, ensure_ascii=False, indent=4)
            print("تم حفظ الحساب في accounts.json")
        else:
            print("\nفشل إنشاء الحساب. راجع الرد فوق.")

if __name__ == "__main__":
    main()"""

EMBEDDED_DEL_ACCOUNTS = r"""import requests
import hashlib
import xml.etree.ElementTree as ET
import base64
import json

# ============================================================
#   إعدادات
# ============================================================
BASE_URL = "https://mab.etisalat.com.eg:11003"
DEVICE_ID = "b61c90c58c612671" # لازم يكون نفس الـ ID اللي مسجل بيه

BASE_HEADERS = {
    "applicationVersion": "2", "applicationName": "MAB",
    "Accept": "text/xml", "Language": "ar",
    "APP-BuildNumber": "10752", "APP-Version": "37.1.1",
    "OS-Type": "Android", "OS-Version": "16", "APP-STORE": "GOOGLE",
    "C-Type": "4G", "Is-Corporate": "false",
    "Content-Type": "text/xml; charset=UTF-8",
    "User-Agent": "okhttp/5.0.0-alpha.11",
}

# ============================================================
#   أدوات التوقيع
# ============================================================
def sign(url_path, body_xml):
    h = hashlib.sha256(f"{url_path}{DEVICE_ID}".encode()).hexdigest()
    u = hashlib.sha256(url_path.encode()).hexdigest()
    b = hashlib.sha256(body_xml.encode()).hexdigest() if body_xml else ""
    return h, u, b

def get_headers(url_path, body_xml, auth_token=None, jsession=None):
    h, u, b = sign(url_path, body_xml)
    headers = BASE_HEADERS.copy()
    headers.update({"headerSignature": h, "urlSignature": u, "bodySignature": b})
    if auth_token:
        headers["auth"] = f"Bearer {auth_token}"
    if jsession:
        headers["Cookie"] = f"JSESSIONID={jsession}; path=/; HttpOnly"
    return headers

# ============================================================
#   تسجيل الدخول
# ============================================================
def login(email, password):
    url_path = "/Saytar/rest/authentication/loginWithPlan"
    auth_b64 = base64.b64encode(f"{email}:{password}".encode()).decode()
    
    xml_body = (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        "<loginRequest>"
        f"<deviceId>{DEVICE_ID}</deviceId>"
        "<firstLoginAttempt>true</firstLoginAttempt>"
        "<modelType>SM-A217F</modelType><osVersion>16</osVersion>"
        "<platform>Android</platform>"
        f"<udid>{DEVICE_ID}</udid>"
        "</loginRequest>"
    )
    
    headers = get_headers(url_path, xml_body)
    headers["Authorization"] = f"Basic {auth_b64}"
    
    try:
        r = requests.post(BASE_URL + url_path, headers=headers, data=xml_body.encode('utf-8'), timeout=15)
        if r.status_code == 200 and "<status>true</status>" in r.text:
            token = r.headers.get("auth", "").replace("Bearer ", "").strip()
            jsession = r.cookies.get_dict().get("JSESSIONID", "")
            
            # استخراج رقم الموبايل من التوكن
            try:
                parts = token.split(".")
                pad = "=" * (-len(parts[1]) % 4)
                payload = json.loads(base64.urlsafe_b64decode(parts[1] + pad))
                phone = payload.get("selectedDial")
            except Exception:
                phone = None
                
            return token, jsession, phone
        return None, None, None
    except Exception as e:
        print(f"[خطأ تسجيل الدخول] {e}")
        return None, None, None

# ============================================================
#   حذف الحساب
# ============================================================
def delete_account(email, token, jsession):
    url_path = "/Saytar/rest/quickAccess/deleteAccount"
    
    xml_body = (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>"
        "<deleteUserAccountRequest>"
        f"<email>{email}</email>"
        "</deleteUserAccountRequest>"
    )
    
    headers = get_headers(url_path, xml_body, auth_token=token, jsession=jsession)
    
    try:
        r = requests.post(BASE_URL + url_path, headers=headers, data=xml_body.encode('utf-8'), timeout=15)
        print("\n" + "="*50)
        print(f"كود الاستجابة: {r.status_code}")
        print(f"الرد من السيرفر:\n{r.text}")
        print("="*50 + "\n")
        
        return "<status>true</status>" in r.text
    except Exception as e:
        print(f"[خطأ اتصال] {e}")
        return False

# ============================================================
#   التشغيل
# ============================================================
def main():
    print("=" * 50)
    print("أداة حذف حسابات اتصالات - Terminal Edition")
    print("المطور: Kemo")
    print("=" * 50)

    while True:
        email = input("\nأدخل الإيميل (أو 'q' للخروج): ").strip()
        if email.lower() == 'q':
            break

        password = input("أدخل الباسورد: ").strip()

        print("\nجاري تسجيل الدخول...")
        token, jsession, phone = login(email, password)
        
        if not token:
            print("فشل تسجيل الدخول. تأكد من الإيميل والباسورد.")
            continue
            
        print(f"تم تسجيل الدخول! (الرقم: {phone})")
        
        print("جاري إرسال طلب حذف الحساب...")
        if delete_account(email, token, jsession):
            print("تم حذف الحساب بنجاح!")
        else:
            print("فشل حذف الحساب. راجع الرد فوق.")

if __name__ == "__main__":
    main()"""

DEFAULT_SCRIPTS = [("kero", EMBEDDED), ("Tofas", EMBEDDED_TOFAS),
                   ("etisalat", EMBEDDED_ETISALAT),
                   ("my_etisalat", EMBEDDED_MY_ETISALAT),
                   ("del_accounts", EMBEDDED_DEL_ACCOUNTS)]
SEED_MARKER = os.path.join(HERE, ".seeded.json")


def log(*args):
    print(*args, flush=True)


# =====================================================================
# تيليجرام
# =====================================================================


class Telegram(object):
    def __init__(self, token):
        self.token = token
        self.chat_id = None
        self.last_text = ""

    def call(self, method, _http_timeout=30, **params):
        url = "%s/bot%s/%s" % (API_BASE, self.token, method)
        data = json.dumps(params).encode("utf-8") if params else b"{}"
        request = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=_http_timeout) as response:
                payload = json.loads(response.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", "replace")[:300]
            raise RuntimeError("Telegram %s failed (%s): %s" % (method, error.code, body))
        except Exception as error:
            raise RuntimeError("Telegram %s failed: %s" % (method, error))
        if not payload.get("ok"):
            raise RuntimeError("Telegram %s: %s" % (method, payload.get("description")))
        return payload.get("result")

    def send(self, chat_id, text, keyboard=None, markdown_html=False):
        if not chat_id:
            return
        text = (text or "").strip("\n")
        if not text:
            return
        while text:
            chunk, text = text[:MAX_MESSAGE], text[MAX_MESSAGE:]
            params = {"chat_id": chat_id, "text": chunk,
                      "disable_web_page_preview": True}
            if markdown_html:
                params["parse_mode"] = "HTML"
            if keyboard:
                params["reply_markup"] = keyboard
                keyboard = None
            try:
                self.call("sendMessage", **params)
                self.last_text = chunk
            except RuntimeError as error:
                log(str(error))
                time.sleep(2)

    def updates(self, offset, timeout=25):
        try:
            return self.call("getUpdates", _http_timeout=timeout + 10, offset=offset,
                             timeout=timeout,
                             allowed_updates=["message", "callback_query"]) or []
        except RuntimeError as error:
            log(str(error))
            time.sleep(3)
            return []

    def download(self, file_id):
        info = self.call("getFile", file_id=file_id)
        url = "%s/file/bot%s/%s" % (API_BASE, self.token, info["file_path"])
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.read()


# =====================================================================
# التخزين: فولدر scripts جانب البوت
# =====================================================================


def ensure_scripts_dir():
    if not os.path.isdir(SCRIPTS_DIR):
        try:
            os.makedirs(SCRIPTS_DIR)
        except OSError:
            pass


def list_scripts():
    ensure_scripts_dir()
    try:
        names = [n[:-3] for n in os.listdir(SCRIPTS_DIR)
                 if n.endswith(".py") and NAME_RE.match(n[:-3])]
    except OSError:
        return []
    return sorted(names)


def read_script(name):
    path = os.path.join(SCRIPTS_DIR, "%s.py" % name)
    if not os.path.isfile(path):
        return None, None
    try:
        with io.open(path, encoding="utf-8") as handle:
            return handle.read(), path
    except OSError:
        return None, None


def write_script(name, code):
    ensure_scripts_dir()
    path = os.path.join(SCRIPTS_DIR, "%s.py" % name)
    with io.open(path, "w", encoding="utf-8") as handle:
        handle.write(code)
    return path


def delete_script(name):
    path = os.path.join(SCRIPTS_DIR, "%s.py" % name)
    if not os.path.isfile(path):
        return False
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def seed_scripts():
    """أول مرة بس: بنحفظ السكربتات الافتراضية في الفولدر عشان يبقى ليها زرار."""
    done = []
    try:
        with open(SEED_MARKER, encoding="utf-8") as handle:
            done = json.load(handle) or []
    except Exception:
        done = []
    changed = False
    for name, code in DEFAULT_SCRIPTS:
        if name in done:
            continue
        if not os.path.isfile(os.path.join(SCRIPTS_DIR, "%s.py" % name)):
            write_script(name, code)
        done.append(name)
        changed = True
    if changed:
        try:
            with open(SEED_MARKER, "w", encoding="utf-8") as handle:
                json.dump(done, handle)
        except OSError:
            pass


# =====================================================================
# أدوات
# =====================================================================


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


def script_emoji(name):
    """ايموجي ثابت لكل سكريبت، ومش بيتكرر لو الإسمين طلعوا نفس الإيموجي."""
    fixed = {"kero": "\U0001F4D5", "Tofas": "\U0001F680", "gemini": "\U0001F9E0"}
    if name in fixed:
        return fixed[name]
    return SCRIPT_EMOJIS[sum(ord(ch) for ch in name) % len(SCRIPT_EMOJIS)]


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


def react(telegram, chat_id, message_id, emoji):
    """ريأكشن 👀 / ✅ / ❌ على رسالة، عن طريق تيليجرام."""
    if not message_id:
        return
    try:
        telegram.call("setMessageReaction", chat_id=chat_id, message_id=message_id,
                      reaction=[{"type": "emoji", "emoji": emoji}])
    except Exception as exc:
        log(str(exc))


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


class Cancelled(Exception):
    pass


class Tee(io.TextIOBase):
    """بيجمع اللي السكربت بيطبعه، وبيتبعت مع السؤال أو في الآخر."""

    def __init__(self):
        self.lock = threading.Lock()
        self.buffer = ""
        self.original = sys.__stdout__

    def write(self, text):
        if not text:
            return 0
        with self.lock:
            self.buffer += text
        live_push(text)
        if self.original is not None:
            try:
                self.original.write(text)
                self.original.flush()
            except Exception:
                pass
        return len(text)

    def flush(self):
        pass

    def take(self):
        with self.lock:
            text, self.buffer = self.buffer, ""
        return text


# =====================================================================
# التشغيل
# =====================================================================


class Runner(object):
    def __init__(self, telegram):
        self.telegram = telegram
        self.answers = queue.Queue()
        self.thread = None
        self.cancelled = threading.Event()
        self.tee = Tee()

    def _inject(self, exc):
        if self.thread and self.thread.ident and self.thread.is_alive():
            try:
                ctypes.pythonapi.PyThreadState_SetAsyncExc(
                    ctypes.c_long(self.thread.ident), ctypes.py_object(exc))
            except Exception:
                pass

    def _ask(self, prompt=""):
        if self.cancelled.is_set():
            raise Cancelled()
        pending = self.tee.take()
        question = (pending.strip() + "\n\n" + str(prompt).strip()).strip()
        if question:
            self.telegram.send(SESSION["chat_id"], question,
                               keyboard=answer_keyboard(question))
        elif not (self.telegram.last_text or "").rstrip().endswith((":", "?", "؟")):
            self.telegram.send(SESSION["chat_id"], "السكريبت بيسأل (مفيش نص):")
        SESSION["waiting"] = True
        SESSION["answer"] = None
        try:
            got = self.answers.get(timeout=INPUT_TIMEOUT)
        except queue.Empty:
            got = None
        SESSION["waiting"] = False
        if got is None or self.cancelled.is_set():
            raise Cancelled()
        return got

    def run_source(self, chat_id, name, source):
        global RUNNING
        if RUNNING:
            return self.telegram.send(chat_id, "فيه سكريبت شغال دلوقتي. استنى يخلص أو ابعت /cancel.")
        RUNNING = True
        SESSION.update({"active": True, "waiting": False, "chat_id": chat_id,
                        "answer": None, "event": None})
        started = time.time()
        status = None
        code = 0
        live_start(lambda method, params: self.telegram.call(method, **params), chat_id)
        try:
            _install_stand_ins()
            old_stdout, old_stdin, old_input = sys.stdout, sys.stdin, builtins.input
            self.tee = Tee()
            sys.stdout = self.tee
            sys.stdin = io.StringIO("")
            builtins.input = lambda prompt="": self._ask(prompt)
            scope = {"__name__": "__main__", "__file__": os.path.join(SCRIPTS_DIR, name + ".py")}
            try:
                exec(compile(source, name + ".py", "exec"), scope)
            finally:
                builtins.input = old_input
                sys.stdout, sys.stdin = old_stdout, old_stdin
        except SystemExit as exit_error:
            code = exit_error.code if exit_error.code is not None else 0
        except Cancelled:
            code = "cancelled"
        except BaseException:
            code = 1
            status = traceback.format_exc(limit=4)
        finally:
            SESSION.update({"active": False, "waiting": False, "event": None,
                            "answer": None, "chat_id": None})
            RUNNING = False

        live_stop()
        secs = round(time.time() - started, 1)
        body = cap(clean_output(self.tee.take() + ("\n" + status if status else "")).strip())
        LAST.update({"name": name, "code": code, "output": body})

        react_msg = SESSION.get("react_msg")
        SESSION["react_msg"] = None
        if react_msg:
            react(self.telegram, react_msg[0], react_msg[1], "✅" if code == 0 else "❌")
        self.telegram.send(chat_id, result_card(name, code, secs, body),
                           keyboard=result_keyboard(name), markdown_html=True)

    def start(self, chat_id, name, source):
        self.cancelled.clear()
        while not self.answers.empty():
            try:
                self.answers.get_nowait()
            except queue.Empty:
                break
        self.thread = threading.Thread(target=self.run_source,
                                       args=(chat_id, name, source), daemon=True)
        self.thread.start()

    def answer(self, text):
        if not SESSION.get("waiting"):
            return False
        self.answers.put(text)
        return True

    def cancel(self, chat_id):
        global RUNNING
        if not RUNNING:
            return self.telegram.send(chat_id, "مفيش حاجة شغالة.")
        self.telegram.send(chat_id, "بوّقف.")
        self.cancelled.set()
        self._inject(Cancelled)
        self.answers.put(None)


# =====================================================================
# الأوامر
# =====================================================================


def cmd_help(telegram, chat_id):
    telegram.send(chat_id,
                  "ابعت ملف .py وهشغّله على طول وارجّعلك النتيجة.\n"
                  "لو عايز تحفظه: ابعت الملف والكابشن فيه الاسم.\n"
                  "لو السكريبت سأل (input) هيسألك هنا، ابعت الرد عادي.\n"
                  "/cancel يوقف التشغيل.\n"
                  "/save اسم + الكود تحته\n"
                  "/list  /run اسم  /del اسم  /last",
                  keyboard=scripts_keyboard())


def cmd_list(telegram, chat_id):
    names = list_scripts()
    if not names:
        return telegram.send(chat_id, "مفيش سكريبتات لسه. اضغط ➕ إضافة سكربت.",
                             keyboard=scripts_keyboard())
    shown = ", ".join(names[:MAX_LIST])
    more = "" if len(names) <= MAX_LIST else "\nو%s كمان" % (len(names) - MAX_LIST)
    telegram.send(chat_id, "عندك %d:\n%s%s\n\nدوس على الاسم تشغّله."
                  % (len(names), shown, more), keyboard=scripts_keyboard())


def cmd_save(telegram, chat_id, rest):
    name = clean_name(rest)
    code = rest.split("\n", 1)[1] if "\n" in rest else ""
    if not name:
        return telegram.send(chat_id, "اكتب الاسم صح: /save اسم")
    if not code.strip():
        return telegram.send(chat_id, "مفيش كود. اكتب الاسم في أول سطر والكود تحته.")
    if len(code) > MAX_SOURCE:
        return telegram.send(chat_id, "الكود كبير أوي.")
    write_script(name, code)
    telegram.send(chat_id, "تم، حفظت: %s" % name, keyboard=scripts_keyboard())


def cmd_run(telegram, runner, chat_id, rest):
    name = clean_name(rest)
    if not name:
        return telegram.send(chat_id, "اكتب اسم السكريبت: /run اسم")
    source, _path = read_script(name)
    if source is None:
        return telegram.send(chat_id, "مفيش سكريبت اسمه %s. /list" % name)
    react(telegram, chat_id, message.get("message_id"), "👀")
    SESSION["react_msg"] = (chat_id, message.get("message_id"))
    runner.start(chat_id, name, source)


def cmd_del(telegram, chat_id, rest):
    name = clean_name(rest)
    if not name:
        return telegram.send(chat_id, "اكتب اسم السكريبت: /del اسم")
    if not delete_script(name):
        return telegram.send(chat_id, "مفيش سكريبت اسمه %s." % name)
    telegram.send(chat_id, "تمسح: %s" % name, keyboard=scripts_keyboard())


def cmd_last(telegram, chat_id):
    if not LAST["name"]:
        return telegram.send(chat_id, "لسه مفيش تشغيل.")
    body = LAST["output"] or "مفيش مخرجات"
    telegram.send(chat_id, "آخر تشغيل: %s (كود %s)\n%s"
                  % (LAST["name"], LAST["code"], cap(body)))


def cmd_document(telegram, runner, chat_id, doc, caption):
    size = int(doc.get("file_size") or 0)
    if size > MAX_SOURCE:
        return telegram.send(chat_id, "الملف كبير أوي.")
    name = clean_name(caption)
    try:
        raw = telegram.download(doc["file_id"])
    except Exception as exc:
        return telegram.send(chat_id, "مش عرفت أنزّل الملف: %s" % exc)
    try:
        code = raw.decode("utf-8")
    except UnicodeDecodeError:
        return telegram.send(chat_id, "الملف مش نص UTF-8.")
    if name:
        write_script(name, code)
        return telegram.send(chat_id, "تم، حفظت: %s" % name, keyboard=scripts_keyboard())
    label = clean_name(os.path.splitext(doc.get("file_name") or "")[0]) or "script"
    runner.start(chat_id, label, code)


def handle(telegram, runner, owner, msg):
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    if chat.get("type") != "private":
        return
    chat_id = chat.get("id")
    if int(user.get("id") or 0) != owner:
        return

    text = (msg.get("text") or "").strip()

    if SESSION.get("active") and SESSION.get("waiting") and chat_id == SESSION.get("chat_id"):
        low = text.lower()
        if low in ("/cancel", "/stop", "الغاء", "إلغاء", "الغي"):
            return runner.cancel(chat_id)
        if not text:
            return telegram.send(chat_id, "مستني رد على السؤال. ابعت /cancel لو عايز تلغي.")
        runner.answer(text)
        return

    doc = msg.get("document")
    if doc:
        return cmd_document(telegram, runner, chat_id, doc, msg.get("caption") or "")

    if not text.startswith("/"):
        if runner.answer(text):
            return
        return telegram.send(chat_id, "ابعت ملف .py أو /save اسم والكود تحته. /help")

    cmd, _, rest = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    rest = rest.strip()

    if cmd == "/start":
        return telegram.send(chat_id, start_card(), keyboard=scripts_keyboard(),
                             markdown_html=True)
    if cmd == "/help":
        cmd_help(telegram, chat_id)
    elif cmd == "/list":
        cmd_list(telegram, chat_id)
    elif cmd == "/save":
        cmd_save(telegram, chat_id, rest)
    elif cmd == "/run":
        cmd_run(telegram, runner, chat_id, rest)
    elif cmd == "/del":
        cmd_del(telegram, chat_id, rest)
    elif cmd == "/last":
        cmd_last(telegram, chat_id)
    elif cmd == "/id":
        telegram.send(chat_id, "رقمك: %s" % user.get("id"))
    elif cmd in ("/cancel", "/stop"):
        runner.cancel(chat_id)
    else:
        telegram.send(chat_id, "مش فاهم. /help")


def handle_callback(telegram, runner, owner, cb):
    user = cb.get("from") or {}
    if owner and int(user.get("id") or 0) != owner:
        return
    cb_id = cb.get("id")
    if cb_id:
        try:
            telegram.call("answerCallbackQuery", callback_query_id=cb_id)
        except Exception as exc:
            log("answerCallbackQuery:", exc)
    data = (cb.get("data") or "").strip()
    message = cb.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id") or owner

    if data == "noop":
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
                return telegram.call("editMessageReplyMarkup", chat_id=chat_id,
                                     message_id=message_id, reply_markup=kb)
            except Exception as exc:
                log("editMessageReplyMarkup:", exc)
        return telegram.send(chat_id, "عندك %d سكريبت." % len(list_scripts()), keyboard=kb)
    if data.startswith("del:"):
        name = clean_name(data[4:])
        if not name:
            return telegram.send(chat_id, "اسم السكريبت مش صح.")
        if delete_script(name):
            return telegram.send(chat_id, "🗑 اتشال: <b>%s</b>" % html.escape(name),
                                 keyboard=scripts_keyboard(), markdown_html=True)
        return telegram.send(chat_id, "مفيش سكريبت اسمه %s." % html.escape(name))
    if data == "add":
        return telegram.send(chat_id,
                             "ابعت ملف .py هنا، وحط الاسم في الكابشن.\n"
                             "مثال: الكابشن يكون Tofas، وبعدها هيتحفظ ويزوّد زرار باسمه.")
    if data.startswith("ans:"):
        if not SESSION.get("waiting"):
            return telegram.send(chat_id, "مفيش سؤال مستني رد دلوقتي.")
        runner.answer(data[4:])
        return
    if not data.startswith("run:"):
        return
    name = clean_name(data[4:])
    if not name:
        return telegram.send(chat_id, "اسم السكريبت مش صح.")
    source, _path = read_script(name)
    if source is None:
        return telegram.send(chat_id, "مفيش سكريبت اسمه %s. /list" % name)
    if RUNNING:
        return telegram.send(chat_id, "فيه سكريبت شغال دلوقتي. استنى يخلص أو ابعت /cancel.")
    telegram.send(chat_id, "بشغّل %s..." % name)
    runner.start(chat_id, name, source)


# =====================================================================
# الإعداد والتشغيل
# =====================================================================


def load_config():
    try:
        with open(CONFIG_PATH, encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:
        return {}


def save_config(config):
    with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
        json.dump(config, handle)
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except Exception:
        pass


def setup():
    log("اول مرة. هنجهز البوت.")
    log("هات التوكن من BotFather وحطه هنا (مش هيظهر في الشات ولا في الملف).")
    token = input("Bot token: ").strip()
    telegram = Telegram(token)
    me = telegram.call("getMe")
    log("تمام، البوت: @%s" % me.get("username"))
    log("افتح البوت في تيليجرام من نفس الموبايل وابعتله /start دلوقتي.")
    log("مستني أول رسالة منه علشان أسجل رقمك...")
    owner = None
    offset = 0
    while owner is None:
        for update in telegram.updates(offset, timeout=25):
            offset = update["update_id"] + 1
            message = update.get("message") or {}
            sender = message.get("from") or {}
            if sender.get("id"):
                owner = sender["id"]
                break
    config = {"token": token, "owner_id": owner}
    save_config(config)
    telegram.send(owner, "تم التسجيل. اضغط على أي سكريبت تشغّله، أو ➕ إضافة سكربت.",
                  keyboard=scripts_keyboard())
    log("اتسجل رقمك: %s" % owner)
    log("الملف: %s" % CONFIG_PATH)
    return config


def main():
    seed_scripts()
    config = load_config()
    if not config.get("token"):
        config = setup()
    telegram = Telegram(config["token"])
    owner = int(config["owner_id"])
    telegram.chat_id = owner
    runner = Runner(telegram)
    log("شغال. السكريبتات في: %s" % SCRIPTS_DIR)
    log("اقفل الشاشة عادي بس ما تقفلش التطبيق.")
    offset = 0
    while True:
        for update in telegram.updates(offset, timeout=25):
            offset = update["update_id"] + 1
            cb = update.get("callback_query")
            if cb:
                try:
                    handle_callback(telegram, runner, owner, cb)
                except Exception as exc:
                    log("خطأ في زرار:", exc)
                continue
            message = update.get("message")
            if not message:
                continue
            try:
                handle(telegram, runner, owner, message)
            except Exception as exc:
                log("خطأ في رسالة:", exc)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("\nقفلت البوت.")
    except Exception:
        traceback.print_exc()
