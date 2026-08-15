"""整理標準化データのISOイメージを、マウントせずに読むための層。

整理標準化データはHDD上に .ISO/.BIN のディスクイメージ1,135本として存在する
（合計1,691GB／収録は出願・サーチ・登録・審判・引用文献・IPCの6マスタ）。
SSDへ生コピーできる量ではないため、**HDDから直接ストリームで読む**のがこの層の役割。

## 原本を絶対に壊さない
HDDは変換後に保管する唯一の原本なので、この層は **D: に一切書き込まない**。
規格違反イメージの補正はメモリ上のコピーに対してのみ行い、
Windowsマウントを使う場合も必ず ReadOnly で開き、finally で確実にアンマウントする。

## 3段フォールバック（実測: 1,135本すべてがこのいずれかで読める）
1. pycdlib で直接開く ......................... 1,133本
2. メモリ上で規格違反を補正して開く ........... `P2015-34(01_01)20151125.ISO`
   （UDF領域が空なのに UDF 宣言(BEA01)がある／file structure version が 0）
3. Windows標準のマウント（管理者権限不要） .... `P2014-21(01_01)20150121.ISO`
   （パステーブルのLE/BE不一致。焼き付けツールの不良で pycdlib が厳格に弾く）

3段目は1本あたりのコストが高いので、必ず1→2→3の順に落ちること。
"""
from __future__ import annotations

import io
import re
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Iterator

import pycdlib

SECTOR = 2048
FSV_OFFSET = 881  # ボリューム記述子内 file structure version の相対位置
VD_SCAN_SECTORS = range(16, 64)

# ISO内パスの版番号サフィックス（Joliet/ISO9660 の "...;1"）
_VERSION_SUFFIX = re.compile(r";\d+$")

# /patent/<master>/contents/dataNNNN/NNNN.<ext> の <master>
_MASTER_RE = re.compile(r"^/patent/([^/]+)/", re.I)


def strip_version(path: str) -> str:
    """"/patent/appm/contents/data0001/0001.xml;1" → 同 ";1" なし。"""
    return _VERSION_SUFFIX.sub("", path)


def master_of(path: str) -> str | None:
    """ISO内パスから収録マスタ名（appm/searchm/registrm/appealm/cdocm/ipcm）を取る。"""
    m = _MASTER_RE.match(path)
    return m.group(1).lower() if m else None


@dataclass(frozen=True)
class IsoMember:
    """ISO内の1ファイル。"""

    path: str  # ISO内の絶対パス（版番号サフィックス除去済み）
    size: int
    master: str | None  # appm / searchm / registrm / appealm / cdocm / ipcm

    @property
    def ext(self) -> str:
        return self.path.rsplit(".", 1)[-1].lower() if "." in self.path else ""


def _repair_in_memory(data: bytearray) -> list[str]:
    """規格違反の記述子をメモリ上だけで直す。戻り値は適用した補正の説明。"""
    notes: list[str] = []
    for i in VD_SCAN_SECTORS:
        base = i * SECTOR
        if base + SECTOR > len(data):
            break
        ident = bytes(data[base + 1 : base + 6])
        vd_type = data[base]
        if ident == b"CD001" and vd_type in (1, 2) and data[base + FSV_OFFSET] != 1:
            notes.append(f"sector{i}: file structure version {data[base + FSV_OFFSET]}→1")
            data[base + FSV_OFFSET] = 1
        elif ident == b"BEA01":
            # UDF領域が空なのに UDF 宣言だけある画像。宣言を潰して ISO9660 として読む。
            data[base + 1 : base + 6] = b"XXXXX"
            notes.append(f"sector{i}: UDF宣言(BEA01)を無効化")
    return notes


class _Backend:
    """ISOの読み口。pycdlib版とWindowsマウント版で同じ形を持つ。"""

    def members(self) -> list[IsoMember]:
        raise NotImplementedError

    def open(self, path: str) -> IO[bytes]:
        raise NotImplementedError

    def close(self) -> None:
        pass


class _PyCdlibBackend(_Backend):
    def __init__(self, iso: pycdlib.PyCdlib, note: str):
        self._iso = iso
        self.note = note
        if iso.has_joliet():
            self._facade = iso.get_joliet_facade()
        elif iso.has_rock_ridge():
            self._facade = iso.get_rock_ridge_facade()
        elif iso.has_udf():
            self._facade = iso.get_udf_facade()
        else:
            self._facade = iso.get_iso9660_facade()

    def members(self) -> list[IsoMember]:
        out: list[IsoMember] = []
        for dirname, _dirs, files in self._facade.walk("/"):
            base = dirname.rstrip("/")
            for f in files:
                raw = f"{base}/{f}"
                try:
                    size = self._facade.get_record(raw).get_data_length()
                except Exception:  # noqa: BLE001 - 一覧化でこけても他を捨てない
                    size = -1
                clean = strip_version(raw)
                out.append(IsoMember(path=clean, size=size, master=master_of(clean)))
        return out

    def open(self, path: str) -> IO[bytes]:
        """ISO内の1ファイルを読む。

        ★**I/Oエラーを「見つからない」と偽らないこと。**
        以前ここは全例外を握り潰して `KeyError('ISO内に見つからない')` にしていた。
        そのため2026-08-14の通し実行で、USB HDDの一過性I/Oエラー
        （Windowsシステムログに Event ID 51 が86件）が
        「ファイルが無い」として記録され、ディスクの焼き損じを疑って
        原因究明が大きく遠回りした。実際はディスクは健全で、
        同じファイルが後から普通に読めた。

        パスの候補違い（`;1` の有無）だけを次の候補へ進める理由にし、
        I/Oエラーはそのまま投げる。呼び出し側が再試行できるようにするため。
        """
        last: Exception | None = None
        # 版番号サフィックスの有無どちらでも引けるようにする。
        # UDFファサードのイメージには `;1` は存在しないので、
        # 「無い」ことは異常ではなく候補違いにすぎない
        for candidate in (path, f"{path};1"):
            buf = io.BytesIO()
            try:
                self._facade.get_file_from_iso_fp(buf, candidate)
                buf.seek(0)
                return buf
            except OSError:
                raise            # ★読み取り障害。握り潰さない
            except Exception as e:  # noqa: BLE001 - パス候補違いのみ次へ
                last = e
        raise KeyError(f"ISO内に見つからない: {path}") from last

    def close(self) -> None:
        self._iso.close()


class _WindowsMountBackend(_Backend):
    """Windows標準の Mount-DiskImage で読む最終手段。必ず ReadOnly＋確実にアンマウント。"""

    def __init__(self, iso_path: Path):
        self.note = "Windowsマウント"
        self._iso_path = iso_path
        self._drive = self._mount(iso_path)

    @staticmethod
    def _ps(script: str) -> str:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise OSError(f"PowerShell失敗: {proc.stderr.strip()}")
        return proc.stdout.strip()

    def _mount(self, iso_path: Path) -> str:
        drive = self._ps(
            "$i = Mount-DiskImage -ImagePath '{p}' -Access ReadOnly -PassThru -ErrorAction Stop; "
            "($i | Get-Volume).DriveLetter".format(p=str(iso_path).replace("'", "''"))
        )
        if not drive:
            raise OSError(f"マウントしたがドライブ文字が取れない: {iso_path}")
        return drive

    def _root(self) -> Path:
        return Path(f"{self._drive}:/")

    def members(self) -> list[IsoMember]:
        out: list[IsoMember] = []
        root = self._root()
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            rel = "/" + p.relative_to(root).as_posix()
            out.append(IsoMember(path=rel, size=p.stat().st_size, master=master_of(rel)))
        return out

    def open(self, path: str) -> IO[bytes]:
        target = self._root() / path.lstrip("/")
        return target.open("rb")

    def close(self) -> None:
        try:
            self._ps(
                "Dismount-DiskImage -ImagePath '{p}' | Out-Null".format(
                    p=str(self._iso_path).replace("'", "''")
                )
            )
        except OSError:
            # アンマウント失敗を握り潰すと次回マウントが詰まるので、最低限は残す
            pass


class IsoImage:
    """1本のISOイメージ。`with IsoImage(path) as iso:` で使う。

    `iso.note` に「どの段で開けたか」が入る。P4の全件変換ではこれを台帳に残し、
    2段目・3段目を要したイメージを後から数えられるようにする。
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._backend: _Backend | None = None
        self.note: str = ""

    # -- 開き方3段 --------------------------------------------------------

    def _try_direct(self) -> _Backend | None:
        iso = pycdlib.PyCdlib()
        try:
            iso.open(str(self.path))
        except Exception:  # noqa: BLE001 - 次の段へ落とすだけ
            try:
                iso.close()
            except Exception:  # noqa: BLE001
                pass
            return None
        return _PyCdlibBackend(iso, note="直読み")

    def _try_repaired(self) -> _Backend | None:
        try:
            data = bytearray(self.path.read_bytes())
        except OSError:
            return None
        notes = _repair_in_memory(data)
        if not notes:
            return None
        iso = pycdlib.PyCdlib()
        try:
            iso.open_fp(io.BytesIO(bytes(data)))
        except Exception:  # noqa: BLE001
            try:
                iso.close()
            except Exception:  # noqa: BLE001
                pass
            return None
        return _PyCdlibBackend(iso, note="メモリ補正(" + " / ".join(notes) + ")")

    def _try_mount(self) -> _Backend | None:
        try:
            return _WindowsMountBackend(self.path)
        except OSError:
            return None

    def open(self) -> "IsoImage":
        for attempt in (self._try_direct, self._try_repaired, self._try_mount):
            backend = attempt()
            if backend is not None:
                self._backend = backend
                self.note = getattr(backend, "note", "")
                return self
        raise OSError(f"3段すべてで開けなかった: {self.path}")

    # -- 利用 --------------------------------------------------------------

    @property
    def backend(self) -> _Backend:
        if self._backend is None:
            raise RuntimeError("open() していない")
        return self._backend

    def members(self, master: str | None = None, ext: str | None = None) -> list[IsoMember]:
        """収録ファイル一覧。master/ext で絞れる（例: master='appm', ext='xml'）。"""
        out = self.backend.members()
        if master:
            out = [m for m in out if m.master == master.lower()]
        if ext:
            out = [m for m in out if m.ext == ext.lower()]
        return sorted(out, key=lambda m: m.path)

    def masters(self) -> dict[str, int]:
        """収録マスタ→バイト数。"""
        agg: dict[str, int] = {}
        for m in self.backend.members():
            if m.master:
                agg[m.master] = agg.get(m.master, 0) + max(m.size, 0)
        return dict(sorted(agg.items()))

    @contextmanager
    def open_member(self, member: IsoMember | str) -> Iterator[IO[bytes]]:
        """ISO内の1ファイルをバイナリで開く。"""
        path = member.path if isinstance(member, IsoMember) else member
        fh = self.backend.open(path)
        try:
            yield fh
        finally:
            fh.close()

    @contextmanager
    def member_as_tempfile(self, member: IsoMember | str, dir: str | Path | None = None) -> Iterator[Path]:
        """ISO内の1ファイルを一時ファイルへ出す（lxml など「パス」を要る相手向け）。

        置き場は必ず作業用SSD側。HDDには絶対に書かない。
        """
        path = member.path if isinstance(member, IsoMember) else member
        suffix = "." + (path.rsplit(".", 1)[-1] if "." in path else "bin")
        tmp = tempfile.NamedTemporaryFile(suffix=suffix, dir=str(dir) if dir else None, delete=False)
        try:
            with self.backend.open(path) as src:
                while chunk := src.read(1 << 20):
                    tmp.write(chunk)
            tmp.close()
            yield Path(tmp.name)
        finally:
            tmp.close()
            Path(tmp.name).unlink(missing_ok=True)

    def close(self) -> None:
        if self._backend is not None:
            self._backend.close()
            self._backend = None

    def __enter__(self) -> "IsoImage":
        return self.open()

    def __exit__(self, *exc) -> None:
        self.close()


def iter_images(root: str | Path) -> Iterator[Path]:
    """整理標準化のイメージを列挙する。

    **拡張子は .ISO だけではない**: 11本が .BIN（通番99の追補版）。
    ここを .iso 決め打ちにすると静かに取りこぼすので、両方を拾う。
    """
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and p.suffix.upper() in (".ISO", ".BIN"):
            yield p
