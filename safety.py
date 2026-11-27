"""高校生が安心して使うための入力チェック。

- 電話番号・メールアドレス・LINE ID・SNSの@ID を自動で伏せる
- 相手を傷つける言葉が含まれていたら投稿を止める
- 画像は位置情報(EXIF)を消し、大きすぎる画像は縮小して保存する
"""

from __future__ import annotations

import io
import re
import unicodedata
import warnings

from PIL import Image, ImageOps

MASK = "＊＊＊"

_DIGIT = "[0-9０-９]"
_SEP = "[-‐−ー－ 　()（）]?"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+[@＠][A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
PHONE_RE = re.compile(
    rf"(?:\+81|＋８１|0|０){_DIGIT}{{0,4}}{_SEP}{_DIGIT}{{1,4}}{_SEP}{_DIGIT}{{3,4}}"
)
LINE_RE = re.compile(
    r"(?i)((?:line|ｌｉｎｅ|ライン|らいん)\s*(?:id|ＩＤ|ｉｄ)?\s*[:：は=＝]?\s*)([A-Za-z0-9._\-]{4,20})"
)
SNS_RE = re.compile(r"(?<![A-Za-z0-9._%+\-])[@＠]([A-Za-z0-9_.]{3,30})")

# 相手を傷つける言葉（ひらがなに寄せてから比べる）
NG_WORDS = ["死ね", "氏ね", "殺す", "ころす", "消えろ", "きえろ", "きもい", "うざい", "くず"]


def _count_digits(text: str) -> int:
    return sum(1 for ch in text if unicodedata.normalize("NFKC", ch).isdigit())


def mask_personal_info(text: str) -> tuple[str, list[str]]:
    """個人情報らしき部分を伏せ、伏せた種類のリストを返す。"""
    found: list[str] = []

    def email(m: re.Match) -> str:
        found.append("メールアドレス")
        return MASK

    def phone(m: re.Match) -> str:
        # 0.5 や 2024-11-27 のような数字まで伏せないよう、桁数で判定する
        if 10 <= _count_digits(m.group(0)) <= 12:
            found.append("電話番号")
            return MASK
        return m.group(0)

    def line(m: re.Match) -> str:
        found.append("LINE ID")
        return m.group(1) + MASK

    def sns(m: re.Match) -> str:
        found.append("SNSのID")
        return MASK

    text = EMAIL_RE.sub(email, text)
    text = PHONE_RE.sub(phone, text)
    text = LINE_RE.sub(line, text)
    text = SNS_RE.sub(sns, text)
    # 同じ種類は1回だけ知らせる
    return text, list(dict.fromkeys(found))


def _normalize_for_check(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)
    return re.sub(r"[\s・.。、,!！?？~〜ー-]", "", text)


def find_ng_word(text: str) -> str | None:
    checked = _normalize_for_check(text)
    for word in NG_WORDS:
        if _normalize_for_check(word) in checked:
            return word
    return None


class ImageError(ValueError):
    pass


MAX_SIDE = 1600
ALLOWED_FORMATS = {"JPEG", "PNG", "GIF", "WEBP"}


def clean_image(data: bytes) -> tuple[bytes, str, str]:
    """画像を開き直して保存し直す。EXIF(位置情報など)は書き出さない。

    戻り値: (画像のバイト列, 拡張子, Content-Type)
    """
    if not data:
        raise ImageError("画像ファイルが空です。")
    Image.MAX_IMAGE_PIXELS = 40_000_000
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as probe:
                if probe.format not in ALLOWED_FORMATS:
                    raise ImageError("JPEG・PNG・GIF・WebP の画像を選んでください。")
                probe.verify()
            img = Image.open(io.BytesIO(data))
            img.load()
    except ImageError:
        raise
    except Exception as exc:  # 壊れたファイルや画像でないファイル
        raise ImageError("画像として読み込めませんでした。別の画像を選んでください。") from exc

    img = ImageOps.exif_transpose(img)  # スマホ写真の向きを直してから EXIF を捨てる
    img.thumbnail((MAX_SIDE, MAX_SIDE))

    out = io.BytesIO()
    has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
    if has_alpha:
        img.convert("RGBA").save(out, format="PNG", optimize=True)
        return out.getvalue(), "png", "image/png"
    img.convert("RGB").save(out, format="JPEG", quality=85, optimize=True)
    return out.getvalue(), "jpg", "image/jpeg"
