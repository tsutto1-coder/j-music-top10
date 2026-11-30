#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
J-MUSIC TOP10
「複数の公式チャートを独自に集計する、最新邦楽TOP10」

CM TREND WATCH と同じ「実行 → コピペ投稿文が出る」仕組みの邦楽版です。
好きなタイミングで手動実行します(毎朝の自動実行は前提にしていません)。

実行すると:
  1. 複数の確かなデータソースから最新の順位を集める
       - Billboard JAPAN Hot 100(販売・ストリーミング・DL・ラジオ・動画などの合算)
       - Billboard JAPAN Top User Generated Songs(SNS・UGCでの使用)
       - 週間 USEN HIT J-POPランキング(有線のオンエア・リクエスト)
         ↑ この3つは Claude API の web_fetch で公式ページを読み取り、順位を抽出
       - Apple Music 日本 Top Songs(Apple公式JSONフィードから直接取得)
       - manual_charts/ に置いたCSV(オリコン、TikTok、LINE MUSIC、Spotify など)
       - YouTube 新着MVの勢い(補助指標)
  2. 曲名・アーティスト名を正規化して同じ曲を突き合わせ、重み付きポイントで総合順位を算出
  3. Claude APIが邦楽かどうかを判定(海外アーティストは除外)
  4. 上位曲の公式MVをYouTubeで探し、Claudeがデータに基づく一言分析を作成
  5. 前回実行時からの順位変動(NEW / ↑ / ↓ / → / 再)を付けて
     X / Threads / Instagram / TikTok / note 用のコピペ投稿文を生成
  6. outputs/日付/ に保存し、Googleドライブにも保存(Discord Webhook設定時は通知)

使い方:
  必須: 環境変数 ANTHROPIC_API_KEY
  任意: YOUTUBE_API_KEY(MVリンク・再生数・新着MVの勢い。未設定ならYouTube検索リンクで代用)
        DISCORD_WEBHOOK_URL
        GDRIVE_SYNC_DIR(パソコン版Googleドライブの同期フォルダ。例: G:/マイドライブ)

    python music_trend_watch.py                 # 通常実行
    python music_trend_watch.py --video            # 動画も生成(SNS用 reel/feed + YouTube用 youtube.mp4・サムネイル)
    python music_trend_watch.py --update-playlist  # YouTubeの固定プレイリストを今回の1位→10位に入れ替え
    python music_trend_watch.py --upload-drive     # Google Drive API で直接アップロード
    python music_trend_watch.py --google-login     # (初回だけ)ドライブ用→YouTube用の順にログインしてトークンを2つ作る
    python music_trend_watch.py --demo          # APIキーなしで出力フォーマットを確認

  GitHub Actions での実行方法は README.md を参照(Actionsタブの「Run workflow」で手動実行)。

手動CSV(manual_charts/ フォルダ):
  ファイル名がソース名になります(例: oricon.csv, tiktok.csv)。列は rank,title,artist。
  ブラウザで見た最新の順位を入力して保存してください。stale_days より古いファイルは集計から外します。
"""

import argparse
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ============================================================
# 設定(必要に応じてここを編集)
# ============================================================

CONFIG = {
    "brand": "J-MUSIC TOP10",
    # ── YouTube(SNSの終着点) ──
    # チャンネルURLと固定プレイリストIDは環境変数(GitHubの Variables)で渡す:
    #   YOUTUBE_CHANNEL_URL  例: https://www.youtube.com/@jmusictop10
    #   YOUTUBE_PLAYLIST_ID  例: PLxxxxxxxx(--update-playlist の初回実行で自動作成もできる)
    "youtube_playlist_title": "最新 邦楽TOP10【毎回更新】｜J-MUSIC TOP10",
    "youtube_hashtags": "#邦楽ランキング #JPOP #新曲",
    "youtube_tags": ["邦楽", "邦楽ランキング", "J-POP", "JPOP", "新曲", "ランキング", "音楽ランキング",
                     "TOP10", "カウントダウン", "ヒットチャート", "J-MUSIC TOP10"],
    "tagline": "複数の公式チャートを独自集計した、最新の邦楽TOP10",
    "hashtags": "#邦楽 #邦楽ランキング #新曲 #JPOP #音楽好きと繋がりたい",
    "tiktok_hashtags": "#邦楽 #邦楽ランキング #今週の邦楽 #音楽好きと繋がりたい #おすすめ曲",
    "top_n": 10,

    # Claudeモデル(コスト重視なら claude-haiku-4-5-20251001。web_fetchは対応モデルのみ)
    "claude_model": "claude-sonnet-5-5",
    "web_fetch_tool": "web_fetch_20250910",

    # 公開日がこれより古いチャートは集計しない(週間チャートの更新漏れ対策)
    "stale_days": 21,

    # ── Claude web_fetch で公式ページから読み取るチャート ──
    # weight: 総合順位への影響度。max_rank: 何位まで使うか
    "web_sources": [
        {"id": "billboard_hot100", "label": "Billboard JAPAN Hot 100",
         "url": "https://www.billboard-japan.com/charts/detail?a=hot100",
         "domains": ["billboard-japan.com"], "weight": 3.0, "max_rank": 50},
        {"id": "billboard_ugc", "label": "Billboard JAPAN Top User Generated Songs",
         "url": "https://www.billboard-japan.com/charts/detail?a=ugc",
         "domains": ["billboard-japan.com"], "weight": 1.5, "max_rank": 20},
        {"id": "usen_jpop", "label": "週間 USEN HIT J-POPランキング",
         "url": "https://music.usen.com/ch/A26/",
         "domains": ["music.usen.com"], "weight": 1.5, "max_rank": 25},
    ],

    # ── Apple Music 公式フィード(JSONで正確に取得できる) ──
    "apple_music": {"enabled": True, "id": "apple_music", "label": "Apple Music 日本 Top Songs",
                    "url": "https://rss.marketingtools.apple.com/api/v2/jp/music/most-played/50/songs.json",
                    "weight": 1.5, "max_rank": 50},

    # ── 手動CSV(manual_charts/ファイル名.csv)。ここにないファイル名は csv_default_weight ──
    "csv_sources": {
        "oricon": {"label": "オリコン週間合算シングル", "weight": 3.0, "max_rank": 50},
        "tiktok": {"label": "TikTok 人気楽曲", "weight": 1.5, "max_rank": 20},
        "line_music": {"label": "LINE MUSIC 週間", "weight": 1.0, "max_rank": 50},
        "spotify": {"label": "Spotify 日本 週間", "weight": 1.5, "max_rank": 50},
    },
    "csv_default_weight": 1.0,

    # ── YouTube 新着MVの勢い(補助指標。YOUTUBE_API_KEY がある場合のみ) ──
    "youtube_discovery": {
        "enabled": True, "id": "youtube_new_mv", "label": "YouTube 新着MVの勢い",
        "weight": 1.0, "max_rank": 20, "lookback_days": 14, "max_candidates": 30,
        "min_duration_sec": 60, "max_duration_sec": 600,
        "queries": ["MV", "Music Video", "Official Music Video", "ミュージックビデオ",
                    "新曲 MV", "Official Lyric Video"],
    },

    # 邦楽判定に回す総合上位の曲数(海外曲を除いてもTOP10が埋まるよう多めに)
    "classify_pool": 30,

    # 投稿文に各チャートの順位を載せるか。
    # 各社チャートの順位を一覧で転載すると利用規約に触れる場合があるため既定は False
    # (False でも digest.txt には確認用として表示します)
    "show_source_ranks": False,

    # Googleドライブ上の保存先フォルダ名
    "drive_folder_name": "J-MUSIC TOP10",
}

JST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
OUT_DIR = BASE_DIR / "outputs"
CHARTS_DIR = BASE_DIR / "manual_charts"
RANKINGS_FILE = DATA_DIR / "rankings.json"  # 実行日ごとのTOP10(順位変動に使用)
ARTISTS_FILE = DATA_DIR / "artists.json"    # 邦楽判定のキャッシュ(API費用の節約)

# ============================================================
# ユーティリティ
# ============================================================

def http_get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "music-trend-watch/2.0"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.loads(res.read().decode("utf-8"))


def http_post_json(url: str, payload: dict, headers: dict) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=300) as res:
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode("utf-8")[:600]
        except Exception:
            detail = "(詳細取得不可)"
        hint = ""
        if e.code == 400 and ("credit" in detail or "billing" in detail.lower()):
            hint = "\n→ Anthropic APIのクレジット残高切れの可能性が高いです。" \
                   "platform.claude.com のBillingで残高を確認・チャージしてください。"
        raise RuntimeError(f"APIエラー HTTP {e.code} ({url}):\n{detail}{hint}") from None


def parse_iso_duration(s: str) -> int:
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return 0
    h, mi, sec = (int(x) if x else 0 for x in m.groups())
    return h * 3600 + mi * 60 + sec


def load_json(path: Path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def jst_now() -> datetime:
    return datetime.now(JST)


def warn(msg: str):
    print(f"[warn] {msg}", file=sys.stderr)


def parse_json_lenient(text: str, opener: str):
    """Claudeの返答から最初のJSON(opener='{' or '[')を取り出す"""
    text = re.sub(r"^```(json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    closer = "}" if opener == "{" else "]"
    start, end = text.find(opener), text.rfind(closer)
    if start == -1 or end <= start:
        raise RuntimeError("Claudeの返答からJSONを取り出せませんでした:\n" + text[:500])
    return json.loads(text[start:end + 1])

# ============================================================
# 曲名・アーティスト名の正規化(ソース間の突き合わせ用)
# ============================================================

BRACKETS = re.compile(r"[\(\[（【〔「『<＜].*?[\)\]）】〕」』>＞]")
FEAT = re.compile(r"\s(feat\.?|ft\.?|with|×|x)\s.*$", re.IGNORECASE)


def norm_key(s: str) -> str:
    raw = unicodedata.normalize("NFKC", s or "").lower().strip()
    t = BRACKETS.sub("", raw)
    t = FEAT.sub("", " " + t).strip()
    t = re.sub(r"[\s\W_]+", "", t)
    if not t:  # 括弧だけの曲名などは括弧ごと使う
        t = re.sub(r"[\s\W_]+", "", raw)
    return t


def artist_match(a: str, b: str) -> bool:
    return not a or not b or a in b or b in a


def has_japanese(s: str) -> bool:
    return bool(re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", s or ""))

# ============================================================
# 1. データソース収集
#   各ソースは {"id","label","weight","max_rank","period","entries":[{rank,title,artist}]} を返す
# ============================================================

CHART_EXTRACT_SYSTEM = """あなたは音楽チャートのデータ抽出係です。
web_fetchツールで指定されたURLのページを取得し、掲載されているランキングをそのまま抽出します。

厳守事項:
- ページに書かれている内容だけを使う。推測・記憶による補完は禁止
- 読み取れなかった順位は出力しない(欠番のままでよい)
- 曲名とアーティスト名はページの表記のまま
- 取得に失敗した場合は entries を空配列にし、error に理由を書く

出力はJSONオブジェクトのみ。前置き・後書き・コードブロック記号は不要:
{"chart_name": "ページ上のチャート名", "period": "集計期間・公開日のページ表記そのまま",
 "published_date": "公開日(または集計期間の最終日)を YYYY-MM-DD で。不明なら null",
 "entries": [{"rank": 1, "title": "曲名", "artist": "アーティスト名"}], "error": null}"""


class ClaudeUnavailable(SystemExit):
    """クレジット残高不足・APIキー不正など、再試行しても直らないエラー。
    SystemExit を継承しているので、各所の except Exception では握りつぶされずに即終了する"""


def claude_messages(payload: dict) -> dict:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY が設定されていません")
    try:
        return _claude_post(payload)
    except RuntimeError as e:
        msg = str(e)
        if "credit balance" in msg or "billing" in msg.lower():
            raise ClaudeUnavailable(
                "\n[停止] Anthropic APIのクレジット残高が不足しています。\n"
                "platform.claude.com の Settings → Billing でクレジットを購入してから、もう一度実行してください。\n"
                "(ClaudeアプリのPro/Maxプランとは別料金です。APIキーを作った組織にチャージしてください)") from None
        if "HTTP 401" in msg or "authentication_error" in msg:
            raise ClaudeUnavailable(
                "\n[停止] Anthropic APIキーが無効です。GitHubの Secrets「ANTHROPIC_API_KEY」を確認してください。") from None
        raise


def _claude_post(payload: dict) -> dict:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    return http_post_json("https://api.anthropic.com/v1/messages", payload,
                          {"x-api-key": api_key, "anthropic-version": "2023-06-01"})


def fetch_chart_with_claude(src: dict) -> dict:
    messages = [{"role": "user",
                 "content": f"次のURLのページを取得し、{src['max_rank']}位までを抽出してください。\n"
                            f"URL: {src['url']}"}]
    tools = [{"type": CONFIG["web_fetch_tool"], "name": "web_fetch", "max_uses": 3,
              "allowed_domains": src["domains"], "max_content_tokens": 80000}]
    resp, blocks = None, []
    for _ in range(4):  # pause_turn が返った場合は続きを要求する
        resp = claude_messages({"model": CONFIG["claude_model"], "max_tokens": 8000,
                                "system": CHART_EXTRACT_SYSTEM, "messages": messages, "tools": tools})
        blocks += resp.get("content", [])
        if resp.get("stop_reason") != "pause_turn":
            break
        messages = messages + [{"role": "assistant", "content": resp["content"]}]

    for b in blocks:
        c = b.get("content") if b.get("type") == "web_fetch_tool_result" else None
        if isinstance(c, dict) and c.get("type") == "web_fetch_tool_error":
            warn(f"{src['label']}: ページ取得エラー ({c.get('error_code')})")

    final_text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    data = parse_json_lenient(final_text, "{")
    if data.get("error"):
        warn(f"{src['label']}: {data['error']}")
    return {"period": data.get("period"), "published_date": data.get("published_date"),
            "chart_name": data.get("chart_name"), "entries": data.get("entries") or []}


def fetch_apple_music(src: dict) -> dict:
    feed = http_get_json(src["url"]).get("feed", {})
    entries = [{"rank": i + 1, "title": r.get("name", ""), "artist": r.get("artistName", "")}
               for i, r in enumerate(feed.get("results", []))]
    updated = None
    raw = feed.get("updated") or ""
    try:  # 例: "Fri, 20 Nov 2026 12:34:56 +0000" と ISO形式 の両方に対応
        updated = parsedate_to_datetime(raw).astimezone(JST).strftime("%Y-%m-%d")
    except (TypeError, ValueError, IndexError):
        try:
            updated = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(JST).strftime("%Y-%m-%d")
        except ValueError:
            updated = None
    return {"period": f"{updated} 更新" if updated else None, "published_date": updated,
            "chart_name": feed.get("title"), "entries": entries}


def file_updated_at(f: Path) -> datetime:
    """ファイルの最終更新日時。GitHub Actions ではチェックアウト時刻になってしまうため、
    gitの最終コミット日時を優先する(ワークフローは fetch-depth: 0 でチェックアウト)"""
    try:
        r = subprocess.run(["git", "log", "-1", "--format=%cI", "--", f.name],
                           cwd=f.parent, capture_output=True, text=True, timeout=10)
        dirty = subprocess.run(["git", "status", "--porcelain", "--", f.name],
                               cwd=f.parent, capture_output=True, text=True, timeout=10).stdout.strip()
        if r.returncode == 0 and r.stdout.strip() and not dirty:
            return datetime.fromisoformat(r.stdout.strip()).astimezone(JST)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return datetime.fromtimestamp(f.stat().st_mtime, JST)


def read_manual_csvs(today: datetime) -> list[dict]:
    """manual_charts/*.csv を読む。先頭が _ のファイル(テンプレート)は無視"""
    if not CHARTS_DIR.exists():
        CHARTS_DIR.mkdir(parents=True)
        (CHARTS_DIR / "_template.csv").write_text(
            "rank,title,artist\n1,曲名,アーティスト名\n", encoding="utf-8-sig")
        print(f"[info] {CHARTS_DIR} を作成しました(oricon.csv などを置くと集計に入ります)")
    out = []
    for f in sorted(CHARTS_DIR.glob("*.csv")):
        if f.name.startswith("_"):
            continue
        sid = f.stem
        conf = CONFIG["csv_sources"].get(sid, {})
        mtime = file_updated_at(f)
        age = (today - mtime).days
        if age > CONFIG["stale_days"]:
            warn(f"{f.name} は{age}日前の更新のため集計から外しました(最新の順位に更新してください)")
            continue
        entries = []
        with f.open(encoding="utf-8-sig", newline="") as fp:
            for row in csv.DictReader(fp):
                row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
                rank = row.get("rank") or row.get("順位")
                title = row.get("title") or row.get("曲名")
                artist = row.get("artist") or row.get("アーティスト") or row.get("アーティスト名")
                if rank and rank.isdigit() and title:
                    entries.append({"rank": int(rank), "title": title, "artist": artist or ""})
        out.append({"id": sid, "label": conf.get("label", sid),
                    "weight": conf.get("weight", CONFIG["csv_default_weight"]),
                    "max_rank": conf.get("max_rank", max([e["rank"] for e in entries] or [1])),
                    "period": f"手動入力({mtime.strftime('%Y-%m-%d')}更新)",
                    "published_date": mtime.strftime("%Y-%m-%d"), "entries": entries})
    return out

# ---------- YouTube ----------

def yt_search(api_key: str, query: str, published_after: str | None = None,
              order: str = "viewCount", max_results: int = 25) -> list[str]:
    params = {"part": "id", "q": query, "type": "video", "videoCategoryId": "10",
              "regionCode": "JP", "relevanceLanguage": "ja", "order": order,
              "maxResults": max_results, "key": api_key}
    if published_after:
        params["publishedAfter"] = published_after
    data = http_get_json("https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode(params))
    return [it["id"]["videoId"] for it in data.get("items", []) if it.get("id", {}).get("videoId")]


def yt_videos(api_key: str, ids: list[str]) -> list[dict]:
    out = []
    for i in range(0, len(ids), 50):
        params = urllib.parse.urlencode({"part": "snippet,statistics,contentDetails",
                                         "id": ",".join(ids[i:i + 50]), "key": api_key})
        out.extend(http_get_json(f"https://www.googleapis.com/youtube/v3/videos?{params}").get("items", []))
    return out


MV_HINTS = re.compile(r"(MV|M/V|Music\s*Video|ミュージックビデオ|Lyric|リリック|Official|Visualizer)",
                      re.IGNORECASE)
NG_TITLE = re.compile(r"(歌ってみた|踊ってみた|弾いてみた|叩いてみた|reaction|リアクション|切り抜き|耳コピ|"
                      r"cover\s*by|カバー|カラオケ|メドレー|作業用|まとめ|1時間|耐久)", re.IGNORECASE)


def video_record(v: dict) -> dict:
    sn, st = v.get("snippet", {}), v.get("statistics", {})
    published = datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00")).astimezone(JST)
    return {"video_id": v["id"], "video_title": sn.get("title", ""), "channel": sn.get("channelTitle", ""),
            "description": sn.get("description", "")[:500],
            "published_at": published.strftime("%Y-%m-%d"), "published_dt": published,
            "duration_sec": parse_iso_duration(v.get("contentDetails", {}).get("duration", "")),
            "views": int(st.get("viewCount", 0) or 0), "likes": int(st.get("likeCount", 0) or 0),
            "comments": int(st.get("commentCount", 0) or 0),
            "url": f"https://www.youtube.com/watch?v={v['id']}"}


YT_EXTRACT_SYSTEM = """YouTube動画のメタデータから、日本を主な活動拠点とするアーティストの
公式音楽動画(MV / リリックビデオ / ビジュアライザー / 公式ライブ映像)かを判定し、
アーティスト名と曲名を抽出してください。歌ってみた・カバー・転載・切り抜き・ティザーのみ・
メイキング・海外アーティストは false。推測で埋めないこと。
出力はJSON配列のみ: [{"video_id": "...", "is_official_jpop": true/false, "artist": "...", "song": "..."}]"""


def fetch_youtube_discovery(src: dict, api_key: str, now: datetime) -> dict:
    after = (now - timedelta(days=src["lookback_days"])).astimezone(timezone.utc) \
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    ids: list[str] = []
    for q in src["queries"]:
        try:
            ids += yt_search(api_key, q, after)
        except Exception as e:
            warn(f"YouTube検索失敗 '{q}': {e}")
    cands = []
    for v in yt_videos(api_key, list(dict.fromkeys(ids))):
        r = video_record(v)
        if not (src["min_duration_sec"] <= r["duration_sec"] <= src["max_duration_sec"]):
            continue
        if NG_TITLE.search(r["video_title"]) or not MV_HINTS.search(r["video_title"] + r["description"][:200]):
            continue
        days = max((now - r["published_dt"]).total_seconds() / 86400, 0.25)
        eng = (r["likes"] + r["comments"] * 2) / max(r["views"], 1)
        r["momentum"] = math.log10(r["views"] / days + 1) * (1 + min(eng * 20, 1.0))
        cands.append(r)
    cands.sort(key=lambda r: r["momentum"], reverse=True)
    cands = cands[:src["max_candidates"]]
    if not cands:
        return {"period": None, "published_date": now.strftime("%Y-%m-%d"), "entries": []}

    resp = claude_messages({
        "model": CONFIG["claude_model"], "max_tokens": 6000, "system": YT_EXTRACT_SYSTEM,
        "messages": [{"role": "user", "content": json.dumps(
            [{k: c[k] for k in ("video_id", "video_title", "channel", "description")} for c in cands],
            ensure_ascii=False)}]})
    text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    judged = {a["video_id"]: a for a in parse_json_lenient(text, "[") if isinstance(a, dict)}
    entries = []
    for c in cands:
        a = judged.get(c["video_id"])
        if a and a.get("is_official_jpop") and a.get("song"):
            entries.append({"rank": len(entries) + 1, "title": a["song"], "artist": a.get("artist", "")})
    return {"period": f"直近{src['lookback_days']}日に公開されたMV",
            "published_date": now.strftime("%Y-%m-%d"), "entries": entries[:src["max_rank"]]}


def gather_sources(now: datetime, yt_key: str | None) -> list[dict]:
    results = []

    def run(src: dict, fn):
        try:
            print(f"[info] 取得中: {src['label']}")
            r = {**{k: src[k] for k in ("id", "label", "weight", "max_rank")}, **fn()}
            r["entries"] = clean_entries(r["entries"], src["max_rank"])
            pub = r.get("published_date")
            if pub:
                try:
                    age = (now.date() - datetime.strptime(pub, "%Y-%m-%d").date()).days
                    if age > CONFIG["stale_days"]:
                        warn(f"{src['label']} は {pub} 公開で古いため集計から外しました")
                        return
                except ValueError:
                    pass
            if not r["entries"]:
                warn(f"{src['label']}: 順位を取得できませんでした(集計から除外)")
                return
            print(f"[info]   → {len(r['entries'])}曲 / {r.get('period') or '期間不明'}")
            results.append(r)
        except Exception as e:
            warn(f"{src['label']} の取得に失敗しました(集計から除外): {e}")

    for src in CONFIG["web_sources"]:
        run(src, lambda s=src: fetch_chart_with_claude(s))
    am = CONFIG["apple_music"]
    if am.get("enabled"):
        run(am, lambda: fetch_apple_music(am))
    yd = CONFIG["youtube_discovery"]
    if yd.get("enabled") and yt_key:
        run(yd, lambda: fetch_youtube_discovery(yd, yt_key, now))
    for csv_src in read_manual_csvs(now):
        run(csv_src, lambda s=csv_src: {k: s[k] for k in ("period", "published_date", "entries")})
    return results


def clean_entries(entries: list, max_rank: int) -> list[dict]:
    seen, out = set(), []
    for e in entries or []:
        try:
            rank = int(e.get("rank"))
        except (TypeError, ValueError):
            continue
        title = (e.get("title") or "").strip()
        if not title or rank < 1 or rank > max_rank or rank in seen:
            continue
        seen.add(rank)
        out.append({"rank": rank, "title": title, "artist": (e.get("artist") or "").strip()})
    return sorted(out, key=lambda e: e["rank"])

# ============================================================
# 2. 突き合わせ・総合ポイント
# ============================================================

def merge_sources(sources: list[dict]) -> list[dict]:
    """同じ曲をまとめ、ソースごとに weight × (max_rank+1-rank)/max_rank を加算"""
    songs: list[dict] = []
    for src in sorted(sources, key=lambda s: s["weight"], reverse=True):  # 表記は重いソースを優先
        for e in src["entries"]:
            tk, ak = norm_key(e["title"]), norm_key(e["artist"])
            hit = next((s for s in songs if s["tk"] == tk and artist_match(s["ak"], ak)), None)
            if hit is None:
                hit = {"tk": tk, "ak": ak, "title": e["title"], "artist": e["artist"],
                       "ranks": {}, "points": 0.0}
                songs.append(hit)
            if not hit["ak"] and ak:
                hit["ak"], hit["artist"] = ak, e["artist"]
            if src["id"] in hit["ranks"]:
                continue
            hit["ranks"][src["id"]] = e["rank"]
            hit["points"] += src["weight"] * (src["max_rank"] + 1 - e["rank"]) / src["max_rank"]
    for s in songs:
        s["key"] = f"{s['tk']}|{s['ak']}"
        s["points"] = round(s["points"], 3)
    # 同点はより多くのチャートに入っている曲を上に
    songs.sort(key=lambda s: (s["points"], len(s["ranks"])), reverse=True)
    return songs

# ============================================================
# 3. 邦楽判定(Claude、アーティスト単位でキャッシュ)
# ============================================================

CLASSIFY_SYSTEM = """日本の音楽チャートに入った曲のリストです。各アーティストが「邦楽」かを判定してください。
邦楽 = 日本を主な活動拠点とするアーティスト(J-POP、ロック、ヒップホップ、アニソン、ボカロP、
アイドル、演歌など。日本の事務所所属のグローバルグループも含む)。
韓国を拠点とするK-POPグループ(日本人メンバーがいても)・欧米などの海外アーティストは false。
判断できない場合は null。出力はJSON配列のみ:
[{"artist": "入力と同じ表記", "is_jpop": true/false/null}]"""


def classify_jpop(pool: list[dict], cache: dict) -> None:
    todo = sorted({s["artist"] for s in pool if norm_key(s["artist"]) not in cache})
    if todo:
        print(f"[info] 邦楽判定中({len(todo)}アーティスト)...")
        resp = claude_messages({"model": CONFIG["claude_model"], "max_tokens": 4000,
                                "system": CLASSIFY_SYSTEM,
                                "messages": [{"role": "user", "content": json.dumps(
                                    [{"artist": a, "songs": [s["title"] for s in pool if s["artist"] == a]}
                                     for a in todo], ensure_ascii=False)}]})
        text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
        for a in parse_json_lenient(text, "["):
            if isinstance(a, dict) and a.get("artist") and isinstance(a.get("is_jpop"), bool):
                cache[norm_key(a["artist"])] = a["is_jpop"]  # 判断保留は保存せず次回また判定
    for s in pool:
        v = cache.get(norm_key(s["artist"]))
        # 判断不能(null)は日本のチャートに入っている以上、邦楽として残し digest で「要確認」と表示
        s["is_jpop"] = True if v is None else bool(v)
        s["jpop_unsure"] = v is None

# ============================================================
# 4. YouTube公式MVの特定 & Claude一言分析
# ============================================================

def find_mv(song: dict, api_key: str | None) -> None:
    q = f"{song['artist']} {song['title']}"
    song["url"] = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(q)
    song["video_id"] = None
    if not api_key:
        return
    try:
        vids = [video_record(v) for v in yt_videos(api_key, yt_search(api_key, q, order="relevance",
                                                                       max_results=8))]
    except Exception as e:
        warn(f"MV検索失敗 {q}: {e}")
        return
    best, best_score = None, 0
    for v in vids:
        vt, ch = norm_key(v["video_title"]), norm_key(v["channel"])
        if NG_TITLE.search(v["video_title"]) or song["tk"] not in vt:
            continue
        score = 2
        if song["ak"] and (song["ak"] in ch or (ch and ch in song["ak"]) or song["ak"] in vt):
            score += 2
        if MV_HINTS.search(v["video_title"]):
            score += 1
        if v["channel"].endswith("- Topic"):
            score -= 1
        if score > best_score:
            best, best_score = v, score
    if best and best_score >= 3:
        song.update({k: best[k] for k in ("video_id", "url", "video_title", "channel",
                                            "description", "published_at", "views")})


ANALYSIS_SYSTEM = """あなたは邦楽メディア「J-MUSIC TOP10」の編集AIです。
各曲について、どのチャートで何位だったか(=実データ)と、公式MVのメタデータをもとに、
掲載情報を作ってください。

厳守:
- 一言分析は与えられたデータ(チャート順位の組み合わせ、再生数など)に基づいて書く。
  「ストリーミングと有線の両方で上位」「SNS発で浸透」のように数字の裏付けがある切り口にする
- 歌詞は著作物なので一切引用しない
- タイアップはMV説明文に明記がある場合のみ。なければ null
- 確認できないことは推測せず null
- 動画ではオリジナルキャラクター(マイク型の司会「マイクン」、音符型の盛り上げ役「オンプ」)が
  各曲を紹介するので、そのセリフ quick_line も作る。10〜20文字、明るい話し言葉、事実に基づく
  (例:「有線で1位の大躍進！」「配信チャートでも上位だ！」)。歌詞の引用・絵文字は禁止

出力はJSON配列のみ:
[{"key": "入力と同じ", "genre": "J-POP / ロック / ヒップホップ / アニソン / ボカロ / アイドル など",
  "tieup": "タイアップ or null", "keywords": ["2〜4語"],
  "hitokoto": "15〜40文字の一言分析(データに基づく)", "quick_line": "10〜20文字のキャラのセリフ"}]"""


def analyze_top(top: list[dict], source_labels: dict) -> None:
    payload = [{"key": s["key"], "artist": s["artist"], "title": s["title"],
                "charts": {source_labels[k]: f"{v}位" for k, v in s["ranks"].items()},
                "mv_title": s.get("video_title"), "mv_description": s.get("description"),
                "mv_views": s.get("views"), "mv_published": s.get("published_at")} for s in top]
    resp = claude_messages({"model": CONFIG["claude_model"], "max_tokens": 6000, "system": ANALYSIS_SYSTEM,
                            "messages": [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]})
    text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    got = {a["key"]: a for a in parse_json_lenient(text, "[") if isinstance(a, dict) and a.get("key")}
    for s in top:
        a = got.get(s["key"], {})
        s.update({"genre": a.get("genre"), "tieup": a.get("tieup"),
                  "keywords": a.get("keywords") or [], "hitokoto": a.get("hitokoto") or "",
                  "quick_line": a.get("quick_line") or ""})

# ============================================================
# 5. 順位変動
# ============================================================

def attach_movement(top: list[dict], rankings: dict, today_s: str):
    """前回実行との比較: NEW / ↑3 / ↓2 / → / 再"""
    prev_dates = sorted(d for d in rankings if d < today_s)
    prev = rankings[prev_dates[-1]] if prev_dates else []
    ever = {k for d in prev_dates for k in rankings[d]}
    for i, c in enumerate(top):
        k = c["key"]
        if k in prev:
            diff = prev.index(k) - i
            c["move"] = f"↑{diff}" if diff > 0 else (f"↓{-diff}" if diff < 0 else "→")
        elif k in ever:
            c["move"] = "再"
        else:
            c["move"] = "NEW"
        c["times_in_chart"] = sum(1 for d in prev_dates if k in rankings[d]) + 1

# ============================================================
# 6. 投稿文生成
# ============================================================

def fmt_views(n) -> str:
    if n is None:
        return "—"
    return f"{n/10000:.1f}万" if n >= 10000 else f"{n:,}"


def playlist_url(top: list[dict]) -> str | None:
    """1位→10位の順に連続再生するYouTubeのURL(アカウント不要の一時プレイリスト)。
    公式MVが見つからなかった曲は飛ばす"""
    ids = [c["video_id"] for c in top if c.get("video_id")]
    return f"https://www.youtube.com/watch_videos?video_ids={','.join(ids)}" if len(ids) >= 2 else None


LIVE = {"latest_playlist": None}  # 実行中に固定プレイリストを更新できたら、そのURLが入る


def channel_url() -> str | None:
    u = (os.environ.get("YOUTUBE_CHANNEL_URL") or "").strip()
    return u or None


def subscribe_url() -> str | None:
    u = channel_url()
    if not u:
        return None
    return u + ("&" if "?" in u else "?") + "sub_confirmation=1"


def latest_playlist_url() -> str | None:
    """毎回中身を入れ替える固定プレイリスト(URLが変わらない)"""
    if LIVE["latest_playlist"]:
        return LIVE["latest_playlist"]
    pid = (os.environ.get("YOUTUBE_PLAYLIST_ID") or "").strip()
    return f"https://www.youtube.com/playlist?list={pid}" if pid else None


def endpoint_block(head: str = "📺") -> list[str]:
    """SNS投稿の締め: YouTubeチャンネルへ誘導"""
    ch = channel_url()
    if not ch:
        return []
    out = [f"{head} 毎回のランキング動画はYouTubeチャンネルで!", ch]
    if latest_playlist_url():
        out += ["🎧 最新TOP10プレイリスト(毎回更新)", latest_playlist_url()]
    return out


def playlist_missing(top: list[dict]) -> list[int]:
    """連続再生に入らなかった順位(公式MV未特定)"""
    return [i + 1 for i, c in enumerate(top) if not c.get("video_id")]


def playlist_title(top: list[dict]) -> str:
    return f"1位→{len(top)}位 連続再生"


def playlist_note(top: list[dict]) -> str:
    miss = playlist_missing(top)
    return f"(※{'・'.join(map(str, miss))}位は公式MVが見つからなかったため除いています)" if miss else ""


def playlist_block(top: list[dict], head: str = "▶️") -> list[str]:
    """投稿の最後に置く連続再生リンクの行"""
    pl = playlist_url(top)
    if not pl:
        return []
    out = [f"{head} {playlist_title(top)}はこちら", pl]
    note = playlist_note(top)
    if note:
        out.append(note)
    return out


def rank_label(i: int) -> str:
    return {0: "🥇第1位", 1: "🥈第2位", 2: "🥉第3位"}.get(i, f"{i + 1}位")


def podium_order(top: list[dict]) -> list[int]:
    return [i for i in (2, 1, 0) if i < len(top)]


def name(c: dict) -> str:
    return f"{c['artist']}「{c['title']}」" if c.get("artist") else f"「{c['title']}」"


def move_tag(c: dict) -> str:
    m = c.get("move")
    return {"NEW": "🆕NEW", "再": "🔁再"}.get(m, f"(前回比{m})") if m else ""


def chart_line(c: dict, ctx: dict, force: bool = False) -> str:
    """どのチャートに入っているか。show_source_ranks=False なら数だけ"""
    if CONFIG["show_source_ranks"] or force:
        return " / ".join(f"{ctx['labels'][k]} {v}位" for k, v in c["ranks"].items())
    return f"{len(c['ranks'])}/{ctx['n_sources']}チャートにランクイン"


def sources_line(ctx: dict) -> str:
    return "、".join(ctx["labels"].values())


def short_credit(ctx: dict) -> str:
    return f"{ctx['n_sources']}つのチャート({sources_line(ctx)})を独自集計"


def render_x(top, ctx) -> str:
    n, d = len(top), ctx["date_s"]
    lines = [f"◤ 最新 邦楽TOP{n} ◢ {d}", "",
             "複数の公式チャートを独自集計！3位からカウントダウン🧵", "",
             CONFIG["hashtags"], "\n--- ↓2ツイート目以降(スレッドに続ける) ---\n"]
    for i in podium_order(top):
        c = top[i]
        lines += [f"{rank_label(i)} {name(c)} {move_tag(c)}", f"📊 {chart_line(c, ctx)}"]
        if c.get("tieup"):
            lines.append(f"🎬 {c['tieup']}")
        lines += [f"💬 {c['hitokoto']}", c["url"], "\n---\n"]
    if top[3:]:
        lines += [f"続いて4位〜{n}位はこちら👇", ""]
        for i, c in enumerate(top[3:], start=4):
            lines += [f"{i}位 {name(c)} {move_tag(c)}", c["url"]]
        lines.append("\n(長い場合は2ツイートに分割してください)")
    block = playlist_block(top, "🎧")
    if block or endpoint_block():
        lines += ["\n--- 最後のツイート(スレッドの締め) ---\n"]
        if block:
            lines += [f"今回の邦楽TOP{n}を1位から順番にまとめて聴くなら👇", *block[1:], ""]
        if endpoint_block():
            lines += [*endpoint_block(), ""]
        lines.append("気に入った曲があればリポスト&いいねで教えてください🙌")
    return "\n".join(lines)


def render_threads(top, ctx) -> str:
    n = len(top)
    lines = [f"🎧 最新 邦楽TOP{n}({ctx['date_s']})", "3位からカウントダウン!", ""]
    for i in podium_order(top):
        c = top[i]
        lines += [f"{rank_label(i)} {name(c)} {move_tag(c)}", f"　{c['hitokoto']}", f"　{c['url']}", ""]
    if top[3:]:
        lines.append(f"— 4位〜{n}位 —")
        for i, c in enumerate(top[3:], start=4):
            lines.append(f"{i}位 {name(c)} {move_tag(c)} {c['url']}")
        lines.append("")
    block = playlist_block(top, "🎧")
    if block:
        lines += block + [""]
    if endpoint_block():
        lines += endpoint_block() + [""]
    lines.append(f"※{short_credit(ctx)}")
    return "\n".join(lines)


def profile_link_section(top, platform: str) -> list[str]:
    """Instagram/TikTok のプロフィールに置くリンク。
    YouTubeチャンネルが設定されていれば「最初に1回だけ設定」、なければ毎回この回の連続再生URL"""
    ch, pl = channel_url(), playlist_url(top)
    where = ("プロフィール →「プロフィールを編集」→ リンクの「追加」" if platform == "tiktok"
             else "プロフィールを編集 →「リンク」(ストーリーズのリンクスタンプにも使えます)")
    if ch:
        out = ["── プロフィールのリンク欄(最初に1回設定するだけ・毎回の差し替えは不要) ──",
               f"{where} に、YouTubeチャンネルのURLを設定してください。", ch,
               "チャンネルのホームに「" + CONFIG["youtube_playlist_title"] + "」プレイリストを",
               "おすすめとして置いておけば、見に来た人がいつでも最新の1位→10位を連続再生できます。"]
        if latest_playlist_url():
            out += ["(プレイリスト: " + latest_playlist_url() + ")"]
        return out
    if not pl:
        return []
    out = ["── プロフィールのリンク欄に設定するURL(毎回この1本を差し替え) ──",
           "※環境変数 YOUTUBE_CHANNEL_URL を設定すると、チャンネルURLの固定設定に切り替わります",
           f"{where} に貼ってください。", pl]
    if playlist_note(top):
        out.append(playlist_note(top))
    return out


def render_instagram(top, ctx) -> str:
    n, d = len(top), ctx["date_s"]
    out = ["■ Instagramカルーセル原稿", "", "── スライド1(表紙) ──",
           f"最新 邦楽TOP{n}", d, CONFIG["brand"], ""]
    slide = 2
    for i in podium_order(top):
        c = top[i]
        out += [f"── スライド{slide}({rank_label(i)}) ──", f"{rank_label(i)} {move_tag(c)}",
                c["title"], c["artist"], chart_line(c, ctx)]
        if c.get("genre"):
            out.append(f"ジャンル: {c['genre']}")
        if c.get("tieup"):
            out.append(f"タイアップ: {c['tieup']}")
        if c.get("keywords"):
            out.append(f"キーワード: {' / '.join(c['keywords'])}")
        out += [f"注目ポイント: {c['hitokoto']}", ""]
        slide += 1
    if top[3:]:
        out.append(f"── スライド{slide}(4位〜{n}位一覧) ──")
        out += [f"{i}位 {name(c)} {move_tag(c)}" for i, c in enumerate(top[3:], start=4)]
        out.append("")
        slide += 1
    pl = playlist_url(top)
    out += [f"── スライド{slide}(最終) ──",
            "続きはYouTubeチャンネルで!" if channel_url() else
            (f"{playlist_title(top)}はプロフィールのリンクから" if pl else "MVはプロフィールのリンクから"),
            "フォローして最新TOP10をチェック", "",
            "── キャプション ──", f"最新 邦楽TOP{n}({d})", "3位からカウントダウンで発表!", ""]
    out += [f"{i + 1}位 {name(c)}" for i, c in enumerate(top)]
    if channel_url():
        out += ["", f"▶️ 1位→{n}位の連続再生&毎回のランキング動画は、プロフィールのリンク(YouTube)から"]
    elif pl:
        out += ["", f"▶️ {playlist_title(top)}はプロフィールのリンクから"]
    out += ["", f"※{short_credit(ctx)}", "",
            CONFIG["hashtags"] + " #今週の邦楽 #新曲紹介"]
    sec = profile_link_section(top, "instagram")
    if sec:
        out += ["", "(Instagramはキャプション内のURLがタップできないため、リンクはプロフィールに置きます)", *sec]
    return "\n".join(out)


def render_tiktok(top, ctx) -> str:
    """reel.mp4(カウントダウン番組風の動画)に合わせた投稿用の説明とキャプション"""
    n, d = len(top), ctx["date_s"]
    out = ["■ TikTok投稿用", "",
           "動画は reel.mp4(縦型 9:16 / 約55秒)をそのまま投稿してください。", "",
           "── 動画の構成 ──",
           "・オープニング: マイクン・ニャコ・オンプが登場して番組スタート",
           *([f"・{n}位〜4位: テンポよく発表(キャラのひとことリアクション付き)"] if n > 3 else []),
           "・「いよいよTOP3!」→ 3位・2位: ニャコがデータで解説",
           "・ドラムロール「第1位は…」→ 1位: 紙吹雪とファンファーレ",
           "・エンディング: フォローの呼びかけ", "",
           "── 音について ──",
           "動画には控えめな効果音(オリジナル合成音)だけが入っています。",
           "BGMはTikTokアプリの楽曲ライブラリから公式音源を選んで重ねてください(1位の曲がおすすめ)。",
           "BGMを主役にしたい場合は、アプリの音量調整で「オリジナル音源」を下げてください。",
           "MVの映像・音声・ジャケット画像は権利上使わない構成にしています。",
           "※ビジネスアカウントでは商用利用可の音源しか使えない場合があります。", "",
           "── キャプション ──",
           f"最新 邦楽TOP{n}({d})🎧 あなたの推し曲は何位?コメントで教えて!", ""]
    # TikTokはキャプション・コメントのURLがタップできないので、各曲のURLは載せず曲名だけにする
    out += [f"{i + 1}位 {name(c)}" for i, c in enumerate(top)]
    pl = playlist_url(top)
    ch = channel_url()
    if ch:
        out += ["", f"🎧 1位から{n}位まで連続で聴けるのはプロフィールのYouTubeから!"]
    elif pl:
        out += ["", f"🎧 1位から{n}位まで連続で聴けるリンクはプロフィールに置いてます!"]
    out += ["", f"※{short_credit(ctx)}", "", CONFIG["tiktok_hashtags"]]
    if ch or pl:
        out += ["", "── 固定(ピン留め)コメント ──",
                "投稿したら自分でこのコメントを書き、長押し→「固定」してください。",
                "(コメント欄のURLもタップできないため、URLは書かずプロフィールへ誘導します)", "",
                (f"📌 今回のTOP{n}を1位から全部聴くなら、プロフィールのYouTubeへ🎧" if ch else
                 f"📌 今回のTOP{n}、1位から順番に全部聴ける連続再生リンクはプロフィールから🎧"),
                "あなたの1位予想は当たった?👇", ""]
        out += profile_link_section(top, "tiktok")
        out += ["",
                "※プロフィールにタップできるリンクを置けるのは、フォロワー1,000人以上の個人アカウントか、",
                "　登録済みのビジネスアカウントです。ビジネスアカウントは使える楽曲が商用ライブラリに限られます。"]
    return "\n".join(out)


def render_note(top, ctx) -> str:
    n = len(top)
    lines = [f"# 【{ctx['date_s']}】最新 邦楽TOP{n}|{CONFIG['brand']}", "",
             f"{CONFIG['tagline']}です。",
             "複数の公式チャートの順位をポイント化して合算し、海外アーティストを除いた邦楽だけでランキングにしています。"
             "今回は3位からのカウントダウンで発表します。MVは各アーティストの公式チャンネルでお楽しみください。", ""]
    for i in podium_order(top):
        c = top[i]
        lines += [f"## {rank_label(i)} {name(c)} {move_tag(c)}", "",
                  f"- 集計: {chart_line(c, ctx)}(総合 {c['points']}pt)",
                  f"- ランクイン: {c.get('times_in_chart', 1)}回目"]
        if c.get("views") is not None:
            lines.append(f"- MV再生数: {fmt_views(c['views'])}回")
        for label, key in (("ジャンル", "genre"), ("タイアップ", "tieup")):
            if c.get(key):
                lines.append(f"- {label}: {c[key]}")
        if c.get("keywords"):
            lines.append(f"- キーワード: {' / '.join(c['keywords'])}")
        lines += ["", f"**一言分析**: {c['hitokoto']}", "", f"▶️ [公式MVを見る]({c['url']})", ""]
    if top[3:]:
        lines += [f"## 4位〜{n}位", ""]
        for i, c in enumerate(top[3:], start=4):
            lines += [f"**{i}位 {name(c)}** {move_tag(c)} — {c.get('hitokoto', '')}",
                      f"　▶️ [公式MVを見る]({c['url']})", ""]
    pl = playlist_url(top)
    if pl:
        lines += [f"## 🎧 1位から{n}位まで連続で聴く", "",
                  f"今回のTOP{n}の公式MVを、1位から順番に連続再生できます。", "",
                  f"▶️ [{playlist_title(top)}(YouTube)]({pl})", ""]
        if playlist_note(top):
            lines += [playlist_note(top), ""]
    if channel_url():
        lines += ["## 📺 YouTubeチャンネル", "",
                  "毎回のランキングは、キャラクターたちが盛り上げるカウントダウン動画でも公開しています。", "",
                  f"▶️ [{CONFIG['brand']} のYouTubeチャンネル]({channel_url()})", ""]
        if latest_playlist_url():
            lines += [f"🎧 [最新TOP10プレイリスト(毎回更新)]({latest_playlist_url()})", ""]
    lines += ["---", "", "### 集計方法", "",
              "以下のチャートの順位を、チャートごとの重みを付けてポイント化し合算しました。", ""]
    lines += [f"- {s['label']}({s.get('period') or '期間不明'})" for s in ctx["sources"]]
    lines += ["",
              "※各チャートの権利は各運営者に帰属します。本ランキングはそれらを参照した独自集計です。",
              "※本メディアは音源・映像・歌詞を掲載せず、公式チャンネルへのリンクのみ掲載しています。",
              "※一言分析はチャートデータとMVの公開情報に基づくAI分析であり、楽曲の試聴評価ではありません。"]
    return "\n".join(lines)


def fmt_ts(sec: int) -> str:
    return f"{sec // 60}:{sec % 60:02d}"


def youtube_chapters(top) -> list[tuple[int, str]]:
    try:
        from make_video import chapters  # 動画と同じ尺から計算(Pillowが必要)
        return chapters(top)
    except Exception as e:
        warn(f"チャプターを計算できませんでした: {e}")
        return []


def render_youtube(top, ctx) -> str:
    """YouTube本編(youtube.mp4)とショート(reel.mp4)のアップロード用原稿"""
    n, d = len(top), ctx["date_s"]
    first = top[0]
    title = f"【最新】邦楽ランキングTOP{n}|1位は{name(first)}({d})【{CONFIG['brand']}】"
    if len(title) > 100:  # YouTubeのタイトル上限
        title = f"【最新】邦楽ランキングTOP{n}|1位は{first['artist']}({d})"[:100]
    this_pl, latest, ch, sub = playlist_url(top), latest_playlist_url(), channel_url(), subscribe_url()

    desc = [f"{d} 版の最新邦楽ランキングTOP{n}!",
            f"{short_credit(ctx)}し、マイクン・ニャコ・オンプの3人がカウントダウンで発表します。", ""]
    if this_pl:
        desc += [f"▶ この回の1位→{n}位を公式MVで連続再生", this_pl]
        if playlist_note(top):
            desc.append(playlist_note(top))
        desc.append("")
    if latest:
        desc += ["🎧 最新TOP10プレイリスト(毎回更新)", latest, ""]
    if sub:
        desc += ["📺 チャンネル登録はこちら", sub, ""]
    ch_list = youtube_chapters(top)
    if ch_list:
        desc += ["■ チャプター"] + [f"{fmt_ts(t)} {label}" for t, label in ch_list] + [""]
    desc += [f"■ 今回のTOP{n}(公式MV)"]
    for i, c in enumerate(top):
        desc.append(f"{i + 1}位 {name(c)} {move_tag(c)}".rstrip())
        if c.get("video_id"):
            desc.append(c["url"])
    desc += ["", "■ 集計方法",
             "以下のチャートの順位を、チャートごとの重みを付けてポイント化し合算しました。"]
    desc += [f"・{s_['label']}({s_.get('period') or '期間不明'})" for s_ in ctx["sources"]]
    desc += ["",
             "※各チャートの権利は各運営者に帰属します。本ランキングはそれらを参照した独自集計です。",
             "※動画内で楽曲の音源・MV映像・歌詞は使用していません。各曲は公式MVでお楽しみください。",
             "※キャラクターのコメントはチャートデータに基づくAI生成です。", "",
             CONFIG["youtube_hashtags"]]

    tags, total = [], 0
    for t in CONFIG["youtube_tags"] + [c["artist"] for c in top if c.get("artist")] + \
            [c["title"] for c in top[:3]]:
        t = t.replace(",", " ").strip()
        if t and t not in tags and total + len(t) + 1 <= 480:  # タグは合計500文字まで
            tags.append(t)
            total += len(t) + 1

    pin = [f"🎧 この回の1位→{n}位をまとめて聴くならこちら👇"]
    pin += [this_pl] if this_pl else []
    pin += ["", "あなたの推し曲は何位でしたか?コメントで教えてください!"]

    shorts_title = f"最新 邦楽TOP{n}、1位はまさかの…!? #shorts #邦楽ランキング"

    out = ["■ YouTube 本編(youtube.mp4 / 16:9)", "",
           "── タイトル ──", title, "",
           "── 概要欄 ──", *desc, "",
           "── タグ(カンマ区切りでそのまま貼れます) ──", ", ".join(tags), "",
           "── サムネイル ──", "thumbnail.jpg(1280×720)を設定してください。", "",
           "── 固定コメント(投稿後に自分で書き込み、「固定」) ──", *pin, "",
           "── 終了画面(最後の5秒) ──",
           "YouTube Studio の「終了画面」で「チャンネル登録」と「プレイリスト(最新TOP10)」を配置してください。",
           "動画の最後5秒は「チャンネル登録よろしくね!」の画面になっています。", "",
           "",
           "■ YouTube ショート(reel.mp4 / 9:16・約1分)", "",
           "── タイトル ──", shorts_title, "",
           "── 説明 ──",
           f"最新の邦楽TOP{n}をキャラクターたちがカウントダウン!",
           "フル版と1位→10位の連続再生はチャンネルから🎧", "",
           "※投稿画面の「関連動画」に本編を設定すると、ショートから本編へ飛べるリンクが付きます。", "",
           "",
           "■ アップロードの流れ",
           "1. YouTube Studio で youtube.mp4 をアップロードし、タイトル・概要欄・タグを貼り付け、thumbnail.jpg を設定",
           "   (カスタムサムネイルはチャンネルの電話番号確認が必要です)",
           "2. 終了画面を設定して公開 → 固定コメントを書き込んで固定",
           "3. reel.mp4 をショートとして投稿し、関連動画に本編を設定",
           "4. X・Threads・Instagram・TikTok・note の投稿で、YouTubeへ誘導",
           "",
           "※動画には楽曲の音源を入れていません(効果音のみ)。YouTubeでBGMを付ける場合は、",
           "　YouTube Studio のオーディオライブラリの曲を使ってください。市販の楽曲を付けると著作権の申し立て対象になります。"]
    if latest:
        out += ["※最新TOP10プレイリストは、--update-playlist 付きの実行で自動的に入れ替わります。"]
    return "\n".join(out)


def render_playlist(top, ctx) -> str:
    """プロフィールのリンク欄などにそのまま貼れる、連続再生リンクと各曲のリンク"""
    n, pl = len(top), playlist_url(top)
    lines = [f"■ {CONFIG['brand']} {ctx['date_s']} 1位〜{n}位 リンク集", ""]
    if pl:
        lines += [f"▶️ {playlist_title(top)}(1位から順番に自動再生)", pl]
        if playlist_note(top):
            lines.append(playlist_note(top))
    else:
        lines.append("※公式MVが2曲以上見つからなかったため、連続再生リンクは作れませんでした")
    lines += ["", "── 各曲 ──"]
    lines += [f"{i + 1}位 {name(c)}\n{c['url']}" for i, c in enumerate(top)]
    lines += ["", "使い方: Instagram・TikTokのプロフィールのリンク欄や、ストーリーズのリンクスタンプに貼ってください。",
              "YouTubeで開くと、1位から順番に自動で次の曲へ進みます(アカウント不要の一時プレイリストです)。"]
    return "\n".join(lines)


def render_digest(top, ctx) -> str:
    """人間の確認用(各チャートの順位をすべて表示)"""
    lines = [f"📋 {CONFIG['brand']} {ctx['date_s']} 生成完了(TOP{len(top)})", "",
             "■ 集計に使ったチャート"]
    lines += [f"・{s['label']}: {len(s['entries'])}曲 / {s.get('period') or '期間不明'} (重み{s['weight']})"
              for s in ctx["sources"]]
    if ctx.get("excluded"):
        lines += ["", "■ 海外アーティストとして除外: " + "、".join(ctx["excluded"])]
    lines += ["", "■ TOP" + str(len(top))]
    for i, c in enumerate(top):
        unsure = "  ←邦楽か要確認" if c.get("jpop_unsure") else ""
        lines.append(f"{i + 1}位 {move_tag(c)} {name(c)} {c['points']}pt{unsure}")
        lines.append(f"　{chart_line(c, ctx, force=True)}")
        lines.append(f"　{c['url']}" + ("" if c.get("video_id") else "  ←MV未特定(検索リンク)"))
    pl = playlist_url(top)
    if pl:
        lines += ["", f"▶️ {playlist_title(top)}(投稿前に再生して順番を確認): {pl}"]
        if playlist_note(top):
            lines.append("　" + playlist_note(top))
    lines += ["", "各ファイルを確認してコピペ投稿してください:",
              "SNS: x.txt / threads.txt / instagram.txt / tiktok.txt / note.md / playlist.txt",
              "YouTube: youtube.txt(タイトル・概要欄・タグ・固定コメント・ショート用)/ youtube.mp4 / thumbnail.jpg",
              "SNS動画: reel.mp4(縦型9:16・YouTubeショート兼用)/ feed.mp4(4:5)※効果音のみ。BGMは各アプリの公式音源を重ねてください"]
    if LIVE["latest_playlist"]:
        lines += ["", f"🎧 固定プレイリストを更新しました: {LIVE['latest_playlist']}"]
    return "\n".join(lines)

# ============================================================
# 7. Googleドライブ保存
# ============================================================

def copy_to_sync_dir(out_dir: Path, folder: str):
    sync = os.environ.get("GDRIVE_SYNC_DIR")
    if not sync:
        return
    dest = Path(sync) / CONFIG["drive_folder_name"] / folder
    shutil.copytree(out_dir, dest, dirs_exist_ok=True)
    print(f"[info] Googleドライブ同期フォルダに保存: {dest}")


DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]  # このアプリが作ったファイルだけ
YOUTUBE_SCOPES = ["https://www.googleapis.com/auth/youtube"]   # 固定プレイリストの入れ替え用
# Googleの決まりで、ドライブとYouTubeの権限は1回のログインでまとめて要求できない。
# そのためトークンを2つに分ける(YouTubeはチャンネル単位で許可するため、アカウントも別になりうる)
TOKENS = {
    "drive": {"scopes": DRIVE_SCOPES, "file": DATA_DIR / "google_token.json", "env": "GOOGLE_TOKEN_JSON",
              "label": "Googleドライブ", "login": "--drive-login"},
    "youtube": {"scopes": YOUTUBE_SCOPES, "file": DATA_DIR / "youtube_token.json", "env": "YOUTUBE_TOKEN_JSON",
                "label": "YouTube", "login": "--youtube-login"},
}
TOKEN_FILE = TOKENS["drive"]["file"]


def google_login_local(kinds: list[str]) -> None:
    """パソコンで1回だけ実行: ブラウザでGoogleにログインし、トークンを作る(ドライブ用・YouTube用を順番に)"""
    from google_auth_oauthlib.flow import InstalledAppFlow
    cred_file = BASE_DIR / "credentials.json"
    if not cred_file.exists():
        sys.exit(f"{cred_file} がありません。Google Cloud ConsoleでOAuthクライアント(デスクトップアプリ)を"
                 "作成し、JSONを credentials.json という名前でこのスクリプトと同じ場所に置いてください")
    for n, kind in enumerate(kinds, start=1):
        t = TOKENS[kind]
        print()
        print(f"===== ({n}/{len(kinds)}) {t['label']} のログイン =====")
        if kind == "youtube":
            print("ランキングを載せるYouTubeチャンネルのアカウントを選んでください。")
            print("チャンネルを選ぶ画面が出たら、ランキング用のチャンネルを選びます。")
        else:
            print("ファイルを保存したいGoogleドライブのアカウントを選んでください。")
        print("(「このアプリは確認されていません」と出たら「詳細」→「(アプリ名)に移動」で進めます)")
        print("ブラウザが開かない場合は、下に出るURLを command キーを押しながらクリックしてください。")
        creds = InstalledAppFlow.from_client_secrets_file(str(cred_file), t["scopes"]).run_local_server(port=0)
        t["file"].parent.mkdir(parents=True, exist_ok=True)
        t["file"].write_text(creds.to_json(), encoding="utf-8")
        rel = t["file"].relative_to(BASE_DIR)
        print(f"[info] トークンを保存しました: {rel}")
        print(f"       → この中身を GitHub の Secrets「{t['env']}」に登録してください")
        print(f"         (Macなら  pbcopy < {rel}  でコピーできます)")
    print()
    print("※トークンのファイルはGitHubにアップロードしないでください(.gitignore で除外済み)")


def drive_login_local() -> None:  # 互換用
    google_login_local(["drive"])


def load_google_creds(scopes: list[str]):
    """必要な権限に合うトークンを、環境変数(GitHub)→ data/ のファイル(パソコン)の順に読む。失敗時は None"""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    kind = "youtube" if set(scopes) <= set(YOUTUBE_SCOPES) else "drive"
    t = TOKENS[kind]
    env_token = os.environ.get(t["env"])
    try:
        if env_token:
            info = json.loads(env_token)
        elif t["file"].exists():
            info = json.loads(t["file"].read_text(encoding="utf-8"))
        else:
            warn(f"{t['label']}のトークンがありません。パソコンで python music_trend_watch.py {t['login']} を実行し、"
                 f"GitHubの場合は中身を Secrets の {t['env']} に登録してください")
            return None
        granted = set(info.get("scopes") or [])
        if granted and not set(scopes) <= granted:
            warn(f"{t['env']} のトークンには{t['label']}の権限がありません。"
                 f"{t['login']} をやり直し、{t['env']} を更新してください")
            return None
        creds = Credentials.from_authorized_user_info(info, scopes)
        if not creds.valid:
            creds.refresh(Request())
        return creds
    except Exception as e:
        warn(f"{t['label']}のトークンを使えませんでした({e})。{t['login']} をやり直し、{t['env']} を更新してください")
        return None


def update_youtube_playlist(top: list[dict], date_s: str) -> str | None:
    """固定プレイリストの中身を、この回の1位→10位に入れ替える。URLは変わらない。
    YOUTUBE_PLAYLIST_ID が未設定なら新しく作り、IDを表示する(GitHubの Variables に登録して使い回す)"""
    ids = [c["video_id"] for c in top if c.get("video_id")]
    if len(ids) < 2:
        warn("公式MVが2曲未満のため、プレイリストは更新しませんでした")
        return None
    try:
        from googleapiclient.discovery import build
    except ImportError:
        warn("YouTube APIのライブラリがありません: pip install -r requirements.txt")
        return None
    creds = load_google_creds(YOUTUBE_SCOPES)
    if not creds:
        return None
    yt = build("youtube", "v3", credentials=creds)
    title = CONFIG["youtube_playlist_title"]
    desc = (f"{date_s} 更新。複数の公式チャートを独自集計した最新の邦楽TOP{len(top)}を、"
            "1位から順番に公式MVで連続再生できます。毎回のランキング発表に合わせて中身を入れ替えています。")
    pid = (os.environ.get("YOUTUBE_PLAYLIST_ID") or "").strip()
    if not pid:
        r = yt.playlists().insert(part="snippet,status", body={
            "snippet": {"title": title, "description": desc, "defaultLanguage": "ja"},
            "status": {"privacyStatus": "public"}}).execute()
        pid = r["id"]
        print(f"[info] 固定プレイリストを新しく作りました: {pid}")
        print("       次回からも同じプレイリストを使うため、GitHubの Settings → Secrets and variables → "
              f"Actions → Variables に YOUTUBE_PLAYLIST_ID = {pid} を登録してください")
    else:
        yt.playlists().update(part="snippet", body={
            "id": pid, "snippet": {"title": title, "description": desc, "defaultLanguage": "ja"}}).execute()
    # 中身を空にしてから、1位→10位の順に入れ直す
    old, token = [], None
    while True:
        r = yt.playlistItems().list(part="id", playlistId=pid, maxResults=50, pageToken=token).execute()
        old += [it["id"] for it in r.get("items", [])]
        token = r.get("nextPageToken")
        if not token:
            break
    for item_id in old:
        yt.playlistItems().delete(id=item_id).execute()
    for pos, vid in enumerate(ids):
        yt.playlistItems().insert(part="snippet", body={"snippet": {
            "playlistId": pid, "position": pos, "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
    url = f"https://www.youtube.com/playlist?list={pid}"
    print(f"[info] 固定プレイリストを1位→{len(top)}位({len(ids)}曲)に入れ替えました: {url}")
    return url


def upload_with_drive_api(out_dir: Path, folder: str):
    """Google Drive API で「マイドライブ/J-MUSIC TOP10/日付/」にアップロード(同名は上書き)。
    トークンは 環境変数 GOOGLE_TOKEN_JSON(GitHub Actions)→ data/google_token.json(パソコン)の順に探す"""
    try:
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except ImportError:
        warn("Drive APIのライブラリがありません: pip install -r requirements.txt")
        return
    creds = load_google_creds(DRIVE_SCOPES)
    if not creds:
        return
    svc = build("drive", "v3", credentials=creds)

    def find(name_: str, parent: str | None, folder_: bool):
        q = [f"name = '{name_}'", "trashed = false",
             f"'{parent}' in parents" if parent else "'root' in parents"]
        if folder_:
            q.append("mimeType = 'application/vnd.google-apps.folder'")
        r = svc.files().list(q=" and ".join(q), fields="files(id)", spaces="drive").execute()
        return (r.get("files") or [{}])[0].get("id")

    def ensure_folder(name_: str, parent: str | None) -> str:
        fid = find(name_, parent, True)
        if fid:
            return fid
        meta = {"name": name_, "mimeType": "application/vnd.google-apps.folder"}
        if parent:
            meta["parents"] = [parent]
        return svc.files().create(body=meta, fields="id").execute()["id"]

    mimes = {".txt": "text/plain", ".md": "text/markdown", ".json": "application/json", ".mp4": "video/mp4",
             ".jpg": "image/jpeg", ".png": "image/png"}
    root = ensure_folder(CONFIG["drive_folder_name"], None)
    day = ensure_folder(folder, root)
    for f in sorted(out_dir.rglob("*")):
        if not f.is_file():
            continue
        parent = day if f.parent == out_dir else ensure_folder(f.parent.name, day)
        media = MediaFileUpload(str(f), mimetype=mimes.get(f.suffix, "application/octet-stream"),
                                resumable=f.suffix == ".mp4")
        existing = find(f.name, parent, False)
        if existing:
            svc.files().update(fileId=existing, media_body=media).execute()
        else:
            svc.files().create(body={"name": f.name, "parents": [parent]}, media_body=media).execute()
    print(f"[info] Googleドライブにアップロード: マイドライブ/{CONFIG['drive_folder_name']}/{folder}/")

# ============================================================
# 8. デモデータ(--demo用。実在アーティスト・実在チャートの数値ではない架空データ)
# ============================================================

def _e(*rows):
    return [{"rank": r, "title": t, "artist": a} for r, t, a in rows]


DEMO_SOURCES = [
    {"id": "billboard_hot100", "label": "Billboard JAPAN Hot 100", "weight": 3.0, "max_rank": 50,
     "period": "(デモ)2026/09/30 公開", "entries": _e(
        (1, "春雷", "ミナモ"), (2, "ハイウェイ・ブルー", "the KITEs"), (3, "Starlight Code", "POLARIS7"),
        (4, "からっぽの部屋", "ユノ"), (5, "Neon Wave", "LUMINA"), (6, "あかね色の約束", "雨宮ソウタ"),
        (7, "深海メモリー", "kurage"), (8, "祝祭", "サクラバ楽団"), (9, "線路沿い", "東京ノイズ"),
        (10, "まばたき", "ヒナタ"))},
    {"id": "usen_jpop", "label": "週間 USEN HIT J-POPランキング", "weight": 1.5, "max_rank": 25,
     "period": "(デモ)2026年9月18日～9月24日", "entries": _e(
        (1, "からっぽの部屋", "ユノ"), (2, "春雷", "ミナモ"), (3, "祝祭", "サクラバ楽団"),
        (4, "まばたき", "ヒナタ"), (5, "Midnight Convenience", "Lo-Fi Kids"))},
    {"id": "apple_music", "label": "Apple Music 日本 Top Songs", "weight": 1.5, "max_rank": 50,
     "period": "(デモ)2026-10-05 更新", "entries": _e(
        (1, "春雷 (Drama Edit)", "ミナモ"), (2, "からっぽの部屋", "ユノ"),
        (3, "Neon Wave", "LUMINA"), (4, "ハイウェイ・ブルー", "the KITEs"),
        (5, "深海メモリー", "kurage feat. 初音ミク"))},
    {"id": "tiktok", "label": "TikTok 人気楽曲", "weight": 1.5, "max_rank": 20,
     "period": "手動入力(デモ)", "entries": _e(
        (1, "からっぽの部屋", "ユノ"), (2, "Midnight Convenience", "Lo-Fi Kids"),
        (3, "Starlight Code", "POLARIS7"))},
]
DEMO_NOT_JPOP = {"LUMINA"}  # デモ用: 海外グループとして除外される例
DEMO_QUICK = {
    "線路沿い": "ロングヒットで今回も圏内！", "Midnight Convenience": "TikTok発でじわじわ来てる！",
    "あかね色の約束": "アニメ効果で底堅い！", "まばたき": "有線から火がついた新星！",
    "祝祭": "お店で流れてるのはこの曲！", "深海メモリー": "配信でも合算でも安定！",
    "Starlight Code": "ダンス動画で急上昇！",
}
DEMO_TEXT = {
    "春雷": ("J-POP", "ドラマ『夜明けの診療所』主題歌(架空)", ["ドラマ主題歌", "疾走感"],
           "合算チャート1位に加えApple Musicでも首位、全方位で強い"),
    "からっぽの部屋": ("シンガーソングライター", None, ["弾き語り", "TikTok"],
                "有線とTikTokで1位、生活の場とSNSの両方に浸透"),
    "ハイウェイ・ブルー": ("ロック", None, ["ギターロック", "復活作"], "合算2位、配信でも上位で復帰作が好発進"),
    "Starlight Code": ("アイドル", None, ["ダンス", "ファンダム"], "合算3位とTikTok3位、ダンス動画が後押し"),
    "祝祭": ("J-POP", "飲料CMソング(架空)", ["CMソング", "ブラス"], "有線3位、店舗BGMでの露出が厚い"),
    "まばたき": ("J-POP", None, ["新人", "透明感"], "有線4位が先行、合算チャートでも初TOP10"),
    "深海メモリー": ("ボカロ", None, ["ボカロ", "歌い手"], "配信と合算の両方で安定して上位"),
    "Midnight Convenience": ("ヒップホップ", None, ["チル", "夜"], "TikTok2位発、有線でもじわじわ浸透"),
    "あかね色の約束": ("アニソン", "TVアニメ『蒼の旅団』OP(架空)", ["アニメOP"], "合算チャート6位、アニメ放送で底堅い"),
    "線路沿い": ("ロック", None, ["青春"], "合算チャート9位、ロングヒットで圏内を維持"),
}

# ============================================================
# メイン
# ============================================================

def notify_discord(text: str):
    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not url:
        return
    try:
        http_post_json(url, {"content": text[:1900]}, {})
        print("[info] Discordに通知しました")
    except Exception as e:
        warn(f"Discord通知失敗: {e}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="APIキーなしで架空データを使い出力を確認")
    ap.add_argument("--upload-drive", action="store_true", help="Google Drive APIで直接アップロード")
    ap.add_argument("--video", action="store_true",
                    help="動画も生成(reel.mp4・feed.mp4・youtube.mp4・thumbnail.jpg)")
    ap.add_argument("--update-playlist", action="store_true",
                    help="YouTubeの固定プレイリストを、この回の1位→10位に入れ替える")
    ap.add_argument("--google-login", action="store_true",
                    help="(パソコンで1回だけ)ドライブ用→YouTube用の順にログインして、トークンを2つ作る")
    ap.add_argument("--drive-login", action="store_true", help="ドライブ用のトークンだけ作り直す")
    ap.add_argument("--youtube-login", action="store_true", help="YouTube用のトークンだけ作り直す")
    args = ap.parse_args()
    if args.google_login or args.drive_login or args.youtube_login:
        kinds = (["drive"] if args.drive_login else []) + (["youtube"] if args.youtube_login else [])
        google_login_local(kinds or ["drive", "youtube"])
        return

    now = jst_now()
    today_s, date_s = now.strftime("%Y-%m-%d"), now.strftime("%Y/%m/%d")
    out_dir = OUT_DIR / today_s
    if out_dir.exists():  # 同じ日に再実行したら上書き
        shutil.rmtree(out_dir)
    (out_dir / "sources").mkdir(parents=True)

    rankings: dict = load_json(RANKINGS_FILE, {})
    artist_cache: dict = load_json(ARTISTS_FILE, {})
    yt_key = os.environ.get("YOUTUBE_API_KEY")

    if args.demo:
        print("[info] デモモード: 架空データで出力を生成します")
        sources = [{**s, "entries": clean_entries(s["entries"], s["max_rank"])} for s in DEMO_SOURCES]
    else:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            sys.exit("ANTHROPIC_API_KEY が設定されていません(動作確認だけなら --demo を付けてください)")
        if not yt_key:
            warn("YOUTUBE_API_KEY 未設定: MVリンクはYouTube検索リンクで代用し、新着MVの勢いは集計しません")
        sources = gather_sources(now, yt_key)
    if not sources:
        sys.exit("どのチャートも取得できませんでした")
    for s in sources:
        save_json(out_dir / "sources" / f"{s['id']}.json", s)  # 取得した生データ(検証用)

    merged = merge_sources(sources)
    pool = merged[:CONFIG["classify_pool"]]
    if args.demo:
        for s in pool:
            s["is_jpop"] = s["artist"] not in DEMO_NOT_JPOP
    else:
        classify_jpop(pool, artist_cache)
    excluded = [name(s) for s in pool if not s["is_jpop"]]
    top = [s for s in pool if s["is_jpop"]][:CONFIG["top_n"]]
    if not top:
        sys.exit("邦楽の曲が見つかりませんでした")

    labels = {s["id"]: s["label"] for s in sources}
    if args.demo:
        for i, c in enumerate(top):
            g, tie, kw, hito = DEMO_TEXT.get(c["title"], ("J-POP", None, [], "複数チャートで上位"))
            c.update({"genre": g, "tieup": tie, "keywords": kw, "hitokoto": hito,
                      "quick_line": DEMO_QUICK.get(c["title"], ""),
                      "video_id": f"demo{i + 1}", "url": f"https://www.youtube.com/watch?v=demo{i + 1}",
                      "views": 3_000_000 // (i + 1)})
        rankings = {"2026-09-29": [merged[k]["key"] for k in (1, 0, 3, 2, 6, 5, 8)]}
    else:
        print("[info] 公式MVを検索中...")
        for c in top:
            find_mv(c, yt_key)
        print("[info] 一言分析を作成中...")
        analyze_top(top, labels)
    attach_movement(top, rankings, today_s)

    if args.update_playlist:
        if args.demo:
            print("[info] デモモードのため、YouTubeプレイリストは更新しません")
        else:
            try:
                LIVE["latest_playlist"] = update_youtube_playlist(top, date_s)
            except Exception as e:
                warn(f"YouTubeプレイリストの更新に失敗しました(投稿文はこの回の連続再生リンクで作ります): {e}")

    ctx = {"date_s": date_s, "labels": labels, "n_sources": len(sources),
           "sources": sources, "excluded": excluded}
    files = {
        "x.txt": render_x(top, ctx),
        "threads.txt": render_threads(top, ctx),
        "instagram.txt": render_instagram(top, ctx),
        "tiktok.txt": render_tiktok(top, ctx),
        "note.md": render_note(top, ctx),
        "youtube.txt": render_youtube(top, ctx),
        "digest.txt": render_digest(top, ctx),
        "playlist.txt": render_playlist(top, ctx),
    }
    for fname, text in files.items():
        (out_dir / fname).write_text(text, encoding="utf-8")
    save_json(out_dir / "ranking.json",
              [{k: v for k, v in c.items() if k not in ("tk", "ak", "description")} for c in top])
    save_json(out_dir / "meta.json", {"date_s": date_s, "brand": CONFIG["brand"],
                                      "n_sources": len(sources), "credit": f"※{short_credit(ctx)}",
                                      "has_playlist": bool(playlist_url(top)),
                                      "channel_url": channel_url()})
    print(f"[info] 出力: {out_dir}")

    if args.video:
        print("[info] 動画を生成中...")
        from make_video import make_videos  # Pillow と ffmpeg が必要
        make_videos(out_dir)

    if not args.demo:
        rankings[today_s] = [c["key"] for c in top]
        cutoff = (now - timedelta(days=183)).strftime("%Y-%m-%d")  # 半年より古い履歴は削除
        save_json(RANKINGS_FILE, {d: v for d, v in rankings.items() if d >= cutoff})
        save_json(ARTISTS_FILE, artist_cache)

    copy_to_sync_dir(out_dir, today_s)
    if args.upload_drive:
        try:
            upload_with_drive_api(out_dir, today_s)
        except Exception as e:
            warn(f"Googleドライブへのアップロードに失敗: {e}")

    notify_discord(files["digest.txt"])
    print("\n" + files["digest.txt"])


if __name__ == "__main__":
    main()
