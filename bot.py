#!/usr/bin/env python3
"""willhaben dolap botu: yeni ilanlari bulur, Merkliste'ye ekler, Telegram'a bildirir.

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
MAX_PRICE = 100                      # euro (0 = bedava ilanlar da dahil)
AREA_ID = 900                        # 900 = Wien
KEYWORDS = ["schrank", "kasten", "pax"]  # willhaben'de aranan kelimeler
CATEGORY = "wohnen-haushalt-gastronomie-5387"
HEIGHT = (200, 236)                  # cm, en az - en cok
DEPTH = (20, 35)                     # cm, 35'ten derin olanlar ALINMAZ
WIDTH = (100, 150)                   # cm, en az - en cok
# Olcu yazmayan ilanlarda baslikta bunlardan biri varsa yine haber ver:
WARDROBE_WORDS = ["kleiderschrank", "kleiderkasten", "garderobenschrank", "pax",
                  "schwebetür", "drehtür", "kleider"]
EXCLUDE = [                          # baslikta bunlar gecerse atla
    "kühl", "gefrier", "unterschrank", "schuh", "tv", "fernseh", "lowboard",
    "sideboard", "kommode", "bad", "waschbecken", "waschmaschin", "küche",
    "umzug", "transport", "entrümpel", "montage", "räumung", "griff", "schloss",
    "laden", "regalboden", "einlage", "hosen", "setzkasten", "bettkasten",
    "spülkasten", "medizin", "schlüssel", "magnet", "dichtung", "suche ",
    "türen einzeln", "nur tür", "korpus", "vitrine", "bett", "korb", "einsatz",
    "zubehör", "schublade", "schiene", "teile", "wedel", "stoff", "stange", "scharnier",
]
COLORS = {"Beyaz": ["weiß", "weiss", "white", "hochglanz weiß"],   # istenen renkler
          "Siyah": ["schwarz", "black"]}
# Istenen renk yazmiyor ama bunlardan biri yaziyorsa atla:
OTHER_COLORS = ["eiche", "sonoma", "buche", "nuss", "kiefer", "braun", "grau", "anthrazit",
                "beige", "creme", "rot ", "blau", "grün", "gelb", "rosa", "holzoptik", "kirsch",
                "ahorn", "wenge", "birke", "erle", "vollholz", "massivholz", "silber", "taupe"]
# Shpock bulut sunucularina sahte ilan gosteriyor; bu yuzden sadece Mac'te calisirken aranir
SHPOCK = not os.environ.get("GITHUB_ACTIONS")
PARTS = r"t[üu]r(e|en)?\b|t[üu]ren|schiebet|paneel|fächer|boden|böden|platte|körbe|korb|beleuchtung|led|leiste|glas|front|fardal|forsand|bergsbo|hasvik|auli|tyssedal|grimo|komplement"
SHPOCK_KEYWORDS = ["schrank", "kasten"]
MAX_NOTIFY_PER_RUN = 10
# ===================================================

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
BASE = "https://www.willhaben.at"
STATE_FILE = os.environ.get("STATE_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json"))
TG_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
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
    if "_attrs" in obj:
        return obj["_attrs"]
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


def ntfy(text, link=None):
    plain = html.unescape(re.sub(r"<[^>]+>", "", text)).strip()
    lines = [l for l in plain.splitlines() if "Ilani ac" not in l]
    msg = {"topic": NTFY_TOPIC, "title": lines[0], "message": "\n".join(lines[1:]).strip() or lines[0],
           "priority": 4, "tags": ["house"]}
    if link:
        msg["click"] = link
        msg["actions"] = [{"action": "view", "label": "Ilani ac", "url": link}]
    http("https://ntfy.sh/", "POST", headers={"Content-Type": "application/json"},
         data=json.dumps(msg).encode("utf-8"))
    return True


def notify(st, text, link=None):
    if NTFY_TOPIC:
        return ntfy(text, link)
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
    ads, seen = [], set()
    for kw in KEYWORDS:
        q = urllib.parse.urlencode({"keyword": kw, "PRICE_TO": MAX_PRICE, "areaId": AREA_ID,
                                    "rows": 90, "sort": 1})
        _, page = http(f"{BASE}/iad/kaufen-und-verkaufen/marktplatz/{CATEGORY}?{q}")
        sr = next_data(page)["props"]["pageProps"]["searchResult"]
        for ad in sr["advertSummaryList"]["advertSummary"]:
            if ad.get("id") not in seen:
                seen.add(ad.get("id"))
                ads.append(ad)
        time.sleep(2)
    return ads


def shpock_search():
    """Shpock'taki Viyana ilanlarini willhaben bicimine cevirir."""
    out, seen = [], set()
    for kw in SHPOCK_KEYWORDS:
        q = urllib.parse.urlencode({"q": kw, "locality": "wien"})
        _, page = http(f"https://www.shpock.com/de-at/results?{q}")
        d = next_data(page)
        a = d.get("props", {}).get("apolloState") or d.get("props", {}).get("pageProps", {}).get("apolloState") or {}
        for v in a.values():
            if not isinstance(v, dict) or v.get("__typename") != "ItemSummary" or v["id"] in seen:
                continue
            seen.add(v["id"])
            loc = v.get("locality") or ""
            if not re.match(r"1[0-2]\d\d\b", loc) or v.get("isSold") or v.get("isExpired"):
                continue                      # sadece Viyana posta kodlari (1010-1239)
            price = v.get("price") or 0
            out.append({"_attrs": {
                "ADID": "sp-" + v["id"], "HEADING": v.get("title", ""), "PRICE": str(price),
                "PRICE_FOR_DISPLAY": f"€ {price:g}" if price else "Bedava",
                "LOCATION": loc, "_desc": v.get("description") or "",
                "_link": v.get("canonicalURL") or "https://www.shpock.com" + v.get("path", ""),
                "_source": "Shpock"}})
        time.sleep(2)
    return out


NUM = r"(\d{1,3}(?:[.,]\d{1,2})?)"


def cm(v):
    x = float(v.replace(",", "."))
    return x * 100 if x < 3 else x          # 2,10 m -> 210 cm


def dims(text):
    """Ilan metninden olculeri bulur: {'h':..,'w':..,'d':..} ve/veya etiketsiz uclu."""
    t = text.lower()
    found = {}
    labels = {"h": r"h(?:öhe|oehe|och)?", "w": r"(?:b(?:reite|reit)?|l(?:änge|aenge)?)",
              "d": r"t(?:iefe|ief)?"}
    # "BxHxT: 120 x 64 x 40" bicimi
    m = re.search(r"\b([bhtl])\s*[x×*/]\s*([bhtl])\s*[x×*/]\s*([bhtl])\b[^0-9]{0,15}" + NUM +
                  r"\s*[x×*/]\s*" + NUM + r"\s*[x×*/]\s*" + NUM, t)
    if m:
        key = {"b": "w", "l": "w", "h": "h", "t": "d"}
        for k, v in zip(m.groups()[:3], m.groups()[3:]):
            found[key[k]] = cm(v)
        return found, None
    post_words = {"h": "hoch|höhe", "w": "breit|breite|lang", "d": "tief|tiefe"}
    pre, post = {}, {}
    for k, lab in labels.items():
        m = re.search(r"\b" + lab + r"\b\.?\s*[:=]?\s*(?:ca\.?\s*)?" + NUM + r"\s*(?:cm|m)?\b", t)
        if m:
            pre[k] = m
        m = re.search(NUM + r"\s*(?:cm|m)\s*(?:" + post_words[k] + r")\b", t)
        if m:
            post[k] = m
    # Hangi yazim bicimi once geliyorsa onu kullan ("Hoehe 200" mu, "200 cm hoch" mu)
    p0 = min((m.start() for m in pre.values()), default=10**9)
    q0 = min((m.start() for m in post.values()), default=10**9)
    use = post if q0 < p0 else pre
    for k, m in use.items():
        found[k] = cm(m.group(1))
    m = re.search(NUM + r"\s*(?:cm)?\s*[x×*]\s*" + NUM + r"\s*(?:cm)?\s*[x×*]\s*" + NUM, t)
    triple = [cm(v) for v in m.groups()] if m else None
    if not triple and not found:
        m = re.search(NUM + r"\s*(?:cm)?\s*[x×*]\s*" + NUM + r"\s*(?:cm)?", t)
        if m:
            pair = [cm(v) for v in m.groups()]       # iki olcu: genislik x yukseklik
            if min(pair) >= 20:                      # "3x4 Faecher" gibi seyleri sayma
                triple = pair
    return found, triple


def fits(found, triple):
    """True: uygun, False: uygun degil, None: olcu yok."""
    def ok(h=None, w=None, d=None):
        return ((h is None or HEIGHT[0] <= h <= HEIGHT[1]) and (w is None or WIDTH[0] <= w <= WIDTH[1])
                and (d is None or DEPTH[0] <= d <= DEPTH[1]))
    if found:
        if not ok(found.get("h"), found.get("w"), found.get("d")):
            return False
        if len(found) == 3 or not triple:
            return True
    if triple:
        import itertools
        if len(triple) == 2:
            return any(ok(h, w) for h, w in itertools.permutations(triple))
        return any(ok(h, w, d) for h, w, d in itertools.permutations(triple))
    return None


def pre_ok(a):
    t = a.get("HEADING", "").lower()
    if not any(k in t for k in ("schrank", "kasten", "pax", "garderobe", "schränk", "kästen")):
        return False
    try:
        if float(a.get("PRICE") or 0) > MAX_PRICE:
            return False
    except ValueError:
        pass
    if any(w in t for w in EXCLUDE):
        return False
    # Kapak, raf, cam, isik gibi tek parca ilanlarini ele (butun dolap degilse)
    if re.search(PARTS, t) and not re.search(r"kleiderschrank\b", t) and not re.search(r"\d\s*-?\s*t[üu]r|mit .*t[üu]r", t):
        return False
    return True


def detail(seo_url):
    _, page = http(f"{BASE}/iad/{seo_url}")
    ad = next_data(page)["props"]["pageProps"]["advertDetails"]
    return clean(attrs(ad).get("DESCRIPTION", ""))


def doors(text):
    m = re.search(r"(\d|zwei|drei|vier|fünf|ein)\s*-?\s*(?:türig|türer|türen|tür\b)", text)
    if not m:
        return None
    return {"ein": 1, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5}.get(m.group(1)) or int(m.group(1))


def run():
    st = load_state()
    ads = search()
    if SHPOCK:
        try:
            sp = shpock_search()
            log(f"Shpock: {len(sp)} Viyana ilani")
            ads += sp
        except Exception as e:  # noqa
            log("Shpock okunamadi:", e)
    log(f"{len(ads)} ilan okundu")
    ml, ml_err = None, None
    sent = 0
    for raw in ads:
        a = attrs(raw)
        ad_id = a.get("ADID") or raw.get("id")
        if not ad_id or ad_id in st["seen"]:
            continue
        st["seen"][ad_id] = time.time()
        if not pre_ok(a) or sent >= MAX_NOTIFY_PER_RUN:
            continue
        if "_desc" not in a:
            time.sleep(3)
        try:
            desc = a["_desc"] if "_desc" in a else detail(a["SEO_URL"])
        except Exception as e:  # noqa
            log("Ilan okunamadi:", e)
            st["seen"].pop(ad_id, None)
            continue
        head = a.get("HEADING", "").lower()
        full = head + "\n" + desc.lower()
        found, triple = dims(full)
        f = fits(found, triple)
        if f is False:
            continue
        if f is None:   # olcu yazmayan ilani gonderme
            continue
        if found.get("h") is None and not (triple and len(triple) == 3):
            continue    # boyu (yukseklik) yazmiyorsa gonderme
        # Once baslikta yazan renge bak, sonra aciklamaya
        color = next((c for c, ws in COLORS.items() if any(w in head for w in ws)), None)
        if not color and any(w in head for w in OTHER_COLORS):
            continue
        if not color:
            color = next((c for c, ws in COLORS.items() if any(w in full for w in ws)), None)
        if not color and any(w in full for w in OTHER_COLORS):
            continue
        n = doors(full)
        if n is not None and n not in (2, 3):
            continue
        # Merkliste
        ml_note = ""
        if cookie_header() and "_source" not in a:
            try:
                if ml is None and ml_err is None:
                    ml = merkliste_setup(st)
                if ml:
                    merkliste_add(ml, ad_id)
                    ml_note = "✅ Merkliste'ye eklendi"
            except Exception as e:  # noqa
                ml_err = ml_err or str(e)
                ml_note = "⚠️ Merkliste'ye eklenemedi (giris yenilenmeli olabilir)"
        if f:
            parts = [f"{k} {int(v)}" for k, v in (("Y", found.get("h")), ("G", found.get("w")), ("D", found.get("d"))) if v]
            label = "📏 Olculer uygun" if (len(parts) == 3 or not parts) else "📏 Yazan olculer uygun, gerisini sor"
            if triple and not parts:
                label = "📏 Olculer uygun" if len(triple) == 3 else "📏 Yazan olculer uygun, derinligi sor"
            size = label + (f" ({', '.join(parts)} cm)" if parts else f" ({' x '.join(str(int(x)) for x in triple)} cm)")
        else:
            size = "📏 Olcu yazmiyor, saticiya sor"
        extras = [f"🎨 {color}" if color else "🎨 Renk yazmiyor, fotografa bak"]
        if "spiegel" in full:
            extras.append("🪞 Aynali")
        if n:
            extras.append(f"🚪 {n} kapakli")
        if "pax" in full:
            extras.insert(0, "⭐ IKEA PAX (fotograftakine benzer)")
        price = a.get("PRICE_FOR_DISPLAY") or "Bedava"
        link = a.get("_link") or f"{BASE}/iad/{a['SEO_URL']}"
        extras.append(f"🛒 {a.get('_source', 'willhaben')}")
        msg = (f"🗄 <b>{html.escape(a.get('HEADING',''))}</b>\n"
               f"💶 {html.escape(price)}\n"
               f"📍 {html.escape(a.get('LOCATION') or a.get('STATE',''))}\n{size}\n"
               + (" · ".join(extras) + "\n" if extras else "")
               + (ml_note + "\n" if ml_note else "")
               + f"\n👉 <a href=\"{link}\">Ilani ac / saticiya yaz</a>")
        ok = False
        try:
            ok = notify(st, msg, link)
        except Exception as e:  # noqa
            log("Bildirim gonderilemedi:", e)
        if not ok:
            st["seen"].pop(ad_id, None)   # sonra tekrar denensin
            continue
        sent += 1
    if ml_err:
        log("Merkliste hatasi:", ml_err)
    save_state(st)
    log(f"{sent} bildirim gonderildi")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--test":
        st = load_state()
        ok = notify(st, "✅ willhaben dolap botu calisiyor. Uygun dolap ilani olunca buraya yazacagim.")
        save_state(st)
        sys.exit(0 if ok else 1)
    run()
