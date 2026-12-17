#!/usr/bin/env python3
"""原神・スタレ公式お知らせをカテゴリ別Discordチャンネルへ振り分けて投稿する。"""
import html as html_lib, json, os, re, subprocess, sys, time, urllib.request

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
REMOTE_SEEN = "https://raw.githubusercontent.com/Ujfx4/hoyo-notice/main/seen.json"
UA = {"User-Agent": "Mozilla/5.0", "x-rpc-language": "ja-jp"}

def classify(subject):
    if "メンテナンス" in subject:
        return "maintenance"
    if re.search(r"祈願|跳躍|ガチャ|集録", subject):
        return "gacha"
    if re.search(r"バージョンアップ|生放送|予告番組|正式リリース|アップデートについて|アップデートと調整|イベント速報|バージョン「|アップデート＆調整", subject):
        return "version"
    return "news"


def fetch_full(post_id):
    url = f"https://bbs-api-os.hoyolab.com/community/post/wapi/getPostFull?post_id={post_id}"
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)["data"]["post"]["post"].get("content", "")

def summarize(content, post_id=None):
    """本文から要点だけ抜き出す：概要1文＋見出し（期間・報酬など）とその内容。"""
    html = ""
    if post_id:
        try:
            html = fetch_full(post_id)
        except Exception:
            html = ""
    if html and "<" in html:
        blocks = []
        for m in re.finditer(r"<(h[1-6]|p)[^>]*>(.*?)</\1>", html, re.S):
            tag, inner = m.group(1), m.group(2)
            text = re.sub(r"<[^>]+>", "", inner)
            text = html_lib.unescape(re.sub(r"\s+", " ", text)).strip()
            if text:
                blocks.append((tag, text))
        lines, head_done = [], False
        i = 0
        while i < len(blocks) and len(lines) < 5:
            tag, text = blocks[i]
            if re.match(r"^(旅人の皆さまへ|開拓者の皆さまへ|親愛なる)", text):
                i += 1; continue
            if tag.startswith("h"):
                nxt = blocks[i+1][1] if i+1 < len(blocks) and blocks[i+1][0] == "p" else ""
                if re.search(r"期間|報酬|日時|時間|内容|対象|方法|補償|祈願|跳躍", text) and nxt:
                    lines.append(f"**{text.rstrip('：:')}**：{nxt[:120]}")
                    i += 2; continue
                i += 1; continue
            if not head_done:
                lines.insert(0, text[:140]); head_done = True
            i += 1
        if lines:
            return "\n".join(lines)[:500]
    text = re.sub(r"\s+", " ", content or "").strip()
    text = re.sub(r"^(旅人の皆さまへ|開拓者の皆さまへ)\s*", "", text)
    return text[:200]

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

def remote_seen():
    """main の最新 seen.json を取る。

    concurrency で直列化されても後続の実行はトリガー時点の古い
    コミットを checkout するため、手元の seen.json だけ見ると
    先行実行が投稿済みのお知らせをもう一度投稿してしまう
    （交換コード版で実際に起きた）。投稿前に必ず合わせる。
    """
    try:
        subprocess.run(["git", "fetch", "--quiet", "origin", "main"],
                       check=True, timeout=30, capture_output=True,
                       cwd=os.path.dirname(SEEN_PATH))
        out = subprocess.run(["git", "show", "origin/main:seen.json"],
                             check=True, timeout=30, capture_output=True,
                             text=True, cwd=os.path.dirname(SEEN_PATH))
        return set(json.loads(out.stdout))
    except Exception:
        pass
    try:
        req = urllib.request.Request(f"{REMOTE_SEEN}?t={int(time.time())}",
                                     headers={"User-Agent": "hoyo-notice"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return set(json.load(r))
    except Exception as e:
        print(f"remote seen check failed: {e}", file=sys.stderr)
        return set()

def post_webhook(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "hoyo-notice"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status

def main():
    seen = set()
    if os.path.exists(SEEN_PATH):
        seen = set(json.load(open(SEEN_PATH, encoding="utf-8")))
    seen |= remote_seen()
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
            desc = summarize(p.get("content", ""), pid)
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
            if key in remote_seen():  # 投稿直前にも最新状態と合わせる
                seen.add(key); changed = True
                print(f"{game}: 投稿済みのためスキップ {p['subject'][:40]}")
                continue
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
