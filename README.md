# J-MUSIC TOP10

複数の公式チャートを独自に集計して、最新の邦楽TOP10を作るツールです。
GitHub Actions のボタンで実行すると、次の3つを自動で用意します。

- 各SNS用の投稿文
- 縦型動画とフィード用動画
- Googleドライブへの保存

## できること

| 生成物 | 内容 |
|---|---|
| `x.txt` / `threads.txt` / `instagram.txt` / `note.md` | コピペ用の投稿文(3位からカウントダウン) |
| `tiktok.txt` | TikTok用の台本(尺・テロップ)とキャプション |
| `reel.mp4` | 1080×1920 縦型動画(TikTok / リール / YouTubeショート)・約56秒 |
| `feed.mp4` | 1080×1350 フィード用動画(Instagram / X)・約56秒 |
| `youtube.mp4` | 1920×1080 YouTube本編(横長。左に順位、右にキャラクター)・約56秒 |
| `thumbnail.jpg` | 1280×720 YouTube用サムネイル(1位の曲名+キャラクター) |
| `youtube.txt` | YouTubeのタイトル・概要欄(チャプター付き)・タグ・固定コメント・ショート用の文面・アップロード手順 |
| `playlist.txt` | 1位→10位の連続再生リンクと各曲のリンク(プロフィール欄に貼る用) |
| `digest.txt` | 確認用(各チャートの順位・除外した曲など) |
| `sources/*.json` | 各チャートから取得した生データ(検証用) |

## 動画の演出(音楽カウントダウン番組風)

オリジナルキャラクター3人が進行役になって、カウントダウンを盛り上げます。

| キャラ | 見た目 | 性格・役割 | 口癖 |
|---|---|---|---|
| マイクン | マイク型(ピンク)。とがった前髪・金の蝶ネクタイ・太眉 | 熱血司会。順位を発表する | 「〜だぜ!」 |
| ニャコ | レコード×猫(水色)。猫耳・ひげ・しっぽ・丸メガネ | クールなデータ解説役。3位〜1位を分析 | 「〜にゃ」 |
| オンプ | 音符型(黄色)。リボン・キラキラの目 | 天然ハイテンションのリアクション担当 | 「〜っ!」 |

構成は次の流れです(10曲の場合)。

1. オープニング: キャラが登場し、番組ロゴが出る
2. 10位〜4位: 1曲2.4秒でテンポよく発表。キャラのひとことリアクションが付く
3. 「いよいよTOP3!」
4. 3位・2位: メダル色の順位と、ニャコによる解説
5. ドラムロール「第1位は…」
6. 1位: フラッシュ、紙吹雪、ファンファーレ
7. エンディング: フォローの呼びかけ

キャラのセリフは、ランキング集計のときにClaudeがチャートの実データをもとに作ります。
歌詞の引用は禁止しています。

音は、スクリプトがその場で合成したオリジナルの効果音だけです(ワイプ音、ドラムロール、ファンファーレなど)。
BGMは各アプリの楽曲ライブラリから公式音源を重ねてください。効果音が要らない場合は `python make_video.py outputs/日付 --no-sfx` で作り直せます。
MVの映像・音声・ジャケット画像は、権利の都合で使っていません。

### キャラクターだけを画像で書き出す

```
python make_video.py characters --characters                  # characters/ に背景透過PNGを15枚
python make_video.py characters --characters --char-size 2000  # もっと大きく
```

ファイル名は `キャラ_ポーズ.png` です。キャラは mic(マイクン)/ reco(ニャコ)/ onpu(オンプ)、
ポーズは次の9種類です。

| ポーズ | 内容 |
|---|---|
| normal / talk / cheer / smile / wave | 通常 / 話す / バンザイ / にっこり / 手を上げる |
| gekiga / gekiga_shout | 劇画顔(太い眉・三白眼・縦線・汗・食いしばり)/ 劇画顔で叫ぶ |
| dere / dere_cheer | デレ顔(ハートの目・赤面・ωの口)/ デレ顔でバンザイ |

動画の中では、表情が次の場面で切り替わります。

- 「いよいよTOP3!」で「ドキドキ…!」と言うとき、オンプが劇画顔になる
- ドラムロールでは全員が劇画顔になり、集中線と、3人の劇画顔アップのカットインが入る
- 1位発表の瞬間は全員デレ顔になり、「おめでとう〜!」でオンプがもう一度デレる

## SNSの行き先はYouTubeチャンネル

1回の実行で、SNS用(X・Threads・Instagram・TikTok・note)とYouTube用の文面・動画がまとめて出ます。
どのSNS投稿も、最後はYouTubeチャンネルへ誘導します。

| 設定(GitHubの Settings → Secrets and variables → Actions → **Variables**) | 内容 |
|---|---|
| `YOUTUBE_CHANNEL_URL` | チャンネルのURL(例: `https://www.youtube.com/@xxxx`)。各SNSの締めとプロフィールのリンクに使う |
| `YOUTUBE_PLAYLIST_ID` | 毎回中身を入れ替える固定プレイリストのID。未設定で「プレイリストを入れ替える」を実行すると自動で作られ、IDがログに出るので登録する |

- InstagramとTikTokのプロフィールのリンクは、YouTubeチャンネルのURLを**最初に1回設定するだけ**で、毎回の差し替えは不要です。
- 固定プレイリスト「最新 邦楽TOP10【毎回更新】」は、実行するたびに1位→10位の順に自動で入れ替わります(URLは変わりません)。チャンネルのホームに置いておくと、SNSから来た人がいつでも最新回を連続再生できます。
- 動画そのもののアップロードは手作業です(`youtube.txt` の手順どおり)。YouTube APIでのアップロードは、Googleの審査を通っていないアプリだと「非公開」に固定されるためです。

### YouTubeの権限を追加する(初回だけ・パソコンで作業)

Googleの決まりで、ドライブとYouTubeの権限は1回のログインでまとめて許可できません。
そのため、ログインを2回に分けて、トークンを2つ作ります。

1. Google Cloud Console の同じプロジェクトで「YouTube Data API v3」を有効にする(MV検索用にすでに有効なら不要)
2. パソコンで `python3 music_trend_watch.py --google-login` を実行する
   - 1回目のブラウザ: Googleドライブのアカウントで許可 → `data/google_token.json`
   - 2回目のブラウザ: ランキング用YouTubeチャンネルを選んで許可 → `data/youtube_token.json`
   - 「このアプリは確認されていません」と出たら「詳細」→「(アプリ名)に移動」
3. GitHubの Secrets に、それぞれの中身を登録する

| Secret名 | 中身 | Macでのコピー方法 |
|---|---|---|
| `GOOGLE_TOKEN_JSON` | `data/google_token.json` | `pbcopy < data/google_token.json` |
| `YOUTUBE_TOKEN_JSON` | `data/youtube_token.json` | `pbcopy < data/youtube_token.json` |

片方だけ作り直すときは `--drive-login` または `--youtube-login` を使います。

IntelチップのMacで `pip install` が「Failed building wheel for cryptography」で失敗する場合は、
`python3 -m pip install --only-binary=cryptography -r requirements.txt` で入れてください。

## 1位→10位の連続再生リンク

どの投稿文にも、最後に「1位→10位 連続再生」のYouTubeリンクが入ります。
開くと1位の公式MVから順番に、自動で次の曲へ進みます。

- アカウント不要のYouTubeの一時プレイリストで、`watch_videos?video_ids=` という仕組みを使っています。
- 公式MVが見つからなかった曲は飛ばし、その旨を注記します。
- 公式MVを特定するには `YOUTUBE_API_KEY` が必要です。

| 投稿先 | リンクの置き場所 |
|---|---|
| X | スレッドの最後のツイート |
| Threads / note | 本文の最後 |
| Instagram | キャプション内のURLはタップできないため、`playlist.txt` のURLをプロフィールのリンク欄かストーリーズのリンクスタンプに設定 |
| TikTok | キャプションにもコメントにもタップできるURLは置けません(ピン留めしても同じ)。各曲のURLは載せず、連続再生リンク1本だけをプロフィールのリンク欄に置きます。`tiktok.txt` の「固定コメント」でプロフィールへ誘導します |
| 動画 | エンディングで「1位→10位の連続再生はプロフィールから」と案内 |

## 集計に使うデータ

| データ | 取得方法 |
|---|---|
| Billboard JAPAN Hot 100 | Claude API の web_fetch で公式ページを読み取り |
| Billboard JAPAN Top User Generated Songs | 同上 |
| 週間 USEN HIT J-POPランキング | 同上 |
| Apple Music 日本 Top Songs | Apple公式のJSONフィード |
| YouTube 新着MVの勢い | YouTube Data API |
| オリコン・TikTok・LINE MUSIC・Spotify | `manual_charts/` に置いたCSV(手入力) |

各チャートの重み、使う順位の範囲、投稿文に各チャートの順位を載せるかどうかは、
`music_trend_watch.py` の先頭にある `CONFIG` で変えられます。

## 初回セットアップ

### 1. リポジトリにファイルを置く

このフォルダ一式をGitHubのリポジトリ(非公開推奨)にアップロードします。

### 2. Secrets を登録する

リポジトリの「Settings → Secrets and variables → Actions → New repository secret」で登録します。

| 名前 | 必須 | 内容 |
|---|---|---|
| `ANTHROPIC_API_KEY` | ✅ | Claude APIキー |
| `YOUTUBE_API_KEY` | 推奨 | YouTube Data API v3 のキー(MVリンク・再生数用) |
| `GOOGLE_TOKEN_JSON` | ドライブ保存に必要 | 下の手順3で作るトークン |
| `DISCORD_WEBHOOK_URL` | 任意 | 完了通知を送りたい場合 |

### 3. Googleドライブの準備(初回だけ、パソコンで作業)

1. [Google Cloud Console](https://console.cloud.google.com/) でプロジェクトを作り、「Google Drive API」を有効にします。
2. 「OAuth同意画面」を作成します。
3. 公開ステータスを **「本番環境」** にします。
   - 「テスト」のままだと、7日でトークンが切れて保存できなくなります。
   - 使う権限は「このアプリが作ったファイルのみ」(drive.file)なので、Googleの審査は不要です。
4. 「認証情報 → OAuthクライアントID → デスクトップアプリ」を作成します。
5. JSONをダウンロードし、`credentials.json` という名前でスクリプトと同じフォルダに置きます。
6. パソコンで次を実行し、ブラウザでGoogleにログインします。
   ```
   pip install -r requirements.txt
   python music_trend_watch.py --drive-login
   ```
7. 作成された `data/google_token.json` の中身を丸ごとコピーし、Secrets の `GOOGLE_TOKEN_JSON` に登録します。

> ⚠️ `credentials.json` と `data/google_token.json` は絶対にコミットしないでください(`.gitignore` で除外済み)。

保存先は「マイドライブ / J-MUSIC TOP10 / 日付 /」です。

## 実行のしかた

1. GitHubのリポジトリで「Actions」タブを開きます。
2. 「J-MUSIC TOP10」を選んで「Run workflow」を押します。スマホのブラウザからも操作できます。
3. 次のオプションを選べます。
   - 動画を作るか
   - ドライブに保存するか
   - デモで試すか
4. 数分で完了します。生成物はGoogleドライブのほか、実行結果ページの「Artifacts」からも30日間ダウンロードできます。

最初は「デモで試す」にチェックを入れて実行してください。APIキーなしで動作と動画の見た目を確認できます。

前回の順位(`data/rankings.json`)は、実行のたびにリポジトリへ自動で書き戻されます。
次回の実行では、これをもとに前回比(NEW / ↑ / ↓)を付けます。

## オリコン・TikTokなどを手入力で加える

`manual_charts/` に、次のような名前のCSVを置くと集計に入ります。

- `oricon.csv`
- `tiktok.csv`
- `line_music.csv`
- `spotify.csv`

GitHubの画面上で直接作成・編集できます。

```
rank,title,artist
1,曲名,アーティスト名
2,曲名,アーティスト名
```

- 最後に更新(コミット)してから21日を過ぎたCSVは、自動で集計から外れます。
- 先頭が `_` のファイル(例: `_template.csv`)は無視されます。

## パソコンで動かす場合

```
pip install -r requirements.txt
# 環境変数 ANTHROPIC_API_KEY などを設定してから
python music_trend_watch.py --video                 # 動画も作る
python music_trend_watch.py --video --upload-drive  # Drive APIで保存
python music_trend_watch.py --demo --video          # APIキーなしで試す
```

パソコン版Googleドライブを使っている場合は、`--upload-drive` の代わりに環境変数を設定する方法もあります。
`GDRIVE_SYNC_DIR` に同期フォルダ(例: `G:/マイドライブ`)を設定すると、そこへコピーされます。

動画だけ作り直す場合は、次のように実行します。
`python make_video.py outputs/2026-10-06`

## 注意

各チャートの順位データの権利は、各運営者に帰属します。
このツールは、それらを参照して独自に集計する前提で作っています。
そのため、投稿文には各チャートの順位を載せない設定(`show_source_ranks: False`)を既定にしています。
収益化するメディアとして運営する場合は、各社の利用条件を確認してください。
