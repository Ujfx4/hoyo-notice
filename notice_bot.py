#!/usr/bin/env python3
"""原神・スタレ公式お知らせをカテゴリ別Discordチャンネルへ振り分けて投稿する。"""
import html as html_lib, json, os, re, subprocess, sys, time, urllib.request

GAMES = {
    "genshin": {"gids": 2, "name": "原神", "color": 0xB29DD8,
                "role": "1582905809313079388", "prefix": "GENSHIN",
                "roles": {"maintenance": "1582906229632667779"},
                # 原神は全体お知らせ・祈願はメンションなし
                # （キャラ・螺旋系も投稿側でメンションなし）
                "mentions": {"news": False, "gacha": False,
                             "version": True, "maintenance": True}},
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
            mention = cfg.get("mentions", {}).get(cat, mention)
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
            if not img:
                try:
                    m = re.search(r'<img src="([^"]+)"', fetch_full(pid))
                    img = m.group(1) if m else None
                except Exception:
                    img = None
            if img:
                embed["image"] = {"url": img}
            role = cfg.get("roles", {}).get(cat, cfg["role"])
            payload = {"embeds": [embed],
                       "allowed_mentions": {"roles": [role]} if mention else {"parse": []}}
            if mention:
                payload["content"] = f"<@&{role}>"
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
    try:
        if genshin_calendar(seen):
            changed = True
    except Exception as e:
        print(f"genshin_calendar failed {e}", file=sys.stderr)
    try:
        if genshin_leak(seen):
            changed = True
    except Exception as e:
        print(f"genshin_leak failed {e}", file=sys.stderr)
    if changed:
        json.dump(sorted(seen), open(SEEN_PATH, "w", encoding="utf-8"),
                  ensure_ascii=False, indent=0)
    print("done")


# ===== 原神 追加機能（祈願日程・螺旋系・リーク） =====
import time as _time
from datetime import datetime, timezone, timedelta
JST = timezone(timedelta(hours=9))
GENSHIN_ROLE = GAMES["genshin"]["role"]

def _get_json(url):
    if "gi.yatta.moe" in url:  # CDNキャッシュが古い一覧を返すことがある
        url += ("&" if "?" in url else "?") + f"t={int(_time.time())}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)

def _fmt_ts(ts):
    return datetime.fromtimestamp(ts, JST).strftime("%m月%d日 %H:%M")

def _post_env(env_name, embed, mention=False, key=None, keys=None):
    url = os.environ.get(env_name, "")
    if not url:
        print(f"{env_name} 未設定のためスキップ: {embed.get('title','')[:40]}")
        return False
    keys = list(keys) if keys else ([key] if key else [])
    if keys:  # 投稿直前に最新状態と合わせる（重複防止）
        remote = remote_seen()
        already = [k for k in keys if k in remote]
        if len(already) == len(keys):
            print(f"投稿済みのためスキップ: {embed.get('title','')[:40]}")
            return True
        if already:
            # 一部だけ投稿済みなら今回は送らず、次回に残りだけまとめる
            print(f"一部投稿済みのため次回へ回す: {embed.get('title','')[:40]}")
            return False
    payload = {"embeds": [embed],
               "allowed_mentions": {"roles": [GENSHIN_ROLE]} if mention else {"parse": []}}
    if mention:
        payload["content"] = f"<@&{GENSHIN_ROLE}>"
    post_webhook(url, payload)
    return True


def _gacha_banner_image():
    """公式の祈願告知からガチャ画面の画像URLを取る。"""
    try:
        posts = fetch_posts(2)
        cands = [(int(pid), p) for pid, p in posts.items()
                 if classify(p["subject"]) == "gacha"]
        if not cands:
            return None
        pid, _ = max(cands)
        m = re.search(r'<img src="([^"]+)"', fetch_full(str(pid)))
        return m.group(1) if m else None
    except Exception:
        return None

def genshin_calendar(seen):
    """祈願の開始・終了1週間前、螺旋/シアターの開始・終了3日前を通知。"""
    changed = False
    try:
        cal = _get_json("https://api.ennead.cc/mihoyo/genshin/calendar")
    except Exception as e:
        print(f"calendar fetch failed {e}", file=sys.stderr); return changed
    now = _time.time()
    # 日本語名マップ
    names = {}
    for kind in ("avatar", "weapon"):
        try:
            items = _get_json(f"https://gi.yatta.moe/api/v2/jp/{kind}")["data"]["items"]
            for k, v in items.items():
                names[str(v["id"])] = v["name"]
        except Exception:
            pass
    # 日本語データベース未収録の新キャラ・武器用（収録されればそちらが優先）
    fallback = {"Anastasya": "アナスターシャ", "Danica": "ダニカ",
                "Silverdawn": "白銀の夜明け", "Torrents of Spring": "春の水"}
    def nm(x):
        return names.get(str(x["id"])) or fallback.get(x["name"], x["name"])
    # 祈願（同じ期間のものをまとめる）
    banners = [b for b in cal.get("banners", []) if b["end_time"] > now]
    if banners:
        period = (banners[0]["start_time"], banners[0]["end_time"])
        group = [b for b in banners if (b["start_time"], b["end_time"]) == period]
        lines, thumb = [], None
        for b in group:
            chars = b.get("characters") or []
            weaps = b.get("weapons") or []
            if chars:
                star5 = "、".join(nm(c) for c in chars if c["rarity"] == 5)
                star4 = "、".join(nm(c) for c in chars if c["rarity"] == 4)
                lines.append(f"**キャラ祈願**：★5 {star5}" + (f"／★4 {star4}" if star4 else ""))
                thumb = thumb or chars[0].get("icon")
            if weaps:
                star5 = "、".join(nm(w) for w in weaps if w["rarity"] == 5)
                lines.append(f"**武器祈願**：★5 {star5}")
        start, end = period
        banner_img = None
        def add_banner_image(embed):
            nonlocal banner_img
            if banner_img is None:
                banner_img = _gacha_banner_image() or ""
            if banner_img:  # 公式告知のガチャ画面画像を大きく表示
                embed["image"] = {"url": banner_img}
            elif thumb:
                embed["thumbnail"] = {"url": thumb}
        key_start = f"banner:{start}:start"
        if now >= start and key_start not in seen:
            embed = {"title": "祈願開催中", "color": GAMES["genshin"]["color"],
                     "description": "\n".join(lines) + f"\n\n**期間**：{_fmt_ts(start)} ～ {_fmt_ts(end)}（JST）",
                     "footer": {"text": "原神 祈願"}}
            add_banner_image(embed)
            if _post_env("GENSHIN_GACHA_WEBHOOK", embed, mention=False, key=key_start):
                seen.add(key_start); changed = True
        key_end = f"banner:{start}:end7"
        if end - 7*86400 <= now < end and key_end not in seen:
            embed = {"title": "祈願終了まであと1週間", "color": GAMES["genshin"]["color"],
                     "description": "\n".join(lines) + f"\n\n**終了**：{_fmt_ts(end)}（JST）",
                     "footer": {"text": "原神 祈願"}}
            add_banner_image(embed)
            if _post_env("GENSHIN_GACHA_WEBHOOK", embed, mention=False, key=key_end):
                seen.add(key_end); changed = True
    # 螺旋・シアター
    jp_names = {"Abyssal Moon Spire": "深境螺旋", "Imaginarium Theater": "幻想シアター"}
    for c in cal.get("challenges", []):
        name = jp_names.get(c["name"], c["name"])
        start, end = c["start_time"], c["end_time"]
        if not start or end < now:
            continue
        reward = ""
        if c.get("special_reward"):
            reward = f"\n**主な報酬**：原石×{c['special_reward'].get('amount','')}"
        key_start = f"challenge:{c['type_name']}:{start}:start"
        if now >= start and key_start not in seen:
            embed = {"title": f"{name} 更新", "color": GAMES["genshin"]["color"],
                     "description": f"**期間**：{_fmt_ts(start)} ～ {_fmt_ts(end)}（JST）{reward}",
                     "footer": {"text": "原神 深境螺旋・シアター"}}
            if _post_env("GENSHIN_ABYSS_WEBHOOK", embed, mention=False, key=key_start):
                seen.add(key_start); changed = True
        key_end = f"challenge:{c['type_name']}:{start}:end3"
        if end - 3*86400 <= now < end and key_end not in seen:
            embed = {"title": f"{name} 終了まであと3日", "color": GAMES["genshin"]["color"],
                     "description": f"**終了**：{_fmt_ts(end)}（JST）{reward}",
                     "footer": {"text": "原神 深境螺旋・シアター"}}
            if _post_env("GENSHIN_ABYSS_WEBHOOK", embed, mention=False, key=key_end):
                seen.add(key_end); changed = True
    return changed

def genshin_leak(seen):
    """Project Amberに追加された新キャラ・武器・聖遺物をリークとして投稿。
    同じ種類が複数ある場合は1つのメッセージにまとめる。"""
    changed = False
    kinds = [("avatar", "新キャラ"), ("weapon", "新武器"), ("reliquary", "新聖遺物")]
    materials = {}
    for kind, label in kinds:
        try:
            items = _get_json(f"https://gi.yatta.moe/api/v2/jp/{kind}")["data"]["items"]
        except Exception as e:
            print(f"yatta {kind} failed {e}", file=sys.stderr); continue
        seen |= remote_seen()  # 先行実行が投稿済みの分を除いてからまとめる
        first_run = not any(s.startswith(f"leak:{kind}:") for s in seen)
        new_items = [(k, v) for k, v in items.items()
                     if f"leak:{kind}:{k}" not in seen]
        if not new_items:
            continue
        if first_run:  # 初回は投稿せず記録だけ
            for k, _ in new_items:
                seen.add(f"leak:{kind}:{k}")
            changed = True
            continue
        blocks = []
        for k, v in new_items:
            lines = [f"**{v.get('name','')}**"]
            if kind == "avatar":
                lines[0] += f"（★{v.get('rank','')} ／ {v.get('element','')}）"
                try:
                    detail = _get_json(f"https://gi.yatta.moe/api/v2/jp/avatar/{k}")["data"]
                    if not materials:
                        mitems = _get_json("https://gi.yatta.moe/api/v2/jp/material")["data"]["items"]
                        materials = {str(m["id"]): m["name"] for m in mitems.values()}
                    costs = {}
                    for stage in detail.get("upgrade", {}).get("promote", []):
                        for mid, cnt in (stage.get("costItems") or {}).items():
                            costs[mid] = costs.get(mid, 0) + cnt
                    if costs:
                        mat = "、".join(f"{materials.get(mid, mid)}×{cnt}"
                                        for mid, cnt in costs.items())
                        lines.append(f"突破素材（合計）：{mat}")
                except Exception:
                    pass
            elif kind == "weapon" and v.get("rank"):
                lines[0] += f"（★{v['rank']}）"
            elif kind == "reliquary":
                affixes = list((v.get("affixList") or {}).values())
                if affixes:
                    lines.append("／".join(affixes))
            blocks.append("\n".join(lines))
        title = f"【リーク】{label}" + (f"（{len(new_items)}件）" if len(new_items) > 1 else f"：{new_items[0][1].get('name','')}")
        embed = {"title": title,
                 "color": GAMES["genshin"]["color"],
                 "description": "\n\n".join(blocks)[:3800] + "\n\n-# リーク情報のため変更の可能性があります",
                 "footer": {"text": "原神 リーク（Project Amber）"}}
        icon = new_items[0][1].get("icon")
        if icon:
            embed["thumbnail"] = {"url": f"https://gi.yatta.moe/assets/UI/{icon}.png"}
        if _post_env("GENSHIN_CHARA_WEBHOOK", embed, mention=False,
                     keys=[f"leak:{kind}:{k}" for k, _ in new_items]):
            for k, _ in new_items:
                seen.add(f"leak:{kind}:{k}")
            changed = True
    return changed

if __name__ == "__main__":
    main()
