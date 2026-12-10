"""從 data/history/ 的每日榜單，計算「台灣綜合熱門榜」與每部作品的名次走勢，存成 data/combined.json。

計分（參考 FlixPatrol）：
  - 每個平台、每一天，一部作品取它在該平台各榜中「最好的名次」，第 1 名 10 分、第 2 名 9 分 … 第 10 名 1 分。
  - 四個平台（Netflix 台灣、myVideo、friDay影音、Hami Video）權重相同，分數相加；一天最高 40 分。
  - 「今日榜」用今天的分數；「本週榜」把最近 7 天的分數加總。
  - 同分時，上榜平台多的在前，再比最好的名次。
同一部作品在不同平台的片名可能不同，以 TMDB 編號辨認；沒有比對到 TMDB 的，以整理過的片名辨認。

可單獨執行：python scripts/build_combined.py
"""
import datetime, glob, json, os, re

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DATA = os.path.join(ROOT, "data")

# 參與計分的平台與榜單（只取各平台的整體榜與分類榜，不取「經典電影」這類主題推薦榜與月榜）
BOARDS = {
    "netflix-tw": {"電影", "影集"},
    "myvideo": {"電影榜", "戲劇榜", "動漫榜", "兒童榜", "節目榜"},
    "friday": {"最多人觀看", "電影熱播排行", "大勢韓劇排行", "跟播日劇排行", "暢看新番排行"},
    "hami": {"本週人氣榜", "戲劇人氣榜", "動漫人氣榜", "單次付費電影排行榜"},
}
SHORT = {"netflix-tw": "Netflix", "myvideo": "myVideo", "friday": "friDay", "hami": "Hami"}
KEEP_DAYS = 30      # 走勢保留天數
TOP_N = 30          # 每個榜輸出的名次數


def norm_title(t):
    t = re.sub(r"[（(【\[][^）)】\]]*[）)】\]]", "", t or "")
    t = re.sub(r"(第[一二三四五六七八九十\d]+季|S\d+|Season\s*\d+)$", "", t.strip(), flags=re.I)
    return re.sub(r"[\s:：·・\-－!！?？,，.。'\"]+", "", t).lower()


def item_key(it, board):
    m = it.get("tmdb")
    if m and m.get("id"):
        return f"{m['media_type']}:{m['id']}", m.get("media_type")
    kind = it.get("kind") or board.get("kind")
    return "t:" + norm_title(it["title"]), (kind if kind in ("movie", "tv") else None)


def load_days():
    days = {}
    for path in sorted(glob.glob(os.path.join(DATA, "history", "*.json"))):
        d = os.path.basename(path)[:-5]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                days[d] = json.load(f)
        except Exception:
            continue
    return days


def score_day(snapshot):
    """回傳 {key: {"points", "plats": {pid: (rank, board)}, "title", "tmdb", "kind"}}"""
    out = {}
    for p in snapshot.get("platforms", []):
        pid = p.get("id")
        if pid not in BOARDS or p.get("status") != "ok":  # 沒更新成功的平台當天不計分，避免重複計算舊資料
            continue
        best = {}
        for b in p.get("boards", []):
            if b.get("name") not in BOARDS[pid]:
                continue
            for it in b.get("items", []):
                r = it.get("rank", 99)
                if r > 10:
                    continue
                key, kind = item_key(it, b)
                if key not in best or r < best[key][0]:
                    best[key] = (r, b["name"], it, kind)
        for key, (r, bname, it, kind) in best.items():
            e = out.setdefault(key, {"points": 0, "plats": {}, "title": it["title"], "tmdb": it.get("tmdb"), "kind": kind})
            e["points"] += 11 - r
            e["plats"][pid] = (r, bname)
            if not e["tmdb"] and it.get("tmdb"):
                e["tmdb"] = it["tmdb"]
            # 片名優先用中文（Netflix 的英文片名改用 TMDB 中文名）
            if e["tmdb"] and e["tmdb"].get("title") and re.search(r"[一-鿿]", e["tmdb"]["title"]) \
                    and not re.search(r"[一-鿿]", e["title"]):
                e["title"] = e["tmdb"]["title"]
            if not e["kind"] and kind:
                e["kind"] = kind
    return out


def rank_of(scores):
    order = sorted(scores.items(), key=lambda kv: (-kv[1]["points"], -len(kv[1]["plats"]),
                                                   min(r for r, _ in kv[1]["plats"].values()), kv[1]["title"]))
    return {k: i + 1 for i, (k, _) in enumerate(order)}, order


def window(day_scores, dates):
    tot = {}
    for d in dates:
        for k, e in day_scores.get(d, {}).items():
            t = tot.setdefault(k, {"points": 0, "plats": {}, "title": e["title"], "tmdb": e["tmdb"], "kind": e["kind"], "days": 0})
            t["points"] += e["points"]
            t["days"] += 1
            for pid, (r, bn) in e["plats"].items():
                if pid not in t["plats"] or r < t["plats"][pid][0]:
                    t["plats"][pid] = (r, bn)
            if e["tmdb"] and not t["tmdb"]:
                t["tmdb"] = e["tmdb"]
            t["title"] = e["title"]  # 用最新一天的片名
    return tot


def export(order, ranks_prev, first_seen, start_date, first_day):
    out = []
    for i, (k, e) in enumerate(order[:TOP_N]):
        out.append({
            "key": k, "rank": i + 1, "points": e["points"], "title": e["title"], "kind": e["kind"],
            "tmdb": e["tmdb"], "prev": ranks_prev.get(k),
            # 資料的第一天無從判斷是否「新」上榜，不標示
            "new": first_seen.get(k, "") >= start_date and first_seen.get(k, "") > first_day,
            "days": e.get("days"),
            "platforms": [{"id": pid, "name": SHORT[pid], "rank": r, "board": bn}
                          for pid, (r, bn) in sorted(e["plats"].items(), key=lambda x: x[1][0])],
        })
    return out


def build(today=None):
    days = load_days()
    if not days:
        print("沒有歷史資料，略過綜合榜")
        return None
    dates = sorted(days)[-max(KEEP_DAYS, 14):]
    today = today or dates[-1]
    dates = [d for d in dates if d <= today]
    day_scores = {d: score_day(days[d]) for d in dates}

    # 每部作品第一次上榜的日期（在保留期間內）
    first_seen = {}
    for d in dates:
        for k in day_scores[d]:
            first_seen.setdefault(k, d)

    # 每天的綜合名次 → 走勢
    daily_rank = {d: rank_of(day_scores[d])[0] for d in dates}

    # 今日榜：跟前一個有資料的日子比
    t_rank, t_order = rank_of(day_scores[today])
    prev_day = dates[-2] if len(dates) >= 2 else None
    today_list = export(t_order, daily_rank.get(prev_day, {}), first_seen, today, dates[0])
    for x in today_list:
        x["days"] = sum(1 for d in dates if x["key"] in day_scores[d])

    # 本週榜：最近 7 天 vs 再前 7 天
    d_today = datetime.date.fromisoformat(today)
    wk = [d for d in dates if d > (d_today - datetime.timedelta(days=7)).isoformat()]
    pwk = [d for d in dates if (d_today - datetime.timedelta(days=14)).isoformat() < d <= (d_today - datetime.timedelta(days=7)).isoformat()]
    w_rank, w_order = rank_of(window(day_scores, wk))
    pw_rank = rank_of(window(day_scores, pwk))[0] if pwk else {}
    week_list = export(w_order, pw_rank, first_seen, wk[0] if wk else today, dates[0])

    # 每部作品的走勢（只存有上榜的日子，前端補空白）
    titles = {}
    for d in dates:
        for k, e in day_scores[d].items():
            t = titles.setdefault(k, {"title": e["title"], "kind": e["kind"], "rank": {}, "points": {}, "plats": {}})
            t["title"] = e["title"]
            t["rank"][d] = daily_rank[d][k]
            t["points"][d] = e["points"]
            for pid, (r, _) in e["plats"].items():
                t["plats"].setdefault(pid, {})[d] = r

    data = {
        "updated": datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"),
        "today": today, "dates": dates, "week": [wk[0], wk[-1]] if wk else None,
        "platforms": SHORT,
        "lists": {"today": today_list, "week": week_list},
        "titles": titles,
    }
    with open(os.path.join(DATA, "combined.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print(f"綜合榜：{today}，今日 {len(today_list)} 部、本週 {len(week_list)} 部（{len(dates)} 天資料）")
    return data


if __name__ == "__main__":
    build()
