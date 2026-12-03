"""进程内资源的关停回调。资源在关停后重建时可以再次登记。"""

import logging
from collections.abc import Callable
from threading import Lock

logger = logging.getLogger(__name__)
_callbacks: dict[str, Callable[[], None]] = {}
_lock = Lock()


def register_shutdown(name: str, fn: Callable[[], None]) -> None:
    with _lock:
        _callbacks[name] = fn


def shutdown() -> None:
    with _lock:
        callbacks = list(_callbacks.items())
        _callbacks.clear()
    for name, fn in reversed(callbacks):
        try:
            fn()
        except Exception:
            logger.exception("关闭资源失败：%s", name)
