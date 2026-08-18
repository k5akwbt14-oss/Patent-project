"""特許庁 特許情報取得API クライアント。

認証情報はリポジトリに置かず、環境変数（.env）から読む。
    JPO_API_ID / JPO_API_PASSWORD

日次リクエスト上限がエンドポイントごとに独立して設定されており、
レスポンスの result.remainAccessCount で残数が返る（2026-07-27 実測値）:

    app_progress             800/日
    app_progress_simple      800/日
    applicant_attorney_cd    400/日
    divisional_app_info       60/日
    priority_right_app_info   60/日

この上限のため、APIは全件取得(バックフィル)には使えない。
バルクデータ/HDDを主データ源とし、APIは差分の突き合わせと
個別特許のスポット確認に用いる、という役割分担にすること。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import repo_root

TOKEN_URL = "https://ip-data.jpo.go.jp/auth/token"
API_BASE = "https://ip-data.jpo.go.jp/api/patent/v1"

# 正常系のステータスコード。107 は「該当データなし」で、異常ではない。
STATUS_OK = "100"
STATUS_NOT_FOUND = "107"


class JpoApiError(RuntimeError):
    pass


def load_dotenv(path: Path | None = None) -> None:
    """.env を環境変数へ読み込む（既に設定済みの変数は上書きしない）。"""
    path = path or (repo_root() / ".env")
    if not path.exists():
        return
    # Windows の Out-File -Encoding utf8 は BOM を付けるため utf-8-sig で読む
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


@dataclass
class JpoApiResult:
    """API 1回分のレスポンス。data が空でも not_found なら正常。"""

    status_code: str
    remain: int | None
    data: dict[str, Any]
    error_message: str = ""

    @property
    def ok(self) -> bool:
        return self.status_code == STATUS_OK

    @property
    def not_found(self) -> bool:
        return self.status_code == STATUS_NOT_FOUND


class JpoApiClient:
    """アクセストークンを保持し、期限切れ前に自動で取り直す。"""

    def __init__(self, user_id: str | None = None, password: str | None = None) -> None:
        load_dotenv()
        self.user_id = user_id or os.environ.get("JPO_API_ID", "")
        self.password = password or os.environ.get("JPO_API_PASSWORD", "")
        if not self.user_id or not self.password:
            raise JpoApiError(
                "JPO_API_ID / JPO_API_PASSWORD が未設定。.env を作成してください（.env.example 参照）"
            )
        self._token = ""
        self._expires_at = 0.0

    # --- 認証 ---
    def _fetch_token(self) -> None:
        body = urllib.parse.urlencode(
            {"grant_type": "password", "username": self.user_id, "password": self.password}
        ).encode()
        req = urllib.request.Request(TOKEN_URL, data=body, method="POST")
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                j = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise JpoApiError(
                "トークン取得失敗 HTTP %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:300])
            ) from e
        self._token = j["access_token"]
        # 期限の60秒前に取り直す
        self._expires_at = time.time() + int(j.get("expires_in", 3600)) - 60

    @property
    def token(self) -> str:
        if not self._token or time.time() >= self._expires_at:
            self._fetch_token()
        return self._token

    # --- 呼び出し ---
    def _get(self, path: str) -> JpoApiResult:
        url = "%s/%s" % (API_BASE, path.lstrip("/"))
        req = urllib.request.Request(url, method="GET")
        req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                j = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise JpoApiError(
                "%s HTTP %s: %s" % (path, e.code, e.read().decode("utf-8", "replace")[:300])
            ) from e
        res = j.get("result", {})
        remain = res.get("remainAccessCount")
        return JpoApiResult(
            status_code=str(res.get("statusCode", "")),
            remain=int(remain) if remain not in (None, "") else None,
            data=res.get("data", {}) or {},
            error_message=res.get("errorMessage", "") or "",
        )

    # --- エンドポイント ---
    def app_progress(self, application_number: str) -> JpoApiResult:
        """出願経過情報（書誌＋経過＋優先権＋分割）。800回/日"""
        return self._get("app_progress/%s" % application_number)

    def app_progress_simple(self, application_number: str) -> JpoApiResult:
        """出願経過情報(簡易)。800回/日"""
        return self._get("app_progress_simple/%s" % application_number)

    def applicant_attorney_cd(self, code: str) -> JpoApiResult:
        """申請人コードから申請人情報。400回/日"""
        return self._get("applicant_attorney_cd/%s" % code)

    def divisional_app_info(self, application_number: str) -> JpoApiResult:
        """分割出願情報。60回/日（上限が厳しいので使用箇所に注意）"""
        return self._get("divisional_app_info/%s" % application_number)

    def priority_right_app_info(self, application_number: str) -> JpoApiResult:
        """優先権基礎情報。60回/日（同上）"""
        return self._get("priority_right_app_info/%s" % application_number)
