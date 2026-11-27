"""投稿の保存先。

環境変数 AZURE_STORAGE_CONNECTION_STRING があれば
  - 質問・回答 → Azure Table Storage
  - 画像       → Azure Blob Storage（非公開コンテナー。アプリ経由で表示）
なければ、メモリに保存するお試しモードで動く（再起動すると消える）。
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta, timezone
from threading import Lock

POSTS_TABLE = "posts"
ANSWERS_TABLE = "answers"
IMAGE_CONTAINER = "uploads"
POST_PARTITION = "post"
# 一覧に出す期間（テスト期間ごとにリセットされるイメージ）
VISIBLE_DAYS = 30
LIST_LIMIT = 60

_MAX_MS = 10**13


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_post_key() -> str:
    # 新しい投稿ほど RowKey が小さくなる → Table Storage の並び順がそのまま新着順になる
    ms = int(time.time() * 1000)
    return f"{_MAX_MS - ms:013d}-{uuid.uuid4().hex[:8]}"


def _new_answer_key() -> str:
    ms = int(time.time() * 1000)
    return f"{ms:013d}-{uuid.uuid4().hex[:8]}"


def _is_visible(post: dict) -> bool:
    created = datetime.fromisoformat(post["created_at"])
    return _now() - created <= timedelta(days=VISIBLE_DAYS)


def _post_from_entity(e: dict) -> dict:
    return {
        "id": e["RowKey"],
        "nickname": e.get("nickname", ""),
        "grade": e.get("grade", ""),
        "subject": e.get("subject", ""),
        "title": e.get("title", ""),
        "body": e.get("body", ""),
        "image": e.get("image", ""),
        "helped": int(e.get("helped", 0)),
        "answers": int(e.get("answers", 0)),
        "solved": bool(e.get("solved", False)),
        "created_at": e.get("created_at", ""),
    }


def _answer_from_entity(e: dict) -> dict:
    return {
        "id": e["RowKey"],
        "nickname": e.get("nickname", ""),
        "body": e.get("body", ""),
        "created_at": e.get("created_at", ""),
    }


class MemoryStore:
    """お試しモード用。サーバーのメモリに保存する。"""

    mode = "memory"

    def __init__(self) -> None:
        self._posts: dict[str, dict] = {}
        self._answers: dict[str, list[dict]] = {}
        self._images: dict[str, tuple[bytes, str]] = {}
        self._lock = Lock()

    def list_posts(self, subject: str | None = None, grade: str | None = None) -> list[dict]:
        with self._lock:
            posts = sorted(self._posts.values(), key=lambda p: p["id"])
        result = [
            dict(p)
            for p in posts
            if (not subject or p["subject"] == subject)
            and (not grade or p["grade"] == grade)
            and _is_visible(p)
        ]
        return result[:LIST_LIMIT]

    def get_post(self, post_id: str) -> dict | None:
        with self._lock:
            p = self._posts.get(post_id)
            return dict(p) if p else None

    def create_post(self, data: dict) -> str:
        key = _new_post_key()
        with self._lock:
            self._posts[key] = _post_from_entity(
                {**data, "RowKey": key, "helped": 0, "answers": 0, "solved": False,
                 "created_at": _now().isoformat()}
            )
        return key

    def add_answer(self, post_id: str, data: dict) -> None:
        with self._lock:
            if post_id not in self._posts:
                raise KeyError(post_id)
            self._answers.setdefault(post_id, []).append(
                _answer_from_entity({**data, "RowKey": _new_answer_key(),
                                     "created_at": _now().isoformat()})
            )
            self._posts[post_id]["answers"] += 1

    def list_answers(self, post_id: str) -> list[dict]:
        with self._lock:
            return [dict(a) for a in self._answers.get(post_id, [])]

    def increment_helped(self, post_id: str) -> None:
        with self._lock:
            if post_id in self._posts:
                self._posts[post_id]["helped"] += 1

    def mark_solved(self, post_id: str) -> None:
        with self._lock:
            if post_id in self._posts:
                self._posts[post_id]["solved"] = True

    def save_image(self, data: bytes, ext: str, content_type: str) -> str:
        name = f"posts/{uuid.uuid4().hex}.{ext}"
        with self._lock:
            self._images[name] = (data, content_type)
        return name

    def load_image(self, name: str) -> tuple[bytes, str] | None:
        with self._lock:
            return self._images.get(name)


class AzureStore:
    """Azure Table Storage + Blob Storage に保存する。"""

    mode = "azure"

    def __init__(self, connection_string: str) -> None:
        from azure.data.tables import TableServiceClient
        from azure.storage.blob import BlobServiceClient

        tables = TableServiceClient.from_connection_string(connection_string)
        self._posts = tables.create_table_if_not_exists(POSTS_TABLE)
        self._answers = tables.create_table_if_not_exists(ANSWERS_TABLE)

        blobs = BlobServiceClient.from_connection_string(connection_string)
        self._container = blobs.get_container_client(IMAGE_CONTAINER)
        try:
            self._container.create_container()  # 既定で非公開
        except Exception as exc:  # すでにある場合
            from azure.core.exceptions import ResourceExistsError

            if not isinstance(exc, ResourceExistsError):
                raise

    # ---- 質問 ----
    def list_posts(self, subject: str | None = None, grade: str | None = None) -> list[dict]:
        query = "PartitionKey eq @pk"
        params: dict[str, str] = {"pk": POST_PARTITION}
        if subject:
            query += " and subject eq @subject"
            params["subject"] = subject
        if grade:
            query += " and grade eq @grade"
            params["grade"] = grade
        result: list[dict] = []
        for e in self._posts.query_entities(query, parameters=params, results_per_page=LIST_LIMIT):
            post = _post_from_entity(e)
            if not _is_visible(post):
                break  # 新着順なので、ここから先はすべて期限切れ
            result.append(post)
            if len(result) >= LIST_LIMIT:
                break
        return result

    def get_post(self, post_id: str) -> dict | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return _post_from_entity(self._posts.get_entity(POST_PARTITION, post_id))
        except ResourceNotFoundError:
            return None

    def create_post(self, data: dict) -> str:
        key = _new_post_key()
        self._posts.create_entity({
            **data,
            "PartitionKey": POST_PARTITION,
            "RowKey": key,
            "helped": 0,
            "answers": 0,
            "solved": False,
            "created_at": _now().isoformat(),
        })
        return key

    def _update_counter(self, post_id: str, change) -> None:
        """ETag を使って、同時に押されても数がずれないように更新する。"""
        from azure.core import MatchConditions
        from azure.core.exceptions import ResourceModifiedError, ResourceNotFoundError
        from azure.data.tables import UpdateMode

        for _ in range(5):
            try:
                entity = self._posts.get_entity(POST_PARTITION, post_id)
            except ResourceNotFoundError:
                return
            change(entity)
            try:
                self._posts.update_entity(
                    entity,
                    mode=UpdateMode.MERGE,
                    etag=entity.metadata["etag"],
                    match_condition=MatchConditions.IfNotModified,
                )
                return
            except ResourceModifiedError:
                time.sleep(0.05)

    def increment_helped(self, post_id: str) -> None:
        self._update_counter(post_id, lambda e: e.__setitem__("helped", int(e.get("helped", 0)) + 1))

    def mark_solved(self, post_id: str) -> None:
        self._update_counter(post_id, lambda e: e.__setitem__("solved", True))

    # ---- 回答 ----
    def add_answer(self, post_id: str, data: dict) -> None:
        if self.get_post(post_id) is None:
            raise KeyError(post_id)
        self._answers.create_entity({
            **data,
            "PartitionKey": post_id,
            "RowKey": _new_answer_key(),
            "created_at": _now().isoformat(),
        })
        self._update_counter(post_id, lambda e: e.__setitem__("answers", int(e.get("answers", 0)) + 1))

    def list_answers(self, post_id: str) -> list[dict]:
        entities = self._answers.query_entities("PartitionKey eq @pk", parameters={"pk": post_id})
        return [_answer_from_entity(e) for e in entities]

    # ---- 画像 ----
    def save_image(self, data: bytes, ext: str, content_type: str) -> str:
        from azure.storage.blob import ContentSettings

        name = f"posts/{uuid.uuid4().hex}.{ext}"
        self._container.upload_blob(
            name,
            data,
            content_settings=ContentSettings(content_type=content_type,
                                             cache_control="public, max-age=86400"),
        )
        return name

    def load_image(self, name: str) -> tuple[bytes, str] | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            downloader = self._container.download_blob(name)
        except ResourceNotFoundError:
            return None
        content_type = downloader.properties.content_settings.content_type or "application/octet-stream"
        return downloader.readall(), content_type


def create_store(connection_string: str | None):
    if connection_string:
        return AzureStore(connection_string)
    return MemoryStore()
