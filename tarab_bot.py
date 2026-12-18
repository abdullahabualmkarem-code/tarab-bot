#!/usr/bin/env python3
"""صياد الطرب: بوت يدور أغاني طرب عراقي غير معروفة ويرسلها على التلقرام.
يشتغل مرة وحدة كل ما ينادى (GitHub Actions يناديه كل ساعة) ويحفظ حالته في state.json.
ما يحتاج مكتبات خارجية."""
import json, os, random, re, sys, time, uuid, urllib.parse, urllib.request
import html as html_lib
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "config.json"), encoding="utf-8"))
STATE_PATH = os.path.join(HERE, "state.json")
YT_KEY = os.environ.get("YT_KEY", "").strip()
TG_TOKEN = os.environ.get("TG_TOKEN", "").strip()
CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()
NOW = datetime.now(timezone.utc)
UA = {"User-Agent": "tarab-hunter-bot/1.0"}


def log(*a):
    print(*a, flush=True)


def load_state():
    try:
        s = json.load(open(STATE_PATH, encoding="utf-8"))
    except Exception:
        s = {}
    for k, v in {"done": [], "cycle": 0, "after": None, "cycle_start": NOW.isoformat(),
                 "cands": {}, "sent": [], "marks": {}, "extra_names": [], "removed_names": [],
                 "good_ch": {}, "bad_ch": {}, "ia_done": [], "files": [], "wb_done": [],
                 "tg_offset": 0, "quota_day": "", "quota": 0, "paused": False,
                 "art": {}, "art_ids": [], "art_sent": 0, "art_wiki_done": False, "art_mine_done": [], "blocked_art": [], "file_keys": []}.items():
        s.setdefault(k, v)
    return s


def save_state(s):
    s["sent"] = s["sent"][-200000:]
    tmp = STATE_PATH + ".tmp"
    json.dump(s, open(tmp, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    os.replace(tmp, STATE_PATH)


def http(url, data=None, headers=None, timeout=60, raw=False):
    h = dict(UA)
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
    return b if raw else json.loads(b.decode("utf-8"))


# ---------------- Telegram ----------------
def tg(method, **params):
    if not TG_TOKEN:
        return None
    body = json.dumps(params, ensure_ascii=False).encode("utf-8")
    try:
        return http(f"https://api.telegram.org/bot{TG_TOKEN}/{method}", body,
                    {"Content-Type": "application/json"})
    except urllib.error.HTTPError as e:
        log("telegram error", method, e.code, e.read()[:300])
    except Exception as e:
        log("telegram error", method, e)
    return None


def tg_audio(chat, data, filename, caption, title, markup=None, performer=None):
    b = "----tarab" + uuid.uuid4().hex
    parts = []

    def field(name, val):
        parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode("utf-8"))
    field("chat_id", chat)
    if markup:
        field("reply_markup", json.dumps(markup, ensure_ascii=False))
    field("caption", caption[:1000])
    field("title", title[:100])
    if performer:
        field("performer", performer[:100])
    safe = re.sub(r'[\r\n"]', " ", filename)[:120] or "song.mp3"
    parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"{safe}\"\r\n"
                 f"Content-Type: audio/mpeg\r\n\r\n".encode("utf-8") + data + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    try:
        return http(f"https://api.telegram.org/bot{TG_TOKEN}/sendAudio", b"".join(parts),
                    {"Content-Type": f"multipart/form-data; boundary={b}"}, timeout=180)
    except urllib.error.HTTPError as e:
        log("sendAudio error", e.code, e.read()[:300])
    except Exception as e:
        log("sendAudio error", e)
    return None


def names(s):
    fam = {norm_ar(x) for x in FAMOUS_AR + FAMOUS_ARAB}
    out = [n for n in CFG["names"] + s["extra_names"] if n not in s["removed_names"] and norm_ar(n) not in fam]
    return list(dict.fromkeys(out))


HELP = ("أوامر صياد الطرب:\n"
        "/add اسم1، اسم2 ← يضيف أسماء\n/del اسم1، اسم2 ← يشيل أسماء ويمنع أغانيهم\n/names ← الأسماء الحالية\n"
        "/stats ← الإحصائيات\n/pause ← يوقف صيد الأغاني ويركز على صيد أسماء الفنانين\n/resume ← يرجع صيد الأغاني\n"
        "/year 2012 ← أغاني سنة وحدة بس · /year off ← كل السنين\n/artists ← إحصائيات صيد الأسماء\n/status ← حالة البوت كاملة (بغدادي ويوتيوب)\n\n"
        "بقوائم الفنانين: اضغط /a12 يضيف الاسم كامل، و /f12 يضيف اسم العائلة بس.\n\n"
        "تحت كل أغنية: ❤️ تعجبني (يقدّم القناة) و ❌ مو طرب (يأخرها).\n"
        "ملاحظة: البوت يقرأ رسايلك كل ساعة، فالرد يتأخر شوي.")


def handle_updates(s):
    global CHAT_ID
    res = tg("getUpdates", offset=s["tg_offset"], timeout=0, allowed_updates=["message", "callback_query"])
    if not res or not res.get("ok"):
        return
    for u in res["result"]:
        s["tg_offset"] = u["update_id"] + 1
        if "callback_query" in u:
            cq = u["callback_query"]
            if CHAT_ID and str(cq["message"]["chat"]["id"]) != CHAT_ID:
                continue
            act, _, vid = cq.get("data", "").partition(":")
            if act == "b" and vid.isdigit() and int(vid) < len(s["file_keys"]):
                k = s["file_keys"][int(vid)]
                if k not in s["blocked_art"]:
                    s["blocked_art"].append(k)
                s["files"] = [f for f in s["files"] if artist_key(f) != k]
                tg("answerCallbackQuery", callback_query_id=cq["id"], text="شلته ✔")
                tg("editMessageReplyMarkup", chat_id=cq["message"]["chat"]["id"], message_id=cq["message"]["message_id"],
                   reply_markup={"inline_keyboard": [[{"text": "🚫 شلت " + k, "callback_data": "x:0"}]]})
                continue
            if act not in ("l", "n") or vid in s["marks"]:
                tg("answerCallbackQuery", callback_query_id=cq["id"], text="مسجلة من قبل ✔")
                continue
            c = s["cands"].get(vid, {})
            ch = c.get("ch")
            s["marks"][vid] = act
            if ch:
                bucket = "good_ch" if act == "l" else "bad_ch"
                s[bucket][ch] = s[bucket].get(ch, 0) + 1
                if act == "l":
                    note_channel(s, c.get("cid", ""), ch, 3, liked=True)
            tg("answerCallbackQuery", callback_query_id=cq["id"], text="تمام ✔")
            kb = (cq["message"].get("reply_markup") or {}).get("inline_keyboard", [])
            for row in kb:
                for btn in row:
                    if btn.get("callback_data", "")[2:] == vid:
                        btn["text"] = ("✅" if act == "l" else "🚫") if btn["callback_data"].startswith(act) else "·"
                        btn["callback_data"] = "x:" + vid
            if kb:
                tg("editMessageReplyMarkup", chat_id=cq["message"]["chat"]["id"],
                   message_id=cq["message"]["message_id"], reply_markup={"inline_keyboard": kb})
            continue
        m = u.get("message") or {}
        chat = str(m.get("chat", {}).get("id", ""))
        text = (m.get("text") or "").strip()
        if not chat or not text:
            continue
        if not CHAT_ID:
            tg("sendMessage", chat_id=chat, text=f"هلا! رقم المحادثة حقك: {chat}\nحطه بـ GitHub Secrets باسم TG_CHAT_ID")
            continue
        if chat != CHAT_ID:
            continue
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd == "/add":
            new = [x.strip() for x in re.split(r"[،,\n]", arg) if x.strip()]
            for n in new:
                if n in s["removed_names"]:
                    s["removed_names"].remove(n)
                if n not in names(s):
                    s["extra_names"].append(n)
            BLOCKED[0] = [norm_ar(x) for x in s["removed_names"]]
            tg("sendMessage", chat_id=CHAT_ID, text=(f"ضفت {len(new)} اسم ✅ (المجموع الحين: {len(names(s))})" if new else "اكتب الاسم بعد /add"))
        elif cmd == "/del":
            gone = [x.strip() for x in re.split(r"[،,\n]", arg) if x.strip()]
            for n in gone:
                if n in s["extra_names"]:
                    s["extra_names"].remove(n)
                if n not in s["removed_names"]:
                    s["removed_names"].append(n)
            BLOCKED[0] = [norm_ar(x) for x in s["removed_names"]]
            tg("sendMessage", chat_id=CHAT_ID, text=(f"شلت {len(gone)} اسم 🗑️ ولا راح يجيك لهم شي (المجموع الحين: {len(names(s))})" if gone else "اكتب الاسم بعد /del"))
        elif cmd == "/names":
            nm = names(s)
            tg("sendMessage", chat_id=CHAT_ID, text=f"عدد الفنانين اللي أدور لهم: {len(nm)}")
            chunk = ""
            for n in nm:  # تلقرام ما يقبل أكثر من 4096 حرف بالرسالة
                if len(chunk) + len(n) + 3 > 3800:
                    tg("sendMessage", chat_id=CHAT_ID, text=chunk); chunk = ""
                chunk += n + "، "
            if chunk:
                tg("sendMessage", chat_id=CHAT_ID, text=chunk)
        elif cmd == "/stats":
            liked = sum(1 for v in s["marks"].values() if v == "l")
            tg("sendMessage", chat_id=CHAT_ID, text=(
                f"الدورة رقم {s['cycle'] + 1}\nبحوث خلصت بهالدورة: {len(s['done'])} من {len(all_queries(s))}\n"
                f"أغاني بالانتظار: {sum(1 for k in s['cands'] if k not in set(s['sent']))}\n"
                f"ملفات بالانتظار: {len(s['files'])}\nأرسلت: {len(s['sent'])} · عجبتك: {liked}\n"
                f"نقاط يوتيوب اليوم: {s['quota']} / 10000"))
        elif cmd == "/pause":
            s["paused"] = True
            tg("sendMessage", chat_id=CHAT_ID, text="وقفت صيد الأغاني ⏸ وصار كل الجهد على صيد أسماء الفنانين 🎤\n/resume عشان أرجع الأغاني")
        elif cmd == "/resume":
            s["paused"] = False
            tg("sendMessage", chat_id=CHAT_ID, text="رجع صيد الأغاني ▶️ (وصيد الأسماء مستمر بشويش)")
        elif re.fullmatch(r"/[af]\d+", cmd):
            i = int(cmd[2:])
            if i < len(s["art_ids"]):
                full = s["art_ids"][i]
                n = full if cmd[1] == "a" else family(full)
                if n in s["removed_names"]:
                    s["removed_names"].remove(n)
                if n not in names(s):
                    s["extra_names"].append(n)
                tg("sendMessage", chat_id=CHAT_ID, text="ضفت للبحث: " + n)
        elif cmd == "/year":
            a = arg.strip()
            if a.isdigit() and 2000 <= int(a) <= NOW.year:
                s["only_year"] = int(a)
                ONLY_YEAR[0] = int(a)
                s["done"] = [q for q in s["done"] if not q.endswith(a)]
                tg("sendMessage", chat_id=CHAT_ID, text=f"📅 تمام، من الحين يوتيوب يرسل أغاني {a} بس.\n/year off عشان ترجعه طبيعي")
            else:
                s["only_year"] = None
                ONLY_YEAR[0] = None
                tg("sendMessage", chat_id=CHAT_ID, text="📅 رجع طبيعي، كل السنين ✅")
        elif cmd == "/status":
            bg = s.get("bg", {})
            tg("sendMessage", chat_id=CHAT_ID, text=(
                f"📦 بغدادي:\nأقسام بالطابور: {len(bg.get('cat_queue', []))} · فنانين لقيتهم: {len(bg.get('singers', []))}\n"
                f"فنانين فتحتهم: {bg.get('singers_done', 0)} · صفحات أغاني: {bg.get('song_pages', 0)} · ملفات لقيتها: {bg.get('audio_found', 0)}\n"
                f"ملفات بالانتظار: {len([f for f in s['files'] if f.get('bag')])}\nآخر خطأ: {bg.get('last_err', 'ما فيه')}\n\n"
                f"🎵 يوتيوب: أغاني بالانتظار: {sum(1 for k in s['cands'] if k not in set(s['sent']))} · نقاط اليوم: {s['quota']}/10000\n"
                f"📺 قنوات طرب: {sum(1 for c in s.get('chans', {}).values() if c['pts'] >= 2)} · خلصت قراءتها: {sum(1 for c in s.get('chans', {}).values() if c['done'])}\n"
                f"🤖 Claude: {'شغال' if AI_KEY else 'مو مفعّل (ناقص ANTHROPIC_API_KEY)'}\n"
                f"🎤 أسماء لقيتها: {len(s['art_ids'])} · أرسلت: {s['art_sent']}\n"
                f"الوضع: {'⏸ موقف (أسماء + بغدادي بس)' if s['paused'] else '▶️ شغال (كل شي)'}"))
        elif cmd == "/artists":
            st = s["art_mine_done"]
            tg("sendMessage", chat_id=CHAT_ID, text=(
                f"أسماء لقيتها: {len(s['art_ids'])} · أرسلت لك: {s['art_sent']}\n"
                f"بحوث أسماء بيوتيوب: {len(st)} من {len(mine_queries())}"))
        else:
            tg("sendMessage", chat_id=CHAT_ID, text=HELP)


# ---------------- YouTube ----------------
def name_queries(n):
    cy = NOW.year
    out = []
    out.append(f"{n} حصريا")  # ما نبحث بالاسم لحاله: يجيب أي شي مو أغاني
    out += [f"{n} {w}" for w in ("طرب", "حزين")]
    out.append(f"{n} جديد")
    out += [f"{n} {y}" for y in range(CFG["focus_from"], CFG["focus_to"] + 1)]
    if CFG.get("search_current_year", True):
        out += [f"{n} {cy}", f"{n} حصريا {cy}"]
    return out


def all_queries(s):
    """بالتناوب: أول بحث لكل الأسماء، بعدها ثاني بحث لكلهم... عشان كل اسم ياخذ نصيبه."""
    oy = s.get("only_year")
    if oy:
        lists = []
        fams_done = set()
        for n in names(s):
            l = [f"{n} {oy}", f"{n} حصريا {oy}", f"{n} توزيع جديد {oy}", f"{n} جديد {oy}", f"{n} official {oy}", f"{n} حصري {oy}"]
            fam = family(n) if len(n.split()) > 1 else None
            if fam and fam not in fams_done and fam.startswith("ال"):
                fams_done.add(fam)
                l.insert(1, f"{fam} {oy}")
                l.insert(3, f"{fam} حصريا {oy}")
            lists.append(l)
    else:
        lists = [name_queries(n) for n in names(s)]
    out = []
    for i in range(max((len(l) for l in lists), default=0)):
        for l in lists:
            if i < len(l):
                out.append(l[i])
    return list(dict.fromkeys(out))


def query_name(q, s):
    best = None
    for n in names(s):
        if q == n or q.startswith(n + " "):
            if not best or len(n) > len(best):
                best = n
    return best


def yt(path, **params):
    params["key"] = YT_KEY
    return http("https://www.googleapis.com/youtube/v3/" + path + "?" + urllib.parse.urlencode(params))


def dur(s):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    return sum(int(x or 0) * k for x, k in zip(m.groups(), (3600, 60, 1))) if m else 0


def title_year(t):
    m = re.search(r"20[0-2]\d", t)
    return int(m.group()) if m else None


JUNK = ["صدريات", "صدرية", "صدريه", "شيله", "شيلة", "شيلات", "داعش", "كورونا", "وزاره", "وزارة", "تكبيرات", "تكبير", "مزمار", "شعبي", "مصري", "مصريه", "روقان", "حمص", "المنتخب", "كاس العالم", "كأس العالم",
        "تصفيات", "مباراه", "مباراة", "بمناسبه", "بمناسبة", "تهنئه", "تهنئة", "رد على", "ردا على", "صدام", "البعث",
        "سياسي", "سياسيه", "انتخابات", "ثوره", "ثورة", "تشرين", "الحشد", "شهيد", "شهداء", "رثاء", "مولد", "نشيد",
        "انشوده", "انشودة", "اناشيد", "حفله", "حفلة", "حفلات", "مقام", "مقامات", "لايف", "سهره", "سهرة", "عرس", "اعراس", "زفه", "زفة", "زفات",
        "مباشر", "بث مباشر", "كونسرت", "مسرح", "فرح ", "مهرجان", "دبكات", "ردح",
        "شيعي", "شيعيه", "شيعية", "كربلاء", "كربلا", "الكاظم", "استشهاد", "ولادة الامام", "مولد الامام", "السيدة زينب",
        "الزهراء", "ابو الفضل", "ابا الفضل", "العباس", "الكفيل", "قمر بني هاشم", "النجف الاشرف", "يا علي", "حيدر الكرار",
        "معزوفه", "معزوفة", "معزوفات", "عزف", "موسيقى فقط", "موسيقى بدون", "بدون كلمات", "موسيقى هادئه", "موسيقى هادئة",
        "كاريوكي", "قصيده", "قصيدة", "قصائد", "شعر شعبي", "شعر عراقي", "شعر حزين", "شعر شعبى", "ابيات", "الشاعر",
        "شاعر", "هوسه", "هوسة", "هوسات", "دارمي", "خواطر", "اشعار", "أشعار", "لطمية", "لطميه", "لطميات", "رادود", "الرادود", "رواديد", "حسيني", "حسينيه", "حسينية", "موكب", "مواكب",
        "نعي", "عزاء", "محرم", "عاشوراء", "ياحسين", "يا حسين", "ابا عبدالله", "اباعبدالله", "يا زهراء", "يازهراء",
        "يا علي مدد", "قصيده حسينيه", "قصيدة حسينية", "مجلس عزاء", "زيارة الاربعين", "زياره الاربعين", "اهل البيت",
        "الامام الحسين", "الامام علي", "المهدي", "ردة حسينية", "شور حسيني", "راب", "الراب", "هيب هوب", "هب هوب", "تراب ", "دريل", "فري ستايل", "فريستايل", "دس تراك", "مهرجان",
        "مترجمة", "مترجمه", "مترجم", "تركي", "تركيه", "تركية", "turkish", "türk", "turkce", "hindi", "هندي", "هنديه",
        "كردي", "كرديه", "kurdish", "farsi", "فارسي", "ايراني", "persian", "english sub", "lyrics translation",
        "shorts", "#short", "tiktok", "تيك توك", "ستوري", "حالات واتس", "حالات وتس", "status", "ستوريات",
        "موال", "مواويل", "ابوذية", "ابوذيه", "قران", "قرآن", "سورة", "سوره", "القارئ", "القارى", "تلاوة", "تلاوه", "دعاء", "خطبة", "محاضرة", "تعلم", "رسم",
        "درس", "شرح", "كلمة", "كلمه", "لقاء", "مقابلة", "مقابله", "برنامج", "حلقة", "حلقه", "اخبار", "أخبار", "تقرير",
        "لعبة", "لعبه", "game", "gameplay", "spider", "سبايدر", "ماين كرافت", "minecraft", "طبخ", "وصفة", "مباراة",
        "اهداف", "أهداف", "فلوق", "vlog", "انتخاب", "مؤتمر", "ندوة", "بودكاست", "podcast", "tutorial", "unboxing"]


SIGNAL_WORDS = ["حصريا", "حصري", "جديد", "جديده", "جديدة", "الفنان", "فنان", "توزيع", "اغنيه", "اغنية", "اغاني",
                "official", "exclusive", "new song", "video clip", "music video", "7sryan", "hasriyan", "jdid", "jadeed"]

# مطابقة الاسم لو العنوان بالانقليزي المعرّب (Haider Murad = حيدر مراد)
AR2LAT = {"ح": "h", "ه": "h", "خ": "h", "ك": "k", "ق": "k", "س": "s", "ص": "s", "ث": "s", "ش": "s", "ت": "t", "ط": "t",
          "ة": "h", "د": "d", "ض": "d", "ذ": "z", "ظ": "z", "ز": "z", "ج": "j", "غ": "j", "ف": "f", "ب": "b", "ل": "l",
          "م": "m", "ن": "n", "ر": "r", "پ": "b", "چ": "s", "گ": "j", "ڤ": "f"}


def skel_ar(w):
    out = "".join(AR2LAT.get(c, "") for c in norm_ar(w))
    return re.sub(r"(.)\1+", r"\1", out)


def skel_lat(t):
    t = t.lower()
    for a, b in (("kh", "h"), ("sh", "s"), ("ch", "s"), ("th", "t"), ("dh", "z"), ("gh", "j"), ("ph", "f"),
                 ("q", "k"), ("c", "k"), ("g", "j"), ("x", "ks"), ("v", "f"), ("p", "b"),
                 ("7", "h"), ("5", "h"), ("6", "t"), ("9", "k"), ("8", "k"), ("3", ""), ("2", "")):
        t = t.replace(a, b)
    t = re.sub(r"[aeiouyw'`]", "", t)
    t = re.sub(r"[^a-z]", "", t)
    return re.sub(r"(.)\1+", r"\1", t)


def latin_match(name, title):
    ns = skel_ar(name.replace(" ", ""))
    if len(ns) < 4 or not re.search(r"[a-zA-Z]", title):
        return False
    return ns in skel_lat(title)


def has_signal(title):
    t = norm_ar(title)
    if any(norm_ar(w) in t for w in SIGNAL_WORDS):
        return True
    return any(2000 <= int(y) <= NOW.year for y in re.findall(r"(?<!\d)(20\d\d)(?!\d)", title))


TARAB_WORDS = ["طرب", "طربيه", "طربية", "حزين", "حزينه", "حزينة", "جلسه", "جلسة", "عود", "ريفي", "شجن", "عراقي",
               "عراقيه", "عراقية", "بغداد", "البصره", "البصرة", "ناصريه", "الناصرية", "العماره", "سماعي"]


def clear_title(t):
    """عنوان واضح: فيه عربي، مو طويل ومليان هاشتاقات وإيموجي."""
    if len(re.findall(r"[\u0600-\u06FF]", t)) < 4 and not re.search(r"[A-Za-z]{3,}", t):
        return False
    if t.count("#") >= 3 or len(t) > 110:
        return False
    emojis = len(re.findall(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", t))
    return emojis <= 3


REUPLOAD_WORDS = ["اغنيه حزينه", "اغنية حزينة", "اغنيه عراقيه حزينه", "اغنية عراقية حزينة", "اجمل اغنيه", "اجمل اغنية",
                  "اروع", "روعه", "روعة", "تحفه", "تحفة", "لا تفوتكم", "لايفوتك", "تخبل", "يخبل", "حالات", "مقاطع",
                  "اغاني حزينه", "اغاني حزينة", "اقوى اغنيه", "اقوى اغنية", "ترند", "تريند"]


def song_score(v, s):
    """الأحلى أول: تفاعل الناس (لايكات وتعليقات مقابل المشاهدات) + عنوان واضح + كلمات طرب. مو الأقل مشاهدات."""
    views = max(v["v"], 1)
    sc = (v["l"] + 4 * v["c"] + 1) / views * 1000
    if 300 <= views <= 20000:
        sc *= 1.5
    t = norm_ar(v["t"])
    if re.search(r"\s[-–|]\s", v["t"]):
        sc *= 1.3  # شكل "الفنان - الأغنية"
    if any(norm_ar(w) in t for w in TARAB_WORDS):
        sc *= 1.5
    ty = title_year(v["t"]) or int(v["at"][:4])
    if CFG["focus_from"] <= ty <= CFG["focus_to"]:
        sc *= 1.4
    if any(norm_ar(w) in t for w in REUPLOAD_WORDS):
        sc *= 0.25  # غالباً واحد ناشرها من مكان ثاني
    n = v.get("n")
    if n and all(norm_ar(w) in norm_ar(v.get("ch", "")) for w in n.split()):
        sc *= 2  # قناة الفنان نفسه
    sc *= 1 + 0.7 * s["good_ch"].get(v["ch"], 0)
    sc /= 1 + 1.5 * s["bad_ch"].get(v["ch"], 0)
    return sc


def norm_ar(t):
    t = (t or "").lower()
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ة", "ه"), ("ى", "ي"), ("ـ", ""), ("ظ", "ض"), ("ؤ", "و"), ("ئ", "ي")):
        t = t.replace(a, b)
    return re.sub(r"[\u064b-\u0652]", "", t)


ONLY_YEAR = [None]
DEADLINE = [time.time() + 3600]  # آخر وقت للتشغيلة
BLOCKED = [[]]  # أسماء انشالت بـ /del: ما ينرسل لهم شي
DESC_JUNK = ["تصويري", "تصوير موبايل", "تصوير الموبايل", "تصوير جوال", "حفل ", "حفلة", "حفله", "لايف", "مسرح", "عرس",
             "زفه", "زفة", "مقام", "لطميه", "لطمية", "رادود", "قصيده", "قصيدة", "الشاعر", "تسجيل مباشر", "بث مباشر",
             "من الحفل", "من حفل", "جلسه خاصه", "جلسة خاصة", "concert", "live"]


def desc_bad(d):
    if not d:
        return False
    t = norm_ar(d)
    # عبارات إعلانية عادية بالوصف ما تعني إن المقطع حفلة
    for ok in ("لحجز الحفلات", "لحجز الحفلات والاعراس", "حجز الحفلات", "للحفلات", "للحفلات والاعراس", "الحفلات والاعراس",
               "حفلات واعراس", "للاعراس", "live stream", "لحجز", "للحجز"):
        t = t.replace(norm_ar(ok), " ")
    return any(norm_ar(w) in t for w in DESC_JUNK)


def keep(v):
    mins = v["d"] / 60
    if v["v"] > CFG["max_views"] or mins < CFG["min_minutes"] or mins > min(CFG["max_minutes"], 6):  # أكثر من 6 دقايق غالباً مو أغنية
        return False
    if v["v"] < CFG.get("min_views", 150):
        return False
    text = norm_ar(v["t"] + " " + v.get("ch", ""))
    for w in (v.get("n") or "").split():  # لو اسم الفنان نفسه فيه كلمة ممنوعة (مثل "الشاعر") لا تحسبها
        text = text.replace(norm_ar(w), " ")
    if any(norm_ar(j) in text for j in JUNK):
        return False
    full = norm_ar(v["t"] + " " + v.get("ch", ""))
    if any(b and b in full for b in BLOCKED[0]):
        return False  # فنان مشهور شلناه
    if re.search(r"(?i)\b(rap|rapper|hip ?hop|trap|drill|freestyle|diss|cypher|mahraganat|mahragan|latmiya|latmiyat|latmyat|radood|radud|noha|nohay|hussaini|husseini|muharram|ashura|ya hussain|ya hussein|live|concert|hafla|haflat|wedding|instrumental|karaoke|music only|oud solo|poem|poetry)\b", v["t"] + " " + v.get("ch", "")):
        return False  # ما يبي راب
    if desc_bad(v.get("desc", "")):
        return False
    if not clear_title(v["t"]):
        return False
    # لازم العنوان فيه: حصريا أو جديد أو Official أو سنة (مثل 2012)
    if not has_signal(v["t"]):
        return False
    oy = ONLY_YEAR[0]
    if oy:  # وضع سنة وحدة (أمر /year)
        ty = title_year(v["t"])
        if (ty and ty != oy) or (not ty and not v.get("at", "").startswith(str(oy))):
            return False
    n = v.get("n")
    if n:
        title = norm_ar(v["t"])
        in_title = all(norm_ar(w) in title for w in n.split()) or latin_match(n, v["t"])
        in_ch = all(norm_ar(w) in norm_ar(v.get("ch", "")) for w in n.split())
        word_sig = any(norm_ar(w) in title for w in SIGNAL_WORDS)
        # اسم الفنان بالعنوان، أو بالقناة بشرط فيه حصريا/جديد/Official (مو سنة بس)
        if not (in_title or (in_ch and word_sig)):
            return False
    allt = " " + norm_ar(v["t"] + " " + v.get("ch", "") + " " + v.get("desc", "")) + " "
    tt = " " + norm_ar(v["t"]) + " "
    if any(norm_ar(w) in allt for w in NOT_IRAQI) or re.search(r"(?i)egypt|masry|lebanon|morocc|tunis|algeri|sudan|yemen|syria", v["t"] + " " + v.get("ch", "")):
        return False  # مصري / لبناني / مغربي ... مو عراقي
    if any(f" {norm_ar(w)} " in tt for w in EGY_WORDS):
        return False  # لهجة مصرية/شامية بالعنوان (مش، ده، ازاي، ليه، مين ...)
    if any(norm_ar(x) in tt for x in FAMOUS_AR + FAMOUS_ARAB if len(x) > 6):
        return False  # مطرب مشهور
    if any(f" {norm_ar(w)} " in tt for w in FAMOUS_FAMILY) or re.search(
            r"(?i)\b(ka[dz]h?[ie]?m|kadm|kathem)\W*(al)?\W*s[ae]h[ie]r|tamer\W*(ashour|hosny|hosni)|amr\W*diab|jassmi|jasmi|"
            r"majid\W*al\W*mohand|nasrat|hussam\W*al\W*rassam|mahmoud\W*al\W*turki|saif\W*nabeel|rahma\W*riad|noor\W*al\W*zain", v["t"]):
        return False  # مشهور (حتى لو الاسم مكتوب غلط أو بالإنجليزي)
    if not n and not any(norm_ar(w) in allt for w in IRAQI_WORDS) and not re.search(r"(?i)iraq", v["t"] + " " + v.get("ch", "") + " " + v.get("desc", "")):
        return False  # ما فيه اسم من فنانينك ولا أي دليل إنها عراقية
    ty = title_year(v["t"])
    return not ty or ty >= CFG["oldest_year"]


FAMOUS_FAMILY = ["الساهر", "الجسمي", "حماقي", "الرويشد", "المهندس ماجد", "نصرت", "الرسام حسام", "كاضم", "كاظم"]
IRAQI_WORDS = ["عراقي", "عراقيه", "العراق", "عراقية", "بغداد", "البصره", "بصراوي", "الموصل", "موصلي", "الناصريه", "العماره",
               "الديوانيه", "السماوه", "الكوت", "الحله", "كربلائي", "النجف", "الانبار", "الرمادي", "الفلوجه", "ديالى", "كركوك",
               "اربيل", "سامراء", "تكريت", "الجنوب", "جنوبي", "ريفي", "منو", "شلون", "هواي", "يمه", "يبه", "خويه", "مضيع"]
NOT_IRAQI = ["مصري", "مصريه", "مصر", "المصري", "لبناني", "لبنانيه", "مغربي", "مغربيه", "تونسي", "جزائري", "ليبي", "سوداني",
             "يمني", "يمنيه", "تركيه", "خليجي", "سعودي", "كويتي", "اماراتي", "سوري", "سوريه", "اردني", "فلسطيني",
             "مهرجان", "مهرجانات", "شعبي", "حماقي", "بلدي"]
EGY_WORDS = ["مش", "ده", "دي", "دا", "كده", "كدا", "ازاي", "دلوقتي", "اوي", "فين", "ليه", "امتى", "مين", "بتاع", "التانى",
             "التاني", "بيصدقك", "عايز", "عاوز", "بحبك", "بقى", "خلاص كده", "اللى"]
FAMOUS_ARAB = ["سعد لمجرد", "حاتم عمور", "دنيا بطمه", "اسماء لمنور", "عبد الوهاب الدكالي", "نعمان لحلو", "سميره سعيد",
               "جنات", "رويدا عطيه", "مياده الحناوي", "صباح فخري", "شادي جميل", "علي الديك", "فارس كرم", "ناصيف زيتون",
               "محمد اسكندر", "عاصي الحلاني", "ملحم بركات", "طلال مداح", "عبادي الجوهر", "خالد عبدالرحمن", "خالد عبد الرحمن",
               "ماجد المهندس", "محمد عبده", "عبدالكريم عبدالقادر", "حسين الجسمي", "ميحد حمد", "عيضه المنهالي", "احمد الهرمي",
               "شمه حمدان", "فايز السعيد", "عمر عبداللات", "ديانا كرزون", "محمد رمضان", "ويجز", "حكيم", "احمد شيبه",
               "عبد الحليم حافظ", "ام كلثوم", "محمد عبد الوهاب", "فريد الاطرش", "وردة", "نجاه", "ليلى مراد", "اسماعيل ياسين",
               "تامر عاشور", "تامر حسني", "عمرو دياب", "محمد حماقي", "حماقي", "محمد فؤاد", "هاني شاكر", "احمد سعد", "مدحت صالح",
               "محمد منير", "حسين الجسمي", "محمد عبده", "راشد الماجد", "عبدالمجيد عبدالله", "عبد المجيد عبدالله", "رابح صقر",
               "اصاله", "احلام", "شيرين", "انغام", "اليسا", "نانسي عجرم", "هيفاء", "وائل كفوري", "وائل جسار", "راغب علامه",
               "جورج وسوف", "ملحم زين", "ناصيف زيتون", "فضل شاكر", "محمد الشحي", "عيضه المنهالي", "ميحد حمد",
               "بلقيس", "ديانا حداد", "نوال الكويتيه", "عبدالله الرويشد", "نبيل شعيل", "فهد الكبيسي", "ماجد المهندس",
               "كاظم الساهر", "رحمه رياض", "سيف نبيل", "نور الزين", "حسام الرسام", "نصرت البدر", "محمود التركي",
               "حاتم العراقي", "علي جاسم", "اصيل هميم", "محمد السالم", "وليد الشامي", "احمد المصلاوي", "شذى حسون",
               "مصطفى العبدالله", "هيثم يوسف", "علي صابر", "اسماعيل الفروجي", "عمر العبدالله", "محمد الفارس"]


def score(v, s):
    ty = title_year(v["t"]) or int(v["at"][:4])
    sc = (v["l"] + 3 * v["c"] + 1) / (v["v"] + 50) * 1000
    if CFG["focus_from"] <= ty <= CFG["focus_to"]:
        sc *= 2
    if NOW - datetime.fromisoformat(v["at"].replace("Z", "+00:00")) < timedelta(days=60):
        sc *= 1.5
    sc *= 1 + 0.5 * s["good_ch"].get(v["ch"], 0)
    sc /= 1 + 1.0 * s["bad_ch"].get(v["ch"], 0)
    return sc


def youtube_search(s):
    if not YT_KEY:
        log("no YT_KEY, skipping YouTube")
        return
    s["cands"] = {k: v for k, v in s["cands"].items() if k in set(s["sent"]) or keep(v)}
    qs = all_queries(s)
    if not qs:
        log("no names yet, skipping YouTube")
        return
    todo = [q for q in qs if q not in set(s["done"])]
    if not todo:  # خلصت الدورة: ابدأ دورة جديدة تدور الجديد بس
        s["cycle"] += 1
        s["after"] = s["cycle_start"]
        s["cycle_start"] = NOW.isoformat()
        s["done"] = []
        todo = qs
        log("new cycle", s["cycle"])
    # بحث عام وحد كل ساعة (يجيب قنوات وأغاني كثيرة) + بحث وحد باسم فنان
    oy = s.get("only_year")
    years = [oy] if oy else list(range(CFG["focus_from"], CFG["focus_to"] + 1))
    gen = [f"{g} {y}" for y in years for g in ("حصريا", "حصري عراقي", "توزيع جديد", "جديد حصريا عراقي",
                                               "official عراقي", "الفنان حصريا", "اغنية حصريا")]
    gi = s.get("gen_i", 0) % len(gen)
    s["gen_i"] = gi + 1
    todo = [gen[gi]] + todo[:2]  # بحث عام + بحثين بأسماء الفنانين والعوائل
    for q in todo:
        if s["quota"] + 101 > 9800:
            log("quota nearly used, stop")
            break
        p = dict(part="snippet", type="video", maxResults=50, q=q, relevanceLanguage="ar",
                 videoCategoryId="10")  # قسم الموسيقى بس
        if s["after"]:
            p["publishedAfter"] = s["after"][:19] + "Z"
        try:
            res = yt("search", **p)
            s["quota"] += 100
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")
            log("youtube error", e.code, body[:300])
            if "quota" in body.lower():
                s["quota"] = 10000
            break
        sent = set(s["sent"])
        ids = [i["id"]["videoId"] for i in res.get("items", [])
               if i.get("id", {}).get("videoId") and i["id"]["videoId"] not in s["cands"] and i["id"]["videoId"] not in sent]
        if ids:
            det = yt("videos", part="snippet,statistics,contentDetails", id=",".join(ids), maxResults=50)
            s["quota"] += 1
            for x in det.get("items", []):
                st = x.get("statistics", {})
                v = {"t": x["snippet"]["title"], "ch": x["snippet"]["channelTitle"], "at": x["snippet"]["publishedAt"],
                     "desc": (x["snippet"].get("description") or "")[:600],
                     "v": int(st.get("viewCount", 0)), "l": int(st.get("likeCount", 0)),
                     "c": int(st.get("commentCount", 0)), "d": dur(x["contentDetails"].get("duration")), "q": q,
                     "n": query_name(q, s), "cid": x["snippet"].get("channelId", "")}
                if keep(v):
                    s["cands"][x["id"]] = v
                    note_channel(s, v["cid"], v["ch"], 1)
        s["done"].append(q)
        log("searched", q, "-> candidates", len(s["cands"]))


# ---------------- قراءة قنوات الطرب (نقطة وحدة لكل 50 فيديو بدل 100 للبحث) ----------------
def note_channel(s, cid, title, pts, liked=False):
    if not cid:
        return
    c = s.setdefault("chans", {}).setdefault(cid, {"t": title, "pts": 0, "tok": None, "done": False, "found": 0})
    c["pts"] += pts
    if liked:
        c["liked"] = c.get("liked", 0) + 1


def channel_name_for(title, s):
    best = None
    for n in names(s):
        if all(norm_ar(w) in norm_ar(title) for w in n.split()) or latin_match(n, title):
            if not best or len(n) > len(best):
                best = n
    return best


def mine_channels(s, max_pages=60):
    """يقرأ كل فيديوهات القنوات اللي طلع منها طرب أو ضغطت عليها ❤️، صفحة صفحة."""
    if not YT_KEY:
        return
    chans = s.setdefault("chans", {})
    if not s.get("chans_reset_v3"):  # بعد شرط "لازم عراقية": نبدأ القنوات من جديد إلا اللي عجبتك
        for cid in list(chans):
            if not chans[cid].get("liked"):
                del chans[cid]
        s["cands"] = {k: v for k, v in s["cands"].items() if not v.get("from_ch")}
        s["chans_reset_v3"] = True
        s["chans_reset_v2"] = True
    if not s.get("chans_reset_v2"):
        for c in chans.values():
            if not c.get("liked"):
                c["pts"] = min(c["pts"], 2); c["done"] = False; c["tok"] = None
        s["cands"] = {k: v for k, v in s["cands"].items() if not v.get("from_ch")}
        s["chans_reset_v2"] = True
    # بس القنوات اللي ضغطت فيها ❤️، أو اللي طلع منها كثير أغاني مطابقة لأسمائك
    ready = [(cid, c) for cid, c in chans.items() if not c["done"] and c["pts"] >= 2
             and s["bad_ch"].get(c["t"], 0) < 1]  # أول ❌ على قناة يوقفها
    ready.sort(key=lambda x: -x[1]["pts"])
    pages = 0
    sent = set(s["sent"])
    for cid, c in ready:
        ch_pages = 0
        while pages < max_pages and ch_pages < 6 and not c["done"] and s["quota"] + 3 < 9900:  # 6 صفحات لكل قناة، عشان يتنوع
            ch_pages += 1
            p = {"part": "snippet", "playlistId": "UU" + cid[2:], "maxResults": 50}
            if c["tok"]:
                p["pageToken"] = c["tok"]
            try:
                res = yt("playlistItems", **p)
            except urllib.error.HTTPError as e:
                log("playlist error", cid, e.code)
                c["done"] = True
                break
            s["quota"] += 1
            pages += 1
            ids = [i["snippet"]["resourceId"]["videoId"] for i in res.get("items", [])
                   if i["snippet"].get("resourceId", {}).get("videoId")]
            ids = [i for i in ids if i not in s["cands"] and i not in sent]
            if ids:
                det = yt("videos", part="snippet,statistics,contentDetails", id=",".join(ids), maxResults=50)
                s["quota"] += 1
                for x in det.get("items", []):
                    st = x.get("statistics", {})
                    v = {"t": x["snippet"]["title"], "ch": x["snippet"]["channelTitle"], "at": x["snippet"]["publishedAt"],
                     "desc": (x["snippet"].get("description") or "")[:600],
                         "v": int(st.get("viewCount", 0)), "l": int(st.get("likeCount", 0)),
                         "c": int(st.get("commentCount", 0)), "d": dur(x["contentDetails"].get("duration")),
                         "q": "📺 " + c["t"], "cid": cid, "from_ch": True}
                    v["n"] = channel_name_for(v["t"], s)
                    if keep(v):
                        s["cands"][x["id"]] = v
                        c["found"] += 1
            c["tok"] = res.get("nextPageToken")
            if not c["tok"]:
                c["done"] = True
        if pages >= max_pages:
            break
    if pages:
        log("channel pages read", pages, "candidates", len(s["cands"]))


# ---------------- Claude API (اختياري: يشتغل لو حطيت ANTHROPIC_API_KEY) ----------------
AI_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()


def claude_check(s, limit=60):
    """Claude يقرأ العناوين ويقرر: أغنية عراقية طربية ولا لا، ويطلّع أسماء الفنانين والشعراء والملحنين."""
    if not AI_KEY:
        return
    todo = [(k, v) for k, v in s["cands"].items() if "ai" not in v and k not in set(s["sent"])][:limit]
    if not todo:
        return
    lines = "\n".join(f"{i}. {v['t']} | قناة: {v['ch']}" for i, (k, v) in enumerate(todo))
    prompt = ("هذي عناوين فيديوهات يوتيوب. لكل وحدة قرر: هل هي أغنية عراقية (أو خليجية/سورية) طربية بصوت مطرب، "
              "مو موال، مو مترجمة، مو قرآن أو برنامج أو مقطع عشوائي؟ وطلّع أي أسماء مطربين أو شعراء أو ملحنين أو موزعين "
              "مذكورة بالعنوان.\nرد بـ JSON بس بهالشكل: {\"ok\": [أرقام المقبولة], \"people\": [{\"name\": \"..\", "
              "\"role\": \"مطرب|شاعر|ملحن|موزع\"}]}\n\n" + lines)
    body = json.dumps({"model": CFG.get("ai_model", "claude-haiku-5-5"), "max_tokens": 1500,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    try:
        res = http("https://api.anthropic.com/v1/messages", body,
                   {"x-api-key": AI_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"}, timeout=120)
        txt = "".join(b.get("text", "") for b in res.get("content", []))
        data = json.loads(re.search(r"\{.*\}", txt, re.S).group())
    except Exception as e:
        log("claude error", e)
        return
    ok = set(int(i) for i in data.get("ok", []) if str(i).isdigit())
    for i, (k, v) in enumerate(todo):
        v["ai"] = i in ok
        if v["ai"] and v.get("cid"):
            note_channel(s, v["cid"], v["ch"], 1)
    for p in data.get("people", []):
        n = (p.get("name") or "").strip()
        if 4 < len(n) < 40:
            add_artist(s, n, "Claude · " + (p.get("role") or "فنان"))
    log("claude checked", len(todo), "ok", len(ok))


def send_youtube(s):
    sent = set(s["sent"])
    cur = names(s)
    by_name = {}
    for k, v in s["cands"].items():
        if k in sent or s["bad_ch"].get(v["ch"], 0) >= 2 or not keep(v):
            continue
        if AI_KEY and v.get("ai") is not True:
            continue  # Claude ما وافق عليها (أو لسه ما فحصها)
        n = v.get("n") or query_name(v.get("q", ""), s)
        if n in cur:  # بس الأسماء الحالية (اللي شلتها ما يرسل لها)
            by_name.setdefault(n, []).append((k, v))
        elif v.get("from_ch"):
            by_name.setdefault("📺 قنوات الطرب", []).append((k, v))
    for n in by_name:  # الأحلى أول (تفاعل + عنوان واضح + طرب)، مو الأقل مشاهدات
        by_name[n].sort(key=lambda kv: song_score(kv[1], s), reverse=True)
    order = sorted(by_name, key=lambda n: s.setdefault("yt_last", {}).get(n, 0))
    cur = cur + ["📺 قنوات الطرب"]
    pick = []
    per_run = CFG.get("youtube_per_hour", 100)
    day = NOW.strftime("%Y-%m-%d")
    chd = s.setdefault("ch_day", {})
    if chd.get("_day") != day:
        chd.clear(); chd["_day"] = day
    used_ch = set()
    while len(pick) < per_run and any(by_name[n] for n in order):
        for n in order:
            while by_name[n] and len(pick) < per_run:
                vid, v = by_name[n].pop(0)
                c = v.get("cid") or v["ch"]
                if c in used_ch or chd.get(c, 0) >= 3:
                    continue  # تنويع: قناة وحدة = أغنية وحدة كل ساعة، و3 باليوم كحد أقصى
                used_ch.add(c); chd[c] = chd.get(c, 0) + 1
                pick.append((vid, v))
                s["yt_last"][n] = time.time()
                break
    # كل أغنية برسالة لحالها، مع صورتها وأزرار ❤️/❌
    for vid, v in pick:
        ty = title_year(v["t"])
        new = NOW - datetime.fromisoformat(v["at"].replace("Z", "+00:00")) < timedelta(days=60)
        txt = (f"🎵 {v['t']}\n📺 {v['ch']}\n👁 {v['v']:,} مشاهدة · 👍 {v['l']} · 💬 {v['c']} · ⏱ {v['d'] // 60}:{v['d'] % 60:02d}\n"
               f"📅 رُفع {v['at'][:4]}" + (f" · سنة بالعنوان {ty}" if ty else "") + (" · 🆕 جديد" if new else "") +
               f"\n🔎 {v['q']}\nhttps://youtu.be/{vid}")
        r = tg("sendMessage", chat_id=CHAT_ID, text=txt,
               reply_markup={"inline_keyboard": [[{"text": "❤️ عجبتني", "callback_data": "l:" + vid},
                                                  {"text": "❌ مو طرب", "callback_data": "n:" + vid}]]})
        if r and r.get("ok"):
            s["sent"].append(vid)
        elif r is None:
            time.sleep(5)  # تلقرام قال بطّئ شوي
        time.sleep(1.1)
    # نظّف: خل اللي ما انرسل، وآخر 1500 انرسلوا (عشان أزرار ❤️/❌ تعرف القناة)
    recent = set(s["sent"][-3000:])
    sent = set(s["sent"])
    s["cands"] = {k: v for k, v in s["cands"].items() if k not in sent or k in recent}


# ---------------- Archives (files) ----------------
AUD = re.compile(r"\.(mp3|m4a|ogg|wma)$", re.I)


def fname(u):
    n = urllib.parse.unquote(u.split("?")[0].rstrip("/").split("/")[-1])
    return n.replace("_", " ").replace("+", " ")


def collect_archive_org(s):
    """يجمع ملفات من مكتبة archive.org لاسم واحد كل مرة."""
    todo = [n for n in names(s) if n not in s["ia_done"]]
    if not todo:
        return
    n = todo[0]
    q = f'("{n}") AND mediatype:audio'
    try:
        res = http("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(
            [("q", q), ("fl[]", "identifier"), ("fl[]", "title"), ("fl[]", "downloads"), ("rows", "30"),
             ("sort[]", "downloads asc"), ("output", "json")]))
        for d in res["response"]["docs"][:15]:
            ident = d["identifier"]
            meta = http(f"https://archive.org/metadata/{urllib.parse.quote(ident)}")
            for f in meta.get("files", []):
                nm = f.get("name", "")
                size = int(f.get("size", 0) or 0)
                if AUD.search(nm) and 0 < size < CFG["max_file_mb"] * 1e6 and f.get("source") == "original":
                    url = f"https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(nm)}"
                    if url not in s["sent"]:
                        s["files"].append({"url": url, "t": f.get("title") or fname(nm), "src": f"archive.org · {d.get('title', ident)}", "q": n})
    except Exception as e:
        log("archive.org error", n, e)
        return
    s["ia_done"].append(n)
    log("archive.org", n, "files queued", len(s["files"]))


def collect_wayback(s):
    """يجمع ملفات الصوت المؤرشفة من المواقع المقفلة (مرة وحدة لكل موقع)."""
    for site in CFG.get("archive_sites", []):
        if site in s["wb_done"]:
            continue
        try:
            rows = http("https://web.archive.org/cdx/search/cdx?" + urllib.parse.urlencode(
                {"url": site, "matchType": "domain", "output": "json", "fl": "original,timestamp,statuscode",
                 "collapse": "urlkey", "limit": "100000"}), timeout=180)
        except Exception as e:
            log("wayback error", site, e)
            continue
        found = 0
        for orig, ts, code in rows[1:]:
            if AUD.search(orig.split("?")[0]) and code != "404":
                s["files"].append({"url": f"https://web.archive.org/web/{ts}id_/{orig}", "t": fname(orig),
                                   "src": f"أرشيف {site} · {ts[:4]}", "q": site})
                found += 1
        s["wb_done"].append(site)
        log("wayback", site, "audio files", found)
        return  # موقع واحد كل مرة


# ---------------- Bagdady sections (Iraqi / Gulf / Syrian) ----------------
BAG = "http://www.bagdady.com"
SEC_LABEL = [("iraq", "عراقي"), ("kuwait", "كويتي"), ("emar", "اماراتي"), ("uae", "اماراتي"), ("bahr", "بحريني"),
             ("qatar", "قطري"), ("qatr", "قطري"), ("saud", "سعودي"), ("oman", "عماني"), ("syri", "سوري"),
             ("sour", "سوري"), ("shami", "سوري"), ("khal", "خليجي"), ("gulf", "خليجي")]


def wb(url, raw=False, timeout=45):
    for i in range(2):
        try:
            b = http("https://web.archive.org/web/2022id_/" + url, raw=True, timeout=timeout)
            break
        except urllib.error.HTTPError as e:
            if e.code == 404 or i == 1:
                raise
            time.sleep(45 if e.code in (429, 503) else 10)
        except Exception:
            if i == 1:
                raise
            time.sleep(45)  # الأرشيف رافض/مضغوط: نهدّي بدل ما نضغط عليه أكثر
    return b if raw else b.decode("utf-8", "ignore")


def norm_link(h):
    h = h.strip().replace("&amp;", "&")
    h = re.sub(r"^https?://web\.archive\.org/web/\d+(id_|im_|js_|cs_)?/", "", h)
    if not h or re.match(r"(?i)(javascript|mailto|#)", h):
        return None
    if h.startswith("//"):
        h = "http:" + h
    if re.match(r"https?://", h):
        return h.replace(":80/", "/")
    return BAG + ("" if h.startswith("/") else "/") + h


def page_links(html):
    return {n for n in (norm_link(m) for m in re.findall(r"""(?i)(?:href|src)\s*=\s*["']([^"'<>]+)["']""", html)) if n}


AUDIO_RE = re.compile(r"""(?i)["'=(]\s*([^"'<>\s()]+\.(?:mp3|m4a|wma|ogg))(?:\?[^"'<>\s]*)?["')\s&]""")


def page_audio(html):
    out = {norm_link(m) for m in AUDIO_RE.findall(html)}
    out |= {l for l in page_links(html) if re.search(r"(?i)\.(mp3|m4a|wma|ogg)(\?|$)", l)}
    # روابط تحميل بدون .mp3 (مثل download.php?id=123 أو /down/123)
    out |= {l for l in page_links(html) if re.search(r"(?i)(download|down|dl|get|listen|play|mp3)[^/]*(\.php)?[?/=]\S*\d", l)
            and not re.search(r"(?i)\.(html?|jpg|png|gif|css|js)(\?|$)", l)}
    for m in re.findall(r"""(?i)(?:file|mp3|src|url|audio)\s*[:=]\s*["']([^"']+)["']""", html):
        if re.search(r"(?i)\.(mp3|m4a|wma|ogg)|download|/down|/dl", m):
            out.add(norm_link(m))
    return {x for x in out if x}


BAG_CATS = {"15": ("اماراتي", "cat/15-aghany-amaratyh.html"), "14": ("سوري", "cat/14-aghany-swryh.html"),
            "12": ("سعودي", "cat/12-aghany-sawdyh.html"), "18": ("مغربي", "cat/18-aghany-mghrbyh.html"),
            "3": ("مصري", "cat/3-aghany-msryh.html")}


def sec_label(cat_url):
    m = re.search(r"/cat/(\d+)-", cat_url)
    cats = CFG.get("bagdady_cats", list(BAG_CATS))
    if m and m.group(1) in cats and m.group(1) in BAG_CATS:
        return BAG_CATS[m.group(1)][0]
    return None


def bagdady_crawl(s, budget=40):
    """كل تشغيلة يفتح ~40 صفحة من الأرشيف: أقسام ← فنانين ← أغاني، ويحط الملفات بالطابور."""
    if not s.get("bg_v4"):  # الأقسام الجديدة: اماراتي، سوري، سعودي، مغربي، مصري — نبدأ من الصفر
        s["bg"] = {"cats_found": False, "cat_queue": [], "cat_seen": [], "singers": [], "singer_i": 0, "v3": True}
        s["files"] = []
        s["bg_v4"] = True
    bg = s.setdefault("bg", {"cats_found": False, "cat_queue": [], "cat_seen": [], "singers": [], "singer_i": 0})
    used = 0
    # 1) اكتشف روابط الأقسام المطلوبة
    if not bg["cats_found"]:
        for u in [f"{BAG}/{BAG_CATS[c][1]}" for c in CFG.get("bagdady_cats", list(BAG_CATS)) if c in BAG_CATS]:
            if u not in bg["cat_seen"]:
                bg["cat_seen"].append(u); bg["cat_queue"].append(u)
        bg["cats_found"] = True
        log("bagdady sections:", len(bg["cat_queue"]))
    # 2) صفحات الأقسام ← الفنانين
    cat_used = 0
    while bg["cat_queue"] and used < budget and cat_used < 10 and time.time() < DEADLINE[0]:  # 10 صفحات أقسام بس كل مرة، والباقي للفنانين
        cat_used += 1
        cu = bg["cat_queue"].pop(0)
        used += 1
        try:
            html = wb(cu)
        except Exception as e:
            log("cat fetch fail", cu, e)
            bg["last_err"] = f"cat: {e}"
            bg["cat_queue"].append(cu)
            continue
        lab = sec_label(cu) or "?"
        cid = (re.search(r"/cat/(\d+)-", cu) or [None, ""])[1]
        for l in page_links(html):
            m = re.search(r"/singer/(\d+-[^/?#]+?)\.html", l)
            if m and not any(x[1] == m.group(1) for x in bg["singers"]):
                bg["singers"].append([lab, m.group(1)])
            elif cid and re.search(rf"/cat/{cid}-", l) and l not in bg["cat_seen"]:
                bg["cat_seen"].append(l); bg["cat_queue"].append(l)
        time.sleep(0.7)
    # 3) الفنانين بالترتيب العشوائي ← صفحة "جميع الاغاني" ← صفحة استماع ← مجلد الأغاني على s1.bagdady.com
    #    (الملفات الحقيقية على s1.bagdady.com/songs/<مجلد الفنان>/ ، ونجيب من فهرس الأرشيف اللي محفوظ منها فعلاً)
    if not bg.get("v3"):
        bg["v3"] = True
        bg["singer_i"] = 0
        bg["singers_done"] = bg["audio_found"] = bg["song_pages"] = 0
        bg["warned"] = False
        s["files"] = [f for f in s["files"] if f.get("v3")]
    if bg["singer_i"] < len(bg["singers"]):  # خلط عشوائي للي ما انفتحوا لسه
        rest = bg["singers"][bg["singer_i"]:]
        random.shuffle(rest)
        bg["singers"][bg["singer_i"]:] = rest
    while bg["singer_i"] < len(bg["singers"]) and used < budget and time.time() < DEADLINE[0]:
        lab, sg = bg["singers"][bg["singer_i"]]
        bg["singer_i"] += 1
        try:
            html = wb(f"{BAG}/singer/{sg}-songs.html"); used += 1
        except Exception as e:
            log("singer fetch fail", sg, e)
            bg["last_err"] = f"singer: {e}"
            if "refused" in str(e) or "503" in str(e) or "429" in str(e):
                time.sleep(60)  # الأرشيف حاظرنا شوي: ننتظر دقيقة
            continue
        vis = re.search(r"عدد الزيارات[^0-9]*(\d+)", html)
        cnt = re.search(r"الأغاني \((\d+)\)", html)
        vis = int(vis.group(1)) if vis else 0
        cnt = int(cnt.group(1)) if cnt else 0
        if vis > CFG.get("bagdady_max_visits", 30000) or cnt > CFG.get("bagdady_max_songs", 40):
            bg["skipped_famous"] = bg.get("skipped_famous", 0) + 1
            log("skip famous", sg, vis, cnt)
            continue  # مشهور: زيارات كثيرة أو أغاني كثيرة
        m = re.search(r'<span class="title">([^<]+)</span>', html) or re.search(r"<title>\s*(?:اغاني\s+)?([^<]+?)\s+-\s+", html)
        artist = html_lib.unescape(m.group(1)).strip() if m else sg.split("-", 1)[-1].replace("-", " ")
        songs = {}
        for sid, title in re.findall(r'href="[^"]*song_listen_(\d+_\d+)\.html"[^>]*title="([^"]+)"', html):
            songs.setdefault(sid, html_lib.unescape(title).strip())
        bg["song_pages"] = bg.get("song_pages", 0) + len(songs)
        titles, folders = {}, set()
        for sid in list(songs)[:2]:  # كم صفحة استماع: نعرف منها مجلد الفنان وأسماء الأغاني بالعربي
            try:
                ph = wb(f"{BAG}/song_listen_{sid}.html"); used += 1
            except Exception:
                continue
            fm = re.search(r"""file\s*:\s*["']([^"']+\.(?:mp3|m4a|wma))["']""", ph, re.I)
            if fm:
                fu = fm.group(1)
                titles[fname(fu).lower()] = songs[sid]
                mm = re.search(r"(s\d+\.bagdady\.com/songs/.+)/[^/]+$", fu, re.I)  # مجلد الفنان نفسه (حتى لو داخل مجلد دولة)
                if mm:
                    folders.add(re.sub(r"^www\.", "", mm.group(1).lower()))
            time.sleep(0.4)
        audio = []
        for fo in folders:
            try:
                rows = http("https://web.archive.org/cdx/search/cdx?" + urllib.parse.urlencode(
                    {"url": fo + "/", "matchType": "prefix", "fl": "original,length", "collapse": "urlkey",
                     "filter": ["statuscode:200", "mimetype:audio.*"], "output": "json", "limit": "500"}, doseq=True), timeout=120)
                used += 1
                for u, ln in rows[1:]:
                    if ln.isdigit() and int(ln) > 300_000:
                        audio.append(u.replace(":80/", "/"))
            except Exception as e:
                log("cdx folder fail", fo, e)
        for a in audio:
            url = f"https://web.archive.org/web/2022id_/{a}"
            if url not in s["sent"] and not any(f["url"] == url for f in s["files"]):
                t = titles.get(fname(a).lower()) or re.sub(r"\.(mp3|m4a|wma)$", "", urllib.parse.unquote(fname(a)), flags=re.I).replace("-", " ")
                s["files"].append({"url": url, "t": t, "src": f"بغدادي · {lab} · {artist}", "q": artist, "bag": True, "v3": True})
        log("singer", sg, lab, "songs", len(songs), "folders", folders, "archived", len(audio))
        bg["singers_done"] = bg.get("singers_done", 0) + 1
        bg["audio_found"] = bg.get("audio_found", 0) + len(audio)
        if not bg.get("sample_singer"):
            bg["sample_singer"] = f"{BAG}/singer/{sg}-songs.html"
    if bg.get("singers_done", 0) >= 25 and bg.get("audio_found", 0) == 0 and not bg.get("warned"):
        bg["warned"] = True
        tg("sendMessage", chat_id=CHAT_ID, text=(
            "⚠️ بغدادي: فتحت 25 فنان وما لقيت ولا ملف صوت بصفحاتهم.\n"
            f"صفحات أغاني لقيتها: {bg.get('song_pages', 0)}\n"
            f"مثال صفحة فنان: {bg.get('sample_singer', '-')}\n"
            f"مثال صفحة أغنية: {bg.get('sample_song', '-')}\n"
            "أرسل هالرسالة لClaude عشان يصلح الطريقة."))
    if bg["singer_i"] >= len(bg["singers"]) and bg["singers"] and not bg["cat_queue"] and len(s["files"]) < 20:
        bg["singer_i"] = 0  # خلصوا كلهم: يعيد من جديد (اللي انرسل ما يتكرر)
        bg["shuffled"] = False


FAMOUS = ["jasmi", "jassmi", "saher", "sahir", "mohandes", "mohandis", "muhandis", "rahma riad", "rahma ryad", "haitham yousif",
          "haitham yousef", "hatem al iraqi", "hatem iraqi", "saif nabeel", "saif nabil", "mohammed abdu", "mohamed abdo",
          "rashed al majed", "ahlam", "nancy", "elissa", "assala", "asala", "balqees", "waleed al shami", "nawal al",
          "mahmood al turki", "mahmoud al turki", "noor al zain", "nour al zain", "madfai", "fadl shaker", "fadel shaker",
          "wael kfoury", "wael jassar", "ragheb", "amr diab", "angham", "sherine", "shereen", "abdulmajeed abdullah",
          "abdul majeed abdullah", "diana haddad", "mutref", "abadi al johar", "rabeh saqer", "nabil shuail",
          "hussain al deek", "melhem", "wadih", "fairuz", "umm kulthum", "majid al mohandis", "kadim al sahir"]


FAMOUS_AR = ['نصرت البدر', 'حسام الرسام', 'لؤي نانا', 'نصر البحار', 'كاظم الساهر', 'ماجد المهندس', 'حاتم العراقي', 'محمود التركي', 'سيف نبيل', 'رحمة رياض', 'نور الزين', 'علي جاسم', 'ياس خضر', 'حسين نعمة', 'سعدون جابر', 'فاضل عواد', 'رياض احمد', 'قحطان العطار', 'كريم منصور', 'مهند محسن', 'اسماعيل الفروجي', 'محمد عبد الجبار', 'محمد عبدالجبار', 'حسن بريسم', 'عمار الديراوي', 'بهاء اليوسف', 'وليد الشامي', 'احمد ستار', 'علي صابر', 'هيثم يوسف', 'محمد السالم', 'احمد المصلاوي', 'اصيل هميم', 'شذى حسون', 'دالي', 'غسان الشامي', 'ياس علي', 'محمد الفارس', 'اياد الخياط', 'حمودي الحارثي', 'مهند خلدون', 'علي العيساوي', 'زياد العمر', 'حسين الغزال', 'علي الدلفي', 'عماد الريحاني', 'ستار سعد', 'صلاح البحر', 'سعد الحلي', 'عباس جميل', 'عبادي العماري', 'سلمان المنكوب', 'حسن خيوكه', 'حسين محب', 'حاكم', 'اسراء الاصيل', 'محمود الفنان', 'كريم حسين', 'محمد المجذوب', 'مصطفى العبدالله', 'بلقيس', 'عبد فلك', 'عبدفلك', 'علاء سعد', 'مصطفى الربيعي', 'حسام كامل', 'احمد جواد', 'عمر محمد', 'ريان', 'يوسف العماني', 'حمزة المحمداوي', 'سرمد الحسن', 'مهند العزاوي', 'محمد عبده', 'عبدالمجيد عبدالله', 'راشد الماجد', 'رابح صقر', 'عبادي الجوهر', 'نبيل شعيل', 'حسين الجسمي', 'احلام', 'اصالة', 'عيضة المنهالي', 'ميحد حمد', 'طلال مداح', 'خالد عبد الرحمن', 'فهد الكبيسي', 'عبدالله الرويشد', 'نوال', 'ديانا حداد', 'ذكرى', 'شيرين', 'انغام', 'اليسا', 'نانسي', 'وائل كفوري', 'راغب علامة', 'عمرو دياب', 'محمد منير', 'ام كلثوم', 'عبد الحليم', 'فيروز', 'صباح فخري', 'جورج وسوف', 'ملحم زين', 'وليد توفيق', 'فضل شاكر', 'مروان خوري', 'ناظم الغزالي', 'مائدة نزهت', 'زهور حسين', 'عفيفة اسكندر', 'داخل حسن', 'حضيري ابو عزيز', 'ناصر حكيم', 'جبار ونيسة', 'يونس العبودي', 'حميد منصور', 'رضا الخياط', 'فؤاد سالم', 'انوار عبد الوهاب', 'مي اكرم', 'سيتا هاكوبيان', 'حسين البصري', 'كريم محمد', 'طالب القرغولي', 'محمد جواد اموري', 'جواد اموري', 'عادل عكلة', 'عبد الجبار الدراجي', 'صلاح عبد الغفور', 'قاسم السلطان', 'مهند البدر', 'علي الحجار', 'حمدي الحارثي']


def artist_key(f):
    if f.get("bag"):
        return f.get("q", "")
    n = fname(f["url"]).lower()
    n = re.sub(r"\.(mp3|m4a|ogg|wma)$", "", n)
    n = re.sub(r"(www\.)?bagdady\.com|\d{4}|[^a-z0-9\u0600-\u06ff ]", " ", n)
    w = [x for x in n.split() if not x.isdigit()]
    return " ".join(w[-2:]) if len(w) >= 3 else " ".join(w)


def is_famous(f, s):
    low = fname(f["url"]).lower()
    k = artist_key(f)
    na = norm_ar(k)
    if any(norm_ar(x) == na or (len(x) > 6 and norm_ar(x) in na) for x in FAMOUS_AR + FAMOUS_ARAB + s.get("removed_names", [])):
        return True
    return k in s["blocked_art"] or any(x in low for x in FAMOUS)


BAG_JUNK = re.compile(r"(?i)mhrgan|mahrag|mahraj|mhrjan|مهرجان|\bsha3by\b|\bsh3by\b|shaaby|شعبي|remix|ريمكس|\bdj\b|\brap\b|"
                      r"\bmwal\b|\bmawal\b|موال|qasida|قصيده|قصيدة|sheila|\bshyl[ah]\b|شيله|شيلة|\bhafla\b|حفله|حفلة|\blive\b|موسيقى|\bmusic\b")


def fetch_capped(url, max_sec):
    """تحميل بحد أقصى للوقت: الأرشيف أحياناً يرسل ببطء شديد، فما نعلق عليه."""
    req = urllib.request.Request(url, headers=dict(UA))
    end = time.time() + max_sec
    out = bytearray()
    with urllib.request.urlopen(req, timeout=40) as r:
        while True:
            if time.time() > end:
                raise TimeoutError("too slow")
            chunk = r.read(65536)
            if not chunk:
                break
            out += chunk
            if len(out) > CFG.get("max_file_mb", 45) * 1e6:
                break
    return bytes(out)


def send_files(s, only_wayback=False, limit=None):
    # بس ملفات أقسام بغدادي، بترتيب عشوائي، والمشاهير والمحظورين والمهرجانات ينشالون
    s["files"] = [f for f in s["files"] if f.get("bag") and not is_famous(f, s)
                  and not BAG_JUNK.search(f.get("t", "") + " " + fname(f["url"]))]
    random.shuffle(s["files"])
    sent_n = 0
    used, later = set(), []
    limit = limit or CFG["files_per_run"]
    batch = []
    while s["files"] and len(batch) < limit:
        f = s["files"].pop(0)
        if f["url"] in s["sent"]:
            continue
        if artist_key(f) in used:  # فنان واحد بس بكل دفعة عشان التنويع
            later.append(f)
            continue
        used.add(artist_key(f))
        s["sent"].append(f["url"])
        batch.append(f)

    def dl(f):
        for i in range(2):
            try:
                return fetch_capped(f["url"], 150)  # أقصى شي دقيقتين ونص، لو الأرشيف بطيء يتخطاها
            except Exception as e:
                log("download failed", f["url"], e)
                time.sleep(20)
        return None
    # 3 أغاني تنزل بنفس الوقت بدل وحدة وحدة
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=CFG.get("parallel_downloads", 3)) as ex:
        datas = list(ex.map(dl, batch))
    for f, data in zip(batch, datas):
        if not data or len(data) < 50_000 or data[:15].lstrip().lower().startswith(b"<"):
            log("not a usable audio file", f["url"])
            continue
        k = artist_key(f)
        if k not in s["file_keys"]:
            s["file_keys"].append(k)
        idx = s["file_keys"].index(k)
        mk = {"inline_keyboard": [[{"text": "🚫 معروف / ما أبيه", "callback_data": f"b:{idx}"}]]}
        lab = f["src"].split(" · ")[1] if f["src"].count(" · ") >= 2 else ""
        r = tg_audio(CHAT_ID, data, f"{k} - {f['t']}.mp3", f"🎶 الأغنية: {f['t']}\n🎤 الفنان: {k}\n📦 بغدادي · أغاني {lab}", f["t"], mk, performer=k)
        if r and r.get("ok"):
            sent_n += 1
    s["files"] = later + s["files"]
    return sent_n


# ---------------- Artist discovery ----------------
AR = "؀-ۿ"
STOP = set("""اغنية اغنيه اغاني أغنية أغاني حصريا حصرياً جديد جديدة جديده طرب طربي حزين حزينة حزينه عراقي عراقية عراقيه
جلسة جلسه جلسات ريمكس فيديو كليب ردح موال مواويل ابوذية ابوذيه لايف حفلة حفله من في على الى إلى مع اجمل أجمل
افضل أفضل كاملة كامله نسخة نسخه اصلية اصليه اداء أداء بصوت الفنان المطرب الفنانة الفنانه المطربة المطربه الشاعر
قناة قناه الرسمية الرسمي الرسميه للفنان تسجيل تسجيلات استوديو ستوديو مونتاج سمعها شاهد يا يابه يمه ياريت ما لا هذا هاي هذي والله""".split())


def family(name):
    w = name.split()
    for x in reversed(w):
        if x.startswith("ال") and len(x) > 3:
            return x
    return w[-1]


def clean_name(t):
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t)
    words = [x for x in re.findall(f"[{AR}]+", t)]
    out = []
    for x in words:
        if x in STOP:
            if out:
                break
            continue
        out.append(x)
        if len(out) == 3:
            break
    return " ".join(out) if 2 <= len(out) <= 3 else None


def names_from_title(title, channel):
    found = []
    for m in re.finditer(f"(?:الفنان|المطرب|الفنانه|الفنانة|المطربة|المطربه|بصوت)\\s+([{AR}\\s]+)", title):
        n = clean_name(m.group(1))
        if n:
            found.append(n)
    seg = re.split(r"\s[-–|_]\s|[|]", title)
    if len(seg) > 1:
        n = clean_name(seg[0])
        if n and len(seg[0].split()) <= 4:
            found.append(n)
    if re.fullmatch(f"[{AR}\\s]+", channel or "") and len(channel.split()) in (2, 3):
        n = clean_name(channel)
        if n:
            found.append(n)
    return found


def add_artist(s, name, src):
    name = re.sub(r"\s+", " ", name).strip()
    if not name or len(name) < 5:
        return
    a = s["art"].get(name)
    if a:
        a["n"] += 1
        if src not in a["src"]:
            a["src"].append(src)
    else:
        s["art"][name] = {"n": 1, "src": [src], "sent": False}


def mine_queries():
    terms = ["طرب عراقي حزين", "اغاني عراقية حزينة", "اغنية عراقية حصريا", "اغنية عراقية طرب"]
    return [f"{t} {y}" for y in range(CFG["focus_from"], CFG["focus_to"] + 1) for t in terms]


def artists_from_wiki(s):
    if s["art_wiki_done"]:
        return
    ok = False
    # Wikidata: مغنين جنسيتهم عراقية
    q = """SELECT DISTINCT ?ar WHERE { ?p wdt:P31 wd:Q5; wdt:P27 wd:Q796;
           wdt:P106 ?o. VALUES ?o { wd:Q177220 wd:Q488205 wd:Q639669 wd:Q2252262 wd:Q36834 }
           ?p rdfs:label ?ar FILTER(lang(?ar)="ar") }"""
    try:
        res = http("https://query.wikidata.org/sparql?" + urllib.parse.urlencode({"query": q, "format": "json"}),
                   headers={"Accept": "application/sparql-results+json"}, timeout=90)
        for b in res["results"]["bindings"]:
            n = re.sub(r"\(.*?\)", "", b["ar"]["value"]).strip()
            if re.fullmatch(f"[{AR}\\s]+", n):
                add_artist(s, n, "ويكي بيانات")
        ok = True
    except Exception as e:
        log("wikidata error", e)
    # ويكيبيديا العربية: تصنيفات المغنين العراقيين
    for cat in ["تصنيف:مغنون عراقيون", "تصنيف:مطربون عراقيون", "تصنيف:مغنو بوب عراقيون", "تصنيف:مغنون عراقيون في القرن 21", "تصنيف:مغنيات عراقيات"]:
        cont = None
        for _ in range(10):
            p = {"action": "query", "list": "categorymembers", "cmtitle": cat, "cmlimit": "500", "cmtype": "page", "format": "json"}
            if cont:
                p["cmcontinue"] = cont
            try:
                res = http("https://ar.wikipedia.org/w/api.php?" + urllib.parse.urlencode(p))
            except Exception as e:
                log("wikipedia error", cat, e)
                break
            for m in res.get("query", {}).get("categorymembers", []):
                n = re.sub(r"\(.*?\)", "", m["title"]).strip()
                if re.fullmatch(f"[{AR}\\s]+", n):
                    add_artist(s, n, "ويكيبيديا")
            ok = True
            cont = res.get("continue", {}).get("cmcontinue")
            if not cont:
                break
    s["art_wiki_done"] = ok
    log("wiki artists total", len(s["art"]))


def artists_from_youtube(s, n_queries):
    if not YT_KEY:
        return
    todo = [q for q in mine_queries() if q not in set(s["art_mine_done"])]
    if not todo:  # خلصت: عيد من جديد بترتيب التاريخ عشان يطلع جديد
        s["art_mine_done"] = []
        todo = mine_queries()
    for q in todo[:n_queries]:
        if s["quota"] + 100 > 9800:
            break
        try:
            res = yt("search", part="snippet", type="video", maxResults=50, q=q, relevanceLanguage="ar")
            s["quota"] += 100
        except urllib.error.HTTPError as e:
            log("youtube mine error", e.code, e.read()[:200])
            break
        for it in res.get("items", []):
            sn = it.get("snippet", {})
            import html as _h
            for n in names_from_title(_h.unescape(sn.get("title", "")), _h.unescape(sn.get("channelTitle", ""))):
                add_artist(s, n, "يوتيوب")
        s["art_mine_done"].append(q)
        log("mined", q, "artists", len(s["art"]))


def send_artists(s, limit):
    mine = set(names(s))
    ready = [(n, a) for n, a in s["art"].items() if not a["sent"] and n not in mine and
             ("ويكيبيديا" in a["src"] or "ويكي بيانات" in a["src"] or any(x.startswith("Claude") for x in a["src"]) or a["n"] >= 2)]
    # يوتيوب أول (الأقل شهرة غالباً)، وبعدها الأكثر تكرار
    ready.sort(key=lambda x: (0 if x[1]["src"] == ["يوتيوب"] else 1, -x[1]["n"]))
    ready = ready[:limit]
    if not ready:
        return
    for i in range(0, len(ready), 30):
        lines = []
        for n, a in ready[i:i + 30]:
            if n not in s["art_ids"]:
                s["art_ids"].append(n)
            k = s["art_ids"].index(n)
            src = "🤖" if any(x.startswith("Claude") for x in a["src"]) else ("🎥" if a["src"] == ["يوتيوب"] else "📚")
            role = next((x.split("· ")[1] for x in a["src"] if x.startswith("Claude · ")), "")
            n_disp = f"{n} ({role})" if role else n
            lines.append(f"{src} {n_disp}\n   ➕ /a{k}   👪 {family(n)} /f{k}")
            a["sent"] = True
        r = tg("sendMessage", chat_id=CHAT_ID, text="🎤 فنانين عراقيين:\n\n" + "\n".join(lines) +
               "\n\n🎥 = لقيته بيوتيوب (غالباً مو مشهور) · 📚 = من ويكيبيديا")
        if not r or not r.get("ok"):
            for n, a in ready[i:i + 30]:
                a["sent"] = False
            break
        s["art_sent"] += len(lines)
        time.sleep(1)


def main():
    if not TG_TOKEN:
        sys.exit("TG_TOKEN ناقص")
    s = load_state()
    BLOCKED[0] = [norm_ar(x) for x in s.get("removed_names", [])]
    ONLY_YEAR[0] = s.get("only_year")
    handle_updates(s)
    if not CHAT_ID:
        save_state(s)
        log("no TG_CHAT_ID yet: send /start to the bot, it will reply with your chat id")
        return
    day = (NOW - timedelta(hours=8)).strftime("%Y-%m-%d")  # يوم يوتيوب (توقيت المحيط الهادي تقريباً)
    if s["quota_day"] != day:
        s["quota_day"], s["quota"] = day, 0
    if CFG.get("bagdady_only", True):
        # الوضع الحالي: بس أغاني بغدادي (اماراتي، سوري، سعودي، مغربي، مصري) لفنانين مو مشهورين
        start = time.time()
        DEADLINE[0] = start + float(os.environ.get("RUN_MINUTES") or CFG.get("run_minutes", 12)) * 60
        total = 0
        tg("sendMessage", chat_id=CHAT_ID, text="▶️ بديت أدور ببغدادي (اماراتي، سوري، سعودي، مغربي، مصري)...") if not s.get("hello_v4") else None
        s["hello_v4"] = True
        while time.time() < DEADLINE[0]:
            try:
                if len(s["files"]) < 15:
                    bagdady_crawl(s, budget=8)  # دفعات صغيرة: يدوّر شوي ويرسل على طول
                    save_state(s)
                n = send_files(s, limit=6)
                total += n
                save_state(s)
                handle_updates(s)
                bg = s["bg"]
                if n == 0 and not s["files"] and bg.get("cats_found") and not bg["cat_queue"] and bg["singer_i"] >= len(bg["singers"]) > 0:
                    break  # خلص كل شي
            except Exception as e:
                log("bagdady failed", e)
                time.sleep(20)
        log("bagdady sent this run:", total)
        save_state(s)
        return
    # صيد أسماء الفنانين (دايم شغال، وأقوى لما الأغاني موقفة)
    try:
        artists_from_wiki(s)
        artists_from_youtube(s, CFG["searches_per_run"] if s["paused"] else (0 if s.get("only_year") else (1 if NOW.hour % 2 == 0 else 0)))
        send_artists(s, 60 if s["paused"] else 15)
    except Exception as e:
        log("artists failed", e)
    save_state(s)
    try:
        bagdady_crawl(s)
        save_state(s)
        send_files(s)
    except Exception as e:
        log("bagdady failed", e)
    save_state(s)
    if not s["paused"]:
        try:
            youtube_search(s)
        except Exception as e:
            log("youtube failed", e)
        try:
            mine_channels(s)
        except Exception as e:
            log("channels failed", e)
        save_state(s)
        try:
            claude_check(s)
        except Exception as e:
            log("claude failed", e)
        send_youtube(s)
    save_state(s)

if __name__ == "__main__":
    main()
