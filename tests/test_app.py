import io
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

from safety import clean_image, find_ng_word, mask_personal_info  # noqa: E402


class SafetyTest(unittest.TestCase):
    def test_masks_contacts(self):
        text, found = mask_personal_info("090-1234-5678 か test.user@example.com に連絡して。LINE ID: abc_123 インスタ @hoge_99")
        self.assertNotIn("1234", text)
        self.assertNotIn("example.com", text)
        self.assertNotIn("abc_123", text)
        self.assertNotIn("hoge_99", text)
        self.assertEqual(set(found), {"電話番号", "メールアドレス", "LINE ID", "SNSのID"})

    def test_keeps_math_and_dates(self):
        for s in ["0.5 × 2 = 1", "2026-11-27 がテスト", "x = 012", "答えは 3.14"]:
            self.assertEqual(mask_personal_info(s)[0], s)

    def test_fullwidth_phone(self):
        text, _ = mask_personal_info("０９０ー１２３４ー５６７８")
        self.assertEqual(text, "＊＊＊")

    def test_ng_words(self):
        self.assertIsNotNone(find_ng_word("お前 キ モ い"))
        self.assertIsNotNone(find_ng_word("しね じゃなくて 死ね"))
        self.assertIsNone(find_ng_word("この問題は難しいしね"))

    def test_image_exif_removed(self):
        img = Image.new("RGB", (3000, 2000), "white")
        exif = Image.Exif()
        exif[0x010F] = "PhoneMaker"
        buf = io.BytesIO()
        img.save(buf, format="JPEG", exif=exif.tobytes())
        data, ext, ctype = clean_image(buf.getvalue())
        out = Image.open(io.BytesIO(data))
        self.assertEqual(ext, "jpg")
        self.assertEqual(ctype, "image/jpeg")
        self.assertLessEqual(max(out.size), 1600)
        self.assertEqual(len(out.getexif()), 0)

    def test_rejects_non_image(self):
        from safety import ImageError
        with self.assertRaises(ImageError):
            clean_image(b"<svg xmlns='http://www.w3.org/2000/svg'></svg>")


class AppFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as app_module
        cls.app_module = app_module
        cls.client = app_module.app.test_client()

    def _csrf(self, path="/new"):
        html = self.client.get(path).get_data(as_text=True)
        return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)

    def test_pages_load(self):
        for path in ["/", "/new", "/rules", "/?subject=数学", "/?grade=高2"]:
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/posts/not-a-post").status_code, 404)

    def test_csrf_required(self):
        res = self.client.post("/new", data={"title": "x"})
        self.assertEqual(res.status_code, 400)

    def test_post_answer_helped_solved(self):
        token = self._csrf()
        img = io.BytesIO()
        Image.new("RGB", (40, 40), "red").save(img, format="PNG")
        img.seek(0)
        res = self.client.post("/new", data={
            "csrf_token": token, "grade": "高1", "subject": "英語",
            "title": "関係代名詞", "body": "連絡は 080-1111-2222 まで <script>alert(1)</script>",
            "nickname": "", "image": (img, "q.png"),
        }, content_type="multipart/form-data")
        self.assertEqual(res.status_code, 302)
        detail = res.headers["Location"]
        html = self.client.get(detail).get_data(as_text=True)
        self.assertIn("＊＊＊", html)
        self.assertNotIn("080-1111-2222", html)
        self.assertNotIn("<script>alert(1)</script>", html)  # エスケープされている
        self.assertIn("ななしの高校生", html)
        media = re.search(r'src="(/media/posts/[0-9a-f]+\.jpg)"', html).group(1)
        self.assertEqual(self.client.get(media).status_code, 200)

        post_id = detail.rsplit("/", 1)[1]
        token = self._csrf(detail)
        self.client.post(f"/posts/{post_id}/answers", data={"csrf_token": token, "body": "which を使うよ"})
        self.client.post(f"/posts/{post_id}/helped", data={"csrf_token": token})
        self.client.post(f"/posts/{post_id}/helped", data={"csrf_token": token})  # 2回目は数えない
        self.client.post(f"/posts/{post_id}/solved", data={"csrf_token": token})
        post = self.app_module.store.get_post(post_id)
        self.assertEqual(post["answers"], 1)
        self.assertEqual(post["helped"], 1)
        self.assertTrue(post["solved"])

    def test_ng_word_blocked(self):
        token = self._csrf()
        res = self.client.post("/new", data={
            "csrf_token": token, "grade": "高2", "subject": "数学",
            "title": "うざい", "body": "テスト",
        })
        self.assertEqual(res.status_code, 400)
        self.assertIn("言い方を変えてください", res.get_data(as_text=True))

    def test_only_owner_can_solve(self):
        other = self.app_module.app.test_client()
        html = other.get("/").get_data(as_text=True)
        post_id = re.search(r'href="/posts/([0-9]{13}-[0-9a-f]{8})"', html).group(1)
        token = re.search(r'name="csrf_token" value="([^"]+)"',
                          other.get(f"/posts/{post_id}").get_data(as_text=True)).group(1)
        self.assertEqual(other.post(f"/posts/{post_id}/solved", data={"csrf_token": token}).status_code, 403)

    def test_media_path_rejected(self):
        self.assertEqual(self.client.get("/media/../app.py").status_code, 404)
        self.assertEqual(self.client.get("/media/posts/x.svg").status_code, 404)


if __name__ == "__main__":
    unittest.main()
