# -*- coding: utf-8 -*-
"""ملف واحد لبوت كيرو: قايمة من مستويين، «حسابي»، «دعوة الأصدقاء»، كارت الإثبات،
لوحة الأدمن، أكواد التفعيل، بوابة الاشتراك، وأزرار الاستخدام/التواصل/المطور.

رصيد المحاولات: كل مستخدم جديد بياخد محاولة واحدة، وكل واحد جديد يدخل من
لينك حد بياخد محاولة لصاحبه (لحد الحد اللي الأدمن بيظبطه). والكود بيضيف
المحاولات اللي فيه.

تشغيل لوحده:   python account_and_referral.py
اختبار سريع:   python account_and_referral.py --selftest
الدمج في بوتك: شوف README_merge.md

البيانات بتتخزن في users.json جنب الملف. مفيش باسوردات ومفيش توكنات.

محتاج: pyTelegramBotAPI
"""

import contextlib
import html
import json
import os
import re
import secrets
import shutil
import threading
import time
from datetime import datetime
from urllib.parse import quote

try:
    import fcntl  # بتشتغل على لينكس/ماك، وبتتخطى على ويندوز
except ImportError:  # pragma: no cover
    fcntl = None

try:
    import telebot
    from telebot.types import InlineKeyboardButton, InlineKeyboardMarkup
except ImportError as _exc:  # عشان الرسالة تبان بالعربي مش بـ traceback
    raise ImportError(
        "محتاج pyTelegramBotAPI عشان الملف ده يشتغل. شغّل: pip install pyTelegramBotAPI"
    ) from _exc


VERSION = 5
STORE_FILENAME = "users.json"

STARTING_ATTEMPTS = 1      # محاولة مجانية واحدة لكل مستخدم جديد
INVITE_REWARD = 1          # محاولة واحدة عن كل صاحب جديد
DEFAULT_INVITE_LIMIT = 10  # أقصى عدد دعوات بتتحسب (الأدمن بيغيّره)

COPY_ID_CALLBACK = "acc_copyid"
COPY_LINK_CALLBACK = "acc_copylink"

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # من غير 0 و1 وI وL وO
CODE_LENGTH = 6
LOG_LIMIT = 200
PENDING_TTL = 600  # 10 دقايق

# إيفكت القلوب اللي بيروح مع رسالة الترحيب (بيبان في الشات الخاص بس)
EFFECT_HEARTS = "5046509860389126442"

SEP = "──────────────"
MAINTENANCE_TEXT = "🛠 البوت تحت الصيانة دلوقتي، جرّب تاني بعد شوية."
BANNED_TEXT = "🚫 حسابك موقوف، كلّم الأدمن لو عايز ترجع."
SOON_TEXT = "🔧 القسم ده لسه مش متظبط، هيتوفر قريب."

# ══════════════════════════════════════════════════════════════════
#  الحاجات اللي بتتظبط من هنا، كلها في مكان واحد
#
#  ADMIN_ID / OWNER_ID: آيديك انت (أو حطهم في البيئة: ADMIN_ID و OWNER_ID).
#  ADMIN_USERNAME: يوزر حسابك اللي زر «📞 تواصل مع الأدمن» بيفتحه.
#  DEVELOPER_NAME / DEVELOPER_USERNAME: اللي بيظهر في زر «👨‍💻 المطور».
#  REQUIRED_CHANNELS: القنوات اللي لازم المستخدم يشترك فيها الأول.
#  PROOFS_CHANNEL_ID: قناة الإثباتات، فاضية = الكارت بيتبعتش.
#
#  PLATFORMS / SERVICES: أزرار «🧩 المنصات» و«🌐 الخدمات».
#  كل سطر (إيموجي, الاسم, callback_data بتاعك) أو (إيموجي, الاسم, None).
#  لو حطيت None الزر بيقول «لسه مش متظبط» بدل ما يعلّق.
# ══════════════════════════════════════════════════════════════════
ADMIN_ID_ENV = "ADMIN_ID"
ADMIN_ID = 7210224752

OWNER_ID_ENV = "OWNER_ID"
OWNER_ID = 7210224752

ADMIN_USERNAME = "@ahmedsa_y"

DEVELOPER_NAME = "Ahmed Samy"
DEVELOPER_USERNAME = "@ahmedsa_y"

REQUIRED_CHANNELS = ["@xiIlfsu", "@Quero0000"]

PROOFS_CHANNEL_ENV = "PROOFS_CHANNEL"
PROOFS_CHANNEL_ID = None

PLATFORMS = [
    ("🎓", "Qureo + SPX", "plat_qureo"),
    ("💻", "TOFAS", "plat_tofas"),
]

SERVICES = [
    ("📶", "فودافون", "svc_vf"),
    ("🧾", "أورنج", "svc_orange"),
]
# ══════════════════════════════════════════════════════════════════

# ── الحالة العامة ─────────────────────────────────────────────────────────
_LOCK = threading.RLock()
_STORE_PATH = None
_INVITE_LIMIT = DEFAULT_INVITE_LIMIT
_BOT = None
_HOME_CALLBACK = "acc_scr_home"
_PLANS_CALLBACK = "acc_plans"
_PROOFS_CHANNEL = None
_ADMIN_ID = None
_OWNER_ID = None
_PENDING = {}

HELP_TEXT = (
    "<b>📖 طريقة الاستخدام</b>\n"
    + SEP
    + "\n1️⃣ ابعت أمر السكربت اللي عايزه\n"
    "2️⃣ جاوب على الأسئلة اللي هيطلبها\n"
    "3️⃣ استنى النتيجة وهتوصلك هنا\n"
    "🎟 مفيش محاولات؟ فعّل كود من حسابك"
)

_ACTION_LABELS = {
    "ban": "حظر",
    "unban": "فك حظر",
    "broadcast": "رسالة للكل",
    "maintenance_on": "تشغيل الصيانة",
    "maintenance_off": "إيقاف الصيانة",
    "code_create": "كود جديد",
    "code_cancel": "إلغاء كود",
    "code_redeem": "تفعيل كود",
    "channel_add": "قناة اشتراك",
    "channel_del": "حذف قناة",
    "invite_limit": "حد الدعوات",
    "referral": "دعوة ناجحة",
}


# ══════════════════════════════════════════════════════════════════
#  إعدادات
# ══════════════════════════════════════════════════════════════════
def configure(path=None, invite_limit=None, proofs_channel=None, admin_id=None, owner_id=None):
    """ضبط اختياري لمكان الملف، حد الدعوات، قناة الإثباتات، آيدي الأدمن والمالك."""
    global _STORE_PATH, _INVITE_LIMIT, _PROOFS_CHANNEL, _ADMIN_ID, _OWNER_ID
    with _LOCK:
        if path:
            _STORE_PATH = os.path.abspath(path)
        if invite_limit:
            _INVITE_LIMIT = int(invite_limit)
        if proofs_channel is not None:
            _PROOFS_CHANNEL = str(proofs_channel).strip()
        if admin_id is not None:
            _ADMIN_ID = str(admin_id).strip()
        if owner_id is not None:
            _OWNER_ID = str(owner_id).strip()


def store_path():
    """مكان users.json الحالي."""
    if _STORE_PATH:
        return _STORE_PATH
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), STORE_FILENAME)


def _cap_from(data):
    """حد الدعوات من الملف، ولو مش متظبط بيرجع الحد الافتراضي."""
    value = _as_int((data.get("meta") or {}).get("invite_limit"), 0)
    return value if value > 0 else _INVITE_LIMIT


def invite_limit():
    """حد الدعوات الحالي (اللي الأدمن بيظبطه)."""
    return _cap_from(_snapshot())


def _read_id(values):
    for value in values:
        if value is None:
            continue
        text = str(value).strip().lstrip("@")
        if text and re.fullmatch(r"-?\d+", text):
            return int(text)
    return None


def admin_id():
    """آيدي الأدمن، أو None."""
    return _read_id((_ADMIN_ID, ADMIN_ID, os.environ.get(ADMIN_ID_ENV)))


def owner_id():
    """صاحب البوت. لو مش متظبط، الأدمن هو صاحبه."""
    return _read_id((_OWNER_ID, OWNER_ID, os.environ.get(OWNER_ID_ENV))) or admin_id()


def _is_admin(user_or_id):
    target = admin_id()
    if target is None:
        return False
    value = getattr(user_or_id, "id", user_or_id)
    try:
        return int(value) == target
    except (TypeError, ValueError):
        return False


def _is_exempt(user_id):
    """الأدمن وصاحب البوت مش بيتطلب منهم اشتراك."""
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return False
    return uid in {x for x in (admin_id(), owner_id()) if x is not None}


def contact_url():
    """لينك محادثة الأدمن، أو None."""
    username = str(ADMIN_USERNAME or "").strip().lstrip("@")
    return ("https://t.me/" + username) if username else None


# ══════════════════════════════════════════════════════════════════
#  أدوات صغيرة
# ══════════════════════════════════════════════════════════════════
def _header(title):
    """هيدر واحد لكل الشاشات: اسم القسم بالخط العريض + خط فاصل رفيع."""
    return "<b>%s</b>\n%s" % (title, SEP)


def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _fmt_date(value=None):
    """14-12-2026"""
    if not value:
        return datetime.now().strftime("%d-%m-%Y")
    try:
        return datetime.fromisoformat(str(value)).strftime("%d-%m-%Y")
    except (ValueError, TypeError):
        return str(value)[:10] or "—"


def _fmt_stamp(value):
    """14-12 00:46 للسجل"""
    try:
        return datetime.fromisoformat(str(value)).strftime("%d-%m %H:%M")
    except (ValueError, TypeError):
        return str(value)[:16]


def _copy(obj):
    return json.loads(json.dumps(obj, ensure_ascii=False))


def _as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_seconds(value):
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return 0


def _txt(value, default="—"):
    text = str(value if value is not None else "").strip()
    return html.escape(text) if text else default


@contextlib.contextmanager
def _file_lock():
    """قفل ملف عشان لو أكتر من عملية كتبت في نفس الوقت مفيش حاجة تضيع."""
    if fcntl is None:
        yield
        return
    handle = open(store_path() + ".lock", "a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()


@contextlib.contextmanager
def _guarded():
    with _LOCK:
        with _file_lock():
            yield


# ══════════════════════════════════════════════════════════════════
#  التخزين: users.json، كتابة آمنة (ملف مؤقت + استبدال + نسخة احتياطية)
# ══════════════════════════════════════════════════════════════════
def _blank_store():
    return {
        "version": VERSION,
        "meta": {
            "bot_username": None,
            "maintenance": False,
            "required_channels": None,
            "invite_limit": None,
        },
        "users": {},
        "referrals": {},
        "codes": {},
        "log": [],
    }


def _blank_user(uid):
    return {
        "id": int(uid),
        "first_name": "",
        "last_name": "",
        "username": None,
        "joined_at": _now_iso(),
        "tasks_done": 0,
        "attempts": STARTING_ATTEMPTS,
        "plan": None,
        "invited_by": None,
        "invites": [],
        "banned": False,
    }


def _read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _load():
    """قراءة الملف، ولو بايظ بنجيب النسخة الاحتياطية وبنسيب البايظ جنبه."""
    path = store_path()
    if not os.path.exists(path):
        return _blank_store()
    try:
        return _normalize(_read_json(path))
    except (ValueError, OSError):
        # بنشيل الملف البايظ الأول (بنحتفظ بيه بدل ما نمسحه) وبعدين نجيب الاحتياطي
        broken = path + ".corrupt-" + datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            os.replace(path, broken)
        except OSError:
            pass
        backup = path + ".bak"
        if os.path.exists(backup):
            try:
                recovered = _normalize(_read_json(backup))
            except (ValueError, OSError):
                recovered = None
            if recovered is not None:
                try:
                    _save(recovered)  # بنرجّع الملف الصحيح مكانه
                except OSError:
                    pass
                return recovered
        return _blank_store()


def _normalize(data):
    if not isinstance(data, dict):
        return _blank_store()
    for key in ("users", "referrals", "codes"):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    if not isinstance(data.get("log"), list):
        data["log"] = []
    if not isinstance(data.get("meta"), dict):
        data["meta"] = {}
    data["meta"].setdefault("bot_username", None)
    data["meta"].setdefault("maintenance", False)
    data["meta"].setdefault("required_channels", None)
    data["meta"].setdefault("invite_limit", None)
    data["version"] = VERSION
    return data


def _save(data):
    """نكتب في ملف مؤقت، flush + fsync، وبعدين نستبدل الأصلي في خطوة واحدة."""
    path = store_path()
    folder = os.path.dirname(path) or "."
    if not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    if os.path.exists(path):
        try:
            shutil.copyfile(path, path + ".bak")
        except OSError:
            pass
    os.replace(tmp, path)
    if fcntl is not None:
        try:
            folder_fd = os.open(folder, os.O_RDONLY)
            try:
                os.fsync(folder_fd)
            finally:
                os.close(folder_fd)
        except OSError:
            pass


def _snapshot():
    """قراءة سريعة آمنة (كوبي مستقل كل مرة)."""
    with _guarded():
        return _load()


def _append_log(data, actor, action, detail=None):
    log = data.get("log")
    if not isinstance(log, list):
        log = []
    log.append(
        {
            "at": _now_iso(),
            "actor": str(actor) if actor is not None else None,
            "action": action,
            "detail": (str(detail) if detail is not None else None),
        }
    )
    data["log"] = log[-LOG_LIMIT:]


def action_log(limit=15):
    """آخر العمليات، الأحدث الأول."""
    data = _snapshot()
    return [_copy(item) for item in list(data.get("log") or [])[-int(limit):][::-1]]


# ══════════════════════════════════════════════════════════════════
#  المستخدمين
# ══════════════════════════════════════════════════════════════════
def _get_or_create(data, uid, first_name=None, last_name=None, username=None):
    """بيرجع (السجل, هل هو جديد) وبيكمّل أي خانة ناقصة في السجلات القديمة."""
    uid = int(uid)
    key = str(uid)
    users = data["users"]
    record = users.get(key)
    if not isinstance(record, dict):
        record = _blank_user(uid)
        users[key] = record
        is_new = True
    else:
        is_new = False
    for field, default in _blank_user(uid).items():
        if field not in record or (field == "invites" and not isinstance(record.get(field), list)):
            record[field] = default
    record["id"] = uid
    if first_name is not None and (first_name or "").strip() != (record.get("first_name") or ""):
        record["first_name"] = (first_name or "").strip()
    if last_name is not None and (last_name or "").strip() != (record.get("last_name") or ""):
        record["last_name"] = (last_name or "").strip()
    if username is not None:
        clean = (username or "").strip().lstrip("@") or None
        if clean != (record.get("username") or None):
            record["username"] = clean
    return record, is_new


def _find(data, uid):
    record = data["users"].get(str(int(uid)))
    return record if isinstance(record, dict) else None


def get_user(user_id):
    """سجل المستخدم أو None."""
    record = _find(_snapshot(), user_id)
    return _copy(record) if record else None


def all_users():
    return [_copy(rec) for rec in _snapshot()["users"].values() if isinstance(rec, dict)]


def register_start(user_id, first_name="", last_name="", username=None, payload=None):
    """أول ما الشخص يفتح البوت: بيسجله (لو جديد) وبيحسب الدعوة لو جاي من لينك.

    الجديد بياخد STARTING_ATTEMPTS (محاولة واحدة)، وصاحب اللينك بياخد
    INVITE_REWARD عن كل واحد جديد، لحد حد الدعوات.

    بيرجع dict: {"is_new", "invited_by", "reward", "user"}
    """
    uid = int(user_id)
    inviter = parse_ref(payload)
    with _guarded():
        data = _load()
        record, is_new = _get_or_create(data, uid, first_name, last_name, username)
        credited = None
        reward = 0
        if is_new and inviter and inviter != uid and str(uid) not in data["referrals"]:
            inviter_record, _ = _get_or_create(data, inviter)
            cap = _cap_from(data)
            invites = [x for x in (inviter_record.get("invites") or []) if str(x).lstrip("-").isdigit()]
            data["referrals"][str(uid)] = {"inviter": inviter, "at": _now_iso()}
            record["invited_by"] = inviter
            credited = inviter
            if len(invites) < cap:
                invites.append(uid)
                inviter_record["invites"] = invites
                inviter_record["attempts"] = _as_int(inviter_record.get("attempts")) + INVITE_REWARD
                reward = INVITE_REWARD
                _append_log(data, inviter, "referral", str(uid))
        _save(data)
        return {
            "is_new": is_new,
            "invited_by": credited,
            "reward": reward,
            "user": _copy(record),
        }


def touch_user(user_id, first_name=None, last_name=None, username=None):
    """تحديث الاسم/اليوزر من تيليجرام من غير ما يلمس حاجة تانية."""
    with _guarded():
        data = _load()
        record, _ = _get_or_create(data, user_id, first_name, last_name, username)
        _save(data)
        return _copy(record)


def set_plan(user_id, plan):
    """اسم اشتراكه، أو None. الشاشة بتعرض «—» لو فاضي."""
    with _guarded():
        data = _load()
        record, _ = _get_or_create(data, user_id)
        record["plan"] = (plan or "").strip() or None
        _save(data)
        return record["plan"]


# ══════════════════════════════════════════════════════════════════
#  رصيد المحاولات
# ══════════════════════════════════════════════════════════════════
def attempts_balance(user_id):
    """رصيد المحاولات المتاح."""
    record = _find(_snapshot(), user_id) or {}
    return _as_int(record.get("attempts"))


def bump_attempt(user_id, amount=1):
    """بيزوّد رصيد المحاولات (زي الكود أو هدية من الأدمن). بترجع الرصيد الجديد."""
    with _guarded():
        data = _load()
        record, _ = _get_or_create(data, user_id)
        record["attempts"] = _as_int(record.get("attempts")) + max(1, _as_int(amount, 1))
        _save(data)
        return record["attempts"]


add_attempts = bump_attempt


def spend_attempt(user_id):
    """بيخصم محاولة واحدة قبل أي عملية حل.

    بترجع True لو اتخصمت، و False لو الرصيد صفر أو الحساب محظور أو في صيانة.
    """
    uid = int(user_id)
    with _guarded():
        data = _load()
        if data["meta"].get("maintenance") and not _is_admin(uid):
            return False
        record = _find(data, uid)
        if not record or record.get("banned"):
            return False
        if _as_int(record.get("attempts")) <= 0:
            return False
        record["attempts"] = _as_int(record["attempts"]) - 1
        _save(data)
        return True


def bump_task_done(user_id, amount=1):
    """مهمة خلصت بنجاح. بترجع العدد الجديد."""
    with _guarded():
        data = _load()
        record, _ = _get_or_create(data, user_id)
        record["tasks_done"] = _as_int(record.get("tasks_done")) + max(1, _as_int(amount, 1))
        _save(data)
        return record["tasks_done"]


def counters(user_id):
    """{"tasks_done": n, "attempts": n}"""
    record = get_user(user_id) or {}
    return {
        "tasks_done": _as_int(record.get("tasks_done")),
        "attempts": _as_int(record.get("attempts")),
    }


def is_banned(user_id):
    record = _find(_snapshot(), user_id)
    return bool(record and record.get("banned"))


def set_ban(user_id, banned, actor=None):
    """حظر أو فك حظر. بترجع الحالة الجديدة."""
    uid = int(user_id)
    with _guarded():
        data = _load()
        record, _ = _get_or_create(data, uid)
        record["banned"] = bool(banned)
        _append_log(data, actor, "ban" if banned else "unban", str(uid))
        _save(data)
        return record["banned"]


def maintenance_on():
    return bool(_snapshot()["meta"].get("maintenance"))


def set_maintenance(enabled, actor=None):
    """تشغيل/إيقاف وضع الصيانة."""
    with _guarded():
        data = _load()
        data["meta"]["maintenance"] = bool(enabled)
        _append_log(data, actor, "maintenance_on" if enabled else "maintenance_off")
        _save(data)
        return data["meta"]["maintenance"]


def set_invite_limit(limit, actor=None):
    """تغيير حد الدعوات. بيرجع (نجح؟, رسالة)."""
    value = _as_int(limit, 0)
    if value < 1:
        return False, "ابعت رقم من 1 وطالع."
    with _guarded():
        data = _load()
        data["meta"]["invite_limit"] = value
        _append_log(data, actor, "invite_limit", str(value))
        _save(data)
    return True, "حد الدعوات بقى %s." % value


def _blocked_line(user_id):
    """السطر اللي بيتبعت بدل الشغل، أو None لو مفيش مانع."""
    if _is_admin(user_id):
        return None
    data = _snapshot()
    if data["meta"].get("maintenance"):
        return MAINTENANCE_TEXT
    record = _find(data, user_id)
    if record and record.get("banned"):
        return BANNED_TEXT
    return None


# ══════════════════════════════════════════════════════════════════
#  بوابة الاشتراك الإجباري
# ══════════════════════════════════════════════════════════════════
def _channel_entry(raw):
    """بيحوّل أي حاجة (يوزر أو آيدي) لشكل موحّد."""
    if isinstance(raw, dict):
        key = str(raw.get("id") or "").strip()
        return {
            "id": key,
            "title": (str(raw.get("title") or "").strip() or None),
            "link": (str(raw.get("link") or "").strip() or None),
        }
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith("@") or re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,}", text):
        username = text.lstrip("@")
        return {"id": "@" + username, "title": "@" + username, "link": "https://t.me/" + username}
    if re.fullmatch(r"-?\d+", text):
        return {"id": text, "title": text, "link": None}
    return None


def required_channels():
    """قنوات الاشتراك المطلوبة (قايمة من dict فيه id وtitle وlink)."""
    with _guarded():
        data = _load()
        stored = data["meta"].get("required_channels")
        if stored is None:
            seeded = [c for c in (_channel_entry(x) for x in (REQUIRED_CHANNELS or [])) if c]
            data["meta"]["required_channels"] = seeded
            _save(data)
            return _copy(seeded)
        if not isinstance(stored, list):
            return []
        return [_copy(c) for c in (_channel_entry(x) for x in stored) if c]


def add_channel(spec, bot=None, actor=None):
    """إضافة قناة للاشتراك. بترجع (نجح؟, رسالة عربي, القناة)."""
    raw = str(spec or "").strip()
    if not raw:
        return False, "ابعت يوزر القناة أو آيديها.", None
    entry = _channel_entry(raw)
    if not entry:
        return False, "ابعت يوزر زي @kero_news أو آيدي القناة.", None
    if entry["link"] is None:
        target = bot or _BOT
        if target is None:
            return False, "الآيدي محتاج البوت شغال عشان أجيب لينك القناة.", None
        try:
            chat = target.get_chat(int(entry["id"]))
        except Exception:
            return False, "مش عارف أوصل للقناة دي، ضيف البوت أدمن فيها وجرّب تاني.", None
        username = (getattr(chat, "username", "") or "").strip()
        entry["title"] = (getattr(chat, "title", None) or entry["title"] or entry["id"])
        entry["link"] = ("https://t.me/" + username) if username else (getattr(chat, "invite_link", None) or None)
        if not entry["link"]:
            return False, "القناة دي مفيهاش لينك، اعمل لينك دعوة لها الأول وجرّب تاني.", None
    with _guarded():
        data = _load()
        channels = [_channel_entry(c) for c in (data["meta"].get("required_channels") or [])]
        channels = [c for c in channels if c]
        if any(c["id"] == entry["id"] for c in channels):
            return False, "القناة دي متضافة أصلاً.", entry
        channels.append(entry)
        data["meta"]["required_channels"] = channels
        _append_log(data, actor, "channel_add", entry["id"])
        _save(data)
    return True, "اتضافت: %s" % (entry.get("title") or entry["id"]), entry


def remove_channel(index, actor=None):
    """حذف قناة بالرقم اللي في اللستة (يبدأ من 1)."""
    with _guarded():
        data = _load()
        channels = [_channel_entry(c) for c in (data["meta"].get("required_channels") or [])]
        channels = [c for c in channels if c]
        position = _as_int(index) - 1
        if position < 0 or position >= len(channels):
            return False
        removed = channels.pop(position)
        data["meta"]["required_channels"] = channels
        _append_log(data, actor, "channel_del", removed["id"])
        _save(data)
    return True


def _member_state(bot, chat_id, user_id):
    """True مشترك، False مش مشترك، None مش قادر أتأكد."""
    try:
        member = bot.get_chat_member(chat_id, user_id)
    except Exception:
        return None
    status = str(getattr(member, "status", "") or "").strip().lower()
    if status in ("member", "administrator", "creator"):
        return True
    if status == "restricted":
        return bool(getattr(member, "is_member", False))
    if status in ("left", "kicked"):
        return False
    return False


def join_text(channels, unsure=False):
    lines = [_header("🔒 لازم تشترك الأول"), "علشان البوت يشتغل، اشترك في:"]
    for channel in channels:
        lines.append("• %s" % _txt(channel.get("title") or channel.get("id"), "قناة"))
    lines.append("بعد ما تشترك اضغط «✅ تحققت».")
    if unsure:
        lines.append("ولو لسه بيمنعك، ابعت للأدمن.")
    return "\n".join(lines)


def join_keyboard(channels):
    kb = InlineKeyboardMarkup()
    for channel in channels:
        if channel.get("link"):
            kb.row(InlineKeyboardButton("📣 %s" % str(channel.get("title") or "القناة")[:24], url=channel["link"]))
    kb.row(InlineKeyboardButton("✅ تحققت", callback_data="acc_check"))
    if contact_url():
        kb.row(InlineKeyboardButton("📞 تواصل مع الأدمن", url=contact_url()))
    return kb


def must_join(user_id, bot=None):
    """بوابة المرور. None لو المستخدم عدّى، أو dict فيه شاشة الاشتراك.

    الأدمن وصاحب البوت بيمرّوا على طول. ولو الفحص نفسه فشل، مش بندّي حد
    يعدّي ومش بنقوله إنه مش مشترك، بنعرضله الشاشة وفيها «✅ تحققت».
    """
    uid = int(user_id)
    if _is_exempt(uid):
        return None
    channels = required_channels()
    if not channels:
        return None
    target = bot or _BOT
    if target is None:
        return {"text": join_text(channels, unsure=True), "markup": join_keyboard(channels), "unsure": True}
    missing, unsure = [], False
    for channel in channels:
        state = _member_state(target, channel["id"], uid)
        if state is True:
            continue
        if state is False:
            missing.append(channel)
        else:
            unsure = True
    if not missing and not unsure:
        return None
    shown = missing or channels
    return {
        "text": join_text(shown, unsure=unsure),
        "markup": join_keyboard(shown),
        "unsure": unsure,
        "missing": [c["id"] for c in missing],
    }


def enforce_join(bot, user_id, chat_id):
    """سطر واحد في بوتك: بيبعت شاشة الاشتراك ويرجع False لو لسه مشتركش."""
    block = must_join(user_id, bot)
    if not block:
        return True
    try:
        bot.send_message(chat_id, block["text"], reply_markup=block["markup"])
    except Exception:
        pass
    return False


# ══════════════════════════════════════════════════════════════════
#  الأكواد
# ══════════════════════════════════════════════════════════════════
def _new_code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(raw):
    """تنضيف الكود: مسافات وشرطات بتتشال والحروف بتتكبر."""
    return re.sub(r"[\s\-_]+", "", str(raw or "")).upper()


def create_code(attempts=1, label=None, created_by=None):
    """كود جديد بيدّي عدد محاولات. بيرجع السجل أو None."""
    gain = max(1, _as_int(attempts, 1))
    with _guarded():
        data = _load()
        for _ in range(200):
            code = _new_code()
            if code not in data["codes"]:
                break
        else:
            return None
        record = {
            "code": code,
            "attempts": gain,
            "label": (label or "").strip() or None,
            "created_at": _now_iso(),
            "created_by": created_by,
            "used_by": None,
            "used_at": None,
            "cancelled": False,
        }
        data["codes"][code] = record
        _append_log(data, created_by, "code_create", "%s (%s محاولة)" % (code, gain))
        _save(data)
        return _copy(record)


def redeem_code(user_id, raw_code):
    """تفعيل كود. بيرجع (نجح؟, رسالة عربي جاهزة للعرض)."""
    code = normalize_code(raw_code)
    uid = int(user_id)
    if len(code) < 4:
        return False, "الكود مش شكله صح، ابعت الحروف والأرقام بس."
    with _guarded():
        data = _load()
        if data["meta"].get("maintenance") and not _is_admin(uid):
            return False, MAINTENANCE_TEXT
        record, _ = _get_or_create(data, uid)
        if record.get("banned"):
            return False, BANNED_TEXT
        entry = data["codes"].get(code)
        if not isinstance(entry, dict):
            return False, "الكود ده مش موجود، راجع الحروف وجرّب تاني."
        if entry.get("cancelled"):
            return False, "الكود ده ملغي."
        if entry.get("used_by"):
            if _as_int(entry.get("used_by")) == uid:
                return False, "انت استخدمت الكود ده قبل كده."
            return False, "الكود ده اتستخدم خلاص."
        entry["used_by"] = uid
        entry["used_at"] = _now_iso()
        gain = max(1, _as_int(entry.get("attempts"), 1))
        record["attempts"] = _as_int(record.get("attempts")) + gain
        _append_log(data, uid, "code_redeem", "%s (+%s)" % (code, gain))
        _save(data)
        balance = record["attempts"]
    return True, "✅ الكود اتفعّل، اتضاف لك %s محاولة.\nرصيدك دلوقتي: %s" % (gain, balance)


def cancel_code(code, actor=None):
    """إلغاء كود مش مستخدم. بترجع True لو اتلغى."""
    key = normalize_code(code)
    with _guarded():
        data = _load()
        entry = data["codes"].get(key)
        if not isinstance(entry, dict) or entry.get("used_by") or entry.get("cancelled"):
            return False
        entry["cancelled"] = True
        _append_log(data, actor, "code_cancel", key)
        _save(data)
        return True


def list_codes():
    """كل الأكواد، الأحدث الأول."""
    codes = [c for c in _snapshot()["codes"].values() if isinstance(c, dict)]
    codes.sort(key=lambda c: str(c.get("created_at") or ""), reverse=True)
    return [_copy(c) for c in codes]


def code_status(entry):
    if entry.get("cancelled"):
        return "ملغي"
    if entry.get("used_by"):
        return "مستخدم"
    return "متاح"


# ══════════════════════════════════════════════════════════════════
#  الإحالات
# ══════════════════════════════════════════════════════════════════
def start_payload(text):
    """من «/start ref_123» بيرجع «ref_123»."""
    if not text:
        return None
    parts = str(text).strip().split()
    if len(parts) < 2:
        return None
    return parts[1].strip() or None


def parse_ref(payload):
    """من «ref_123» بيرجع 123، وأي حاجة تانية None."""
    if not payload:
        return None
    text = str(payload).strip()
    if not text.lower().startswith("ref_"):
        return None
    number = text[4:].strip()
    if not number.isdigit():
        return None
    inviter = int(number)
    return inviter if inviter > 0 else None


def invite_stats(user_id):
    """حساب الدعوات: الرصيد، اللي اتستخدم، الحد، والباقي."""
    record = get_user(user_id) or {}
    cap = invite_limit()
    used = len(list(record.get("invites") or []))
    return {
        "attempts": _as_int(record.get("attempts")),
        "invited": used,
        "counted": min(used, cap),
        "limit": cap,
        "remaining": max(0, cap - used),
    }


def invited_by(user_id):
    record = get_user(user_id) or {}
    value = record.get("invited_by")
    return _as_int(value) if value else None


def invite_link(user_id, bot_username=None):
    if not bot_username:
        return None
    return "https://t.me/%s?start=ref_%s" % (
        str(bot_username).lstrip("@").strip(),
        int(user_id),
    )


def share_url(link, text="جرّب البوت ده 👇"):
    return "https://t.me/share/url?url=%s&text=%s" % (
        quote(link or "", safe=""),
        quote(text or "", safe=""),
    )


def bot_username(bot=None, refresh=False):
    """اسم البوت من تيليجرام نفسه، وبيتحفظ عشان مانسألش كل مرة."""
    if not refresh:
        cached = (_snapshot()["meta"] or {}).get("bot_username")
        if cached:
            return cached
    target = bot or _BOT
    if target is None:
        return None
    try:
        me = target.get_me()
        username = (getattr(me, "username", "") or "").strip().lstrip("@")
    except Exception:
        return None
    if username:
        with _guarded():
            data = _load()
            data["meta"]["bot_username"] = username
            _save(data)
    return username or None


# ══════════════════════════════════════════════════════════════════
#  شاشات المستخدم (قايمة من مستويين)
# ══════════════════════════════════════════════════════════════════
def menu_text():
    return _header("🏠 القائمة الرئيسية") + "\nاختار القسم اللي محتاجه:"


def menu_keyboard():
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("🧩 المنصات", callback_data="acc_scr_platforms"),
        InlineKeyboardButton("🌐 الخدمات", callback_data="acc_scr_services"),
    )
    kb.row(
        InlineKeyboardButton("👤 حسابي", callback_data="acc_scr_account"),
        InlineKeyboardButton("🎁 دعوة الأصدقاء", callback_data="acc_scr_invite"),
    )
    kb.row(
        InlineKeyboardButton("📖 طريقة الاستخدام", callback_data="acc_scr_help"),
        InlineKeyboardButton("👨‍💻 المطور", callback_data="acc_scr_dev"),
    )
    return kb


WELCOME_TEXT = "👋 <b>مرحباً بك!</b>\nيمكنك الآن استخدام البوت."


def welcome_text():
    """ترحيب قصير أول مرة بس، من غير أي حاجة زيادة."""
    return WELCOME_TEXT


# بانر اختياري: لو ملف banner.png موجود جانب الملف ده، بيتبعت فوق الترحيب
BANNER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "banner.png")


def send_welcome(bot, chat_id, markup=None):
    """بيبعت الترحيب بإيفكت القلوب، ولو الأيفكت مش مدعوم بيبعته عادي."""
    text = welcome_text()
    keyboard = markup if markup is not None else menu_keyboard()
    if os.path.isfile(BANNER_PATH):
        try:
            with open(BANNER_PATH, "rb") as photo:
                return bot.send_photo(chat_id, photo, caption=text,
                                      reply_markup=keyboard, parse_mode="HTML")
        except Exception:
            pass
    try:
        return bot.send_message(chat_id, text, reply_markup=keyboard, effect_id=EFFECT_HEARTS)
    except Exception:
        pass
    try:
        return bot.send_message(chat_id, text, reply_markup=keyboard)
    except Exception:
        return None


def _items_keyboard(items):
    kb = InlineKeyboardMarkup()
    row = []
    for emoji, label, target in items:
        data = "acc_soon" if not target else str(target)
        row.append(InlineKeyboardButton("%s %s" % (emoji, label), callback_data=data))
        if len(row) == 2:
            kb.row(*row)
            row = []
    if row:
        kb.row(*row)
    kb.row(_home_row())
    return kb


def platforms_text():
    if not PLATFORMS:
        return _header("🧩 المنصات") + "\nمفيش منصات متظبطة لسه."
    return _header("🧩 المنصات") + "\nاختار المنصة اللي عايز تحلها:"


def platforms_keyboard():
    kb = _items_keyboard(PLATFORMS)
    if not PLATFORMS:
        kb = InlineKeyboardMarkup().row(_home_row())
    return kb


def services_text():
    if not SERVICES:
        return _header("🌐 الخدمات") + "\nمفيش خدمات متظبطة لسه."
    return _header("🌐 الخدمات") + "\nاختار الخدمة اللي محتاجها:"


def services_keyboard():
    kb = _items_keyboard(SERVICES)
    if not SERVICES:
        kb = InlineKeyboardMarkup().row(_home_row())
    return kb


def help_keyboard():
    return InlineKeyboardMarkup().row(_home_row())


def dev_keyboard():
    return InlineKeyboardMarkup().row(_home_row())


def list_plans():
    """الباقات اللي الأدمن ضافها (اسم، محاولات، سعر). فاضية = مفيش باقات."""
    plans = (_snapshot()["meta"] or {}).get("plans") or []
    return [p for p in plans if isinstance(p, dict)]


def _new_plan_id(plans):
    used = {str(p.get("id")) for p in plans}
    number = 1
    while str(number) in used:
        number += 1
    return str(number)


def parse_plan_line(text):
    """«الاسم | المحاولات | السعر» -> (اسم, محاولات, سعر) أو None."""
    parts = [part.strip() for part in str(text or "").split("|")]
    if len(parts) < 3:
        parts = [part.strip() for part in str(text or "").split(",")]
    if len(parts) < 3:
        return None
    name, attempts, price = parts[0], parts[1], " | ".join(parts[2:]).strip()
    if not name or not price:
        return None
    attempts_value = _as_int(attempts)
    if attempts_value <= 0:
        return None
    return name[:60], attempts_value, price[:40]


def add_plan(name, attempts, price, actor=None):
    with _guarded():
        data = _load()
        plans = [p for p in (data["meta"].get("plans") or []) if isinstance(p, dict)]
        entry = {"id": _new_plan_id(plans), "name": name, "attempts": _as_int(attempts), "price": price}
        plans.append(entry)
        data["meta"]["plans"] = plans
        _append_log(data, actor, "plan_add", "%s | %s | %s" % (name, attempts, price))
        _save(data)
        return entry


def update_plan(plan_id, name=None, attempts=None, price=None, actor=None):
    with _guarded():
        data = _load()
        plans = [p for p in (data["meta"].get("plans") or []) if isinstance(p, dict)]
        for entry in plans:
            if str(entry.get("id")) != str(plan_id):
                continue
            if name:
                entry["name"] = name
            if attempts:
                entry["attempts"] = _as_int(attempts)
            if price:
                entry["price"] = price
            data["meta"]["plans"] = plans
            _append_log(data, actor, "plan_edit", "%s | %s | %s" % (entry.get("name"), entry.get("attempts"), entry.get("price")))
            _save(data)
            return entry
        return None


def delete_plan(plan_id, actor=None):
    with _guarded():
        data = _load()
        plans = [p for p in (data["meta"].get("plans") or []) if isinstance(p, dict)]
        left = [p for p in plans if str(p.get("id")) != str(plan_id)]
        if len(left) == len(plans):
            return False
        data["meta"]["plans"] = left
        _append_log(data, actor, "plan_del", str(plan_id))
        _save(data)
        return True


def next_run_no(user_id):
    """رقم البند لكارت الإثبات: عدّاد لكل مستخدم، محفوظ في نفس الملف المتزامن."""
    uid = int(user_id)
    with _guarded():
        data = _load()
        record, _ = _get_or_create(data, uid)
        number = _as_int(record.get("proof_no")) + 1
        record["proof_no"] = number
        _save(data)
        return number


def plans_admin_text():
    plans = list_plans()
    if not plans:
        return (_header("💎 الباقات") + "\nمفيش باقات مضافة.\n" + SEP
                + "\nابعت: الاسم | عدد المحاولات | السعر\nزي: باقة شهر | 30 | 50 جنيه")
    lines = [_header("💎 الباقات") + "\nدوس على باقة تعدّلها أو تمسحها:"]
    for entry in plans:
        lines.append("• <b>%s</b> — %s محاولة — %s" % (
            html.escape(str(entry.get("name"))), _as_int(entry.get("attempts")),
            html.escape(str(entry.get("price")))))
    lines.append(SEP + "\nلإضافة باقة: الاسم | عدد المحاولات | السعر")
    return "\n".join(lines)


def plans_admin_keyboard():
    kb = InlineKeyboardMarkup()
    for entry in list_plans():
        kb.row(
            InlineKeyboardButton("✏️ %s" % str(entry.get("name"))[:20],
                                 callback_data="kpanel_planedit_%s" % entry.get("id")),
            InlineKeyboardButton("🗑 مسح",
                                 callback_data="kpanel_plandel_%s" % entry.get("id")),
        )
    kb.row(InlineKeyboardButton("➕ إضافة باقة", callback_data="kpanel_planadd"))
    kb.row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home"))
    return kb


def plans_text():
    plans = list_plans()
    if not plans:
        return (
            _header("💎 الاشتراك والباقات")
            + "\nمفيش باقات متاحة دلوقتي.\n"
            + SEP
            + "\nتقدر تفعّل كود من «🎟 تفعيل كود» أو تعزم صاحبك من «🎁 دعوة الأصدقاء»."
        )
    lines = [_header("💎 الاشتراك والباقات"), "الباقات المتاحة دلوقتي:"]
    for entry in plans:
        lines.append("• <b>%s</b> — %s محاولة — %s" % (
            html.escape(str(entry.get("name"))), _as_int(entry.get("attempts")),
            html.escape(str(entry.get("price")))))
    lines.append(SEP + "\nلشراء باقة كلّم الأدمن.")
    return "\n".join(lines)


def plans_keyboard():
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("🎟 تفعيل كود", callback_data="acc_code"),
        InlineKeyboardButton("🎁 دعوة الأصدقاء", callback_data="acc_scr_invite"),
    )
    kb.row(_contact_button())
    kb.row(_home_row())
    return kb


def account_text(record):
    uid = _as_int(record.get("id"))
    name = " ".join(part for part in (record.get("first_name"), record.get("last_name")) if part).strip() or "—"
    username = (record.get("username") or "").strip()
    plan = (record.get("plan") or "").strip() or "—"
    return (
        _header("👤 حسابي")
        + "\nالاسم: <b>%s</b>\nاليوزر: %s\nالآيدي: <code>%s</code>\nعضو معانا من: <b>%s</b>\n%s\n"
        "✅ المهام المنجزة: <b>%s</b>\n💎 الاشتراك: <b>%s</b>\n🔁 المحاولات: <b>%s</b>"
        % (
            html.escape(name),
            ("@" + html.escape(username)) if username else "مفيش",
            uid,
            _fmt_date(record.get("joined_at")),
            SEP,
            _as_int(record.get("tasks_done")),
            html.escape(plan),
            _as_int(record.get("attempts")),
        )
    )


def invite_text(record, link, cap=None):
    limit_value = cap if cap else invite_limit()
    used = len(list(record.get("invites") or []))
    remaining = max(0, limit_value - used)
    body = (
        "لينك الدعوة بتاعك:\n<code>%s</code>\nكل واحد جديد يفتحه بيجيبلك محاولة." % html.escape(link)
        if link
        else "لينك الدعوة هيظهر بعد أول اتصال بتيليجرام، جرّب تاني بعد شوية."
    )
    return (
        _header("🎁 دعوة الأصدقاء")
        + "\n🔁 المحاولات: <b>%s</b>\n✅ الدعوات: <b>%s من %s</b>\n🎯 المتبقي: <b>%s</b>\n%s\n%s"
        % (
            _as_int(record.get("attempts")),
            min(used, limit_value),
            limit_value,
            remaining,
            SEP,
            body,
        )
    )


def developer_text():
    lines = [x for x in (str(DEVELOPER_NAME or "").strip(), str(DEVELOPER_USERNAME or "").strip()) if x]
    body = "\n".join(html.escape(x) for x in lines) if lines else "—"
    return _header("👨‍💻 المطور") + "\n" + body


def _copy_button(label, value, callback_data):
    """زر بينسخ النص لو تيليجرام بيدعمها، وإلا بيرجع لزرار عادي."""
    try:
        return InlineKeyboardButton(label, copy_text={"text": str(value)})
    except TypeError:
        return InlineKeyboardButton(label, callback_data=callback_data)


def _home_row():
    return InlineKeyboardButton("🏠 الرئيسية", callback_data=_HOME_CALLBACK)


def _contact_button():
    url = contact_url()
    if url:
        return InlineKeyboardButton("📞 تواصل مع الأدمن", url=url)
    return InlineKeyboardButton("📞 تواصل مع الأدمن", callback_data="acc_admin")


def account_keyboard(user_id):
    kb = InlineKeyboardMarkup()
    kb.row(
        _copy_button("📋 نسخ الايدي", int(user_id), COPY_ID_CALLBACK),
        InlineKeyboardButton("🎟 تفعيل كود", callback_data="acc_code"),
    )
    kb.row(
        InlineKeyboardButton("🎁 دعوة الأصدقاء", callback_data="acc_scr_invite"),
        InlineKeyboardButton("💎 الاشتراك والباقات", callback_data=_PLANS_CALLBACK),
    )
    kb.row(_contact_button())
    kb.row(
        InlineKeyboardButton("📖 طريقة الاستخدام", callback_data="acc_scr_help"),
        InlineKeyboardButton("👨‍💻 المطور", callback_data="acc_scr_dev"),
    )
    kb.row(_home_row())
    return kb


def invite_keyboard(link):
    kb = InlineKeyboardMarkup()
    if link:
        kb.row(
            _copy_button("🔗 نسخ الرابط", link, COPY_LINK_CALLBACK),
            InlineKeyboardButton("↗️ مشاركة الرابط", url=share_url(link)),
        )
    kb.row(_home_row())
    return kb


def account_page(user_id, tg_user=None):
    """(نص حسابي, الأزرار)، وبيحدّث الاسم من تيليجرام لو اتبعت."""
    uid = int(user_id)
    with _guarded():
        data = _load()
        if tg_user is None:
            record, _ = _get_or_create(data, uid)
        else:
            record, _ = _get_or_create(
                data,
                uid,
                getattr(tg_user, "first_name", None),
                getattr(tg_user, "last_name", None),
                getattr(tg_user, "username", None),
            )
        _save(data)
        snapshot = _copy(record)
    return account_text(snapshot), account_keyboard(uid)


def invite_page(user_id, bot_name=None):
    """(نص الدعوة, الأزرار)."""
    uid = int(user_id)
    with _guarded():
        data = _load()
        record, _ = _get_or_create(data, uid)
        _save(data)
        snapshot = _copy(record)
        cached_name = (data["meta"] or {}).get("bot_username")
        cap = _cap_from(data)
    name = bot_name or cached_name or bot_username()
    link = invite_link(uid, name)
    return invite_text(snapshot, link, cap), invite_keyboard(link)


def screen(key, user_id=None, tg_user=None):
    """أي شاشة من القايمة بالاسم: home / platforms / services / account / invite / help / dev."""
    key = str(key or "home")
    if key == "platforms":
        return platforms_text(), platforms_keyboard()
    if key == "services":
        return services_text(), services_keyboard()
    if key == "account" and user_id is not None:
        return account_page(user_id, tg_user)
    if key == "invite" and user_id is not None:
        return invite_page(user_id, bot_username())
    if key == "help":
        return HELP_TEXT, help_keyboard()
    if key == "dev":
        return developer_text(), dev_keyboard()
    if key == "plans":
        return plans_text(), plans_keyboard()
    return menu_text(), menu_keyboard()


# ══════════════════════════════════════════════════════════════════
#  كارت الإثبات
# ══════════════════════════════════════════════════════════════════
def proofs_channel():
    """آيدي قناة الإثباتات، أو None لو مش متظبطة.

    اللي الأدمن بيحفظه من البوت بيكسب على اللي جاي من متغيرات البيئة.
    """
    try:
        stored = (_snapshot()["meta"] or {}).get("proofs_channel")
    except Exception:
        stored = None
    for value in (stored, _PROOFS_CHANNEL, PROOFS_CHANNEL_ID, os.environ.get(PROOFS_CHANNEL_ENV)):
        if value is None:
            continue
        text = str(value).strip()
        if not text:
            continue
        return int(text) if re.fullmatch(r"-?\d+", text) else text
    return None


def set_proofs_channel(value, bot=None, actor=None):
    """بيحفظ قناة الإثباتات بعد ما يجرّب يبعتلها رسالة.

    بيرجع (ok, رسالة). لو البوت مش قادر يبعت، مفيش حفظ ومفيش تخمين.
    """
    global _PROOFS_CHANNEL
    entry = _channel_entry(value)
    if not entry or not entry.get("id"):
        return False, "اكتب يوزر القناة (@name) أو الآيدي الرقمي."
    channel = entry["id"]
    target = bot or _BOT
    if target is None:
        return False, "مفيش بوت شغال دلوقتي."
    try:
        target.send_message(channel, "\U0001F3C6 قناة الإثباتات اتظبطت \u2705 (رسالة تجربة)")
    except Exception as exc:      # noqa: BLE001
        return False, ("مش قادر أبعت للقناة دي (%s).\nاتأكد إن البوت أدمن فيها وإن الاسم صح."
                       % str(exc)[:120])
    with _guarded():
        data = _load()
        data["meta"]["proofs_channel"] = channel
        _append_log(data, actor, "proofs_channel", channel)
        _save(data)
    _PROOFS_CHANNEL = channel
    return True, "\u2705 قناة الإثباتات بقت <code>%s</code>" % html.escape(channel)


def proof_text(task_no, platform, student_name, student_id, done, total_questions, correct, seconds):
    """نص الكارت اللي بيتبعت للقناة. نص عادي، مفيش تنسيق."""
    number = _as_int(task_no)
    platform_value = _txt(platform)
    return (
        "🏆 New Proof\n"
        + SEP
        + "\n📌 البند: %s\n"
        "🗂 البيانات: المهمة %s | %s\n"
        "👤 الطالب: %s | %s\n"
        "🎓 المنصة: %s\n"
        "✅ الاختبارات المنجزة: %s/%s\n"
        "❓ عدد الأسئلة: %s | ✔️ الإجابات الصحيحة: %s\n"
        "⏱ الوقت: %s ثانية\n"
        "📅 التاريخ: %s"
        % (
            number if number else "—",
            number if number else "—",
            platform_value,
            _txt(student_name),
            _txt(student_id),
            platform_value,
            _as_int(done),
            _as_int(total_questions),
            _as_int(total_questions),
            _as_int(correct),
            _as_seconds(seconds),
            _fmt_date(),
        )
    )


def post_proof(task_no, platform, student_name, student_id, done, total_questions, correct, seconds, bot=None):
    """بعد ما العملية تخلص: بينشر الكارت في قناة الإثباتات.

    لو مفيش قناة متظبطة بيرجع None وخلاص، من غير أي رسالة ولا خطأ.
    """
    channel = proofs_channel()
    if not channel:
        return None
    target = bot or _BOT
    if target is None:
        return None
    text = proof_text(task_no, platform, student_name, student_id, done, total_questions, correct, seconds)
    try:
        return target.send_message(channel, text, disable_web_page_preview=True)
    except Exception as exc:
        print("⚠️ كارت الإثبات ماتبعتش للقناة:", exc)
        return None


# ══════════════════════════════════════════════════════════════════
#  لوحة الأدمن: نصوص وأزرار
# ══════════════════════════════════════════════════════════════════
def panel_text():
    data = _snapshot()
    users = [u for u in data["users"].values() if isinstance(u, dict)]
    codes = [c for c in data["codes"].values() if isinstance(c, dict)]
    available = [c for c in codes if code_status(c) == "متاح"]
    channels = [_channel_entry(c) for c in (data["meta"].get("required_channels") or [])]
    channels = [c for c in channels if c]
    return (
        _header("👑 لوحة التحكم")
        + "\n👥 المستخدمين: <b>%s</b>\n🚫 المحظورين: <b>%s</b>\n"
        "🎟 أكواد متاحة: <b>%s</b> من %s\n📣 قنوات الاشتراك: <b>%s</b>\n"
        "🏆 قناة الإثباتات: <b>%s</b>\n"
        "🎯 حد الدعوات: <b>%s</b>\n🛠 الصيانة: <b>%s</b>"
        % (
            len(users),
            sum(1 for u in users if u.get("banned")),
            len(available),
            len(codes),
            len(channels),
            "متظبطة" if proofs_channel() else "مش متظبطة",
            _cap_from(data),
            "شغالة" if data["meta"].get("maintenance") else "مقفولة",
        )
    )


def panel_keyboard():
    maintenance = maintenance_on()
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("🎟 الأكواد", callback_data="kpanel_codes"),
        InlineKeyboardButton("➕ كود جديد", callback_data="kpanel_newcode"),
    )
    kb.row(InlineKeyboardButton("📢 رسالة للكل", callback_data="kpanel_cast"))
    kb.row(
        InlineKeyboardButton("📣 قنوات الاشتراك", callback_data="kpanel_channels"),
        InlineKeyboardButton("🎯 حد الدعوات", callback_data="kpanel_ilimit"),
    )
    kb.row(
        InlineKeyboardButton(
            "🛠 الصيانة: إيقاف" if maintenance else "🛠 الصيانة: تشغيل",
            callback_data="kpanel_maint",
        )
    )
    kb.row(
        InlineKeyboardButton("👥 المستخدمين", callback_data="kpanel_users_0"),
        InlineKeyboardButton("📝 السجل", callback_data="kpanel_log"),
    )
    kb.row(InlineKeyboardButton("💎 الباقات", callback_data="kpanel_plans"))
    kb.row(InlineKeyboardButton("🏆 قناة الإثباتات", callback_data="kpanel_proofs"))
    kb.row(InlineKeyboardButton("🎁 منح محاولات لمستخدم", callback_data="kpanel_give"))
    return kb


def codes_text():
    codes = list_codes()
    if not codes:
        return _header("🎟 الأكواد") + "\nمفيش أكواد لسه."
    lines = [_header("🎟 الأكواد")]
    for entry in codes[:20]:
        label = (" | " + _txt(entry.get("label"), "")) if entry.get("label") else ""
        who = ""
        if entry.get("used_by"):
            user = get_user(entry["used_by"]) or {}
            name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x).strip()
            who = " | %s (%s)" % (_txt(name, "مستخدم"), entry.get("used_by"))
        lines.append(
            "<code>%s</code>\n%s محاولة | %s%s%s"
            % (
                html.escape(str(entry.get("code"))),
                _as_int(entry.get("attempts"), 1),
                code_status(entry),
                label,
                who,
            )
        )
    if len(codes) > 20:
        lines.append("وفي %s كود تاني مش ظاهرين." % (len(codes) - 20))
    return "\n".join(lines)


def codes_keyboard():
    kb = InlineKeyboardMarkup()
    for entry in list_codes()[:20]:
        if code_status(entry) == "متاح":
            kb.row(
                InlineKeyboardButton(
                    "🗑 إلغاء %s" % entry.get("code"),
                    callback_data="kpanel_cancel_%s" % entry.get("code"),
                )
            )
    kb.row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home"))
    return kb


def channels_text():
    channels = required_channels()
    lines = [_header("📣 قنوات الاشتراك")]
    if not channels:
        lines.append("مفيش قنوات، البوت شغال للكل.")
    else:
        for index, channel in enumerate(channels, start=1):
            lines.append("%s. %s (%s)" % (index, _txt(channel.get("title")), html.escape(channel["id"])))
        lines.append("اضغط على القناة عشان تحذفها.")
    return "\n".join(lines)


def channels_keyboard():
    kb = InlineKeyboardMarkup()
    for index, channel in enumerate(required_channels(), start=1):
        kb.row(
            InlineKeyboardButton(
                "🗑 %s" % str(channel.get("title") or channel.get("id"))[:24],
                callback_data="kpanel_chdel_%s" % index,
            )
        )
    kb.row(InlineKeyboardButton("➕ إضافة قناة", callback_data="kpanel_chadd"))
    kb.row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home"))
    return kb


def users_view(page=0, per_page=8):
    """(نص, أزرار, الصفحة الحالية, عدد الصفحات)"""
    data = _snapshot()
    users = [u for u in data["users"].values() if isinstance(u, dict)]
    users.sort(key=lambda u: _as_int(u.get("id")), reverse=True)
    total = len(users)
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(0, min(_as_int(page), pages - 1))
    chunk = users[page * per_page:(page + 1) * per_page]
    text = _header("👥 المستخدمين (%s)" % total) + "\nصفحة %s من %s" % (page + 1, pages)
    kb = InlineKeyboardMarkup()
    for user in chunk:
        name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x).strip() or "بدون اسم"
        icon = "🚫" if user.get("banned") else "🟢"
        kb.row(
            InlineKeyboardButton(
                "%s %s (%s)" % (icon, name[:16], user.get("id")),
                callback_data="kpanel_user_%s" % user.get("id"),
            )
        )
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("◀️", callback_data="kpanel_users_%s" % (page - 1)))
    if page < pages - 1:
        nav.append(InlineKeyboardButton("▶️", callback_data="kpanel_users_%s" % (page + 1)))
    if nav:
        kb.row(*nav)
    kb.row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home"))
    return text, kb, page, pages


def user_view(user_id):
    user = get_user(user_id)
    if not user:
        return (
            _header("👤 مستخدم") + "\nمش موجود في الملف.",
            InlineKeyboardMarkup().row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_users_0")),
        )
    name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x).strip() or "بدون اسم"
    username = user.get("username")
    text = (
        _header("👤 %s" % html.escape(name))
        + "\nالآيدي: <code>%s</code>\nاليوزر: %s\n🔁 المحاولات: <b>%s</b>\n"
        "✅ المهام: <b>%s</b>\n🎁 الدعوات: <b>%s</b>\nالحالة: <b>%s</b>"
        % (
            _as_int(user.get("id")),
            ("@" + html.escape(username)) if username else "مفيش",
            _as_int(user.get("attempts")),
            _as_int(user.get("tasks_done")),
            len(list(user.get("invites") or [])),
            "محظور" if user.get("banned") else "شغال",
        )
    )
    kb = InlineKeyboardMarkup()
    if user.get("banned"):
        kb.row(InlineKeyboardButton("✅ فك الحظر", callback_data="kpanel_unban_%s" % _as_int(user.get("id"))))
    else:
        kb.row(InlineKeyboardButton("🚫 حظر", callback_data="kpanel_ban_%s" % _as_int(user.get("id"))))
    kb.row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_users_0"))
    return text, kb


def log_text(limit=12):
    entries = action_log(limit)
    if not entries:
        return _header("📝 السجل") + "\nمفيش عمليات لسه."
    lines = [_header("📝 آخر العمليات")]
    for entry in entries:
        label = _ACTION_LABELS.get(entry.get("action"), entry.get("action"))
        detail = (" " + str(entry.get("detail"))) if entry.get("detail") else ""
        lines.append("%s | %s%s" % (_fmt_stamp(entry.get("at")), html.escape(str(label)), html.escape(detail)))
    return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════
#  تيليجرام: أدوات الإرسال والتعديل
# ══════════════════════════════════════════════════════════════════
def _swap(bot, call, text, markup):
    """نعدّل الرسالة نفسها بدل ما نبعت واحدة جديدة."""
    try:
        bot.edit_message_text(
            text=text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=markup,
        )
        return
    except Exception as exc:
        if "not modified" in str(exc).lower():
            return
    try:
        bot.send_message(call.message.chat.id, text, reply_markup=markup)
    except Exception:
        pass


def _answer(bot, call, text=None, show_alert=False):
    try:
        bot.answer_callback_query(call.id, text=text, show_alert=show_alert)
    except Exception:
        pass


def _copy_fallback(bot, call, value):
    """لما زرار النسخ مش مدعوم: بنبعت النص في <code> والضغط عليه بينسخ."""
    try:
        bot.send_message(
            call.message.chat.id,
            "<code>%s</code>\nدوس على النص ده ينسخ." % html.escape(str(value)),
        )
    except Exception:
        pass


def _set_pending(user_id, kind):
    _PENDING[int(user_id)] = (kind, time.time() + PENDING_TTL)


def _pending_kind(message):
    user = getattr(message, "from_user", None)
    if user is None:
        return None
    entry = _PENDING.get(int(user.id))
    if not entry:
        return None
    kind, until = entry
    if time.time() > until:
        _PENDING.pop(int(user.id), None)
        return None
    if str(getattr(message, "text", "") or "").startswith("/"):
        return None
    return kind


def _clear_pending(user_id):
    _PENDING.pop(int(user_id), None)


# ══════════════════════════════════════════════════════════════════
#  الشاشات
# ══════════════════════════════════════════════════════════════════
def _send_account(bot, chat_id, tg_user):
    line = _blocked_line(tg_user.id)
    if line:
        bot.send_message(chat_id, line)
        return
    text, markup = account_page(tg_user.id, tg_user)
    bot.send_message(chat_id, text, reply_markup=markup)


def _send_invite(bot, chat_id, tg_user):
    line = _blocked_line(tg_user.id)
    if line:
        bot.send_message(chat_id, line)
        return
    text, markup = invite_page(tg_user.id, bot_username(bot))
    bot.send_message(chat_id, text, reply_markup=markup)


def _handle_acc_callback(bot, call):
    data = call.data or ""
    user = call.from_user
    if data == "acc_soon":
        _answer(bot, call, SOON_TEXT, show_alert=True)
        return
    _answer(bot, call)
    if data == "acc_check":
        block = must_join(user.id, bot)
        if block and block.get("unsure"):
            # البوت مش قادر يقرا عضوية القنوات (غالبًا مش أدمن فيها).
            # مش بنقفل على الناس: بنعدّيهم ونسجّل الحالة عشان الأدمن يظبط الحقوق.
            print("⚠️ بوابة الاشتراك: مش قادر أتأكد من العضوية | user=%s | channels=%s"
                  % (user.id, block.get("missing") or "غير معروف"), flush=True)
            block = None
        if not block:
            text, markup = screen("account", user.id, user)
            _swap(bot, call, "✅ تمام، اتأكدت من الاشتراك.\n" + text, markup)
        else:
            _swap(bot, call, block["text"], block["markup"])
            _answer(bot, call, "لسه محتاج تشترك الأول.", show_alert=True)
        return
    if data == "acc_admin":
        owner = admin_id()
        text = _header("📞 تواصل مع الأدمن") + "\nكلّم الأدمن على حسابه في تيليجرام."
        if owner:
            text += "\nآيديه: <code>%s</code>" % owner
        _swap(bot, call, text, InlineKeyboardMarkup().row(_home_row()))
        return
    line = _blocked_line(user.id)
    if line:
        try:
            bot.send_message(call.message.chat.id, line)
        except Exception:
            pass
        return
    if data == "acc_code":
        _set_pending(user.id, "code")
        _swap(
            bot,
            call,
            _header("🎟 تفعيل كود") + "\nابعت الكود هنا، حروف وأرقام زي <code>A7K2M9</code>.",
            InlineKeyboardMarkup().row(_home_row()),
        )
    elif data == COPY_ID_CALLBACK:
        _copy_fallback(bot, call, int(user.id))
    elif data == COPY_LINK_CALLBACK:
        link = invite_link(user.id, bot_username(bot))
        if link:
            _copy_fallback(bot, call, link)
    elif data == "acc_plans":
        _swap(bot, call, plans_text(), plans_keyboard())
    elif data.startswith("acc_scr_"):
        key = data[len("acc_scr_"):]
        text, markup = screen(key, user.id, user)
        _swap(bot, call, text, markup)


def _handle_panel_callback(bot, call):
    data = call.data or ""
    _answer(bot, call)
    if not _is_admin(call.from_user):
        return
    if data == "kpanel_home":
        _swap(bot, call, panel_text(), panel_keyboard())
    elif data == "kpanel_codes":
        _swap(bot, call, codes_text(), codes_keyboard())
    elif data == "kpanel_newcode":
        _set_pending(call.from_user.id, "newcode")
        _swap(
            bot,
            call,
            _header("➕ كود جديد") + "\nابعت عدد المحاولات والليبل، زي:\n<code>1 باقة تجربة</code>",
            InlineKeyboardMarkup().row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home")),
        )
    elif data == "kpanel_cast":
        _set_pending(call.from_user.id, "broadcast")
        _swap(
            bot,
            call,
            _header("📢 رسالة للكل") + "\nابعت الرسالة، وأنا هبعتها وأقولك النتيجة.",
            InlineKeyboardMarkup().row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home")),
        )
    elif data == "kpanel_channels":
        _swap(bot, call, channels_text(), channels_keyboard())
    elif data == "kpanel_chadd":
        _set_pending(call.from_user.id, "channel")
        _swap(
            bot,
            call,
            _header("📣 إضافة قناة")
            + "\nابعت يوزر القناة أو آيديها، زي <code>@kero_news</code>.\n"
            "وضيف البوت أدمن فيها.",
            InlineKeyboardMarkup().row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_channels")),
        )
    elif data.startswith("kpanel_chdel_"):
        index = _as_int(data[len("kpanel_chdel_"):])
        done = remove_channel(index, actor=call.from_user.id)
        _swap(bot, call, channels_text(), channels_keyboard())
        _answer(bot, call, "اتشالت 🗑" if done else "مفيش قناة بالرقم ده.", show_alert=True)
    elif data == "kpanel_ilimit":
        _set_pending(call.from_user.id, "invitelimit")
        _swap(
            bot,
            call,
            _header("🎯 حد الدعوات") + "\nدلوقتي <b>%s</b>.\nابعت الرقم الجديد." % invite_limit(),
            InlineKeyboardMarkup().row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home")),
        )
    elif data == "kpanel_maint":
        new_state = set_maintenance(not maintenance_on(), actor=call.from_user.id)
        _swap(bot, call, panel_text(), panel_keyboard())
        _answer(bot, call, "الصيانة اتشغلت 🛠" if new_state else "الصيانة اتقفلت ✅", show_alert=True)
    elif data == "kpanel_log":
        _swap(bot, call, log_text(), InlineKeyboardMarkup().row(
            InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home")
        ))
    elif data.startswith("kpanel_users_"):
        text, markup, _, _ = users_view(_as_int(data.rsplit("_", 1)[-1]))
        _swap(bot, call, text, markup)
    elif data.startswith("kpanel_user_"):
        text, markup = user_view(data.rsplit("_", 1)[-1])
        _swap(bot, call, text, markup)
    elif data.startswith("kpanel_ban_") or data.startswith("kpanel_unban_"):
        ban = data.startswith("kpanel_ban_")
        target = _as_int(data.rsplit("_", 1)[-1])
        set_ban(target, ban, actor=call.from_user.id)
        text, markup = user_view(target)
        _swap(bot, call, text, markup)
        _answer(bot, call, "اتحظر 🚫" if ban else "اتفك الحظر ✅", show_alert=True)
    elif data == "kpanel_plans":
        _swap(bot, call, plans_admin_text(), plans_admin_keyboard())
    elif data == "kpanel_planadd":
        _set_pending(call.from_user.id, "plan")
        _swap(
            bot,
            call,
            _header("➕ باقة جديدة")
            + "\nابعت بالشكل ده:\n<code>الاسم | عدد المحاولات | السعر</code>\n"
            "زي: <code>باقة شهر | 30 | 50 جنيه</code>",
            InlineKeyboardMarkup().row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_plans")),
        )
    elif data.startswith("kpanel_planedit_"):
        plan_id = data[len("kpanel_planedit_"):]
        _set_pending(call.from_user.id, "planedit:%s" % plan_id)
        _swap(
            bot,
            call,
            _header("✏️ تعديل باقة")
            + "\nابعت الشكل الجديد:\n<code>الاسم | عدد المحاولات | السعر</code>",
            InlineKeyboardMarkup().row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_plans")),
        )
    elif data.startswith("kpanel_plandel_"):
        plan_id = data[len("kpanel_plandel_"):]
        done = delete_plan(plan_id, actor=call.from_user.id)
        _swap(bot, call, plans_admin_text(), plans_admin_keyboard())
        _answer(bot, call, "الباقة اتشالت 🗑" if done else "مفيش باقة بالرقم ده.", show_alert=True)
    elif data == "kpanel_proofs":
        _set_pending(call.from_user.id, "proofschannel")
        current = proofs_channel()
        _swap(
            bot,
            call,
            _header("🏆 قناة الإثباتات")
            + "\nالحالية: <b>%s</b>\n" % html.escape(str(current) if current else "مش متظبطة")
            + "\nابعت يوزر القناة أو الآيدي الرقمي، وهبعتلها رسالة تجربة قبل ما أحفظ.\n"
            "لازم البوت يكون أدمن فيها.",
            InlineKeyboardMarkup().row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home")),
        )
    elif data == "kpanel_give":
        _set_pending(call.from_user.id, "give")
        _swap(
            bot,
            call,
            _header("🎁 منح محاولات")
            + "\nابعت: <code>الآيدي عدد_المحاولات</code>\nزي: <code>123456789 5</code>",
            InlineKeyboardMarkup().row(InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_home")),
        )
    elif data.startswith("kpanel_cancel_"):
        code = data[len("kpanel_cancel_"):]
        done = cancel_code(code, actor=call.from_user.id)
        _swap(bot, call, codes_text(), codes_keyboard())
        _answer(bot, call, "الكود اتلغى 🗑" if done else "الكود ده مستخدم، مش بيتلغي.", show_alert=True)


# ══════════════════════════════════════════════════════════════════
#  رسالة للكل
# ══════════════════════════════════════════════════════════════════
def _broadcast(bot, text, actor):
    users = [u for u in _snapshot()["users"].values() if isinstance(u, dict) and not u.get("banned")]
    sent = failed = 0
    for user in users:
        try:
            bot.send_message(_as_int(user.get("id")), text)
            sent += 1
        except Exception:
            failed += 1
        time.sleep(0.05)
    with _guarded():
        data = _load()
        _append_log(data, actor, "broadcast", "اتبعتت لـ %s وفشلت %s" % (sent, failed))
        _save(data)
    return sent, failed


def broadcast_now(bot, text, actor=None, wait=True):
    """بعت رسالة لكل المستخدمين (المحظورين مش بيوصلهم)."""
    if wait:
        return _broadcast(bot, text, actor)
    threading.Thread(target=_broadcast, args=(bot, text, actor), daemon=True).start()
    return None


# ══════════════════════════════════════════════════════════════════
#  التركيب على البوت
# ══════════════════════════════════════════════════════════════════
def register(bot, home_callback=None, plans_callback=None):
    """بيركّب القايمة والصفحات واللوحة والأكواد على البوت اللي هتدي له.

    home_callback / plans_callback: لو عايز زر «🏠 الرئيسية» أو «الاشتراك
    والباقات» يروحوا لقوايمك انت، ابعت اسم الـ callback_data بتاعهم.
    """
    global _BOT, _HOME_CALLBACK, _PLANS_CALLBACK
    _BOT = bot
    _HOME_CALLBACK = home_callback or "acc_scr_home"
    _PLANS_CALLBACK = plans_callback or "acc_plans"

    @bot.message_handler(commands=["menu"])
    def _cmd_menu(message):
        bot.send_message(message.chat.id, menu_text(), reply_markup=menu_keyboard())

    @bot.message_handler(commands=["account"])
    def _cmd_account(message):
        _send_account(bot, message.chat.id, message.from_user)

    @bot.message_handler(commands=["invite"])
    def _cmd_invite(message):
        _send_invite(bot, message.chat.id, message.from_user)

    @bot.message_handler(commands=["code"])
    def _cmd_code(message):
        user = message.from_user
        line = _blocked_line(user.id)
        if line:
            bot.send_message(message.chat.id, line)
            return
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2:
            _set_pending(user.id, "code")
            bot.send_message(
                message.chat.id,
                _header("🎟 تفعيل كود") + "\nابعت الكود هنا وأنا أفعّله لك.",
            )
            return
        bot.send_message(message.chat.id, redeem_code(user.id, parts[1])[1])

    @bot.message_handler(commands=["panel"])
    def _cmd_panel(message):
        if not _is_admin(message.from_user.id):
            return
        bot.send_message(message.chat.id, panel_text(), reply_markup=panel_keyboard())

    @bot.message_handler(commands=["codes"])
    def _cmd_codes(message):
        if not _is_admin(message.from_user.id):
            return
        bot.send_message(message.chat.id, codes_text(), reply_markup=codes_keyboard())

    @bot.message_handler(commands=["newcode"])
    def _cmd_newcode(message):
        if not _is_admin(message.from_user.id):
            return
        parts = (message.text or "").split(maxsplit=2)
        if len(parts) < 2:
            _set_pending(message.from_user.id, "newcode")
            bot.send_message(message.chat.id, _header("➕ كود جديد") + "\nابعت عدد المحاولات والليبل.")
            return
        entry = create_code(_as_int(parts[1], 1), parts[2] if len(parts) > 2 else None, created_by=message.from_user.id)
        bot.send_message(
            message.chat.id,
            _new_code_text(entry) if entry else "معرفتش أطلع كود جديد، جرّب تاني.",
        )

    @bot.message_handler(commands=["ban", "unban"])
    def _cmd_ban(message):
        if not _is_admin(message.from_user.id):
            return
        parts = (message.text or "").split()
        if len(parts) < 2 or not parts[1].lstrip("-").isdigit():
            bot.send_message(message.chat.id, "ابعت الآيدي مع الأمر، زي: <code>/ban 123456789</code>")
            return
        target = int(parts[1])
        ban = parts[0].split("@")[0] == "/ban"
        set_ban(target, ban, actor=message.from_user.id)
        bot.send_message(message.chat.id, ("🚫 اتحظر: " if ban else "✅ اتفك الحظر: ") + str(target))

    @bot.message_handler(commands=["broadcast"])
    def _cmd_broadcast(message):
        if not _is_admin(message.from_user.id):
            return
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2:
            _set_pending(message.from_user.id, "broadcast")
            bot.send_message(message.chat.id, _header("📢 رسالة للكل") + "\nابعت الرسالة اللي عايز تبعتها.")
            return
        bot.send_message(message.chat.id, "📢 بيتبعت للكل، هستنى وأقولك النتيجة.")
        broadcast_now(bot, parts[1], actor=message.from_user.id, wait=False)

    @bot.message_handler(commands=["channels"])
    def _cmd_channels(message):
        if not _is_admin(message.from_user.id):
            return
        bot.send_message(message.chat.id, channels_text(), reply_markup=channels_keyboard())

    @bot.message_handler(content_types=["text"], func=_pending_kind)
    def _on_pending_text(message):
        kind = _pending_kind(message)
        user = message.from_user
        text = (message.text or "").strip()
        if not kind or not text:
            return
        if kind == "code":
            _clear_pending(user.id)
            bot.send_message(message.chat.id, redeem_code(user.id, text)[1])
            return
        _clear_pending(user.id)
        if not _is_admin(user.id):
            return
        if kind == "newcode":
            parts = text.split(maxsplit=1)
            entry = create_code(_as_int(parts[0], 1), parts[1] if len(parts) > 1 else None, created_by=user.id)
            bot.send_message(
                message.chat.id,
                _new_code_text(entry) if entry else "معرفتش أطلع كود جديد، جرّب تاني.",
            )
        elif kind == "broadcast":
            total = len([u for u in _snapshot()["users"].values() if isinstance(u, dict) and not u.get("banned")])
            bot.send_message(message.chat.id, "📢 بتتبعت لـ %s مستخدم، هستنى وأقولك النتيجة." % total)
            broadcast_now(bot, text, actor=user.id, wait=False)
        elif kind == "channel":
            ok, reply, _ = add_channel(text, bot=bot, actor=user.id)
            bot.send_message(message.chat.id, ("✅ " if ok else "❌ ") + reply, reply_markup=channels_keyboard())
        elif kind == "plan" or str(kind).startswith("planedit:"):
            parsed = parse_plan_line(text)
            if not parsed:
                bot.send_message(
                    message.chat.id,
                    "الشكل مش مفهوم. ابعت: <code>الاسم | عدد المحاولات | السعر</code>",
                    reply_markup=InlineKeyboardMarkup().row(
                        InlineKeyboardButton("🔙 رجوع", callback_data="kpanel_plans")),
                )
                return
            name, attempts, price = parsed
            if str(kind).startswith("planedit:"):
                entry = update_plan(str(kind).split(":", 1)[1], name, attempts, price, actor=user.id)
            else:
                entry = add_plan(name, attempts, price, actor=user.id)
            bot.send_message(
                message.chat.id,
                ("✅ الباقة اتحفظت: <b>%s</b> — %s محاولة — %s" % (
                    html.escape(str(entry.get("name"))), _as_int(entry.get("attempts")),
                    html.escape(str(entry.get("price"))))) if entry else "معرفتش أحفظ الباقة.",
                reply_markup=plans_admin_keyboard(),
            )
        elif kind == "give":
            parts = text.replace("|", " ").split()
            if len(parts) < 2 or not parts[0].lstrip("-").isdigit() or not parts[1].isdigit():
                bot.send_message(message.chat.id, "ابعت: <code>الآيدي عدد_المحاولات</code>")
                return
            target = int(parts[0])
            amount = max(1, _as_int(parts[1], 1))
            balance = bump_attempt(target, amount)
            bot.send_message(
                message.chat.id,
                "✅ %s محاولة اتحطّت لـ %s. رصيده بقى <b>%s</b>." % (amount, target, balance),
                reply_markup=panel_keyboard(),
            )
        elif kind == "proofschannel":
            ok, reply = set_proofs_channel(text, bot=bot, actor=user.id)
            bot.send_message(message.chat.id, reply,
                             reply_markup=panel_keyboard() if ok else None)
        elif kind == "invitelimit":
            ok, reply = set_invite_limit(text, actor=user.id)
            bot.send_message(message.chat.id, ("✅ " if ok else "❌ ") + reply, reply_markup=panel_keyboard())

    @bot.callback_query_handler(
        func=lambda call: isinstance(getattr(call, "data", None), str)
        and call.data.startswith("acc_")
    )
    def _on_acc_callback(call):
        _handle_acc_callback(bot, call)

    @bot.callback_query_handler(
        func=lambda call: isinstance(getattr(call, "data", None), str)
        and call.data.startswith("kpanel_")
    )
    def _on_panel_callback(call):
        _handle_panel_callback(bot, call)

    return bot


def _new_code_text(entry):
    label = (" | " + html.escape(entry["label"])) if entry.get("label") else ""
    return _header("🎟 كود جديد") + "\n<code>%s</code>\n%s محاولة%s" % (
        html.escape(entry["code"]),
        entry["attempts"],
        label,
    )


def on_start(message):
    """سطر واحد تحطه في أول /start بتاعك: بيسجل المستخدم وبيحسب الدعوة."""
    user = getattr(message, "from_user", None)
    if user is None:
        return {"is_new": False, "invited_by": None, "reward": 0, "user": None}
    return register_start(
        user.id,
        getattr(user, "first_name", "") or "",
        getattr(user, "last_name", "") or "",
        getattr(user, "username", None),
        start_payload(getattr(message, "text", "") or ""),
    )


# ══════════════════════════════════════════════════════════════════
#  اختبار سريع من غير تيليجرام:  python account_and_referral.py --selftest
# ══════════════════════════════════════════════════════════════════
def _selftest():
    global _STORE_PATH, _INVITE_LIMIT, _PROOFS_CHANNEL, _ADMIN_ID, _OWNER_ID
    import tempfile
    from types import SimpleNamespace

    class FakeBot:
        """بوت وهمي: بيسجل اللي بيتبعت، وردوده على get_chat_member حسب اللي بنحطه."""

        def __init__(self, member_status="member", fail=False):
            self.sent = []
            self.member_status = member_status
            self.fail = fail

        def send_message(self, chat_id, text, **kwargs):
            self.sent.append((chat_id, text, kwargs))
            return {"ok": True, "chat_id": chat_id}

        def get_chat_member(self, chat_id, user_id):
            if self.fail:
                raise RuntimeError("Bad Request: chat not found")
            return SimpleNamespace(status=self.member_status)

    root = tempfile.mkdtemp(prefix="acc_ref_")
    results = []

    def check(condition, label):
        results.append(bool(condition))
        print(("✅ " if condition else "❌ ") + label)

    def labels(markup):
        return [str(getattr(b, "text", "")) for row in markup.keyboard for b in row]

    def datas(markup):
        return [str(getattr(b, "callback_data", "")) for row in markup.keyboard for b in row]

    def last_row(markup):
        return datas(markup) and datas(markup)[-1] or ""

    state = (_STORE_PATH, _INVITE_LIMIT, _PROOFS_CHANNEL, _ADMIN_ID, _OWNER_ID)
    try:
        configure(
            path=os.path.join(root, "users.json"),
            invite_limit=10,
            proofs_channel="",
            admin_id="999",
        )
        check(os.path.basename(store_path()) == "users.json", "ملف البيانات اسمه users.json جنب الملف")
        check(admin_id() == 999 and owner_id() == 999, "آيدي الأدمن والمالك")

        # ── القايمة ──
        menu = menu_keyboard()
        check(len(menu.keyboard) == 3 and all(len(row) == 2 for row in menu.keyboard), "القايمة 3 صفوف وفي كل صف زرارين")
        check(
            labels(menu) == ["🧩 المنصات", "🌐 الخدمات", "👤 حسابي", "🎁 دعوة الأصدقاء", "📖 طريقة الاستخدام", "👨‍💻 المطور"],
            "أسماء الأقسام في القايمة",
        )
        check(menu_text().startswith("<b>🏠 القائمة الرئيسية</b>\n" + SEP), "هيدر القايمة موحّد")
        check(platforms_text().startswith("<b>🧩 المنصات</b>\n" + SEP), "هيدر المنصات موحّد")
        check(services_text().startswith("<b>🌐 الخدمات</b>\n" + SEP), "هيدر الخدمات موحّد")
        for name, markup in (
            ("المنصات", platforms_keyboard()),
            ("الخدمات", services_keyboard()),
            ("طريقة الاستخدام", help_keyboard()),
            ("المطور", dev_keyboard()),
        ):
            check(last_row(markup) == "acc_scr_home", "شاشة %s فيها صف «🏠 الرئيسية»" % name)
        check("None" not in labels(platforms_keyboard()), "أزرار المنصات من غير None")
        check(len(platforms_keyboard().keyboard) == 2, "منصتين + صف الرئيسية")

        # ── صفحة حسابي ──
        first = register_start(1001, "أحمد", "علي", "ahmed")
        check(first["is_new"] is True and first["invited_by"] is None, "مستخدم جديد بيتسجل")
        check(attempts_balance(1001) == 1 and STARTING_ATTEMPTS == 1, "الجديد بياخد محاولة واحدة بالظبط")
        text, keyboard = account_page(1001)
        check(text.startswith("<b>👤 حسابي</b>\n" + SEP), "هيدر حسابي موحّد")
        check("<b>أحمد علي</b>" in text, "الصفحة فيها الاسم")
        check("@ahmed" in text and "1001" in text, "الصفحة فيها اليوزر والآيدي")
        check("عضو معانا من: <b>" in text and _fmt_date(get_user(1001)["joined_at"]) in text, "تاريخ الانضمام يوم-شهر-سنة")
        check("✅ المهام المنجزة: <b>0</b>" in text, "الصفحة فيها عدد المهام")
        check("الاشتراك: <b>—</b>" in text, "الاشتراك «—» لما مفيش")
        check("🔁 المحاولات: <b>1</b>" in text, "الصفحة فيها رصيد المحاولات")
        check(len(keyboard.keyboard) >= 3 and all(len(row) <= 2 for row in keyboard.keyboard), "أزرار حسابي صفين بحد أقصى")
        check(datas(keyboard)[-1] == "acc_scr_home", "حسابي فيه صف «🏠 الرئيسية»")
        check("acc_code" in datas(keyboard), "زر «🎟 تفعيل كود»")
        contact_button = [b for row in keyboard.keyboard for b in row if "تواصل مع الأدمن" in str(getattr(b, "text", ""))][0]
        check(str(getattr(contact_button, "url", "")).startswith("https://t.me/"), "زر التواصل بيفتح محادثة الأدمن")
        check("كيرو" in developer_text() and "kero_dev" in developer_text(), "نص المطور من الثوابت")
        check(developer_text().startswith("<b>👨‍💻 المطور</b>\n" + SEP), "هيدر المطور موحّد")
        check("ابعت أمر السكربت" in HELP_TEXT and "🎟" in HELP_TEXT, "نص طريقة الاستخدام")
        check(HELP_TEXT.startswith("<b>📖 طريقة الاستخدام</b>\n" + SEP), "هيدر طريقة الاستخدام موحّد")
        check(screen("platforms")[0] == platforms_text() and screen("home")[0] == menu_text(), "دالة الشاشات بترجع الصح")

        # ── الترحيب ──
        check(welcome_text() == "👋 <b>مرحباً بك!</b>\nيمكنك الآن استخدام البوت.", "الترحيب قصير ومن غير لينكات")
        check("t.me" not in welcome_text() and "اشترك" not in welcome_text(), "الترحيب مفيهوش لينكات قنوات (البوابة بتشيلها)")
        welcome_bot = FakeBot()
        send_welcome(welcome_bot, 555)
        check(len(welcome_bot.sent) == 1, "الترحيب بيتبعت مرة واحدة")
        check(welcome_bot.sent[0][2].get("effect_id") == EFFECT_HEARTS, "الترحيب ماشي بإيفكت القلوب")
        check(len(welcome_bot.sent[0][2].get("reply_markup").keyboard) == 3, "الترحيب جايب القايمة معاه")

        class OldApiBot:
            """مكتبة قديمة بتعمل TypeError لو بعتنا effect_id."""

            def __init__(self):
                self.sent = []

            def send_message(self, chat_id, text, **kwargs):
                if "effect_id" in kwargs:
                    raise TypeError("send_message() got an unexpected keyword argument 'effect_id'")
                self.sent.append((chat_id, text, kwargs))
                return {"ok": True}

        old_bot = OldApiBot()
        check(send_welcome(old_bot, 555) is not None, "لو المكتبة مش بتعرف الأيفكت بيتبعت عادي")
        check(len(old_bot.sent) == 1 and "effect_id" not in old_bot.sent[0][2], "الإرسال العادي من غير إيفكت")
        check(old_bot.sent[0][1] == WELCOME_TEXT, "نفس نص الترحيب في الحالتين")

        class NoEffectServerBot:
            """سيرفر بيرفض الأيفكت نفسه."""

            def __init__(self):
                self.sent = []

            def send_message(self, chat_id, text, **kwargs):
                if "effect_id" in kwargs:
                    raise RuntimeError("Bad Request: MESSAGE_EFFECT_UNSUPPORTED")
                self.sent.append((chat_id, text, kwargs))
                return {"ok": True}

        server_bot = NoEffectServerBot()
        check(send_welcome(server_bot, 555) is not None and len(server_bot.sent) == 1, "رفض السيرفر للأيفكت مابيكسرش الترحيب")

        # ── الإحالات ──
        second = register_start(1002, "منى", "", None, payload="ref_1001")
        check(second["invited_by"] == 1001 and second["reward"] == 1, "الدعوة بتتحسب وبتدي محاولة")
        check(attempts_balance(1001) == 2, "صاحب اللينك رصيده زاد لمحاولتين")
        check(attempts_balance(1002) == 1, "الواحد الجديد ليه محاولة واحدة بس")
        check(register_start(1001, "أحمد", "علي", "ahmed", payload="ref_1001")["invited_by"] is None, "مفيش دعوة لنفسه")
        check(register_start(1002, "منى", "", None, payload="ref_1001")["invited_by"] is None, "مفيش حسبان مرتين")
        check(attempts_balance(1001) == 2, "الرصيد مازادش بالغلط")
        check(register_start(1003, "سيف", "", "saif", payload="ref_1001")["reward"] == 1, "دعوة تانية بتدي محاولة")
        check(attempts_balance(1001) == 3, "صاحب اللينك بقى 3")

        stats = invite_stats(1001)
        check(stats["invited"] == 2 and stats["remaining"] == 8 and stats["limit"] == 10, "الحساب: 2 من 10 والباقي 8")
        invite_value, invite_kb = invite_page(1001, "kero_test_bot")
        check(invite_value.startswith("<b>🎁 دعوة الأصدقاء</b>\n" + SEP), "هيدر الدعوة موحّد")
        check("https://t.me/kero_test_bot?start=ref_1001" in invite_value, "لينك الدعوة من اسم البوت نفسه")
        check("✅ الدعوات: <b>2 من 10</b>" in invite_value, "الدعوات من الحد")
        check("🎯 المتبقي: <b>8</b>" in invite_value, "المتبقي")
        check("🔁 المحاولات: <b>3</b>" in invite_value and "🔁 المحاولات: <b>3</b>" in account_page(1001)[0], "نفس رصيد المحاولات في الصفحتين")
        check(datas(invite_kb)[-1] == "acc_scr_home", "الدعوة فيها صف «🏠 الرئيسية»")
        check(len(invite_kb.keyboard) == 2 and len(invite_kb.keyboard[0]) == 2, "زرارين في صف: نسخ ومشاركة")
        check(str(invite_kb.keyboard[0][1].url).startswith("https://t.me/share/url?url="), "زرار المشاركة فيه لينك مشاركة")

        # ── حد الدعوات ──
        check(set_invite_limit(2, actor=999)[0] is True, "الأدمن بيغيّر حد الدعوات")
        check(invite_limit() == 2, "الحد الجديد اتقرا")
        late = register_start(1005, "", "", None, payload="ref_1001")
        check(late["invited_by"] == 1001 and late["reward"] == 0, "بعد الحد الدعوة بتتسجل بس مش بتدي محاولة")
        check(attempts_balance(1001) == 3, "الرصيد مازادش بعد الحد")
        check(invite_stats(1001)["remaining"] == 0, "المتبقي صفر عند الحد")
        check("✅ الدعوات: <b>2 من 2</b>" in invite_page(1001, "kero_test_bot")[0], "الصفحة بتقرا الحد الجديد")
        set_invite_limit(10, actor=999)

        # ── الأكواد ──
        before = attempts_balance(1002)
        entry = create_code(2, "باقة تجربة", created_by=999)
        check(entry is not None and len(entry["code"]) == CODE_LENGTH, "الكود بطول %s" % CODE_LENGTH)
        check(all(ch in CODE_ALPHABET for ch in entry["code"]), "الكود من غير حروف متلخبطة")
        ok, reply = redeem_code(1002, entry["code"])
        check(ok is True and attempts_balance(1002) == before + 2, "الكود بيضيف محاولاته على الرصيد")
        check("رصيدك دلوقتي" in reply, "رسالة التفعيل فيها الرصيد")
        ok_again, reply_again = redeem_code(1002, entry["code"].lower())
        check(ok_again is False and "قبل كده" in reply_again, "نفس الشخص ميقدرش يستخدمه تاني")
        ok_other, reply_other = redeem_code(1003, entry["code"])
        check(ok_other is False and "اتستخدم" in reply_other, "حد تاني ميقدرش يستخدمه")
        ok_wrong, reply_wrong = redeem_code(1002, "ZZZZZZ")
        check(ok_wrong is False and "مش موجود" in reply_wrong, "الكود الغلط بيترفض بوضوح")
        listing = [c for c in list_codes() if c["code"] == entry["code"]][0]
        check(listing["used_by"] == 1002 and code_status(listing) == "مستخدم", "لستة الأدمن بتورّي مين استخدمه")
        check(entry["code"] in codes_text() and "مستخدم" in codes_text(), "نص اللستة فيه الكود وحالته")
        check(codes_text().startswith("<b>🎟 الأكواد</b>\n" + SEP), "هيدر الأكواد موحّد")
        check(cancel_code(entry["code"]) is False, "مش بنلغي كود مستخدم")
        spare = create_code(1, None, created_by=999)
        check(cancel_code(spare["code"], actor=999) is True, "بنلغي كود متاح")
        check(redeem_code(1003, spare["code"])[0] is False, "الكود الملغي مش بيتفعل")

        # ── الخصم ──
        check(attempts_balance(1003) == 1, "رصيد اللي مسجلش كود محاولة")
        check(spend_attempt(1003) is True and attempts_balance(1003) == 0, "الخصم شغال")
        check(spend_attempt(1003) is False, "الرصيد صفر -> رفض")

        # ── حظر وصيانة ──
        set_ban(1003, True, actor=999)
        check(is_banned(1003) is True, "الحظر بيشتغل")
        bump_attempt(1003, 5)
        check(spend_attempt(1003) is False, "المحظور ميقدرش يصرف")
        set_ban(1003, False, actor=999)
        check(spend_attempt(1003) is True, "بعد فك الحظر بيصرف")
        set_maintenance(True, actor=999)
        check(maintenance_on() is True and _blocked_line(1004) == MAINTENANCE_TEXT, "الصيانة بتوقف المستخدم")
        bump_attempt(1004, 3)
        check(spend_attempt(1004) is False, "في الصيانة مفيش عمليات")
        check(_blocked_line(999) is None, "الأدمن شغال في الصيانة")
        set_maintenance(False, actor=999)
        check(spend_attempt(1004) is True, "بعد إيقاف الصيانة شغال")

        # ── بوابة الاشتراك ──
        seeded = required_channels()
        check([c["id"] for c in seeded] == ["@kero_news"], "القنوات بتبدأ من القايمة اللي في أول الملف")
        while seeded:
            remove_channel(1, actor=999)
            seeded = required_channels()
        check(required_channels() == [], "بعد الحذف بتبقى فاضية")
        check(must_join(1001) is None, "من غير قنوات البوابة مفتوحة")
        check(add_channel("@kero_news", actor=999)[0] is True, "إضافة قناة بيوزر")
        check(add_channel("@kero_news", actor=999)[0] is False, "مش بنضيف نفس القناة مرتين")
        check(add_channel("مش_يوزر", actor=999)[0] is False, "الشكل الغلط بيترفض")
        channels = required_channels()
        check(len(channels) == 1 and channels[0]["link"] == "https://t.me/kero_news", "القناة اتخزنت بلينك")
        check(channels_text().startswith("<b>📣 قنوات الاشتراك</b>\n" + SEP), "هيدر القنوات موحّد")
        check(must_join(1001, FakeBot("member")) is None, "المشترك بيعدّي")
        block = must_join(1001, FakeBot("left"))
        check(block is not None and "لازم تشترك" in block["text"], "اللي خرج برة بيتوقف")
        check(any(str(getattr(b, "url", "")) == "https://t.me/kero_news" for row in block["markup"].keyboard for b in row), "في الشاشة زرار دخول القناة")
        check(any(getattr(b, "callback_data", None) == "acc_check" for row in block["markup"].keyboard for b in row), "وفيها زر «✅ تحققت»")
        check(must_join(1001, FakeBot("kicked")) is not None, "المطرود مش مشترك")
        unsure = must_join(1001, FakeBot(fail=True))
        check(unsure is not None and unsure.get("unsure") is True, "لو الفحص فشل مش بيدّي مرور")
        check(must_join(999, FakeBot(fail=True)) is None, "الأدمن معفي من الاشتراك")
        gate_bot = FakeBot("left")
        check(enforce_join(gate_bot, 1001, 555) is False and len(gate_bot.sent) == 1, "enforce_join بتبعت الشاشة")
        check(remove_channel(1, actor=999) is True and required_channels() == [], "حذف القناة شغال")
        check(must_join(1001, FakeBot("left")) is None, "بعد الحذف البوابة بتفتح")

        # ── اللوحة ──
        check(panel_text().startswith("<b>👑 لوحة التحكم</b>\n" + SEP), "هيدر اللوحة موحّد")
        check("حد الدعوات" in panel_text() and "قنوات الاشتراك" in panel_text(), "اللوحة فيها الأرقام")
        check(len(panel_keyboard().keyboard) >= 5 and all(len(r) <= 2 for r in panel_keyboard().keyboard), "أزرار اللوحة")
        actions = [item["action"] for item in action_log(80)]
        for action in ("ban", "unban", "code_create", "code_redeem", "maintenance_on", "channel_add", "channel_del", "invite_limit", "referral"):
            check(action in actions, "السجل فيه: %s" % action)
        user_text_value, user_kb = user_view(1001)
        check("1001" in user_text_value and any(str(getattr(b, "callback_data", "")).startswith("kpanel_ban_") for b in user_kb.keyboard[0]), "شاشة المستخدم")
        users_text_value, users_kb, page, pages = users_view(0)
        check("المستخدمين" in users_text_value and pages >= 1, "لستة المستخدمين")

        # ── رسالة للكل ──
        set_ban(1001, True, actor=999)
        fake = FakeBot()
        broadcast_now(fake, "تجربة", actor=999)
        check(len(fake.sent) >= 2, "الرسالة وصلت للمستخدمين")
        check(1001 not in [item[0] for item in fake.sent], "المحظور مش بيوصل")
        set_ban(1001, False, actor=999)
        check(any(e["action"] == "broadcast" for e in action_log(80)), "الرسالة متسجلة")

        # ── كارت الإثبات ──
        card = proof_text(128, "Qureo", "أحمد علي", 1001, 3, 45, 45, 92)
        check(card.startswith("🏆 New Proof\n" + SEP), "الكارت فيه العنوان والخط الفاصل")
        check("📌 البند: 128" in card, "الكارت فيه البند")
        check("🗂 البيانات: المهمة 128 | Qureo" in card, "البيانات فيها رقم المهمة والمنصة")
        check("👤 الطالب: أحمد علي | 1001" in card and "🎓 المنصة: Qureo" in card, "الطالب والمنصة")
        check("الاختبارات المنجزة: 3/45" in card and "الإجابات الصحيحة: 45" in card, "الإنجاز كامل")
        check("⏱ الوقت: 92 ثانية" in card, "الوقت بالثواني")
        check(re.search(r"📅 التاريخ: \d{2}-\d{2}-\d{4}", card) is not None, "التاريخ يوم-شهر-سنة")
        proof_bot = FakeBot()
        check(post_proof(1, "Qureo", "أحمد", 1001, 1, 5, 5, 30, bot=proof_bot) is None, "من غير قناة مفيش إرسال")
        check(proof_bot.sent == [], "من غير قناة مفيش حاجة اتبعتت")
        configure(proofs_channel="-1001234567890")
        check(post_proof(129, "Qureo", "منى", 1002, 2, 10, 9, 61, bot=proof_bot) is not None, "الكارت بيتبعت للقناة")
        check(proof_bot.sent[0][0] == -1001234567890 and "منى" in proof_bot.sent[0][1], "رايح للقناة الصح")
        configure(proofs_channel="")
        check(post_proof(130, "Qureo", "سيف", 1003, 1, 1, 1, 5, bot=proof_bot) is None, "بعد تفريغ القناة بيتخطى بهدوء")

        # ── الحفظ والاسترجاع ──
        with open(store_path(), "w", encoding="utf-8") as handle:
            handle.write("{ بايظ")
        recovered = get_user(1001)
        check(recovered is not None and recovered.get("username") == "ahmed", "الاسترجاع من النسخة الاحتياطية")
        check(any(name.startswith("users.json.corrupt-") for name in os.listdir(root)), "الملف البايظ بيتحفظ")
        check(_load()["users"].get("1002") is not None, "الملف بعد الاسترجاع سليم")
    finally:
        _STORE_PATH, _INVITE_LIMIT, _PROOFS_CHANNEL, _ADMIN_ID, _OWNER_ID = state
        os.environ.pop(PROOFS_CHANNEL_ENV, None)

    passed = all(results)
    print("")
    print(("كل الاختبارات نجحت ✅ (%s اختبار)" % len(results)) if passed else "في اختبارات فشلت ❌")
    print("الملفات المؤقتة في: %s" % root)
    return 0 if passed else 1


# ══════════════════════════════════════════════════════════════════
#  تشغيل لوحده (بوت صغير للصفحتين)
# ══════════════════════════════════════════════════════════════════
CONFIG_FILENAME = "acc_config.json"


def config_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), CONFIG_FILENAME)


def load_config():
    """التوكن والآيدي المحفوظين، عشان مايتسألوش كل مرة."""
    try:
        with open(config_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config(data):
    path = config_path()
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        pass


if __name__ == "__main__":
    import sys

    if "--selftest" in sys.argv:
        raise SystemExit(_selftest())

    _cfg = load_config()
    _changed = False

    token = (os.environ.get("TG_TOKEN") or _cfg.get("token") or "").strip()
    if not token:
        try:
            token = input("توكن البوت من BotFather (هيتحفظ مرة واحدة ومش هيسأل تاني): ").strip()
        except EOFError:
            token = ""
        if token:
            _cfg["token"] = token
            _changed = True
    if not token:
        raise SystemExit("مفيش توكن. حطّه في TG_TOKEN أو اكتبه وأنا مشغّله.")

    if not _cfg.get("admin_id"):
        try:
            _admin_raw = input("رقمك انت (الأدمن) — مرة واحدة بس: ").strip()
        except EOFError:
            _admin_raw = ""
        if _admin_raw:
            _cfg["admin_id"] = _admin_raw
            _changed = True

    if _changed:
        save_config(_cfg)

    if _cfg.get("admin_id"):
        configure(admin_id=_cfg["admin_id"])

    bot = telebot.TeleBot(token, parse_mode="HTML")
    register(bot)

    # في الوضع التجريبي بس: أي زر من قايمة المنصات/الخدمات لسه متركّبش،
    # بنرد عليه عشان مايبقاش زرار ميت.
    for _emoji, _label, _target in list(PLATFORMS) + list(SERVICES):
        if _target and not str(_target).startswith("acc_"):
            def _stub(call, _t=_target):
                bot.answer_callback_query(
                    call.id,
                    "الخدمة دي جاهزة — بتشتغل بعد ما ندمج الملف في بوتك.",
                    show_alert=True,
                )
            bot.callback_query_handler(func=lambda call, _t=_target: call.data == _t)(_stub)

    @bot.message_handler(commands=["start"])
    def _standalone_start(message):
        result = on_start(message)
        if _is_admin(message.from_user.id):
            bot.send_message(message.chat.id, panel_text(), reply_markup=panel_keyboard())
            return
        if not enforce_join(bot, message.from_user.id, message.chat.id):
            return
        if result.get("is_new"):
            send_welcome(bot, message.chat.id)
        else:
            bot.send_message(
                message.chat.id,
                menu_text() + "\nمعاك %s محاولة." % attempts_balance(message.from_user.id),
                reply_markup=menu_keyboard(),
            )
        inviter = result.get("invited_by")
        if inviter and result.get("is_new"):
            left = invite_stats(inviter)["remaining"]
            try:
                bot.send_message(inviter, "🎉 حد جديد دخل من لينكك، واتحسبتلك محاولة.\nباقيلك %s دعوة." % left)
            except Exception:
                pass

    print("الأدمن: %s | قنوات الاشتراك: %s | حد الدعوات: %s" % (admin_id(), len(required_channels()), invite_limit()))
    print("شغال… افتح البوت وابعت /start (Ctrl+C للخروج)")
    try:
        bot.infinity_polling()
    except KeyboardInterrupt:
        print("اتقفل.")
