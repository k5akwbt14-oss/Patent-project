"""メモリ上限を**OSに強制させて**からPythonを走らせるランチャ。

## なぜ必要か

2026-08-17、同じ日に3回OSごと落ちた。Windowsのイベントログ（System / ID 2004
Resource-Exhaustion-Detector）にこう残っている:

    python.exe (20872) consumed 55407710208 bytes   # 55.4GB
    python.exe (4380)  consumed 47613681664 bytes   # 47.6GB

実機はメモリ15.4GB + ページファイル18GB = コミット上限33GB しかない。
つまり **Pythonが上限の1.7倍を要求し、Windowsがページングで身動きを取れなくなり、
最後は電源断と同じ落ち方をした**（Kernel-Power 41 / EventLog 6008）。

ここで効かないもの:
- `settings.yaml` の `processing.max_rss_gb: 6` … これは**警告するだけで止めない**
- try/except MemoryError … 落ちているのはPythonではなく**OS**。例外は飛んでこない
- 「気をつけて書く」… 3回踏んだ。人間の注意力は対策ではない

効くのは1つだけ。**確保そのものを失敗させる**こと。

## やっていること

Windowsのジョブオブジェクトに `JobMemoryLimit` を設定し、自分自身をそこへ入れる。
以後この上限を超えるコミットは**カーネルが拒否**する。Pythonから見れば普通の
`MemoryError` / polarsから見れば `memory allocation failed` になり、
**プロセスだけが死ぬ**。OSは何事もなく生き残る。

上限は「物理メモリ」ではなく**コミット量**にかかる。今回膨らんだのがまさに
コミット量なので、ここを縛るのが正しい。

## 使い方

    python scripts/runcap.py scripts/app_smoke.py            # 既定 9GB
    python scripts/runcap.py -m patentpipe.cli all
    python scripts/runcap.py --gb 4 -m pytest tests/         # 上限を変える

`src/` は自動で `sys.path` に入るので、対象スクリプト側の小細工は要らない。
終了時に**ピークコミット量**を必ず出す。「危なかったのか、余裕だったのか」が
毎回残らないと、次にどこを直すべきか分からなくなる。
"""
from __future__ import annotations

import ctypes
import os
import runpy
import sys
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_GB = 9.0

# --- Win32 定義（pywin32に依存しない。標準のctypesだけで足りる） ---------------

SIZE_T = ctypes.c_size_t
ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong)]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", SIZE_T),
                ("MaximumWorkingSetSize", SIZE_T),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ULONG_PTR),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD)]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", SIZE_T),
                ("JobMemoryLimit", SIZE_T),
                ("PeakProcessMemoryUsed", SIZE_T),
                ("PeakJobMemoryUsed", SIZE_T)]


JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectExtendedLimitInformation = 9

_job_handle: int | None = None


def apply_cap(limit_bytes: int) -> None:
    """自プロセスにコミット上限をかける。これ以降、超過した確保は失敗する。"""
    global _job_handle
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                            ctypes.c_void_p, wintypes.DWORD]
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.GetCurrentProcess.restype = wintypes.HANDLE

    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW に失敗")

    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = (
        JOB_OBJECT_LIMIT_JOB_MEMORY
        | JOB_OBJECT_LIMIT_PROCESS_MEMORY
        # 子プロセス（multiprocessing・DuckDB等）を置き去りにしない。
        # 親が死んだあとも走り続ける孫が居ると、上限の意味がなくなる。
        | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    )
    info.JobMemoryLimit = limit_bytes
    info.ProcessMemoryLimit = limit_bytes
    if not k32.SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                                       ctypes.byref(info), ctypes.sizeof(info)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject に失敗")

    # Windows 8 以降はジョブが入れ子にできるので、既に何かのジョブ配下でも通る。
    if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject に失敗")
    _job_handle = job


def peak_bytes() -> int:
    """ジョブのピークコミット量。0 なら取得できなかった（表示を諦める）。"""
    if _job_handle is None:
        return 0
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                              ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.c_void_p]
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    if not k32.QueryInformationJobObject(_job_handle, JobObjectExtendedLimitInformation,
                                         ctypes.byref(info), ctypes.sizeof(info), None):
        return 0
    return int(info.PeakJobMemoryUsed)


def _limit_from_settings() -> float:
    """`config/settings.yaml` の `processing.max_rss_gb` を上限の既定に使う。

    設定ファイルは今まで「警告のしきい値」としてしか使われていなかった。
    同じ数字を**実際の上限**に流用して、二重管理を作らない。
    """
    try:
        import yaml  # 遅延import。ここで落ちても既定値で走れる
        cfg = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text("utf-8"))
        v = (cfg.get("processing") or {}).get("max_rss_gb")
        # 警告しきい値は作業メモリの目安なので、上限はそれより少し広く取る。
        # ぴったり同じにすると「警告が出た瞬間に死ぬ」ことになり、原因が読めない。
        return float(v) * 1.5 if v else DEFAULT_GB
    except Exception:
        return DEFAULT_GB


def main(argv: list[str]) -> int:
    gb = _limit_from_settings()
    if argv and argv[0] == "--gb":
        gb = float(argv[1])
        argv = argv[2:]
    if not argv:
        print(__doc__)
        return 2

    apply_cap(int(gb * 1024 ** 3))
    sys.path.insert(0, str(ROOT / "src"))

    if argv[0] == "-m":
        mod, rest = argv[1], argv[2:]
        sys.argv = [mod, *rest]
        target = f"-m {mod}"
    else:
        script = str(Path(argv[0]).resolve())
        sys.argv = [script, *argv[1:]]
        target = script
        mod = None

    print(f"[runcap] 上限 {gb:.1f}GB / 実行 {target}", flush=True)
    code = 0
    try:
        if mod:
            runpy.run_module(mod, run_name="__main__", alter_sys=True)
        else:
            runpy.run_path(sys.argv[0], run_name="__main__")
    except SystemExit as e:
        code = int(e.code or 0)
    except MemoryError:
        # ここに来たら**成功**。OSごと落ちる代わりに、プロセスだけが止まった。
        print(f"\n[runcap] 上限 {gb:.1f}GB に到達して停止した。"
              f"OSは無事。処理側のメモリの使い方を直すこと。", file=sys.stderr, flush=True)
        code = 137
    finally:
        peak = peak_bytes()
        if peak:
            print(f"[runcap] ピーク {peak / 1024 ** 3:.2f}GB / 上限 {gb:.1f}GB"
                  f" ({peak / (gb * 1024 ** 3) * 100:.0f}%)", flush=True)
    return code


if __name__ == "__main__":
    if os.name != "nt":
        sys.exit("runcap.py はWindows専用（ジョブオブジェクトを使う）")
    raise SystemExit(main(sys.argv[1:]))
