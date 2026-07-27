"""長時間バッチの実行基盤: 進捗表示・メモリ監視・原子的書き込み・空き容量チェック。

なぜ必要か:
  実データは約3TB・処理は数時間〜十数時間に及ぶ。この規模では
    「途中で落ちる」「メモリを食い潰す」「書きかけのファイルが残る」
  が必ず起きる。起きる前提で、**壊さない・やり直せる・状況が見える**を担保する。

提供するもの:
  atomic_write_bytes / atomic_write_parquet
      同一ディレクトリの一時ファイルへ書いてから os.replace で差し替える。
      Kill されても中途半端なファイルを残さない（Parquetの破損＝全損に直結する）。
  Progress
      経過・処理速度・残り時間・RSSを1行で更新表示。総数不明でも動く。
  rss_mb / check_memory
      現在の常駐メモリ。上限（既定6GB）を超えたら警告を出す（開発機は8GB想定）。
  check_disk_space
      開始前に空き容量を確認。足りないまま走らせて数時間後に死ぬのを防ぐ。
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

_DEFAULT_MAX_RSS_GB = 6.0
_DEFAULT_MIN_FREE_GB = 20.0


# --- 原子的書き込み -------------------------------------------------------

def atomic_write_bytes(path: Path, data: bytes) -> Path:
    """同ディレクトリの一時ファイル経由で差し替える（中途半端なファイルを残さない）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)  # 同一ボリューム内なら原子的
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return path


def atomic_write_parquet(df, path: Path, compression: str = "zstd") -> Path:
    """Parquetを原子的に書く。書き込み中にKillされても既存ファイルは壊れない。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    try:
        df.write_parquet(tmp, compression=compression)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return path


# --- メモリ ---------------------------------------------------------------

def rss_mb() -> float | None:
    """現プロセスの常駐メモリ(MB)。取得できない環境では None。"""
    try:  # psutil があれば最優先
        import psutil  # type: ignore

        return psutil.Process().memory_info().rss / (1024 * 1024)
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _PMC()
            counters.cb = ctypes.sizeof(_PMC)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            ):
                return counters.WorkingSetSize / (1024 * 1024)
        except Exception:
            return None
    try:  # Linux/macOS
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return peak / 1024 if sys.platform != "darwin" else peak / (1024 * 1024)
    except Exception:
        return None


def check_memory(max_gb: float = _DEFAULT_MAX_RSS_GB) -> str | None:
    """上限超過なら警告文を返す（超えていなければ None）。"""
    mb = rss_mb()
    if mb is None:
        return None
    if mb / 1024 > max_gb:
        return (
            f"メモリ使用量が {mb / 1024:.1f}GB（上限 {max_gb:.1f}GB）を超えました。"
            "settings.yaml の processing.streaming を true にする、"
            "またはチャンクを小さくしてください。"
        )
    return None


# --- ディスク -------------------------------------------------------------

def check_disk_space(path: Path, min_free_gb: float = _DEFAULT_MIN_FREE_GB) -> str | None:
    """書き込み先の空き容量を確認。不足なら警告文を返す。"""
    target = path
    while not target.exists() and target.parent != target:
        target = target.parent
    try:
        usage = shutil.disk_usage(target)
    except OSError:
        return None
    free_gb = usage.free / (1024 ** 3)
    if free_gb < min_free_gb:
        return (
            f"空き容量が {free_gb:.1f}GB しかありません（推奨 {min_free_gb:.0f}GB以上）: {target}。"
            "処理途中でディスクフルになると数時間が無駄になります。"
        )
    return None


# --- 進捗 -----------------------------------------------------------------

def _hms(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Progress:
    """1行更新の進捗表示。総数(total)が不明でも動く（その場合ETAは出さない）。

    端末に直接出ている時だけ \\r で上書きし、リダイレクト時は
    一定間隔で改行付きに切り替える（ログが1行に潰れないように）。
    """

    def __init__(self, label: str, total: int | None = None, interval: float = 1.0,
                 stream=None):
        self.label = label
        self.total = total
        self.interval = interval
        self.stream = stream or sys.stdout
        self.start = time.monotonic()
        self._last = 0.0
        self.units = 0      # 処理済みチャンク数
        self.rows = 0       # 処理済み行数
        self._tty = bool(getattr(self.stream, "isatty", lambda: False)())

    def update(self, units: int = 0, rows: int = 0, force: bool = False) -> None:
        self.units += units
        self.rows += rows
        now = time.monotonic()
        if not force and (now - self._last) < self.interval:
            return
        self._last = now
        self.stream.write(("\r" if self._tty else "") + self._line() + ("" if self._tty else "\n"))
        self.stream.flush()

    def _line(self) -> str:
        elapsed = time.monotonic() - self.start
        rate = self.rows / elapsed if elapsed > 0 else 0
        parts = [f"[{self.label}]"]
        if self.total:
            pct = self.units / self.total * 100
            parts.append(f"{self.units}/{self.total} ({pct:.0f}%)")
            if self.units:
                eta = elapsed / self.units * (self.total - self.units)
                parts.append(f"残り 約{_hms(eta)}")
        else:
            parts.append(f"{self.units} チャンク")
        parts.append(f"{self.rows:,} 行")
        parts.append(f"{rate:,.0f} 行/秒")
        parts.append(f"経過 {_hms(elapsed)}")
        mb = rss_mb()
        if mb is not None:
            parts.append(f"メモリ {mb / 1024:.1f}GB")
        return " · ".join(parts) + ("   " if self._tty else "")

    def done(self, note: str = "") -> None:
        self.update(force=True)
        if self._tty:
            self.stream.write("\n")
        if note:
            self.stream.write(f"[{self.label}] {note}\n")
        self.stream.flush()

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.start
