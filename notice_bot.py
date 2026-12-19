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
                 "role": "1582905898710474872", "prefix": "STARRAIL",
                 "roles": {"maintenance": "1582906229632667779"},
                 # スタレも原神と同じくバージョン・メンテナンスのみメンション
                 # （跳躍・記憶・キャラも投稿側でメンションなし）
                 "mentions": {"news": False, "gacha": False,
                              "version": True, "maintenance": True}},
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
        if genshin_nanoka_leak(seen):
            changed = True
    except Exception as e:
        print(f"genshin_nanoka_leak failed {e}", file=sys.stderr)
    try:
        if genshin_leak(seen):
            changed = True
    except Exception as e:
        print(f"genshin_leak failed {e}", file=sys.stderr)
    try:
        if starrail_calendar(seen):
            changed = True
    except Exception as e:
        print(f"starrail_calendar failed {e}", file=sys.stderr)
    try:
        if starrail_nanoka_leak(seen):
            changed = True
    except Exception as e:
        print(f"starrail_nanoka_leak failed {e}", file=sys.stderr)
    try:
        if starrail_leak(seen):
            changed = True
    except Exception as e:
        print(f"starrail_leak failed {e}", file=sys.stderr)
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
    if "yatta.moe" in url:  # CDNキャッシュが古い一覧を返すことがある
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


def _gacha_banner_image(gids=2):
    """公式の祈願/跳躍告知からガチャ画面の画像URLを取る。"""
    try:
        posts = fetch_posts(gids)
        cands = [(int(pid), p) for pid, p in posts.items()
                 if classify(p["subject"]) == "gacha"]
        if not cands:
            return None
        pid, _ = max(cands)
        m = re.search(r'<img src="([^"]+)"', fetch_full(str(pid)))
        return m.group(1) if m else None
    except Exception:
        return None

def _fetch_text(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "ignore")

def _html_text(seg):
    seg = re.sub(r"<script.*?</script>", "", seg, flags=re.S)
    seg = re.sub(r"<[^>]+>", " ", seg)
    return re.sub(r"\s+", " ", html_lib.unescape(seg)).strip()

def _abyss_enemy_lines(start, end):
    """Game8の深境螺旋ページから12層の敵と地脈異常を取る。

    ページの挑戦期間が今期と一致するときだけ返す（古い期の敵を
    誤って流さないため）。取れなければ None。
    """
    try:
        html = _fetch_text("https://game8.jp/genshin/354051")
    except Exception as e:
        print(f"game8 abyss fetch failed {e}", file=sys.stderr); return None
    m = re.search(r"挑戦期間\s*(\d+)月(\d+)日\s*〜\s*(\d+)月(\d+)日",
                  _html_text(html[:html.find("敵の情報") + 10]))
    s = datetime.fromtimestamp(start, JST)
    e = datetime.fromtimestamp(end, JST)
    if not m or (int(m.group(1)), int(m.group(2))) != (s.month, s.day) \
            or (int(m.group(3)), int(m.group(4))) != (e.month, e.day):
        print("game8 abyss period mismatch", file=sys.stderr); return None
    i = html.find("敵の情報")
    seg = html[i:i + 20000]
    halves = {}
    parts = re.split(r"【第(\d)間・(前半|後半)】", seg)
    for j in range(1, len(parts) - 2, 3):
        num, half, body = parts[j], parts[j + 1], parts[j + 2].split("</td>")[0]
        names = re.findall(r'alt="([^"]+?)画像"', body)
        if names:
            halves[(num, half)] = "、".join(dict.fromkeys(names))
    if len(halves) < 6:
        return None
    lines = ["**12層の敵**"]
    for num in ("1", "2", "3"):
        lines.append(f"第{num}間 前半：{halves[(num, '前半')]}"
                     f"／後半：{halves[(num, '後半')]}")
    ley = re.search(r"地脈異常\s*【前半】\s*・?(.+?)\s*【後半】\s*・?(.+?)\s*敵の情報",
                    _html_text(html[max(0, i - 3000):i + 10]))
    if ley:
        lines.append(f"**地脈異常**：前半 {ley.group(1)}／後半 {ley.group(2)}")
    return lines

def _stygian_boss_lines(start):
    """Game8の幽境の激戦ページからボス3体を取る。

    ページ内の開催期間の開始日が今期と一致するときだけ返す。
    """
    try:
        html = _fetch_text("https://game8.jp/genshin/696138")
    except Exception as e:
        print(f"game8 stygian fetch failed {e}", file=sys.stderr); return None
    s = datetime.fromtimestamp(start, JST)
    ranges = re.findall(
        r"(\d{4})/(\d{2})/(\d{2})\s+\d{2}:\d{2}\s*~\s*"
        r"(\d{4})/(\d{2})/(\d{2})\s+(\d{2}):(\d{2})", _html_text(html))
    matched = [r for r in ranges
               if (int(r[0]), int(r[1]), int(r[2])) == (s.year, s.month, s.day)]
    if not matched:
        print("game8 stygian period mismatch", file=sys.stderr); return None
    bosses = list(dict.fromkeys(
        re.findall(r"幽境の激戦の(.+?)の攻略・立ち回り解説", html)))[:3]
    if len(bosses) < 3:
        return None
    lines = ["**ボス**：" + "／".join(bosses)]
    # 地脈活性期間（聖遺物周回）は開催期間より短い方の範囲
    ends = sorted((int(r[3]), int(r[4]), int(r[5]), int(r[6]), int(r[7]))
                  for r in matched)
    if len(ends) >= 2:
        y, mo, d, hh, mm = ends[0]
        lines.append(f"**地脈活性期間**：{mo}月{d}日 {hh:02d}:{mm:02d}まで")
    return lines

def _theater_info_lines(start):
    """Game8の幻想シアターページから指定元素・キャスト・ボスを取る。

    ページが今期（開始月）の内容のときだけ返す。
    """
    try:
        html = _fetch_text("https://game8.jp/genshin/611605")
    except Exception as e:
        print(f"game8 theater fetch failed {e}", file=sys.stderr); return None
    s = datetime.fromtimestamp(start, JST)
    if f"【{s.month}月更新】" not in html and f"{s.month}月の幻想シアター" not in html:
        print("game8 theater period mismatch", file=sys.stderr); return None
    text = _html_text(html)
    i = text.find("元素タイプ制限と該当キャラクター一覧")
    if i < 0:
        return None
    seg = text[i:i + 600]
    m = re.search(r"元素タイプ制限\s+((?:\S+元素\s*){3})特別招待キャスト\s+"
                  r"(\S+(?:\s+\S+){3})\s+開幕キャスト\s+(\S+(?:\s+\S+){5})", seg)
    if not m:
        return None
    elements = "・".join(e.replace("元素", "") for e in m.group(1).split())
    lines = [f"**指定元素**：{elements}",
             f"**開幕キャスト**：{'、'.join(m.group(3).split())}",
             f"**特別招待キャスト**：{'、'.join(m.group(2).split())}"]
    bosses = {}
    for act, boss in re.findall(r"(\d+)幕の(.+?)は", html):
        bosses.setdefault(act, _html_text(boss))
    if bosses:
        lines.append("**ボス**：" + "／".join(
            f"{act}幕 {bosses[act]}" for act in sorted(bosses, key=int)))
    return lines

def genshin_calendar(seen):
    """祈願の開始・終了1週間前、螺旋/シアター/幽境の開始・終了前を通知。"""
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
        # 深境螺旋は12層の敵、幻想シアターは指定元素・キャスト・ボスも付ける。
        # Game8の更新が遅れたら更新通知だけ先に出し、情報は取れた時点で追って投稿する
        key_enemy = f"challenge:{c['type_name']}:{start}:enemies"
        enemy_lines = None
        if now >= start and key_enemy not in seen and now < end - 3 * 86400:
            if c["type_name"] == "ActTypeTower":
                enemy_lines = _abyss_enemy_lines(start, end)
            elif c["type_name"] == "ActTypeRoleCombat":
                enemy_lines = _theater_info_lines(start)
        if now >= start and key_start not in seen:
            desc = f"**期間**：{_fmt_ts(start)} ～ {_fmt_ts(end)}（JST）{reward}"
            if enemy_lines:
                desc += "\n\n" + "\n".join(enemy_lines)
            embed = {"title": f"{name} 更新", "color": GAMES["genshin"]["color"],
                     "description": desc,
                     "footer": {"text": "原神 深境螺旋・シアター"}}
            if _post_env("GENSHIN_ABYSS_WEBHOOK", embed, mention=False, key=key_start):
                seen.add(key_start); changed = True
                if enemy_lines:
                    seen.add(key_enemy)
        elif enemy_lines:
            title = "深境螺旋 12層の敵" if c["type_name"] == "ActTypeTower" \
                else "幻想シアター 情報"
            embed = {"title": title, "color": GAMES["genshin"]["color"],
                     "description": f"**期間**：{_fmt_ts(start)} ～ {_fmt_ts(end)}（JST）\n\n"
                                    + "\n".join(enemy_lines),
                     "footer": {"text": "原神 深境螺旋・シアター（Game8）"}}
            if _post_env("GENSHIN_ABYSS_WEBHOOK", embed, mention=False, key=key_enemy):
                seen.add(key_enemy); changed = True
        key_end = f"challenge:{c['type_name']}:{start}:end3"
        if end - 3*86400 <= now < end and key_end not in seen:
            embed = {"title": f"{name} 終了まであと3日", "color": GAMES["genshin"]["color"],
                     "description": f"**終了**：{_fmt_ts(end)}（JST）{reward}",
                     "footer": {"text": "原神 深境螺旋・シアター"}}
            if _post_env("GENSHIN_ABYSS_WEBHOOK", embed, mention=False, key=key_end):
                seen.add(key_end); changed = True
    # 幽境の激戦（イベント一覧の ActTypeHardChallenge）
    for e in cal.get("events", []):
        if e.get("type_name") != "ActTypeHardChallenge":
            continue
        start, end = e.get("start_time") or 0, e.get("end_time") or 0
        if not start or not end or end < now:
            continue
        key_start = f"stygian:{start}:start"
        key_boss = f"stygian:{start}:bosses"
        boss_lines = None
        if now >= start and key_boss not in seen and now < start + 7 * 86400:
            boss_lines = _stygian_boss_lines(start)
        if now >= start and key_start not in seen:
            desc = f"**期間**：{_fmt_ts(start)} ～ {_fmt_ts(end)}（JST）"
            if boss_lines:
                desc += "\n\n" + "\n".join(boss_lines)
            embed = {"title": "幽境の激戦 開始", "color": GAMES["genshin"]["color"],
                     "description": desc,
                     "footer": {"text": "原神 幽境の激戦"}}
            if e.get("image_url"):
                embed["image"] = {"url": e["image_url"]}
            if _post_env("GENSHIN_ABYSS_WEBHOOK", embed, mention=False, key=key_start):
                seen.add(key_start); changed = True
                if boss_lines:
                    seen.add(key_boss)
        elif boss_lines:
            embed = {"title": "幽境の激戦 ボス", "color": GAMES["genshin"]["color"],
                     "description": f"**期間**：{_fmt_ts(start)} ～ {_fmt_ts(end)}（JST）\n\n"
                                    + "\n".join(boss_lines),
                     "footer": {"text": "原神 幽境の激戦（Game8）"}}
            if _post_env("GENSHIN_ABYSS_WEBHOOK", embed, mention=False, key=key_boss):
                seen.add(key_boss); changed = True
        key_end = f"stygian:{start}:end3"
        if end - 3 * 86400 <= now < end and key_end not in seen:
            embed = {"title": "幽境の激戦 終了まであと3日",
                     "color": GAMES["genshin"]["color"],
                     "description": f"**終了**：{_fmt_ts(end)}（JST）",
                     "footer": {"text": "原神 幽境の激戦"}}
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

# ===== nanoka.cc リーク（原神・スタレ共通の取得口） =====
def _nanoka_manifest(game):
    """manifest から nanoka の最新バージョンと新規ID一覧を取る。

    一覧JSONには Amber 側に無い旧項目（千星奇域の武器など）も混ざるため、
    投稿対象は manifest の new（最新データで追加された分）に絞る。
    """
    manifest = _get_json(
        f"https://static.nanoka.cc/manifest.json?t={int(_time.time())}")
    return manifest[game]

def _nanoka_list(game, version, category):
    return _get_json(
        f"https://static.nanoka.cc/{game}/{version}/{category}.json")

def genshin_nanoka_leak(seen):
    """nanoka.cc（gi.nanoka.cc）に追加された新キャラ・武器・聖遺物を投稿。

    ID体系が Project Amber と同じなので seen のキーも共通にし、
    どちらか先に載った方で投稿して二重投稿を防ぐ。
    """
    changed = False
    try:
        manifest = _nanoka_manifest("gi")
        version = manifest["latest"]
    except Exception as e:
        print(f"nanoka gi manifest failed {e}", file=sys.stderr)
        return changed
    elements = {"Pyro": "炎", "Hydro": "水", "Anemo": "風", "Electro": "雷",
                "Dendro": "草", "Cryo": "氷", "Geo": "岩"}
    weapon_types = {"WEAPON_SWORD_ONE_HAND": "片手剣",
                    "WEAPON_CLAYMORE": "両手剣", "WEAPON_POLE": "長柄武器",
                    "WEAPON_BOW": "弓", "WEAPON_CATALYST": "法器"}
    sub_stats = {"FIGHT_PROP_CRITICAL": "会心率",
                 "FIGHT_PROP_CRITICAL_HURT": "会心ダメージ",
                 "FIGHT_PROP_ATTACK_PERCENT": "攻撃力%",
                 "FIGHT_PROP_HP_PERCENT": "HP%",
                 "FIGHT_PROP_DEFENSE_PERCENT": "防御力%",
                 "FIGHT_PROP_ELEMENT_MASTERY": "元素熟知",
                 "FIGHT_PROP_CHARGE_EFFICIENCY": "元素チャージ効率",
                 "FIGHT_PROP_PHYSICAL_ADD_HURT": "物理ダメージ",
                 "FIGHT_PROP_HEAL_ADD": "与える治療効果"}
    kinds = [("character", "avatar", "新キャラ"),
             ("weapon", "weapon", "新武器"),
             ("artifact", "reliquary", "新聖遺物")]
    for category, kind, label in kinds:
        try:
            items = _nanoka_list("gi", version, category)
        except Exception as e:
            print(f"nanoka gi {category} failed {e}", file=sys.stderr)
            continue
        seen |= remote_seen()  # 先行実行が投稿済みの分を除いてからまとめる
        def seen_id(k, v):
            # 旅人は nanoka が 10000005-4、Amber が 10000005-anemo 形式
            if "-" in k:
                return f"{k.split('-')[0]}-{str(v.get('element','')).lower()}"
            return k
        manifest_new = {str(i) for i in
                        (manifest.get("new") or {}).get(category, [])}
        new_items = [(k, v) for k, v in items.items()
                     if k.split("-")[0] in manifest_new
                     and f"leak:{kind}:{seen_id(k, v)}" not in seen
                     and f"leak:{kind}:{k.split('-')[0]}" not in seen]
        if not new_items:
            continue
        blocks = []
        for k, v in new_items:
            detail_id = k.split("-")[0]
            url = f"https://gi.nanoka.cc/{category}/{detail_id}"
            if kind == "reliquary":
                affixes = list((v.get("set") or {}).values())
                name = ""
                if affixes:
                    name = (affixes[0].get("name") or {}).get("ja", "")
                lines = [f"**{name or v.get('ja') or v.get('en','')}**"]
                for i, affix in enumerate(affixes):
                    desc = (affix.get("desc") or {}).get("ja", "")
                    if desc:
                        lines.append(f"{2 if i == 0 else 4}セット：{desc}")
            elif kind == "avatar":
                rank = {"QUALITY_ORANGE": 5, "QUALITY_PURPLE": 4}.get(
                    v.get("rank"), "")
                elem = elements.get(v.get("element"), v.get("element") or "")
                wtype = weapon_types.get(v.get("weapon"), "")
                detail = "・".join(x for x in (elem, wtype) if x)
                head = f"**{v.get('ja') or v.get('en','')}**"
                if rank or detail:
                    head += "（" + " ／ ".join(
                        x for x in (f"★{rank}" if rank else "", detail)
                        if x) + "）"
                lines = [head]
                try:
                    detail = _get_json(
                        f"https://static.nanoka.cc/gi/{version}/ja"
                        f"/character/{detail_id}.json")
                    costs = {}
                    for stage in (detail.get("materials") or {}).get(
                            "ascensions") or []:
                        for mat in stage.get("mats") or []:
                            mat_name = mat.get("name") or \
                                f"名称未定の素材（ID:{mat.get('id')}）"
                            costs[mat_name] = costs.get(mat_name, 0) + \
                                mat.get("count", 0)
                    if costs:
                        lines.append("突破素材（合計）：" + "、".join(
                            f"{n}×{c}" for n, c in costs.items()))
                except Exception:
                    pass
            else:  # weapon
                wtype = weapon_types.get(v.get("type"), "")
                head = f"**{v.get('ja') or v.get('en','')}**"
                rank = v.get("rank") or ""
                if rank or wtype:
                    head += "（" + " ／ ".join(
                        x for x in (f"★{rank}" if rank else "", wtype)
                        if x) + "）"
                lines = [head]
                sub = sub_stats.get(v.get("sub"), v.get("sub") or "")
                stats = []
                if v.get("atk"):
                    stats.append(f"基礎攻撃力：{v['atk']}")
                if sub:
                    stats.append(f"サブステ：{sub}")
                if stats:
                    lines.append(" ／ ".join(stats))
            lines.append(f"[nanokaで見る](<{url}>)")
            blocks.append("\n".join(lines))
        first_name = blocks[0].split("\n")[0].strip("*")
        title = f"【リーク】{label}" + \
            (f"（{len(new_items)}件）" if len(new_items) > 1
             else f"：{first_name}")
        embed = {"title": title,
                 "color": GAMES["genshin"]["color"],
                 "description": "\n\n".join(blocks)[:3800]
                                + "\n\n-# リーク情報のため変更の可能性があります",
                 "footer": {"text": "原神 リーク（nanoka.cc）"}}
        post_keys = []
        for k, v in new_items:
            post_keys.append(f"leak:{kind}:{seen_id(k, v)}")
            # 旅人以外は Amber 側が基本IDのみで記録するため基本IDも残す
            if k.split("-")[0] not in ("10000005", "10000007"):
                post_keys.append(f"leak:{kind}:{k.split('-')[0]}")
        if _post_env("GENSHIN_CHARA_WEBHOOK", embed, mention=False,
                     keys=post_keys):
            seen.update(post_keys)
            changed = True
    return changed

# ===== スタレ 追加機能（跳躍日程・記憶系・リーク） =====
SR_COLOR = GAMES["starrail"]["color"]

def _sr_clean(name):
    """Yattaのルビ記法 {RUBY_B#よみ}漢字{RUBY_E#} 等を落とす。"""
    name = re.sub(r"\{RUBY_B#[^}]*\}", "", name or "")
    name = name.replace("{RUBY_E#}", "")
    return re.sub(r"</?unbreak>", "", name)

def starrail_calendar(seen):
    """跳躍の開始・終了1週間前、記憶系の更新・終了3日前を通知。"""
    changed = False
    try:
        cal = _get_json("https://api.ennead.cc/mihoyo/starrail/calendar?lang=ja")
    except Exception as e:
        print(f"sr calendar fetch failed {e}", file=sys.stderr); return changed
    now = _time.time()
    # 跳躍（同じ期間のキャラ/光円錐バナーをまとめる。期間が複数並行する）
    periods = {}
    for b in cal.get("banners", []):
        if b["end_time"] > now:
            periods.setdefault((b["start_time"], b["end_time"]), []).append(b)
    banner_img = None
    for (start, end), group in sorted(periods.items()):
        if now < start:
            continue  # 開始前は通知しない（開始時点で出す）
        lines, thumb = [], None
        for b in group:
            chars = b.get("characters") or []
            cones = b.get("light_cones") or []
            if chars:
                star5 = "、".join(c["name"] for c in chars if c["rarity"] == 5)
                star4 = "、".join(c["name"] for c in chars if c["rarity"] == 4)
                lines.append(f"**キャラ跳躍**：★5 {star5}" + (f"／★4 {star4}" if star4 else ""))
                thumb = thumb or chars[0].get("icon")
            if cones:
                star5 = "、".join(c["name"] for c in cones if c["rarity"] == 5)
                lines.append(f"**光円錐跳躍**：★5 {star5}")
        def add_banner_image(embed):
            nonlocal banner_img
            if banner_img is None:
                banner_img = _gacha_banner_image(6) or ""
            if banner_img:  # 公式告知の跳躍画面画像を大きく表示
                embed["image"] = {"url": banner_img}
            elif thumb:
                embed["thumbnail"] = {"url": thumb}
        key_start = f"sr-banner:{start}:{end}:start"
        if key_start not in seen:
            embed = {"title": "跳躍開催中", "color": SR_COLOR,
                     "description": "\n".join(lines) + f"\n\n**期間**：{_fmt_ts(start)} ～ {_fmt_ts(end)}（JST）",
                     "footer": {"text": "崩壊：スターレイル 跳躍"}}
            add_banner_image(embed)
            if _post_env("STARRAIL_GACHA_WEBHOOK", embed, mention=False, key=key_start):
                seen.add(key_start); changed = True
        key_end = f"sr-banner:{start}:{end}:end7"
        if end - 7*86400 <= now < end and key_end not in seen:
            embed = {"title": "跳躍終了まであと1週間", "color": SR_COLOR,
                     "description": "\n".join(lines) + f"\n\n**終了**：{_fmt_ts(end)}（JST）",
                     "footer": {"text": "崩壊：スターレイル 跳躍"}}
            add_banner_image(embed)
            if _post_env("STARRAIL_GACHA_WEBHOOK", embed, mention=False, key=key_end):
                seen.add(key_end); changed = True
    # 混沌の記憶・虚構叙事・末日幻影・異相の仲裁
    # （Game8の敵情報は期間表記が不安定で誤投稿の危険があるため付けない）
    jp_names = {"ChallengeTypeChasm": "混沌の記憶",
                "ChallengeTypeStory": "虚構叙事",
                "ChallengeTypeBoss": "末日幻影",
                "ChallengeTypePeak": "異相の仲裁"}
    for c in cal.get("challenges", []):
        start, end = c["start_time"], c["end_time"]
        if not start or end < now:
            continue
        name = jp_names.get(c["type_name"], c["name"])
        season = c.get("name") or ""
        label = f"{name}「{season}」" if season and season != name else name
        reward = ""
        sr = c.get("special_reward")
        if sr:
            reward = f"\n**主な報酬**：{sr.get('name','星玉')}×{sr.get('amount','')}"
        key_start = f"sr-challenge:{c['type_name']}:{start}:start"
        if now >= start and key_start not in seen:
            embed = {"title": f"{label} 更新", "color": SR_COLOR,
                     "description": f"**期間**：{_fmt_ts(start)} ～ {_fmt_ts(end)}（JST）{reward}",
                     "footer": {"text": "崩壊：スターレイル 記憶など"}}
            if _post_env("STARRAIL_ABYSS_WEBHOOK", embed, mention=False, key=key_start):
                seen.add(key_start); changed = True
        key_end = f"sr-challenge:{c['type_name']}:{start}:end3"
        if end - 3*86400 <= now < end and key_end not in seen:
            embed = {"title": f"{label} 終了まであと3日", "color": SR_COLOR,
                     "description": f"**終了**：{_fmt_ts(end)}（JST）{reward}",
                     "footer": {"text": "崩壊：スターレイル 記憶など"}}
            if _post_env("STARRAIL_ABYSS_WEBHOOK", embed, mention=False, key=key_end):
                seen.add(key_end); changed = True
    return changed

def starrail_leak(seen):
    """Project Amberに追加された新キャラ・光円錐・遺物をリークとして投稿。
    同じ種類が複数ある場合は1つのメッセージにまとめる。"""
    changed = False
    kinds = [("avatar", "新キャラ"), ("equipment", "新光円錐"), ("relic", "新遺物")]
    paths = {"Warrior": "壊滅", "Rogue": "巡狩", "Mage": "知恵", "Shaman": "調和",
             "Warlock": "虚無", "Knight": "存護", "Priest": "豊穣", "Memory": "記憶",
             "Elation": "愉悦"}
    elements = {"Physical": "物理", "Fire": "炎", "Ice": "氷", "Thunder": "雷",
                "Wind": "風", "Quantum": "量子", "Imaginary": "虚数"}
    materials = {}
    for kind, label in kinds:
        try:
            items = _get_json(f"https://sr.yatta.moe/api/v2/jp/{kind}")["data"]["items"]
        except Exception as e:
            print(f"sr yatta {kind} failed {e}", file=sys.stderr); continue
        seen |= remote_seen()  # 先行実行が投稿済みの分を除いてからまとめる
        first_run = not any(s.startswith(f"srleak:{kind}:") for s in seen)
        new_items = [(k, v) for k, v in items.items()
                     if f"srleak:{kind}:{k}" not in seen]
        if not new_items:
            continue
        if first_run:  # 初回は投稿せず記録だけ
            for k, _ in new_items:
                seen.add(f"srleak:{kind}:{k}")
            changed = True
            continue
        blocks = []
        for k, v in new_items:
            lines = [f"**{_sr_clean(v.get('name',''))}**"]
            types = v.get("types") or {}
            if kind == "avatar":
                elem = elements.get(types.get("combatType"), types.get("combatType", ""))
                path = paths.get(types.get("pathType"), types.get("pathType", ""))
                lines[0] += f"（★{v.get('rank','')} ／ {elem}・{path}）"
                try:
                    detail = _get_json(f"https://sr.yatta.moe/api/v2/jp/avatar/{k}")["data"]
                    if not materials:
                        mitems = _get_json("https://sr.yatta.moe/api/v2/jp/item")["data"]["items"]
                        materials = {str(m["id"]): _sr_clean(m["name"])
                                     for m in mitems.values()}
                    costs = {}
                    for stage in detail.get("upgrade") or []:
                        for mid, cnt in (stage.get("costItems") or {}).items():
                            if mid != "2":  # 信用ポイントは省く
                                costs[mid] = costs.get(mid, 0) + cnt
                    if costs:
                        mat = "、".join(f"{materials.get(mid, mid)}×{cnt}"
                                        for mid, cnt in costs.items())
                        lines.append(f"昇格素材（合計）：{mat}")
                except Exception:
                    pass
            elif kind == "equipment":
                path = paths.get(types.get("pathType"), types.get("pathType", ""))
                lines[0] += f"（★{v.get('rank','')} ／ {path}）"
            elif kind == "relic":
                lines[0] += "（次元界オーナメント）" if v.get("isPlanarSuit") \
                    else "（トンネル遺物）"
                try:
                    detail = _get_json(f"https://sr.yatta.moe/api/v2/jp/relic/{k}")["data"]
                    for pieces, skill in sorted((detail.get("skillList") or {}).items()):
                        desc = _sr_clean(skill.get("description", ""))
                        for n, vals in (skill.get("params") or {}).items():
                            val = vals[0] if vals else 0
                            shown = str(round(val * 100)) if 0 < val < 1 else \
                                str(int(val)) if float(val).is_integer() else str(val)
                            desc = desc.replace(f"#{n}[i]", shown)
                        lines.append(f"{pieces}セット：{desc}")
                except Exception:
                    pass
            blocks.append("\n".join(lines))
        title = f"【リーク】{label}" + (f"（{len(new_items)}件）" if len(new_items) > 1
                                       else f"：{_sr_clean(new_items[0][1].get('name',''))}")
        embed = {"title": title, "color": SR_COLOR,
                 "description": "\n\n".join(blocks)[:3800]
                                + "\n\n-# リーク情報のため変更の可能性があります",
                 "footer": {"text": "崩壊：スターレイル リーク（Project Amber）"}}
        if _post_env("STARRAIL_CHARA_WEBHOOK", embed, mention=False,
                     keys=[f"srleak:{kind}:{k}" for k, _ in new_items]):
            for k, _ in new_items:
                seen.add(f"srleak:{kind}:{k}")
            changed = True
    return changed

def starrail_nanoka_leak(seen):
    """nanoka.cc（hsr.nanoka.cc）に追加された新キャラ・光円錐・遺物を投稿。

    ID体系が Project Amber と同じなので seen のキーも共通にし、
    どちらか先に載った方で投稿して二重投稿を防ぐ。
    """
    changed = False
    try:
        manifest = _nanoka_manifest("hsr")
        version = manifest["latest"]
    except Exception as e:
        print(f"nanoka hsr manifest failed {e}", file=sys.stderr)
        return changed
    paths = {"Warrior": "壊滅", "Rogue": "巡狩", "Mage": "知恵",
             "Shaman": "調和", "Warlock": "虚無", "Knight": "存護",
             "Priest": "豊穣", "Memory": "記憶", "Elation": "愉悦"}
    elements = {"Physical": "物理", "Fire": "炎", "Ice": "氷",
                "Thunder": "雷", "Wind": "風", "Quantum": "量子",
                "Imaginary": "虚数"}
    kinds = [("character", "avatar", "新キャラ"),
             ("lightcone", "equipment", "新光円錐"),
             ("relicset", "relic", "新遺物")]
    for category, kind, label in kinds:
        try:
            items = _nanoka_list("hsr", version, category)
        except Exception as e:
            print(f"nanoka hsr {category} failed {e}", file=sys.stderr)
            continue
        seen |= remote_seen()  # 先行実行が投稿済みの分を除いてからまとめる
        manifest_new = {str(i) for i in
                        (manifest.get("new") or {}).get(category, [])}
        new_items = [(k, v) for k, v in items.items()
                     if k in manifest_new
                     and f"srleak:{kind}:{k}" not in seen]
        if not new_items:
            continue
        blocks = []
        for k, v in new_items:
            page = "relic" if category == "relicset" else category
            url = f"https://hsr.nanoka.cc/{page}/{k}"
            name = _sr_clean(v.get("ja") or v.get("en", ""))
            rank_match = re.search(r"(\d+)$", str(v.get("rank", "")))
            rank = rank_match.group(1) if rank_match else ""
            if kind == "avatar":
                elem = elements.get(v.get("damageType"),
                                    v.get("damageType", ""))
                path = paths.get(v.get("baseType"), v.get("baseType", ""))
                lines = [f"**{name}**（★{rank} ／ {elem}・{path}）"]
                try:
                    detail = _get_json(
                        f"https://static.nanoka.cc/hsr/{version}/ja"
                        f"/character/{k}.json")
                    item_names = _get_json(
                        f"https://static.nanoka.cc/hsr/{version}"
                        f"/ja/item.json")
                    costs = {}
                    stats = detail.get("stats") or {}
                    stages = stats.values() if isinstance(stats, dict) \
                        else stats
                    for stage in stages:
                        for cost in stage.get("cost") or []:
                            item_id = str(cost.get("item_id"))
                            costs[item_id] = costs.get(item_id, 0) + \
                                cost.get("item_num", 0)
                    if costs:
                        ordered = [i for i in costs if i != "2"] + \
                            (["2"] if "2" in costs else [])
                        lines.append("昇格素材（合計）：" + "、".join(
                            f"{(item_names.get(i) or {}).get('item_name') or f'素材（ID:{i}）'}"
                            f"×{costs[i]:,}" for i in ordered))
                except Exception:
                    pass
            elif kind == "equipment":
                path = paths.get(v.get("baseType"), v.get("baseType", ""))
                lines = [f"**{name}**（★{rank} ／ {path}）",
                         f"基礎攻撃力：{v.get('atk','')}"]
            else:  # relic
                suit = "次元界オーナメント" if k.isdigit() and int(k) >= 300 \
                    else "トンネル遺物"
                lines = [f"**{name}**（{suit}）"]
                for pieces, skill in sorted((v.get("set") or {}).items()):
                    desc = _sr_clean(skill.get("ja", ""))
                    for i, val in enumerate(skill.get("ParamList") or [], 1):
                        shown = str(round(val * 100)) if 0 < val < 1 else \
                            str(int(val)) if float(val).is_integer() \
                            else str(val)
                        desc = desc.replace(f"#{i}[i]", shown)
                    if desc:
                        lines.append(f"{pieces}セット：{desc}")
            lines.append(f"[nanokaで見る](<{url}>)")
            blocks.append("\n".join(lines))
        first_name = blocks[0].split("\n")[0].strip("*")
        title = f"【リーク】{label}" + \
            (f"（{len(new_items)}件）" if len(new_items) > 1
             else f"：{first_name}")
        embed = {"title": title, "color": SR_COLOR,
                 "description": "\n\n".join(blocks)[:3800]
                                + "\n\n-# リーク情報のため変更の可能性があります",
                 "footer": {"text": "崩壊：スターレイル リーク（nanoka.cc）"}}
        if _post_env("STARRAIL_CHARA_WEBHOOK", embed, mention=False,
                     keys=[f"srleak:{kind}:{k}" for k, _ in new_items]):
            for k, _ in new_items:
                seen.add(f"srleak:{kind}:{k}")
            changed = True
    return changed

if __name__ == "__main__":
    main()
