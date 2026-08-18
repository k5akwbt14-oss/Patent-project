"""明細書本文オンデマンド取得層（継ぎ目のみ・中身は将来）。

【設計方針（要件厳守）】
本番DB(Cloudflare D1)は本文を持たず軽量メタデータのみ。本文は本番索引に混ぜず、
ローカルのオンデマンド層(この docstore)に隔離する。メタデータが一級で持つ結合キー
(application_number / publication_number)を索引に、必要な時だけ本文を引く。

今回は抽象インターフェースと NullDocumentStore(未接続)のみ実装。
将来 HddFulltextStore(別HDD) / JpoApiStore(API) を足しても、アプリは1つのまま
settings.docstore でバックエンドを差し替えるだけで動く。
"""
from __future__ import annotations

from .base import DocumentStore, NullDocumentStore, get_document_store

__all__ = ["DocumentStore", "NullDocumentStore", "get_document_store"]
