#!/usr/bin/env python3
"""Kairos results (auto) - 17 Dec 2026

Kaam (user ne jaisa kaha):
  1. Har market ke result ke waqt (neeche TIMES table, user ki di hui) dono result chart HAR MINUTE dekhta hai; us se 30 minute
     pehle se har 5 minute par ek nazar (result jaldi aa jaye to).  Jaise hi dono chart par ek hi number aata hai, use
     spi_results.json mein bhar deta hai (page use khud utha lete hain).
  2. Result aane ke baad 15 minute aur har minute dekhta hai: chart par number badle to tool mein bhi badal deta hai.
  3. 30-60 minute baad wali run sab kuch dobara milati hai; aur jab bhi agle market ki nigrani chalti hai, poore mahine ke
     purane result bhi har minute dobara milte hain.
  4. Tool mein haath se bhara result DONO chart se alag ho to use chart wale number se theek kar deta hai.
  5. Dono chart aapas mein alag hon to kuch nahi badalta - sirf results_check.json mein likh deta hai.
  Jo kuch bhi bhara / badla, results_check.json ke "events" mein likha jata hai.
  Koi chart khulna band ho jaye (ya dobara khulne lage) to wo bhi results_check.json ke "src" mein likha jata hai
  ("a" = chart 1, "b" = chart 2, "t" = kab se), taaki setup page bata sake ki script andhi to nahi chal rahi.

Kaise chalta hai: GitHub ka timer (.github/workflows/kairos_results.yml) ise har 5 minute par shuru karta hai. GitHub theek minute par
nahi chalata, isliye result ke waqt ek run rukkar khud har minute dekhti hai (ek waqt mein ek hi run nigrani karti hai).

  python3 automation/kairos_results.py            aam run
  python3 automation/kairos_results.py check      sirf dekho aur batao, kuch likho mat
Sirf Python ki apni library; koi secret nahi chahiye (GitHub Actions ka apna GITHUB_TOKEN kaafi hai).
"""
import base64, datetime, json, os, re, sys, time, traceback, urllib.error, urllib.parse, urllib.request

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
D1 = datetime.timedelta(days=1)
MARKETS = ["Desawar", "Delhi", "Shree Ganesh", "Faridabad", "Ghaziabad", "Gali"]          # ek tarikh ke andar result ka kram
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
RESULTS_PATH, CHECK_PATH, WORKFLOW_FILE = "spi_results.json", "results_check.json", "kairos_results.yml"
ACT_PATH = "bot_activity.json"      # bot ki diary (Bot Room page isi ko padhta hai)

# ---------------------------------------------------------------- TIME (IST) - sirf yahi table badalni hoti hai
# Ye time user ne 17 Dec 2026 ko khud diye.
#   aata  = result aksar is beech aata hai (sirf jaankari ke liye)
#   watch = is waqt se HAR MINUTE chart dekhna
#   late  = is waqt tak result na aaye to har-minute wali nigrani band (uske baad har 15 minute, phir ghante wala milan)
#   open  = us tarikh ka number is waqt se pehle chart par dikhe to maana nahi jata (wahi table jo page ke OPEN mein hai)
# Ghanta 24 ya us se upar = agla din: Gali raat 12 ke baad aata hai par usi (pichhli) tarikh ka hota hai.
TIMES = {
    "Desawar":      {"aata": "5:00-5:30 AM",   "watch": (5, 15),  "late": (7, 30),  "open": (4, 30)},
    "Delhi":        {"aata": "3:00-3:30 PM",   "watch": (15, 0),  "late": (17, 30), "open": (14, 30)},
    "Shree Ganesh": {"aata": "4:30-5:00 PM",   "watch": (16, 45), "late": (19, 0),  "open": (16, 0)},
    "Faridabad":    {"aata": "6:00-6:30 PM",   "watch": (18, 15), "late": (20, 30), "open": (17, 15)},
    "Ghaziabad":    {"aata": "10:00-10:30 PM", "watch": (22, 15), "late": (24, 30), "open": (20, 20)},
    "Gali":         {"aata": "12:00-12:30 AM", "watch": (24, 0),  "late": (26, 30), "open": (22, 45)},
}
PRE = 30             # 'watch' se itne minute pehle se har PRE_EVERY second par ek nazar (result jaldi aa jaye to chhoote nahi)
PRE_EVERY = 300
SETTLE = 15          # dono chart par result aane ke baad itne minute aur har minute (number badle to)
RECHECK = (30, 60)   # result pakka hone ke 30-60 minute baad wali run sab kuch dobara milati hai
SINGLE_WAIT = 10     # number sirf ek chart par ho aur doosra chup ho: itne minute baad bhar do ("ek chart" ke nishaan ke saath)
SINGLE_LATE = 45     # ya 'watch' ke itne minute baad (aam run mein)
MAX_FIX = 3          # ek baar mein is se zyada purane result badalne pade to kuch mat badlo (chart ka dhaancha badla hoga)
SRC_EVERY = 20       # chart ke khulne / na khulne ka badlaav zyada se zyada itne minute mein ek baar likha jata hai
MAX_RUN = 190        # ek run zyada se zyada itne minute chalti hai
KEEP_EVENTS = 80
KEEP_ACT = 300       # diary mein itni line rehti hain

ENV = os.environ.get
REPO_NAME = ENV("GITHUB_REPOSITORY") or "arunk8447ak/spi-pattern-engine"
BRANCH = ENV("BRANCH") or "main"
DRY = ENV("DRY_RUN") == "1"
DIARY = ENV("KAIROS_DIARY") != "0"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-IN,en;q=0.9"}


def _u(s):
    return base64.b64decode(s).decode()


# chart 1: do page (har ek mein Desawar, Faridabad, Ghaziabad, Gali + apna market) ; pichhle mahine ke liye mahine wala page
A_DB = _u("aHR0cHM6Ly9zYXR0YS1raW5nLWZhc3QuY29tL2RlbGhpLWJhemFyL3NhdHRhLXJlc3VsdC1jaGFydC9kYi8=")
A_SG = _u("aHR0cHM6Ly9zYXR0YS1raW5nLWZhc3QuY29tL3NocmktZ2FuZXNoL3NhdHRhLXJlc3VsdC1jaGFydC9zZy8=")
A_MONTH = _u("aHR0cHM6Ly9zYXR0YS1raW5nLWZhc3QuY29tL2NoYXJ0LnBocD9SZXN1bHRGb3I9e21ufS17eX0mbW9udGg9e206MDJkfSZ5ZWFyPXt5fQ==")
# chart 2: ek page mein chhe ke chhe market ; pichhla mahina POST se
B_URL = _u("aHR0cHM6Ly9zYXR0YS1uby1mYXN0LmNvbS9nYWxpL3NhdHRhLWtpbmctcmVzdWx0LWNoYXJ0L2dsLw==")
# chart 3 (31 Dec 2026): chart 1 ke hi parivaar ki doosri site (alag pata, wahi dhaancha).  SIRF tab padhi jati hai jab chart 1 na khule, aur
# chart 1 ki JAGAH li jati hai.  Chart 2 ki jagah kabhi nahi (chart 1 aur chart 3 ek hi parivaar ke hain, do alag gawah nahi).
C_URL = _u("aHR0cHM6Ly9zYXR0YWRlc2F3YXIuY29tLw==")


def log(*a):
    print(*a, flush=True)


def now_ist():
    return datetime.datetime.now(IST)


def sleep(sec):
    time.sleep(max(0.0, sec))


def mins(n):
    return datetime.timedelta(minutes=n)


def at(d, hm):
    """IST datetime for date d at (hour, minute)."""
    return datetime.datetime(d.year, d.month, d.day, tzinfo=IST) + datetime.timedelta(hours=hm[0], minutes=hm[1])


def closed(mk, d):
    """Desawar: mahine ki 1 tarikh band.  Baaki paanch: mahine ka aakhri din band.  (wahi niyam jo page mein hai)"""
    return d.day == 1 if mk == "Desawar" else (d + D1).month != d.month


def iso_t(dt):
    return dt.isoformat(timespec="seconds")


def parse_t(s):
    return datetime.datetime.fromisoformat(s)


def to_int(v):
    try:
        n = int(str(v).strip())
        return n if 0 <= n <= 99 else None
    except (TypeError, ValueError):
        return None


def p2(v):
    return "--" if v is None else "%02d" % v


def day_txt(d):
    return "%d %s" % (d.day, MONTHS[d.month - 1][:3])


# ---------------------------------------------------------------- diary (Bot Room page ke liye; result ke faisle se iska koi lena-dena nahi)
ACT = {"new": [], "keys": set(), "sig": {}, "sig1": {}, "push": False, "run": None, "watched": False, "flag": False}


def act(kind, text, mk=None, key=None, now=None):
    """Diary mein ek line.  kind: start / watch / poll / fill / fix / check / warn / err / end.  key di ho to wahi line ek run mein dobara nahi likhi jati."""
    try:
        if not DIARY:
            return
        if key is not None:
            if key in ACT["keys"]:
                return
            ACT["keys"].add(key)
        ACT["new"].append({"t": iso_t(now or now_ist()), "k": str(kind), "mk": mk, "x": str(text)[:220], "run": ACT.get("run")})
        if kind in ("warn", "err", "fill", "fix"):
            ACT["flag"] = True
    except Exception:  # noqa: BLE001
        pass


def act_times():
    out = {}
    for mk in MARKETS:
        t = TIMES[mk]
        out[mk] = {"aata": t["aata"], "watch": "%02d:%02d" % t["watch"], "late": "%02d:%02d" % t["late"]}
    return out


def act_bytes(repo, head, now):
    """Repo ki purani diary + is run ki nayi line -> file ke bytes.  Kuch bhi gadbad ho to None (diary chhoot jaye, result nahi)."""
    try:
        old = []
        raw = repo.read(ACT_PATH, head)
        if raw:
            try:
                old = list(json.loads(raw.decode("utf-8")).get("lines") or [])
            except Exception:  # noqa: BLE001
                old = []
        lines = (old + ACT["new"])[-KEEP_ACT:]
        doc = {"v": 1, "updated": iso_t(now), "times": act_times(), "pre": PRE, "settle": SETTLE, "lines": lines}
        return json.dumps(doc, indent=0, ensure_ascii=False).encode("utf-8")
    except Exception:  # noqa: BLE001
        return None


def act_flush(repo, now):
    """Run ke ant mein: nigrani hui ho (ya koi chetavni / galti ho) aur kuch line bachi hon to sirf diary ki ek commit."""
    try:
        if not DIARY or not ACT["new"] or not (ACT["watched"] or ACT["flag"]):
            return False
        for _ in range(3):
            head = repo.head()
            b = act_bytes(repo, head, now)
            if b is None:
                return False
            if repo.commit({ACT_PATH: b}, "Kairos auto: bot diary", head):
                ACT["new"] = []
                ACT["flag"] = False
                return True
            sleep(2)
    except Exception:  # noqa: BLE001
        pass
    return False


# ---------------------------------------------------------------- charts
def fetch(url, post=None, tag="chart", tries=2):
    hdr, data, err = dict(UA), None, None
    if post:
        data = urllib.parse.urlencode(post).encode()
        hdr["Content-Type"] = "application/x-www-form-urlencoded"
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=hdr), timeout=25) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            err = e
            if k + 1 < tries:
                sleep(3)
    log(f"  {tag} nahi khula ({type(err).__name__} {getattr(err, 'code', '')})")
    return ""


A_NAMES = {"DSWR": "Desawar", "FRBD": "Faridabad", "GZBD": "Ghaziabad", "GALI": "Gali", "DLBZ": "Delhi", "SRGN": "Shree Ganesh"}
B_NAMES = {"DS": "Desawar", "GL": "Gali", "DL": "Delhi", "SG": "Shree Ganesh", "FB": "Faridabad", "GD": "Ghaziabad"}
C_NAMES = {"desawar": "Desawar", "faridabad": "Faridabad", "ghaziabad": "Ghaziabad", "gali": "Gali", "delhi bazar": "Delhi", "shri ganesh": "Shree Ganesh"}


def parse_a(h, want, need_rows=1):
    """Chart 1 page: DATE | DSWR | ... | GALI  ->  {(market, date): number}, ya None agar page ka dhaancha wo nahi jo hona chahiye."""
    m = re.search(r">\s*DATE\s*</td>(.*?)</tr>", h or "", re.S)
    if not m:
        return None
    cols = [A_NAMES.get(c.upper()) for c in re.findall(r"<th[^>]*>\s*([A-Za-z]+)\s*</th>", m.group(1))]
    if None in cols or len(set(cols)) != len(cols) or set(cols) != set(want):
        return None
    out, rows = {}, 0
    for title, cells in re.findall(r'<td class="day" title="([A-Za-z]+ \d{1,2}, \d{4})"\s*>\s*\d{1,2}\s*</td>((?:\s*<td class="number">[^<]*</td>)+)', h):
        try:
            d = datetime.datetime.strptime(title, "%B %d, %Y").date()
        except ValueError:
            return None
        vals = re.findall(r'<td class="number">\s*([^<]*?)\s*</td>', cells)
        if len(vals) != len(cols):
            return None
        rows += 1
        for mk, v in zip(cols, vals):
            if re.fullmatch(r"\d{1,2}", v):
                out[(mk, d)] = int(v)
    return out if rows >= need_rows else None


def parse_c(h, need_rows=1):
    """Chart 3 ka pehla page: kai chhoti table (DATE | naam ...), har line par poori tarikh (title="December 01, 2026").
    -> {(market, date): number} ya None (dhaancha alag / chhe mein se koi market na mile / kisi khaane par do table alag).  Doosre market chhod diye jate hain."""
    out, seen, rows = {}, set(), 0
    for tb in re.findall(r'<table class="chart-table"[^>]*>(.*?)</table>', h or "", re.S):
        m = re.search(r">\s*DATE\s*</td>(.*?)</tr>", tb, re.S)
        if not m:
            return None
        cols = [C_NAMES.get(re.sub(r"\s+", " ", c).strip().lower()) for c in re.findall(r"<th[^>]*>([^<]*)</th>", m.group(1))]
        if not cols:
            return None
        n = 0
        for title, cells in re.findall(r'<td class="day" title="([A-Za-z]+ \d{1,2}, \d{4})"\s*>\s*\d{1,2}\s*</td>((?:\s*<td class="number">[^<]*</td>)+)', tb):
            try:
                d = datetime.datetime.strptime(title, "%B %d, %Y").date()
            except ValueError:
                return None
            vals = re.findall(r'<td class="number">\s*([^<]*?)\s*</td>', cells)
            if len(vals) != len(cols):
                return None
            n += 1
            for mk, v in zip(cols, vals):
                if mk and re.fullmatch(r"\d{1,2}", v):
                    if out.get((mk, d), int(v)) != int(v):
                        return None
                    out[(mk, d)] = int(v)
        seen.update(c for c in cols if c)
        rows = max(rows, n)
    return out if (seen == set(MARKETS) and rows >= need_rows) else None


def parse_b(h, need_rows=1):
    """Chart 2 page: heading '... Chart of December 2026 ...', khaane Dt DS GL DL SG FB GD  ->  {(market, date): number} ya None."""
    t = re.search(r'id="chartTitle"[^>]*>([^<]*)', h or "")
    m = re.search(r"Chart of ([A-Za-z]+) (\d{4})", t.group(1)) if t else None
    tb = re.search(r'<table class="chart-table">(.*?)</table>', h or "", re.S)
    if not m or not tb or m.group(1) not in MONTHS:
        return None
    year, month = int(m.group(2)), MONTHS.index(m.group(1)) + 1
    heads = [c.upper() for c in re.findall(r"<th[^>]*>\s*([A-Za-z]+)\s*</th>", tb.group(1))]
    if not heads or heads[0] != "DT":
        return None
    cols = [None] + [B_NAMES.get(c) for c in heads[1:]]
    if None in cols[1:] or len(set(cols[1:])) != len(cols) - 1 or set(cols[1:]) != set(MARKETS):
        return None
    out, rows = {}, 0
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", tb.group(1), re.S):
        cells = re.findall(r"<td[^>]*>\s*([^<]*?)\s*</td>", row)
        if not cells:
            continue                                   # heading row
        if len(cells) != len(cols) or not cells[0].isdigit():
            return None
        try:
            d = datetime.date(year, month, int(cells[0]))
        except ValueError:
            return None
        rows += 1
        for mk, v in zip(cols, cells):
            if mk and re.fullmatch(r"\d{1,2}", v):
                out[(mk, d)] = int(v)
    return out if rows >= need_rows else None


def read_charts(now, full=True, targets=()):
    """-> (chart 1 values or None, chart 2 values or None).  None = page nahi khula / dhaancha badla / insaan-jaanch wala page.
    full=False (har minute wali nigrani): chart 1 ka sirf wo page jisme nigrani wala market ho + chart 2."""
    today = now.date()
    need = max(0, today.day - 1)                       # aaj ki line abhi na bani ho (raat 12 ke turant baad) to bhi page theek maana jaye
    mains = {"Desawar", "Faridabad", "Ghaziabad", "Gali"}
    pages = []
    if full or not targets or any(t != "Shree Ganesh" for t in targets):
        pages.append(parse_a(fetch(A_DB, tag="chart 1 (D)"), mains | {"Delhi"}, need))
    if full or "Shree Ganesh" in targets:
        pages.append(parse_a(fetch(A_SG, tag="chart 1 (S)"), mains | {"Shree Ganesh"}, need))
    A = None
    if any(p is not None for p in pages):
        A, bad = {}, set()
        for p in pages:
            for k, v in (p or {}).items():
                if k in A and A[k] != v:
                    bad.add(k)                         # chart 1 ke do page ek hi khaane par alag: us khaane par chart 1 ki koi rai nahi
                A.setdefault(k, v)
        for k in bad:
            A.pop(k, None)
    if A is None:                                      # chart 1 nahi khula: usi parivaar ki doosri site (chart 3) uski jagah
        C = parse_c(fetch(C_URL, tag="chart 3"), need)
        if C is not None:
            A = C
            log("  chart 1 ki jagah chart 3 padha")
            act("warn", "chart 1 nahi khula, uski jagah chart 3 padha", key="c3", now=now)
    B = parse_b(fetch(B_URL, tag="chart 2"), need)
    if full and today.day <= 3:                        # mahine ke pehle 3 din: pichhla mahina bhi
        p = today.replace(day=1) - D1
        pa = parse_a(fetch(A_MONTH.format(mn=MONTHS[p.month - 1], y=p.year, m=p.month), tag="chart 1 (pichhla mahina)"), mains, 28)
        pb = parse_b(fetch(B_URL, {"month": f"{p.month:02d}", "year": str(p.year)}, tag="chart 2 (pichhla mahina)"), 28)
        if pa and A is not None:
            for k, v in pa.items():
                A.setdefault(k, v)
        if pb and B is not None:
            for k, v in pb.items():
                if k[1].month == p.month:
                    B.setdefault(k, v)
    return A, B


# ---------------------------------------------------------------- GitHub
class Repo:
    """GitHub, Actions ke apne token se.  head() -> sha ; read(path, sha) -> bytes / None ; commit({path: bytes}, message, parent) -> nayi sha / None."""

    def api(self, method, path, body=None, raw=False):
        hdr = {"Authorization": "Bearer " + (ENV("GITHUB_TOKEN") or ""), "X-GitHub-Api-Version": "2022-11-28",
               "Accept": "application/vnd.github.raw" if raw else "application/vnd.github+json", "User-Agent": "kairos-results"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            hdr["Content-Type"] = "application/json"
        req = urllib.request.Request(f"https://api.github.com/repos/{REPO_NAME}{path}", data=data, headers=hdr, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                b = r.read()
                return r.status, (b if raw else json.loads(b.decode("utf-8") or "{}"))
        except urllib.error.HTTPError as e:
            return e.code, (b"" if raw else {})

    def head(self):
        st, j = self.api("GET", f"/git/ref/heads/{BRANCH}")
        if st != 200:
            raise RuntimeError(f"GitHub ref -> HTTP {st}")
        return j["object"]["sha"]

    def read(self, path, ref):
        st, b = self.api("GET", f"/contents/{urllib.parse.quote(path)}?ref={ref}", raw=True)
        if st == 404:
            return None
        if st != 200:
            raise RuntimeError(f"GitHub read {path} -> HTTP {st}")
        return b

    def commit(self, files, message, parent):
        st, com = self.api("GET", f"/git/commits/{parent}")
        if st != 200:
            raise RuntimeError(f"GitHub commit read -> HTTP {st}")
        tree = []
        for path, data in files.items():
            st, bl = self.api("POST", "/git/blobs", {"content": base64.b64encode(data).decode(), "encoding": "base64"})
            if st != 201:
                raise RuntimeError(f"GitHub blob -> HTTP {st}")
            tree.append({"path": path, "mode": "100644", "type": "blob", "sha": bl["sha"]})
        st, tr = self.api("POST", "/git/trees", {"base_tree": com["tree"]["sha"], "tree": tree})
        if st != 201:
            raise RuntimeError(f"GitHub tree -> HTTP {st}")
        st, nc = self.api("POST", "/git/commits", {"message": message, "tree": tr["sha"], "parents": [parent]})
        if st != 201:
            raise RuntimeError(f"GitHub commit -> HTTP {st}")
        st, _ = self.api("PATCH", f"/git/refs/heads/{BRANCH}", {"sha": nc["sha"], "force": False})
        if st == 200:
            return nc["sha"]
        if st in (409, 422):
            return None                                # branch aage badh gayi (page ne ya kisi aur ne likha): dobara padho
        raise RuntimeError(f"GitHub ref update -> HTTP {st}")

    def page_wrote_recently(self, now, within=16):
        """Kya result ki file pichhle kuch minute mein kisi aur ne (page se, haath se) likhi?  Tab agli hi run chart se mila leti hai."""
        st, j = self.api("GET", f"/commits?path={urllib.parse.quote(RESULTS_PATH)}&sha={BRANCH}&per_page=1")
        if st != 200 or not isinstance(j, list) or not j:
            return False
        c = j[0].get("commit") or {}
        try:
            when = datetime.datetime.fromisoformat(str((c.get("committer") or {}).get("date")).replace("Z", "+00:00"))
        except ValueError:
            return False
        return not str(c.get("message") or "").startswith("Kairos auto") and mins(0) <= now - when <= mins(within)

    def other_run_active(self):
        """Kya isi timer ki koi PURANI run abhi chal rahi hai?  (ek waqt mein ek hi run nigrani kare)"""
        try:
            rid = int(ENV("GITHUB_RUN_ID") or 0)
        except ValueError:
            rid = 0
        if not rid:
            return False
        st, j = self.api("GET", "/actions/runs?status=in_progress&per_page=40")
        if st != 200:
            log(f"  (chalti run ki list nahi mili: HTTP {st})")
            return False
        return any(str(r.get("path") or "").endswith(WORKFLOW_FILE) and int(r.get("id") or 0) < rid for r in j.get("workflow_runs") or [])


class LocalRepo:
    """DRY_RUN=1: file LOCAL_DIR se; commit sirf dikhaya jata hai (DRY_WRITE=1 ho to LOCAL_DIR mein likha bhi jata hai)."""

    def __init__(self):
        self.dir = ENV("LOCAL_DIR") or "."
        self.n = 0

    def head(self):
        return "local-%d" % self.n

    def read(self, path, ref):
        p = os.path.join(self.dir, path)
        return open(p, "rb").read() if os.path.exists(p) else None

    def commit(self, files, message, parent):
        log(f"  [DRY] commit: {message}")
        if ENV("DRY_WRITE") == "1":
            for path, data in files.items():
                open(os.path.join(self.dir, path), "wb").write(data)
            self.n += 1
        return "local-%d" % self.n

    def other_run_active(self):
        return False

    def page_wrote_recently(self, now, within=16):
        return False


# ---------------------------------------------------------------- faisla (koi network nahi: test isi ko parakhte hain)
def new_state():
    return {"v": 1, "updated": None, "seen": {}, "events": [], "issues": [], "src": {}}


def latest_due(mk, now):
    """Us market ki sabse nayi tarikh jiska result ab tak aa sakta tha (khula din, 'open' ka waqt nikal chuka)."""
    for back in range(0, 4):
        d = now.date() - back * D1
        if not closed(mk, d) and now >= at(d, TIMES[mk]["open"]):
            return d
    return None


def reliable(tool, S, today):
    """Chart ke purane number (2+ din purane) tool se milte hain?  Bahut saare alag hon to chart ka dhaancha / khaane khiske honge: us par bharosa nahi."""
    if S is None:
        return False
    same = diff = 0
    for (mk, d), v in S.items():
        if d > today - 2 * D1:
            continue
        t = to_int((tool.get(mk) or {}).get(d.isoformat()))
        if t is None:
            continue
        if t == v:
            same += 1
        else:
            diff += 1
    return not (same + diff >= 8 and diff > 0.15 * (same + diff))


def decide(tool, state, A, B, now, mem):
    """-> dict(writes=[(market, date, old, new, kind)], state=nayi state, state_changed, okA, okB).  kind: fill / single / fix / change / change1."""
    today = now.date()
    st = json.loads(json.dumps(state or new_state()))
    for k, v in new_state().items():
        st.setdefault(k, v)
    seen = st["seen"]
    okA, okB = reliable(tool, A, today), reliable(tool, B, today)
    a_src, b_src = (A if okA else None), (B if okB else None)
    keys = set()
    for src in (a_src, b_src):
        if src:
            keys.update(k for k in src if k[0] in TIMES)
    ym = today.strftime("%Y-%m")
    for mk in MARKETS:
        for iso in (tool.get(mk) or {}):
            if str(iso)[:7] == ym:
                try:
                    keys.add((mk, datetime.date.fromisoformat(iso)))
                except ValueError:
                    pass
    writes, issues, single_now = [], [], {}
    for mk, d in sorted(keys, key=lambda k: (k[1], MARKETS.index(k[0]))):
        if closed(mk, d):
            continue
        iso = d.isoformat()
        t = to_int((tool.get(mk) or {}).get(iso))
        a = a_src.get((mk, d)) if a_src is not None else None
        b = b_src.get((mk, d)) if b_src is not None else None
        if now < at(d, TIMES[mk]["open"]):
            if t is not None:
                issues.append({"mk": mk, "d": iso, "kind": "early", "tool": t, "a": a, "b": b})     # us draw ke waqt se pehle hi tool mein number (galat tarikh?)
            continue
        if a is not None and b is not None:
            if a != b:
                issues.append({"mk": mk, "d": iso, "kind": "conflict", "tool": t, "a": a, "b": b})
            elif t is None:
                writes.append((mk, d, None, a, "fill"))
            elif t != a:
                s = seen.get(mk) or {}
                writes.append((mk, d, t, a, "change" if (s.get("d") == iso and s.get("v") == t) else "fix"))
        elif a is not None or b is not None:
            s_val, which = (a, "a") if a is not None else (b, "b")
            first = mem.setdefault("first", {}).setdefault((mk, iso, which, s_val), now)
            cur = seen.get(mk) or {}
            if t is None:
                if now - first >= mins(SINGLE_WAIT) or now >= at(d, TIMES[mk]["watch"]) + mins(SINGLE_LATE):
                    writes.append((mk, d, None, s_val, "single"))
                    single_now[(mk, iso)] = (s_val, which)
            elif t != s_val:
                if cur.get("d") == iso and cur.get("src") == 1 and cur.get("v") == t and cur.get("from") == which:
                    writes.append((mk, d, t, s_val, "change1"))      # tool ka number isi ek chart se aaya tha aur usi chart ne number badal diya
                    single_now[(mk, iso)] = (s_val, which)
                else:
                    issues.append({"mk": mk, "d": iso, "kind": "farq", "tool": t, "a": a, "b": b})
    fixes = [w for w in writes if w[4] in ("fix", "change", "change1")]
    if len(fixes) > MAX_FIX:
        writes = [w for w in writes if w[4] not in ("fix", "change", "change1")]
        single_now = {k: v for k, v in single_now.items() if any(w[0] == k[0] and w[1].isoformat() == k[1] for w in writes)}
        issues.append({"mk": "*", "d": today.isoformat(), "kind": "bulk", "tool": len(fixes), "a": None, "b": None})
    # har market ke taaza result ki haalat (nigrani isi se tay hoti hai)
    for mk in MARKETS:
        d = latest_due(mk, now)
        if d is None:
            continue
        iso = d.isoformat()
        a = a_src.get((mk, d)) if a_src is not None else None
        b = b_src.get((mk, d)) if b_src is not None else None
        cur = seen.get(mk)
        if a is not None and a == b:
            if not cur or cur.get("d") != iso or cur.get("v") != a:
                seen[mk] = {"d": iso, "v": a, "t": iso_t(now), "src": 2}
            elif cur.get("src") != 2:
                cur["src"] = 2
                cur.pop("from", None)
        elif (mk, iso) in single_now:
            seen[mk] = {"d": iso, "v": single_now[(mk, iso)][0], "t": iso_t(now), "src": 1, "from": single_now[(mk, iso)][1]}
    for mk, d, old, new, kind in writes:
        st["events"].append({"t": iso_t(now), "mk": mk, "d": d.isoformat(), "kind": kind, "old": old, "new": new})
    st["events"] = st["events"][-KEEP_EVENTS:]
    old_since = {(i.get("mk"), i.get("d"), i.get("kind"), i.get("tool"), i.get("a"), i.get("b")): i.get("since") for i in (state or {}).get("issues") or []}
    for i in issues:
        i["since"] = old_since.get((i["mk"], i["d"], i["kind"], i["tool"], i["a"], i["b"])) or iso_t(now)
    st["issues"] = issues

    def core(x):
        return {k: v for k, v in (x or {}).items() if k not in ("updated", "src")}
    changed = core(st) != core(state if state else new_state())
    # kaun sa chart is waqt padha ja raha hai: badlaav hone par likho (zyada se zyada SRC_EVERY minute mein ek baar, ya jab waise bhi kuch likha ja raha ho)
    old_src = dict((state or {}).get("src") or {})
    src_old = {k: bool(old_src.get(k, True)) for k in ("a", "b")}
    src_now = {"a": bool(okA), "b": bool(okB)}
    st["src"] = old_src if old_src else dict(src_now)
    if src_now != src_old:
        due = (not old_src.get("t")) or (now - parse_t(old_src["t"]) >= mins(SRC_EVERY))
        if changed or writes or due:
            st["src"] = dict(src_now, t=iso_t(now))
            changed = True
    if changed or writes:
        st["updated"] = iso_t(now)
    return {"writes": writes, "state": st, "state_changed": changed, "okA": okA, "okB": okB, "issues": issues}


def watch_targets(now, state):
    """Abhi kin market par nigrani honi chahiye?  -> [dict(mk, d, start, until, phase, every, pre)]
    'watch' se PRE minute pehle se: har PRE_EVERY second (pre=True) ; 'watch' se: har minute ; result pakka hone ke baad SETTLE minute har minute."""
    seen = (state or {}).get("seen") or {}
    out = []
    for mk in MARKETS:
        for d in (now.date(), now.date() - D1):         # kal ki tarikh: Ghaziabad / Gali ki nigrani raat 12 ke baad tak chalti hai
            if closed(mk, d):
                continue
            start, late = at(d, TIMES[mk]["watch"]), at(d, TIMES[mk]["late"])
            if not (start - mins(PRE) <= now <= late):
                continue
            pre = now < start
            s = seen.get(mk)
            if s and s.get("d") == d.isoformat():
                if s.get("src") == 2:
                    until = parse_t(s["t"]) + mins(SETTLE)
                    if now >= until:
                        continue                       # result pakka, 15 minute bhi nikal gaye
                    out.append({"mk": mk, "d": d, "start": start, "until": until, "phase": "settle", "every": 60, "pre": False})
                else:
                    out.append({"mk": mk, "d": d, "start": start, "until": late, "phase": "single", "every": PRE_EVERY if pre else 180, "pre": pre})
            else:
                out.append({"mk": mk, "d": d, "start": start, "until": late, "phase": "wait", "every": PRE_EVERY if pre else 60, "pre": pre})
    return out


def quick_reason(now, state, fresh):
    """Nigrani ke bahar wali run: chart kholne ki koi wajah hai?  -> wajah (text) ya None."""
    if fresh:
        return "pehli run"
    seen = (state or {}).get("seen") or {}
    for mk in MARKETS:
        d = latest_due(mk, now)
        if d is None:
            continue
        s = seen.get(mk)
        if not s or s.get("d") != d.isoformat() or s.get("src") != 2:
            late = at(d, TIMES[mk]["late"])
            if late < now <= late + mins(360) and now.minute % 15 < 5:
                return f"{mk} {day_txt(d)} abhi tak pakka nahi"
        if s and s.get("t"):
            age = (now - parse_t(s["t"])).total_seconds() / 60
            if RECHECK[0] <= age < RECHECK[1]:
                return f"{mk} ke result ka dobara milan"
    if now.minute < 10:
        return "ghante wala milan"
    return None


def dump_results(tool):
    return json.dumps(tool, indent=2, ensure_ascii=False).encode("utf-8")       # hu-ba-hu wahi dhaancha jo page likhta hai


def apply_writes(tool, writes):
    new = json.loads(json.dumps(tool))
    for mk, d, old, v, kind in writes:
        new.setdefault(mk, {})[d.isoformat()] = v
    # jaanch: sirf wahi khaane badle jo badalne the; kuch gaya nahi
    want = {(mk, d.isoformat()): v for mk, d, old, v, kind in writes}
    for mk in set(tool) | set(new):
        o, n = tool.get(mk) or {}, new.get(mk) or {}
        for iso in set(o) | set(n):
            if o.get(iso) != n.get(iso) and want.get((mk, iso)) != n.get(iso):
                raise RuntimeError(f"anchaha badlaav {mk} {iso}")
            if iso in o and iso not in n:
                raise RuntimeError(f"khaana gayab {mk} {iso}")
    return new


KIND_TXT = {"fill": "bhara (dono chart)", "single": "bhara (abhi ek hi chart par)", "fix": "SUDHAAR (dono chart)", "change": "chart par number badla",
            "change1": "chart par number badla (abhi ek hi chart par)"}


def message(plan):
    w = plan["writes"]
    if not w:
        s = plan["state"].get("src") or {}
        if s.get("t") == plan["state"].get("updated") and not (s.get("a") and s.get("b")):
            return "Kairos auto: " + ("dono chart nahi khul rahe" if not (s.get("a") or s.get("b")) else ("chart 1 nahi khul raha" if not s.get("a") else "chart 2 nahi khul raha"))
        return "Kairos auto: result check"
    parts = []
    for mk, d, old, v, kind in w[:4]:
        parts.append(f"{mk} {day_txt(d)} " + (f"{p2(old)} -> {p2(v)}" if old is not None else f"= {p2(v)}") + f" [{KIND_TXT[kind]}]")
    return "Kairos auto: " + "; ".join(parts) + (f" (+{len(w) - 4} aur)" if len(w) > 4 else "")


def sync_once(repo, now, A, B, mem, cache, mode):
    """Branch ke sir se tool + state padho, faisla karo, ek commit mein likho.  Branch aage badh jaye to dobara."""
    plan = None
    for attempt in range(5):
        head = repo.head()
        if cache.get("head") != head:
            raw = repo.read(RESULTS_PATH, head)
            if raw is None:
                raise RuntimeError("spi_results.json nahi mili")
            sraw = repo.read(CHECK_PATH, head)
            cache.update(head=head, tool=json.loads(raw.decode("utf-8-sig")), state=(json.loads(sraw.decode("utf-8")) if sraw else None), fresh=(sraw is None))
        tool, state = cache["tool"], cache["state"]
        plan = decide(tool, state, A, B, now, mem)
        plan["fresh"] = cache.get("fresh")
        if not plan["writes"] and not plan["state_changed"] and not cache.get("fresh"):
            return plan
        if mode == "check":
            return plan
        files = {}
        new_tool = tool
        if plan["writes"]:
            new_tool = apply_writes(tool, plan["writes"])
            files[RESULTS_PATH] = dump_results(new_tool)
        if not plan["state"].get("updated"):
            plan["state"]["updated"] = iso_t(now)
        files[CHECK_PATH] = json.dumps(plan["state"], indent=1, ensure_ascii=False).encode("utf-8")
        for mk, d, old, v, kind in plan["writes"]:
            act("fix" if kind == "fix" else "fill", f"{day_txt(d)}: " + (f"{p2(old)} -> {p2(v)}" if old is not None else f"{p2(v)} bhara") + f" [{KIND_TXT[kind]}]", mk, key=("w", mk, d.isoformat(), old, v, kind), now=now)
        ab = act_bytes(repo, head, now) if (DIARY and ACT["new"]) else None
        if ab is not None:
            files[ACT_PATH] = ab
        sha = repo.commit(files, message(plan), head)
        if sha:
            if ab is not None:
                ACT["new"] = []
                ACT["flag"] = False
            cache.update(head=sha, tool=new_tool, state=plan["state"], fresh=False)
            for mk, d, old, v, kind in plan["writes"]:
                log(f"  >> {mk} {day_txt(d)}: " + (f"{p2(old)} -> {p2(v)}" if old is not None else p2(v)) + f"  [{KIND_TXT[kind]}]")
            return plan
        log("  branch aage badh gayi; dobara padh raha hoon")
        cache["head"] = None
        sleep(2)
    log("  5 koshish mein save nahi hua (agli run karegi)")
    return plan


def table(now, tool, A, B):
    """Har market ka taaza aur us se pehle wala result: tool / chart 1 / chart 2."""
    for mk in MARKETS:
        d = latest_due(mk, now)
        if d is None:
            continue
        cells = []
        for dd in (d - D1, d):
            if closed(mk, dd):
                continue
            t = to_int((tool.get(mk) or {}).get(dd.isoformat()))
            cells.append(f"{day_txt(dd)}: tool {p2(t)} / chart 1 {p2((A or {}).get((mk, dd)))} / chart 2 {p2((B or {}).get((mk, dd)))}")
        log(f"     {mk:<13} " + "   |   ".join(cells))


def show(now, cache, A, B, plan, active):
    tool = cache.get("tool") or {}
    for tgt in active or []:
        mk, d = tgt["mk"], tgt["d"]
        a = (A or {}).get((mk, d)); b = (B or {}).get((mk, d)); t = to_int((tool.get(mk) or {}).get(d.isoformat()))
        log(f"{now:%H:%M} {mk} {day_txt(d)} | chart 1: {p2(a) if A is not None else 'nahi khula'} | chart 2: {p2(b) if B is not None else 'nahi khula'} | tool: {p2(t)} | {tgt['phase']}{' (5 min)' if tgt.get('pre') else ''}")
        sig = (a, b, t, A is None, B is None, tgt["phase"])
        if ACT["sig"].get((mk, d)) != sig:
            ACT["sig"][(mk, d)] = sig
            ph = {"wait": "intezaar", "single": "abhi ek hi chart par", "settle": "pakka, 15 minute aur nazar"}.get(tgt["phase"], tgt["phase"])
            act("poll", f"{day_txt(d)} | chart 1: {p2(a) if A is not None else 'nahi khula'} | chart 2: {p2(b) if B is not None else 'nahi khula'} | tool: {p2(t)} | {ph}", mk, now=now)
            if (a is not None) != (b is not None) and not ACT["sig1"].get((mk, d)):
                ACT["sig1"][(mk, d)] = True        # number pehli baar kisi ek chart par dikha: diary abhi save ho (Bot Room par turant dikhe)
                ACT["push"] = True
    if not active:
        log(f"{now:%H:%M} milan | chart 1: {'theek' if plan['okA'] else ('nahi khula' if A is None else 'bharosa nahi')} | chart 2: {'theek' if plan['okB'] else ('nahi khula' if B is None else 'bharosa nahi')} | likha: {len(plan['writes'])} | sawaal: {len(plan['issues'])}")
        act("check" if (plan["okA"] and plan["okB"]) else "warn", f"milan | chart 1: {'theek' if plan['okA'] else ('nahi khula' if A is None else 'bharosa nahi')} | chart 2: {'theek' if plan['okB'] else ('nahi khula' if B is None else 'bharosa nahi')} | likha: {len(plan['writes'])} | sawaal: {len(plan['issues'])}", now=now)
    for i in plan["issues"]:
        log(f"  ?? {i['mk']} {i['d']} [{i['kind']}] tool {p2(i['tool']) if i['kind'] != 'bulk' else i['tool']} | chart 1 {p2(i['a'])} | chart 2 {p2(i['b'])}")
        act("warn", f"sawaal {i['d']} [{i['kind']}] tool {p2(i['tool']) if i['kind'] != 'bulk' else i['tool']} | chart 1 {p2(i['a'])} | chart 2 {p2(i['b'])}", i["mk"], key=("q", i["mk"], i["d"], i["kind"], str(i["tool"]), i["a"], i["b"]), now=now)


def run(mode="normal", repo=None):
    repo = repo or (LocalRepo() if DRY else Repo())
    t0 = now_ist()
    log(f"Kairos results | {t0:%Y-%m-%d %H:%M} IST | mode={mode}")
    if mode != "check" and repo.other_run_active():
        log("  ek purani run abhi nigrani kar rahi hai -> ye run band")
        return
    mem, cache, polls, told, errors = {}, {}, 0, False, 0
    ACT.update(new=[], keys=set(), sig={}, sig1={}, push=False, run=(ENV("GITHUB_RUN_ID") or None), watched=False, flag=False)
    sraw = repo.read(CHECK_PATH, repo.head())
    state0 = json.loads(sraw.decode("utf-8")) if sraw else None
    fresh = sraw is None
    while True:
        now = now_ist()
        if (now - t0) > mins(MAX_RUN):
            log("  run ka waqt poora")
            act("end", "run ka waqt poora (agli run aage dekhegi)", now=now)
            break
        state = cache.get("state") if "state" in cache else state0
        tg = [] if mode == "check" else watch_targets(now, state)
        if not tg:
            if polls > 0:
                break
            why = "check" if mode == "check" else quick_reason(now, state, fresh)
            if not why and repo.page_wrote_recently(now):
                why = "result ki file abhi haath se likhi gayi"
            if not why:
                log("  abhi kuch dekhna nahi")
                break
            log(f"  milan: {why}")
            act("check", f"milan shuru: {why}", now=now)
        elif not told:
            log("  nigrani: " + ", ".join(f"{x['mk']} {day_txt(x['d'])} (har minute {x['start']:%H:%M} se)" for x in tg))
            told = True
            ACT["watched"] = True
            for x in tg:
                act("watch", f"nigrani shuru: {day_txt(x['d'])} ka result, har minute {x['start']:%H:%M} se", x["mk"], key=("ws", x["mk"], x["d"].isoformat()), now=now)
        full = (not tg) or polls == 0 or polls % 10 == 0
        try:
            A, B = read_charts(now, full=full, targets=tuple(x["mk"] for x in tg))
            plan = sync_once(repo, now, A, B, mem, cache, mode)
            errors = 0
        except Exception as e:  # noqa: BLE001  (ek baar ki dikkat se nigrani na ruke)
            errors += 1
            log(f"  dikkat ({type(e).__name__}: {str(e)[:120]}); {errors} baar")
            act("err", f"dikkat ({type(e).__name__}); {errors} baar; 20 second baad dobara", now=now)
            if errors >= 5 or not tg:
                break
            cache.pop("head", None)
            sleep(20)
            continue
        polls += 1
        show(now, cache, A, B, plan, tg)
        if ACT.get("push"):
            ACT["push"] = False
            if mode != "check":
                act_flush(repo, now)
        if polls == 1 or mode == "check":
            table(now, cache.get("tool") or {}, A, B)
        if mode == "check":
            for mk, d, old, v, kind in plan["writes"]:
                log(f"  [check] ye likhta: {mk} {day_txt(d)} " + (f"{p2(old)} -> {p2(v)}" if old is not None else p2(v)) + f" [{KIND_TXT[kind]}]")
            break
        if not tg:
            continue                                   # ek milan ho gaya; upar dobara dekho ki ab koi nigrani banti hai ya nahi
        if polls % 5 == 0 and repo.other_run_active():
            log("  ek purani run bhi chal rahi hai -> ye run band")
            break
        later = now_ist()
        still = watch_targets(later, cache.get("state"))
        if not still:
            continue                                   # nigrani poori: upar tay hoga
        wake = now + datetime.timedelta(seconds=min(x["every"] for x in still))
        starts = [x["start"] for x in still if x["pre"]]
        if starts:
            wake = min(wake, min(starts))              # 'watch' ka waqt aate hi har minute shuru
        sleep(max(5.0, (wake - later).total_seconds()))
    if mode != "check":
        if ACT["watched"]:
            act("end", f"nigrani khatam: {polls} baar chart dekhe, {(now_ist() - t0).total_seconds() / 60:.0f} minute")
        act_flush(repo, now_ist())
    log(f"khatam | {polls} baar chart dekhe | {(now_ist() - t0).total_seconds() / 60:.0f} minute")


if __name__ == "__main__":
    try:
        run(sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in ("normal", "check") else "normal")
    except Exception:  # noqa: BLE001  (run kabhi 'fail' na dikhe, warna GitHub har baar email bhejta hai; galti log mein hai)
        log("GALTI:\n" + traceback.format_exc())
