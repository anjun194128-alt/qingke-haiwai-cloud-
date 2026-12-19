# -*- coding: utf-8 -*-
"""单实例/单窗口守卫（2026-10-13 用户指令「以后一个窗户就行」）

只读磁盘 + 写锁/标记文件，不联网、不调用任何微信接口。

用法:
  python instance_guard.py status  <batch>    # 只读查状态
  python instance_guard.py acquire <batch>    # 抢占实例锁
  python instance_guard.py deliver <batch>    # 标记已交付并释锁
  python instance_guard.py release <batch>    # 异常退出时释锁

退出码:
  0 = 可继续（NEW / TAKEOVER / 操作成功）
  3 = 已被另一实例占用（LOCKED）-> 立刻退出，不写文件不交付
  4 = 本批已交付过（DELIVERED）  -> 立刻退出，不重复交付
"""
import json
import os
import socket
import sys
import time
from pathlib import Path

APP = Path(r"D:/Users/XYDN/Documents/ps出图")
LOCK_DIR = APP / ".aws-article" / "tmp"
LOCK_TTL_SEC = 3 * 3600  # 3 小时

RC_OK, RC_LOCKED, RC_DELIVERED = 0, 3, 4


def _lock_path(batch: str) -> Path:
    return LOCK_DIR / f"instance-lock-{batch}.json"


def _delivered_path(batch: str) -> Path:
    return APP / batch / ".delivered.json"


def _read_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _instance_id() -> str:
    return f"pid{os.getpid()}-{int(time.time())}"


def _now() -> float:
    return time.time()


def _fmt(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def status(batch: str) -> tuple:
    """返回 (state, detail)"""
    delivered = _read_json(_delivered_path(batch))
    if delivered:
        return "DELIVERED", f"交付于 {delivered.get('delivered_at_str', '?')} by {delivered.get('instance_id', '?')}"

    lock = _read_json(_lock_path(batch))
    if not lock:
        return "NEW", "无锁、无交付标记"

    age = _now() - float(lock.get("started_at", 0))
    if age > LOCK_TTL_SEC:
        return "TAKEOVER", f"陈旧锁（{age / 3600:.1f} 小时前，>3 小时）可接管"
    return "LOCKED", (
        f"新鲜锁（{age / 60:.0f} 分钟前）by {lock.get('instance_id', '?')}，"
        f"host={lock.get('host', '?')}"
    )


def acquire(batch: str) -> int:
    state, detail = status(batch)
    if state == "DELIVERED":
        print(f"[guard] DELIVERED - {detail}")
        print("[guard] 本批已交付，本窗口退出；不重跑、不重复交付。")
        return RC_DELIVERED
    if state == "LOCKED":
        print(f"[guard] LOCKED - {detail}")
        print("[guard] 另一实例正在生产本批，本窗口退出；不写文件、不交付。")
        return RC_LOCKED

    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "batch": batch,
        "instance_id": _instance_id(),
        "started_at": _now(),
        "started_at_str": _fmt(_now()),
        "host": socket.gethostname(),
        "takeover": state == "TAKEOVER",
    }
    _lock_path(batch).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[guard] ACQUIRED - {state}: {detail}")
    return RC_OK


def deliver(batch: str) -> int:
    payload = _read_json(_lock_path(batch)) or {}
    marker = {
        "batch": batch,
        "delivered_at": _now(),
        "delivered_at_str": _fmt(_now()),
        "instance_id": payload.get("instance_id", _instance_id()),
        "preview": f"preview-{batch.split('daily-three-')[-1]}-daily-three.html",
    }
    dp = _delivered_path(batch)
    dp.parent.mkdir(parents=True, exist_ok=True)
    if dp.is_dir():  # 兼容早前误建目录的残留
        import shutil
        shutil.rmtree(dp)
    dp.write_text(json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8")
    release(batch, quiet=True)
    print(f"[guard] DELIVERED-MARKED - {marker['delivered_at_str']}")
    return RC_OK


def release(batch: str, quiet: bool = False) -> int:
    p = _lock_path(batch)
    try:
        p.unlink()
        if not quiet:
            print("[guard] RELEASED")
    except FileNotFoundError:
        if not quiet:
            print("[guard] 无锁可释")
    return RC_OK


def main() -> int:
    if len(sys.argv) < 3:
        print(__doc__)
        return 2
    cmd, batch = sys.argv[1], sys.argv[2]
    if cmd == "status":
        state, detail = status(batch)
        print(f"[guard] {state} - {detail}")
        return RC_OK if state in ("NEW", "TAKEOVER") else (RC_LOCKED if state == "LOCKED" else RC_DELIVERED)
    if cmd == "acquire":
        return acquire(batch)
    if cmd == "deliver":
        return deliver(batch)
    if cmd == "release":
        return release(batch)
    print(f"未知命令: {cmd}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
