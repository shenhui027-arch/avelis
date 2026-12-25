"""运行中的实时过程（思考中的推理文字、正在执行的工具）。

步骤记录（AnalysisStep）只在一次模型调用或工具调用完成后写入；调用进行中，前端靠这里看到“正在做什么”：
模型流式返回的推理文字（DeepSeek 思考模式的 reasoning_content）与正文，以及正在执行的工具名与参数。

存在 Redis（与任务唤醒同一实例），键带过期时间，不是事实来源：丢失或 Redis 不可用只影响实时显示，
完整的推理文字仍随 model 步骤写入步骤记录。写入有节流；Redis 出错一次后本次运行不再尝试，不拖慢分析。
after_seq 是写入时已提交的最后一个步骤序号：前端只在还没有更新的步骤时显示这条实时状态，避免与已完成的步骤重复。
页面经运行详情（service.run_view）读取，与步骤记录同一套当前权限投影（view），不单独开放读取。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from avelis import cache
from avelis.db import utcnow
from avelis.lifecycle import register_shutdown

log = logging.getLogger(__name__)

TTL_SECONDS = 600
FLUSH_SECONDS = 0.5
MAX_CHARS = 32_000  # 实时显示只保留末尾这么多字；完整文字在步骤记录里
BACKOFF_SECONDS = 30  # Redis 出错后本进程暂停写入实时过程的时长
_unavailable_until = 0.0

_WAITERS_LOCK = threading.Lock()
_CHANNEL = "avelis:live"
_publish_lock = threading.Lock()
_publish_after = 0.0
_subscriber: threading.Thread | None = None
_subscriber_stop = threading.Event()


@dataclass
class _Waiter:
    condition: threading.Condition = field(default_factory=lambda: threading.Condition(_WAITERS_LOCK))
    generation: int = 0
    streams: int = 0


_WAITERS: dict[str, _Waiter] = {}


def _wake_local(run_id: str) -> None:
    with _WAITERS_LOCK:
        if entry := _WAITERS.get(run_id):
            entry.generation += 1
            entry.condition.notify_all()


def notify(run_id: str) -> None:
    global _publish_after
    _wake_local(run_id)
    with _publish_lock:
        if time.monotonic() < _publish_after:
            return
        try:
            _client().publish(_CHANNEL, json.dumps({"run_id": run_id, "origin": cache.worker_id()}))
        except Exception as exc:
            _publish_after = time.monotonic() + BACKOFF_SECONDS
            log.warning("发布分析进度失败：%s", type(exc).__name__)


def _receive(message: dict) -> None:
    if message.get("type") != "message":
        return
    try:
        data = json.loads(message["data"])
    except (KeyError, TypeError, ValueError):
        return
    if isinstance(data, dict) and isinstance(data.get("run_id"), str) and data.get("origin") != cache.worker_id():
        _wake_local(data["run_id"])


def _subscribe() -> None:
    while not _subscriber_stop.is_set():
        try:
            with _client().pubsub(ignore_subscribe_messages=True) as subscription:
                subscription.subscribe(_CHANNEL)
                while not _subscriber_stop.is_set():
                    message = subscription.get_message(timeout=1)
                    if message:
                        _receive(message)
        except Exception as exc:
            if _subscriber_stop.is_set():
                return
            log.warning("订阅分析进度失败：%s", type(exc).__name__)
            _subscriber_stop.wait(BACKOFF_SECONDS)


def stop_subscriber() -> None:
    """进程关停时先停订阅，再由 cache 关闭 Redis 客户端（lifecycle 逆序执行）。"""
    _subscriber_stop.set()
    thread = _subscriber
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=2)


def generation(run_id: str) -> int:
    with _WAITERS_LOCK:
        entry = _WAITERS.get(run_id)
        return entry.generation if entry is not None else 0


def acquire_waiter(run_id: str) -> int:
    with _WAITERS_LOCK:
        entry = _WAITERS.setdefault(run_id, _Waiter())
        entry.streams += 1
        return entry.generation


def wait_for_update(run_id: str, known_gen: int, timeout: float = 0.3) -> int:
    global _subscriber
    with _WAITERS_LOCK:
        if _subscriber is None or not _subscriber.is_alive():
            _subscriber_stop.clear()
            _subscriber = threading.Thread(target=_subscribe, name="avelis-live", daemon=True)
            _subscriber.start()
            register_shutdown("live", stop_subscriber)
        entry = _WAITERS.setdefault(run_id, _Waiter())
        entry.condition.wait_for(lambda: entry.generation != known_gen, timeout=max(timeout, 0.01))
        return entry.generation


def release_waiter(run_id: str) -> None:
    with _WAITERS_LOCK:
        entry = _WAITERS.get(run_id)
        if entry is not None:
            entry.streams -= 1
            if entry.streams <= 0:
                del _WAITERS[run_id]


def _key(run_id: str) -> str:
    return f"avelis:analysis:live:{run_id}"


def _client():
    return cache.client()


class LiveSink:
    """一次运行的实时状态写入器；由执行者（worker）在持有执行权时使用。"""

    def __init__(self, run_id: str, client: Any = None):
        self.run_id = run_id
        self._client = client
        self.disabled = False
        self._state: dict[str, Any] | None = None
        self._flushed = 0.0
        self._lock = threading.Lock()

    def _redis(self):
        if self._client is None:
            self._client = _client()
        return self._client

    def _write(self, state: dict[str, Any] | None) -> None:
        global _unavailable_until
        if self.disabled or time.monotonic() < _unavailable_until:
            return
        try:
            if state is None:
                self._redis().delete(_key(self.run_id))
            else:
                self._redis().set(_key(self.run_id), json.dumps(state, ensure_ascii=False, default=str), ex=TTL_SECONDS)
        except Exception as exc:  # noqa: BLE001 - 实时显示可有可无，不能影响分析
            self.disabled = True
            _unavailable_until = time.monotonic() + BACKOFF_SECONDS
            log.warning("分析 %s 的实时过程写入失败，本次运行不再写入：%s", self.run_id, type(exc).__name__)
        self._flushed = time.monotonic()
        notify(self.run_id)

    def model_started(self, after_seq: int) -> None:
        with self._lock:
            self._state = {
                "phase": "model",
                "after_seq": after_seq,
                "started_at": utcnow().isoformat(),
                "thinking": "",
                "text": "",
            }
            self._write(self._state)

    def model_delta(self, thinking: str, text: str, *, force: bool = False) -> None:
        """累计到目前为止的推理文字与正文；按节流间隔写入。"""
        with self._lock:
            if self._state is None or self._state.get("phase") != "model":
                return
            self._state["thinking"] = thinking[-MAX_CHARS:]
            self._state["text"] = text[-MAX_CHARS:]
            if force or time.monotonic() - self._flushed >= FLUSH_SECONDS:
                self._write(self._state)

    def tool_started(self, after_seq: int, name: str, args: Any) -> None:
        with self._lock:
            self._state = {
                "phase": "tool",
                "after_seq": after_seq,
                "started_at": utcnow().isoformat(),
                "tool": name,
                "args": args if isinstance(args, dict) else {},
            }
            self._write(self._state)

    def ui_preview(self, after_seq: int, preview: dict[str, Any]) -> None:
        """推送经后端校验的只读流式 UI 预览帧（不改变已落库步骤）。"""
        with self._lock:
            base = (
                dict(self._state)
                if isinstance(self._state, dict)
                else {
                    "phase": "tool",
                    "after_seq": after_seq,
                    "started_at": utcnow().isoformat(),
                    "tool": "show_ui",
                    "args": {},
                }
            )
            base["after_seq"] = after_seq
            base["ui_preview"] = preview
            self._state = base
            self._write(self._state)

    def notice(self, after_seq: int, kind: str, message: str, detail: dict[str, Any] | None = None) -> None:
        """推送运行中提示或重试通知（如 failover/retry、上下文压缩、追问已采纳）。"""
        with self._lock:
            base = (
                dict(self._state)
                if isinstance(self._state, dict)
                else {
                    "phase": "model",
                    "after_seq": after_seq,
                    "started_at": utcnow().isoformat(),
                    "thinking": "",
                    "text": "",
                }
            )
            notices = list(base.get("notices") or [])
            notices.append(
                {
                    "kind": kind,
                    "message": message,
                    "at": utcnow().isoformat(),
                    **({"detail": detail} if detail else {}),
                }
            )
            base["notices"] = notices[-16:]
            self._state = base
            self._write(self._state)

    def clear(self) -> None:
        with self._lock:
            self._state = None
            self._write(None)


def read(run_id: str) -> dict[str, Any] | None:
    global _unavailable_until
    if time.monotonic() < _unavailable_until:
        return None
    try:
        raw = _client().get(_key(run_id))
    except Exception as exc:  # noqa: BLE001
        _unavailable_until = time.monotonic() + BACKOFF_SECONDS
        log.warning("读取分析 %s 的实时过程失败：%s", run_id, type(exc).__name__)
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def view(
    state: dict[str, Any] | None, *, restricted: bool, project_args: Callable[[dict], dict]
) -> dict[str, Any] | None:
    """运行详情里的实时过程：与步骤记录同一套当前权限投影。有任何来源当前不可读时，推理文字与正文一律不返回
    （它们可能复述任意来源的数据），工具参数只保留 project_args 认可的结构字段。内容不完整时当作没有。"""
    if not state or state.get("phase") not in ("model", "tool"):
        return None
    after_seq, started_at = state.get("after_seq"), state.get("started_at")
    if not isinstance(after_seq, int) or not isinstance(started_at, str):
        return None
    try:
        started = datetime.fromisoformat(started_at)
    except ValueError:
        return None
    if started.tzinfo is not None:  # 元数据库时间统一按 UTC 无时区保存
        started = started.astimezone(timezone.utc).replace(tzinfo=None)
    args = state.get("args") if isinstance(state.get("args"), dict) else {}
    text = {key: state.get(key) if isinstance(state.get(key), str) else None for key in ("thinking", "text")}
    preview = state.get("ui_preview") if isinstance(state.get("ui_preview"), dict) else None
    notices = state.get("notices") if isinstance(state.get("notices"), list) else []
    return {
        "phase": state["phase"],
        "after_seq": after_seq,
        "started_at": started_at,
        "elapsed_ms": max(0, int((utcnow() - started).total_seconds() * 1000)),
        "tool": state.get("tool") if isinstance(state.get("tool"), str) else None,
        "args": project_args(args) if restricted else args,
        "thinking": None if restricted else text["thinking"],
        "text": None if restricted else text["text"],
        "ui_preview": None if restricted else preview,
        "notices": [] if restricted else notices,
        "restricted": restricted,
    }


def clear(run_id: str) -> None:
    LiveSink(run_id).clear()
