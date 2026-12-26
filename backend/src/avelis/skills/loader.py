"""两级渐进式按需技能加载器（L2 受治理工具执行层，对标 Picus）。

职责：
1. 提供 `load_skill(name, section=None)` 与 `read_skill_reference(name, path)` 的核心受治理执行；
2. 强制校验发布态与业务域权限，跨业务域越权或未发布技能明确拒绝并记录审计/遥测；
3. 严格防路径穿越（拒绝 `..`、绝对路径、盘符、空字节、隐藏文件、越界路径与非声明文件）；
4. 强制字符/Token 单次与会话累计预算上限，提供同会话去重缓存，支持检查点快照/恢复；
5. 记录可观测遥测 `skills_loaded` 与拒绝记录 `denied_attempts`。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import PurePosixPath
from typing import Any

from avelis.governance.errors import Forbidden, Invalid, NotFound
from avelis.i18n import Msg, translate
from avelis.skills import storage as skill_storage
from avelis.skills.package import _path_parts
from avelis.skills.router import (
    SkillMeta,
    estimate_tokens,
    is_skill_authorized,
    normalize_skill_meta,
)

DEFAULT_MAX_BODY_CHARS = 16_000
DEFAULT_MAX_SECTION_CHARS = 8_000
DEFAULT_MAX_REFERENCE_BYTES = 64 * 1024
DEFAULT_MAX_SESSION_CHARS = 48_000
DEFAULT_MAX_MANIFEST_FILES = 200
MAX_SUGGESTIONS = 5

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")


def fold_skill_name(name: str) -> str:
    """归一化技能名（兼容全角括号与首尾空白，对标 Picus foldName）。"""
    return (name or "").strip().replace("（", "(").replace("）", ")")


def extract_markdown_sections(body: str) -> list[dict[str, Any]]:
    """解析 Markdown 正文的一级至六级标题及各自完整区间（跳过围栏代码块）。"""
    lines = (body or "").splitlines(keepends=True)
    headings: list[tuple[int, int, str, int]] = []  # (line_idx, level, title, char_offset)
    offset = 0
    in_fence = False
    for idx, line in enumerate(lines):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            offset += len(line)
            continue
        if not in_fence:
            match = _HEADING_RE.match(line.rstrip("\r\n"))
            if match:
                headings.append((idx, len(match.group(1)), match.group(2).strip(), offset))
        offset += len(line)

    sections: list[dict[str, Any]] = []
    total_len = len(body or "")
    for pos, (_, level, title, start) in enumerate(headings):
        end = total_len
        for _, next_level, _, next_start in headings[pos + 1 :]:
            if next_level <= level:
                end = next_start
                break
        sections.append(
            {
                "title": title,
                "level": level,
                "start": start,
                "end": end,
                "content": (body or "")[start:end].strip(),
            }
        )
    return sections


def slice_markdown_section(body: str, section: str) -> tuple[str | None, str | None, list[str]]:
    """按章节标题精确或包含匹配提取 Markdown 章节。"""
    sections = extract_markdown_sections(body)
    titles = [item["title"] for item in sections]
    needle = (section or "").strip().lower()
    if not needle:
        return None, None, titles
    for item in sections:
        if item["title"].lower() == needle:
            return item["title"], item["content"], titles
    for item in sections:
        if needle in item["title"].lower():
            return item["title"], item["content"], titles
    return None, None, titles


def validate_reference_path(
    raw_path: str,
    declared_files: Sequence[dict[str, Any]] | None = None,
    *,
    allow_skill_md: bool = False,
) -> str:
    """严格校验技能参考文件相对路径，防御路径穿越、绝对路径、盘符、隐藏文件与未声明探测。"""
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise Invalid(Msg("技能参考文件路径不能为空"))
    if "\x00" in raw_path:
        raise Invalid(Msg("文件路径不合法：{name}", name=raw_path.replace("\x00", "\\0")))
    stripped = raw_path.strip()
    if stripped.startswith(("/", "\\")) or ":" in stripped or "\\" in stripped and stripped.startswith("\\\\"):
        raise Invalid(Msg("路径穿越或绝对路径被拒绝：{name}", name=stripped))
    normalized_raw = stripped.replace("\\", "/")
    raw_segments = [seg for seg in normalized_raw.split("/") if seg != ""]
    if not raw_segments or any(seg in (".", "..") for seg in raw_segments):
        raise Invalid(Msg("路径穿越被拒绝：{name}", name=stripped))
    if any(seg.startswith(".") for seg in raw_segments):
        raise Invalid(Msg("禁止读取隐藏路径：{name}", name=stripped))
    # 复用包级严格跨平台路径校验
    parts = _path_parts(normalized_raw)
    canonical = PurePosixPath(*parts).as_posix()
    if not allow_skill_md and canonical.upper() == "SKILL.MD":
        raise Invalid(Msg("请使用 load_skill 加载 SKILL.md 主正文，无需通过参考文件接口读取"))
    if declared_files:
        known = {item.get("path") for item in declared_files if isinstance(item, dict) and item.get("path")}
        if known and canonical not in known:
            available = sorted(p for p in known if p != "SKILL.md")[:8]
            hint = f"可用文件：{', '.join(available)}" if available else "该技能没有可读取的附带参考文件"
            raise NotFound(Msg("找不到技能参考文件 {path}（{hint}）", path=canonical, hint=hint))
    return canonical


class SkillLoader:
    """有状态的会话级按需技能加载器（含权限核验、预算控制、去重缓存与遥测）。"""

    def __init__(
        self,
        catalog_entries: Iterable[dict[str, Any]],
        *,
        allowed_domains: set[str] | None = None,
        allowed_domain_names: set[str] | None = None,
        is_admin: bool = False,
        all_known_entries: Iterable[dict[str, Any]] | None = None,
        body_reader: Callable[[str, int], str] | None = None,
        file_reader: Callable[[str, int, str, int], tuple[str | None, int, bool, bool]] | None = None,
        manifest_reader: Callable[[SkillMeta], list[dict[str, Any]] | None] | None = None,
        status_lookup: Callable[[str], dict[str, Any] | None] | None = None,
        max_body_chars: int = DEFAULT_MAX_BODY_CHARS,
        max_section_chars: int = DEFAULT_MAX_SECTION_CHARS,
        max_reference_bytes: int = DEFAULT_MAX_REFERENCE_BYTES,
        max_session_chars: int = DEFAULT_MAX_SESSION_CHARS,
    ):
        self._allowed_domains = set(allowed_domains) if allowed_domains is not None else None
        self._allowed_domain_names = set(allowed_domain_names) if allowed_domain_names is not None else None
        self._is_admin = bool(is_admin)
        self._body_reader = body_reader or skill_storage.skill_md_body
        self._file_reader = file_reader or skill_storage.read_file
        self._manifest_reader = manifest_reader
        self._status_lookup = status_lookup
        self.max_body_chars = max(256, int(max_body_chars))
        self.max_section_chars = max(256, int(max_section_chars))
        self.max_reference_bytes = max(1024, int(max_reference_bytes))
        self.max_session_chars = max(512, int(max_session_chars))

        self._raw_by_name: dict[str, dict[str, Any]] = {}
        self._meta_by_name: dict[str, SkillMeta] = {}
        self._known_by_name: dict[str, SkillMeta] = {}
        self.refresh_catalog(catalog_entries, all_known_entries=all_known_entries)

        self._loaded_skills: dict[str, dict[str, Any]] = {}
        self._loaded_references: dict[str, dict[str, Any]] = {}
        self._denied_attempts: list[dict[str, Any]] = []
        self._used_session_chars: int = 0

    def refresh_catalog(
        self,
        catalog_entries: Iterable[dict[str, Any]],
        *,
        all_known_entries: Iterable[dict[str, Any]] | None = None,
        allowed_domains: set[str] | None = None,
        allowed_domain_names: set[str] | None = None,
        is_admin: bool | None = None,
    ) -> None:
        if allowed_domains is not None:
            self._allowed_domains = set(allowed_domains)
        if allowed_domain_names is not None:
            self._allowed_domain_names = set(allowed_domain_names)
        if is_admin is not None:
            self._is_admin = bool(is_admin)

        self._raw_by_name = {}
        self._meta_by_name = {}
        for entry in catalog_entries or []:
            if not isinstance(entry, dict):
                continue
            meta = normalize_skill_meta(entry)
            if not meta.name:
                continue
            self._raw_by_name[meta.name] = dict(entry)
            self._meta_by_name[meta.name] = meta

        self._known_by_name = dict(self._meta_by_name)
        for entry in all_known_entries or []:
            if not isinstance(entry, dict):
                continue
            meta = normalize_skill_meta(entry)
            if meta.name and meta.name not in self._known_by_name:
                self._known_by_name[meta.name] = meta

    def _record_denial(self, *, tool: str, name: str, reason: str, path: str | None = None) -> None:
        record: dict[str, Any] = {"tool": tool, "name": name, "reason": reason}
        if path is not None:
            record["path"] = path
        self._denied_attempts.append(record)

    def _suggestions(self, folded: str) -> list[str]:
        authorized_names: list[str] = []
        for name, meta in sorted(self._meta_by_name.items()):
            ok, _ = is_skill_authorized(
                meta,
                allowed_domains=self._allowed_domains,
                allowed_domain_names=self._allowed_domain_names,
                is_admin=self._is_admin,
            )
            if ok:
                authorized_names.append(name)
        needle = folded.lower()
        similar = [n for n in authorized_names if needle and (needle in n.lower() or n.lower() in needle)]
        rest = [n for n in authorized_names if n not in similar]
        return [*similar, *rest][:MAX_SUGGESTIONS]

    def _resolve_authorized(self, raw_name: str, *, tool: str) -> tuple[SkillMeta, dict[str, Any]]:
        if not isinstance(raw_name, str) or not raw_name.strip() or "\x00" in raw_name:
            raise Invalid(Msg("技能名称参数无效"))
        folded = fold_skill_name(raw_name)
        meta = self._meta_by_name.get(folded)
        if meta is None:
            # 按标题容错查找（对标 Picus findSkill）
            for candidate in self._meta_by_name.values():
                if fold_skill_name(candidate.title) == folded:
                    meta = candidate
                    break
        if meta is not None:
            ok, reason = is_skill_authorized(
                meta,
                allowed_domains=self._allowed_domains,
                allowed_domain_names=self._allowed_domain_names,
                is_admin=self._is_admin,
            )
            if not ok:
                self._record_denial(tool=tool, name=meta.name, reason=reason or "unauthorized")
                if reason == "domain_forbidden":
                    raise Forbidden(Msg("无权加载跨业务域技能：{name}", name=meta.name))
                raise Forbidden(Msg("技能 {name} 未处于已发布状态，禁止加载", name=meta.name))
            return meta, self._raw_by_name.get(meta.name, {})

        # 不在当前目录时，探测是否为越权或未发布技能以便明确拒绝并记录
        known = self._known_by_name.get(folded)
        if known is None and self._status_lookup is not None:
            looked = self._status_lookup(folded)
            if isinstance(looked, dict):
                known = normalize_skill_meta(looked)
        if known is not None:
            ok, reason = is_skill_authorized(
                known,
                allowed_domains=self._allowed_domains,
                allowed_domain_names=self._allowed_domain_names,
                is_admin=self._is_admin,
            )
            if not ok:
                self._record_denial(tool=tool, name=known.name, reason=reason or "unauthorized")
                if reason == "domain_forbidden":
                    raise Forbidden(Msg("无权加载跨业务域技能：{name}", name=known.name))
                raise Forbidden(Msg("技能 {name} 未处于已发布状态，禁止加载", name=known.name))
            self._record_denial(tool=tool, name=known.name, reason="not_enabled")
            raise Forbidden(Msg("技能 {name} 未对当前用户启用或无权访问", name=known.name))

        suggestions = self._suggestions(folded)
        if suggestions:
            raise NotFound(
                Msg(
                    "技能 {name} 不在当前可用目录中；可按需加载的技能有：{candidates}",
                    name=folded,
                    candidates="、".join(suggestions),
                )
            )
        raise NotFound(Msg("技能 {name} 不在本次分析的可用目录中", name=folded))

    def _manifest(self, meta: SkillMeta) -> list[dict[str, Any]]:
        files: list[dict[str, Any]] | None = None
        if self._manifest_reader is not None:
            files = self._manifest_reader(meta)
        if files is None:
            files = [dict(f) for f in meta.files]
        return [
            {**file, "note": translate(Msg("脚本只读，不执行"))} if file.get("kind") == "script" else dict(file)
            for file in files[:DEFAULT_MAX_MANIFEST_FILES]
        ]

    def _apply_budget(self, text: str, per_call_limit: int) -> tuple[str, bool, bool]:
        remaining = max(0, self.max_session_chars - self._used_session_chars)
        if remaining <= 0:
            return "", True, True
        allowed = min(per_call_limit, remaining)
        if len(text) <= allowed:
            self._used_session_chars += len(text)
            return text, False, False
        clipped = text[:allowed]
        self._used_session_chars += len(clipped)
        return clipped, True, remaining < per_call_limit

    def load_skill(self, name: str, section: str | None = None) -> dict[str, Any]:
        """按需加载已授权且已发布的技能全文或指定章节（含同会话去重与字符/Token 预算控制）。"""
        meta, raw_entry = self._resolve_authorized(name, tool="load_skill")
        section_clean = section.strip() if isinstance(section, str) and section.strip() else None
        cache = self._loaded_skills.get(meta.name)

        # A clipped body is not evidence that a later section reached the model.
        if cache and (cache.get("version"), cache.get("version_id")) != (meta.version, meta.version_id):
            cache = None
        if cache is not None:
            sections = {title.casefold() for title in cache.get("sections") or []}
            if cache.get("full_loaded") or (section_clean and section_clean.casefold() in sections):
                cache["hits"] = int(cache.get("hits", 1)) + 1
                return {
                    "name": meta.name,
                    "version": meta.version,
                    "section": section_clean,
                    "cached": True,
                    "already_loaded": True,
                    "message": translate(Msg("技能已加载")),
                    "available_sections": list(cache.get("available_sections") or []),
                    "files": list(cache.get("files") or []),
                }

        body_full = self._body_reader(meta.name, meta.version)
        manifest = self._manifest(meta)
        all_sections = [item["title"] for item in extract_markdown_sections(body_full)]

        matched_section_title: str | None = None
        if section_clean is not None:
            matched_section_title, section_text, all_sections = slice_markdown_section(body_full, section_clean)
            if section_text is None:
                available_hint = "、".join(all_sections[:12]) if all_sections else "无分节标题"
                raise Invalid(
                    Msg(
                        "技能 {name} 中未找到章节「{section}」（可选章节：{available}）",
                        name=meta.name,
                        section=section_clean,
                        available=available_hint,
                    )
                )
            content_to_budget = section_text
            per_call_limit = self.max_section_chars
        else:
            content_to_budget = body_full
            per_call_limit = self.max_body_chars

        body_out, truncated, budget_exhausted = self._apply_budget(content_to_budget, per_call_limit)

        entry = dict(cache or {})
        sections_set = list(
            dict.fromkeys(
                [
                    *(entry.get("sections") or []),
                    *([matched_section_title] if matched_section_title and not truncated else []),
                ]
            )
        )
        entry.update(
            {
                "id": meta.skill_id,
                "name": meta.name,
                "version": meta.version,
                "version_id": meta.version_id,
                "source": entry.get("source") or raw_entry.get("source") or "tool",
                "full_loaded": bool(entry.get("full_loaded") or (section_clean is None and not truncated)),
                "sections": sections_set,
                "available_sections": all_sections,
                "files": manifest,
                "chars_loaded": int(entry.get("chars_loaded", 0)) + len(body_out),
                "hits": int(entry.get("hits", 0)) + 1,
            }
        )
        self._loaded_skills[meta.name] = entry

        output: dict[str, Any] = {
            "name": meta.name,
            "version": meta.version,
            "body": body_out,
            "files": manifest,
            "available_sections": all_sections,
            "cached": False,
            "truncated": truncated,
            "estimated_tokens": estimate_tokens(body_out),
            "session_chars_used": self._used_session_chars,
            "session_chars_limit": self.max_session_chars,
        }
        if matched_section_title is not None:
            output["section"] = matched_section_title
        if truncated:
            output["body_note"] = (
                translate(Msg("本会话技能加载字符预算已用尽，未能返回更多正文"))
                if budget_exhausted
                else translate(Msg("技能 {name} 的正文已截断", name=meta.name))
            )
        if len(meta.files) > DEFAULT_MAX_MANIFEST_FILES:
            output["files_note"] = translate(Msg("技能文件清单仅显示前 200 项"))
        return output

    def read_skill_reference(self, name: str, path: str, *, allow_skill_md: bool = False) -> dict[str, Any]:
        """按需读取技能包内的附带参考文本文件（严格路径防穿越 + 权限校验 + 会话去重 + 预算上限）。"""
        meta, raw_entry = self._resolve_authorized(name, tool="read_skill_reference")
        manifest = self._manifest(meta)
        try:
            canonical_path = validate_reference_path(path, manifest, allow_skill_md=allow_skill_md)
        except Invalid:
            self._record_denial(tool="read_skill_reference", name=meta.name, reason="invalid_path", path=str(path))
            raise

        cache_key = f"{meta.name}:{canonical_path}"
        prev = self._loaded_references.get(cache_key)
        if (
            prev
            and prev.get("complete")
            and prev.get("version_id") == meta.version_id
            and prev.get("version") == meta.version
        ):
            prev["hits"] = int(prev.get("hits", 1)) + 1
            return {
                "name": meta.name,
                "version": meta.version,
                "path": canonical_path,
                "cached": True,
                "already_loaded": True,
                "size": prev.get("size", 0),
                "message": translate(Msg("技能参考文件已加载")),
            }

        content, size, file_truncated, binary = self._file_reader(
            meta.name, meta.version, canonical_path, self.max_reference_bytes
        )
        if binary or content is None:
            raise Invalid(Msg("技能工具只读取 UTF-8 文本文件"))

        content_out, budget_truncated, budget_exhausted = self._apply_budget(content, self.max_reference_bytes)
        truncated = bool(file_truncated or budget_truncated)

        self._loaded_references[cache_key] = {
            "complete": not truncated,
            "version_id": meta.version_id,
            "name": meta.name,
            "version": meta.version,
            "path": canonical_path,
            "size": size,
            "chars_loaded": len(content_out),
            "hits": 1,
        }
        # 读取附带参考文件同样计入该技能的已加载遥测
        loaded = self._loaded_skills.get(meta.name)
        if not loaded or (loaded.get("version"), loaded.get("version_id")) != (meta.version, meta.version_id):
            self._loaded_skills[meta.name] = {
                "id": meta.skill_id,
                "name": meta.name,
                "version": meta.version,
                "version_id": meta.version_id,
                "source": raw_entry.get("source") or "tool",
                "full_loaded": False,
                "sections": [],
                "available_sections": [],
                "files": manifest,
                "chars_loaded": len(content_out),
                "hits": 1,
            }
        else:
            self._loaded_skills[meta.name]["chars_loaded"] = int(
                self._loaded_skills[meta.name].get("chars_loaded", 0)
            ) + len(content_out)

        output: dict[str, Any] = {
            "name": meta.name,
            "version": meta.version,
            "path": canonical_path,
            "content": content_out,
            "size": size,
            "truncated": truncated,
            "cached": False,
            "estimated_tokens": estimate_tokens(content_out),
            "session_chars_used": self._used_session_chars,
            "session_chars_limit": self.max_session_chars,
        }
        if truncated:
            output["note"] = (
                translate(Msg("本会话技能加载字符预算已用尽，内容已截断"))
                if budget_exhausted
                else translate(Msg("文件内容已截断至 64 KB"))
            )
        return output

    @property
    def skills_loaded(self) -> list[str]:
        return list(self._loaded_skills.keys())

    @property
    def denied_attempts(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._denied_attempts]

    def telemetry(self) -> dict[str, Any]:
        return {
            "skills_loaded": self.skills_loaded,
            "session_chars_used": self._used_session_chars,
            "session_chars_limit": self.max_session_chars,
            "loaded_details": [
                {
                    "name": entry["name"],
                    "version": entry["version"],
                    "full_loaded": bool(entry.get("full_loaded")),
                    "sections": list(entry.get("sections") or []),
                    "chars_loaded": int(entry.get("chars_loaded", 0)),
                    "hits": int(entry.get("hits", 1)),
                }
                for entry in self._loaded_skills.values()
            ],
            "references_loaded": [
                {"name": item["name"], "path": item["path"], "hits": int(item.get("hits", 1))}
                for item in self._loaded_references.values()
            ],
            "denied_attempts": self.denied_attempts,
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "loaded_skills": {k: dict(v) for k, v in self._loaded_skills.items()},
            "loaded_references": {k: dict(v) for k, v in self._loaded_references.items()},
            "denied_attempts": [dict(d) for d in self._denied_attempts],
            "used_session_chars": self._used_session_chars,
        }

    def restore(self, data: dict[str, Any] | None) -> None:
        if not isinstance(data, dict):
            return
        self._loaded_skills = {k: dict(v) for k, v in (data.get("loaded_skills") or {}).items() if isinstance(v, dict)}
        self._loaded_references = {
            k: dict(v) for k, v in (data.get("loaded_references") or {}).items() if isinstance(v, dict)
        }
        self._denied_attempts = [dict(d) for d in (data.get("denied_attempts") or []) if isinstance(d, dict)]
        self._used_session_chars = int(data.get("used_session_chars") or 0)
