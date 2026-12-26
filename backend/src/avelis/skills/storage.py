"""技能包的不可变版本与上架目录。"""

from __future__ import annotations

import codecs
import errno
import logging
import shutil
import tempfile
from functools import wraps
from os import fstat
from pathlib import Path

from avelis.config import get_settings
from avelis.governance.errors import Conflict, Invalid
from avelis.i18n import Msg
from avelis.skills import object_store
from avelis.skills.package import _MAX_SKILL_MD_BYTES, PackageResult, _path_parts, _split_skill_md, validate_zip

log = logging.getLogger(__name__)


class SkillStorageError(Invalid):
    """技能文件操作失败，服务端路径仅写入日志。"""


class SkillArchiveMissing(SkillStorageError):
    status_code = 404


class SkillStorageUnavailable(SkillStorageError):
    status_code = 503


def _storage_errors(fn):
    @wraps(fn)
    def wrapped(name: str, *args, **kwargs):
        try:
            return fn(name, *args, **kwargs)
        except object_store.ArchiveNotFound as exc:
            raise SkillArchiveMissing(Msg("技能文件不可用：{name}", name=name)) from exc
        except object_store.ObjectStoreUnavailable as exc:
            log.warning("技能对象存储请求失败：%s", name)
            raise SkillStorageUnavailable(Msg("技能文件不可用：{name}", name=name)) from exc
        except (OSError, RuntimeError) as exc:
            log.exception("技能文件操作失败：%s，存储目录：%s", name, get_settings().skills_dir)
            raise SkillStorageError(Msg("技能文件不可用：{name}", name=name)) from exc

    return wrapped


def root() -> Path:
    path = Path(get_settings().skills_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def _checked(parent: Path, *parts: str) -> Path:
    path = parent
    for part in parts:
        path /= part
        if path.is_symlink() or path.is_junction():
            raise OSError(errno.ELOOP, "Symbolic link in skill storage", path)
    return path


def _version_dir(name: str, version: int) -> Path:
    return _checked(root(), ".versions", *_path_parts(name), str(version))


def _zip_path(name: str, version: int) -> Path:
    return _checked(root(), ".versions", *_path_parts(name), f"{version}.zip")


def _extract(staged: Path, result: PackageResult) -> None:
    for path, content in result._members:
        member = staged.joinpath(*_path_parts(path))
        if content is None:
            member.mkdir(parents=True, exist_ok=True)
        else:
            member.parent.mkdir(parents=True, exist_ok=True)
            member.write_bytes(content)


def _cache_paths(name: str, version: int) -> tuple[Path, Path]:
    parent = _checked(root(), ".cache", *_path_parts(name))
    if not isinstance(version, int):
        raise OSError("Invalid skill cache version")
    return _checked(parent, str(version)), _checked(parent, f"{version}.zip")


def _cached_version(name: str, version: int) -> tuple[Path, Path]:
    directory, archive = _cache_paths(name, version)
    if directory.is_dir() and archive.is_file():
        return directory, archive

    data = object_store.download(name, version)
    result = validate_zip(data)
    if not result.ok or result.name != name:
        raise OSError("Invalid stored skill package")
    directory.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".tmp-", dir=directory.parent) as work:
        staged = Path(work) / "files"
        staged.mkdir()
        _extract(staged, result)
        staged_zip = Path(work) / "archive.zip"
        staged_zip.write_bytes(data)
        # 两个路径都只暴露完整内容。归档先就位，版本目录改名成功即表示缓存可用。
        if not archive.is_file():
            try:
                staged_zip.replace(archive)
            except PermissionError:
                # Windows 上另一个读者可能已打开先就位的同版本归档。
                if not archive.is_file():
                    raise
        try:
            staged.rename(directory)
        except OSError:
            # Windows 与 POSIX 对已存在的非空目录返回的错误不同，核对实际就位的两个路径。
            directory, archive = _cache_paths(name, version)
            if not directory.is_dir() or not archive.is_file():
                raise
    return _cache_paths(name, version)


@_storage_errors
def zip_path(name: str, version: int) -> Path:
    if get_settings().skills_storage == "s3":
        _, archive = _cached_version(name, version)
    else:
        archive = _zip_path(name, version)
    if not archive.is_file():
        raise FileNotFoundError(errno.ENOENT, "Skill archive missing", archive)
    with archive.open("rb"):
        return archive


@_storage_errors
def write_version(name: str, version: int, data: bytes, result: PackageResult, *, replace_orphan: bool = False) -> None:
    if get_settings().skills_storage == "s3":
        if replace_orphan:
            discard_version(name, version)
        object_store.write_version(name, version, data)
        return
    target = _version_dir(name, version)
    archive = _zip_path(name, version)
    if target.exists() or archive.exists():
        if not replace_orphan:
            raise Conflict(Msg("技能版本文件已存在"))
        discard_version(name, version)
    target.parent.mkdir(parents=True, exist_ok=True)
    staged = Path(tempfile.mkdtemp(prefix=".tmp-", dir=target.parent))
    reserved = False
    try:
        _extract(staged, result)
        # 独占创建归档，为同版本的目录改名保留唯一写入权。
        with archive.open("xb") as stream:
            reserved = True
            stream.write(data)
        if target.exists():
            raise Conflict(Msg("技能版本文件已存在"))
        staged.rename(target)
    except FileExistsError as exc:
        raise Conflict(Msg("技能版本文件已存在")) from exc
    finally:
        if staged.exists():
            try:
                if reserved:
                    archive.unlink(missing_ok=True)
            finally:
                shutil.rmtree(staged, ignore_errors=True)


@_storage_errors
def discard_version(name: str, version: int) -> None:
    if get_settings().skills_storage == "s3":
        directory, archive = _cache_paths(name, version)
        object_store.delete(name, version)
    else:
        directory, archive = _version_dir(name, version), None
    try:
        if directory.is_dir():
            shutil.rmtree(directory)
        else:
            directory.unlink(missing_ok=True)
    finally:
        # local 沿用原来的清理顺序，在删除归档的当下检查路径。
        (archive if archive is not None else _zip_path(name, version)).unlink(missing_ok=True)


def _publication_paths(name: str) -> tuple[Path, Path]:
    directory = root()
    target = _checked(directory, *_path_parts(name))
    staging = _checked(directory, ".tmp")
    return target, staging


@_storage_errors
def publish(name: str, version: int) -> None:
    if get_settings().skills_storage == "s3":
        object_store.publish(name, version)
        return
    target, staging = _publication_paths(name)
    staging.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"{name}-", dir=staging))
    backup = work / "previous"
    try:
        staged = work / "next"
        shutil.copytree(_version_dir(name, version), staged)
        if target.exists():
            target.rename(backup)
        try:
            staged.rename(target)
        except OSError:
            if backup.exists():
                backup.rename(target)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    finally:
        # 如果恢复旧目录也失败，将备份留在原地。
        if not backup.exists():
            shutil.rmtree(work)


@_storage_errors
def unpublish(name: str) -> None:
    if get_settings().skills_storage == "s3":
        object_store.delete(name)
        return
    target, staging = _publication_paths(name)
    if not target.exists():
        return
    staging.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"{name}-", dir=staging) as work:
        try:
            target.rename(Path(work) / "previous")
        except FileNotFoundError:
            pass


def _file_path(name: str, version: int, path: str) -> Path:
    if get_settings().skills_storage == "s3":
        directory, _ = _cached_version(name, version)
    else:
        directory = _version_dir(name, version)
    file = _checked(directory, *_path_parts(path))
    if not file.resolve().is_relative_to(directory):
        raise OSError(errno.ELOOP, "Skill file resolves outside its version directory", file)
    if not file.is_file():
        raise FileNotFoundError(errno.ENOENT, "Skill file missing", file)
    return file


@_storage_errors
def read_file(name: str, version: int, path: str, limit: int) -> tuple[str | None, int, bool, bool]:
    file = _file_path(name, version, path)
    with file.open("rb") as stream:
        size = fstat(stream.fileno()).st_size
        prefix = stream.read(limit)
        truncated = size > limit
        decoder = codecs.getincrementaldecoder("utf-8")()
        try:
            if b"\x00" not in prefix:
                content = decoder.decode(prefix, final=not truncated)
                for chunk in iter(lambda: stream.read(64 * 1024), b""):
                    if b"\x00" in chunk:
                        break
                    decoder.decode(chunk)
                else:
                    decoder.decode(b"", final=True)
                    return content, size, truncated, False
        except UnicodeDecodeError:
            pass
    return None, size, False, True


@_storage_errors
def skill_md_body(name: str, version: int) -> str:
    file = _file_path(name, version, "SKILL.md")
    with file.open("rb") as stream:
        data = stream.read(_MAX_SKILL_MD_BYTES + 1)
    if len(data) > _MAX_SKILL_MD_BYTES:
        raise OSError(errno.EFBIG, "SKILL.md exceeds the storage read limit", file)
    try:
        return _split_skill_md(data.decode("utf-8-sig"))[1]
    except (UnicodeError, Invalid) as exc:
        raise OSError(errno.EINVAL, "Invalid stored SKILL.md", file) from exc
