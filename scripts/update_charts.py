"""收集各串流平台公開的排行榜，存成 data/charts.json，並把每天的結果另存到 data/history/。

來源：
  - myVideo      https://www.myvideo.net.tw/rank/      本日電影／戲劇／動漫／兒童／節目榜
  - friDay影音   https://video.friday.tw/ranking       8 個熱播排行
  - Hami Video   https://hamivideo.hinet.net/          首頁上的人氣榜
  - Netflix      官方每週 Top 10（各國 TSV 檔），取台灣、美國、日本、韓國

原則：每個網頁一天只讀一次、只讀 robots.txt 沒有禁止的頁面、在 App 裡標明來源並附連結。
某個平台失敗時，保留上一次成功的資料並標記為「未更新」，不影響其他平台。

用法：python scripts/update_charts.py
測試：SAMPLE_DIR=資料夾 python scripts/update_charts.py   （改讀本機 html／tsv 檔）
"""
import csv, datetime, io, json, os, re, sys, time, urllib.request
from urllib.parse import urljoin, urlparse, parse_qs

from bs4 import BeautifulSoup, NavigableString

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.path.join(ROOT, "data")
TZ = datetime.timezone(datetime.timedelta(hours=8))  # 台灣時間
UA = "Mozilla/5.0 (compatible; StreamingRadarBot/1.0; personal chart reader; once a day)"
SAMPLE_DIR = os.environ.get("SAMPLE_DIR")

# ---------- 讀取網頁 ----------

LAST = {}  # 最近一次讀取的資訊，失敗時印出來方便診斷


def fetch(url, sample_name, binary=False):
    if SAMPLE_DIR:
        with open(os.path.join(SAMPLE_DIR, sample_name), "rb") as f:
            raw = f.read()
        LAST.update(url=url, final=url, status="sample", size=len(raw))
    else:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-TW,zh;q=0.9"})
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            LAST.update(url=url, final=r.geturl(), status=r.status, size=len(raw))
    return raw if binary else raw.decode("utf-8", "replace")


BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 StreamingRadarBot/1.0")


def fetch_rendered(url):
    """靜態 HTML 找不到榜單時，改用無頭瀏覽器載入（需要 playwright）。回傳 (html, 說明)。"""
    if SAMPLE_DIR:
        return None, "測試模式不使用瀏覽器"
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None, "沒有安裝 playwright"
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_page(user_agent=BROWSER_UA, locale="zh-TW", timezone_id="Asia/Taipei",
                            viewport={"width": 1366, "height": 900})
            resp = pg.goto(url, wait_until="domcontentloaded", timeout=60000)
            # 慢慢往下捲，觸發延遲載入的區塊
            for _ in range(12):
                pg.mouse.wheel(0, 1200)
                pg.wait_for_timeout(600)
            try:
                pg.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            html = pg.content()
            info = f"瀏覽器：狀態 {resp.status if resp else '?'}，最終網址 {pg.url}，{len(html)} 字元"
            b.close()
            return html, info
    except Exception as e:
        return None, f"瀏覽器載入失敗：{e}"


def diagnose(html, item_re, headings):
    soup = BeautifulSoup(html or "", "html.parser")
    title = soup.title.get_text(strip=True)[:60] if soup.title else "（無標題）"
    links = sum(1 for a in soup.find_all("a", href=True) if item_re.search(a["href"]) or item_re.search("https://x/" + a["href"].lstrip("/")))
    text = norm(soup.get_text())
    found = [h for h in headings if norm(h) in text]
    msg = f"頁面標題「{title}」，{len(html or '')} 字元，作品連結 {links} 個，找到的榜名：{'、'.join(found) or '無'}"
    # 附上榜名所在位置和後面第一個作品卡片的原始碼片段，方便調整解析方式
    is_item = lambda x: x and (item_re.search(x) or item_re.search("https://x/" + x.lstrip("/")))
    node = None
    for h in headings:
        node = soup.find(string=lambda t: t and norm(h) in norm(t))
        if node:
            msg += f"\n    榜名文字：「{re.sub(chr(10), ' ', str(node).strip())[:60]}」"
            p = node.parent
            for _ in range(2):
                if p is not None and p.parent is not None and len(str(p.parent)) < 600:
                    p = p.parent
            msg += "\n    榜名所在元素：" + re.sub(r"\s+", " ", str(p))[:400]
            break
    a = node.find_next("a", href=is_item) if node else soup.find("a", href=is_item)
    if a is not None:
        card = a
        for _ in range(3):  # 往上找到「只包含這一個作品」的最大卡片
            up = card.parent
            if up is None or len(up.find_all("a", href=is_item)) > 1:
                break
            card = up
        msg += "\n    第一個作品卡片：" + re.sub(r"\s+", " ", str(card))[:900]
    return msg


# ---------- 通用解析：依標題分段，收集標題後面的作品連結 ----------

def norm(s):
    return re.sub(r"\s+", "", s or "")


def match_heading(text, headings):
    """文字是榜名，或榜名加上少量其他字（例如「戲劇人氣榜 TOP10」「本週人氣榜更多」）時，回傳該榜名。"""
    t = norm(text)
    if not t or len(t) > 40:
        return None
    for h in sorted(headings, key=len, reverse=True):
        n = norm(h)
        if t == n or (n in t and len(t) <= len(n) + 12):
            return h
    return None


def clean_title(s):
    s = re.sub(r"\s+", " ", s or "").strip()
    return "" if (not s or s.startswith("http") or s.startswith("/") or re.fullmatch(r"[\d\s.#]+", s)) else s


JUNK = {"tag", "badge", "poster", "img", "image", "logo", "icon", "cover", "thumbnail", "圖片", "海報"}


def good(v):
    v = clean_title(v)
    return v if v and v.lower() not in JUNK and not v.startswith("_0") else ""


def link_title(a):
    for cand in (a.get("title"), a.get("aria-label")):
        if good(cand):
            return good(cand)
    for img in a.find_all("img"):
        if good(img.get("alt")) and not BADGES.match(good(img.get("alt"))):
            return good(img.get("alt"))
    # 連結文字：去掉名次數字和徽章字樣
    txt = clean_title(a.get_text(" ", strip=True))
    txt = re.sub(r"^\d{1,2}\s+", "", txt)
    return txt


BADGES = re.compile(r"^(獨家|全台獨家|4K|HD|更新|更新至.*|新上架|上架|首播|獨家首播|免費|用券|單次付費|付費|跟播中|跟播|即將下架|.*即將下架|VIP|會員|NEW|TOP|熱播|搶先看|完結|全\d+集|第?\d+集.*|\d{4}|\d+(\.\d+)?分?|[\d/]+)$", re.I)


def container_title(a, base, item_re):
    """連結本身沒有片名時（例如只有海報圖），到同一張卡片裡找片名。"""
    key = lambda h: urljoin(base, h)
    me = key(a["href"])
    p, best = a, None
    for _ in range(4):
        p = p.parent
        if p is None:
            break
        others = {key(x["href"]) for x in p.find_all("a", href=True) if item_re.search(key(x["href"]))}
        if len(others - {me}) > 0:
            break  # 再往上就會包含別的作品了
        for el in p.find_all(True):
            for attr in ("data-title", "data-name", "title", "alt", "aria-label"):
                v = good(el.get(attr))
                if v and not BADGES.match(v):
                    return v
        for t in p.stripped_strings:
            t = clean_title(t)
            if t and len(t) >= 2 and not BADGES.match(t):
                best = t
                break
        if best:
            return best
    return ""


def parse_boards(html, base, headings, item_re, limit, key_of=None):
    """在 HTML 中依序尋找標題文字（headings），每個標題之後、下一個標題之前的作品連結就是該榜的名次。"""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    wanted = {norm(h): h for h in headings}
    is_item = lambda h: h and item_re.search(urljoin(base, h))
    boards = {h: [] for h in headings}
    seen = {h: {} for h in headings}
    current = None
    for node in soup.descendants:
        if isinstance(node, NavigableString):
            h = match_heading(str(node), headings)
            if h:
                # 導覽列也可能出現同樣的字；只有在這個榜還沒收集到內容時才切換
                if len(boards[h]) < limit:
                    current = h
            continue
        # 遇到其他區塊的標題（本身不含作品連結）就結束目前這個榜，避免混入別區的作品
        if node.name in ("h1", "h2") and not match_heading(node.get_text(), headings) and norm(node.get_text()) \
                and not node.find("a", href=is_item):
            current = None
            continue
        if current is None or node.name != "a" or not node.get("href"):
            continue
        href = urljoin(base, node["href"])
        if not item_re.search(href):
            continue
        key = key_of(href) if key_of else href
        title = link_title(node)
        if not title or BADGES.match(title):
            title = container_title(node, base, item_re)
        lst, idx = boards[current], seen[current]
        if key in idx:  # 同一作品的第二個連結（例如圖片連結＋標題連結）：補上標題
            item = lst[idx[key]]
            if not item["title"] and title:
                item["title"] = title
            continue
        if len(lst) >= limit:
            continue
        idx[key] = len(lst)
        lst.append({"rank": len(lst) + 1, "title": title, "url": href})
    out = []
    for h in headings:
        items = [i for i in boards[h] if i["title"]]
        for n, i in enumerate(items, 1):
            i["rank"] = n
        if items:
            out.append({"name": h, "items": items})
    return out


def with_fallback(url, sample, heads, item_re, limit, key_of):
    parse = lambda h: parse_boards(h, url, heads, item_re, limit, key_of=key_of)
    count = lambda bs: sum(len(b["items"]) for b in bs)
    html = fetch(url, sample)
    boards = parse(html)
    if count(boards) >= 5:
        return boards
    notes = [f"一般讀取：狀態 {LAST.get('status')}，最終網址 {LAST.get('final')}；" + diagnose(html, item_re, heads)]
    html2, info = fetch_rendered(url)
    notes.append(info)
    if html2:
        boards = parse(html2)
        if count(boards) >= 5:
            print(f"  （{url} 改用瀏覽器載入才找到榜單）")
            return boards
        notes.append("瀏覽器頁面：" + diagnose(html2, item_re, heads))
    raise RuntimeError("頁面上找不到榜單內容。\n    " + "\n    ".join(notes))


# ---------- 各平台 ----------

def myvideo():
    url = "https://www.myvideo.net.tw/rank/"
    heads = ["本日電影榜", "本日戲劇榜", "本日動漫榜", "本日兒童榜", "本日節目榜"]
    kinds = {"本日電影榜": "movie"}
    boards = with_fallback(url, "myvideo.html", heads, re.compile(r"myvideo\.net\.tw/details/\d+/\d+"), 10,
                           key_of=lambda u: re.search(r"/details/\d+/(\d+)", u).group(1))
    for b in boards:
        b["kind"] = kinds.get(b["name"], "tv")
        b["name"] = b["name"].replace("本日", "")
    return {"id": "myvideo", "name": "myVideo", "period": "本日", "source": url, "boards": boards}


def friday():
    url = "https://video.friday.tw/ranking"
    heads = ["最多人觀看", "電影熱播排行", "大勢韓劇排行", "跟播日劇排行", "暢看新番排行",
             "影癡愛看經典電影", "動畫長篇一次追", "大螢熱播動作爽片"]
    boards = with_fallback(url, "friday.html", heads,
                           re.compile(r"video\.friday\.tw/(movie|drama|anime|show|kid|variety)/detail/\d+"), 15,
                           key_of=lambda u: re.search(r"/(\w+)/detail/(\d+)", u).group(0))
    for b in boards:
        for i in b["items"]:
            i["kind"] = "movie" if "/movie/" in i["url"] else "tv"
        kinds = {i["kind"] for i in b["items"]}
        b["kind"] = kinds.pop() if len(kinds) == 1 else "mixed"
    return {"id": "friday", "name": "friDay影音", "period": "目前熱播", "source": url, "boards": boards}


def hami():
    url = "https://hamivideo.hinet.net/"
    heads = ["本週人氣榜", "本月最熱門", "戲劇人氣榜", "動漫人氣榜", "單次付費電影排行榜"]
    kinds = {"戲劇人氣榜": "tv", "動漫人氣榜": "tv", "單次付費電影排行榜": "movie"}
    boards = with_fallback(url, "hami.html", heads, re.compile(r"(hamivideo\.hinet\.net/)?(hamivideo/)?product/\d+\.do"), 10,
                           key_of=lambda u: re.search(r"product/(\d+)\.do", u).group(1))
    for b in boards:
        b["kind"] = kinds.get(b["name"], "mixed")
    return {"id": "hami", "name": "Hami Video", "period": "依各榜標示", "source": url, "boards": boards}


NETFLIX_TSV = ["https://www.netflix.com/tudum/top10/data/all-weeks-countries.tsv",
               "https://top10.netflix.com/data/all-weeks-countries.tsv"]


# 要收集的 Netflix 國家：(國碼, 顯示名稱, Netflix 網址代稱)
NETFLIX_COUNTRIES = [("TW", "台灣", "taiwan"), ("US", "美國", "united-states"),
                     ("JP", "日本", "japan"), ("KR", "韓國", "south-korea")]
_NETFLIX_ROWS = None


def netflix_rows():
    """各國資料在同一個 TSV 檔裡，只下載一次。"""
    global _NETFLIX_ROWS
    if _NETFLIX_ROWS is None:
        text, last = None, None
        for u in NETFLIX_TSV:
            try:
                text = fetch(u, "netflix.tsv").lstrip("\ufeff")
                break
            except Exception as e:
                last = e
        if text is None:
            raise RuntimeError(f"下載 Netflix 資料失敗：{last}")
        _NETFLIX_ROWS = list(csv.DictReader(io.StringIO(text), delimiter="\t"))
    return _NETFLIX_ROWS


def netflix(cc, label, slug):
    rows = [r for r in netflix_rows() if (r.get("country_iso2") or "").upper() == cc]
    if not rows:
        raise RuntimeError(f"Netflix 資料裡沒有 {cc}")
    week = max(r["week"] for r in rows)
    latest = [r for r in rows if r["week"] == week]
    start = (datetime.date.fromisoformat(week) - datetime.timedelta(days=6)).isoformat()

    def board(cat, name, kind):
        items = sorted((r for r in latest if r["category"].lower().startswith(cat)), key=lambda r: int(r["weekly_rank"]))
        out = []
        for r in items:
            season = (r.get("season_title") or "").strip()
            out.append({"rank": int(r["weekly_rank"]), "title": r["show_title"],
                        "season": None if season in ("", "N/A") else season,
                        "weeks": int(r.get("cumulative_weeks_in_top_10") or 0)})
        return {"name": name, "kind": kind, "items": out}

    return {"id": f"netflix-{cc.lower()}", "name": f"Netflix {label}", "period": f"{start} ～ {week}（每週二公布）",
            "source": f"https://www.netflix.com/tudum/top10/{slug}",
            "boards": [board("film", "電影", "movie"), board("tv", "影集", "tv")]}


# ---------- 預先比對 TMDB（海報、中文片名），App 打開時就不用再查 ----------

TMDB_TOKEN = os.environ.get("TMDB_TOKEN", "").strip()
CACHE_PATH = os.path.join(DATA, "tmdb_cache.json")


def title_variants(t):
    a = re.sub(r"[（(【\[][^）)】\]]*[）)】\]]", " ", t or "")
    a = re.sub(r"\s+", " ", a).strip()
    b = re.sub(r"\s*(第[一二三四五六七八九十\d]+季|第[一二三四五六七八九十\d]+部|S\d+|Season\s*\d+|劇場版|電影版)\s*$", "", a, flags=re.I)
    b = re.sub(r"[：:]\s*$", "", b).strip()
    c = re.sub(r"\s*[\d２-９]+$", "", b).strip()
    out = []
    for v in (a, b, c):
        if v and v not in out:
            out.append(v)
    return out


def tmdb_get(path, params):
    from urllib.parse import urlencode
    q = dict(params, language="zh-TW")
    headers = {"Accept": "application/json"}
    if TMDB_TOKEN.startswith("eyJ"):
        headers["Authorization"] = "Bearer " + TMDB_TOKEN
    else:
        q["api_key"] = TMDB_TOKEN
    req = urllib.request.Request(f"https://api.themoviedb.org/3{path}?{urlencode(q)}", headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def tmdb_match(title, kind):
    for q in title_variants(title):
        path = f"/search/{kind}" if kind in ("movie", "tv") else "/search/multi"
        res = tmdb_get(path, {"query": q, "include_adult": "false"}).get("results", [])
        hit = next((m for m in res if kind in ("movie", "tv") or m.get("media_type") in ("movie", "tv")), None)
        if hit:
            mt = hit.get("media_type") or kind
            return {"id": hit["id"], "media_type": mt, "title": hit.get("title") or hit.get("name") or "",
                    "poster_path": hit.get("poster_path")}
        time.sleep(0.05)
    return None


def match_all(platforms, today):
    if not TMDB_TOKEN:
        print("（沒有設定 TMDB_TOKEN，略過預先比對；App 會在使用者打開時即時比對）")
        return
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            cache = json.load(f)
    except Exception:
        cache = {}
    new, hits, total = 0, 0, 0
    for p in platforms:
        for b in p.get("boards", []):
            for it in b["items"]:
                kind = it.get("kind") or b.get("kind") or "mixed"
                key = f"{kind}:{it['title']}"
                c = cache.get(key)
                # 找不到的作品，隔 3 天再試一次（TMDB 可能新增了資料）
                stale_miss = c and c.get("m") is None and c.get("d", "") < (today - datetime.timedelta(days=3)).isoformat()
                if c is None or stale_miss:
                    try:
                        cache[key] = {"m": tmdb_match(it["title"], kind), "d": today.isoformat()}
                        new += 1
                    except Exception as e:
                        print(f"  TMDB 比對失敗「{it['title']}」：{e}")
                        continue
                it["tmdb"] = cache[key]["m"]
                total += 1
                hits += it["tmdb"] is not None
    with open(CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=0)
    print(f"TMDB 比對：{hits}/{total} 部找到海報（本次新查詢 {new} 部）")


# ---------- 主程式 ----------

def main():
    now = datetime.datetime.now(TZ)
    path = os.path.join(DATA, "charts.json")
    try:
        with open(path, encoding="utf-8") as f:
            old = {p["id"]: p for p in json.load(f).get("platforms", [])}
    except Exception:
        old = {}
    platforms, failed = [], []
    jobs = [(f"netflix-{cc.lower()}", (lambda a=(cc, label, slug): netflix(*a))) for cc, label, slug in NETFLIX_COUNTRIES]
    jobs += [("myvideo", myvideo), ("friday", friday), ("hami", hami)]
    for pid, fn in jobs:
        try:
            p = fn()
            p.update(status="ok", fetched=now.strftime("%Y-%m-%d %H:%M"))
            print(f"✓ {p['name']}: " + "、".join(f"{b['name']} {len(b['items'])}" for b in p["boards"]))
        except Exception as e:
            failed.append(pid)
            print(f"✗ {pid}: {e}")
            p = old.get(pid)
            if p:
                p["status"] = "stale"
                p["error"] = str(e)[:200]
            else:
                p = {"id": pid, "name": pid, "status": "error", "error": str(e)[:200], "boards": []}
        platforms.append(p)
        if not SAMPLE_DIR and not pid.startswith("netflix"):
            time.sleep(2)
    match_all(platforms, now.date())
    data = {"updated": now.strftime("%Y-%m-%d %H:%M"), "timezone": "Asia/Taipei", "platforms": platforms}
    os.makedirs(os.path.join(DATA, "history"), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    with open(os.path.join(DATA, "history", now.strftime("%Y-%m-%d") + ".json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    print(f"已寫入 {path}")
    try:
        import build_combined
        build_combined.build(now.strftime("%Y-%m-%d"))
    except Exception as e:  # 綜合榜失敗不影響各平台榜單
        print(f"✗ 綜合榜計算失敗：{e}")
    if len(failed) == len(jobs):
        sys.exit(1)  # 全部失敗才讓 Actions 顯示紅燈


if __name__ == "__main__":
    main()
