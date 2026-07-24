"""DocumentStore 抽象インターフェースとファクトリ。"""
from __future__ import annotations

from abc import ABC, abstractmethod


class DocumentStore(ABC):
    """明細書本文バックエンドの抽象基底。

    結合キー(公開番号 or 出願番号)を受け取り、本文テキストを返す。
    本番索引には本文を混ぜないため、この層はローカル専用。
    """

    @abstractmethod
    def has(self, number: str) -> bool:
        """指定番号の本文を取得可能か。"""
        raise NotImplementedError

    @abstractmethod
    def get_text(self, number: str) -> str | None:
        """本文テキストを返す（無ければ None）。"""
        raise NotImplementedError


class NullDocumentStore(DocumentStore):
    """未接続バックエンド。常に本文なしを返す（既定）。"""

    def has(self, number: str) -> bool:
        return False

    def get_text(self, number: str) -> str | None:
        return None


# TODO(将来): 別HDDの全文ファイルを読むバックエンド。
#   class HddFulltextStore(DocumentStore):
#       def __init__(self, path, cache_dir): ...  # path=別HDD, cache_dir=SSDキャッシュ
#       def get_text(self, number): 公開番号→ファイルパス解決→読み込み→cache_dir にキャッシュ
#
# TODO(将来): JPO/商用APIから取得するバックエンド。
#   class JpoApiStore(DocumentStore):
#       def __init__(self, cache_dir, credentials): ...
#       def get_text(self, number): APIコール→cache_dir にキャッシュ（レート制限に注意）


def get_document_store(settings) -> DocumentStore:
    """settings.docstore.type に応じた DocumentStore を返すファクトリ。

    既定 type=null → NullDocumentStore。hdd/api は将来実装（今は null にフォールバック）。
    """
    ds = getattr(settings, "docstore", {}) or {}
    dtype = ds.get("type", "null")
    if dtype == "null":
        return NullDocumentStore()
    # 将来: hdd -> HddFulltextStore(ds["path"], ds["cache_dir"])
    #       api -> JpoApiStore(ds["cache_dir"], ...)
    # 未実装バックエンドは安全側で Null にフォールバック
    return NullDocumentStore()
