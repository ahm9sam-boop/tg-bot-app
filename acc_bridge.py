# -*- coding: utf-8 -*-
"""جسر بين account_panel (الحساب والدعوات والأكواد) وبوت السيرفر.

الملف الأصلي مكتوب لـ pyTelegramBotAPI وبيركّب نفسه على بوت telebot.
البوت بتاعنا مش telebot، فالجسر ده بيقلّد الجزء الصغير اللي الملف بيستخدمه
من واجهة telebot (send_message / edit_message_text / answer_callback_query /
get_chat_member / send_photo + المسجّلات message_handler و callback_query_handler)
فوق عميل تيليجرام اللي عندنا. مفيش بوت تاني، ولا polling، ولا توكن زيادة.

لو pyTelegramBotAPI مش متثبتة، الاستيراد هنا بيفشل وapp.py بيكمّل عادي من غير
القسم ده - البوت مايقفش.
"""

import account_panel as panel

_COMMANDS = {}     # اسم الأمر من غير /  ->  دالة
_TEXT = []         # [(func, handler)] للمسجّلات اللي بتستقبل نص حر
_CALLBACKS = []    # [(func, handler)] لأزرار الكولباك

_SEND = None
_EDIT = None
_ANSWER = None
_MEMBER = None
_PHOTO = None
_ME = None
_READY = False

HOME_CALLBACK = "menu"      # زر «الرئيسية» بيرجع لقايمة البوت نفسها (app.py بيرد على menu)

# بوابة الاشتراك: شاشة «حسابي» بس هي اللي بتطلب الانضمام للقنوات.
GATED_COMMANDS = ("account",)
GATED_CALLBACKS = ("acc_scr_account",)
ACCOUNT_CALLBACK = "acc_scr_account"


# ================== بدائل بسيطة لكائنات telebot ==================

class _User(object):
    def __init__(self, raw):
        raw = raw or {}
        self.id = raw.get("id")
        self.is_bot = bool(raw.get("is_bot"))
        self.first_name = raw.get("first_name") or ""
        self.last_name = raw.get("last_name") or ""
        self.username = raw.get("username") or ""


class _Chat(object):
    def __init__(self, raw):
        raw = raw or {}
        self.id = raw.get("id")
        self.type = raw.get("type") or "private"


class _Message(object):
    def __init__(self, raw):
        raw = raw or {}
        self.message_id = raw.get("message_id")
        self.chat = _Chat(raw.get("chat"))
        self.from_user = _User(raw.get("from"))
        self.text = raw.get("text") or ""
        self.content_type = "text" if raw.get("text") else "other"


class _Call(object):
    def __init__(self, raw):
        raw = raw or {}
        self.id = raw.get("id")
        self.data = raw.get("data") or ""
        self.from_user = _User(raw.get("from"))
        self.message = _Message(raw.get("message") or {})


class _Member(object):
    def __init__(self, raw):
        self.status = str((raw or {}).get("status") or "")


class _Me(object):
    def __init__(self, raw):
        raw = raw or {}
        self.id = raw.get("id")
        self.username = raw.get("username") or ""
        self.first_name = raw.get("first_name") or ""
        self.is_bot = True


def _markup(value):
    """كيوبورد telebot -> dict اللي عميلنا بيفهمه.

    بنحوّل الأزرار بإيدينا لأن أزرار «انسخ» في الملف بتستخدم copy_text بشكل
    مش متوافق مع to_dict بتاع المكتبة. الزرار بيفضل شغال من غير copy_text،
    والملف نفسه بيرجع يبعت النص في رسالة لو النسخ مش متاح.
    """
    if value is None:
        return None
    if isinstance(value, dict):
        return value
    rows = getattr(value, "keyboard", None)
    if rows is None:
        to_dict = getattr(value, "to_dict", None)
        if callable(to_dict):
            try:
                return to_dict()
            except Exception:
                return None
        return None
    out = []
    for row in rows:
        line = []
        for button in row or []:
            item = {"text": str(getattr(button, "text", "") or "")}
            callback = getattr(button, "callback_data", None)
            url = getattr(button, "url", None)
            if callback:
                item["callback_data"] = str(callback)
            elif url:
                item["url"] = str(url)
            else:
                item["callback_data"] = "noop"
            line.append(item)
        if line:
            out.append(line)
    return {"inline_keyboard": out}


class _BridgeBot(object):
    """الشكل اللي account_panel.register بينده عليه."""

    def message_handler(self, commands=None, content_types=None, func=None, **kwargs):
        def decorator(handler):
            for name in commands or []:
                clean = str(name).lstrip("/").lower()
                if clean == "menu":
                    # /menu بتاعت الملف بتعمل قايمة تانية مكررة للبوت، فبنستبعدها
                    continue
                _COMMANDS[clean] = handler
            if content_types or func is not None:
                _TEXT.append((func, handler))
            return handler
        return decorator

    def callback_query_handler(self, func=None, **kwargs):
        def decorator(handler):
            _CALLBACKS.append((func, handler))
            return handler
        return decorator

    def send_message(self, chat_id, text, reply_markup=None, parse_mode=None,
                     disable_web_page_preview=True, **kwargs):
        return _SEND(chat_id, text, _markup(reply_markup), bool(parse_mode))

    def edit_message_text(self, text=None, chat_id=None, message_id=None,
                          reply_markup=None, parse_mode=None, **kwargs):
        if not (chat_id and message_id):
            return None
        return _EDIT(chat_id, message_id, text or "", _markup(reply_markup))

    def answer_callback_query(self, callback_query_id, text=None, show_alert=False, **kwargs):
        return _ANSWER(callback_query_id, text, show_alert)

    def get_chat_member(self, chat_id, user_id):
        return _Member(_MEMBER(chat_id, user_id))

    def send_photo(self, chat_id, photo, caption=None, reply_markup=None, **kwargs):
        return _PHOTO(chat_id, photo, caption or "", _markup(reply_markup))

    def get_me(self):
        try:
            return _Me(_ME() if _ME else None)
        except Exception:
            return None


_BRIDGE = _BridgeBot()


# ================== التركيب ==================

def set_catalog(menu, available=None):
    """بيركّب شاشات «المنصات» و«الخدمات» بتاعة الملف على أقسام البوت الحقيقية.

    كل عنصر في قايمة البوت بيتحوّل لزرار في الشاشة بنفس الكولباك بتاعه
    (run: للسكريبت، op: للمشغّل)، فمفيش زرار ميّت ولا قايمة تانية مكررة.
    available: أسماء السكريبتات الموجودة فعلًا — أي سكريبت مش موجود بيتخطى،
    ولو القسم فضى بيظهر زرار القسم نفسه بدل ما الشاشة تبقى فاضية.
    """
    platforms, services = [], []
    for section in menu or []:
        if not isinstance(section, dict):
            continue
        sec_key = str(section.get("key") or "")
        entries = []
        for item in section.get("items") or []:
            if not isinstance(item, dict):
                continue
            label = str(item.get("label") or item.get("script") or item.get("key") or "").strip()
            if not label:
                continue
            if item.get("key"):
                entries.append(("\U0001F4F6", label, "op:" + str(item["key"])))
            elif item.get("script"):
                name = str(item["script"])
                if available is not None and name not in available:
                    continue
                entries.append(("\U0001F9E9", label, "run:" + name[:56]))
        if sec_key == "platform":
            if not entries:
                entries = [("\U0001F9E9", str(section.get("label") or sec_key), "sec:" + sec_key)]
            platforms = entries
        elif entries:
            services.extend(entries)
    if platforms:
        panel.PLATFORMS = platforms
    if services:
        panel.SERVICES = services
    return {"platforms": len(platforms), "services": len(services)}


def setup(send, edit, answer, member, photo, owner_id=None, store_path=None, me=None, menu=None, available=None):
    """بندّه من app.py مرة واحدة بعد ما البوت يقوم."""
    global _SEND, _EDIT, _ANSWER, _MEMBER, _PHOTO, _ME, _READY
    _SEND, _EDIT, _ANSWER, _MEMBER, _PHOTO, _ME = send, edit, answer, member, photo, me
    if store_path:
        panel.configure(path=store_path)
    if owner_id:
        # الأدمن والمالك بتاع البوت هو صاحب البوت، مش الرقم المكتوب في الملف
        panel.configure(admin_id=owner_id, owner_id=owner_id)
    set_catalog(menu, available)
    panel.register(_BRIDGE, home_callback=HOME_CALLBACK)
    _READY = True
    return True


def ready():
    return _READY


def is_own_callback(data):
    """زرار من أزرار القسم ده؟"""
    return isinstance(data, str) and (
        data.startswith("acc_") or data.startswith("kpanel_"))


def command_handler(name):
    """دالة الأمر: بناخد أول كلمة بس عشان الأوامر اللي معاها باراميتر (‎/code X، ‎/ban 555) تشتغل."""
    parts = str(name or "").strip().split()
    if not parts:
        return None
    return _COMMANDS.get(parts[0].lstrip("/").split("@")[0].lower())


def gate_block(user_id):
    """None لو المستخدم عدّى، أو شاشة الانضمام لو لسه مشتركش.

    الأدمن وصاحب البوت بيمرّوا على طول من جوه الملف نفسه.
    """
    try:
        block = panel.must_join(user_id, _BRIDGE)
    except Exception as exc:      # noqa: BLE001
        print("⚠️ بوابة: فحص فشل | user=%s | %s" % (user_id, exc), flush=True)
        return None
    if block:
        print("بوابة: %s ممنوع | missing=%s | unsure=%s"
              % (user_id, block.get("missing"), block.get("unsure")), flush=True)
    return block


def _command_of(msg):
    text = (msg or {}).get("text") or ""
    first = text.strip().split(" ")[0] if text.strip() else ""
    return first.lstrip("/").split("@")[0].lower()


def handle_command(msg, handler):
    """بينادي أمر من أوامر الملف على رسالة تيليجرام الخام."""
    message = _Message(msg)
    if _command_of(msg) in GATED_COMMANDS:
        block = gate_block(message.from_user.id)
        if block:
            _SEND(message.chat.id, block["text"], _markup(block.get("markup")), True)
            return True
    handler(message)
    return True


def handle_text(msg):
    """نص حر: بس لو الملف مستني رد على سؤال (كود/بث/إلخ)."""
    message = _Message(msg)
    for func, handler in list(_TEXT):
        try:
            if func is not None and not func(message):
                continue
        except Exception:
            continue
        try:
            handler(message)
            return True
        except Exception as exc:      # noqa: BLE001
            print("⚠️ قسم الحساب أمر:", exc, flush=True)
            return False
    return False


def handle_callback(cb):
    """زرار acc_* أو kpanel_*."""
    call = _Call(cb)
    chat_id = call.message.chat.id
    message_id = call.message.message_id
    # بوابة الاشتراك: شاشة حسابي، وزرار «تحققت» بعد الانضمام
    if call.data in GATED_CALLBACKS or call.data == "acc_check":
        block = gate_block(call.from_user.id)
        if block and block.get("unsure"):
            # البوت مش قادر يقرا العضوية: بنقفل وبنقول للأدمن، مش بنعدّي
            print("⚠️ بوابة: مش قادر أتأكد | user=%s | %s"
                  % (call.from_user.id, block.get("missing") or "unsure"), flush=True)
        if block:
            print("بوابة: %s لسه محتاج يشترك في %s" % (call.from_user.id,
                                                      block.get("missing") or "غير معروف"), flush=True)
            _EDIT(chat_id, message_id, block["text"], _markup(block.get("markup")))
            _ANSWER(call.id, "لازم تشترك الأول.", True)
            return True
        if call.data == "acc_check":
            _ANSWER(call.id, "تمام، اتأكدت من الاشتراك.", True)
            text, markup = panel.screen("account", call.from_user.id, call.from_user)
            _EDIT(chat_id, message_id, text, _markup(markup))
            return True
    for func, handler in list(_CALLBACKS):
        try:
            if func is not None and not func(call):
                continue
        except Exception:
            continue
        try:
            handler(call)
            return True
        except Exception as exc:      # noqa: BLE001
            print("⚠️ قسم الحساب زرار %s:" % (call.data,), exc, flush=True)
            return False
    return False


def account_button():
    """الزرار الوحيد اللي بيظهر في قايمة البوت."""
    return {"text": "\U0001F464 حسابي", "callback_data": ACCOUNT_CALLBACK}


PROOFS_PLATFORM_LABEL = "SPX — الثقافة المالية"
PROOF_RUN_PLATFORMS = {"spx_solve": PROOFS_PLATFORM_LABEL}


def gate_selftest(owner_id=None):
    """بيسجّل في اللوج نتيجة فحص العضوية لكل قناة — عشان نعرف البوت أدمن ولا لأ."""
    try:
        channels = panel.required_channels()
    except Exception as exc:      # noqa: BLE001
        print("⚠️ بوابة: مفيش قنوات |", exc, flush=True)
        return
    print("بوابة: القنوات المطلوبة = %s" % ([c.get("id") for c in channels] or "مفيش"), flush=True)
    if owner_id:
        for channel in channels:
            state = panel._member_state(_BRIDGE, channel.get("id"), owner_id)
            print("بوابة: %s -> %s (owner)" % (channel.get("id"), state), flush=True)


def run_permission(user_id):
    """قبل أي تشغيل: بيخصم محاولة ويقول النتيجة.

    ok / maintenance / banned / empty. أي مشكلة في البيانات بتعدّي (fail-open)
    عشان البوت مايقفلش على الناس بسبب ملف.
    """
    uid = int(user_id)
    try:
        if panel.maintenance_on():
            return "maintenance"
        record = panel.get_user(uid)
        if record is None:
            panel.register_start(uid)
            record = panel.get_user(uid) or {}
        if record.get("banned"):
            return "banned"
        return "ok" if panel.spend_attempt(uid) else "empty"
    except Exception as exc:      # noqa: BLE001
        print("⚠️ المحاولات:", exc, flush=True)
        return "ok"


def attempts_left(user_id):
    """رصيد المحاولات الحالي."""
    try:
        return panel.attempts_balance(user_id)
    except Exception:
        return None


def note_task_done(user_id):
    """مهمة خلصت بنجاح — بيزوّد عدّاد المهام."""
    try:
        return panel.bump_task_done(user_id)
    except Exception:
        return None


def post_test_proof():
    """كارت إثبات تجريبي على قناة الإثباتات، وبيرجع نتيجة المحاولة."""
    try:
        channel = panel.proofs_channel()
    except Exception as exc:
        return {"ok": False, "channel": None, "error": str(exc)}
    if not channel:
        return {"ok": False, "channel": None,
                "error": "مفيش قناة إثباتات متظبطة (PROOFS_CHANNEL)."}
    try:
        text = panel.proof_text(0, "اختبار", "اختبار", "0", 1, 1, 1, 1)
        _SEND(channel, text, None, False)
        return {"ok": True, "channel": str(channel), "error": None}
    except Exception as exc:
        return {"ok": False, "channel": str(channel), "error": str(exc)}


def proof_run_text(platform, chat_id, student_name, done, total, chapters, reviews, tests, seconds, task_no=None):
    """كارت إثبات لسكريبت خلّص شغل: نفس شكل كارت الملف، بس بأرقام السكريبت."""
    return (
        "🏆 New Proof\n"
        + panel.SEP
        + "\n📌 البند: %s\n"
        "🗂 البيانات: %s\n"
        "👤 الطالب: %s | %s\n"
        "🎓 المنصة: %s\n"
        "✅ المواد اللي خلصت: %s/%s\n"
        "📚 دروس: %s | مراجعات: %s | اختبارات: %s\n"
        "⏱ الوقت: %s ثانية\n"
        "📅 التاريخ: %s"
        % (task_no if task_no else "—", platform, student_name or "—", chat_id, platform,
           done, total, chapters, reviews, tests, seconds, panel._fmt_date())
    )


def parse_run_output(output):
    """بياخد أرقام السكريبت من سطور الخلاصة اللي بيطبعها."""
    import re
    text = output or ""
    found = {"name": "", "done": 0, "total": 0, "chapters": 0, "reviews": 0, "tests": 0}
    match = re.search(r"أهلاً (.+?) ✅", text)
    if match:
        found["name"] = match.group(1).strip()
    match = re.search(r"المواد: (\d+) من (\d+) خلصت", text)
    if match:
        found["done"], found["total"] = int(match.group(1)), int(match.group(2))
    match = re.search(r"الدروس: (\d+) \| المراجعات: (\d+) \| الاختبارات: (\d+)", text)
    if match:
        found["chapters"], found["reviews"], found["tests"] = (int(match.group(1)),
                                                                int(match.group(2)),
                                                                int(match.group(3)))
    return found


def post_run_proof(name, chat_id, output, seconds):
    """بعد ما سكريبت يخلص: بينشر كارت إثبات في القناة، لو ليه قناة وخلص مادة."""
    platform = PROOF_RUN_PLATFORMS.get(str(name))
    if not platform:
        return None
    try:
        channel = panel.proofs_channel()
    except Exception:
        return None
    if not channel:
        return None
    data = parse_run_output(output)
    if data["done"] <= 0:
        return None
    try:
        task_no = panel.next_run_no(chat_id)
    except Exception:
        task_no = None
    text = proof_run_text(platform, chat_id, data["name"], data["done"], data["total"],
                          data["chapters"], data["reviews"], data["tests"], seconds,
                          task_no=task_no)
    try:
        _SEND(channel, text, None, False)
        return True
    except Exception:
        return False


def on_start(msg):
    """تسجيل الدخول وربط الدعوة لو الرسالة جاية من لينك ref_..."""
    if not _READY:
        return None
    user = (msg or {}).get("from") or {}
    user_id = user.get("id")
    if not user_id:
        return None
    payload = panel.start_payload((msg or {}).get("text") or "")
    try:
        return panel.register_start(
            user_id,
            first_name=user.get("first_name") or "",
            last_name=user.get("last_name") or "",
            username=user.get("username") or None,
            payload=payload,
        )
    except Exception:
        return None
