"""Thread-safe in-memory Redis test double with atomic pipeline, pub/sub, locks, and fault injection."""

from __future__ import annotations

import fnmatch
import math
import queue
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import redis


class _InMemoryLock:
    def __init__(
        self,
        store: InMemoryRedis,
        name: str,
        timeout: float | None = None,
        blocking: bool = True,
        blocking_timeout: float | None = None,
    ) -> None:
        self._store = store
        self._name = name
        self._timeout = timeout
        self._blocking = blocking
        self._blocking_timeout = blocking_timeout
        self._token = uuid.uuid4().hex
        self._owned = False

    def acquire(self, blocking: bool | None = None, blocking_timeout: float | None = None) -> bool:
        self._store._check_failure()
        should_block = self._blocking if blocking is None else blocking
        wait_limit = self._blocking_timeout if blocking_timeout is None else blocking_timeout
        deadline = None if wait_limit is None else time.monotonic() + wait_limit
        while True:
            with self._store._lock:
                self._store._check_failure()
                now = time.time()
                existing = self._store._locks.get(self._name)
                if existing is not None and existing[1] <= now:
                    self._store._locks.pop(self._name, None)
                    existing = None
                if existing is None:
                    exp = now + (self._timeout if self._timeout is not None else 3600.0)
                    self._store._locks[self._name] = (self._token, exp)
                    self._owned = True
                    return True
            if not should_block:
                return False
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(0.01)

    def release(self) -> None:
        self._store._check_failure()
        with self._store._lock:
            existing = self._store._locks.get(self._name)
            if existing is None or existing[0] != self._token:
                raise redis.exceptions.LockError("Cannot release an unlocked or non-owned lock")
            self._store._locks.pop(self._name, None)
            self._owned = False

    def __enter__(self) -> _InMemoryLock:
        if not self.acquire():
            raise redis.exceptions.LockError(f"Could not acquire lock {self._name}")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._owned:
            try:
                self.release()
            except redis.exceptions.LockError:
                pass


class _InMemoryPubSub:
    def __init__(self, store: InMemoryRedis, ignore_subscribe_messages: bool = False) -> None:
        self._store = store
        self._ignore_subscribe_messages = ignore_subscribe_messages
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._channels: set[str] = set()
        self._closed = False

    def subscribe(self, *channels: str) -> None:
        self._store._check_failure()
        with self._store._lock:
            for channel in channels:
                self._channels.add(channel)
                subs = self._store._channels.setdefault(channel, [])
                if self._queue not in subs:
                    subs.append(self._queue)
                if not self._ignore_subscribe_messages:
                    self._queue.put({"type": "subscribe", "channel": channel, "data": len(self._channels)})

    def unsubscribe(self, *channels: str) -> None:
        self._store._check_failure()
        with self._store._lock:
            targets = list(channels) if channels else list(self._channels)
            for channel in targets:
                self._channels.discard(channel)
                subs = self._store._channels.get(channel, [])
                if self._queue in subs:
                    subs.remove(self._queue)
                if not self._ignore_subscribe_messages:
                    self._queue.put({"type": "unsubscribe", "channel": channel, "data": len(self._channels)})

    def get_message(self, ignore_subscribe_messages: bool = False, timeout: float = 0.0) -> dict[str, Any] | None:
        self._store._check_failure()
        ignore = ignore_subscribe_messages or self._ignore_subscribe_messages
        deadline = time.monotonic() + max(timeout, 0.0)
        while True:
            remaining = max(deadline - time.monotonic(), 0.0) if timeout > 0 else 0.0
            try:
                msg = self._queue.get(timeout=remaining if timeout > 0 else 0.0)
            except queue.Empty:
                return None
            if ignore and msg.get("type") in ("subscribe", "unsubscribe"):
                if timeout <= 0 and self._queue.empty():
                    return None
                continue
            return msg

    def listen(self) -> Iterator[dict[str, Any]]:
        while not self._closed:
            msg = self.get_message(timeout=0.05)
            if msg is not None:
                yield msg

    def close(self) -> None:
        self._closed = True
        with self._store._lock:
            for channel in list(self._channels):
                subs = self._store._channels.get(channel, [])
                if self._queue in subs:
                    subs.remove(self._queue)
            self._channels.clear()


class _InMemoryPipeline:
    def __init__(self, store: InMemoryRedis, transaction: bool = True) -> None:
        self._store = store
        self._transaction = transaction
        self._commands: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __enter__(self) -> _InMemoryPipeline:
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self._commands.clear()

    def _enqueue(self, op: str, *args: Any, **kwargs: Any) -> _InMemoryPipeline:
        self._commands.append((op, args, kwargs))
        return self

    def get(self, name: str) -> _InMemoryPipeline:
        return self._enqueue("get", name)

    def set(self, name: str, value: Any, **kwargs: Any) -> _InMemoryPipeline:
        return self._enqueue("set", name, value, **kwargs)

    def exists(self, *names: str) -> _InMemoryPipeline:
        return self._enqueue("exists", *names)

    def incr(self, name: str, amount: int = 1) -> _InMemoryPipeline:
        return self._enqueue("incr", name, amount)

    def incrby(self, name: str, amount: int = 1) -> _InMemoryPipeline:
        return self._enqueue("incrby", name, amount)

    def decr(self, name: str, amount: int = 1) -> _InMemoryPipeline:
        return self._enqueue("decr", name, amount)

    def expire(
        self,
        name: str,
        time_s: int,
        nx: bool = False,
        xx: bool = False,
        gt: bool = False,
        lt: bool = False,
    ) -> _InMemoryPipeline:
        return self._enqueue("expire", name, time_s, nx=nx, xx=xx, gt=gt, lt=lt)

    def pexpire(
        self,
        name: str,
        time_ms: int,
        nx: bool = False,
        xx: bool = False,
        gt: bool = False,
        lt: bool = False,
    ) -> _InMemoryPipeline:
        return self._enqueue("pexpire", name, time_ms, nx=nx, xx=xx, gt=gt, lt=lt)

    def ttl(self, name: str) -> _InMemoryPipeline:
        return self._enqueue("ttl", name)

    def delete(self, *names: str) -> _InMemoryPipeline:
        return self._enqueue("delete", *names)

    def sadd(self, name: str, *values: Any) -> _InMemoryPipeline:
        return self._enqueue("sadd", name, *values)

    def srem(self, name: str, *values: Any) -> _InMemoryPipeline:
        return self._enqueue("srem", name, *values)

    def smembers(self, name: str) -> _InMemoryPipeline:
        return self._enqueue("smembers", name)

    def sismember(self, name: str, value: Any) -> _InMemoryPipeline:
        return self._enqueue("sismember", name, value)

    def rpush(self, name: str, *values: Any) -> _InMemoryPipeline:
        return self._enqueue("rpush", name, *values)

    def lpush(self, name: str, *values: Any) -> _InMemoryPipeline:
        return self._enqueue("lpush", name, *values)

    def lpop(self, name: str) -> _InMemoryPipeline:
        return self._enqueue("lpop", name)

    def rpop(self, name: str) -> _InMemoryPipeline:
        return self._enqueue("rpop", name)

    def llen(self, name: str) -> _InMemoryPipeline:
        return self._enqueue("llen", name)

    def lrange(self, name: str, start: int, end: int) -> _InMemoryPipeline:
        return self._enqueue("lrange", name, start, end)

    def publish(self, channel: str, message: Any) -> _InMemoryPipeline:
        return self._enqueue("publish", channel, message)

    def execute(self) -> list[Any]:
        self._store._check_failure()
        cmds = list(self._commands)
        self._commands.clear()
        with self._store._lock:
            self._store._check_failure()
            results = []
            for op, args, kwargs in cmds:
                results.append(getattr(self._store, op)(*args, **kwargs))
            return results


class InMemoryRedis:
    """Thread-safe Redis double supporting atomic pipelines, locks, pub/sub, and fault injection."""

    def __init__(self, *, fail_on_ops: bool = False) -> None:
        self._lock = threading.RLock()
        self._values: dict[str, str] = {}
        self._sets: dict[str, set[str]] = {}
        self._lists: dict[str, list[str]] = {}
        self._deadlines: dict[str, float] = {}
        self._locks: dict[str, tuple[str, float]] = {}
        self._channels: dict[str, list[queue.Queue[dict[str, Any]]]] = {}
        self.fail_on_ops = fail_on_ops
        self.fail_exception: Exception = redis.exceptions.ConnectionError("Simulated Redis outage")
        self.closed: bool = False

    def _check_failure(self) -> None:
        if self.fail_on_ops:
            raise self.fail_exception

    @contextmanager
    def inject_failure(self, exc: Exception | None = None) -> Iterator[None]:
        prev_flag = self.fail_on_ops
        prev_exc = self.fail_exception
        if exc is not None:
            self.fail_exception = exc
        self.fail_on_ops = True
        try:
            yield
        finally:
            self.fail_on_ops = prev_flag
            self.fail_exception = prev_exc

    def _purge_if_expired(self, name: str) -> None:
        exp = self._deadlines.get(name)
        if exp is not None and exp <= time.time():
            self._values.pop(name, None)
            self._sets.pop(name, None)
            self._lists.pop(name, None)
            self._deadlines.pop(name, None)

    def ping(self) -> bool:
        self._check_failure()
        return True

    def get(self, name: str) -> str | None:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            return self._values.get(name)

    def set(
        self,
        name: str,
        value: Any,
        ex: int | None = None,
        px: int | None = None,
        nx: bool = False,
        xx: bool = False,
    ) -> bool | None:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            exists_now = name in self._values
            if nx and exists_now:
                return None
            if xx and not exists_now:
                return None
            self._values[name] = str(value)
            if ex is not None:
                self._deadlines[name] = time.time() + ex
            elif px is not None:
                self._deadlines[name] = time.time() + px / 1000.0
            else:
                self._deadlines.pop(name, None)
            return True

    def exists(self, *names: str) -> int:
        self._check_failure()
        with self._lock:
            count = 0
            for name in names:
                self._purge_if_expired(name)
                if name in self._values or name in self._sets or name in self._lists:
                    count += 1
            return count

    def incr(self, name: str, amount: int = 1) -> int:
        return self.incrby(name, amount)

    def incrby(self, name: str, amount: int = 1) -> int:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            cur = self._values.get(name)
            new_val = (int(cur) if cur is not None else 0) + amount
            self._values[name] = str(new_val)
            return new_val

    def decr(self, name: str, amount: int = 1) -> int:
        return self.incrby(name, -amount)

    def _set_deadline_ms(
        self,
        name: str,
        time_ms: int,
        *,
        nx: bool = False,
        xx: bool = False,
        gt: bool = False,
        lt: bool = False,
    ) -> bool:
        with self._lock:
            self._purge_if_expired(name)
            if name not in self._values and name not in self._sets and name not in self._lists:
                return False
            cur = self._deadlines.get(name)
            if nx and cur is not None:
                return False
            if xx and cur is None:
                return False
            new_deadline = time.time() + time_ms / 1000.0
            if gt and (cur is None or new_deadline <= cur):
                return False
            if lt and cur is not None and new_deadline >= cur:
                return False
            if time_ms <= 0:
                self.delete(name)
                return True
            self._deadlines[name] = new_deadline
            return True

    def expire(
        self,
        name: str,
        time_s: int,
        nx: bool = False,
        xx: bool = False,
        gt: bool = False,
        lt: bool = False,
    ) -> bool:
        self._check_failure()
        return self._set_deadline_ms(name, time_s * 1000, nx=nx, xx=xx, gt=gt, lt=lt)

    def pexpire(
        self,
        name: str,
        time_ms: int,
        nx: bool = False,
        xx: bool = False,
        gt: bool = False,
        lt: bool = False,
    ) -> bool:
        self._check_failure()
        return self._set_deadline_ms(name, time_ms, nx=nx, xx=xx, gt=gt, lt=lt)

    def ttl(self, name: str) -> int:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            if name not in self._values and name not in self._sets and name not in self._lists:
                return -2
            exp = self._deadlines.get(name)
            if exp is None:
                return -1
            return max(math.ceil(exp - time.time()), 0)

    def delete(self, *names: str) -> int:
        self._check_failure()
        with self._lock:
            removed = 0
            for name in names:
                had = name in self._values or name in self._sets or name in self._lists or name in self._deadlines
                self._values.pop(name, None)
                self._sets.pop(name, None)
                self._lists.pop(name, None)
                self._deadlines.pop(name, None)
                if had:
                    removed += 1
            return removed

    def sadd(self, name: str, *values: Any) -> int:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            bucket = self._sets.setdefault(name, set())
            before = len(bucket)
            for v in values:
                bucket.add(str(v))
            return len(bucket) - before

    def srem(self, name: str, *values: Any) -> int:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            bucket = self._sets.get(name)
            if not bucket:
                return 0
            removed = 0
            for v in values:
                s = str(v)
                if s in bucket:
                    bucket.remove(s)
                    removed += 1
            return removed

    def smembers(self, name: str) -> set[str]:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            return set(self._sets.get(name, set()))

    def sismember(self, name: str, value: Any) -> bool:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            return str(value) in self._sets.get(name, set())

    def rpush(self, name: str, *values: Any) -> int:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            lst = self._lists.setdefault(name, [])
            lst.extend(str(v) for v in values)
            return len(lst)

    def lpush(self, name: str, *values: Any) -> int:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            lst = self._lists.setdefault(name, [])
            for v in values:
                lst.insert(0, str(v))
            return len(lst)

    def lpop(self, name: str) -> str | None:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            lst = self._lists.get(name)
            if not lst:
                return None
            return lst.pop(0)

    def rpop(self, name: str) -> str | None:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            lst = self._lists.get(name)
            if not lst:
                return None
            return lst.pop()

    def llen(self, name: str) -> int:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            return len(self._lists.get(name, []))

    def lrange(self, name: str, start: int, end: int) -> list[str]:
        self._check_failure()
        with self._lock:
            self._purge_if_expired(name)
            lst = self._lists.get(name, [])
            if end == -1:
                return list(lst[start:])
            return list(lst[start : end + 1])

    def blpop(self, keys: str | list[str] | tuple[str, ...], timeout: float = 0) -> tuple[str, str] | None:
        self._check_failure()
        targets = [keys] if isinstance(keys, str) else list(keys)
        deadline = time.monotonic() + timeout if timeout > 0 else None
        while True:
            with self._lock:
                self._check_failure()
                for key in targets:
                    val = self.lpop(key)
                    if val is not None:
                        return key, val
            if deadline is None or time.monotonic() >= deadline:
                return None
            time.sleep(0.02)

    def brpop(self, keys: str | list[str] | tuple[str, ...], timeout: float = 0) -> tuple[str, str] | None:
        self._check_failure()
        targets = [keys] if isinstance(keys, str) else list(keys)
        deadline = time.monotonic() + timeout if timeout > 0 else None
        while True:
            with self._lock:
                self._check_failure()
                for key in targets:
                    val = self.rpop(key)
                    if val is not None:
                        return key, val
            if deadline is None or time.monotonic() >= deadline:
                return None
            time.sleep(0.02)

    def scan_iter(self, match: str | None = None, count: int | None = None) -> Iterator[str]:
        self._check_failure()
        with self._lock:
            all_keys = set(self._values) | set(self._sets) | set(self._lists)
            valid: list[str] = []
            for key in sorted(all_keys):
                self._purge_if_expired(key)
                if key in self._values or key in self._sets or key in self._lists:
                    if match is None or fnmatch.fnmatchcase(key, match):
                        valid.append(key)
        return iter(valid)

    def keys(self, pattern: str = "*") -> list[str]:
        return list(self.scan_iter(match=pattern))

    def flushdb(self) -> bool:
        self._check_failure()
        with self._lock:
            self._values.clear()
            self._sets.clear()
            self._lists.clear()
            self._deadlines.clear()
            self._locks.clear()
            return True

    def lock(
        self,
        name: str,
        timeout: float | None = None,
        blocking: bool = True,
        blocking_timeout: float | None = None,
        thread_local: bool = True,
    ) -> _InMemoryLock:
        self._check_failure()
        return _InMemoryLock(self, name, timeout=timeout, blocking=blocking, blocking_timeout=blocking_timeout)

    def pipeline(self, transaction: bool = True) -> _InMemoryPipeline:
        self._check_failure()
        return _InMemoryPipeline(self, transaction=transaction)

    def publish(self, channel: str, message: Any) -> int:
        self._check_failure()
        with self._lock:
            subs = list(self._channels.get(channel, []))
            for q in subs:
                q.put({"type": "message", "channel": channel, "data": str(message)})
            return len(subs)

    def pubsub(self, ignore_subscribe_messages: bool = False) -> _InMemoryPubSub:
        self._check_failure()
        return _InMemoryPubSub(self, ignore_subscribe_messages=ignore_subscribe_messages)

    def close(self) -> None:
        self.closed = True

    async def aclose(self) -> None:
        self.closed = True
