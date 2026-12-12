#!/usr/bin/env python3
"""
V7.3 AUTO - results apne aap + agle market ke numbers (plan ke hisaab se) Telegram par.
Chalta hai GitHub Actions par (.github/workflows/v7_auto.yml). Koi extra package nahi chahiye.

Har run mein:
  1. Is mahine ka chart 2 result websites se laata hai (Portal A + Portal B).
  2. spi_results.json mein sirf MISSING results bharta hai. Purana result kabhi nahi badalta.
     Dono websites alag result dikhayein to kuch nahi bharta, sirf warning bhejta hai.
  3. Jis market se pehle wala result aa gaya ho, uske V7.3 numbers (v7_plan.json: Gali rank 2-8, Desawar 8, Ghaziabad 8,
     + haruf) Telegram par bhejta hai. Desawar ke numbers Ghaziabad ke baad hi final hain (V7.3). Har market/din ek baar.
  4. Subah Desawar ke baad kal ka hisaab (PASS/FAIL, Rs, 5% commission ke saath) bhejta hai.
  5. 'bhaari 12 34 56 78 90' jaise reply padh kar bhaari-number prayog ka data rakhta hai; 1 Jan ko model dobara train karta hai.

Usage : python3 automation/v7_auto.py [normal|test]
Env   : GITHUB_TOKEN, GITHUB_REPOSITORY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
Local : DRY_RUN=1 LOCAL_DIR=<folder with spi_results.json + automation/sent_state.json> [NOW_IST=2026-10-25T18:30]
        Isme kuch bhi bheja ya GitHub par likha nahi jaata; messages sirf print hote hain.
"""
import base64, collections, datetime, html, json, math, os, re, sys, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import v7_reference as V  # noqa: E402  (V7.3 model, same as the tool)

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
D1 = datetime.timedelta(days=1)
MARKETS = ["Desawar", "Faridabad", "Ghaziabad", "Gali"]
EXTRA_MARKETS = ["Delhi", "Shree Ganesh"]                       # sirf data (thanda niyam ke liye); inke numbers nahi bante
DAY_ORDER = ["Desawar", "Delhi", "Shree Ganesh", "Faridabad", "Ghaziabad", "Gali"]   # ek hi tarikh ke andar result ka kram
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
RESULTS_PATH, STATE_PATH = "spi_results.json", "automation/sent_state.json"

# When a market's result normally appears (IST, on that result's own date): (earliest, latest) as (hour, minute).
# A website value for a date before 'earliest' is ignored (protects against wrong dates);
# after 'latest' a still-missing result gives ONE alert.  Gali latest 24:15 = 00:15 next day.
RESULT_WINDOW = {"Desawar": ((4, 30), (6, 15)), "Faridabad": ((17, 15), (19, 0)),
                 "Ghaziabad": ((20, 20), (22, 45)), "Gali": ((22, 45), (24, 15))}
DRAW_TEXT = {"Desawar": "subah ~5:00", "Faridabad": "~6:00 PM", "Ghaziabad": "~9:00-10:00 PM", "Gali": "~11:25 PM"}
# No slate is sent after this time (IST, on the target's result date).
CUTOFF = {"Desawar": (4, 40), "Faridabad": (17, 45), "Ghaziabad": (21, 30), "Gali": (23, 10)}
# Result that must be in before a market's slate is final: (market, day offset from the target's result date).
PREREQ = {"Desawar": ("Ghaziabad", -1), "Faridabad": ("Desawar", 0), "Ghaziabad": ("Faridabad", 0), "Gali": ("Ghaziabad", 0)}   # V7.3: Desawar after Ghaziabad
REPORT_FOR = datetime.timedelta(hours=6)       # PASS/FAIL report only for results younger than this

ENV = os.environ.get
REPO = ENV("GITHUB_REPOSITORY") or "arunk8447ak/spi-pattern-engine"
BRANCH = ENV("BRANCH") or "main"
DRY = ENV("DRY_RUN") == "1"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-IN,en;q=0.9"}


def log(*a):
    print(*a, flush=True)


def at(d, hm):
    """IST datetime for date d at (hour, minute); hour may be >= 24 (next day)."""
    return datetime.datetime(d.year, d.month, d.day, tzinfo=IST) + datetime.timedelta(hours=hm[0], minutes=hm[1])


def fmt_day(d):
    return f"{d.day} {MONTHS[d.month - 1][:3]}"


def inr(x):
    """Indian grouping: 117000 -> 1,17,000"""
    s = str(int(round(abs(x))))
    if len(s) > 3:
        s = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", s[:-3]) + "," + s[-3:]
    return s


def signed_inr(x):
    return ("+" if x >= 0 else "−") + "₹" + inr(x)


# ------------------------------------------------------------------ websites
def http(url, data=None, headers=None, method=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch(url, post=None):
    hdr, data, err = dict(UA), None, None
    if post:
        data = urllib.parse.urlencode(post).encode()
        hdr["Content-Type"] = "application/x-www-form-urlencoded"
    for _ in range(3):
        try:
            return http(url, data, hdr).decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(4)
    log(f"  fetch failed: {urllib.parse.urlsplit(url).netloc} ({type(err).__name__} {getattr(err, 'code', '')})")
    return ""


def parse_skf(h):
    """Portal A month chart: DATE | DSWR | FRBD | GZBD | GALI  ->  {(market, date): number}"""
    names = {"DSWR": "Desawar", "FRBD": "Faridabad", "GZBD": "Ghaziabad", "GALI": "Gali"}
    m = re.search(r">\s*DATE\s*</td>(.*?)</tr>", h, re.S)
    if not m:
        return {}
    cols = [names.get(c.upper()) for c in re.findall(r"<th[^>]*>\s*([A-Za-z]+)\s*</th>", m.group(1))]
    if sorted(c for c in cols if c) != sorted(MARKETS):
        return {}                                   # layout changed -> trust nothing
    out = {}
    for title, cells in re.findall(r'<td class="day" title="([A-Za-z]+ \d{1,2}, \d{4})"\s*>\s*\d{1,2}\s*</td>'
                                   r'((?:\s*<td class="number">[^<]*</td>)+)', h):
        try:
            d = datetime.datetime.strptime(title, "%B %d, %Y").date()
        except ValueError:
            continue
        for mk, v in zip(cols, re.findall(r'<td class="number">\s*([^<]*?)\s*</td>', cells)):
            if mk and re.fullmatch(r"\d{1,2}", v):
                out[(mk, d)] = int(v)
    return out


def parse_snf(h):
    """Portal B chart: title '... Chart of October 2026 ...', columns Dt DS GL DL SG FB GD."""
    names = {"DS": "Desawar", "FB": "Faridabad", "GD": "Ghaziabad", "GL": "Gali"}
    t = re.search(r'id="chartTitle"[^>]*>([^<]*)', h)
    m = re.search(r"Chart of ([A-Za-z]+) (\d{4})", t.group(1)) if t else None
    tb = re.search(r'<table class="chart-table">(.*?)</table>', h, re.S)
    if not m or not tb or m.group(1) not in MONTHS:
        return {}
    year, month = int(m.group(2)), MONTHS.index(m.group(1)) + 1
    cols = [names.get(c.upper()) for c in re.findall(r"<th[^>]*>\s*([A-Za-z]+)\s*</th>", tb.group(1))]
    if sorted(c for c in cols if c) != sorted(MARKETS):
        return {}
    out = {}
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", tb.group(1), re.S):
        cells = re.findall(r"<td[^>]*>\s*([^<]*?)\s*</td>", row)
        if len(cells) != len(cols) or not cells[0].isdigit():
            continue
        try:
            d = datetime.date(year, month, int(cells[0]))
        except ValueError:
            continue
        for mk, v in zip(cols, cells):
            if mk and re.fullmatch(r"\d{1,2}", v):
                out[(mk, d)] = int(v)
    return out


SKF = base64.b64decode("aHR0cHM6Ly9zYXR0YS1raW5nLWZhc3QuY29tL2NoYXJ0LnBocD9SZXN1bHRGb3I9e21ufS17eX0mbW9udGg9e206MDJkfSZ5ZWFyPXt5fQ==").decode()
SNF = base64.b64decode("aHR0cHM6Ly9zYXR0YS1uby1mYXN0LmNvbS9nYWxpL3NhdHRhLWtpbmctcmVzdWx0LWNoYXJ0L2dsLw==").decode()
SKF_HOME = base64.b64decode("aHR0cHM6Ly9zYXR0YS1raW5nLWZhc3QuY29tLw==").decode()


def fetch_web(today):
    """Both websites, this month (+ last month in the first 3 days). Returns (site A values, site B values)."""
    months = [(today.year, today.month)]
    if today.day <= 3:
        p = today.replace(day=1) - D1
        months.append((p.year, p.month))
    a, b = {}, {}
    for i, (y, m) in enumerate(months):
        a.update(parse_skf(fetch(SKF.format(mn=MONTHS[m - 1], y=y, m=m))))
        b.update(parse_snf(fetch(SNF) if i == 0 else fetch(SNF, {"month": f"{m:02d}", "year": str(y)})))
    if not a:
        a = parse_skf(fetch(SKF_HOME))       # homepage has the same month table
    return a, b


def combine(a, b, now):
    """Agreeing / single-source values -> web; disagreeing -> conflicts. Closed days and 'too early' values dropped."""
    web, conflicts = {}, {}
    for k in set(a) | set(b):
        mk, d = k
        if V.closed(mk, d) or now < at(d, RESULT_WINDOW[mk][0]):
            continue
        va, vb = a.get(k), b.get(k)
        if va is not None and vb is not None and va != vb:
            conflicts[k] = (va, vb)
        else:
            web[k] = va if va is not None else vb
    return web, conflicts


# ------------------------------------------------------------------ GitHub files
def gh(method, path, body=None, raw=False):
    url = f"https://api.github.com/repos/{REPO}/contents/{urllib.parse.quote(path)}"
    if method == "GET":
        url += f"?ref={BRANCH}"
    hdr = {"Authorization": "Bearer " + (ENV("GITHUB_TOKEN") or ""), "X-GitHub-Api-Version": "2022-11-28",
           "Accept": "application/vnd.github.v3.raw" if raw else "application/vnd.github+json", "User-Agent": "v7-auto"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdr["Content-Type"] = "application/json"
    try:
        b = http(url, data, hdr, method, timeout=60)
        return 200, (b if raw else json.loads(b.decode("utf-8") or "{}"))
    except urllib.error.HTTPError as e:
        return e.code, {}


def load_file(path, default):
    """-> (parsed JSON, sha).  DRY_RUN reads LOCAL_DIR instead."""
    if DRY:
        p = os.path.join(ENV("LOCAL_DIR") or ".", path)
        return (json.load(open(p, encoding="utf-8-sig")) if os.path.exists(p) else default), None
    st, j = gh("GET", path)
    if st == 404:
        return default, None
    if st != 200:
        raise RuntimeError(f"GitHub GET {path} -> HTTP {st}")
    content = base64.b64decode(j.get("content") or "") if j.get("encoding") == "base64" else None
    if not content:
        st2, content = gh("GET", path, raw=True)
        if st2 != 200:
            raise RuntimeError(f"GitHub raw GET {path} -> HTTP {st2}")
    return json.loads(content.decode("utf-8-sig")), j.get("sha")


def save_file(path, obj, sha, message):
    """-> True on success, False on sha conflict (someone else wrote first)."""
    text = json.dumps(obj, indent=2, ensure_ascii=False)
    if DRY:
        if ENV("DRY_WRITE") == "1":
            p = os.path.join(ENV("LOCAL_DIR") or ".", path)
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            open(p, "w", encoding="utf-8").write(text)
        return True
    body = {"message": message, "content": base64.b64encode(text.encode("utf-8")).decode(), "branch": BRANCH}
    if sha:
        body["sha"] = sha
    st, _ = gh("PUT", path, body)
    if st in (200, 201):
        return True
    if st in (409, 422):
        return False
    raise RuntimeError(f"GitHub PUT {path} -> HTTP {st}")


def to_int(v):
    try:
        n = int(str(v).strip())
        return n if 0 <= n <= 99 else None
    except (TypeError, ValueError):
        return None


def merge_results(results, web, today):
    """Fill ONLY missing results. Returns (added list, mismatch list (recent only))."""
    added, mismatch = [], []
    for (mk, d), v in sorted(web.items(), key=lambda kv: (kv[0][1], MARKETS.index(kv[0][0]))):
        if d > today:
            continue
        cur = to_int((results.get(mk) or {}).get(d.isoformat()))
        if cur is None:
            results.setdefault(mk, {})[d.isoformat()] = v
            added.append((mk, d, v))
        elif cur != v and (today - d).days <= 10:
            mismatch.append((mk, d, cur, v))
    return added, mismatch


# ------------------------------------------------------------------ plan (v7_plan.json: tool + bot dono yahi padhte hain)
DEFAULT_PLAN = {"version": "7.3", "payout": 90, "commission_pct": 5, "heavy_experiment": True,
                "markets": {"Gali": {"play": True, "skip_ranks": [1], "stake": 125, "haruf": {"type": "bahar", "stake": 200}},
                            "Desawar": {"play": True, "skip_ranks": [], "stake": 75, "haruf": {"type": "andar", "stake": 150}},
                            "Ghaziabad": {"play": True, "skip_ranks": [], "stake": 40, "haruf": None},
                            "Faridabad": {"play": False, "skip_ranks": [], "stake": 0, "haruf": None}}}


def load_plan():
    for p in ([os.path.join(ENV("LOCAL_DIR") or ".", "v7_plan.json")] if DRY else [os.path.join(HERE, "..", "v7_plan.json")]):
        try:
            j = json.load(open(p, encoding="utf-8-sig"))
            if j.get("markets"):
                return j
        except (OSError, ValueError):
            pass
    try:                                                   # fallback: GitHub raw
        j = json.loads(http(f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/v7_plan.json?t={int(time.time())}", headers=UA).decode("utf-8-sig"))
        if j.get("markets"):
            return j
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_PLAN


def resolve_plan(plan, today):
    """Apply a dated override (plan["overrides"]) for today's date, if any."""
    for o in plan.get("overrides") or []:
        try:
            if o.get("markets") and o["from"] <= today.isoformat() <= o["to"]:
                q = dict(plan); q["markets"] = o["markets"]; q["label"] = o.get("label"); q["ignore_month_mult"] = bool(o.get("ignore_month_mult")); return q
        except (KeyError, TypeError):
            continue
    return plan


def plan_text(plan):
    parts = []
    for T in ("Gali", "Desawar", "Ghaziabad", "Faridabad"):
        p = mplan(plan, T)
        if p:
            k = plan_count(p) - len(set(p.get("skip_ranks") or []))
            parts.append(f"{T} {k} jodi × ₹{p['stake']}" + (" (MAIN chhod kar)" if 1 in (p.get("skip_ranks") or []) else ""))
    if plan.get("calendar"):
        parts.append("din/mahine/cool-down ke hisaab se stake 0.5x-1.5x")
    return ", ".join(parts) + (f" [{plan['label']}]" if plan.get("label") else "")


def mplan(plan, T, rd=None):
    p = (plan.get("markets") or {}).get(T)
    if not (p and p.get("play", True) and p.get("stake", 0) > 0):
        return None
    if rd is not None:
        rs = rd.isoformat()
        if (p.get("from") and rs < p["from"]) or (p.get("to") and rs > p["to"]):
            return None
    return p


def plan_count(p):
    try:
        c = int(p.get("count") or 8)
    except (TypeError, ValueError):
        c = 8
    return max(1, min(12, c))


def date_drop(plan, T, rd, eng=None):
    """Numbers removed by the date rule (plan['date_rule']): day, palti, and own_palti (with optional extra.from)."""
    dr = (plan or {}).get("date_rule") or {}
    if not dr or rd is None or (dr.get("from") and rd.isoformat() < dr["from"]):
        return []
    kinds = list((dr.get("markets") or {}).get(T) or [])
    ex = dr.get("extra") or {}
    if ex and not (ex.get("from") and rd.isoformat() < ex["from"]):
        for rk in (ex.get("markets") or {}).get(T) or []:
            if rk not in kinds:
                kinds.append(rk)
    if not kinds:
        return []
    out = []
    if "day" in kinds:
        out.append(rd.day)
    if "palti" in kinds:
        pl = (rd.day % 10) * 10 + rd.day // 10
        if pl not in out:
            out.append(pl)
    if "own_palti" in kinds and eng is not None:
        pv = None
        for k in (1, 2, 3, 4):
            pv = eng.get(T, rd - datetime.timedelta(days=k))
            if pv is not None:
                break
        if pv is not None:
            op = (pv % 10) * 10 + pv // 10
            if op != pv and op not in out:
                out.append(op)
    return out


def ds_digit_drop(plan, T, rd, eng=None):
    """Numbers dropped by matching same-day Desawar digit (plan['ds_digit_rule'])."""
    dr = (plan or {}).get("ds_digit_rule") or {}
    if not dr or rd is None or eng is None or (dr.get("from") and rd.isoformat() < dr["from"]):
        return set()
    kinds = (dr.get("markets") or {}).get(T) or []
    if not kinds:
        return set()
    ds = eng.get("Desawar", rd)
    if ds is None:
        return set()
    drop = set()
    if "bahar" in kinds:
        drop.update(n for n in range(100) if n % 10 == ds % 10)
    if "andar" in kinds:
        drop.update(n for n in range(100) if n // 10 == ds // 10)
    return drop


def round_drop(plan, T, rd):
    """Gol numbers (10, 20 ... 00) removed by plan['round_rule'] (V7.7 trial, 13 Dec 2026 se)."""
    rr = (plan or {}).get("round_rule") or {}
    if not rr or rd is None or (rr.get("from") and rd.isoformat() < rr["from"]) or T not in (rr.get("markets") or []):
        return set()
    return {n for n in range(100) if n % 10 == 0}


def skip_rule(plan, T, rd):
    """-> reason text if plan['skip_rule'] says: skip market T on rd (V7.7 trial), else None."""
    sr = (plan or {}).get("skip_rule") or {}
    if not sr or rd is None or (sr.get("from") and rd.isoformat() < sr["from"]):
        return None
    c = (sr.get("markets") or {}).get(T) or {}
    dn = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][rd.weekday()]
    return (c.get("why") or (dn + " skip")) if dn in (c.get("weekdays") or []) else None


def cold_cfg(plan, T, rd):
    """Effective cold config (days, sources) for market T on rd (supports V7.6 per-market by_market)."""
    cr = (plan or {}).get("cold_rule") or {}
    if not cr or rd is None:
        return None
    bm = (cr.get("by_market") or {}).get(T)
    if bm:
        if bm.get("from") and rd.isoformat() < bm["from"]:
            return None
        try:
            w = int(bm.get("days") or 0)
        except (TypeError, ValueError):
            return None
        if w < 1:
            return None
        return min(60, w), (bm.get("sources") or cr.get("sources") or DAY_ORDER)
    if (cr.get("from") and rd.isoformat() < cr["from"]) or T not in (cr.get("markets") or []):
        return None
    try:
        w = int(cr.get("days") or 0)
    except (TypeError, ValueError):
        return None
    return (min(60, w), (cr.get("sources") or DAY_ORDER)) if w >= 1 else None


def cold_seen(plan, T, rd, eng):
    """Thanda niyam (plan['cold_rule']): numbers seen in any source market in last `days` calendar days, or earlier today."""
    if eng is None:
        return None
    cfg = cold_cfg(plan, T, rd)
    if not cfg:
        return None
    w, src = cfg
    seen = set()
    for k in range(1, w + 1):
        for m in src:
            v = eng.get_any(m, rd - datetime.timedelta(days=k))
            if v is not None:
                seen.add(v)
    pos = DAY_ORDER.index(T) if T in DAY_ORDER else -1
    for m in src:
        if m in DAY_ORDER and DAY_ORDER.index(m) < pos:
            v = eng.get_any(m, rd)
            if v is not None:
                seen.add(v)
    return seen


def plan_nums(p, slate12, plan=None, T=None, rd=None, eng=None):
    skip = set(p.get("skip_ranks") or [])
    dd = set(date_drop(plan, T, rd, eng)) if plan is not None and T else set()
    dsd = (ds_digit_drop(plan, T, rd, eng) | round_drop(plan, T, rd)) if plan is not None and T else set()
    seen = cold_seen(plan, T, rd, eng) if plan is not None and T else None
    return [n for i, n in enumerate(slate12[:plan_count(p)]) if (i + 1) not in skip and n not in dd and n not in dsd and (seen is None or n in seen)]


def plan_dropped(p, slate12, plan, T, rd, eng):
    """-> (numbers removed by date/ds_digit rule, numbers removed as thanda), in list order."""
    raw = plan_nums(p, slate12)
    dd = set(date_drop(plan, T, rd, eng)) | ds_digit_drop(plan, T, rd, eng) | round_drop(plan, T, rd)
    keep = plan_nums(p, slate12, plan, T, rd, eng)
    return [n for n in raw if n in dd], [n for n in raw if n not in dd and n not in keep]


DN = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def hit8(eng, mk, rd):
    """Was the result of mk on result-date rd inside that day's V7 top-8?  True/False/None (no result yet)."""
    v = eng.get(mk, rd)
    if v is None or V.closed(mk, rd):
        return None
    return v in eng.slate(mk, rd)[0]


def stake_mult(eng, plan, T, rd):
    """-> (mult, why list, skip?) for market T on result-date rd: weekday x month x cool-down, capped. Jodi only; haruf flat."""
    cal = plan.get("calendar") or {}
    mult, why, skip = 1.0, [], False
    sk = skip_rule(plan, T, rd)
    if sk:
        skip = True; why.append(sk)
    if not cal:
        return mult, why, skip
    wm = ((cal.get("weekday_mult") or {}).get(T) or {}).get(DN[rd.weekday()])
    if wm and wm != 1:
        mult *= wm; why.append(f"{DN[rd.weekday()]} {wm}x")
    if not plan.get("ignore_month_mult"):
        mm = ((cal.get("month_mult") or {}).get(T) or {}).get(MN[rd.month - 1])
        if mm and mm != 1:
            mult *= mm; why.append(f"{MN[rd.month - 1]} {mm}x")
    cd = cal.get("cooldown")
    if cd and T in ("Gali", "Desawar"):
        tD = rd if T == "Gali" else rd - D1                       # the Desawar morning that would make this draw 'thanda'
        rb = int(cd.get("rebound_after_days") or 2)
        sm = cd.get("same_day_mult", 0.5); rm = cd.get("rebound_mult") or 1.5
        if hit8(eng, "Desawar", tD) is True:
            mult *= sm; why.append(f"thanda din (Desawar {fmt_day(tD)} hit tha) {sm}x")
            if T == "Desawar" and cd.get("double_payout_skip_desawar"):
                pg = mplan(plan, "Gali", tD); vg = eng.get("Gali", tD)
                if pg and vg is not None and not V.closed("Gali", tD) and vg in plan_nums(pg, eng.slate12("Gali", tD)[0], plan, "Gali", tD, eng):
                    skip = True; why.append("double payout (Gali bhi hit) - SKIP")
        if hit8(eng, "Desawar", tD - datetime.timedelta(days=rb)) is True:
            mult *= rm; why.append(f"garam din (Desawar {fmt_day(tD - datetime.timedelta(days=rb))} hit ke {rb} din baad) {rm}x")
    lo, hi = (cal.get("cap") or [0.5, 1.5])[:2]
    mult = round(max(lo, min(hi, mult)), 3)
    return mult, why, skip


def eff_stake(eng, plan, T, rd):
    """Rupees per jodi today (0 = skip)."""
    p = mplan(plan, T, rd)
    if not p:
        return 0
    mult, why, skip = stake_mult(eng, plan, T, rd)
    if skip:
        return 0
    rt = (plan.get("calendar") or {}).get("round_to") or 5
    return int(math.floor(p["stake"] * mult / rt + 0.5) * rt)          # half-up, same as the tool's Math.round


def haruf_of(p, units, tens):
    """V7's own haruf digit -> (label, digit, stake) or None.  (Plan rule: see haruf_pick.)"""
    h = p.get("haruf") if p else None
    if not h or not h.get("stake"):
        return None
    return ("ANDAR (pehla ank)", tens, h["stake"]) if h.get("type") == "andar" else ("BAHAR (aakhri ank)", units, h["stake"])


def prev_open(T, d):
    """Last date before d on which market T is not closed."""
    x = d - D1
    g = 0
    while V.closed(T, x) and g < 5:
        x -= D1
        g += 1
    return x


def haruf_pick(plan, T, rd, eng, p, units, tens):
    """Haruf to play under the plan (plan['haruf_rule']) -> None, or dict(label, type, digit, stake, v7, why, rule).  digit None = aaj haruf nahi.
    pick 'prev2': digit of the market's result two draws back ('parson wala'), when the last draw's digit differs; if both are the same digit ->
    V7's digit, unless that is the same digit too -> no haruf.  Missing results -> V7's digit.  Same logic as v7HarufPick in the tool."""
    base = haruf_of(p, units, tens)
    if not base:
        return None
    typ = "andar" if base[0].startswith("ANDAR") else "bahar"
    r = {"label": base[0], "type": typ, "digit": base[1], "stake": base[2], "v7": base[1], "why": "", "rule": False}
    hr = (plan or {}).get("haruf_rule") or {}
    cfg = None
    if hr and rd is not None and eng is not None and not (hr.get("from") and rd.isoformat() < hr["from"]):
        cfg = (hr.get("markets") or {}).get(T)
    if not cfg or cfg.get("type") != typ or cfg.get("pick") != "prev2":
        return r
    d1 = prev_open(T, rd)
    d2 = prev_open(T, d1)
    a1, a2 = eng.get(T, d1), eng.get(T, d2)
    if a1 is None or a2 is None:
        r["why"] = f"{T} ka {fmt_day(d1 if a1 is None else d2)} wala result nahi mila, isliye V7 ka ank"
        return r
    k1, k2 = (a1 // 10, a2 // 10) if typ == "andar" else (a1 % 10, a2 % 10)
    r["rule"] = True
    if k2 != k1:
        r["digit"] = k2
        r["why"] = f"parson wala ank ({fmt_day(d2)}: {a2:02d})" + (f"; V7 ka ank {base[1]}" if base[1] != k2 else "; V7 ka bhi yahi")
        return r
    if base[1] != k1:
        r["why"] = f"kal aur parson dono ka {typ} {k1} tha, isliye V7 ka ank"
        return r
    r["digit"] = None
    r["why"] = f"kal aur parson dono ka {typ} {k1} tha aur V7 ka ank bhi {k1} hai: aaj {typ} haruf nahi"
    return r


# ------------------------------------------------------------------ model
class Engine:
    def __init__(self, results, logic=None):
        self.data = collections.defaultdict(dict)
        for mk in MARKETS:
            for ds, v in (results.get(mk) or {}).items():
                try:
                    d = datetime.date.fromisoformat(ds)
                except (TypeError, ValueError):
                    continue
                n = to_int(v)
                if n is not None and not V.closed(mk, d):
                    self.data[mk][d] = n
        self.extra = {mk: {} for mk in EXTRA_MARKETS}       # Delhi / Shree Ganesh: sirf thanda niyam ke liye
        for mk in EXTRA_MARKETS:
            for ds, v in (results.get(mk) or {}).items():
                try:
                    d = datetime.date.fromisoformat(ds)
                except (TypeError, ValueError):
                    continue
                n = to_int(v)
                if n is not None:
                    self.extra[mk][d] = n
        self.m = V.V7(self.data)
        L = logic or json.load(open(os.path.join(HERE, "v7_logic.json"), encoding="utf-8"))
        self.logic = L["markets"]
        self.version = L.get("version", "?")
        ex = L.get("exclude_same_day") or {}
        V.EXCLUDE_SAME_DAY.clear()
        V.EXCLUDE_SAME_DAY.update({k: set(v) for k, v in ex.items()})

    def get(self, mk, d):
        return self.data[mk].get(d)

    def get_any(self, mk, d):
        """Result of any of the six markets (the four model markets + Delhi / Shree Ganesh)."""
        if mk in self.extra:
            return self.extra[mk].get(d)
        return self.data[mk].get(d) if mk in MARKETS else None

    def slate(self, T, td):
        return self.m.slate(T, td, self.logic[T])          # (8 numbers, units digit, tens digit)

    def slate12(self, T, td):
        """(ranks 1-12, units digit, tens digit) - same order as slate(); ranks 9-12 for plans with count > 8."""
        G = td - D1 if T == "Desawar" else td
        s = self.m.scores(T, G, self.logic[T])
        order = sorted(range(100), key=lambda n: -s.get(n, 0))
        tens = [0.0] * 10; units = [0.0] * 10
        for n in range(100):
            tens[n // 10] += s.get(n, 0); units[n % 10] += s.get(n, 0)
        return order[:12], max(range(10), key=lambda i: units[i]), max(range(10), key=lambda i: tens[i])

    def needs(self, T, td):
        """Same-day inputs a market's slate depends on: [(market, result date)]."""
        ex = V.EXCLUDE_SAME_DAY.get(T, set())
        if T == "Desawar":
            return [(X, td - D1) for X in ("Faridabad", "Ghaziabad", "Gali") if X not in ex]
        if T == "Faridabad":
            return [("Desawar", td)]
        if T == "Ghaziabad":
            return [("Faridabad", td)]
        if T == "Gali":
            return [("Faridabad", td), ("Ghaziabad", td)]
        return []

    def missing_inputs(self, T, td):
        """Results the rules read (last 3 game days) that are not closed but missing."""
        G = td - D1 if T == "Desawar" else td
        order = ["Faridabad", "Ghaziabad", "Gali", "Desawar"]
        ex = V.EXCLUDE_SAME_DAY.get(T, set())
        miss = []
        for lag in (0, 1, 2):
            for X in MARKETS:
                if lag == 0 and (order.index(X) >= order.index(T) or X in ex):
                    continue
                rd = G - datetime.timedelta(days=lag) + (D1 if X == "Desawar" else datetime.timedelta(0))
                if not V.closed(X, rd) and self.get(X, rd) is None:
                    miss.append((X, rd))
        return miss


# ------------------------------------------------------------------ messages
def esc(s):
    return html.escape(str(s), quote=False)


def forward_text(T, td, p, slate12, units, tens, amounts=True, st=None, skip_why=None, plan=None, eng=None):
    nums = plan_nums(p, slate12, plan, T, td, eng)
    st = p["stake"] if st is None else st
    lines = [f"{T.upper()} {fmt_day(td)}" + (" (subah)" if T == "Desawar" else "")]
    if skip_why:
        lines.append("AAJ SKIP - kuch mat lagao (" + ", ".join(skip_why) + ")")
        return "<pre>" + esc("\n".join(lines)) + "</pre>"
    if nums:
        lines.append("  ".join(f"{n:02d}" for n in nums))
    if amounts and nums:
        lines.append(f"har jodi ₹{st} ({len(nums)} jodi = ₹{inr(len(nums) * st)})")
    h = haruf_pick(plan, T, td, eng, p, units, tens)
    if h and h["digit"] is not None:
        lines.append(f"{h['label'].split(' ')[0].title()} ({h['label'].split('(')[1]} {h['digit']}" + (f" – ₹{h['stake']}" if amounts else ""))
    return "<pre>" + esc("\n".join(lines)) + "</pre>"


def day_pnl(eng, plan, T, rd):
    """(played?, jodi hit?, haruf hit or None, rupees incl. commission) for one market-day under the plan."""
    p = mplan(plan, T, rd)
    v = eng.get(T, rd)
    if not p or v is None:
        return False, False, None, 0
    slate12, units, tens = eng.slate12(T, rd)
    nums = plan_nums(p, slate12, plan, T, rd, eng)
    comm = (plan.get("commission_pct") or 0) / 100
    pay = plan.get("payout") or 90
    st = eff_stake(eng, plan, T, rd)
    if st <= 0:
        return False, False, None, 0                       # skip day (double payout) - nothing played
    stake = len(nums) * st
    r = (pay * st if v in nums else 0) - stake + comm * stake
    hh = None
    h = haruf_pick(plan, T, rd, eng, p, units, tens)
    if h and h["digit"] is not None:
        dig = v // 10 if h["type"] == "andar" else v % 10
        hh = dig == h["digit"]
        r += (9 * h["stake"] if hh else 0) - h["stake"] + comm * h["stake"]
    return True, v in nums, hh, r


def result_line(eng, plan, mk, d):
    v = eng.get(mk, d)
    if v is None:
        return f"{mk} ({fmt_day(d)}) band tha." if V.closed(mk, d) else f"{mk} ({fmt_day(d)}) ka result abhi nahi mila."
    s = f"{mk} ({fmt_day(d)}) aaya: <b>{v:02d}</b>"
    played, hit, hh, r = day_pnl(eng, plan, mk, d)
    if played:
        s += "  ✅ PASS" if hit else "  ❌"
        if hh is not None:
            s += " · haruf " + ("✅" if hh else "❌")
        s += f" ({signed_inr(r)})"
    return s


def heavy_stats(eng, state):
    """Heavy-number experiment: how often did the khaiwala's 'bhaari' numbers come?"""
    n = h = 0; e = 0.0
    for k, nums in (state.get("heavy") or {}).items():
        ds, mk = k.split(":")
        v = eng.get(mk, datetime.date.fromisoformat(ds))
        if v is None or not nums:
            continue
        n += 1; e += len(set(nums)) / 100; h += v in nums
    return n, h, e


def morning_report(eng, plan, td, played, state):
    """After Desawar (result date td): yesterday's game day + month so far (plan + commission)."""
    G = td - D1
    parts, tot = [], 0
    for T in played:
        rd = td if T == "Desawar" else G
        ok, hit, hh, r = day_pnl(eng, plan, T, rd)
        if ok:
            parts.append(f"{T} {'✅' if hit else '❌'}" + ("" if hh is None else ("✅" if hh else "❌")))
            tot += r
    lines = [f"🌅 {result_line(eng, plan, 'Desawar', td)}"]
    if parts:
        lines.append(f"{fmt_day(G)} ka hisaab: " + " · ".join(parts) + f" → <b>{signed_inr(tot)}</b>")
    hits = n = 0; mt = 0
    g = G.replace(day=1)
    while g <= G:
        for T in played:
            ok, hit, hh, r = day_pnl(eng, plan, T, g + D1 if T == "Desawar" else g)
            if ok:
                n += 1; hits += hit; mt += r
        g += D1
    if n:
        span = fmt_day(G) if G.day == 1 else f"1–{fmt_day(G)}"
        lines.append(f"Is mahine ({span}): {hits} hit / {n} khel → <b>{signed_inr(mt)}</b> ({plan.get('commission_pct', 0)}% commission ke saath)")
    hn, hh_, he = heavy_stats(eng, state)
    if hn:
        lines.append(f"🧪 Bhaari-number prayog: {hn} din, bhaari numbers {hh_} baar aaye (andaaze se {he:.1f})")
    shut = [mk for mk in ("Faridabad", "Ghaziabad", "Gali") if V.closed(mk, td)]
    if shut:
        lines.append("Aaj " + ", ".join(shut) + " band hain (mahine ka aakhri din).")
    if V.closed("Desawar", td + D1):
        lines.append("Kal subah Desawar band hai (1 tarikh), to aaj raat Desawar ke numbers nahi aayenge.")
    lines.append(f"<i>V{eng.version} plan ke hisaab se.</i>")
    return "\n".join(lines)


# ------------------------------------------------------------------ one run
def plan_messages(now, eng, plan, state, mismatch, conflicts, web_ok, mode):
    """Decide what to send. Returns list of (state_keys or None, [messages])."""
    today = now.date()
    played = [T for T in ["Ghaziabad", "Gali", "Desawar", "Faridabad"] if mplan(plan, T, today)]
    sent = state.setdefault("sent", {})
    out = []

    # A. data warnings (once each)
    warn = []
    for mk, d, cur, v in mismatch:
        k = f"mismatch:{mk}:{d}:{cur}:{v}"
        if k not in sent:
            warn.append((k, f"• {mk} {fmt_day(d)}: aapke tool mein <b>{cur:02d}</b>, website par <b>{v:02d}</b>"))
    for (mk, d), (va, vb) in sorted(conflicts.items(), key=lambda kv: kv[0][1]):
        k = f"conflict:{mk}:{d}"
        if (today - d).days <= 2 and k not in sent and eng.get(mk, d) is None:
            warn.append((k, f"• {mk} {fmt_day(d)}: dono websites alag result dikha rahi hain ({va:02d} / {vb:02d}), isliye maine nahi bhara"))
    if warn:
        msg = ("⚠️ <b>Result check</b>\n" + "\n".join(w for _, w in warn) +
               "\nSahi result tool mein daal do (main purana result khud nahi badalta). Tool mein daalte hi agle numbers usi se banenge.")
        out.append(([k for k, _ in warn], [msg]))

    # B. slates
    for T in played:
        p = mplan(plan, T, today)
        for td in ([today, today + D1] if T == "Desawar" else [today]):
            if V.closed(T, td) or eng.get(T, td) is not None:
                continue
            key = f"slate:{T}:{td}"
            if key in sent and mode != "test":
                continue
            pm, off = PREREQ[T]
            pd = td + datetime.timedelta(days=off)
            have_pre = all(eng.get(X, xd) is not None or V.closed(X, xd) for X, xd in eng.needs(T, td))
            cutoff = at(td, CUTOFF[T])
            if mode == "test":
                if not have_pre:
                    out.append((None, [f"⏳ {T} ({fmt_day(td)}): {pm} ka result aate hi numbers aayenge ({pm} result {DRAW_TEXT[pm]})."]))
                    break
                slate8, units, tens = eng.slate12(T, td)
                pv = eng.get(pm, pd)
                mult, why, skip = stake_mult(eng, plan, T, td); st = eff_stake(eng, plan, T, td)
                info = f"🎯 <b>{T.upper()} ({fmt_day(td)})</b> – final numbers ({pm} {'band tha' if pv is None else f'aaya {pv:02d}'})"
                info += f"\n💰 Aaj: {len(plan_nums(p, slate8, plan, T, td, eng))} jodi × ₹{st}" + (f" ({' · '.join(why)})" if why else "") + (" → SKIP" if skip else "")
                out.append((None, [info, forward_text(T, td, p, slate8, units, tens, plan.get('copy_amounts', True) is not False, st, why if skip else None, plan, eng)]))
                break
            if not have_pre:
                ak = f"alert:{pm}:{pd}"
                if now > at(pd, RESULT_WINDOW[pm][1]) and now < cutoff and ak not in sent:
                    why = "" if web_ok else " (result websites GitHub se nahi khul rahi)"
                    out.append(([ak], [f"⚠️ {pm} ({fmt_day(pd)}) ka result abhi tak nahi mila{why}.\n"
                                       f"{T} ke numbers result milte hi bhej dunga. Jaldi ho to tool mein result daal do ya tool khud dekh lo."]))
                continue
            if now > cutoff:
                continue
            slate8, units, tens = eng.slate12(T, td)
            nums = plan_nums(p, slate8, plan, T, td, eng)
            mult, why, skip = stake_mult(eng, plan, T, td); st = eff_stake(eng, plan, T, td)
            info = [f"🎯 <b>{T.upper()} ({fmt_day(td)}{' subah' if T == 'Desawar' else ''})</b> – V{eng.version}",
                    result_line(eng, plan, pm, pd)]
            if skip:
                info.append("⛔ <b>AAJ SKIP</b> – " + " · ".join(why) + ". Aaj " + T + " mein kuch mat lagao.")
            else:
                info.append(f"💰 Aaj: <b>{len(nums)} jodi × ₹{st}</b>" + (f" ({' · '.join(why)} → ₹{p['stake']} × {mult})" if why else " (normal din)"))
            keys = [key]
            if pm in played and eng.get(pm, pd) is not None:
                keys.append(f"res:{pm}:{pd}")
            dropped, thanda = plan_dropped(p, slate8, plan, T, td, eng)
            if dropped:
                info.append("📅 " + " ".join(f"{n:02d}" for n in dropped) + " list se hataya (tarikh / kal ke number ka palti / gol number - operator ise kam kholta hai)")
            if thanda:
                cw = (cold_cfg(plan, T, td) or (14,))[0]
                info.append("❄ " + " ".join(f"{n:02d}" for n in thanda) + f" thanda ({cw} din se kisi market mein nahi aaya) - list se hataya")
            h = haruf_pick(plan, T, td, eng, p, units, tens)
            if h and h["digit"] is not None:
                info.append(f"Haruf: <b>{h['label']} {h['digit']}</b> ₹{h['stake']}" + (f" ({h['why']})" if h["why"] else ""))
            elif h:
                info.append(f"Haruf: aaj nahi ({h['why']})")
            miss = [x for x in eng.missing_inputs(T, td) if x != (pm, pd)]
            if miss:
                info.append("⚠️ Ye results data mein nahi hain, numbers tool se thode alag ho sakte hain: " +
                            ", ".join(f"{x} {fmt_day(d)}" for x, d in miss))
            info.append(f"Neeche wala message khaiwale ko bhejo (tap karke copy). {T} result {DRAW_TEXT[T]}.")
            msgs = ["\n".join(info), forward_text(T, td, p, slate8, units, tens, plan.get('copy_amounts', True) is not False, st, why if skip else None, plan, eng)]
            if T == "Gali" and plan.get("heavy_experiment", True):
                msgs.append("🧪 Prayog: khaiwale se poochho aaj Gali mein sabse BHAARI 5 number kaunse hain (jahan sabse zyada paisa laga hai), "
                            "aur mujhe reply karo:\n<code>bhaari 12 34 56 78 90</code>\nMain jaanchunga ki operator unhe bachata hai ya nahi.")
            out.append((keys, msgs))

    if mode == "test":
        return out

    # C. PASS/FAIL for played results not yet reported (Desawar -> morning report)
    done = {k for keys, _ in out if keys for k in keys}
    for T in played:
        for d in (today - D1, today):
            k = f"res:{T}:{d}"
            if eng.get(T, d) is None or k in sent or k in done:
                continue
            if not (at(d, RESULT_WINDOW[T][0]) <= now <= at(d, RESULT_WINDOW[T][1]) + REPORT_FOR):
                continue
            if T == "Desawar":
                out.append(([k], [morning_report(eng, plan, d, played, state)]))
            else:
                out.append(([k], ["📢 " + result_line(eng, plan, T, d)]))
    return out


# ------------------------------------------------------------------ telegram
def tg_api(method, body):
    tok = (ENV("TELEGRAM_BOT_TOKEN") or "").strip()
    if not tok:
        return None
    try:
        j = json.loads(http(f"https://api.telegram.org/bot{tok}/{method}", json.dumps(body).encode(), {"Content-Type": "application/json"}).decode())
        return j if j.get("ok") else False
    except urllib.error.HTTPError as e:
        log(f"  telegram {method} HTTP {e.code}")          # never print the token / URL
        return False
    except Exception as e:  # noqa: BLE001
        log(f"  telegram {method} error {type(e).__name__}")
        return False


def tg_send(text):
    tok, chat = (ENV("TELEGRAM_BOT_TOKEN") or "").strip(), (ENV("TELEGRAM_CHAT_ID") or "").strip()
    if DRY:
        log("----- TELEGRAM -----\n" + text)
        return True
    if not tok or not chat:
        return None                                   # not set up yet
    for _ in range(3):
        r = tg_api("sendMessage", {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True})
        if r:
            return True
        time.sleep(3)
    return False


HEAVY_RE = re.compile(r"^\s*(?:bhaari|bhari|heavy|भारी)\s*(gali|desawar|ghaziabad|faridabad)?\s*[:\-]?\s*([\d][\d\s,./]*)$", re.I)


def read_heavy_replies(state, now):
    """Poll Telegram for 'bhaari 12 34 56 78 90' replies from the user; store under result date + market."""
    chat = (ENV("TELEGRAM_CHAT_ID") or "").strip()
    if DRY or not chat:
        return []
    body = {"timeout": 0, "allowed_updates": ["message"]}
    if state.get("tg_offset"):
        body["offset"] = state["tg_offset"]
    r = tg_api("getUpdates", body)
    if not r:
        return []
    acks = []
    for u in r.get("result", []):
        state["tg_offset"] = max(state.get("tg_offset") or 0, u["update_id"] + 1)
        msg = u.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != chat:
            continue
        m = HEAVY_RE.match(msg.get("text") or "")
        if not m:
            continue
        nums = sorted({int(x) for x in re.findall(r"\d{1,2}", m.group(2)) if 0 <= int(x) <= 99})
        if not nums:
            continue
        mk = (m.group(1) or "Gali").capitalize()
        t = datetime.datetime.fromtimestamp(msg.get("date", now.timestamp()), IST)
        rd = t.date()
        if mk == "Desawar" and t.hour >= 12:
            rd += D1                                   # evening reply is about next morning's Desawar
        state.setdefault("heavy", {})[f"{rd}:{mk}"] = nums
        acks.append(f"✅ Note kar liya: {mk} {fmt_day(rd)} bhaari = " + " ".join(f"{n:02d}" for n in nums))
    return acks


# ------------------------------------------------------------------ yearly retrain (1 Jan)
def retrain(results, year, state):
    """Train V7 on 2013..(year-1) from spi_results.json, write automation/v7_logic.json + v7_logic.json (root)."""
    eng = Engine(results)
    A, B = datetime.date(2013, 1, 1), datetime.date(year - 1, 12, 31)
    M = A + (B - A) / 2
    new = {"version": eng.version, "trained_on": f"{A}..{B} (spi_results.json, auto {year}-01-01)",
           "engine_note": "auto-retrained; same V7.3 method", "exclude_same_day": {k: sorted(v) for k, v in V.EXCLUDE_SAME_DAY.items()},
           "markets": {T: eng.m.learn(T, A, M, B) for T in V.TARGETS}}
    ok = all(20 <= len(new["markets"][T]["rules"]) <= 400 and new["markets"][T]["adjust"] for T in V.TARGETS)
    # last year: old vs new logic (new is in-sample for that year, so only a sanity check)
    old_h = new_h = n = 0
    for T in V.TARGETS:
        d = datetime.date(year - 1, 1, 1)
        while d <= B:
            a = eng.get(T, d)
            if a is not None and not V.closed(T, d):
                n += 1
                old_h += a in eng.m.slate(T, d, eng.logic[T])[0]
                new_h += a in eng.m.slate(T, d, new["markets"][T])[0]
            d += D1
    summary = (f"🧠 <b>Saal {year}: V7 dobara train</b>\nData 2013–{year - 1}. Rules: " +
               ", ".join(f"{T[:3]} {len(new['markets'][T]['rules'])}" for T in V.TARGETS) +
               f"\n{year - 1} par: purana logic {old_h}/{n} hit, naya {new_h}/{n} (naya usi saal par seekha hai, isliye thoda zyada dikhega).")
    if not ok:
        return summary + "\n❌ Sanity check fail – purana logic hi rahega."
    text = json.dumps(new)
    for path in ("automation/v7_logic.json", "v7_logic.json"):
        for attempt in range(3):
            _, sha = load_file(path, {})
            if save_file(path, new, sha, f"V7 auto: yearly retrain {year}"):
                break
            time.sleep(2)
    return summary + "\n✅ Naya logic GitHub par likh diya; tool aur bot ab yahi use karenge."


def now_ist():
    o = ENV("NOW_IST")
    if o:
        return datetime.datetime.fromisoformat(o).replace(tzinfo=IST)
    return datetime.datetime.now(IST)


def prune(sent, today):
    for k in list(sent):
        m = re.search(r"(\d{4}-\d\d-\d\d)", k)
        if m and (today - datetime.date.fromisoformat(m.group(1))).days > 45:
            del sent[k]


def main(mode="normal"):
    now = now_ist()
    today = now.date()
    plan = resolve_plan(load_plan(), today)
    log(f"V7 auto | mode={mode} | {now:%Y-%m-%d %H:%M} IST | plan v{plan.get('version')} {plan.get('label') or ''} markets=" +
        ",".join(T for T in MARKETS if mplan(plan, T, today)))

    a, b = fetch_web(today)
    web, conflicts = combine(a, b, now)
    web_ok = bool(a or b)
    log(f"  websites: A={len(a)} values, B={len(b)} values, usable={len(web)}, conflicts={len(conflicts)}")

    # 1. results -> spi_results.json (fill missing only; retry if the tool wrote at the same time)
    for attempt in range(4):
        results, sha = load_file(RESULTS_PATH, {})
        added, mismatch = merge_results(results, web, today)
        if not added:
            break
        what = ", ".join(sorted({f"{mk} {d}" for mk, d, _ in added}))
        if save_file(RESULTS_PATH, results, sha, f"V7 auto: results {what}"):
            log(f"  results added: {len(added)} ({what})")
            break
        log("  results file changed meanwhile, retrying")
        time.sleep(2 + attempt)
    else:
        raise RuntimeError("could not save spi_results.json")

    # 2. state + yearly retrain + heavy replies
    state, ssha = load_file(STATE_PATH, {"sent": {}})
    sent = state.setdefault("sent", {})
    changed = False
    if mode == "normal" and today.month == 1 and today.day == 1 and f"retrain:{today.year}" not in sent:
        try:
            msg = retrain(results, today.year, state)
        except Exception as e:  # noqa: BLE001
            msg = f"🧠 Saal {today.year} retrain fail: {type(e).__name__}. Purana logic chalta rahega."
        if tg_send(msg):
            sent[f"retrain:{today.year}"] = now.isoformat(timespec="minutes"); changed = True
    eng = Engine(results)
    init_now = "init" not in state and mode != "test"
    if init_now:                                         # first run ever: don't flood old PASS/FAIL reports
        state["init"] = now.isoformat(timespec="minutes")
        for T in MARKETS:
            for d in (today - D1, today):
                if eng.get(T, d) is not None:
                    sent[f"res:{T}:{d}"] = "init"
    acks = read_heavy_replies(state, now)
    if acks:
        changed = True
        for t in acks:
            tg_send(t)
    plan_ = plan_messages(now, eng, plan, state, mismatch, conflicts, web_ok, mode)
    if mode == "test":
        head = (f"✅ <b>V{eng.version} Auto chal raha hai!</b>\nTelegram connect ho gaya. Ab har din numbers apne aap aayenge:\n"
                "• Faridabad ke baad → Ghaziabad\n• Ghaziabad ke baad → Gali (+ BAHAR haruf) aur Desawar (+ ANDAR haruf)\n"
                "• Subah → kal ka hisaab\nPlan: " + plan_text(plan) + ".\nNeeche abhi ki sthiti hai.")
        waiting = [m[0] for k, m in plan_ if k is None and len(m) == 1 and m[0].startswith("⏳")]
        plan_ = [p for p in plan_ if not (p[0] is None and len(p[1]) == 1 and p[1][0].startswith("⏳"))]
        plan_.insert(0, (None, [head + ("\n\n" + "\n".join(waiting) if waiting else "")]))
    failed, not_setup = 0, False
    for keys, msgs in plan_:
        ok = True
        for t in msgs:
            r = tg_send(t)
            if r is None:
                not_setup = True; ok = False
                break
            if not r:
                ok = False; failed += 1
                break
        if ok and keys:
            for k in keys:
                sent[k] = now.isoformat(timespec="minutes")
            changed = True
    log(f"  messages: {len(plan_)} planned, {'Telegram not set up yet' if not_setup else f'{failed} failed'}")

    # 3. state
    prune(sent, today)
    if changed or init_now:
        for attempt in range(4):
            if save_file(STATE_PATH, state, ssha, "V7 auto: sent state"):
                break
            fresh, ssha = load_file(STATE_PATH, {"sent": {}})
            fresh.setdefault("sent", {}).update(sent)
            for k in ("init", "tg_offset", "heavy"):
                if k in state and k not in fresh:
                    fresh[k] = state[k]
            if "heavy" in state:
                fresh.setdefault("heavy", {}).update(state["heavy"])
            state, sent = fresh, fresh["sent"]
        else:
            log("  could not save sent_state.json (will retry next run)")
    if failed or (mode == "test" and (not_setup or not plan_)):
        log("  Telegram problem: check TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID secrets and send /start to your bot")
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in ("normal", "test") else "normal")
