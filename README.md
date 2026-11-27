# テス勉ヘルプ板

定期テスト前に、高校生どうしでわからない問題を聞き合える掲示板です（Flask + Azure App Service + Table Storage + Blob Storage）。要件定義は [requirements.md](requirements.md) にあります。

> **このリポジトリは公開（Public）です。** 接続文字列・SAS トークン・発行プロファイル・秘密鍵は絶対にコミットしないでください。設定はすべて App Service の「環境変数」か GitHub の Secrets に入れます。

## ファイル構成

| ファイル | 内容 |
| --- | --- |
| `app.py` | Flask アプリ本体（ページ・投稿・CSRF対策・セキュリティヘッダー） |
| `storage.py` | 保存先。接続文字列があれば Table/Blob Storage、なければメモリ（お試しモード） |
| `safety.py` | 連絡先の自動マスク、言葉のチェック、写真の位置情報削除 |
| `templates/` `static/` | 画面（HTML・CSS・JavaScript）と画像 |
| `tests/` | 自動テスト（GitHub Actions でも実行） |
| `.github/workflows/deploy.yml` | main に push → テスト → App Service に公開 |

## 手元で動かす

```bash
python -m venv .venv
source .venv/bin/activate          # Windows は .venv\Scripts\activate
pip install -r requirements.txt
python app.py                      # http://127.0.0.1:5000
```

接続文字列を設定しないと「お試しモード」で動きます（サンプルの質問が3件入り、再起動すると消えます）。

## Azure に公開する手順

点数のために、**上から順にやれば途中で時間切れになってもそこまでのレベルが公開された状態**になるようにしています。

### 1. GitHub に Public リポジトリを作って push

GitHub で `tesuben-board` という **Public** リポジトリを作り（README などは追加しない）、このフォルダで次を実行します。

```bash
git init
git add .
git commit -m "テス勉ヘルプ板を作成"
git branch -M main
git remote add origin https://github.com/<GitHubのユーザー名>/tesuben-board.git
git push -u origin main
```

この時点では Actions の deploy が失敗しますが、手順 3 のあとに再実行するので大丈夫です。

### 2. App Service を作る（必須2・発展5）

Azure ポータル →「App Service」→「作成」→「Web アプリ」

| 項目 | 値 |
| --- | --- |
| 名前 | 世界でひとつの名前（例：`tesuben-<自分の名前>`） |
| 公開 | コード |
| ランタイム スタック | **Python 3.12** |
| オペレーティング システム | Linux |
| 地域 | 使える地域（エラーが出たら別の地域にする） |
| 価格プラン | **Free F1** |
| 「デプロイ」タブ | 継続的デプロイは **無効** のまま（このリポジトリに自分のワークフローがあるため）。「基本認証」があれば **有効化** |

作成できたら、App Service の画面で次を設定します。

1. **設定 → 構成 → 全般設定**
   - 「SCM 基本認証の発行資格情報」を **オン**（発行プロファイルのダウンロードに必要）
   - スタートアップ コマンド：`gunicorn --bind=0.0.0.0 --timeout 600 app:app`
   - 保存
2. **設定 → 環境変数 → アプリ設定** に追加して「適用」

   | 名前 | 値 |
   | --- | --- |
   | `SCM_DO_BUILD_DURING_DEPLOYMENT` | `true` |
   | `FLASK_SECRET_KEY` | ランダムな長い文字列（`python -c "import secrets; print(secrets.token_hex(32))"` で作る） |

### 3. GitHub Actions で自動公開する（発展4）

1. App Service の「概要」→「発行プロファイルのダウンロード」
2. GitHub のリポジトリ → **Settings → Secrets and variables → Actions**
   - **Secrets** タブ →「New repository secret」→ 名前 `AZURE_WEBAPP_PUBLISH_PROFILE`、値にダウンロードしたファイルの中身を全部貼る
   - **Variables** タブ →「New repository variable」→ 名前 `AZURE_WEBAPP_NAME`、値に App Service の名前
3. **ダウンロードした発行プロファイルのファイルは削除する**（リポジトリのフォルダに置かない）
4. GitHub の **Actions** タブ → 失敗していた実行を「Re-run all jobs」（または何かを push）
5. 緑になったら App Service の「既定のドメイン」を開く。黄色い「お試しモード」の帯が出ていれば公開成功

### 4. 投稿を Table Storage に保存する（発展6・7）

1. Azure ポータル →「ストレージ アカウント」→「作成」（パフォーマンス：Standard、冗長性：LRS）
2. 作成したストレージ アカウント → **セキュリティとネットワーク → アクセス キー** →「接続文字列」を表示してコピー
3. App Service → **環境変数** に `AZURE_STORAGE_CONNECTION_STRING` を追加して、コピーした接続文字列を貼り「適用」
4. サイトを開き直すと「お試しモード」の帯が消えます。質問を投稿すると、ストレージの **テーブル** に `posts`・`answers`、**コンテナー** に `uploads`（写真）が自動で作られます

※ 帯に「接続できなかった」と出る場合は、接続文字列のコピーミスです。

### 5. ヘッダー画像を Blob Storage から表示する（発展3）

`static/hero.png` を Blob Storage に置き、その URL を使うように切りかえます。

**方法A：公開コンテナー（授業の手順どおり）**

1. ストレージ アカウント → **設定 → 構成** →「BLOB 匿名アクセスを許可する」を **有効** → 保存
2. **データ ストレージ → コンテナー** →「＋コンテナー」→ 名前 `site`、匿名アクセス レベル「BLOB（BLOB 専用の匿名読み取りアクセス）」
3. `site` に `static/hero.png` をアップロード → アップロードした BLOB を開いて **URL** をコピー
4. App Service → **環境変数** に `HERO_IMAGE_URL` = コピーした URL（`https://<アカウント名>.blob.core.windows.net/site/hero.png`）

**方法B：匿名アクセスを有効にできないとき**

1. `uploads` コンテナーに `hero.png` をアップロード。そのとき「詳細」→「BLOB フォルダーへのアップロード」に `site` と入れる
2. App Service → **環境変数** に `HERO_IMAGE_URL` = `/media/site/hero.png`

トップページの画像を右クリック →「画像アドレスをコピー」で、Blob から読まれていることを確認できます。

### 6. 提出前の確認

- [ ] サイトが開ける（URL を requirements.md に記入）
- [ ] 「お試しモード」の帯が出ていない（Table Storage に保存されている）
- [ ] 質問・写真付き質問・回答・わかった！・解決済みが動く
- [ ] ヘッダー画像の URL が Blob Storage になっている
- [ ] Actions が緑になっている
- [ ] GitHub 上のファイルに接続文字列・発行プロファイルが入っていない

## うまくいかないとき

| 症状 | 確認すること |
| --- | --- |
| サイトが「Application Error」 | App Service →「ログ ストリーム」でエラーを見る。スタートアップ コマンドと `SCM_DO_BUILD_DURING_DEPLOYMENT=true` を確認 |
| Actions の deploy が 401 で失敗 | SCM 基本認証がオンか確認し、発行プロファイルをダウンロードし直して Secret を更新 |
| Actions が「app-name」のエラー | Variables に `AZURE_WEBAPP_NAME` を入れたか確認 |
| 作成時に `RequestDisallowedByAzure` | 学生向けサブスクリプションで使えない地域。別の地域を選ぶ |
| 投稿すると「ページの有効期限が切れました」 | ページを再読み込みしてから送信。続く場合は `FLASK_SECRET_KEY` を設定 |

## 安全対策のまとめ

- 連絡先（電話番号・メール・LINE ID・SNSの@ID）を自動で伏せる
- 写真は開き直して保存し直すことで、位置情報などの EXIF を消す。画像でないファイルは受け付けない
- 投稿された写真のコンテナーは非公開。アプリが読み出して表示するので SAS トークンは不要
- フォームに CSRF トークン、レスポンスに CSP などのセキュリティヘッダー
- 投稿内容はすべて HTML エスケープして表示
