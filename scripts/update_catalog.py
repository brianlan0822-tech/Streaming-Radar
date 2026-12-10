"""建立台灣平台的片單（myVideo、friDay影音、Hami Video），比對到 TMDB，讓 App 的「在哪裡看」也能顯示這些平台。

來源與方式：
  - myVideo：網站公開的網站地圖（sitemap.xml → 28 份子地圖，每筆附片名），每天讀一次即為完整片單。
  - friDay影音：各分類首頁，以及分類頁上「更多」連到的分頁清單；每天輪流讀其中一部分，片單逐日累積。
  - Hami Video：首頁與各館「最新」等清單頁；同樣每天輪流讀一部分，逐日累積。
每頁間隔 1.5 秒，每個平台每天最多讀 MAX_PAGES 頁。超過 60 天沒再出現的作品視為已下架。

輸出：
  data/catalog/<平台>.json   各平台片單
  data/local_index.json      以 TMDB 編號查「在哪些台灣平台可以看」
  data/local_titles.json     以片名搜尋用（包含沒比對到 TMDB 的作品）

用法：python scripts/update_catalog.py
測試：SAMPLE_DIR=資料夾 python scripts/update_catalog.py   （網址會換成資料夾裡對應的檔案，見 sample_name）
"""
import datetime, difflib, json, os, re, sys, time, urllib.request
from urllib.parse import quote, urljoin, urlparse

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import update_charts as uc  # 共用：讀網頁、片名整理、TMDB 比對

DATA = uc.DATA
CAT_DIR = os.path.join(DATA, "catalog")
SAMPLE_DIR = os.environ.get("SAMPLE_DIR")
MAX_PAGES = 35          # 每個平台每天最多讀幾頁
DELAY = 1.5             # 每頁間隔秒數
GONE_DAYS = 60          # 多久沒出現視為下架（myVideo 以當天網站地圖為準）
MATCH_LIMIT = 700       # 每次最多新比對幾部（其餘留到明天，避免一次打太多 TMDB 請求）
NAMES = {"myvideo": "myVideo", "friday": "friDay影音", "hami": "Hami Video"}
TODAY = datetime.datetime.now(uc.TZ).date()


def sample_name(url):
    """測試模式：網址對應到 SAMPLE_DIR 裡的檔名。"""
    u = urlparse(url)
    slug = re.sub(r"[^\w.-]+", "_", (u.netloc + u.path + ("_" + u.query if u.query else "")))[:120]
    return slug


def get(url):
    if SAMPLE_DIR:
        path = os.path.join(SAMPLE_DIR, sample_name(url))
        if not os.path.exists(path):
            raise FileNotFoundError(url)
        with open(path, encoding="utf-8") as f:
            return f.read()
    # 網址裡有中文（例如 Hami 的「影劇館⁺/最新.do」）時要先編碼
    req = urllib.request.Request(quote(url, safe=":/?&=%#+,;@"), headers={"User-Agent": uc.UA, "Accept-Language": "zh-TW,zh;q=0.9"})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read().decode("utf-8", "replace")
    time.sleep(DELAY)
    return body


def load(pid):
    try:
        with open(os.path.join(CAT_DIR, pid + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"items": {}, "lists": []}


def save(pid, cat):
    os.makedirs(CAT_DIR, exist_ok=True)
    cat["updated"] = datetime.datetime.now(uc.TZ).strftime("%Y-%m-%d %H:%M")
    with open(os.path.join(CAT_DIR, pid + ".json"), "w", encoding="utf-8") as f:
        json.dump(cat, f, ensure_ascii=False, separators=(",", ":"))


EP_RE = re.compile(r"\s*(第\s*[\d一二三四五六七八九十百零]+\s*[集話话回]|EP?\.?\s*\d+|\(\d+\)|（\d+）|[-－]\s*\d+)\s*$", re.I)


def series_title(t):
    """「私家偵探雙拍檔 第六季 第10集」→「私家偵探雙拍檔 第六季」"""
    t = re.sub(r"\s+", " ", t or "").strip()
    s = EP_RE.sub("", t).strip()
    return (s or t), s != t


def touch(cat, key, title, url, kind):
    it = cat["items"].get(key)
    today = TODAY.isoformat()
    if it:
        it.update(l=today, t=title)
        if kind and not it.get("k"):
            it["k"] = kind
    else:
        cat["items"][key] = {"t": title, "u": url, "k": kind, "f": today, "l": today}


# ---------- myVideo：網站地圖 ----------

def myvideo():
    cat = load("myvideo")
    idx = get("https://www.myvideo.net.tw/sitemap.xml")
    subs = re.findall(r"<loc>\s*(https?://[^<\s]+\.xml)\s*</loc>", idx)
    if not subs:
        raise RuntimeError("網站地圖裡找不到子地圖")
    seen, n_urls = set(), 0
    for sm in subs[:60]:
        try:
            xml = get(sm)
        except Exception as e:
            print(f"  略過 {sm}：{e}")
            continue
        for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
            loc = re.search(r"<loc>\s*([^<\s]+)\s*</loc>", block)
            vt = re.search(r"<video:title>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</video:title>", block, re.S)
            if not loc or "/details/" not in loc.group(1) or not vt:
                continue
            n_urls += 1
            title, was_ep = series_title(vt.group(1))
            if not title or uc.BADGES.match(title):
                continue
            key = uc.norm(title)
            kind = "tv" if was_ep or re.search(r"/details/[13]/", loc.group(1)) else None
            if key not in seen:
                touch(cat, key, title, loc.group(1), kind)
                seen.add(key)
            elif kind == "tv" and not cat["items"][key].get("k"):
                cat["items"][key]["k"] = "tv"
    if len(seen) >= 50:  # 讀到完整網站地圖時，不在地圖上的視為下架
        for k in [k for k in cat["items"] if k not in seen]:
            del cat["items"][k]
    print(f"✓ myVideo：子地圖 {len(subs)} 份、{n_urls} 個網址 → {len(seen)} 部作品（片單共 {len(cat['items'])} 部）")
    return cat


# ---------- 清單頁通用：收集頁面上的作品連結與片名 ----------

def harvest(cat, html, base, item_re, kind_of):
    soup = BeautifulSoup(html, "html.parser")
    n = 0
    for a in soup.find_all("a", href=True):
        url = urljoin(base, a["href"])
        m = item_re.search(url)
        if not m:
            continue
        title = uc.link_title(a)
        if not title or uc.BADGES.match(title):
            title = uc.container_title(a, base, item_re)
        if not title or len(uc.norm(title)) < 2:
            continue
        touch(cat, m.group(0), title, url.split("#")[0], kind_of(url))
        n += 1
    return soup, n


def rotate(lists, k):
    """每天從清單頁裡輪流挑 k 頁，幾天內就能讀遍。"""
    if len(lists) <= k:
        return list(lists)
    start = (TODAY.toordinal() * k) % len(lists)
    return (lists + lists)[start:start + k]


def crawl(pid, seeds, item_re, kind_of, list_re, base):
    cat = load(pid)
    lists = list(dict.fromkeys(cat.get("lists", [])))
    pages, found, errors = 0, 0, 0
    for url in seeds:
        if pages >= MAX_PAGES:
            break
        try:
            html = get(url)
        except Exception as e:
            errors += 1
            print(f"  略過 {url}：{e}")
            continue
        pages += 1
        soup, n = harvest(cat, html, url, item_re, kind_of)
        found += n
        for a in soup.find_all("a", href=True):
            u = urljoin(url, a["href"]).split("#")[0]
            if list_re.search(u) and u not in lists and u not in seeds:
                lists.append(u)
    for url in rotate(lists, MAX_PAGES - pages):
        try:
            html = get(url)
        except Exception as e:
            errors += 1
            continue
        pages += 1
        soup, n = harvest(cat, html, url, item_re, kind_of)
        found += n
        for a in soup.find_all("a", href=True):  # 分頁連結（下一頁）也記下來，之後輪到時再讀
            u = urljoin(url, a["href"]).split("#")[0]
            if list_re.search(u) and u not in lists:
                lists.append(u)
    cut = (TODAY - datetime.timedelta(days=GONE_DAYS)).isoformat()
    for k in [k for k, v in cat["items"].items() if v.get("l", "") < cut]:
        del cat["items"][k]
    cat["lists"] = lists[:2000]
    if pages == 0:
        raise RuntimeError("所有頁面都讀取失敗")
    print(f"✓ {NAMES[pid]}：讀 {pages} 頁（失敗 {errors}）、看到 {found} 個作品連結（片單共 {len(cat['items'])} 部，已知清單頁 {len(lists)} 個）")
    return cat


def friday():
    base = "https://video.friday.tw/"
    cats = ["drama", "movie", "anime", "show", "kid"]
    item_re = re.compile(r"video\.friday\.tw/(movie|drama|anime|show|kid|variety)/detail/\d+")
    list_re = re.compile(r"video\.friday\.tw/(movie|drama|anime|show|kid|variety)/(cabinet|taglist|filter)/[^?]*(\?.*page=\d+.*)?$")
    seeds = [base + c for c in cats] + [base + "ranking"]
    return crawl("friday", seeds, item_re, lambda u: "movie" if "/movie/" in u else "tv", list_re, base)


def hami():
    base = "https://hamivideo.hinet.net/"
    item_re = re.compile(r"hamivideo\.hinet\.net/(hamivideo/)?product/\d+\.do")
    # 清單頁：站內 .do 頁面，排除作品頁、搜尋、登入、播放、會員與 API（robots.txt 禁止的路徑）
    list_re = re.compile(r"^https://hamivideo\.hinet\.net/(?!.*(product/|search|login|logout|member|play|api/|order|pay|cart))[^?#]+\.do(\?[^#]*)?$", re.I)
    seeds = [base, base + "影劇館⁺/最新.do", base + "單次付費/最新.do", base + "真心推薦.do", base + "filter.do"]
    return crawl("hami", seeds, item_re, lambda u: None, list_re, base)


# ---------- 比對 TMDB、產生查詢檔 ----------

def close_enough(q, hit):
    """片單的片名和 TMDB 結果要夠像才採用，避免把作品對錯（片單比榜單雜，不能只取搜尋第一名）。"""
    a = uc.norm(re.sub(r"(第[一二三四五六七八九十\d]+季|S\d+|Season\s*\d+)", "", q, flags=re.I))
    for t in (hit.get("title"), hit.get("name"), hit.get("original_title"), hit.get("original_name")):
        b = uc.norm(t or "")
        if not a or not b:
            continue
        if a == b or (min(len(a), len(b)) >= 2 and (a in b or b in a)):
            return True
        if difflib.SequenceMatcher(None, a, b).ratio() >= 0.75:
            return True
    return False


def strict_match(title, kind):
    for q in uc.title_variants(title):
        path = f"/search/{kind}" if kind in ("movie", "tv") else "/search/multi"
        res = uc.tmdb_get(path, {"query": q, "include_adult": "false"}).get("results", [])
        for hit in res[:5]:
            mt = hit.get("media_type") or kind
            if mt not in ("movie", "tv"):
                continue
            if close_enough(q, hit):
                return {"id": hit["id"], "media_type": mt, "title": hit.get("title") or hit.get("name") or "",
                        "poster_path": hit.get("poster_path")}
        time.sleep(0.05)
    return None


def build_index(cats):
    try:
        with open(uc.CACHE_PATH, encoding="utf-8") as f:
            cache = json.load(f)
    except Exception:
        cache = {}
    new = 0
    stop = not uc.TMDB_TOKEN
    if stop:
        print("（沒有設定 TMDB_TOKEN，只產生片名搜尋檔，不比對 TMDB）")
    by_tmdb, titles = {}, []
    for pid, cat in cats.items():
        for key, it in sorted(cat["items"].items(), key=lambda kv: kv[1].get("f", "")):
            kind = it.get("k") or "mixed"
            ck = f"strict:{kind}:{it['t']}"
            if ck not in cache and not stop and new < MATCH_LIMIT:
                try:
                    cache[ck] = {"m": strict_match(it["t"], kind), "d": TODAY.isoformat()}
                    new += 1
                except Exception as e:
                    print(f"  TMDB 比對失敗「{it['t']}」：{e}")
                    if "429" in str(e):
                        stop = True
            m = (cache.get(ck) or {}).get("m")
            tk = f"{m['media_type']}:{m['id']}" if m else ""
            if tk:
                lst = by_tmdb.setdefault(tk, [])
                if not any(x[0] == pid for x in lst):
                    lst.append([pid, it["u"]])
            titles.append([pid, it["t"], it["u"], tk])
    with open(uc.CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=0)
    meta = {"updated": datetime.datetime.now(uc.TZ).strftime("%Y-%m-%d %H:%M"), "names": NAMES}
    with open(os.path.join(DATA, "local_index.json"), "w", encoding="utf-8") as f:
        json.dump({**meta, "index": by_tmdb}, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(DATA, "local_titles.json"), "w", encoding="utf-8") as f:
        json.dump({**meta, "titles": titles}, f, ensure_ascii=False, separators=(",", ":"))
    waiting = sum(1 for pid, c in cats.items() for it in c["items"].values() if f"strict:{it.get('k') or 'mixed'}:{it['t']}" not in cache)
    print(f"TMDB 比對：{len(by_tmdb)} 部作品對應到台灣平台；本次新比對 {new} 部，尚待比對 {waiting} 部（明天繼續）")


def main():
    cats, failed = {}, 0
    for pid, fn in (("myvideo", myvideo), ("friday", friday), ("hami", hami)):
        try:
            cats[pid] = fn()
            save(pid, cats[pid])
        except Exception as e:
            failed += 1
            print(f"✗ {NAMES[pid]}：{e}")
            cats[pid] = load(pid)  # 沿用上次的片單
    build_index(cats)
    if failed == 3:
        sys.exit(1)


if __name__ == "__main__":
    main()
