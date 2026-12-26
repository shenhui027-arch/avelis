"""S3 上的不可变技能归档及按名称发布的副本。只在访问 S3 时加载 SDK。"""

from contextlib import closing, contextmanager
from hashlib import sha256
from threading import Lock

from avelis.config import get_settings
from avelis.governance.errors import Conflict
from avelis.i18n import Msg
from avelis.lifecycle import register_shutdown
from avelis.skills.package import _path_parts

_s3 = None
_lock = Lock()


class ObjectStoreUnavailable(OSError):
    """请求存储服务失败，不能归因于用户提交的包或路径。"""


class ArchiveNotFound(FileNotFoundError):
    """服务可达且明确回复所请求的版本对象不存在。"""


def _close() -> None:
    global _s3
    with _lock:
        client, _s3 = _s3, None
    if client is not None:
        client.close()


def _client():
    global _s3
    with _lock:
        if _s3 is None:
            import boto3

            settings = get_settings()
            _s3 = boto3.client(
                "s3",
                endpoint_url=settings.skills_s3_endpoint or None,
                region_name=settings.skills_s3_region or None,
                aws_access_key_id=settings.skills_s3_access_key or None,
                aws_secret_access_key=settings.skills_s3_secret_key or None,
            )
            register_shutdown("skills.s3", _close)
        return _s3


@contextmanager
def _request(*, conditional: bool = False):
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        yield _client()
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code")
        if conditional and code in {"PreconditionFailed", "ConditionalRequestConflict", "412", "409"}:
            raise Conflict(Msg("技能版本文件已存在")) from exc
        if exc.operation_name == "GetObject" and code == "NoSuchKey":
            raise ArchiveNotFound("Skill archive missing") from exc
        raise ObjectStoreUnavailable("S3 request failed") from exc
    except BotoCoreError as exc:
        raise ObjectStoreUnavailable("S3 request failed") from exc


def _key(name: str, version: int | None = None) -> str:
    name = "/".join(_path_parts(name))
    prefix = get_settings().skills_s3_prefix.rstrip("/")
    suffix = f"published/{name}.zip" if version is None else f"versions/{name}/{version}.zip"
    return f"{prefix}/{suffix}" if prefix else suffix


def write_version(name: str, version: int, data: bytes) -> None:
    with _request(conditional=True) as client:
        client.put_object(
            Bucket=get_settings().skills_s3_bucket,
            Key=_key(name, version),
            Body=data,
            Metadata={"sha256": sha256(data).hexdigest()},
            IfNoneMatch="*",
        )


def download(name: str, version: int) -> bytes:
    settings = get_settings()
    limit = settings.skills_max_zip_bytes
    with _request() as client:
        response = client.get_object(Bucket=settings.skills_s3_bucket, Key=_key(name, version))
        with closing(response["Body"]) as stream:
            data = stream.read(limit + 1)
    if len(data) > limit or sha256(data).hexdigest() != response.get("Metadata", {}).get("sha256"):
        raise OSError("Invalid S3 skill archive size or sha256")
    return data


def publish(name: str, version: int) -> None:
    bucket = get_settings().skills_s3_bucket
    with _request() as client:
        client.copy_object(Bucket=bucket, Key=_key(name), CopySource={"Bucket": bucket, "Key": _key(name, version)})


def delete(name: str, version: int | None = None) -> None:
    with _request() as client:
        client.delete_object(Bucket=get_settings().skills_s3_bucket, Key=_key(name, version))
