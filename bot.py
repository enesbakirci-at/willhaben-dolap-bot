#!/usr/bin/env python3
"""willhaben MacBook bot: yeni ilanlari bulur, Merkliste'ye ekler, Telegram'a bildirir.

Ayarlar asagidaki AYARLAR bolumunde. Gizli bilgiler (Telegram anahtari, willhaben
cerezi) koda yazilmaz; GitHub "Secrets" bolumunden ortam degiskeni olarak gelir.
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# ===================== AYARLAR =====================
PRICE_FROM = 300
PRICE_TO = 450
KEYWORD = "macbook"
CHIPS = ["m1", "m2"]                 # baslik ya da aciklamada gecmeli
STATES = ["Wien"]                    # bu eyaletler VEYA PayLivery (gonderim) acik olanlar
ALLOW_PAYLIVERY = True
MIN_BATTERY = 85                     # ilanda pil % yaziyorsa bundan dusukse atla
EXCLUDE = [                          # bu kelimeler gecerse atla
    "defekt", "kaputt", "bastler", "ersatzteil", "suche ", "tausche",
    "display neu", "displaytausch", "reparatur", "einbau", "wasserschaden",
    "gesperrt", "icloud lock", "aktivierungssperre", "hülle", "huelle", "case ",
    "netzteil", "ladekabel", "tastaturschutz", "gehäuse", "mainboard", "logicboard",
]
MAX_NOTIFY_PER_RUN = 10
# ===================================================

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
BASE = "https://www.willhaben.at"
STATE_FILE = os.environ.get("STATE_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json"))
TG_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
WH_COOKIE = os.environ.get("WH_COOKIE", "").strip()


def log(*a):
    print(*a, flush=True)


def http(url, method="GET", headers=None, data=None, timeout=30):
    h = {"User-Agent": UA, "Accept-Language": "de-AT,de;q=0.9"}
    h.update(headers or {})
    req = urllib.request.Request(url, method=method, headers=h, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def next_data(page):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    return json.loads(m.group(1)) if m else {}


def attrs(obj):
    return {a["name"]: (a.get("values") or [""])[0] for a in obj.get("attributes", {}).get("attribute", [])}


def clean(text):
    text = re.sub(r"<br\s*/?>", "\n", text or "")
    return html.unescape(re.sub(r"<[^>]+>", "", text))


# ---------------- durum dosyasi ----------------
def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {"seen": {}}


def save_state(st):
    cutoff = time.time() - 60 * 86400
    st["seen"] = {k: v for k, v in st["seen"].items() if v > cutoff}
    with open(STATE_FILE, "w") as f:
        json.dump(st, f)


# ---------------- Telegram ----------------
def tg(method, params):
    data = urllib.parse.urlencode(params).encode()
    _, body = http(f"https://api.telegram.org/bot{TG_TOKEN}/{method}", "POST", data=data)
    return json.loads(body)


def chat_id(st):
    if os.environ.get("TELEGRAM_CHAT_ID"):
        return os.environ["TELEGRAM_CHAT_ID"].strip()
    if st.get("chat_id"):
        return st["chat_id"]
    res = tg("getUpdates", {}).get("result", [])
    for u in reversed(res):
        msg = u.get("message") or u.get("my_chat_member") or {}
        cid = (msg.get("chat") or {}).get("id")
        if cid:
            st["chat_id"] = str(cid)
            return st["chat_id"]
    return None


def notify(st, text):
    cid = chat_id(st) if TG_TOKEN else None
    if not cid:
        log("Telegram ayarli degil ya da bota henuz /start yazilmadi. Mesaj:\n" + text)
        return False
    tg("sendMessage", {"chat_id": cid, "text": text, "parse_mode": "HTML",
                       "disable_web_page_preview": "false"})
    return True


# ---------------- Merkliste ----------------
def cookie_header():
    c = WH_COOKIE
    if "=" not in c:
        return ""
    return c


def cookie_value(name):
    m = re.search(r"(?:^|;\s*)" + re.escape(name) + r"=([^;]+)", WH_COOKIE)
    return m.group(1) if m else ""


def find_key(obj, key):
    if isinstance(obj, dict):
        if obj.get(key):
            return obj[key]
        for v in obj.values():
            r = find_key(v, key)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = find_key(v, key)
            if r:
                return r
    return None


def api_headers():
    return {"Cookie": cookie_header(), "Accept": "application/json",
            "X-WH-Client": "api@willhaben.at;responsive_web;server;1.0.0;desktop",
            "x-bbx-csrf-token": cookie_value("x-bbx-csrf-token"),
            "Cache-Control": "no-cache"}


def merkliste_setup(st):
    """loginId ve klasor id'sini bulur. Basarisizsa None."""
    if not cookie_header():
        return None
    login_id = os.environ.get("WH_LOGIN_ID") or None
    if not login_id:
        _, page = http(BASE + "/iad/myprofile/myfindings", headers={"Cookie": cookie_header()})
        login_id = find_key(next_data(page), "loginId")
    if not login_id:
        raise RuntimeError("giris bilgisi gecersiz ya da suresi dolmus")
    _, body = http(f"{BASE}/webapi/iad/userfolders/{login_id}", headers=api_headers())
    folders = json.loads(body).get("advertFolders", [])
    if not folders:
        raise RuntimeError("Merkliste klasoru bulunamadi")
    folder = next((f for f in folders if f.get("defaultFolder")), folders[0])
    return login_id, folder["id"]


def merkliste_add(ml, ad_id):
    login_id, folder_id = ml
    http(f"{BASE}/webapi/iad/userfolders/save/{login_id}/{folder_id}/{ad_id}", "POST",
         headers=api_headers(), data=b"")


# ---------------- arama ----------------
def search():
    q = urllib.parse.urlencode({"keyword": KEYWORD, "PRICE_FROM": PRICE_FROM,
                                "PRICE_TO": PRICE_TO, "rows": 90, "sort": 1})
    _, page = http(f"{BASE}/iad/kaufen-und-verkaufen/marktplatz?{q}")
    sr = next_data(page)["props"]["pageProps"]["searchResult"]
    return sr["advertSummaryList"]["advertSummary"]


def battery(text):
    m = re.search(r"(?:akku|batterie|battery|kapazit\w*|zustand)[^%\n]{0,40}?(\d{2,3})\s?%", text, re.I) \
        or re.search(r"(\d{2,3})\s?%\s*(?:akku|batterie|battery|kapazit)", text, re.I)
    if m and 40 <= int(m.group(1)) <= 100:
        return int(m.group(1))
    return None


def pre_ok(a):
    t = a.get("HEADING", "").lower()
    if "macbook" not in t:
        return False
    if a.get("STATE") not in STATES and not (ALLOW_PAYLIVERY and a.get("p2penabled") == "true"):
        return False
    try:
        if not (PRICE_FROM <= float(a.get("PRICE", 0)) <= PRICE_TO):
            return False
    except ValueError:
        return False
    return not any(w in t for w in EXCLUDE)


def detail(seo_url):
    _, page = http(f"{BASE}/iad/{seo_url}")
    ad = next_data(page)["props"]["pageProps"]["advertDetails"]
    return clean(attrs(ad).get("DESCRIPTION", ""))


def run():
    st = load_state()
    first = not st["seen"]
    ads = search()
    log(f"{len(ads)} ilan okundu")
    ml, ml_err = None, None
    sent = 0
    for raw in ads:
        a = attrs(raw)
        ad_id = a.get("ADID") or raw.get("id")
        if not ad_id or ad_id in st["seen"]:
            continue
        st["seen"][ad_id] = time.time()
        if not pre_ok(a):
            continue
        time.sleep(3)
        desc = detail(a["SEO_URL"])
        full = (a.get("HEADING", "") + "\n" + desc).lower()
        if not any(re.search(r"\b" + c + r"\b", full) for c in CHIPS):
            continue
        if any(w in full for w in EXCLUDE):
            continue
        bat = battery(full)
        if bat is not None and bat < MIN_BATTERY:
            continue
        if sent >= MAX_NOTIFY_PER_RUN:
            continue
        # Merkliste
        ml_note = ""
        if cookie_header():
            try:
                if ml is None and ml_err is None:
                    ml = merkliste_setup(st)
                if ml:
                    merkliste_add(ml, ad_id)
                    ml_note = "✅ Merkliste'ye eklendi"
            except Exception as e:  # noqa
                ml_err = ml_err or str(e)
                ml_note = "⚠️ Merkliste'ye eklenemedi (giris yenilenmeli olabilir)"
        where = "📦 PayLivery" if a.get("p2penabled") == "true" else ""
        place = a.get("LOCATION") or a.get("STATE", "")
        bat_txt = f"🔋 Pil: %{bat}" if bat else "🔋 Pil yuzdesi yazmiyor"
        link = f"{BASE}/iad/{a['SEO_URL']}"
        msg = (f"💻 <b>{html.escape(a.get('HEADING',''))}</b>\n"
               f"💶 {html.escape(a.get('PRICE_FOR_DISPLAY',''))}\n"
               f"📍 {html.escape(place)} {where}\n{bat_txt}\n"
               + (ml_note + "\n" if ml_note else "")
               + f"\n👉 <a href=\"{link}\">Ilani ac / saticiya yaz</a>")
        ok = False
        try:
            ok = notify(st, msg)
        except Exception as e:  # noqa
            log("Bildirim gonderilemedi:", e)
        if not ok:
            st["seen"].pop(ad_id, None)   # sonra tekrar denensin
            continue
        sent += 1
    if ml_err:
        log("Merkliste hatasi:", ml_err)
    if first:
        log("Ilk calisma: mevcut ilanlar kaydedildi.")
    save_state(st)
    log(f"{sent} bildirim gonderildi")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        st = load_state()
        ok = notify(st, "✅ willhaben MacBook botu calisiyor. Yeni ilan olunca buraya yazacagim.")
        save_state(st)
        sys.exit(0 if ok else 1)
    run()
