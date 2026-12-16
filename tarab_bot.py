#!/usr/bin/env python3
"""صياد الطرب: بوت يدور أغاني طرب عراقي غير معروفة ويرسلها على التلقرام.
يشتغل مرة وحدة كل ما ينادى (GitHub Actions يناديه كل ساعة) ويحفظ حالته في state.json.
ما يحتاج مكتبات خارجية."""
import json, os, re, sys, time, uuid, urllib.parse, urllib.request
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
                 "tg_offset": 0, "quota_day": "", "quota": 0, "paused": False}.items():
        s.setdefault(k, v)
    return s


def save_state(s):
    s["sent"] = s["sent"][-30000:]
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


def tg_audio(chat, data, filename, caption, title):
    b = "----tarab" + uuid.uuid4().hex
    parts = []

    def field(name, val):
        parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode("utf-8"))
    field("chat_id", chat)
    field("caption", caption[:1000])
    field("title", title[:100])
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
    out = [n for n in CFG["names"] + s["extra_names"] if n not in s["removed_names"]]
    return list(dict.fromkeys(out))


HELP = ("أوامر صياد الطرب:\n"
        "/add اسم1، اسم2 ← يضيف أسماء\n/del اسم ← يشيل اسم\n/names ← الأسماء الحالية\n"
        "/stats ← الإحصائيات\n/pause و /resume ← يوقف ويرجع الإرسال\n\n"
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
            if act not in ("l", "n") or vid in s["marks"]:
                tg("answerCallbackQuery", callback_query_id=cq["id"], text="مسجلة من قبل ✔")
                continue
            c = s["cands"].get(vid, {})
            ch = c.get("ch")
            s["marks"][vid] = act
            if ch:
                bucket = "good_ch" if act == "l" else "bad_ch"
                s[bucket][ch] = s[bucket].get(ch, 0) + 1
            tg("answerCallbackQuery", callback_query_id=cq["id"], text="تمام ✔")
            tg("editMessageReplyMarkup", chat_id=cq["message"]["chat"]["id"],
               message_id=cq["message"]["message_id"],
               reply_markup={"inline_keyboard": [[{"text": "❤️ عجبتك" if act == "l" else "❌ مو طرب",
                                                    "callback_data": "x:" + vid}]]})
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
            tg("sendMessage", chat_id=CHAT_ID, text="ضفت: " + "، ".join(new) if new else "اكتب الاسم بعد /add")
        elif cmd == "/del":
            n = arg.strip()
            if n in s["extra_names"]:
                s["extra_names"].remove(n)
            elif n:
                s["removed_names"].append(n)
            tg("sendMessage", chat_id=CHAT_ID, text="شلت: " + n)
        elif cmd == "/names":
            tg("sendMessage", chat_id=CHAT_ID, text="الأسماء:\n" + "\n".join(names(s)))
        elif cmd == "/stats":
            liked = sum(1 for v in s["marks"].values() if v == "l")
            tg("sendMessage", chat_id=CHAT_ID, text=(
                f"الدورة رقم {s['cycle'] + 1}\nبحوث خلصت بهالدورة: {len(s['done'])} من {len(all_queries(s))}\n"
                f"أغاني بالانتظار: {sum(1 for k in s['cands'] if k not in set(s['sent']))}\n"
                f"ملفات بالانتظار: {len(s['files'])}\nأرسلت: {len(s['sent'])} · عجبتك: {liked}\n"
                f"نقاط يوتيوب اليوم: {s['quota']} / 10000"))
        elif cmd == "/pause":
            s["paused"] = True
            tg("sendMessage", chat_id=CHAT_ID, text="وقفت الإرسال ⏸ (البحث مستمر). /resume عشان أرجع")
        elif cmd == "/resume":
            s["paused"] = False
            tg("sendMessage", chat_id=CHAT_ID, text="رجعت ▶️")
        else:
            tg("sendMessage", chat_id=CHAT_ID, text=HELP)


# ---------------- YouTube ----------------
def all_queries(s):
    out = []
    cy = NOW.year
    for n in names(s):
        if CFG.get("search_bare_name", True):
            out.append(n)
        out += [f"{n} {w}" for w in CFG["words"]]
        out += [f"{n} {y}" for y in range(CFG["focus_from"], CFG["focus_to"] + 1)]
        if CFG.get("search_current_year", True):
            out += [f"{n} {cy}", f"{n} حصريا {cy}"]
    return list(dict.fromkeys(out))


def yt(path, **params):
    params["key"] = YT_KEY
    return http("https://www.googleapis.com/youtube/v3/" + path + "?" + urllib.parse.urlencode(params))


def dur(s):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    return sum(int(x or 0) * k for x, k in zip(m.groups(), (3600, 60, 1))) if m else 0


def title_year(t):
    m = re.search(r"20[0-2]\d", t)
    return int(m.group()) if m else None


def keep(v):
    mins = v["d"] / 60
    if v["v"] > CFG["max_views"] or mins < CFG["min_minutes"] or mins > CFG["max_minutes"]:
        return False
    ty = title_year(v["t"])
    return not ty or ty >= CFG["oldest_year"]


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
    day = (NOW - timedelta(hours=8)).strftime("%Y-%m-%d")  # يوم يوتيوب (توقيت المحيط الهادي تقريباً)
    if s["quota_day"] != day:
        s["quota_day"], s["quota"] = day, 0
    qs = all_queries(s)
    todo = [q for q in qs if q not in set(s["done"])]
    if not todo:  # خلصت الدورة: ابدأ دورة جديدة تدور الجديد بس
        s["cycle"] += 1
        s["after"] = s["cycle_start"]
        s["cycle_start"] = NOW.isoformat()
        s["done"] = []
        todo = qs
        log("new cycle", s["cycle"])
    for q in todo[:CFG["searches_per_run"]]:
        if s["quota"] + 101 > 9800:
            log("quota nearly used, stop")
            break
        p = dict(part="snippet", type="video", maxResults=50, q=q, relevanceLanguage="ar")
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
                     "v": int(st.get("viewCount", 0)), "l": int(st.get("likeCount", 0)),
                     "c": int(st.get("commentCount", 0)), "d": dur(x["contentDetails"].get("duration")), "q": q}
                if keep(v):
                    s["cands"][x["id"]] = v
        s["done"].append(q)
        log("searched", q, "-> candidates", len(s["cands"]))


def send_youtube(s):
    sent = set(s["sent"])
    pend = [(k, v) for k, v in s["cands"].items() if k not in sent]
    pend.sort(key=lambda kv: score(kv[1], s), reverse=True)
    for vid, v in pend[:CFG["youtube_per_run"]]:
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
        time.sleep(1)
    # نظّف: خل اللي ما انرسل، وآخر 1500 انرسلوا (عشان أزرار ❤️/❌ تعرف القناة)
    recent = set(s["sent"][-1500:])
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


def send_files(s):
    nm = names(s)
    # قدّم الملفات اللي فيها اسم من الأسماء
    s["files"].sort(key=lambda f: 0 if any(n in f["t"] for n in nm) else 1)
    sent_n = 0
    while s["files"] and sent_n < CFG["files_per_run"]:
        f = s["files"].pop(0)
        if f["url"] in s["sent"]:
            continue
        s["sent"].append(f["url"])
        try:
            data = http(f["url"], raw=True, timeout=180)
        except Exception as e:
            log("download failed", f["url"], e)
            continue
        if len(data) < 50_000 or len(data) > CFG["max_file_mb"] * 1e6 or data[:15].lstrip().lower().startswith(b"<"):
            log("not a usable audio file", f["url"])
            continue
        r = tg_audio(CHAT_ID, data, fname(f["url"]), f"🎶 {f['t']}\n📦 {f['src']}", f["t"])
        if r and r.get("ok"):
            sent_n += 1


def main():
    if not TG_TOKEN:
        sys.exit("TG_TOKEN ناقص")
    s = load_state()
    handle_updates(s)
    if not CHAT_ID:
        save_state(s)
        log("no TG_CHAT_ID yet: send /start to the bot, it will reply with your chat id")
        return
    try:
        youtube_search(s)
    except Exception as e:
        log("youtube failed", e)
    try:
        collect_archive_org(s)
        collect_wayback(s)
    except Exception as e:
        log("archives failed", e)
    if not s["paused"]:
        send_youtube(s)
        send_files(s)
    save_state(s)


if __name__ == "__main__":
    main()
