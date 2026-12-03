"""通过公开的存储入口读写内存 S3，缓存使用临时目录。"""

import hashlib
import io
import shutil
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest

from avelis.config import build_settings
from avelis.governance.errors import Conflict, Invalid
from avelis.skills import object_store, package, storage


class MemoryS3:
    def __init__(self):
        self.objects = {}
        self.downloads = 0

    def put_object(self, *, Bucket, Key, Body, Metadata, IfNoneMatch):
        from botocore.exceptions import ClientError

        assert IfNoneMatch == "*"
        if (Bucket, Key) in self.objects:
            raise ClientError({"Error": {"Code": "PreconditionFailed"}}, "PutObject")
        self.objects[Bucket, Key] = (Body, Metadata)

    def get_object(self, *, Bucket, Key):
        self.downloads += 1
        data, metadata = self.objects[Bucket, Key]
        return {"Body": io.BytesIO(data), "Metadata": metadata}

    def copy_object(self, *, Bucket, Key, CopySource):
        self.objects[Bucket, Key] = self.objects[CopySource["Bucket"], CopySource["Key"]]

    def delete_object(self, *, Bucket, Key):
        self.objects.pop((Bucket, Key), None)


@pytest.fixture
def s3(tmp_path, monkeypatch):
    settings = build_settings(
        {
            "AVELIS_SECRET": "offline-unit-test-secret",
            "AVELIS_SKILLS_DIR": str(tmp_path),
            "AVELIS_SKILLS_STORAGE": "s3",
            "AVELIS_SKILLS_S3_BUCKET": "skills",
            "AVELIS_SKILLS_S3_PREFIX": "teams/one",
        }
    )
    for module in (storage, object_store, package):
        monkeypatch.setattr(module, "get_settings", lambda: settings)
    client = MemoryS3()
    monkeypatch.setattr(object_store, "_client", lambda: client)
    return client


def _archive(body, extra=None):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("demo/SKILL.md", f"---\nname: demo\ndescription: Example\n---\n{body}")
        archive.writestr("demo/references/guide", "guide")
        if extra:
            archive.writestr(extra, "x")
    return out.getvalue()


def _write(body="first", *, replace=False):
    data = _archive(body)
    result = package.validate_zip(data)
    assert result.ok
    storage.write_version("demo", 2, data, result, replace_orphan=replace)
    return data


VERSION = ("skills", "teams/one/versions/demo/2.zip")
PUBLISHED = ("skills", "teams/one/published/demo.zip")


def test_versions_publication_and_orphan_replacement(s3, tmp_path):
    original = _write()
    assert s3.objects[VERSION] == (original, {"sha256": hashlib.sha256(original).hexdigest()})
    assert not (tmp_path / ".cache").exists()
    with pytest.raises(Conflict):
        _write("another")
    assert storage.skill_md_body("demo", 2) == "first"
    storage.publish("demo", 2)
    assert s3.objects[PUBLISHED] == s3.objects[VERSION]
    storage.unpublish("demo")
    assert set(s3.objects) == {VERSION}
    replacement = _write("second", replace=True)
    assert s3.objects[VERSION][0] == replacement
    assert storage.skill_md_body("demo", 2) == "second"
    storage.discard_version("demo", 2)
    assert not s3.objects
    assert not (tmp_path / ".cache/demo/2").exists()
    assert not (tmp_path / ".cache/demo/2.zip").exists()


def test_reads_share_local_cache_and_rebuild_after_removal(s3, tmp_path):
    data = _write()
    path = storage.zip_path("demo", 2)
    assert path == tmp_path / ".cache/demo/2.zip"
    assert path.read_bytes() == data
    assert storage.read_file("demo", 2, "references/guide", 3) == ("gui", 5, True, False)
    assert storage.skill_md_body("demo", 2) == "first"
    assert s3.downloads == 1
    shutil.rmtree(tmp_path / ".cache")
    assert storage.zip_path("demo", 2).read_bytes() == data
    assert s3.downloads == 2


@pytest.mark.parametrize("issue", ["sha256", "missing_metadata", "invalid_path"])
def test_invalid_objects_never_enter_cache(s3, tmp_path, issue):
    data = _archive("text", "../escape" if issue == "invalid_path" else None)
    metadata = {"sha256": hashlib.sha256(data).hexdigest()}
    if issue == "sha256":
        metadata["sha256"] = "0" * 64
    elif issue == "missing_metadata":
        metadata.clear()
    s3.objects[VERSION] = data, metadata
    with pytest.raises(storage.SkillStorageError):
        storage.zip_path("demo", 2)
    assert not (tmp_path / ".cache/demo/2.zip").exists()
    assert not (tmp_path / ".cache/demo/2").exists()


def test_cache_rejects_links_and_traversal(s3, tmp_path):
    _write()
    directory = storage.zip_path("demo", 2).parent / "2"
    with pytest.raises(Invalid):
        storage.read_file("demo", 2, "../2.zip", 1)
    try:
        (directory / "link").symlink_to(tmp_path / "outside")
    except OSError:
        pytest.skip("当前账户无法创建符号链接")
    with pytest.raises(storage.SkillStorageError):
        storage.read_file("demo", 2, "link", 1)


def test_concurrent_first_read_publishes_complete_archive_and_directory(s3, tmp_path, monkeypatch):
    data = _write()
    download = object_store.download
    barrier = threading.Barrier(2)

    def together(name, version):
        result = download(name, version)
        barrier.wait(timeout=5)
        return result

    monkeypatch.setattr(object_store, "download", together)
    with ThreadPoolExecutor(max_workers=2) as readers:
        futures = [readers.submit(storage.zip_path, "demo", 2) for _ in range(2)]
        assert all(future.result().read_bytes() == data for future in futures)
    assert storage.skill_md_body("demo", 2) == "first"
    assert not list((tmp_path / ".cache/demo").glob(".tmp-*"))
