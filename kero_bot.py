#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""بوت تيليجرام بيشتغل على الموبايل، بنفس شكل بوت Render بالظبط.

ملف واحد. جواه السكربت الأصلي بتاعك، وأول مرة بيبدأ بيحفظه في فولدر scripts
جانبه عشان يبقى ليه زرار زيه زي أي سكربت تاني.

محتاج Python بس. مفيش أي حاجة تتحمل.
أول مرة بيسألك على توكن البوت في الكونسول ويحفظه في phone_bot_config.json
جانب الملف. التوكن مش مكتوب جوه الملف ومش بيتبعت في الشات.
"""

import ast
import base64
import builtins
import html
import importlib.machinery
import importlib.util
import ctypes
import io
import json
import os
import queue
import re
import sys
import subprocess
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
CONTACT_BUTTON = {"text": "\U0001F4DE \u062a\u0648\u0627\u0635\u0644 \u0645\u0639 \u0627\u0644\u0623\u062f\u0645\u0646",
                  "url": "https://t.me/ahmedsa_y"}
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
        self.adapters = {}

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

    def head(self, url, **kw):
        return self._call("HEAD", url, **kw)

    def patch(self, url, **kw):
        return self._call("PATCH", url, **kw)

    def options(self, url, **kw):
        return self._call("OPTIONS", url, **kw)

    def request(self, method, url, **kw):
        """زي requests.Session.request: بيوزّع على الفعل الصح بنفس الوسائط."""
        return self._call(str(method or "GET").upper(), url, **kw)

    def prepare_request(self, request):
        """بنجهّز طلب للـ send: نفس الفعل واللينك والهيدرز والجسم."""
        headers = dict(getattr(request, "headers", None) or {})
        cookies = getattr(request, "cookies", None)
        if cookies:
            headers.setdefault("Cookie", "; ".join(
                "%s=%s" % (name, value) for name, value in dict(cookies).items()))
        return _Prepared(getattr(request, "method", None) or "GET",
                         getattr(request, "url", "") or "", headers,
                         getattr(request, "data", None))

    def send(self, prepared, **kw):
        """بيبعت طلب مجهّز من prepare_request (أو أي حاجة بنفس الشكل)."""
        params = {"headers": dict(getattr(prepared, "headers", None) or {})}
        body = getattr(prepared, "body", None)
        if body is not None:
            params["data"] = body
        for name in ("timeout", "allow_redirects"):
            if name in kw:
                params[name] = kw[name]
        return self._call(getattr(prepared, "method", None) or "GET",
                          getattr(prepared, "url", "") or "", **params)

    def mount(self, prefix, adapter):
        """بديل requests: مفيش connection pooling هنا، فبنحفظه وخلاص."""
        self.adapters[str(prefix)] = adapter

    def unmount(self, prefix):
        self.adapters.pop(str(prefix), None)

    def close(self):
        pass


class _Prepared(object):
    """بديل requests.PreparedRequest: بيحفظ الطلب جاهز للإرسال."""

    def __init__(self, method="GET", url="", headers=None, body=None):
        self.method = str(method or "GET").upper()
        self.url = url or ""
        self.headers = _Headers(headers or {})
        self.body = body

    def __repr__(self):
        return "<Prepared %s %s>" % (self.method, self.url)


class _Request(object):
    """بديل requests.Request: بنجهّزه وبعدها بنبعته بـ prepare_request/send."""

    def __init__(self, method="GET", url="", headers=None, data=None,
                 params=None, **kw):
        self.method = str(method or "GET").upper()
        self.url = url or ""
        self.headers = dict(headers or {})
        self.data = data
        payload = kw.pop("json", None)
        if payload is not None:
            self.data = json.dumps(payload)
            self.headers.setdefault("Content-Type", "application/json")
        if params:
            joiner = "&" if "?" in self.url else "?"
            self.url = self.url + joiner + urllib.parse.urlencode(params)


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

    @staticmethod
    def head(url, **kw):
        return _Session().head(url, **kw)

    @staticmethod
    def patch(url, **kw):
        return _Session().patch(url, **kw)

    @staticmethod
    def options(url, **kw):
        return _Session().options(url, **kw)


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


# البدائل دي بتتحقن في sys.modules باسم المكتبة نفسها، فكل بديل لازم يكون
# موديول حقيقي عنده __spec__. أول ما نلحق كلاس (زي ما كان بيحصل مع requests)
# أو موديول من غير __spec__، أي سكريبت بيسأل
# importlib.util.find_spec("requests") بيرمي
# ValueError: requests.__spec__ is not set وبيقف قبل ما يشتغل خالص.

STAND_IN_ORIGIN = "phone-bot-standin"


class _HTTPAdapter(object):
    """بديل requests.adapters.HTTPAdapter: بيحفظ الإعدادات وخلاص."""

    def __init__(self, *args, **kwargs):
        self.max_retries = kwargs.get("max_retries", args[0] if args else 0)
        self.options = dict(kwargs)

    def close(self):
        pass


_REQUESTS_CODES = types.SimpleNamespace(
    ok=200, created=201, accepted=202, no_content=204, moved_permanently=301,
    found=302, not_modified=304, bad_request=400, unauthorized=401,
    forbidden=403, not_found=404, method_not_allowed=405, conflict=409,
    too_many_requests=429, server_error=500, service_unavailable=503)


def _requests_request(method, url, **kwargs):
    return _Session()._call(str(method).upper(), url, **kwargs)


def _stand_in_spec(name, package=False):
    """ModuleSpec حقيقي للبديل، عشان find_spec يرجّعه بدل ما يرمي ValueError."""
    try:
        spec = importlib.machinery.ModuleSpec(name, None, origin=STAND_IN_ORIGIN)
    except Exception:
        return None
    if package:
        spec.submodule_search_locations = []
    return spec


def _stand_in_module(name, attributes=None, package=False):
    """موديول بديل بشكل موديول عادي: نفس الاسم، و__spec__، و__loader__."""
    module = types.ModuleType(name)
    for key, value in (attributes or {}).items():
        setattr(module, key, value)
    module.__spec__ = _stand_in_spec(name, package)
    module.__loader__ = None
    if package:
        module.__path__ = []
    return module


def _register_stand_in(name, attributes=None, package=False):
    module = _stand_in_module(name, attributes, package)
    sys.modules[name] = module
    return module


def _repair_module_specs():
    """أي موديول في sys.modules من غير __spec__ بياخد واحد، عشان فحص
    السكريبتات بـ find_spec ما يقعش على موديول اتحقن من مكان تاني."""
    for name, module in list(sys.modules.items()):
        if name == "__main__" or not isinstance(module, types.ModuleType):
            continue
        if getattr(module, "__spec__", None) is not None:
            continue
        try:
            path = getattr(module, "__path__", None)
            spec = _stand_in_spec(name, package=path is not None)
            if spec is not None and path is not None:
                spec.submodule_search_locations = list(path)
            module.__spec__ = spec
        except Exception:
            pass


def _requests_stand_in():
    """requests بديل كموديول حقيقي (مش كلاس) ومعاه أجزاءه المعروفة."""
    exceptions = _register_stand_in("requests.exceptions", {
        "RequestException": _RequestException, "Timeout": _Timeout,
        "ConnectTimeout": _Timeout, "ReadTimeout": _Timeout,
        "ConnectionError": _RequestException, "HTTPError": _RequestException,
        "TooManyRedirects": _RequestException, "SSLError": _RequestException,
        "ProxyError": _RequestException, "InvalidURL": _RequestException,
        "MissingSchema": _RequestException, "InvalidSchema": _RequestException,
        "ChunkedEncodingError": _RequestException,
        "ContentDecodingError": _RequestException,
        "JSONDecodeError": ValueError})
    adapters = _register_stand_in("requests.adapters", {
        "HTTPAdapter": _HTTPAdapter, "Retry": _Retry, "DEFAULT_RETRIES": 0})
    structures = _register_stand_in("requests.structures", {
        "CaseInsensitiveDict": _Headers, "LookupDict": dict})
    sessions = _register_stand_in("requests.sessions", {
        "Session": _Session, "session": _Session})
    models = _register_stand_in("requests.models", {"Response": _Resp})
    status_codes = _register_stand_in("requests.status_codes",
                                      {"codes": _REQUESTS_CODES})
    api = _register_stand_in("requests.api", {
        "request": _requests_request,
        "get": _Requests.get, "post": _Requests.post,
        "put": lambda url, **kw: _Session().put(url, **kw),
        "delete": lambda url, **kw: _Session().delete(url, **kw),
        "head": lambda url, **kw: _Session().head(url, **kw),
        "patch": lambda url, **kw: _Session().patch(url, **kw),
        "options": lambda url, **kw: _Session().options(url, **kw)})
    return _stand_in_module("requests", {
        "Session": _Session, "session": _Session, "Response": _Resp,
        "RequestException": _RequestException, "Timeout": _Timeout,
        "exceptions": exceptions, "adapters": adapters,
        "structures": structures, "sessions": sessions, "models": models,
        "api": api, "status_codes": status_codes, "codes": _REQUESTS_CODES,
        "get": _Requests.get, "post": _Requests.post,
        "put": lambda url, **kw: _Session().put(url, **kw),
        "delete": lambda url, **kw: _Session().delete(url, **kw),
        "head": lambda url, **kw: _Session().head(url, **kw),
        "patch": lambda url, **kw: _Session().patch(url, **kw),
        "options": lambda url, **kw: _Session().options(url, **kw),
        "Request": _Request, "PreparedRequest": _Prepared,
        "request": _requests_request,
        "__version__": "2.31.0+phone-bot-standin"}, package=True)


def _install_stand_ins():
    if "requests" not in sys.modules and not _requests_ok():
        sys.modules["requests"] = _requests_stand_in()
    if "urllib3" not in sys.modules and not _has_module("urllib3"):
        retry = _register_stand_in("urllib3.util.retry", {"Retry": _Retry})
        util = _register_stand_in("urllib3.util", {"Timeout": _Timeout,
                                                   "retry": retry}, package=True)
        util.retry = retry
        pool = _register_stand_in("urllib3", {
            "PoolManager": _PoolManager,
            "HTTPConnectionPool": _PoolManager,
            "ProxyManager": _PoolManager,
            "Timeout": _Timeout,
            "Retry": _Retry,
            "exceptions": types.SimpleNamespace(
                InsecureRequestWarning=_Urllib3Warning,
                SecurityWarning=_Urllib3Warning,
                HTTPError=Exception, MaxRetryError=Exception,
                TimeoutError=Exception, ConnectionError=Exception,
                SSLError=Exception, ProtocolError=Exception,
                NewConnectionError=Exception, ProxyError=Exception,
                ReadTimeoutError=Exception),
            "disable_warnings": lambda *a, **k: None,
            "util": util,
            "__version__": "stdlib"}, package=True)
    requests_module = sys.modules.get("requests")
    urllib3_module = sys.modules.get("urllib3")
    if (getattr(getattr(requests_module, "__spec__", None), "origin", "") ==
            STAND_IN_ORIGIN and isinstance(urllib3_module, types.ModuleType)):
        packages = _register_stand_in("requests.packages",
                                      {"urllib3": urllib3_module}, package=True)
        sys.modules["requests.packages.urllib3"] = urllib3_module
        requests_module.packages = packages
    if "rich" not in sys.modules:
        try:
            import rich  # noqa: F401
        except ImportError:
            parts = {}
            widgets = ("SpinnerColumn", "BarColumn", "TextColumn",
                       "TaskProgressColumn", "MofNCompleteColumn",
                       "TimeElapsedColumn", "TimeRemainingColumn")
            for name, attributes in (
                    ("console", {"Console": _Console}),
                    ("panel", {"Panel": _Panel}),
                    ("text", {"Text": _Text}),
                    ("prompt", {"Prompt": _Prompt}),
                    ("progress", dict([("Progress", _Progress)] +
                                      [(widget, _Widget) for widget in widgets]))):
                parts[name] = _register_stand_in("rich." + name, attributes)
            _register_stand_in("rich", dict(parts), package=True)
    try:
        import rich.prompt as _real_prompt
        _real_prompt.Prompt.ask = staticmethod(_Prompt.ask)
    except Exception:
        pass
    _repair_module_specs()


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
EMBEDDED_TWIST = r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Twist Music Helper
DEV : Kemo

تنبيه:
- يعتمد السكربت على واجهات Twist الظاهرة في النسخة التي أرسلها المستخدم.
- لا توجد هنا معرفات باقات وهمية أو أسعار مفترضة؛ يتم جلب الباقات من الخادم.
- قد تتغير واجهات الخدمة أو شروطها، لذلك لا يمكن ضمان عملها دون اختبار بحسابك.
"""

import sys
import os
import re
import json
import time
import subprocess
import importlib.util
from datetime import datetime, timezone
from urllib.parse import urlparse
import webbrowser

# =========================
# إعدادات عامة
# =========================

BASE_URL = "https://api.twistmena.com/music"
APP_DOWNLOAD_URL = "https://play.google.com/store/apps/details?id=com.etisalat.music"
MONTHLY_LIMIT = 2000
HISTORY_PAGE_SIZE = 50
TIMEOUT = 25

# ملف تخزين تاريخ التجميع اليومي
COLLECT_LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".twist_collect_log.json")


def _load_collect_log():
    """قراءة سجل التجميع من الملف."""
    try:
        if os.path.exists(COLLECT_LOG_FILE):
            with open(COLLECT_LOG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}


def _save_collect_log(log):
    """حفظ سجل التجميع في الملف."""
    try:
        with open(COLLECT_LOG_FILE, "w", encoding="utf-8") as f:
            json.dump(log, f, ensure_ascii=False)
    except Exception:
        pass


def already_collected_today(phone):
    """
    True  → هذا الرقم جمع مهامه اليوم بالفعل.
    False → لم يجمع بعد أو كان آخر تجميع قبل اليوم.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    log   = _load_collect_log()
    return log.get(str(phone)) == today


def mark_collected_today(phone):
    """تسجيل أن هذا الرقم جمع مهامه اليوم."""
    today = datetime.now().strftime("%Y-%m-%d")
    log   = _load_collect_log()
    log[str(phone)] = today
    _save_collect_log(log)

# تثبيت المكتبات الناقصة فقط
def install_dependencies():
    required = {"requests": "requests"}
    def module_available(module):
        if module in sys.modules:
            return True
        try:
            return importlib.util.find_spec(module) is not None
        except Exception:
            return module in sys.modules

    missing = [package for module, package in required.items()
               if not module_available(module)]
    if not missing:
        return
    print("🔧 تثبيت المكتبات الناقصة:", ", ".join(missing))
    try:
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *missing]
        )
    except Exception as exc:
        print("❌ تعذر تثبيت المكتبات، هكمل تشغيل السكريبت:", exc)

install_dependencies()
import requests

# =========================
# ألوان الطرفية
# =========================

class C:
    R = "\033[0m"
    B = "\033[1m"
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    CYAN = "\033[96m"
    MAGENTA = "\033[95m"

def color(text, shade=C.R):
    return f"{shade}{text}{C.R}"

def pause():
    input("\nاضغط Enter للمتابعة...")

def clear():
    os.system("cls" if os.name == "nt" else "clear")

def banner():
    print(color("╔══════════════════════════════════════════════╗", C.CYAN))
    print(color("║              TWIST MUSIC HELPER              ║", C.MAGENTA + C.B))
    print(color("║                  DEV : Kemo                  ║", C.YELLOW + C.B))
    print(color("╚══════════════════════════════════════════════╝", C.CYAN))

# =========================
# أدوات مساعدة للبيانات
# =========================

def to_int(value, default=0):
    try:
        if isinstance(value, bool):
            return int(value)
        return int(float(str(value).replace(",", "").strip()))
    except (TypeError, ValueError):
        return default

def walk_dicts(value):
    """إرجاع كل القواميس الموجودة داخل JSON متداخل."""
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from walk_dicts(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_dicts(item)

def first_value(data, keys, default=None):
    if not isinstance(data, dict):
        return default
    for key in keys:
        value = data.get(key)
        if value is not None:
            return value
    return default

def extract_units(text):
    """استخراج عدد الوحدات من وصف عربي أو إنجليزي."""
    if not text:
        return 0
    value = str(text).lower()
    patterns = [
        r"(\d+)\s*(?:وحد(?:ة|ه|ات)|unit(?:s)?)",
        r"(?:وحد(?:ة|ه|ات)|unit(?:s)?)\s*[:\-]?\s*(\d+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, value, re.IGNORECASE)
        if match:
            return to_int(match.group(1))
    return 0

def parse_datetime(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        stamp = float(value)
        if stamp > 10**12:
            stamp /= 1000
        try:
            return datetime.fromtimestamp(stamp, tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None

# =========================
# واجهة Twist
# =========================

class TwistMusicAPI:
    def __init__(self):
        self.base_url = BASE_URL.rstrip("/")
        self.device_id = "AP3A.240905.015.A2"
        self.tg_device_id = self._uuid()
        self.session_id = self._uuid()
        self.token = None
        self.access_token = None
        self.tg_token = None
        self.refresh_token = None
        self.phone = None
        self.balance = 0
        self.session = requests.Session()

    @staticmethod
    def _uuid():
        import uuid
        return str(uuid.uuid4())

    def headers(self, extra=None):
        result = {
            "user-agent": "Twist-Mobile/11.2.9 (Android; 15; Mobile; music; ar-EG)",
            "app_version": "11.2.9",
            "appversion": "11.2.9",
            "channel": "mobileapp",
            "platform": "android",
            "accept": "application/json",
            "accept-language": "ar",
            "content-type": "application/json",
            "device_id": self.device_id,
            "tgdeviceid": self.tg_device_id,
            "sessionid": self.session_id,
            "host": "api.twistmena.com",
            "connection": "keep-alive",
        }
        if self.token:
            result["Authorization"] = f"Bearer {self.token}"
        if self.access_token:
            result["access-token"] = self.access_token
        if self.tg_token:
            result["tg-token"] = self.tg_token
        if self.refresh_token:
            result["tg-refresh-token"] = self.refresh_token
        if extra:
            result.update(extra)
        return result

    def request(self, method, path, **kwargs):
        url = path if path.startswith("http") else self.base_url + "/" + path.lstrip("/")
        kwargs.setdefault("headers", self.headers())
        kwargs.setdefault("timeout", TIMEOUT)
        return self.session.request(method, url, **kwargs)

    @staticmethod
    def format_phone(phone):
        phone = re.sub(r"[\s+\-()]", "", phone)
        if phone.startswith("0"):
            return "20" + phone[1:]
        if phone.startswith("20"):
            return phone
        return "20" + phone

    def send_otp(self, phone):
        formatted = self.format_phone(phone)
        try:
            response = self.request("POST", "/Dlogin/sendCode", json={"dial": formatted})
            if response.status_code == 200:
                self.phone = formatted
                return True, "تم إرسال رمز التحقق."
            return False, f"فشل إرسال الرمز: HTTP {response.status_code}"
        except requests.RequestException as exc:
            return False, f"مشكلة اتصال: {exc}"

    def verify_otp(self, code):
        if not self.phone:
            return False, "أرسل رقم الهاتف أولاً."
        payload = {
            "dial": self.phone,
            "verifyCode": code,
            "socialServiceName": "",
            "socialServiceToken": "",
        }
        try:
            response = self.request("POST", "/Dlogin/verify", json=payload)
            if response.status_code != 200:
                return False, f"فشل التحقق: HTTP {response.status_code}"
            data = response.json()
            self.token = first_value(data, ["token", "access_token"])
            self.access_token = first_value(data, ["accessToken"])
            self.tg_token = first_value(data, ["tgToken"])
            self.refresh_token = first_value(data, ["refreshToken"])
            if not any([self.token, self.access_token, self.tg_token]):
                return False, "لم يرجع الخادم رموز جلسة معروفة."
            return True, "تم تسجيل الدخول بنجاح."
        except (requests.RequestException, ValueError) as exc:
            return False, f"تعذر إكمال تسجيل الدخول: {exc}"

    def get_balance(self):
        try:
            response = self.request("GET", "/user/loyalty/balance/details")
            if response.status_code != 200:
                return None, f"HTTP {response.status_code}"
            data = response.json()
            balance = first_value(data, ["balance", "coins", "points"], None)
            if balance is None:
                for item in walk_dicts(data):
                    balance = first_value(item, ["balance", "coins", "points"], None)
                    if balance is not None:
                        break
            if balance is None:
                return None, "لم أتعرف على قيمة الرصيد في رد الخادم."
            self.balance = to_int(balance)
            return self.balance, None
        except (requests.RequestException, ValueError) as exc:
            return None, str(exc)

    def get_tasks(self):
        response = self.request("GET", "/user/loyalty/achievements/v2")
        if response.status_code != 200:
            raise RuntimeError(f"تعذر جلب المهام: HTTP {response.status_code}")
        data = response.json()
        tasks = []
        for category in data.get("badges", []) if isinstance(data, dict) else []:
            if not isinstance(category, dict):
                continue
            for task in category.get("badges", []) or []:
                if isinstance(task, dict):
                    tasks.append(task)
        return tasks

    def task_reward(self, task):
        reward = task.get("reward") or {}
        if isinstance(reward, dict):
            value = first_value(reward, ["points", "coins", "amount"], None)
            if value is not None:
                return to_int(value)
        return to_int(first_value(task, ["coins", "points", "rewardPoints"], 0))

    def collect_tasks(self):
        """تنفيذ المهام غير المكتملة مع إظهار نقاط كل مهمة."""
        try:
            tasks = self.get_tasks()
        except Exception as exc:
            return {"ok": False, "error": str(exc), "earned": 0, "success": 0, "failed": 0}

        earned = success_count = failed_count = 0
        print("\n" + color("نتيجة المهام:", C.CYAN + C.B))
        if not tasks:
            print("لم يرجع الخادم أي مهام.")
        for index, task in enumerate(tasks, 1):
            title = str(first_value(task, ["title", "name", "description"], f"مهمة {index}"))
            task_id = first_value(task, ["id", "actionId", "achievementId"])
            rewarded = bool(first_value(task, ["rewarded", "completed", "isCompleted"], False))
            reward = self.task_reward(task)

            if rewarded:
                print(color(f"↪ {title}: مكتملة مسبقاً (+{reward})", C.YELLOW))
                continue
            if not task_id:
                failed_count += 1
                print(color(f"✖ {title}: لا يوجد معرّف للمهمة", C.RED))
                continue

            try:
                response = self.request("POST", f"/loyalty/action/{task_id}")
                if response.status_code == 200:
                    success_count += 1
                    earned += reward
                    print(color(f"✔ {title} | +{reward} نقطة", C.GREEN))
                else:
                    failed_count += 1
                    print(color(f"✖ {title} | HTTP {response.status_code}", C.RED))
            except requests.RequestException as exc:
                failed_count += 1
                print(color(f"✖ {title} | {exc}", C.RED))

            time.sleep(0.25)

        return {
            "ok": True,
            "earned": earned,
            "success": success_count,
            "failed": failed_count,
        }

    def get_history(self):
        """قراءة سجل العمليات؛ يدعم أكثر من شكل شائع للصفحات."""
        all_items = []
        for page in range(1, 21):
            params = {"page": page, "limit": HISTORY_PAGE_SIZE}
            response = self.request("GET", "/user/loyalty/history", params=params)
            if response.status_code != 200:
                if page == 1:
                    raise RuntimeError(f"تعذر قراءة سجل العمليات: HTTP {response.status_code}")
                break
            data = response.json()
            if isinstance(data, list):
                items = data
            elif isinstance(data, dict):
                items = first_value(data, ["data", "history", "transactions", "items", "content"], [])
                if isinstance(items, dict):
                    items = first_value(items, ["items", "content", "data"], [])
            else:
                items = []
            if not isinstance(items, list) or not items:
                break
            all_items.extend(x for x in items if isinstance(x, dict))
            if len(items) < HISTORY_PAGE_SIZE:
                break
        return all_items

    def monthly_units_used(self):
        """حساب وحدات السحب هذا الشهر من أوصاف معاملات الخصم."""
        try:
            history = self.get_history()
        except Exception as exc:
            return None, f"تعذر قراءة سجل السحب: {exc}"

        now = datetime.now().astimezone()
        used = 0
        for item in history:
            description = str(first_value(item, ["description", "title", "name", "details"], ""))
            kind = str(first_value(item, ["type", "transactionType", "operation", "action"], "")).lower()
            status = str(first_value(item, ["status"], "")).lower()

            date_value = first_value(item, ["createdAt", "created_at", "date", "timestamp", "transactionDate"])
            transaction_date = parse_datetime(date_value)
            if transaction_date:
                local_date = transaction_date.astimezone()
                if (local_date.year, local_date.month) != (now.year, now.month):
                    continue

            is_debit = (
                "debit" in kind or "redeem" in kind or "withdraw" in kind
                or "خصم" in description or "استبدال" in description
                or "سحب" in description
            )
            if status and status not in ("success", "succeeded", "completed", "approved", "1"):
                continue
            if not is_debit:
                continue

            units = extract_units(description)
            if not units:
                units = to_int(first_value(item, ["units", "unitAmount", "amount"], 0))
            used += max(0, units)

        return used, None

    def get_packages(self):
        """جلب الباقات الحية من الخادم، دون استخدام معرفات افتراضية."""
        # جرّب أكثر من endpoint
        endpoints = [
            "/user/loyalty/packages",
            "/loyalty/packages",
            "/user/loyalty/redeem/packages",
        ]
        data = None
        last_status = None
        for ep in endpoints:
            try:
                response = self.request("GET", ep)
                last_status = response.status_code
                if response.status_code == 200:
                    data = response.json()
                    break
            except Exception:
                continue

        if data is None:
            raise RuntimeError(f"الخادم لم يعرض الباقات: HTTP {last_status}")

        # استخرج القائمة من أي شكل محتمل للـ response
        candidates = []
        if isinstance(data, list):
            candidates = data
        elif isinstance(data, dict):
            # جرّب كل المفاتيح الممكنة بعمق واحد وعمقين
            for key in ("packages", "data", "items", "offers", "results",
                        "redeemPackages", "loyaltyPackages", "content"):
                val = data.get(key)
                if isinstance(val, list) and val:
                    candidates = val
                    break
                if isinstance(val, dict):
                    for inner_key in ("packages", "items", "data", "content"):
                        inner = val.get(inner_key)
                        if isinstance(inner, list) and inner:
                            candidates = inner
                            break
                    if candidates:
                        break
            # لو لقينا dict فيه items مباشرة بدون wrapper
            if not candidates:
                for d in walk_dicts(data):
                    if isinstance(d.get("id"), (str, int)) and (
                        d.get("units") or d.get("unit") or d.get("quantity")
                    ):
                        candidates.append(d)

        if not isinstance(candidates, list):
            candidates = []

        packages = []
        seen = set()
        for item in candidates:
            if not isinstance(item, dict):
                continue
            package_id = first_value(item, ["id", "packageId", "productId",
                                            "offerId", "redeemId", "loyaltyPackageId"])
            units = first_value(item, ["units", "unit", "quantity",
                                       "amountUnits", "dataAmount", "value"])
            cost  = first_value(item, ["cost", "points", "coins", "price",
                                       "requiredPoints", "pointsRequired",
                                       "redeemPoints", "pointCost"])
            name  = first_value(item, ["name", "title", "description",
                                       "packageName", "displayName"], "باقة")
            if package_id is None:
                continue
            units = to_int(units, extract_units(str(name)))
            cost  = to_int(cost)
            if units <= 0 or cost <= 0:
                continue
            key = str(package_id)
            if key in seen:
                continue
            seen.add(key)
            packages.append({"id": key, "units": units, "cost": cost, "name": str(name)})

        return packages

    def redeem(self, package):
        """تنفيذ استبدال باقة واحدة بعد تأكيد المستخدم."""
        package_id = package["id"]
        paths = [
            f"/loyalty/redeem/{package_id}",
            f"/user/loyalty/redeem/{package_id}",
        ]
        last_status = None
        for path in paths:
            try:
                response = self.request("POST", path)
                last_status = response.status_code
                if response.status_code == 200:
                    return True, "تم إرسال طلب الاستبدال بنجاح."
                # لا نجرب مساراً بديلاً عند خطأ مصادقة/حظر.
                if response.status_code in (401, 403):
                    break
            except requests.RequestException as exc:
                return False, str(exc)
        return False, f"فشل الاستبدال. HTTP {last_status}"

# =========================
# تسجيل الدخول والتقارير
# =========================

def login(api):
    print(color("\nتسجيل الدخول برقم الهاتف", C.CYAN + C.B))
    phone = input("رقم الهاتف: ").strip()
    if not phone:
        print(color("لم يتم إدخال رقم.", C.RED))
        return False

    ok, message = api.send_otp(phone)
    print(message)
    if not ok:
        return False

    code = input("أدخل رمز OTP الذي وصلك: ").strip()
    if not re.fullmatch(r"\d{4,8}", code):
        print(color("رمز التحقق غير صالح من حيث التنسيق.", C.RED))
        return False

    ok, message = api.verify_otp(code)
    print(message)
    return ok

def show_monthly_report(api):
    used, error = api.monthly_units_used()
    if error:
        print(color(error, C.YELLOW))
        print(f"الحد الشهري: {MONTHLY_LIMIT} وحدة")
        return None
    remaining = max(0, MONTHLY_LIMIT - used)
    print(f"📦 المسحوب هذا الشهر: {used} وحدة")
    print(f"🎯 الحد الشهري: {MONTHLY_LIMIT} وحدة")
    print(f"🟢 المتبقي هذا الشهر: {remaining} وحدة")
    return remaining

def show_balance(api):
    balance, error = api.get_balance()
    if error:
        print(color(f"تعذر جلب الرصيد: {error}", C.RED))
        return None
    print(color(f"💰 رصيدك الحالي: {balance} نقطة", C.GREEN + C.B))
    return balance

def collect_and_redeem(api):
    # ── حماية التجميع اليومي ──────────────────────────────────────────────
    if already_collected_today(api.phone):
        from datetime import timedelta
        tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        print()
        print(color("╔══════════════════════════════════════════════╗", C.YELLOW))
        print(color("║   ⚠️  لقد تم جمع المهام مسبقاً اليوم        ║", C.YELLOW + C.B))
        print(color(f"║   📅  حاول غداً: {tomorrow}                 ║", C.CYAN))
        print(color("╚══════════════════════════════════════════════╝", C.YELLOW))

        # عرض الرصيد الحالي والباقات المتاحة للسحب
        print()
        current_balance = show_balance(api)
        if current_balance is None:
            return

        remaining = show_monthly_report(api)
        if remaining is None or remaining <= 0:
            if remaining is not None and remaining <= 0:
                print(color("\nوصلت إلى الحد الشهري للسحب.", C.YELLOW))
            return

        try:
            packages = api.get_packages()
        except Exception as exc:
            print(color(f"\nتعذر جلب الباقات: {exc}", C.RED))
            return

        if not packages:
            print(color("\n⚠️  الخادم لم يُرجع أي باقات قابلة للتحليل.", C.YELLOW))
            return

        affordable = [
            p for p in packages
            if p["cost"] <= current_balance and p["units"] <= remaining
        ]
        if not affordable:
            cheapest = min(packages, key=lambda p: p["cost"])
            print(color(
                f"\n⚠️  لا توجد باقة تناسب رصيدك حالياً.\n"
                f"   أرخص باقة: {cheapest['name']} | {cheapest['units']} وحدة | {cheapest['cost']} نقطة",
                C.YELLOW
            ))
            return

        affordable.sort(key=lambda p: (p["units"], -p["cost"]), reverse=True)
        print("\n" + color("الباقات المتاحة للسحب الآن:", C.CYAN + C.B))
        for index, pkg in enumerate(affordable, 1):
            print(f"{index}. {pkg['name']} | {pkg['units']} وحدة | {pkg['cost']} نقطة")
        print("0. إلغاء")

        choice = input("\nاختر الباقة للسحب: ").strip()
        if choice == "0" or not choice.isdigit() or not (1 <= int(choice) <= len(affordable)):
            print("تم الإلغاء." if choice == "0" else color("اختيار غير صحيح.", C.RED))
            return

        selected = affordable[int(choice) - 1]
        print(f"\nالباقة: {selected['name']} | {selected['units']} وحدة | {selected['cost']} نقطة")
        confirm = input("اكتب YES للتأكيد: ").strip()
        if confirm != "YES":
            print("تم إلغاء الاستبدال.")
            return

        ok, message = api.redeem(selected)
        print(color(message, C.GREEN if ok else C.RED))
        if ok:
            new_balance, _ = api.get_balance()
            print(f"الرصيد بعد السحب: {new_balance if new_balance is not None else 'غير متاح'}")
        return
    # ─────────────────────────────────────────────────────────────────────

    previous_balance, error = api.get_balance()
    if error:
        print(color(f"تعذر قراءة الرصيد قبل التجميع: {error}", C.RED))
        return
    print(f"\nالرصيد قبل التجميع: {previous_balance} نقطة")

    result = api.collect_tasks()
    if not result["ok"]:
        print(color(result["error"], C.RED))
        return

    # ── تسجيل التجميع بعد نجاحه فعلاً ───────────────────────────────────
    if result["success"] > 0:
        mark_collected_today(api.phone)
    # ─────────────────────────────────────────────────────────────────────

    # انتظر تحديث الرصيد من السيرفر (قد يتأخر بعد التجميع)
    current_balance = None
    balance_error   = None
    for _attempt in range(4):
        time.sleep(2)
        current_balance, balance_error = api.get_balance()
        if current_balance is not None and current_balance != previous_balance:
            break  # تحدّث فعلاً

    if balance_error or current_balance is None:
        print(color("تم تنفيذ طلبات المهام، لكن تعذر تحديث الرصيد.", C.YELLOW))
        current_balance = previous_balance + result["earned"]
    elif current_balance == previous_balance and result["earned"] > 0:
        # السيرفر لم يعكس النقاط بعد — نحسبها يدوياً
        print(color("⚠️  السيرفر لم يعكس النقاط فوراً — تم حسابها تقديرياً.", C.YELLOW))
        current_balance = previous_balance + result["earned"]

    print("\n" + color("ملخص التجميع", C.CYAN + C.B))
    print(f"المهام الناجحة: {result['success']}")
    print(f"المهام الفاشلة: {result['failed']}")
    print(f"النقاط المكتسبة حسب ردود المهام: {result['earned']}")
    print(f"الرصيد السابق: {previous_balance}")
    print(f"الرصيد الحالي: {current_balance}")
    print(f"فرق الرصيد الفعلي: {current_balance - previous_balance}")

    remaining = show_monthly_report(api)
    if remaining is None:
        print(color("\nلن أنفذ السحب تلقائياً لأن سجل السحب الشهري لم يُقرأ بشكل موثوق.", C.YELLOW))
        return
    if remaining <= 0:
        print(color("\nوصلت إلى الحد الشهري؛ لن يتم تنفيذ سحب إضافي.", C.YELLOW))
        return

    try:
        packages = api.get_packages()
    except Exception as exc:
        print(color(f"\nتعذر جلب الباقات: {exc}", C.RED))
        return

    if not packages:
        print(color("\n⚠️  الخادم لم يُرجع أي باقات قابلة للتحليل.", C.YELLOW))
        print("قد يكون الموقع قد غيّر شكل الـ response — راجع Kemo.")
        return

    # تشخيص واضح لكل باقة لماذا تم استبعادها
    affordable = []
    blocked_balance = 0
    blocked_limit   = 0
    for p in packages:
        fits_balance = p["cost"]  <= current_balance
        fits_limit   = p["units"] <= remaining
        if fits_balance and fits_limit:
            affordable.append(p)
        elif not fits_balance:
            blocked_balance += 1
        else:
            blocked_limit += 1

    if not affordable:
        print(color("\n⚠️  لا توجد باقة متاحة حالياً:", C.YELLOW))
        if blocked_balance:
            print(color(
                f"   • {blocked_balance} باقة تكلّف أكثر من رصيدك ({current_balance} نقطة)", C.YELLOW
            ))
        if blocked_limit:
            print(color(
                f"   • {blocked_limit} باقة تتجاوز المتبقي من الحد الشهري ({remaining} وحدة)", C.YELLOW
            ))
        # اعرض أرخص باقة موجودة كمرجع
        cheapest = min(packages, key=lambda p: p["cost"])
        print(color(
            f"\n   أرخص باقة موجودة: {cheapest['name']} | "
            f"{cheapest['units']} وحدة | {cheapest['cost']} نقطة",
            C.CYAN
        ))
        return

    affordable.sort(key=lambda p: (p["units"], -p["cost"]), reverse=True)
    print("\n" + color("الباقات المتاحة حسب الرصيد والحد الشهري:", C.CYAN + C.B))
    for index, pkg in enumerate(affordable, 1):
        print(f"{index}. {pkg['name']} | {pkg['units']} وحدة | {pkg['cost']} نقطة")
    print("0. إلغاء السحب")

    choice = input("\nاختر الباقة: ").strip()
    if choice == "0":
        print("تم تخطي السحب.")
        return
    if not choice.isdigit() or not (1 <= int(choice) <= len(affordable)):
        print(color("اختيار غير صحيح.", C.RED))
        return

    selected = affordable[int(choice) - 1]
    print("\nراجع العملية قبل تنفيذها:")
    print(f"الباقة: {selected['name']}")
    print(f"الوحدات: {selected['units']}")
    print(f"التكلفة: {selected['cost']} نقطة")
    confirm = input("اكتب YES للتأكيد: ").strip()
    if confirm != "YES":
        print("تم إلغاء الاستبدال.")
        return

    ok, message = api.redeem(selected)
    print(message)
    if ok:
        new_balance, _ = api.get_balance()
        print(f"الرصيد بعد السحب: {new_balance if new_balance is not None else 'غير متاح'}")
        used_after, err_after = api.monthly_units_used()
        if not err_after:
            print(f"المسحوب هذا الشهر بعد العملية: {used_after} وحدة")
            print(f"المتبقي: {max(0, MONTHLY_LIMIT - used_after)} وحدة")

def open_app():
    print("جاري فتح صفحة تطبيق Twist Music على Google Play...")
    try:
        opened = webbrowser.open(APP_DOWNLOAD_URL)
        if not opened:
            print("لو لم تفتح الصفحة تلقائياً، استخدم الرابط التالي:")
            print(APP_DOWNLOAD_URL)
    except Exception:
        print(APP_DOWNLOAD_URL)

def main():
    # القائمة الرئيسية تظهر أولاً؛ تسجيل الدخول مطلوب فقط للوظائف المرتبطة بالحساب.
    api = TwistMusicAPI()
    logged_in = False

    while True:
        clear()
        banner()
        print(color("\n╭────────────────────────────────────────────╮", C.CYAN))
        print(color("│  1) ", C.YELLOW + C.B) + color("عرض رصيد الكوينز", C.GREEN))
        print(color("│  2) ", C.YELLOW + C.B) + color("تجميع النقاط + السحب في عملية واحدة", C.GREEN))
        print(color("│  3) ", C.YELLOW + C.B) + color("تحميل تطبيق Twist Music", C.BLUE))
        print(color("│  0) ", C.YELLOW + C.B) + color("خروج", C.RED))
        print(color("╰────────────────────────────────────────────╯", C.CYAN))

        choice = input(color("\nاختيارك: ", C.MAGENTA + C.B)).strip()

        if choice in ("1", "2") and not logged_in:
            clear()
            banner()
            if not login(api):
                print(color("\nتعذر تسجيل الدخول. ارجع للقائمة وحاول مرة أخرى.", C.RED))
                pause()
                continue
            logged_in = True

        if choice == "1":
            clear()
            banner()
            show_balance(api)
            show_monthly_report(api)
            pause()
        elif choice == "2":
            clear()
            banner()
            collect_and_redeem(api)
            pause()
        elif choice == "3":
            open_app()
            pause()
        elif choice == "0":
            print("إلى اللقاء 👋")
            break
        elif choice not in ("1", "2", "3"):
            print(color("اختيار غير صحيح.", C.RED))
            time.sleep(1)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nتم الإيقاف.")
    except Exception as exc:
        print(color(f"\nحدث خطأ غير متوقع: {exc}", C.RED))
'''

# =====================================================================
# هدية اتصالات: منطق تسجيل الدخول مكتوب مرة واحدة هنا، ومنه بيطلع
# سكريبتين بنفس الكود — واحد لهدايا الستريمنج وواحد لهدايا السوشيال.
# =====================================================================

ETISALAT_GIFT_TEMPLATE = r'''# -*- coding: utf-8 -*-
"""هدية اتصالات: تفعيل __PRODUCT_NAME__.

البيانات بتتقرا من متغيرات البيئة الأول (ETISALAT_NUMBER، ETISALAT_EMAIL،
ETISALAT_PASSWORD)، ولو مش موجودة بيسأل هنا في الشات زي أي سكريبت تاني.
الباسورد مش بيظهر في أي مخرجات.
"""

import base64
import os

import requests


def _env(name):
    return (os.environ.get(name) or "").strip()


def _header(headers, name):
    """قراءة هيدر مهما كانت حالة حروفه."""
    try:
        return headers[name]
    except (KeyError, TypeError):
        for key, value in headers.items():
            if key.lower() == name.lower():
                return value
    raise KeyError(name)


def main():
    number = _env("ETISALAT_NUMBER")
    if not number:
        number = input("رقمك: ").strip()
    password = os.environ.get("ETISALAT_PASSWORD") or ""
    if not password:
        password = input("كلمة السر: ")
    email = _env("ETISALAT_EMAIL")
    if not email:
        email = input("الإيميل: ").strip()

    num = number[1:] if "011" in number else number
    auth = base64.b64encode((email + ":" + password).encode("ascii")).decode("ascii")
    xauth = "Basic " + auth
    urllog = "https://mab.etisalat.com.eg:11003/Saytar/rest/authentication/loginWithPlan"
    headerslog = {"applicationVersion":"2","applicationName":"MAB","Accept":"text/xml","Authorization":xauth,"APP-BuildNumber":"964","APP-Version":"27.0.0","OS-Type":"Android","OS-Version":"12","APP-STORE":"GOOGLE","Is-Corporate":"false","Content-Type":"text/xml; charset=UTF-8","Host":"mab.etisalat.com.eg:11003","Connection":"Keep-Alive","User-Agent":"okhttp/5.0.0-alpha.11"}
    datalog = "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><loginRequest><deviceId></deviceId><firstLoginAttempt>true</firstLoginAttempt><modelType></modelType><osVersion></osVersion><platform>Android</platform><udid></udid></loginRequest>"
    log = requests.post(urllog, headers=headerslog, data=datalog)
    if "true" in log.text:
        ck = _header(log.headers, "Set-Cookie").split(";")[0]
        br = _header(log.headers, "auth")
        urlsub = "https://mab.etisalat.com.eg:11003/Saytar/rest/servicemanagement/submitOrderV2"
        datasub = "<?xml version='1.0' encoding='UTF-8' standalone='yes'?><submitOrderRequest><mabOperation></mabOperation><msisdn>%s</msisdn><operation>REDEEM</operation><productName>__PRODUCT_NAME__</productName></submitOrderRequest>" % (num)
        headerssub = {'applicationVersion':'2','applicationName':'MAB','Accept':'text/xml','Cookie':ck,'Language':'ar','APP-BuildNumber':'10501','APP-Version':'30.2.0','OS-Type':'Android','OS-Version':'7.1.2','APP-STORE':'GOOGLE','auth':"Bearer " + br,'Is-Corporate':'false','Content-Type':'text/xml; charset=UTF-8','Host':'mab.etisalat.com.eg:11003','Connection':'Keep-Alive','User-Agent':'okhttp/5.0.0-alpha.11'}
        subs = requests.post(urlsub, headers=headerssub, data=datasub).text
        if "true" in subs:
            print("✅ تم تفعيل هديتك من اتصالات")
        else:
            print("⚠️ البيانات غير صحيحة أو العرض متفعل بالفعل")
    else:
        print("❌ الرقم أو كلمة السر غير صحيحة")


if __name__ == "__main__":
    main()
'''

ETISALAT_GIFT_PRODUCTS = [
    ("etisalat_gift_stream", "DOWNLOAD_GIFT_2_STREAMING_UNITS"),
    ("etisalat_gift_social", "DOWNLOAD_GIFT_1_SOCIAL_UNITS"),
]


def etisalat_gift_script(product_name):
    """السكريبت كامل زي ما هو، بس باسم المنتج اللي بيتفعّل."""
    return ETISALAT_GIFT_TEMPLATE.replace("__PRODUCT_NAME__", product_name)


DEFAULT_SCRIPTS = [("kero", EMBEDDED), ("Tofas", EMBEDDED_TOFAS),
                   ("etisalat", EMBEDDED_ETISALAT),
                   ("my_etisalat", EMBEDDED_MY_ETISALAT),
                   ("del_accounts", EMBEDDED_DEL_ACCOUNTS),
                   ("Twist_Music_Kemo_v4", EMBEDDED_TWIST)] + [
    (name, etisalat_gift_script(product)) for name, product in ETISALAT_GIFT_PRODUCTS]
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
        text = strip_ansi(text or "").strip("\n")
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

LIVE_INTERVAL = 2.0    # أقل مدة بين تحديثين لرسالة التقدم (ثانية)
LIVE_LINES = 3         # آخر كام سطر جزئي يظهر في رسالة التقدم
LIVE_CHARS = 2800      # أقصى عدد حروف في رسالة التقدم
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
          "scripts": ["etisalat", "my_etisalat", "del_accounts", "Twist_Music_Kemo_v4",
                      "etisalat_gift_stream", "etisalat_gift_social"]},
         {"key": "vodafone", "label": "فودافون", "scripts": []},
         {"key": "orange", "label": "اورنج", "scripts": []},
         {"key": "we", "label": "we", "scripts": []},
     ]},
]

BACK_BUTTON = {"text": "\u2b05 رجوع", "callback_data": "back:home"}
ALL_BUTTON = {"text": "\U0001F4DA كل السكريبتات", "callback_data": "all:0"}
NO_SCRIPTS_BUTTON = {"text": "مفيش سكريبتات هنا لسه", "callback_data": "noop"}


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
    """قائمة الأقسام: الأقسام، كل السكريبتات، تواصل، إضافة، ورجوع للترحيب.

    زرار «المستخدمين» بيظهر للأدمن بس.
    """
    rows = [[{"text": section["label"], "callback_data": "sec:" + section["key"]}]
            for section in MENU]
    rows.append([ALL_BUTTON])
    rows.append([CONTACT_BUTTON])
    rows.append([ADD_BUTTON])
    if admin:
        rows.append([USERS_BUTTON])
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
    if not rows:
        rows.append([NO_SCRIPTS_BUTTON])
    rows.append([BACK_BUTTON])
    return {"inline_keyboard": rows}


def scripts_keyboard(page=0, with_back=True):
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
    if with_back:
        rows.append([BACK_BUTTON])
    else:
        rows.append([CONTACT_BUTTON])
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


# ================== قوائم السكريبتات كأزرار ==================

HEAD_LINE_MAX = 60        # أقصى طول للسطر اللي بيظهر فوق الأزرار
OPTION_ROW_MAX = 26       # مجموع طول الأزرار في الصف الواحد
CHOOSE_LINE = "اختار من الأزرار 👇"
OPTION_MAX = 12           # أقصى عدد اختيارات في القائمة الواحدة
OPTION_LINE_MAX = 60      # أقصى طول لسطر الاختيار
OPTION_LABEL_MAX = 40     # أقصى طول لنص الزرار
BOX_CHARS = " \t│┃║|╭╮╰╯┌┐└┘├┤┬┴┼╔╗╚╝╠╣╦╩╬─═-_="
BOX_ONLY_RE = re.compile(r"^[\s│┃║|╭╮╰╯┌┐└┘├┤┬┴┼╔╗╚╝╠╣╦╩╬─═\-_=]+$")
OPTION_NUMBER_RE = re.compile(r"^\[?\s*(\d{1,2})\s*[\)\].:\-]\s*(.+)$")
CHOICE_WORDS_RE = re.compile(r"(select|choose|choice|option|اختر|اختيار|اختار)", re.I)
CONTINUE_RE = re.compile(r"(اضغط|دوس|press)\s*(على)?\s*(enter|إدخال|انتر)", re.I)


def _option_line(raw):
    """بنشيل الألوان وإطار الصندوق من السطر قبل ما نقراه."""
    line = strip_ansi(raw or "")
    return line.strip(BOX_CHARS).strip()


def _is_border(raw):
    """سطر رسم صندوق بس، مفيش كلام فيه."""
    line = strip_ansi(raw or "").strip()
    return bool(line) and bool(BOX_ONLY_RE.match(line))


def _block_options(block, allow_plain):
    """اختيارات البلوك: [(نص الزرار, الرد)] أو [] لو مش قائمة."""
    lines = []
    for raw in (block or "").splitlines():
        if _is_border(raw):
            continue
        line = _option_line(raw)
        if line:
            lines.append(line)
    # سطر عنوان في أول القائمة (بينتهي بـ :) مش اختيار
    if len(lines) > 2 and lines[0].endswith((":", "?", "؟")):
        lines = lines[1:]
    if len(lines) < 2 or len(lines) > OPTION_MAX:
        return []
    if any(len(line) > OPTION_LINE_MAX or "://" in line for line in lines):
        return []
    numbered = 0
    pairs = []
    for line in lines:
        match = OPTION_NUMBER_RE.match(line)
        if match:
            numbered += 1
            pairs.append((match.group(2).strip(), match.group(1)))
        else:
            pairs.append((line, None))
    if numbered and numbered != len(pairs):
        # أول سطر عنوان للقائمة (زي اسم البانل) مش اختيار
        if numbered == len(pairs) - 1 and not OPTION_NUMBER_RE.match(lines[0]):
            pairs = pairs[1:]
            numbered = len(pairs)
        else:
            return []      # قائمة مختلطة: مش واضحة
    if not numbered:
        if not allow_plain:
            return []
        if any(line.endswith((":", "?", "؟")) for line in lines):
            return []
        if any("|" in line for line in lines):
            return []          # سطور تقارير/تقدّم، مش اختيارات
        pairs = [(line, str(index)) for index, line in enumerate(lines, 1)]
    return [(label, answer) for label, answer in pairs if label and answer]


def menu_options(prompt):
    """قائمة الاختيارات اللي قبل سؤال السكريبت، بالترتيب.

    المرقّمة بترجع رقمها، واللي من غير أرقام (زي قائمة اتشال منها الترقيم)
    بترجع ترتيبها، وده بس لو سؤال السكريبت نفسه بيسأل على اختيار.
    """
    text = strip_ansi(prompt or "")
    blocks = [block for block in re.split(r"\n\s*\n", text) if block.strip()]
    if not blocks:
        return []
    if len(blocks) > 1:
        allow_plain = bool(CHOICE_WORDS_RE.search(blocks[-1]))
        candidates = blocks[:-1]
    else:
        allow_plain = False
        candidates = blocks
    for block in reversed(candidates):
        options = _block_options(block, allow_plain)
        if options:
            return options
    return []


def option_rows(buttons, sizes):
    """الأزرار في صفوف مرتبة: اتنين في الصف لو الكلام قصير."""
    rows, row, width = [], [], 0
    for button, size in zip(buttons, sizes):
        if row and width + size > OPTION_ROW_MAX:
            rows.append(row)
            row, width = [], 0
        row.append(button)
        width += size
        if width >= OPTION_ROW_MAX:
            rows.append(row)
            row, width = [], 0
    if row:
        rows.append(row)
    return rows


def option_keyboard(prompt):
    """زرار لكل اختيار، بنفس الترتيب والنص، وتحتها زرار الرجوع."""
    options = menu_options(prompt)
    if not options:
        return None
    buttons, sizes = [], []
    for label, answer in options:
        shown = label if len(label) <= OPTION_LABEL_MAX else label[:OPTION_LABEL_MAX - 1] + "…"
        buttons.append({"text": shown, "callback_data": "ans:" + answer})
        sizes.append(len(shown))
    rows = option_rows(buttons, sizes)
    rows.append([BACK_BUTTON])
    return {"inline_keyboard": rows}


def answer_keyboard(prompt):
    """كيبورد السؤال: أزرار الاختيارات، أو أرقام القائمة، أو زرار متابعة."""
    keyboard = option_keyboard(prompt)
    if keyboard:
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


def script_emoji(name):
    """ايموجي ثابت لكل سكريبت، ومش بيتكرر لو الإسمين طلعوا نفس الإيموجي."""
    fixed = {"kero": "\U0001F4D5", "Tofas": "\U0001F680", "gemini": "\U0001F9E0",
             "Twist_Music_Kemo_v4": "\U0001F3B5",
             "etisalat_gift_stream": "\U0001F3AC",
             "etisalat_gift_social": "\U0001F4AC"}
    if name in fixed:
        return fixed[name]
    return SCRIPT_EMOJIS[sum(ord(ch) for ch in name) % len(SCRIPT_EMOJIS)]


def set_commands(telegram):
    """قائمة الأوامر اللي بتظهر لما يكتب / + وصف البوت."""
    try:
        telegram.call("setMyCommands",
                      commands=[{"command": name, "description": text}
                                for name, text in BOT_COMMANDS])
    except Exception as exc:
        log("setMyCommands: %s" % exc)
    try:
        telegram.call("setMyShortDescription", short_description=BOT_ABOUT)
    except Exception as exc:
        log("setMyShortDescription: %s" % exc)
    try:
        telegram.call("setMyDescription", description=BOT_DESCRIPTION)
    except Exception as exc:
        log("setMyDescription: %s" % exc)


def is_admin(user, owner):
    """الأدمن بس هو اللي يضيف أو يمسح أو يظبط."""
    try:
        return bool(owner) and int(user.get("id") or 0) == int(owner)
    except (TypeError, ValueError):
        return False


def notify_owner(telegram, owner, user, note=""):
    """باتش الخصوصية: بنسجّل المستخدم بس، مفيش أي رسالة بتتبعت للمالك."""
    remember_user(user)


def forward_to_owner(telegram, owner, chat_id, user, msg):
    """باتش الخصوصية: مفيش تحويل رسايل للمالك خلاص."""
    remember_user(user)


START_PHOTO_B64 = (
    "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"
    "Cs7DbMrFTIxjIxQzTCjL8/CWwlAAAAAAAAAAAFItPl9D5UQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAFCAAH19auP6+1vzatAAAASj5+ciTEyyMb6+ZAkAAAAOZirAIAAAAMoxAAH2fD6+zEAAADkux41dcIAAAAAAM"
    "uIAAAAMuIAAAH2fAAAADLiH32/Y6aoMgAAAAAAAAAAAAAAAAAAAACql+vq35+q1oAAAAAAAAABKMcyyTE+pnMVEURclcj577DZrj"
    "lyXiqiKI7ji1wXZ9abPK1NXVix92nac3r7MXcdX2lauy7Bm6123I6ytj1HncIi3LL2PXd1prz6+4xKiL2VdYqIzY6nY/OY6lyfo7"
    "3V9o1uzG7DgSx9/JHZjrHI+jvtX2jXbMLveplwOw4BOy4Gx1m6D64JFZReyrrFRFGza1sXQak5fY5zWFZvZcPkyuAz5jhM2Iioii"
    "KIoiiKIoiiKIoiiKIoiiKIoiiKL9100FoAAAAAAAAAAAAD5+iYmX4xPlUk2PXbXb87rO1s6TtsmI7XR++5Rxug27CcXoduwnG6Db"
    "sJHByHRZPhm7F02wfOp1fx230dd2H39Jr/cZC/PQ7D8nC2Dq+iHc673sdV3XTdkcrlcLudTQ1yY1cOx67Xf9VyvpO34+fsNTRO75"
    "yXWO+y9Odzq+w5z51nterjZtY7btK1Vs6Nd77L0R3ur7DnrjdBt2E+eg53XR3+ubz1tZNZ2L7Ov6fa/g4fJzcZNbrnZ1xsPc9Od/"
    "1Pb8zUY1s1fu+Xml6bibF8mLqO9+Tr+m5XGlioiiKIoiiKIoiiKIoiiKIoiiKIoiiKMiuuooiiKIoiiKIoiiKIoiiKIoiiKIqMcy"
    "/GZ8iQB2XWh9/A7zp8ZAUAAAAAAADseuDt+Tr5AXY8fQLAl27BrCzbNe4iNr6PgAF7XBwSOVxS58AAAAAOVxRzu91QmTGKAAAyYx"
    "t2DWFmzayQCgAOy60AAAAAAAAAAAAAAAAAAAZR00AAAAAAAAAAAAAAAAB8fOX4xPlUzFEURRFEURRFEURRFEURRFEURRFEURRFEU"
    "RRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRkV03FEURRFEURRFEURRFEURRFEURRFEUR"
    "RjmTHjISAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAZR02AAAAAAAAAAAAAAAAAA+foYlYxFRFE"
    "URRFEURRFEURRMuPNZsX3l+vf4cDOMDOMDOMDOMDOMDOMDOMDOMDOMDOMDOMDOMDOMDOME5ENW43M4nh90VmxRFEURRFEURRFEUR"
    "RFEURRFEURRFEURRFEURRFEURRFEURRFEUZFddxRFEURRFEURRFEURRFEURRFEURRFEURR8/GXHnMGYAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABlHTQAAAAAAAAAAAAAAAAAAD5+kYlYzFEURRFEURRFEURRFEURRFEURRFEURRFEU"
    "RRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFEURRFGUdNAAAAAAAAAAAAAAAAAAAAfHzkx5yEgAAAA"
    "AAAAAAAAAAAAAAB3PUV8iAAADmWuEIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAyjewAAAAAAAAAAAAAAAAAAAGPJ8SQZyAAAAAAAZ"
    "e+s1xs+skWy/LkfJh7XBytTpxmgCkZcQzztbOkWSsmXmWY+u7jpwJQAHa9V3GpwfjnDquTxuRLh+ez60ggAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAADIrpuKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIonz9/MnwrGYoiiKIoiiKIo5PLxZN5y/PD+TtsnRQ7+68O6w9ZFxqx"
    "YomXGru+q+uTZyOw6Xi2dlzeh+zsvvg8Q7Lp8nxmxUsUXlcfu9ToNk4WKztPnXxsHz0Q7rpbilis2KIoiiKIoiiKIoiiKIoiiKIo"
    "iiKIoiiKIoiiKIoiiKIoiiKIoyDpsAAAAAAAAAAAAAAAAAAABKMYxgAAAAAAByeMOdwRAUAAAAAAAAAAAB9fI+/gAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAMit7iiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIsTGrGIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKI"
    "oiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKMg6bAAAAAAAAAAAAAAAAAAAAAxjGAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAMg3sAAAAAAAAAAAAAAAAAAABLE+RjIAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAGQdNgAAAAAAAAAAAAAAAAAAAPn6+MyKzmKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKI"
    "oiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoiiKIoij7V03FEURRFEURRFEURRFEURRFEURRFEURRFEUT4+vn"
    "OQmQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAP//EADQQAAEDAgQDBgUEAwEBAAAAAAMBAgQABQYR"
    "ExQQEiAVMDFAYHAWISU0UCQzNYAjQZAiMv/aAAgBAQABBQL+h7fH2fb4f0+Tx9n2+0DfD2fb4ez6eH/R/wD17Pp4ez7fD2fb7QN8"
    "fZ9PH2gTw9n2+0CePtAnh7Pt9SQLaW4r8MzKmwiQD+zFltzZ8h9qgvGtsd2yO0wRjvduZBPhj9+sSp9S8zDsMqTUO0RIdXqHtLh5"
    "5vp6y3FsCQ+7QWDW5u7ZHdoJB3u4snHwyv6ysTJ+s4At0uUwoSAJHinlOkQpETyUGySJlQ7XFhcFVES/TocgHlBCecr8PTmCyXMW"
    "H5pRHASMXqT1FhpfqVYnT/NQGtfJa1GNxINiwLQNg7VcBsLb/IWazjaGnORjZmIgCqVcJMxfK4YazWogxfF1Yna3PqRfT1rgMuEk"
    "FjghrEcRo+GHF+qVihOMbEZgiuFyNcH2+8mgMn3w00XVBi72WDDkQdX63BDC64zmvi1iAEtCd5b7e+4FBhuMOsQQBRk7iLKLDO/E"
    "5VEpXqYWJitFMmFmnqLbZUxAYZWjiUEji1emDYmSI4rPCE0wlCf0raz7e51exatprD6/VqxOn+Hi60zmteIg+js+WonMcxeEcqx5"
    "KLmlwDr2/jDssqXVzsjIcHhars6A8ZGlG9jSMu1rWAXoy6GAKRipktWeRt7pV6DrWnos8ZJNzNY4Bau1vHbzdeGT/KsRA07jTWue"
    "+32AQWtYxrZVsiy2zYRIJ+GHTc8Or8LTufpaOTWjSGakarEv1msTJ+j4AHrSaxA/ktPGOPSi3Z/JaeNqLrWqjs05FRjbaUN7SjMJ"
    "pwEGoi8LXdXwCDI0ozBZIDPhPgyuNuAg7XOgQkicMPD5LU8bCIdyOkeCxS68QjNQS/JeOGBf+6v7+e79djLp3asTDziVh2CnLSnE"
    "0lXOGkyFww8XkuFYlZ8vRVhgMlHkYcjkqZEdCk8YUEs554kiKvRa80tXCyrleKxGzmtnDD8VTT6xKirb+FuBubhV9RVs/GwZ9kVP"
    "/kuGHZOrBrEEbRuPHD89w5FXaBv4jmq11RALJl+FXpVSz0iZrEDt4ch3JG4WXPsej/c8cM/a1iGG9kvrswHmudYkX6ZUQO3hzD7a"
    "G97iPs0pZdtq4i0blVlz7XrEn2noqxB0rVUs+5mccMhyjKiKhrNBPT8MBWvhegYbjsciIiXCQka31AJo3CjCYcL8MMVWYYGix4wo"
    "oaINhhlwyBypheoFrBb0p7GkYbDQHu+F6HhkLVGNgRlI0IXuUhOGGc91UuGGaF2GG5/C9fC9QbCKJI4TbRGnL8L/ADt9oDb1og2m"
    "ETDDFdCsIYhq8UPhoL3iwyNrmMaNkk6RovivHD8tI82nNa9sjDsUqvwwavhqZXw1MpMMyabhhaFhyIyggFHZWIpiGkU1Uc04WyY7"
    "8Mm5rRAJbwVOse8mJhqoNrBBWsRnRS+ioTeWBIz2vRbL2yGCNLBLZ0SJYIrLrdHXAnC03ccgPF72jbKxE1sqPKDKHxuF9HGJHkil"
    "i4mOKOy73jeJxw/DWPEoZhlXolzgQmQL6KU7jcbsKC2LKFMDwmTRQgWy5Mng4FKMLLvdt8vTbsQZNEYZ2dZ5saNU/EKvbws12G8H"
    "XOuwIbSlec3oq2k1bZV1tb4ZuiwgO+4VfJhoYO27gtPuc0lKquXoFPlBRL3cEp15nuopimWmPcNzLvPZS3u4LRZsk6UwjxObeJ7K"
    "7buFPuk59Oe57uDWq51rsK81XCY2DEaYrCtvVwanblxrty40+6ziUqq5aDOlR67buFEuUwvAZSBc29XBtOvM91EI8rkcrVZdpw0W"
    "9XByFMU7uthHjcO8zx0mIpqV8SzK+JJlLiGctOvlwdRJ0ovUCbLFVtbdSuqfKSHC7cuNLe7gtEnSi/h1X8Nh6ejeHihrNBMq4bh0"
    "mHISUKzQBU1qNaqo1t4npOl9/DiumSm4fgoO5QFt8qoFtNcHysOmCGPHJKOuGSadutG6kRYEaGlSpYoYZ88k+R+FgiGecOxQB0KO"
    "ECU97Rsu1y356GxxSAw/EYK72vs8iL+DVcvxHhUHELhoC4RJHQQwxJIv0MNTrtIneRs0lka5ViGSw0ysOEYtvc5GNsRhdq0ecwGJ"
    "nvaNs3EIRVIkllF/DDeoytcjmue1iSb7DjpOuZ568IZkjzWPaRmJJLFFSL+BVfxjTFHW9lUso7vKpJO0fARiAIe4y5LEVUVbtOUd"
    "FOU34rdyeVznOXpHIMJFXNePN53P8bGjulSWYfgtFc7esCVCw+BoLxaGw2ek8/M51n+OtUhkW5IuaYglsJMjyBygYhksZB9K81Z+"
    "Tzrm/JNknYyhmKGnOc93pjmrmrPu865q5qz9lM6zWuauauauas1rP2/yrKsqy9mMqy7vKsqy/GgA+Q84dF/41GOcn5LKsvJZVl3i"
    "xTtQoXgf3TxPHSCe5nS1jnuVFauk/T7i2uahJLIrE75RPazuVE9rO4cxzF7hgnk4RYySIcg8ZjvyGXmMu63J31Icdxe6u3zBB/iu"
    "jkdyWv8AkZ33wvnYOIIuvDO0IOgKI49yAOPK7r/cuJtHcJfzsvcy/nZeqJCJLXUhW+pMl8ovcWX95fFiIpJYgiNwiMFzlZyE/FZe"
    "cy6xjcV7IAIy3lP1Q4xjISOUXS+RFVsoginUwNhVy+cC3fx3BWq2mcupcnPUdt/kLj/IRvnY2DcR7bUxiSrbohAh1c+HIYnDJVoP"
    "795+8RFVXjePoZL5IXBgnkrLKohQiK08ZIwAqc0gCxzn+diY3nfLiuiEpGqvBkvlhSZe4EESnMcKxzH+diErWlSTE3mSENLiuiEp"
    "UVqwDjfHlRXxSdGydseiy/ck/dDa3Kx1qY8fDeF2kmWSVRAkFUWMsoxRqIv4XLz+XVZuXcEgTNa9J/lDMPHZHuMojz22M5Kjxx9l"
    "1bo4yDqNHGtsqd/FWv7ShpzEvOe5juEwsmZrst/390TK4Qkzs8SRtpEuIkhpf0VqCckd47pL5nRRSgyRsFItJEVyt0pN6+5iZQ7c"
    "A3acbg8RBpVpVjiqBUlypmwdc2sLHRM1uYBR3DeoyXlE3Lvnh+rkupCq2/8AmDxG5WFvKJuXfPD9OjjZZ6uS6kIJVCa7CTnqGTfx"
    "yDcIlsjMkmdlzXAA44YC6lt4EE8Lqs33hs2SiNZdQwRuhDVc1LGGK020KGmSUakq5NzhQ3qOZdW5T/RSKrV7Rl5NnRpIOa1Mol05"
    "WxZ6In0mu0YtZWmkuMUCfSVrtKK2vpNT5bZFW+QII+CTYssWygOrZQUpp4MKt3ClsS4xYyL2Utdpgjo6XAlL9JSluIAIaQWQ6rSN"
    "XSjP55VzkCkFizI6xIbYbEXxGnMW8r+oq2oq3CYTkuj5Fvl0dsMcRpLYByzIUtM7UOpclZR4U0TI/wBJSpstJK1BmbR6itp12EKt"
    "nb0pC26KsiQ6SaFNEyP9JSluMU1fSUqbLSSrGKR8gsUTeW01vYsVu7hS0SfEiIjrW1zpsKZRpcYUaoTUdNurlW4VZ2qsshbad6TY"
    "UWu0Y0ln0mnXCJIpsuDDRz7WR3aQDOQlsA6QZZB/Q+XW/a7Kmcup9P3hOXU8lE2vN/uFEGdsqaNoeAYMXSlzh6NeFaka5B7GrnjW"
    "0YR7mSgIMKpcp0s3B2z0Je31ajaOubT1u6jaOvpiLN54ltaQjik7hj1GRyRbm3sfKjSQRI/cRdryeiVT2hVP+Qa+YGxSkbBCjdkC"
    "tkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkCtkClhAyMFQE9fCJp"
    "FbJE5uuKtcVa4q1xVrirXFWuKtcVa4q1xVrirXFWuKtcVa4q1xVrirXFWuKtcVa4q1xVrirXFWuKtcVa4q1xVrirXFSnEiSTa5fU"
    "6/1BX+oK+0C/igCV0RUyXuBR3FowNEfsKBjVgdy8LmD4vG4Tow9ZncXBjWHCUqUZHtLQWMcqorV9UL5Eb9MgZB5NGjQ0avjllSoq"
    "UQLhNEJ5nniEAkb7Hp8aINwn0ITjF2QncQxyGU0KQjbf49xcf/tkUbRljC29NKXkCxZsjLL1QvkY4tY8qTmsZEkRBQDa0qKY8qZG"
    "IRx4ziRxxiCisEQMKJ9p0iVGmmxiPPoFqEMwpIYKgkNhGIcsNTzJBCuqGMkerd+70tTmdJE0B6lRiGEIJFAaM9I0WKQQ4UUgjx4p"
    "hyyqjjep18jCKgpR4RWPbHOqvIWkKRqNI9tI9zXczlc5730jnNTqGcoq38mlnSFrVJzKYjkHIKJN9Jp5XlprnMXpY7kJIjbpzLe/"
    "OTKV53Pc+mvcylI9yuI99KUjk9UL5IcgokdMkOTx84jlbSuc7/sevtAvtAv9319bf//EACURAAMAAgAGAgMBAQAAAAAAAAABEQIQ"
    "EiAwMVBgIUBBcIBhcf/aAAgBAwEBPwH9Dv1B/wBwP1B/tGEEutPoPyFKIYlSDU6C+SFL0kNDXk8TIxH355yJj+edD3NUohrXCPGa"
    "SQ/DTlxMjEy09YmWlrEy0mNaxMjEyMTLS7mXIhmI3DvrDsZd/C4mWlqI7DZiyEKRHY7kQ3NLvqIhSHY7nY76b3SHCRabMSa4Udhu"
    "+FxGqcJwiUG+S7pLr50kdhspdXpUrLtKiQ3Cjx8PxHEcReispriFkcQ3fqJw4tvLxGSGlPFzpz0eEIQhCE9ahOeE9FnVnT/H0Vyr"
    "pX0S/wAZP/C5lzLmXMuZcy5lzLmXMuZcy5lzLmXMxs+fKP8AUL9QfSTvQur5x9H86hCcnyRnyTl/4Qn86v1B+b//xAAoEQACAgAE"
    "BwACAwEAAAAAAAAAAQIRAxAhMRIgMEBBUGATMiJwgHH/2gAIAQIBAT8B/oePyEfkF/kBfIL5CPyC+RXr3oKVilZKTTFt1XJLsF69"
    "qxRSFGie5HYlKjj0si76DdDk2KDYlXSbpEZEZW+RP182yGxPchsNWabCVcik7y2E7JqxOha8020QdrNSTySSKSJOkRlby/JRGall"
    "OTuiLtX6VuhST5cQwzE3IbD0RHfLEMPbJ75Yi8mG8px8kZVliGHsYmxhmIYeU9iG/I9iO5N6EY2fqxGL+xh/r6XE2MPKexqjjZbZ"
    "BUjEXkTaG2ymjjZrIto42KN5T2y42cTKYpNGsi2jVmsRtsgqyasaaONnGzjZbZCPlmIhSaG7FOSNZMiqVelmtCMqPyI/IiTsjHTU"
    "rOkVlSHJRNGfxQ2kOdDbkRjRwopZUsqKKK5eFHCjhWblQ5WRjZSIzW3Zt9o4Jn4z8YoJdGULEqHh2yULHCxRS7SUeIWGbZKFPJPr"
    "t9syDdik79VZfTsv4aziLLLLOIv5qiueivW13FdWuWubzn5yrJ5eOg+V5ofL4K7euwrPTLcooo89Bb5LJnjKs3lWW5QxrKuTxlRX"
    "pmuyvK+yv1bXyL+cW+pUCoFQKgVAqBUCoFQKgVAqBUCoFQKgSq9PaP8AqF9rXLXtn0UrGqzS15UsqPHJ4K9s+j4P+lotF8mhaLRf"
    "nkSNty0Wh/4kfyD+Qfu//8QARhAAAgADBAQJCgQEBgIDAAAAAQIAAxEQEiExBBNBUSAiMjNSYXGRoRQjMDRCYGJygbFAosHRJIKj"
    "4VBTcHOQkkPwY6Cw/9oACAEBAAY/Av8A9zRxKZBczvRzkjvP7RqppUmleL/oyxmc3LzG+LnkyDrAoY8hvbeV1Zxc8nRuthUwrSub"
    "mZDdE8fCLE/2x9z+KDTPMp8WfdAKpffpNjDUHEmcYe/rCZzczM7ov+UoeoGpjy67t5PVlF/yhF6mNDCrK5uXt3xNHwfrZJPwfrbf"
    "lSGZd+UXJqFG3GLsmWXpuga+UUr+CDt5qVvO2PNpV+m2dlTgIEpH1k1TgVy/CiXLUs7ZCL9Eb4QcYpti/RE6mOMGXNW6w96X/wBs"
    "/cWaOeo2S0bkswBgKooBkISYeWrUBiTc9oXj2xOWZlcJ7PwKaTPW87YqDssLMQANpgro41zb/Zjzsw06Iy/DT2PLAFLAMLt6v1pZ"
    "o7e3iPp7ymW025QVyzjm9Yd7msSZ0tAo5BoLP5DZox+b9LQk2UJ1ParQwC9FVclEau6JkvcdkapUEqWc8ak8NZF8Je2x51nmnuEJ"
    "NkSlS4aGnoJbIardFLNY0wzNH2fD6VkR1W6KmsVnO009wiTMkoEXkmnoRNlGjDxiiaOqvvrWNaWOsrevdcUmSFdulWka2acdg3WX"
    "pUqq9I4CK6RP+iCHlNmhp6FJzzzdcVooimpDdbYw8o5oae60l9l6h+tk3enGsX5TZo56zwK+TMQd2McdGTtFOAswaO7I2IIFYo6l"
    "T1i2XNHsNWKjIxPl71w4AN3VJ0mgTZTM5U8ettx+NIOY3QHRgytkRBRxeU5gxfTGQ2R3dXobySnZRtAjGyUdjcQ/WybvTj8GWrLe"
    "QcYiOauH4DCIkwteFcdnoJ2jn5xYJgymr42BVFWOAEB9KAmTOjsEUVQBuAjjSwrdJcDGrfEey2+15X+W3gbC3+Yob3XlzOmoMTE6"
    "SkWSfr9rJJ+P9LZcvpsBYw6bAcCVL6KgRpB+GnAkN8NO7CyYnRYiyXOArcNaQrqaqwqIeU2TikNLbNTQ23W40k5jdAdGvK2RhpUw"
    "VVs4MpsRmp3jgSJbKDxakGJs1tGTiqTgKWhumxP6fpHHRW7RExlAALGgFkqb01BhkOTCkU4E+buAWxx0AB6CVueq2SZnRen/AL3W"
    "HTHGOSfvZqzNQP0b2NjLTjrivbaU6a2SJnaPcuZMmpeloKUO+KyHaUd2YgyXZWI6PAZJVKqK4xSdKZPtwdHr0LZHaftYD0XBt1xH"
    "ElY/WxCMhMx7rZMvZeqeyybTq+/ASu80s0n/AHG+9plHOUfCzWAcWaK/XgeSseJM5PUbKDnUxT9oKsKEbLJcke0bJ9Or72UGcSpX"
    "RWhiY25SbZFev72TPmPAnfNZ5SBVJmZ3H0EoqMEN5jusXrmD9bJUrorSJs7oLhBdjVjiTCs5q6cUmyegyvVsk06/tZK+f3Llna/G"
    "Nk2d0m4E6d0mu90UIqIxkhDvTCPN6Q69orHrf9P+8AzZjzerIRQYCJsw9Gg7bJDnIOK2NKmCqtnHm9JZR1rWPOaSzDqWkCVJW6os"
    "MuYoZWzEVlTnTqIrGOl/0/7wSlWc5sbCjCqnAiKyprS+rOPW/wCn/ePOT3fsFIWWguquAENMfkqKmGc5sa2zt12zVzhUbDtEcXSi"
    "B1pWPW/6f949b/p/3hZzTTMZcsKC28wKTOkset4fJ/eC4JeYfaNjS3FVYUIjzeklRuK1gTXczWXLCgtJlTmlA7KVis3SGcbgtICI"
    "KKuAETJzewK8EynNFnYfWwqwDKdhisstJPViI4mkIe0UjnJPef2jnJPef2jGdK8Y4+lD6LFXaZM+tIuSkCL1WLo6GolcrtsBGRh5"
    "L8lxSPNz0I+LCHSY6teNcLHn+UXL1MLtYx0r8n94LLVnPtGyVJHsi8fcuQP/AI1+0TaZ3TwVkTJPFHtLF6TMDfpwb06YE+8AKLsl"
    "chvtWVOcLOXDH2uBedgqjaYQaOL8pTxz0uyL8lww+3AWXIpNavGOyBMlPeH24F6bMVB1xqZNRJ2npcAzXFGnfaxgjhiho3Vwb018"
    "di7TBSdSS9eLuPAuikyd0d3bAmSmqN260zJh7F3xmBOHKW0vMcIo2mNVKwkr+bhCVplf9z94vSnVx1H0HnZyr1Vxgy9EBUdM52ro"
    "09rrpgpO0egIDCZN6I/WGmTDVmxPuXo7fABYzotZByO7q4KzUqJa8o/pZKMiZcZm3Ax6x+URxtJmfQ0ipNTwaS9ImAbqx6x+URjp"
    "J+gAis2Yzn4jWy8jFTvBjDSW+uMesflEUmT3Ybq4WXpbsh3g0jDSW+uMesflEY6TM+hpFXYsd5tCqCSdggTtMHZL/expp5WSjeY1"
    "izGVztBjDSD9QDHrH5F/aPWPyCONpL/TCKk1NlJU91G6uEesflEcbSZn0NLL0t2Rt4NI9YP1AjHST9ABF6Y7O28mKqaHqjDSX+uM"
    "esH/AKiKzZjOfiPoLyOVO8GkYaQT8wrGUo/yxzcnuP7xyJPcf3j/AMY/ljn6diiOPpEw/wA3CCyZ0zqUGA+lTjLl9EqKmx5u32e2"
    "PWPyL+0esflEecnzGG697mnRJhpU1T9ramTdPw4Ry5w+o/aOVNP80VEgMfiNYooAA2CCSaARxOal4L19f4BJKYXtu6LpVielejV1"
    "vKcVNhuUVVzYwXlTBOpmKUMCVKFWMVGkKX3XcImyp7mU0rNaYx5mWAelts1k1qDYNpi++Cjkru/waVKmkhHNMI5ov8zR5qUifKLC"
    "7kKozJii4SU5PX12LLUVZjQQBOBmvtNaQryyTKffs9zRL0oFx0xnHm56HqOB4FZkxU+Y0jiEzm+GLrG5L6A/Aq0w0VhdrusSWhrq"
    "hieuxkHLVsYLMaAZmJ+zWVud9gdTxaCW8XnYKo2mCujDWtv2RrJzlm/wdXGamsBhkcYq7BR1xxW1zbk/eOObsvYgytlTWyVqmA6E"
    "MpyIiXowNXvXj1e5/EmMvYY9Znf9zHGnzD2sfwtwTpgTdewtvynKNvEXJs5mXdlFQaERc8panjZ52Yz03n/CrvlE2g2XzFWJPbwq"
    "S5zoPhakVPucklM2i6ys7dK9Fyt5GxUwDpQLzDsrQCBPkV1daEHZ/o5LmPguRO6KjERKRCG1OfbCzZZqpjUV48wjDq/0duLOmKu4"
    "NhZ5uY6fKaReYlidp/4mbqU3knZF2+j4Vqpr/hxIUkLn7poTLPnOTFyYt0+jF9GWuVRBYIxUZmnCoiljuEUIoRF+41zpUw9DMExl"
    "WWy0apikiYztXbl6cMyMFORp6IMyMFORp6GjAg9foeIjN2Ctjhaa0MM90aQ6TbzTFuXQPdOWt8m5yYrpF6/8Qp6PRj1ftGlfX7cG"
    "/dN3KsS/r9om/NEzt/XgMyAtMvU+kaSQ8u66XQgzrwEByLCAstbou19Io1ge8K4W6P2j7ei0ftH24eHFQZtHEGum74vuANmHoZnZ"
    "YoY3QTiYuyZmsWlt/SVbVb9lYPFZVPJvbvc4IgqxhTpM/j9EQh+CKy5bMI48tl+nBkU0fkcvri9Jl3F3RqtT53p2aKer9I0odX6W"
    "4ikLf5NcYTVlfJTybsSv/dkTYn9v7QEQVYx/EaQqHdGulzNYkESL9dt2KtJe3AQnzCF+SKAVMcdGXtHAfR9WDe9q3iIzdgsJnS9Y"
    "KRNQyOOx4p3QssEAnfDSzjSJXbAXKppAVjWorZgCaWNo+rBr7US01YW5uhZakAtvhpbZiJXbCl1vKDiIMzyfzdKUpFF4oY4dUBWN"
    "aitlCKGDocw3L2TCLrYjYd/B8pvAjdwX+WG7Yvz5gkr1wTo88TCLfJ8LkLrKcXdAvqVvZRqwwXbjDSzmpp7lvXlXcIJKXzXOsSj1"
    "RclvQVrlFy4J1dlIvnzP1wsnTnSp9mydMmpeVRZOnTEqfZs0X6faNKHVYo3mEGy7FZyX03QJaSxLlLsESu2H66faNIHb9oEylRtj"
    "yrRquGzEahz5yZs3RelmhpSMw/VdjWT5WofbjDIj31G2JmjtyZgi50WpCfLB0q7WY2CxNlTQL4xFLQXQreyseU6g3xGo23rsJo8h"
    "VooxrErS1FL2BgAZmJay1oaY9cK4zU1hG3rC9R/WzRpp5RFmlOOVT9OArDMGsId6wvUf1sE0p5xjgbNGmnlEQsweyYSeuUwWNo07"
    "FgKhoZGzEPrBVFEG7lsiQAtHI40aTLOQFbbsxSp67G+SH3h4vyzdnJ7MTNJncXCgXfBO+Jc0r5xjnADCqgVMTAgooagjRX+GnhEo"
    "jpUhusA+5dQaGKa490Kmlg3l2xUAv3xc0aUJQ3w8vSazEeK1PZjGo1R1FKRmfGBKkyyZftRXEdWMCQsrzFKGK49mMIkpaS0yieJj"
    "UvDDC0JpYow9qMNLp2sIx0vuIisgGbM3wp0pbswdsCXIlkpXjRex7MYu6NIw64vT5ZVt8bT3xTRdHAO8xWY5Nms9lBnDzBkWrCGU"
    "16g3R5NpI4o2w83R60AxONirvMS12BbJdIeYvssIvzgVf6xLlzSRLzXOL6VZhlnH8ShVhF4Bnpsxi/SgyAg6PpC1QxXE9WMKqLdl"
    "pkLDUVRs4vCZqzuyj1wf9hGOlV7CIvS1M1xlBmN3boOj6QtUMVqT3wZMyWdTsiuJ74VUW7LTIQFUVJhNF0jEBRjHLPjB8kl8c+0Y"
    "B0lLr74C6OhIJ40awVrnTGP4hSt3KGk6IvLzNkoHpQ1dgAsZtgWC8yob6xXR5JLb4C6VJ7orj2YwZU5CJY5Jg+TqXYxrGreOJGMN"
    "KnS/M7IDoC7DLOGmHb7nrdrr9ti3+TXGke1qbvXnDXOTXCv4NvKa5YUjCGeZNuKuceTaKKJtbfas2dpGYrTKPJ9GW7L2nfaomtq5"
    "wjnxTshtW2tnGArPdv7YvTJmtcbIvHADIWyaXr9ePH8NW5Swa+urhtVW5sr6Ma+urjVy2uy2NATB1fnZ2+C7mrH0KuuamsBr+qnR"
    "V9IAHZBkaKbzNm3oZnlFb3s0/wCYYIuZgAreO+scjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMc"
    "jxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcjxMcin1i6ff8PStIB1ijtMc6nfHOp3xzqd8c6nfHOp3x"
    "zqd8c6nfHOp3xzqd8c6nfHOp3xzqd8c6nfHOp3xzqd8c6nfHOp3xzqd8c6nfHOp3xzqd8c6nfHOp3xzqd8c6nfHOp3xzqd8c6nfH"
    "Op3xzqd8c4vfF6lBkP8Am0rLlK7E0N6KbvQqa0DNdhCahmrUH/QaeSoqNvokc0o+XAuuKGJgZmoq1AB9Ct1QoK7I1Ut6X4KzDVh1"
    "2ecLKm8CKEU9+g9Aab4pqEdIvsbmzimsYWYikITTjioi6gqYq1CN4jSeHdcUNgRczBSXOvTV2W8RfrBdjfpnjWJ3yehlH4IV9Im3"
    "L2QGcGdImFlGdbNWpNK1pB1j8anv0qRqpXFlLhhth5FaODeWFvrRa44xeQVQ5GsJqheVVpnEtEoZkoYiGRSNc+YrsieJwopyHXGl"
    "fLwkJyBgzUW+rbo5p+6AxlNTLKDNreAyG+Kul1SanGL2AlHaI1UmU6yhuGcNNm8RKZHbEz5OEFG2CimtLJLIK0XGDL0pQJYyJOUC"
    "Vo4vIcS1c4m3qB3FFFY1k0XQMo1ji6ozNYcjIn35BbLKCVW+uwiOLLevZBR3fDYTFA7AdscV2HYYqGIO+L1413xxmLdpggMQDnw+"
    "I5Ec54COc8IrfavbFDMYjtiiOQI5zwEcdy0VVivZwlbcaxr5BDXsxFZ1JaDPGKy2KqMBSOMxPbHFYjsMVLsT2xxnY9pihdiO337o"
    "kwgRjNP0/G4EiOMxPb/9yT//xAAuEAEAAQIDBQcFAQEBAAAAAAABEQAhMUFREGFxgdEgkaGxwfDxMEBgcOFQgJD/2gAIAQEAAT8h"
    "/MAgj9PnFp+oD3/1AEH6fMn9QG6/qDG/UGD+oMD9QFj/AMgDB+oMD/kBwv8AyAWD9QqQ/qB2j9QOP1CU/qArx+SJK4MqY8B02Fir"
    "eZpSOZu/2xkn8ekpjEmJOB4NO2OIsjnRIMVvBu7qJg0XkHOpXA2RmZieNPik8dkS6/cwCsF1qAE+Yu4dVWRffuWRUyi5fqd/36vH"
    "49JbGAEyMHxaRocZo5UyDBbwbO6jYtLwDlUqrPCIm4vhXG0/Bs4wj4tvLiAPCcabEuTFK1+LIcWmoNgW48z7I4M2XfgKBHmx/HLY"
    "iQDFavajFI1J6afavPSApgFhP8aKQkEDEUEUkkj+Skv48e2pPyKIddkcYH4mx1YSNy0FA8BgFHkAcxCMnh4VHssqZrHpQ+GMOYJH"
    "7Ekx8qOTx2XIbKQFcZd2HWr+2WweX2zIyC4FZ8jZJ5IGZY/nGzCqU2+ztxO78eYdl8mkOrP4TCpuOIRGp67IGal4mzwptPSDB4tZ"
    "muCyWN+9rHk5Gh4GnOEScAnTt3QsoROF6hHQS+VfxrAMO8R11vHf9AZSyDhsk+raWHonr9XPY4ZjdUVoN0r+NKnMlqxPXu+jhlwj"
    "gNGkSIY4jlFJmljL71BiMiF/iRSMVkBgNDZL1LEhQ+AnHeL0rH2L3x2MjsvuYBo5vSkgYkSSrGdPdfxa4cdxWeuzD2AeTfwnZAeo"
    "+GzhA/A7BJiJLfLTMOaP2Ac0YiHKt3jINuOcHHegNJCRqxkqvEXPE7EsydzPAxaiWAWYcwyv57b107x6lBuKcA0AkMYBKjit43V2"
    "VAKMOHYSMSFaDSQBHR2SWw/J/qNkdiQByx8J7IdpKiRD+xUqibNDwwqblzCSJt6/QnYwjyX02RSsF4LPpsde2BitNVd5X69cFXgp"
    "wZZKDrT26XDA7ZVbyHs1nZHhb0D0/Fhhkr5XUrNvx02RBqHx7OAI+La4fUWsCvaJs+nY+KdKBkOpb17ExspL7N2z4Zl2OARZM6hL"
    "E25rGBr50WsP4xtvKf1xQfhSGdFDNA7I+GGsRAm7d86LRZ3Ghu22crSGA6E0nBwEATQoIwlb2V4xeix83zKCixLdgFxcDnd8jY6e"
    "A/dPr9BjTYTu6hsKAunfNi8Ulny19HfsOqOCAuWwnyvfk57bj2c5l+uyyjX8I9fwskWkBX89KntQnzeNFmIZVr9jF9vOJvhXHLEu"
    "54dkA44fynC9ONSHceLYgpjnCE9duEQ3b1g9eWwbJA7l21xCYOCu7IgTC3hDsEZB5adkbGHrNrP5hnFc9djLEuu5Z9Hn2Cc6Z9vP"
    "YKiYh7Z0mB0KxHYLmGO4ze6gAAQFO+KB4diEEqwFa/lxM/GkHxM7tu+8dycbI2cLXf2GQ5x8tkzgg0AjyD6D8t2ANgAOMDu2AAIi"
    "XHOrGSo8WXjSG2yMVqeQF2cYeCbCIQGDc39dgWiv7+yG/wCh/CwjIV8o8ArApkM5OGXh2JILkOA/tIhJiNOKpzPLhTHcH07Eg6mm"
    "bjQMACAMqZaEXFWNgqolG6b7IUfgU1dEdcVwig/W0SHvC6uwzDQmdMQrkI+VBORuoiBeMXGhpsAWWRglJB7mImxCqQZBPzoyYoGV"
    "OtCuVWOSFz2uDmM9+zEdJCyalO4YdQVKpKpcQcbB128oYS8daRgVIKSRom42HDnhmUkfZXZKvzWnAdY2IIJI4lI2CZxnC5R0D3rz"
    "loDJIGRTQWXicjvpVFuvYhoADu4ebsNuEISNJHzLyD1oD3n9VOQtQoZkJwl6VlxzfWnhToweF/GgI9kY2XLCUa8uXrRZpQpCSp4b"
    "hGNGWj4K9aszB32tsUXwLAYzuoZyd1TtnQ5Ju2M9dubh5eP4WR+XkK5RXd2XbLrNe7mVC8mJnxHZiTshbuBSBG38Vq7Q2Niwb5v7"
    "C/H4sBWMlBMGlCbVjGPEZdiMAGJsMwdaOkuOu4nY3gzcVhWGUs/x2JbiEHI4eflshtQhut/ZWiIWL8Io60YjYyJ17E+UYF+ChrJj"
    "mWjtJnOtd6FBp+Spu24raFiomdUy2Vrw7ODJRYUWAT3PWt5KZvoAq2bzuY0+FWfKGVKrKyuw7JpmDKvr9DLrB5h3sqnC+T8LIBm4"
    "4lny2PkfIeN2QNndNI72yfIA4gjeUmx8unQEQvatTlSYqz2QwFhKndQVnzf0oOx9hYres5dgYP6JoWE8J5qChfI/Sny9mfg2b+Ap"
    "URCOA8xS5Hv8qFtvYwqbS5ku2xhYCVoA0i/ueGxbR9CKUuKWI1AFe0ubAPY6NExD3/TTlyYqzsIALedzCrce/wAqDRg4kDwrFrjH"
    "hKAg5y8yg4D7CxS9g1TRdhYKhKjjOXz1EHlD5Fb0TI/Q4yXShYB3HmrHuJXo7BiuRUwx4FNJdw9KsJblKO7tNj8kE7qHab+h9tjv"
    "SJA1WGwAOF8h9KFhRilHdQjh/itsak4f42dqt1z2EEEkcmlwWzb4cKS24Coxfix0pQ1IbwtqDYVggKNMKVWAoxP5B9gTqSusmbVi"
    "n40PSkqg99Ouwi4Sxu3tQZTPgy7NeHt4atHtMzjvfyhUZA7nBqN5pV1z2N+/AaBWlqBgev8AjTpI1w7vGrgs1RqAA7k2A5GUWKYZ"
    "cA8zZCSIt7T8aYsTuCpA2gzPSpf8MKKv+OKhGEzoubseZ1oUmHM8B7EGFqNDU0QLd7UzoPB5uf2JeHEsJUMkmFHimBasvDYmZJTn"
    "fB96UFA8pgFWlEVzS6O7y2HRvEw9lu6kuIxYCgN6ex60mQtcDcGX+PhPs8mkZkYVvvIoKYHdp6KjsAz5lrtK6T8DOgEjKJGjhBDM"
    "kIeeyHGi/wDgaP8AmeMPle+vWvGzVKrKy/aZY4izubTxJmRXKTAPGMaBuRImJUn2cZeLHYuOTJmP8oICCgsAqVF1U9peyYiDwpGR"
    "VxXaMYUavvUmF6Vcf8zG74ly1aIQRdoe4tUCoErGNHfQTVlm3G1PhLJpnlfT8TFKC42+5Sb6U/5zi4u+CJoCQS4mdIWJLMJJbwoi"
    "4e50aXxO+AGZ8PxUUo1UBz+zQZ06KVcf9HeFGHc2OK64yy7qUYsklfxgUzoVAqGv04a1CuClOf6UlrW+qVS3VLdUt1b6pa1j+vYd"
    "KlpUtKlpUtKh0qP0rE7Mag0+lDZl/mv8ISEA1ag7rgJ/nFeCUGH+lGzA+yTS/qGcijeqaqGY+nxIJE1hRlUhz7U2hyJacusESEoV"
    "GBqeLsx2E6xsUm7fQHE4iIfXxsiqB5/SxsiqB5/RsBqYEfRTSNxmhsDXGSiK2pE7Uymf9CJo1/bpNP0ia5hEycqiUEcBw+nzH8qX"
    "luXZbwGBaacbw8yjFaw6eh2ITSSGWqoecy7Du49gR5ITdNSBkQlc3X6YSCQnWuUSCNt508x9K86eY7a1vEJWCieKHjlyqdCCAMvo"
    "uzu+dCGaNRZUNA1oliwsjDxNs9ZcBHvCrQRLBC5P8s1/dpNMO2lG1Ao6pIRfa1xpDxaygRIWoeTNWzsg0Sjg+tMLDCyL8KSBCfm1"
    "9NnIPyVdvXzbUIZbys4WrdM6noQWLTvpRxnzUY4x5FWLRUbjagUHV2oPFq1ocd2/fVxKLG4b6gkGbE7SZIxdjKrF9k0bu55tCkJg"
    "FLAi4THYx4yZbZKy4zMUpIiJk1MnYBAw8GrhCOLDK+6sBurgpu5Z9aueg9aUdEUnAoRuOGGwNQMUGGzF3Zpgv8Tm6UsQIHBT1Dmm"
    "dXPQetQ/IdQoar8UWOsYUReRIW0mhG44YUEsFOXBiJDT8rkyJnKsfrh4dkjirgxxjsq373KEDvULZMsX8rJChZnmUkMOyxwzpfGf"
    "OtHuCEUA4xMs6kioupiOj/GEqCPvmVYdlXwni+NTjJKIvXGDPGnMryDfnR1FxWHpU0t+AbEC18Tl7XZhqivG92EIKROVursvTdRd"
    "7GzsF/ABp6Ht73+UJZA2OdOuZJrVK37xTr0LwUh2r8FYHqw3VOFXXR95UG6Hm/BbpTqf3Im1QpJcwv3UfmOIA8/7QIoUFmbUDYoe"
    "vhSqsfDNC/73asmbcyvHWrIvlHdtNRCUmOxrNZUvvKezyTzxpITBgxqR08p/GmNSkFEdabn21rAYAoQsb/fV/wDZPZvrDmGwuYwO"
    "S7GGOhRi43e+r/7J7Nd1DC/Q2b6w5hWM/JxrfPnHLw8tg8fkuPKibh4a4oMxdw9awJE+5Rm7y1gKzzocz+bAlgxrdUsbFG+XmVod"
    "XnVjhXTZ960bqbpjRnMVNb4HmTL5UH9gH3vqRYAc6SHwC5jpWmUXBtQOM47vwZJpI7BlwYIwlBYRwdK3XcW++1SpNp/dclVE91Gy"
    "tKt0qFgaYwGJLelSXj3VSSZlHXGrl1TckyWPSozKsshYlnU7eRcZx02DDJZpnOXfysdEoZfaUtEkC69KsyGFD0Uh5yXzjSwkm8a4"
    "DpXbJrUht3pUXJ3dVmgHH9a3YyZHLZlmpcktqPGjHCaiKoW4z31MXJYG+cr1gGE+THOlKdaFrASl32nf/DZpDleENWUqzmRUNC0N"
    "vRSN2wYuudHivtmLnRJkQEltyqYKPYvTtwjcCksKshNJiK2M142TyvDDHjU2bYyh47Fc7+yyrNigzbvqLkWwMmlJYVZCajuCrFGA"
    "TjThhUBdu6xmvFUl5wFCE2wyi2V69j00i1Ri560qkZCB8ypozFfDnQ2wMI4qIiTM74cqZ5kecOezCcg916BcBHCJ9dmeBy8Uoc8G"
    "2u32qQhOJW8W9TAWzuOtWYnSCyxY6YUpYw44cWlJFLG58qxicFtzu9Kuh7GrnR9w4TQ/CGHb37tfxszha1ozr2p11m29rR9npPqs"
    "eVMSyZTQp1wMHvrQ69sAZgrpyUjhyRsCoSyUEPnZju1N1Tx4/wCdRwhxOMdCr2hKsm+NNZ0BvfgetRiwWmbd3dnwz3cKt94TOPPZ"
    "3nI/lb/v07vOR/KvaiUmKvCORmjpU2wyv0WwggqJUCEfd6jxi/KsA4P7/R3Msz33/wDRgJH6hSP1Ak/qEZ/cQwbym5BikTXt9avb"
    "61e31q9vrV7fWr2+tXt9avb61e31q9vrV7fWr2+tXt9avb61e31q9vrV7fWr2+tXt9avb61e31q9vrV7fWr2+tXt9avb61e31q9v"
    "rV7fWr2+tS0C3hWpq45iZn5QkP27H7g1e6MgEr4TXwmvhNfCa+E18Jr4TXwmvhNfCa+E18Jr4TXwmvhNfCa+E18Jr4TXwmvhNfCa"
    "+E18Jr4TXwmvhNfCa+E18JpYtvQtWXAOR+UC36hSH9QYP+4Qt/lSHkU4G6mdYqPoxkN63Ca8MgA/oZEiOEXPpbjtG+0FYLrU1OND"
    "UftVoT9EiILAjNrAxURWCls3bFbEM5fSnKEZJH5SL/YucnJgpqWaSQFSMhcknSgTxE2pShIahZJXJMacdFioX6QofMbSyVeG47QK"
    "AxaWRHLZ0hisPYuizSIo2TZc0xjgCiT5wSO+sBq/o3awVCkCRSipwBgY6haJf2wM6CXMG2MUpI4n5yy9Fu7qVsqCiFq4mdYQ+Shh"
    "TApSyiIo9yYiyU60IN1oT29iCkDaEzPthV4bnr2sEMr301AYjflXympxOSWEVjSmLHirHmlRUMwQ2aCwSko0VMjf6Crj1XmdpccK"
    "CnKkEzskTRBMUZQLZNRkstl1IxWsGlRokiSXW1FRpVRWKGU7/wAowfYttDJOlKiW9zRmFqkUFRShS1uj4OKHQVxkK3U1MNMyTWb1"
    "GW7C5VsEIGJ7YkD6TavZ6VBQvkClMW5ymt1fFxW5hmJVr3vCmp4k0oUJEqO1nDFRI2AuwjRZV4SKSmy8iSku8015N5REwwVKUNBp"
    "qNbo+KT8pwfZbmCYlQjuA8qVUrK/eNS5qMV46Kfy9w/UDh+oHD9QOH6gcP1Bg/5AYv1A4/8AH+D82//aAAwDAQACAAMAAAAQBBBB"
    "BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBViCCCCCCCCCCCCCCCCCCCCCCC/wD/AP8A/wD/AP8A/wD/AP8A"
    "/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/APXHHHHHHHHHHHHH"
    "HHHHHHHHHHEwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwxzzzzzzzzzzzzzzzzzzzzzzzzzLLLLLLLLL"
    "LLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLIIMMMMMMMMMMMMMMMMMMMMMMMPHHHHHHHHHHHHHHHHHHHHHHHHHHHHH"
    "HHHHHHHHHHHHHHHHHHHHHHHHHHf/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wA0000000000000000000000000"
    "000000000000000000000000000003zzzzzzzzzzzzzzzzzzzzzzzzzPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPP"
    "PPPPPPPPPMQwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwxX777777777"
    "777777777777774AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAACYwwwwwwwwwwwwwwwwwwwwwwwz/AP8A"
    "/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/"
    "AP8A/v8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/APffffffffffffffffffffffffffffffffffffffffffffff"
    "ffffffffePvvvvvvvvvvvvvvvvvvvvvvvgwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwww0Mccccccccc"
    "cccccccccccccTjjjjjjjjjjjjjjjjjjjjjjjBBXRzjjjjjjjjjjjgRDjjjjjjjjjjjjjqggggggggggggggggggggggggQQQQQQ"
    "QQQQQQQQQQQQQQQQUoonYBcAgQQQQQQR+sQQQQQQQQQQQbigQQc8sssssssssssssssssssssjzzzzzzzzzzzzzzzzzzzzzzz/Zt"
    "pngzzR3Rzzxithzzzyz5BjzRXfPHjj2ADDxzDDDDDDDDDDDDDDDDDAQQQQQQQQQQQQQQQQQRBQQwwYJtKhDAfQwV48ywY/QSgS2g"
    "6gRLgQQRuEbdsvssccccccccccccccccccssssssssssssssssspSst1b2283ytn2vv4ko7jXuzH5m1CwMo6rznbrEXP3mCwwwww"
    "wwwwwwwwwwwww/vvvvvvvvvvvvvvvvvrKPvuLbPvv3bn8X0+MHNzb3r/AA00z/7774261z7DbN1z/wC+++++++++++++++6Exxxx"
    "xxxxxxxxxxxxxxxx61AxxxxxxxxlQLQmBxxxxxxxxxxxxxxxxxxxzIyjKzvGOOOOOOOOOOOOODCx+++++++++++++++++++r4T++"
    "+++++++++++++++++++++++++++++++++++++++tz4yyyyyyyywz/wDvvgAAAAAAAAAAAAAAAAAAAAkgAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAdsestewwAAAAAPPPPPPPu8+vPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPP"
    "PPPPPPPPPPPPPPPPPDzzzbfH/wD/APOfoEPPPPPBPPPPPPPPPHPPPPmPPPPPPPPPPPPPPPPPPPPPPcPPPPPPPPPPPPPPPPPPPPPP"
    "1vwCCCCCCCCCCCg5zz1fxzz6xSz1J82g43E9z1zxqx5xxyx/61wgzxzzFz7W95zzzzzzzzzzzzzzzzzz/wDPPPPPPPPPPPPPPcsZ"
    "JqnsNNJtylH4qopx7++L40PUOcex1EO3pvI5miFWKJsMcccccccccccccccccccccccccccccccccc5jDDHDTDDDDDDDDHHzHXHL"
    "7zH3DDDDDHP7DDDDLLzDDDDDDDDDDDDDDDDDDDDDDAQQQQQQQQQQQQQQQQQdsccccccccccccccccccccccccccccccccccccccc"
    "cccccccccccccccccccccc888888888888888888jjzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzzz"
    "zzzzzzzzzzzzzzzzzzzzzOc88888888859fvvvvvvvvvvvvvvEM8888888888888888888888888888888MMMMMMMMMMMMMMMMMM"
    "MJTDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDDPffffffffffffffffffff8A7777777777777777"
    "7777777777777777777777777777777777777777774MMMMMMMMMMMMMMMMMMMMPX33333333333333333333j3333z333333333"
    "33333333333333333333333/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD/AP8A/wD+gEEEEEEEEscAYIEEEJ8H+MEEFSYwAEEEEEEE"
    "EEEEEEEEEEEEEEEEEEEEEEHDDDDDDDDDDDDDDDDDDDDCPPPPPPPPMnF9ODPPBIqe/PPO6+edDPPPPPPPPPPPPPPPPPPPPPPPPPPP"
    "PPP777777777777777777777gwwwwwwwx58wwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwzLLLLLLLLLLLLLLLLL"
    "LLLKfPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPPP333333333333333333332n333333333333333"
    "3333333333333333333333333333333333333333333777777777777777777777kwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwww"
    "wwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwwww7LLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLLL"
    "LLLDDDDDDDDDDDDDDDDDDDDDz3333333333333333333333333333333333333333333333333333333333/xAAkEQEAAgIBAwUB"
    "AQEAAAAAAAABABEhMRAwQWEgUFFgoUBwcf/aAAgBAwEBPxD3dx9QX1BZ+oO/qF/7g7+obf5ASz6i4fbwvEWRYXAS4lPVGxKx1x7e"
    "NZi2LSprN+JvXRAgBEkbN9IW1BNQQv0JXt4EgpmnEKalo3FXfJEVjgF1ETcqcwUiVh9REhp4C8RZwp3FO4BaYQY4umY3CpdQU17K"
    "FtRRvjfO07ZpNoFtTR4HebcaRizUGL4qwy44HebQZvhtOzm09G01gtvhYEcNRezLaPXDBzMPEBFzidhiHcAagHHFYIhwgHGfKCSg"
    "1EMwIhFAlAgBqXOOBpuAYllOIAl+CKmmIdwKxFG0mDLF+yqngWlpQqJeJbzaWvFvmCi0xMi4C6isAEucS3zLcWlsFJawUlr6bfM8"
    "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"
    "baOf5t//2Q=="
)
START_PHOTO = {"data": None}


def start_photo():
    """صورة الترحيب جوه الملف نفسه."""
    if START_PHOTO["data"] is None:
        try:
            START_PHOTO["data"] = base64.b64decode("".join(START_PHOTO_B64.split()))
        except Exception as exc:
            log("start photo: %s" % exc)
            START_PHOTO["data"] = b""
    return START_PHOTO["data"]


def send_photo(telegram, chat_id, photo, caption, keyboard=None):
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
        "https://api.telegram.org/bot%s/sendPhoto" % telegram.token, data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


LAST_QUESTION = {"text": ""}


def last_question_line():
    """آخر سؤال اتسأل، عشان رسالة المهلة تقول هو كان بيسأل عن إيه."""
    text = strip_ansi(LAST_QUESTION.get("text") or "").strip()
    if not text:
        return ""
    line = [part for part in text.splitlines() if part.strip()][-1]
    return line.strip()[:120]


def start_card():
    """كارت /start: عنوان، سطر واحد، لستة السكريبتات، وبعدها الأزرار."""
    return ("🤖 <b>بوت سكريبتاتي</b>\n"
            "بشغّل سكريبتات بايثون اللي تبعتهم، وبوريك النتيجة هنا.")


def result_card(name, code, secs, body):
    """كارت النتيجة: سطر واحد، وبعده بس اللي لسه ما ظهرش في الشات."""
    ok = code == 0
    label = "<b>%s</b>" % html.escape(name)
    if code == "timeout":
        return "⏱ %s — وقف بعد %d ثانية" % (label, TIMEOUT)
    if code == "input_timeout":
        asked = last_question_line()
        return "⏱ %s — مفيش رد" % label + (": %s" % html.escape(asked) if asked else "")
    if code == "cancelled":
        return "🛑 %s — اتلغى" % label
    left = tidy_text(_drop_sent(tidy_text(body or "")),
                     max_lines=6 if ok else 1, max_chars=600 if ok else 120)
    if not ok:
        detail = left.split(":", 1)[-1].strip()
        if detail and len(detail) >= 6 and _norm(detail) in _norm(LIVE.get("sent_text") or ""):
            left = ""
        return "❌ %s — %s" % (label, html.escape(left) if left
                                else "كود %s" % html.escape(str(code)))
    if left:
        return "✅ %s — %sث\n<pre>%s</pre>" % (label, secs, html.escape(left))
    return "✅ %s — %sث" % (label, secs)


def result_keyboard(name):
    """زرارين تحت النتيجة: تشغيل تاني، ومسح السكريبت."""
    return {"inline_keyboard": [[
        {"text": "🔁 تاني", "callback_data": "run:" + name[:56]},
        {"text": "🗑 مسح", "callback_data": "del:" + name[:56]}]]}


MAX_BUTTONS = 30   # أقصى عدد أزرار في الكيبورد


CONTACT_BUTTON = {"text": "📞 تواصل مع الأدمن", "url": "https://t.me/ahmedsa_y"}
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
    "etisalat_gift_stream": "هدية ستريمنج",
    "etisalat_gift_social": "هدية سوشيال",
}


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
LIVE_BATCH_CHARS = 3000
LIVE_IDLE_SECONDS = 2.0
LIVE_LOCK = threading.Lock()
LIVE = {"active": False, "call": None, "chat_id": None, "msg_id": None,
        "last": "", "at": 0.0, "lines": [], "cur": [], "overwrite": False,
        "thread": None, "sent_text": "", "last_chunk": ""}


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
        chunk = tidy_text(part)[:3800]
        if chunk.strip() and chunk.strip() == (LIVE.get("last_chunk") or "").strip():
            continue                      # نفس الكلام بالظبط، مش هيتبعت مرتين ورا بعض
        try:
            LIVE["call"]("sendMessage", {"chat_id": LIVE["chat_id"],
                                         "text": chunk,
                                         "disable_web_page_preview": True})
            LIVE["last_chunk"] = chunk
            LIVE["sent_text"] = ((LIVE.get("sent_text") or "") + "\n" + chunk)[-20000:]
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


def _norm(text):
    """مفتاح مقارنة: من غير ألوان ولا مسافات."""
    return re.sub(r"\s+", "", strip_ansi(text or ""))


def tidy_text(text, max_lines=None, max_chars=None):
    """نص مرتب: من غير ألوان ولا إطارات ولا سطور فاضية ولا بلوك متكرر."""
    blocks = []
    for block in re.split(r"\n\s*\n", strip_ansi(text or "")):
        lines = []
        for raw in block.splitlines():
            if _is_border(raw):
                continue
            line = _option_line(raw)
            if not line:
                continue
            if lines and _norm(line) == _norm(lines[-1]):
                continue
            lines.append(line)
        if not lines:
            continue
        if blocks and [_norm(line) for line in lines] == [_norm(line) for line in blocks[-1]]:
            continue
        blocks.append(lines)
    lines = [line for block in blocks for line in block]
    if max_lines and len(lines) > max_lines:
        lines = lines[-max_lines:]
    text = "\n".join(lines)
    if max_chars and len(text) > max_chars:
        text = text[-max_chars:].split("\n", 1)[-1]
    return text


def _drop_sent(text):
    """بنشيل أي سطر اتبعت خلاص في البث، عشان ميتكتبش مرتين."""
    sent = LIVE.get("sent_text") or ""
    if not sent or not text:
        return text
    sent_lines = set(line for line in (_norm(raw) for raw in sent.splitlines()) if line)
    haystack = _norm(sent)
    out = []
    for line in text.splitlines():
        key = _norm(line)
        if key and key in sent_lines:
            sent_lines.discard(key)
            continue
        if key and len(key) >= 12 and key in haystack:
            continue
        out.append(line)
    return "\n".join(out)


def menu_echo(pending):
    """سطر واحد بس فوق الأزرار بدل نص القائمة كله."""
    lines = []
    for raw in strip_ansi(pending or "").splitlines():
        if _is_border(raw):
            continue
        line = _option_line(raw)
        if not line:
            continue
        if OPTION_NUMBER_RE.match(line):
            continue                      # سطر اختيار، بقى زرار
        if line.endswith((":", "?", "؟")) and len(line) <= OPTION_LINE_MAX:
            continue                      # عنوان القائمة
        lines.append(line)
    best = ""
    for line in lines:
        if len(line) > len(best):
            best = line
    if len(best) > HEAD_LINE_MAX:
        best = best[:HEAD_LINE_MAX - 1].rstrip() + "…"
    return best or CHOOSE_LINE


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


def live_start(call, chat_id, label=""):
    """رسالة تقدم واحدة بتتعدّل، وكل سطر جديد بيتبعت لوحده."""
    LIVE.update({"active": True, "call": call, "chat_id": chat_id,
                 "msg_id": None, "last": "", "at": 0.0, "partial": [],
                 "redraw": "", "queue": [], "last_output_at": 0.0,
                 "sent_text": "", "last_chunk": ""})
    head = "⏳ %s…" % label if label else "⏳ شغّال…"
    try:
        result = call("sendMessage", {"chat_id": chat_id, "text": head,
                                      "disable_web_page_preview": True})
        LIVE["msg_id"] = (result or {}).get("message_id")
        LIVE["last"] = head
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


def live_consume():
    """السطور اللي هتتبعت مع السؤال مش محتاجة تتبعت تاني في البث."""
    with LIVE_LOCK:
        LIVE["queue"] = []
        LIVE["partial"] = []
        LIVE["redraw"] = ""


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

def say(*parts):
    """طباعة في الترمينال — نفس دالة نسخة السيرفر."""
    try:
        print(*parts, flush=True)
    except Exception:
        pass


# websocket-client بيتركّب باسم موديول websocket، وباكدج قديمة اسمها websocket
# (من غير WebSocketApp) بتغطي عليه لو اتحطت في نفس المكان، فالسكريبت بيقول إن
# المكتبة مش مثبتة. بنفحص بنفسنا ونصلّح قبل تشغيل أي سكريبت فيه websocket.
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
    """pip في نفس البيانة اللي البوت شغال بيها (بـ --user لو مش جوه venv)."""
    command = [sys.executable, "-m", "pip"] + list(args) + ["--disable-pip-version-check"]
    if list(args)[:1] == ["install"] and sys.prefix == getattr(sys, "base_prefix", sys.prefix):
        command.append("--user")
    try:
        done = subprocess.run(command, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True,
                              timeout=timeout, check=False)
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

    stdlib = getattr(sys, "stdlib_module_names", set())

    def module_is_available(module):
        if module in stdlib:
            return True
        try:
            found = importlib.util.find_spec(module)
        except (ImportError, ValueError):
            # A stand-in already loaded on the phone can lack __spec__.
            return module in sys.modules
        except Exception:
            return module in sys.modules
        return found is not None or module in sys.modules

    missing = []
    for module in sorted(modules):
        package = _SAFE_DISTRIBUTIONS.get(module)
        if package and not module_is_available(module):
            missing.append(package)
    packages = list(dict.fromkeys(missing))
    if not packages:
        return
    try:
        command = [sys.executable, "-m", "pip", "install",
                   "--disable-pip-version-check"]
        if sys.prefix == getattr(sys, "base_prefix", sys.prefix):
            command.append("--user")
        result = subprocess.run(
            command + packages,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=120, check=False)
        if result.returncode != 0:
            say("تعذر تثبيت بعض مكتبات السكريبت، هحاول أشغله عادي.")
    except Exception:
        try:
            say("فحص مكتبات السكريبت فشل، هحاول أشغله عادي.")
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
        LAST_QUESTION["text"] = question
        keyboard = answer_keyboard(question)
        if keyboard and menu_options(question):
            shown = menu_echo(_drop_sent(pending))     # سطر واحد فوق الأزرار
        else:
            shown = tidy_text(_drop_sent(tidy_text(question)), max_lines=6,
                              max_chars=600)
        live_consume()
        if shown:
            self.telegram.send(SESSION["chat_id"], shown, keyboard=keyboard)
        elif keyboard:
            self.telegram.send(SESSION["chat_id"], CHOOSE_LINE, keyboard=keyboard)
        elif not question and not (self.telegram.last_text or "").rstrip().endswith(
                (":", "?", "؟")):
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
        live_start(lambda method, params: self.telegram.call(method, **params),
                   chat_id, script_name(name))
        try:
            _install_stand_ins()
            ensure_script_dependencies(source)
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


# privacy-patch: phone-users-v3
# =====================================================================
# باتش الخصوصية: المستخدمين (للأدمن بس)
# بنسجّل بس مين دخل: الرقم والاسم واليوزر وأول وآخر مرة.
# مفيش أي نص رسالة ولا محتوى بيتسجّل، ومفيش حاجة بتتبعت للمالك.
# =====================================================================

USERS_FILE = os.path.join(HERE, "users_privacy.json")
USERS_PER_PAGE = 20
USERS_BUTTON = {"text": "👥 المستخدمين", "callback_data": "usr:0"}


def _users_load():
    try:
        with io.open(USERS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _users_save(data):
    try:
        with io.open(USERS_FILE, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False))
    except Exception as exc:
        try:
            log("users save: %s" % exc)
        except Exception:
            pass


def remember_user(user):
    """بنسجّل مين دخل البوت من غير أي محتوى رسايل."""
    if not isinstance(user, dict):
        return
    try:
        uid = int(user.get("id") or 0)
    except (TypeError, ValueError):
        return
    if not uid:
        return
    try:
        data = _users_load()
        key = str(uid)
        rec = data.get(key)
        if not isinstance(rec, dict):
            rec = {}
        changed = False
        name = " ".join(part for part in ((user.get("first_name") or ""),
                                          (user.get("last_name") or "")) if part).strip()
        handle = (user.get("username") or "").strip()
        now = int(time.time())
        if name and rec.get("name") != name[:64]:
            rec["name"] = name[:64]
            changed = True
        if handle and rec.get("uname") != handle[:32]:
            rec["uname"] = handle[:32]
            changed = True
        if not rec.get("first"):
            rec["first"] = now
            changed = True
        seen = int(rec.get("seen") or 0)
        if not seen or now - seen > 3600:
            rec["seen"] = now
            changed = True
        if changed:
            data[key] = rec
            _users_save(data)
    except Exception:
        pass


def users_rows():
    data = _users_load()
    rows = []
    for key, rec in data.items():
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
    value = int(ts or 0)
    if not value:
        return "-"
    try:
        return time.strftime("%Y-%m-%d", time.localtime(value))
    except Exception:
        return "-"


def users_card():
    rows = users_rows()
    total = len(rows)
    lines = ["\U0001F465 <b>المستخدمين</b>", "اللي دخلوا البوت: %d" % total]
    if not rows:
        lines.append("لسه مفيش حد دخل.")
    for first, uid, rec in rows[:USERS_PER_PAGE]:
        name = (rec.get("name") or "").strip() or "بدون اسم"
        handle = (rec.get("uname") or "").strip()
        parts = [html.escape(name)]
        if handle:
            parts.append("@" + html.escape(handle))
        parts.append("<code>%d</code>" % uid)
        parts.append(users_day(first))
        lines.append("\u2022 " + " \u2014 ".join(parts))
    if total > USERS_PER_PAGE:
        lines.append("و %d كمان." % (total - USERS_PER_PAGE))
    return "\n".join(lines)


try:
    _HAS_IS_ADMIN = callable(is_admin)
except NameError:
    _HAS_IS_ADMIN = False


def _privacy_admin(user, owner):
    """الأدمن: is_admin لو موجودة، وإلا نفس المقارنة بالمالك."""
    try:
        if _HAS_IS_ADMIN:
            return bool(is_admin(user, owner))
        return bool(owner) and int((user or {}).get("id") or 0) == int(owner)
    except (TypeError, ValueError):
        return False


def cmd_users(telegram, owner, chat_id, user):
    """أمر /users: للأدمن بس."""
    if not _privacy_admin(user, owner):
        return telegram.send(chat_id, "المستخدمين للأدمن بس.")
    return telegram.send(chat_id, users_card(), markdown_html=True)


def handle(telegram, runner, owner, msg):
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    if chat.get("type") != "private":
        return
    chat_id = chat.get("id")

    # كل الناس تقدر تفتح البوت وتشغّل أي سكريبت؛ الأدمن بس يضيف ويمسح ويظبط
    admin = is_admin(user, owner)
    if not admin:
        notify_owner(telegram, owner, user, (msg.get("text") or "").strip()[:400])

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
        if not admin:
            return telegram.send(chat_id,
                                 "الإضافة والمسح للأدمن بس. تقدر تشغّل أي سكريبت من القائمة.")
        return cmd_document(telegram, runner, chat_id, doc, msg.get("caption") or "")

    if not text.startswith("/"):
        if runner.answer(text):
            return
        return telegram.send(chat_id, "ابعت ملف .py أو /save اسم والكود تحته. /help")

    cmd, _, rest = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    rest = rest.strip()

    if cmd == "/start":
        photo = start_photo()
        if photo:
            try:
                send_photo(telegram, chat_id, photo, start_card(), home_keyboard(admin))
                return
            except Exception as exc:
                log("sendPhoto: %s" % exc)
        return telegram.send(chat_id, start_card(), keyboard=home_keyboard(admin),
                             markdown_html=True)
    if cmd == "/users":
        return cmd_users(telegram, owner, chat_id, user)
    if cmd == "/help":
        cmd_help(telegram, chat_id)
    elif cmd == "/list":
        cmd_list(telegram, chat_id)
    elif cmd == "/save":
        if not admin:
            return telegram.send(chat_id, "الحفظ للأدمن بس.")
        cmd_save(telegram, chat_id, rest)
    elif cmd == "/run":
        cmd_run(telegram, runner, chat_id, rest)
    elif cmd == "/del":
        if not admin:
            return telegram.send(chat_id, "المسح للأدمن بس.")
        cmd_del(telegram, chat_id, rest)
    elif cmd == "/last":
        cmd_last(telegram, chat_id)
    elif cmd in ("/cancel", "/stop"):
        runner.cancel(chat_id)
    else:
        telegram.send(chat_id, "مش فاهم. /help")


def handle_callback(telegram, runner, owner, cb):
    user = cb.get("from") or {}
    cb_id = cb.get("id")
    if cb_id:
        try:
            telegram.call("answerCallbackQuery", callback_query_id=cb_id)
        except Exception as exc:
            log("answerCallbackQuery: %s" % exc)
    data = (cb.get("data") or "").strip()
    message = cb.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id") or owner
    message_id = message.get("message_id")
    admin = is_admin(user, owner)

    def show(kb):
        if message_id:
            try:
                return telegram.call("editMessageReplyMarkup", chat_id=chat_id,
                                     message_id=message_id, reply_markup=kb)
            except Exception as exc:
                log("editMessageReplyMarkup: %s" % exc)
        return telegram.send(chat_id, "اختار من القائمة:", keyboard=kb)

    if data == "noop":
        return
    if data.startswith("sec:"):
        section = find_section(data[4:])
        if section is None:
            return
        return show(section_keyboard(section))
    if data.startswith("op:"):
        item = find_operator(data[3:])
        if item is None:
            return
        return show(operator_keyboard(item))
    if data.startswith("back:"):
        if SESSION.get("waiting"):
            runner.cancel(chat_id)
        return show(home_keyboard(admin))
    if data.startswith("all:"):
        try:
            page = int(data[4:])
        except ValueError:
            page = 0
        return show(scripts_keyboard(page))
    if data.startswith("page:"):
        try:
            page = int(data[5:])
        except ValueError:
            page = 0
        return show(scripts_keyboard(page))
    if data.startswith("del:"):
        if not admin:
            return telegram.send(chat_id, "المسح للأدمن بس.")
        name = clean_name(data[4:])
        if not name:
            return telegram.send(chat_id, "اسم السكريبت مش صح.")
        if delete_script(name):
            return telegram.send(chat_id, "🗑 اتشال: <b>%s</b>" % html.escape(name),
                                 keyboard=home_keyboard(admin), markdown_html=True)
        return telegram.send(chat_id, "مفيش سكريبت اسمه %s." % html.escape(name))
    if data == "contact":
        return telegram.send(chat_id,
                             "📞 <b>تواصل مع الأدمن</b>\n"
                             "اكتب رسالتك هنا في الشات، وأنا هوصلها للأدمن على طول.",
                             markdown_html=True)
    if data == "add":
        if not admin:
            return telegram.send(chat_id, "الإضافة للأدمن بس.")
        return telegram.send(chat_id,
                             "ابعت ملف .py هنا، وحط الاسم في الكابشن.\n"
                             "مثال: الكابشن يكون Tofas، وبعدها هيتحفظ ويزوّد زرار باسمه.")
    if data.startswith("usr:"):
        if not admin:
            return telegram.send(chat_id, "المستخدمين للأدمن بس.")
        return telegram.send(chat_id, users_card(),
                             keyboard={"inline_keyboard": [[BACK_BUTTON]]},
                             markdown_html=True)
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
    if not admin:
        notify_owner(telegram, owner, user, "شغّل سكريبت: %s" % name)
    source, _path = read_script(name)
    if source is None:
        return telegram.send(chat_id, "مفيش سكريبت اسمه %s. /list" % name)
    if RUNNING:
        return telegram.send(chat_id, "فيه سكريبت شغال دلوقتي. استنى يخلص أو ابعت /cancel.")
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
    set_commands(telegram)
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


SCRIPT_LABELS = {
    "kero": "كيرو",
    "Tofas": "توفاس",
    "etisalat": "خدمة العملاء",
    "my_etisalat": "إنشاء حساب",
    "del_accounts": "حذف حساب",
    "Twist_Music_Kemo_v4": "موسيقى تويست",
    "etisalat_gift_stream": "هدية ستريمنج",
    "etisalat_gift_social": "هدية سوشيال",
}


BOT_COMMANDS = [
    ("start", "ابدأ من هنا"),
    ("help", "طريقة الاستخدام"),
    ("cancel", "إيقاف التشغيل"),
]

BOT_ABOUT = "بشغّل سكريبتات بايثون من الشات وبوريك النتيجة."

BOT_DESCRIPTION = ("ابعت ملف .py وهشغّله على السيرفر وأرجّعلك النتيجة هنا. "
                   "تقدر تحفظ سكريبت وتبقى ليه زرار تشغله في أي وقت.")


def script_name(name):
    """الاسم اللي بيظهر في الشات، واسم الملف بيفضل زي ما هو."""
    return SCRIPT_LABELS.get(name, name)


TIMEOUT = 60


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log("\nقفلت البوت.")
    except Exception:
        traceback.print_exc()
