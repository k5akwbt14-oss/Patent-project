"""特許情報標準データ（tar.gz）を読むための層。`iso_reader` の tar 版。

## 相手の性質（実測）
- SSD上に15本。圧縮後の合計 約21GB、**展開すると約175GB**
- 1本の中に最大 **30.5GB のTSV** が入っている（`01/upd_pmab_gr_appl_case_biblog.tsv`）
- 文字コードは UTF-8、1行目がヘッダ（列名つき）
- 先頭列は `law_cd` または `yonpo_code`（四法コード）

## 全部を展開しない
展開すると175GB。SSDの空きは900GB程度あるので不可能ではないが、
**開発中に何度も展開し直すのは時間の無駄**なので、既定はストリーム直読み。
必要なファイルだけを `staging/` に出す道も用意する（lxml等「パス」を要る相手向け）。

## gz はシークできない
`tarfile.open(mode="r:gz")` はランダムアクセスできるように見えるが、
実体は**メンバーを引くたびに先頭から解凍し直す**。3個のファイルを読むのに
3回フル解凍すると目も当てられないので、**必ず1回の通しで必要な分を全部拾う**
(`mode="r|gz"` のストリーム読み)。この層はその使い方を強制する形にしてある。
"""
from __future__ import annotations

import csv
import shutil
import tarfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Callable, Iterable, Iterator

# TSVの1行が長い（30GBのファイルで列55個）。csvの既定上限だと落ちる
csv.field_size_limit(1 << 24)

ENCODING = "utf-8"


@dataclass(frozen=True)
class TarMember:
    """tar内の1ファイル。"""

    name: str          # 例 "01/upd_pmac_g_app_case.tsv"
    size: int
    archive: str       # 例 "01.tar.gz"

    @property
    def stem(self) -> str:
        return self.name.rsplit("/", 1)[-1]

    @property
    def ext(self) -> str:
        return self.name.rsplit(".", 1)[-1].lower() if "." in self.name else ""


def list_archives(root: str | Path) -> list[Path]:
    """標準データの tar.gz を列挙する。

    `15.tar.gz`（商標見本63GB）は日本特許には不要でSSDへ未コピー。
    存在しないことを異常としないため、ここでは単に見つかったものを返す。
    """
    return sorted(p for p in Path(root).rglob("*.tar.gz") if p.is_file())


def members(path: str | Path) -> list[TarMember]:
    """収録ファイルの一覧。**中身は読まない**（ヘッダだけ舐める）。"""
    p = Path(path)
    out: list[TarMember] = []
    with tarfile.open(p, "r|gz") as t:
        for m in t:
            if m.isfile():
                out.append(TarMember(name=m.name, size=m.size, archive=p.name))
    return out


def iter_selected(
    path: str | Path,
    wanted: Iterable[str] | Callable[[TarMember], bool],
) -> Iterator[tuple[TarMember, IO[bytes]]]:
    """欲しいメンバーだけを**1回の通し**で順に開く。

    `wanted` は名前の集合か、TarMember を受けて bool を返す関数。
    yield されたファイルオブジェクトは**次の yield までしか有効でない**
    （ストリームなので巻き戻せない）。使い切ってから次へ進むこと。
    """
    p = Path(path)
    if callable(wanted):
        want = wanted
    else:
        names = set(wanted)

        def want(m: TarMember) -> bool:
            return m.name in names

    with tarfile.open(p, "r|gz") as t:
        for info in t:
            if not info.isfile():
                continue
            mem = TarMember(name=info.name, size=info.size, archive=p.name)
            if not want(mem):
                continue
            fh = t.extractfile(info)
            if fh is None:
                continue
            yield mem, fh


@contextmanager
def open_member(path: str | Path, name: str) -> Iterator[IO[bytes]]:
    """1ファイルだけ開く。

    ★複数ファイルが必要なら**これを繰り返し呼ばないこと**。
    呼ぶたびに先頭から解凍し直すので、`iter_selected` で1回にまとめる。
    """
    for _mem, fh in iter_selected(path, [name]):
        try:
            yield fh
        finally:
            fh.close()
        return
    raise KeyError(f"{Path(path).name} に見つからない: {name}")


def _decoded_lines(
    fh: IO[bytes], encoding: str = ENCODING, chunk: int = 1 << 22
) -> Iterator[str]:
    """バイナリストリームを行単位の文字列にする。

    `io.TextIOWrapper` は使えない。tar のストリーム読み(`r|gz`)が返すオブジェクトには
    `seekable()` が無く、ラップした時点で AttributeError になる。
    1行ずつ `readline()` する手もあるが、30GB級では呼び出し回数が効くので
    **4MBずつ読んで自前で分割する**。
    """
    buf = b""
    while True:
        block = fh.read(chunk)
        if not block:
            break
        buf += block
        lines = buf.split(b"\n")
        buf = lines.pop()          # 最後は次のブロックに続く可能性がある
        for line in lines:
            yield line.decode(encoding, "replace")
    if buf:
        yield buf.decode(encoding, "replace")


def _reader(lines: Iterator[str]):
    """TSV用のリーダ。**クォート解釈は必ず無効にする。**

    ★ここを既定のままにすると静かにデータが消える。
      特許庁のTSVは「引用符で囲む」形式ではなく、自由記述欄（非特許文献の書名・
      著者名など）に `"` がそのまま入る。csv の既定はこれを引用符の開始とみなし、
      次の `"` まで**改行をまたいで**1フィールドとして飲み込む。

      実測（`08/upd_non_p_bib.tsv`）:
        既定       2,122,924行（うち列数ズレ 1,080）
        QUOTE_NONE 2,539,241行（列数ズレ 0）
      → **416,317行（16%）が黙って消えていた。**
    """
    return csv.reader(lines, delimiter="\t", quoting=csv.QUOTE_NONE)


def iter_rows(fh: IO[bytes], encoding: str = ENCODING) -> Iterator[dict[str, str]]:
    """TSVを1行ずつ dict で返す（1行目をヘッダとして使う）。

    全行をメモリに載せない。列名は実データのものをそのまま使い、
    正準名への読み替えは `field_map.yaml` 側の責務にする。
    """
    reader = _reader(_decoded_lines(fh, encoding))
    try:
        header = next(reader)
    except StopIteration:
        return
    for row in reader:
        # 列数が合わない行も捨てない（欠けは空文字、余りは末尾に落とす）。
        # 落とすと「読めた件数」が静かに減り、突合で初めて気づくことになる
        if len(row) < len(header):
            row = row + [""] * (len(header) - len(row))
        yield dict(zip(header, row))


def iter_batches(
    fh: IO[bytes], size: int = 100_000, encoding: str = ENCODING
) -> Iterator[list[dict[str, str]]]:
    """TSVを一定件数ずつまとめて返す（Parquet書き出しの単位）。"""
    batch: list[dict[str, str]] = []
    for row in iter_rows(fh, encoding=encoding):
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def extract_to_staging(
    path: str | Path,
    wanted: Iterable[str] | Callable[[TarMember], bool],
    staging: str | Path,
    overwrite: bool = False,
) -> list[Path]:
    """必要なメンバーだけを staging へ出す。

    「パスを要求する相手」（外部ツールなど）向けの逃げ道。
    展開先は必ず作業用SSDの `staging/`。**変換が終わったら消す前提**の領域なので、
    ここに置いたものを唯一の原本にしないこと。

    既に同じサイズで存在すればスキップする（`overwrite=True` で強制）。
    """
    dest = Path(staging)
    dest.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    def _want(m: TarMember) -> bool:
        keep = wanted(m) if callable(wanted) else (m.name in set(wanted))
        if not keep:
            return False
        if overwrite:
            return True
        out = dest / m.name
        # 途中で電源が落ちた場合に備え、サイズが一致するものだけ「済み」とみなす
        return not (out.exists() and out.stat().st_size == m.size)

    for mem, fh in iter_selected(path, _want):
        out = dest / mem.name
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(out.suffix + ".part")
        with tmp.open("wb") as w:
            shutil.copyfileobj(fh, w, length=1 << 20)
        tmp.replace(out)   # 中断した半端なファイルを「済み」に見せない
        written.append(out)
    return written


def peek_columns(path: str | Path, name: str, encoding: str = ENCODING) -> list[str]:
    """1ファイルの列名だけを取る（`scripts/map_standard_data.py` と同じ見方）。"""
    with open_member(path, name) as fh:
        head = fh.readline().decode(encoding, "replace").rstrip("\r\n")
    return head.split("\t")
