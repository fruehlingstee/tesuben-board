"""テス勉ヘルプ板 — 定期テスト前に高校生どうしで教え合う掲示板（Flask）"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timezone
from urllib.parse import urlparse

from flask import (Flask, Response, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.middleware.proxy_fix import ProxyFix

from safety import ImageError, clean_image, find_ng_word, mask_personal_info
from storage import VISIBLE_DAYS, MemoryStore, create_store

SUBJECTS = {
    "国語": "kokugo",
    "数学": "sugaku",
    "英語": "eigo",
    "理科": "rika",
    "社会": "shakai",
    "情報": "joho",
    "その他": "sonota",
}
GRADES = ["高1", "高2", "高3"]
DEFAULT_NICKNAME = "ななしの高校生"
MAX_IMAGE_BYTES = 5 * 1024 * 1024
POST_ID_RE = re.compile(r"^\d{13}-[0-9a-f]{8}$")
MEDIA_NAME_RE = re.compile(r"^[A-Za-z0-9_\-]+(?:/[A-Za-z0-9_\-]+)*\.(?:jpg|jpeg|png|gif|webp)$")

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

CONNECTION_STRING = os.environ.get("AZURE_STORAGE_CONNECTION_STRING", "").strip()
ON_AZURE = bool(os.environ.get("WEBSITE_SITE_NAME"))


def _secret_key() -> str:
    key = os.environ.get("FLASK_SECRET_KEY", "").strip()
    if key:
        return key
    if CONNECTION_STRING:
        # 設定し忘れても、複数プロセスで同じ鍵になるよう接続文字列から作る
        return hashlib.sha256(("tesuben-board:" + CONNECTION_STRING).encode()).hexdigest()
    return secrets.token_hex(32)


app.config.update(
    SECRET_KEY=_secret_key(),
    MAX_CONTENT_LENGTH=MAX_IMAGE_BYTES + 512 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=ON_AZURE,
)

STORE_ERROR = ""
try:
    store = create_store(CONNECTION_STRING or None)
except Exception as exc:  # 接続文字列の間違いなど。サイトは止めずにお試しモードで動かす
    app.logger.exception("Azure Storage に接続できませんでした")
    STORE_ERROR = type(exc).__name__
    store = MemoryStore()


def _hero_image_url() -> str:
    url = os.environ.get("HERO_IMAGE_URL", "").strip()
    if url.startswith("https://") or url.startswith("/media/"):
        return url
    return ""


HERO_IMAGE_URL = _hero_image_url()


# ---------------------------------------------------------------- 共通処理

def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


@app.before_request
def check_csrf() -> None:
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        if not sent or not hmac.compare_digest(sent, session.get("csrf", "")):
            abort(400, description="ページの有効期限が切れました。ページを再読み込みしてから、もう一度送信してください。")


@app.after_request
def security_headers(resp: Response) -> Response:
    img_src = ["'self'", "data:", "blob:", "https://*.blob.core.windows.net"]
    if HERO_IMAGE_URL.startswith("https://"):
        parsed = urlparse(HERO_IMAGE_URL)
        img_src.append(f"{parsed.scheme}://{parsed.netloc}")
    resp.headers["Content-Security-Policy"] = "; ".join([
        "default-src 'self'",
        f"img-src {' '.join(img_src)}",
        "style-src 'self' https://fonts.googleapis.com",
        "font-src https://fonts.gstatic.com",
        "script-src 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "base-uri 'none'",
    ])
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "same-origin"
    return resp


@app.context_processor
def inject_globals() -> dict:
    return {
        "csrf_token": csrf_token,
        "SUBJECTS": SUBJECTS,
        "GRADES": GRADES,
        "store_mode": store.mode,
        "store_error": STORE_ERROR,
        "hero_image_url": HERO_IMAGE_URL,
        "visible_days": VISIBLE_DAYS,
    }


@app.template_filter("ago")
def ago(iso: str) -> str:
    try:
        then = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return ""
    sec = int((datetime.now(timezone.utc) - then).total_seconds())
    if sec < 60:
        return "たった今"
    if sec < 3600:
        return f"{sec // 60}分前"
    if sec < 86400:
        return f"{sec // 3600}時間前"
    return f"{sec // 86400}日前"


def _remember(key: str, value: str, limit: int) -> None:
    items = [v for v in session.get(key, []) if v != value]
    items.append(value)
    session[key] = items[-limit:]


def _clean_text(value: str, label: str, max_len: int, required: bool, errors: dict,
                notices: list[str]) -> str:
    value = (value or "").strip().replace("\r\n", "\n")
    if not value:
        if required:
            errors[label] = f"{label}を入力してください。"
        return ""
    if len(value) > max_len:
        errors[label] = f"{label}は{max_len}文字以内にしてください（今は{len(value)}文字）。"
        return value
    if find_ng_word(value):
        errors[label] = f"{label}に相手を傷つける言葉が含まれています。言い方を変えてください。"
        return value
    masked, found = mask_personal_info(value)
    notices.extend(found)
    return masked


def _valid_post_id(post_id: str) -> str:
    if not POST_ID_RE.match(post_id):
        abort(404)
    return post_id


# ---------------------------------------------------------------- ページ

@app.get("/")
def index():
    subject = request.args.get("subject", "")
    grade = request.args.get("grade", "")
    subject = subject if subject in SUBJECTS else ""
    grade = grade if grade in GRADES else ""
    posts = store.list_posts(subject or None, grade or None)
    return render_template("index.html", posts=posts, subject=subject, grade=grade)


@app.route("/new", methods=["GET", "POST"])
def new_post():
    form = {"nickname": "", "grade": "", "subject": request.args.get("subject", ""),
            "title": "", "body": ""}
    errors: dict[str, str] = {}
    if request.method == "POST":
        notices: list[str] = []
        form = {k: request.form.get(k, "") for k in form}
        nickname = _clean_text(form["nickname"], "ニックネーム", 20, False, errors, notices)
        title = _clean_text(form["title"], "タイトル", 60, True, errors, notices)
        body = _clean_text(form["body"], "質問の内容", 2000, True, errors, notices)
        if form["grade"] not in GRADES:
            errors["学年"] = "学年を選んでください。"
        if form["subject"] not in SUBJECTS:
            errors["教科"] = "教科を選んでください。"

        image_name = ""
        upload = request.files.get("image")
        if upload and upload.filename and not errors:
            data = upload.read(MAX_IMAGE_BYTES + 1)
            if len(data) > MAX_IMAGE_BYTES:
                errors["画像"] = "画像は5MB以内にしてください。"
            else:
                try:
                    cleaned, ext, ctype = clean_image(data)
                    image_name = store.save_image(cleaned, ext, ctype)
                except ImageError as exc:
                    errors["画像"] = str(exc)

        if not errors:
            post_id = store.create_post({
                "nickname": nickname or DEFAULT_NICKNAME,
                "grade": form["grade"],
                "subject": form["subject"],
                "title": title,
                "body": body,
                "image": image_name,
            })
            _remember("mine", post_id, 20)
            if notices:
                flash("個人情報を守るため、" + "・".join(dict.fromkeys(notices)) + "らしき部分を「＊＊＊」に置きかえました。", "notice")
            flash("質問を投稿しました。", "done")
            return redirect(url_for("post_detail", post_id=post_id))
    status = 400 if errors else 200
    return render_template("new.html", form=form, errors=errors), status


@app.get("/posts/<post_id>")
def post_detail(post_id: str):
    post = store.get_post(_valid_post_id(post_id))
    if post is None:
        abort(404)
    answers = store.list_answers(post_id)
    return render_template(
        "post.html",
        post=post,
        answers=answers,
        is_mine=post_id in session.get("mine", []),
        already_helped=post_id in session.get("helped", []),
        form={"nickname": "", "body": ""},
        errors={},
    )


@app.post("/posts/<post_id>/answers")
def add_answer(post_id: str):
    post = store.get_post(_valid_post_id(post_id))
    if post is None:
        abort(404)
    errors: dict[str, str] = {}
    notices: list[str] = []
    form = {"nickname": request.form.get("nickname", ""), "body": request.form.get("body", "")}
    nickname = _clean_text(form["nickname"], "ニックネーム", 20, False, errors, notices)
    body = _clean_text(form["body"], "回答", 1000, True, errors, notices)
    if errors:
        return render_template(
            "post.html", post=post, answers=store.list_answers(post_id),
            is_mine=post_id in session.get("mine", []),
            already_helped=post_id in session.get("helped", []),
            form=form, errors=errors,
        ), 400
    store.add_answer(post_id, {"nickname": nickname or DEFAULT_NICKNAME, "body": body})
    if notices:
        flash("個人情報を守るため、" + "・".join(dict.fromkeys(notices)) + "らしき部分を「＊＊＊」に置きかえました。", "notice")
    flash("回答を投稿しました。", "done")
    return redirect(url_for("post_detail", post_id=post_id) + "#answers")


@app.post("/posts/<post_id>/helped")
def helped(post_id: str):
    _valid_post_id(post_id)
    if post_id not in session.get("helped", []):
        store.increment_helped(post_id)
        _remember("helped", post_id, 60)
    return redirect(url_for("post_detail", post_id=post_id))


@app.post("/posts/<post_id>/solved")
def solved(post_id: str):
    _valid_post_id(post_id)
    if post_id not in session.get("mine", []):
        abort(403, description="解決済みにできるのは、質問した人だけです。")
    store.mark_solved(post_id)
    flash("解決済みにしました。答えてくれた人にお礼を書いておこう。", "done")
    return redirect(url_for("post_detail", post_id=post_id))


@app.get("/media/<path:name>")
def media(name: str):
    if ".." in name or not MEDIA_NAME_RE.match(name):
        abort(404)
    found = store.load_image(name)
    if not found:
        abort(404)
    data, content_type = found
    if not content_type.startswith("image/") or content_type == "image/svg+xml":
        abort(404)
    resp = Response(data, mimetype=content_type)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.get("/rules")
def rules():
    return render_template("rules.html")


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(500)
def handle_error(err):
    code = getattr(err, "code", 500) or 500
    messages = {
        404: "ページが見つかりません。質問が期限切れで消えたか、URLが間違っている可能性があります。",
        413: "ファイルが大きすぎます。画像は5MB以内にしてください。",
        500: "サーバーでエラーが起きました。少し待ってから、もう一度試してください。",
    }
    message = messages.get(code) or getattr(err, "description", "") or messages[500]
    return render_template("error.html", code=code, message=message), code


# ---------------------------------------------------------------- お試しモード用のサンプル

def _seed_samples() -> None:
    samples = [
        {"nickname": "ゆう", "grade": "高2", "subject": "数学", "title": "三角関数の合成がわからない",
         "body": "sinθ + √3cosθ を r sin(θ+α) の形にする問題で、α の決め方がわかりません。\n教科書の例題は読んだけど、どこから π/3 が出てくるのか知りたいです。",
         "answers": ["(1, √3) の点を座標平面にとって、原点からの距離が r = 2、x軸との角度が α = π/3 になるよ。\ncosα = 1/2、sinα = √3/2 になる角を探すと覚えるとラク。"]},
        {"nickname": "みお", "grade": "高1", "subject": "英語", "title": "現在完了の継続と経験の見分け方",
         "body": "I have lived here for three years. と I have been to Kyoto twice. の違いがテストで出そうです。見分けるコツはありますか？",
         "answers": []},
        {"nickname": "けんた", "grade": "高3", "subject": "理科", "title": "化学 モル計算で毎回つまずく",
         "body": "質量→物質量→粒子数の変換で、どれを掛けてどれで割るのか混乱します。表にまとめている人がいたら知りたいです。",
         "answers": ["「g ÷ モル質量 = mol」「mol × 6.0×10²³ = 個」の2つだけ覚えて、あとは単位を見て掛けるか割るか決めてる！"]},
    ]
    for s in reversed(samples):
        answers = s.pop("answers")
        pid = store.create_post({**s, "image": ""})
        for a in answers:
            store.add_answer(pid, {"nickname": "先輩", "body": a})
        if s["subject"] == "数学":
            store.increment_helped(pid)
            store.increment_helped(pid)
            store.mark_solved(pid)


if store.mode == "memory" and os.environ.get("SEED_SAMPLES", "1") == "1":
    _seed_samples()


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", port=int(os.environ.get("PORT", "5000")))
