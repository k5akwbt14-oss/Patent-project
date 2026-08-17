"""分析パッケージ。

企業帰属フレームの構築(build_company_frame)と、指標プラグインの読み込みを行う。
新しい指標は analyze/ に *.py を足して @register するだけで cli から使える。
"""
from __future__ import annotations

import polars as pl

from ..config import Field, Settings, get_field
# ★`tag` を直接 import しないこと。
#   tag.py は事前タグ付け方式ごと廃止予定で、ここが読み込み時に依存していると
#   廃止した瞬間に17指標が全部 import エラーで起動不能になる。
#   参照先は派生ビュー層(`views.py`)の1点に閉じてある。
from ..views import company_frame, company_frame_path
from .registry import AnalysisContext, all_metrics, get_metric, register

# 指標モジュールを import して登録を発火させる
from . import applications_timeseries  # noqa: F401,E402
from . import ipc_composition  # noqa: F401,E402
from . import lead_time  # noqa: F401,E402
from . import grant_lead_time  # noqa: F401,E402
from . import inventor_concentration  # noqa: F401,E402
from . import portfolio  # noqa: F401,E402
from . import problem_solution  # noqa: F401,E402
from . import tech_lifecycle  # noqa: F401,E402
from . import rights_lifecycle  # noqa: F401,E402
from . import watchlist  # noqa: F401,E402


def build_company_frame(settings: Settings, company_ids: list[str] | None = None) -> pl.DataFrame:
    """企業帰属フレームを返す。

    1行=(特許 × 該当company_id)。共同出願は各社フルカウントで複数行に展開済み。

    出所は派生ビュー層が決める:
    マスター(`master/`)があればそこから会社で絞って組み立て、
    無ければ従来の `tagged.parquet` を読む。指標側はどちらでも同じ形を受け取る。
    """
    return company_frame(settings, company_ids)


def _norm_code(code: str) -> str:
    """分類コードの表記を揃える（実データは `G02B5/30`、設定は `G02B 5` と揺れる）。"""
    return code.strip().replace(" ", "").replace("　", "").upper()


def _field_membership_expr(field: Field, mode: str) -> pl.Expr:
    """分野メンバーシップの boolean 式を組み立てる（tagged フレーム列に対して）。

    primary: 筆頭分類(ipc_primary/fi_primary)が codes に前方一致。
    any    : 付与された全IPC/FI(ipc_codes/fi_codes)のいずれかが codes に前方一致。
    scheme(ipc|fi|both) で見る分類系統を切替。
    """
    codes = [_norm_code(c) for c in (field.codes or []) if c and c.strip()]
    scheme = field.scheme

    def matches(e: pl.Expr, code: str) -> pl.Expr:
        """正規化した分類コードが `code` に該当するか。

        **メイングループを指定できるようにするための境界判定**。素の前方一致だと
        `G02B5`（偏光板）が `G02B50/…` にも当たる。区切りの `/` まで見る。
        サブクラス（4桁）は境界を持たないので従来どおり前方一致。
        """
        n = e.fill_null("").str.replace_all(r"\s", "").str.to_uppercase()
        if len(code) > 4 and code[-1].isdigit():
            return n.str.starts_with(code + "/") | (n == code)
        return n.str.starts_with(code)

    def prefix_or(colname: str) -> pl.Expr:
        e: pl.Expr | None = None
        for c in codes:
            cond = matches(pl.col(colname), c)
            e = cond if e is None else (e | cond)
        return e if e is not None else pl.lit(False)

    def any_list(colname: str) -> pl.Expr:
        e: pl.Expr | None = None
        for c in codes:
            # list 内のいずれかの要素が code に該当 → 合計(bool)が1以上
            cond = pl.col(colname).list.eval(matches(pl.element(), c)).list.sum() > 0
            e = cond if e is None else (e | cond)
        return e if e is not None else pl.lit(False)

    parts: list[pl.Expr] = []
    if mode == "any":
        if scheme in ("ipc", "both"):
            parts.append(any_list("ipc_codes"))
        if scheme in ("fi", "both"):
            parts.append(any_list("fi_codes"))
    else:  # primary
        if scheme in ("ipc", "both"):
            parts.append(prefix_or("ipc_primary"))
        if scheme in ("fi", "both"):
            parts.append(prefix_or("fi_primary"))

    expr: pl.Expr | None = None
    for p in parts:
        expr = p if expr is None else (expr | p)
    return expr if expr is not None else pl.lit(False)


def apply_field_filter(frame: pl.DataFrame, field: Field, mode: str) -> pl.DataFrame:
    """企業帰属フレームを、指定分野に該当する特許だけに絞る。"""
    return frame.filter(_field_membership_expr(field, mode))


def run_metrics(
    settings: Settings,
    names: list[str] | None = None,
    field_id: str | None = None,
) -> dict[str, pl.DataFrame]:
    """指定した指標（既定=全て）を実行し、{出力ベース名: DataFrame} をまとめて返す。

    field_id を渡す（"all"/None 以外）と、その分野に該当する特許だけに絞ってから
    全指標を再計算する。分野は「軸」なので、指標側のコードは一切変更せず、絞り込み済み
    フレームを受け取るだけで効く（フィルタはここ＝入口で1回だけ適用）。
    """
    frame = build_company_frame(settings)

    field_obj: Field | None = None
    active = bool(field_id) and field_id != "all"
    if active:
        field_obj = get_field(field_id)
        if field_obj is None:
            # タイプミスは近い候補を出す（IDは snake_case で長く、手打ちしにくいため）
            from difflib import get_close_matches
            from ..config import load_fields

            known = [f.field_id for f in load_fields()]
            near = get_close_matches(field_id, known, n=3, cutoff=0.5)
            hint = f" もしかして: {' / '.join(near)}" if near else ""
            raise LookupError(
                f"未定義の分野: {field_id}。{hint}\n"
                f"  一覧: python -m patentpipe.cli list-fields"
            )
        frame = apply_field_filter(frame, field_obj, settings.field_match)

    tp = company_frame_path(settings)
    ctx = AnalysisContext(
        company_frame=frame,
        settings=settings,
        # 分野フィルタ時は Parquet 全体を使う DuckDB 経路を無効化し、
        # 絞り込み済みフレーム(Polars)で集計させる（フィルタのバイパス防止）。
        tagged_parquet=(tp if (tp is not None and not active) else None),
        field_id=(field_id if active else "all"),
        field_name=(field_obj.name if field_obj else "全分野"),
    )

    names = names or list(all_metrics().keys())
    results: dict[str, pl.DataFrame] = {}
    for name in names:
        fn = get_metric(name)
        for out_name, table in fn(ctx).items():
            # 分野名メタを全出力に付与（先頭列）。all のときは field_id="all"。
            table = table.with_columns(
                pl.lit(ctx.field_id).alias("field"),
                pl.lit(ctx.field_name).alias("field_name"),
            ).select(["field", "field_name", *[c for c in table.columns]])
            results[out_name] = table
    return results


__all__ = [
    "build_company_frame",
    "apply_field_filter",
    "run_metrics",
    "AnalysisContext",
    "register",
    "get_metric",
    "all_metrics",
]
