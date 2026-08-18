"""設定ローダ。config/*.yaml を読み込み、パスを解決する。

リポジトリルートを基準に相対パスを絶対パスへ解決するので、
どのカレントディレクトリから実行しても同じ場所を指す。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


def repo_root() -> Path:
    """リポジトリルート（このファイルから2つ上がって src/ の親）を返す。"""
    # .../src/patentpipe/config.py -> parents[2] = リポジトリルート
    return Path(__file__).resolve().parents[2]


def config_dir() -> Path:
    return repo_root() / "config"


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _resolve(base: Path, p: str) -> Path:
    """相対パスはリポジトリルート基準で絶対化。絶対パスはそのまま。"""
    pp = Path(p)
    return pp if pp.is_absolute() else (base / pp)


def period_label(settings: "Settings") -> str:
    """期間設定を人が読む1語にする。None（制限なし）を "None–None" と出さないため。"""
    s, e = settings.start_year, settings.end_year
    if s is None and e is None:
        return "全期間"
    if s is None:
        return f"〜{e}年"
    if e is None:
        return f"{s}年〜"
    return f"{s}–{e}年"


def _opt_int(value: Any) -> int | None:
    """空欄・null・空文字は「制限なし」として None を返す。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return int(value)


@dataclass
class Settings:
    """settings.yaml の内容と解決済みパスを保持する。"""

    raw: dict[str, Any]
    hdd_raw: Path
    ssd_work: Path
    output: Path
    # 対象期間（出願年）。**None = 制限なし**。
    # 2026-08-13に「過去15年分のみ」の制約を撤廃したので既定は None/None。
    # ここを安易に数値へ戻すと、範囲外の年が _filter_period() で無言で捨てられる。
    start_year: int | None
    end_year: int | None
    doc_types: list[str]
    field_match: str
    portfolio_cagr_years: int
    # 権利化リードタイム(grant_lead_time)の打ち切り扱いノブ。詳細は settings.yaml のコメント。
    grant_lead_time: dict[str, Any]
    streaming: bool
    encoding: str
    gsheet_enabled: bool
    docstore: dict[str, Any]
    # 全CSVの最終列に run_id を刻むか（監査用。詳細は provenance.py）
    stamp_run_id: bool = True

    @classmethod
    def load(cls, path: Path | None = None) -> "Settings":
        """設定を読む。

        `PATENTPIPE_SETTINGS` に別ファイルを指定すると、そちらを使う。
        **合成サンプル用（既定の settings.yaml）と実データ用を切り替える**ための口。
        既定を実データに書き換えてしまうと、`cli all` の通し確認や
        テストが実データ 1,691GB を触りにいく事故が起きるので分けてある。

            set PATENTPIPE_SETTINGS=config\\settings.real.yaml
        """
        if path is None:
            env = os.environ.get("PATENTPIPE_SETTINGS")
            if env:
                path = _resolve(repo_root(), env)
        path = path or (config_dir() / "settings.yaml")
        raw = _load_yaml(path)
        root = repo_root()
        paths = raw.get("paths", {})
        period = raw.get("period", {})
        proc = raw.get("processing", {})
        outfmt = raw.get("output_format", {})
        return cls(
            raw=raw,
            hdd_raw=_resolve(root, paths.get("hdd_raw", "data/sample/hdd_raw")),
            ssd_work=_resolve(root, paths.get("ssd_work", "data/work")),
            output=_resolve(root, paths.get("output", "output")),
            start_year=_opt_int(period.get("start_year")),
            end_year=_opt_int(period.get("end_year")),
            doc_types=list(raw.get("doc_types", ["patent"]) or ["patent"]),
            field_match=str(raw.get("field_match", "primary")).lower(),
            portfolio_cagr_years=int((raw.get("portfolio", {}) or {}).get("cagr_years", 5)),
            grant_lead_time=dict(raw.get("grant_lead_time", {}) or {}),
            streaming=bool(proc.get("streaming", True)),
            encoding=str(outfmt.get("encoding", "utf-8-sig")),
            gsheet_enabled=bool(outfmt.get("gsheet_enabled", False)),
            docstore=dict(raw.get("docstore", {"type": "null"}) or {"type": "null"}),
            stamp_run_id=bool(outfmt.get("stamp_run_id", True)),
        )


def load_field_map(path: Path | None = None) -> dict[str, Any]:
    path = path or (config_dir() / "field_map.yaml")
    return _load_yaml(path)


def load_problem_solution(path: Path | None = None) -> dict[str, Any]:
    """課題×解決手段マップの軸定義（Fタームの観点→課題/解決手段）を読む。

    ファイルが無い環境でも指標が落ちないよう、空dictを返す（指標側で空出力になる）。
    """
    path = path or (config_dir() / "problem_solution.yaml")
    if not path.exists():
        return {}
    return _load_yaml(path)


@dataclass
class Company:
    company_id: str
    name: str
    aliases: list[str] = field(default_factory=list)
    corporate_number: str | None = None
    group_id: str = ""
    group_name: str = ""


@dataclass
class Field:
    """分野（技術セグメント）定義。IPC/FI 接頭辞リストで特許を分野に紐づける「軸」。"""

    field_id: str
    name: str
    scheme: str = "ipc"        # ipc | fi | both
    codes: list[str] = field(default_factory=list)


def load_fields(path: Path | None = None) -> list[Field]:
    """fields.yaml を読み、Field のリストを返す。"""
    path = path or (config_dir() / "fields.yaml")
    if not path.exists():
        return []
    raw = _load_yaml(path)
    out: list[Field] = []
    for f in raw.get("fields", []):
        out.append(
            Field(
                field_id=f["field_id"],
                name=f.get("name", f["field_id"]),
                scheme=str(f.get("scheme", "ipc")).lower(),
                codes=list(f.get("codes", []) or []),
            )
        )
    return out


def get_field(field_id: str, path: Path | None = None) -> Field | None:
    """field_id から Field を引く（無ければ None）。"""
    for f in load_fields(path):
        if f.field_id == field_id:
            return f
    return None


def load_companies(path: Path | None = None) -> list[Company]:
    """companies.yaml を平坦化して Company のリストで返す。

    企業統合: 子会社(subsidiaries)の名称・エイリアスは、親会社の aliases へ
    畳み込む。これにより子会社出願は親 company_id にマッチする（名寄せ統合）。
    """
    path = path or (config_dir() / "companies.yaml")
    raw = _load_yaml(path)
    out: list[Company] = []
    for group in raw.get("groups", []):
        gid = group.get("group_id", "")
        gname = group.get("group_name", "")
        for c in group.get("companies", []):
            aliases = list(c.get("aliases", []) or [])
            # 子会社の名称/エイリアスを親のエイリアスへ統合
            for sub in c.get("subsidiaries", []) or []:
                if sub.get("name"):
                    aliases.append(sub["name"])
                aliases.extend(sub.get("aliases", []) or [])
            out.append(
                Company(
                    company_id=c["company_id"],
                    name=c["name"],
                    aliases=aliases,
                    corporate_number=c.get("corporate_number"),
                    group_id=gid,
                    group_name=gname,
                )
            )
    return out
