#!/usr/bin/env python3
"""原神・スタレ公式お知らせをカテゴリ別Discordチャンネルへ振り分けて投稿する。"""
import json, os, re, sys, urllib.request

GAMES = {
    "genshin": {"gids": 2, "name": "原神", "color": 0xB29DD8,
                "role": "1582673231465283645", "prefix": "GENSHIN"},
    "starrail": {"gids": 6, "name": "崩壊：スターレイル", "color": 0x5F63B9,
                 "role": "1582673567945068615", "prefix": "STARRAIL"},
}
# カテゴリ -> (Secret名の接尾辞, ロールメンションするか)
CATEGORIES = {
    "news": ("NEWS_WEBHOOK", False),
    "gacha": ("GACHA_WEBHOOK", True),
    "version": ("VERSION_WEBHOOK", True),
    "maintenance": ("MAINTENANCE_WEBHOOK", True),
}
SEEN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seen.json")
UA = {"User-Agent": "Mozilla/5.0", "x-rpc-language": "ja-jp"}

def classify(subject):
    if "メンテナンス" in subject:
        return "maintenance"
    if re.search(r"祈願|跳躍|ガチャ|集録", subject):
        return "gacha"
    if re.search(r"バージョンアップ|生放送|予告番組|正式リリース|アップデートについて|アップデートと調整|イベント速報|バージョン「|アップデート＆調整", subject):
        return "version"
    return "news"

def fetch_posts(gids):
    posts = {}
    for t in (1, 2, 3):
        url = (f"https://bbs-api-os.hoyolab.com/community/post/wapi/getNewsList"
               f"?gids={gids}&page_size=20&type={t}")
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        for item in data.get("data", {}).get("list", []):
            p = item["post"]
            posts[p["post_id"]] = p
    return posts

def post_webhook(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "hoyo-notice"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status

def main():
    seen = set()
    if os.path.exists(SEEN_PATH):
        seen = set(json.load(open(SEEN_PATH, encoding="utf-8")))
    changed = False
    for game, cfg in GAMES.items():
        try:
            posts = fetch_posts(cfg["gids"])
        except Exception as e:
            print(f"{game}: fetch failed {e}", file=sys.stderr); continue
        for pid in sorted(posts, key=int):
            key = f"{game}:{pid}"
            if key in seen:
                continue
            p = posts[pid]
            cat = classify(p["subject"])
            suffix, mention = CATEGORIES[cat]
            url = os.environ.get(f"{cfg['prefix']}_{suffix}", "")
            if not url:
                print(f"{game} {cat}: webhook未設定のためスキップ {p['subject'][:40]}")
                continue
            desc = re.sub(r"\s+", " ", p.get("content", "")).strip()[:300]
            embed = {"title": p["subject"][:256], "color": cfg["color"],
                     "url": f"https://www.hoyolab.com/article/{pid}",
                     "description": desc,
                     "footer": {"text": f"{cfg['name']} 公式お知らせ"}}
            img = p.get("cover") or (p.get("images") or [None])[0]
            if img:
                embed["image"] = {"url": img}
            payload = {"embeds": [embed],
                       "allowed_mentions": {"roles": [cfg["role"]]} if mention else {"parse": []}}
            if mention:
                payload["content"] = f"<@&{cfg['role']}>"
            try:
                post_webhook(url, payload)
            except Exception as e:
                print(f"{game} {cat}: post failed {e}", file=sys.stderr); continue
            seen.add(key); changed = True
            print(f"{game} -> {cat}: {p['subject'][:50]}")
    if changed:
        json.dump(sorted(seen), open(SEEN_PATH, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=0)
    print("done")

if __name__ == "__main__":
    main()
