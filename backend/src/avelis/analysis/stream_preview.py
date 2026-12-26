"""Build a provisional, permission-checked surface from model tool argument fragments."""

from __future__ import annotations

import json
import logging
import time
from typing import TYPE_CHECKING

from avelis.analysis.dataset_access import can_read_dataset
from avelis.analysis.dataset_projection import dataset_meta
from avelis.analysis.ui import ShowUiArgs, preview_surface_v2

if TYPE_CHECKING:
    from avelis.analysis.live import LiveSink
    from avelis.analysis.tools import AnalysisToolbox

_logger = logging.getLogger(__name__)


def _surface_prefix(raw: str) -> str | None:
    """Only parse a top-level nodes array or wholly decoded SpecStream lines."""
    decoder = json.JSONDecoder()
    rest = raw.lstrip()
    if not rest.startswith("{"):
        return None
    rest = rest[1:].lstrip()
    try:
        while rest:
            key, pos = decoder.raw_decode(rest)
            rest = rest[pos:].lstrip()
            if not isinstance(key, str) or not rest.startswith(":"):
                return None
            rest = rest[1:].lstrip()
            if key == "nodes" and rest.startswith("["):
                return '{"nodes":' + rest
            if key == "spec_stream" and rest.startswith('"'):
                try:
                    return decoder.raw_decode(rest)[0]
                except ValueError:
                    # A split inside an escape or number cannot complete a line.
                    end = rest.rfind("\\n")
                    return json.loads(rest[: end + 2] + '"') if end > 0 else None
            _, pos = decoder.raw_decode(rest)
            rest = rest[pos:].lstrip()
            if not rest.startswith(","):
                return None
            rest = rest[1:].lstrip()
    except (ValueError, RecursionError):
        return None
    return None


class SurfacePreview:
    """One stream attempt. Keep fragments separate and never persist a partial tool call."""

    def __init__(self, toolbox: AnalysisToolbox, sink: LiveSink):
        self.toolbox = toolbox
        self.sink = sink
        self._args: dict[int, str] = {}
        self._last: dict | None = None
        self._next_at = 0.0
        self._after_seq = getattr(toolbox, "_seq", 0)

    def __call__(self, fragment: dict) -> None:
        index = fragment.get("index")
        if not isinstance(index, int) or not 0 <= index < 8:
            return
        name = fragment.get("name")
        if name == "show_ui":
            self._args.setdefault(index, "")
        elif name:
            self._args.pop(index, None)
            return
        part = fragment.get("args")
        if index not in self._args or not isinstance(part, str) or not part:
            return
        if len(self._args[index]) + len(part) > 32768:
            self._args.pop(index)
            return
        self._args[index] += part
        if not ("}" in part or "\\n" in part or "]" in part):
            return
        now = time.monotonic()
        if now < self._next_at:
            return
        try:
            prefix = _surface_prefix(self._args[index])
            if not prefix:
                return
            snapshot = self.toolbox.datasets()
            readable, metadata = {}, {}
            for ref, dataset in snapshot.items():
                if f'"{ref}"' in prefix and can_read_dataset(
                    self.toolbox.session, self.toolbox.user, dataset, snapshot
                ):
                    readable[ref] = dataset
                    metadata[ref] = dataset_meta(self.toolbox.session, dataset)
            frame = preview_surface_v2(prefix, readable, metadata)
            if not frame or not frame.get("components") or frame == self._last:
                return
            parsed = ShowUiArgs.model_validate({"nodes": frame["components"]})
            if not any(n.dataset for n in parsed.nodes or []) or any(
                n.dataset and n.dataset not in readable for n in parsed.nodes or []
            ):
                return
            self.sink.ui_preview(self._after_seq, frame)
            self._next_at = now + 0.15
            self._last = frame
        except (ValueError, TypeError, RecursionError):
            return
        except Exception:
            # The normal tool dispatch still validates the full response. Never log model arguments.
            _logger.debug("Skipping unavailable live surface preview")
