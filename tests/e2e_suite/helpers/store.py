"""Local S3-compatible endpoint, never a cloud bucket."""

from __future__ import annotations

import http.server
import secrets
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from urllib.parse import urlsplit

from .client import AvelisClient


@dataclass
class Bucket:
    objects: dict[str, bytes] = field(default_factory=dict, repr=False)
    operations: list[tuple[str, str]] = field(default_factory=list)
    offline: bool = False


@contextmanager
def skill_store(factory):
    state = Bucket()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, status, body=b"", headers=None):
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def handle_request(self):
            path = urlsplit(self.path).path
            state.operations.append((self.command, path))
            data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            if self.command == "DELETE":
                state.objects.pop(path, None)
                return self.respond(204)
            if state.offline:
                return self.respond(503, b"<Error><Code>ServiceUnavailable</Code></Error>")
            if self.command == "PUT":
                if self.headers.get("If-None-Match") != "*" or path in state.objects:
                    return self.respond(412, b"<Error><Code>PreconditionFailed</Code></Error>")
                if self.headers.get("x-amz-meta-sha256") != sha256(data).hexdigest():
                    return self.respond(400)
                state.objects[path] = data
                return self.respond(200, headers={"ETag": '"e2e-etag"'})
            if path not in state.objects:
                return self.respond(404, b"<Error><Code>NoSuchKey</Code></Error>")
            body = state.objects[path]
            self.respond(200, body, {"x-amz-meta-sha256": sha256(body).hexdigest()})

        do_PUT = do_GET = do_DELETE = handle_request

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as endpoint:
        thread = threading.Thread(target=endpoint.serve_forever, daemon=True)
        thread.start()
        try:
            env = {
                "AVELIS_SKILLS_STORAGE": "s3",
                "AVELIS_SKILLS_S3_ENDPOINT": f"http://127.0.0.1:{endpoint.server_port}",
                "AVELIS_SKILLS_S3_BUCKET": "avelis-e2e",
                "AVELIS_SKILLS_S3_REGION": "us-east-1",
                "AVELIS_SKILLS_S3_ACCESS_KEY": secrets.token_hex(12),
                "AVELIS_SKILLS_S3_SECRET_KEY": secrets.token_hex(20),
                "AWS_MAX_ATTEMPTS": "1",
                "AWS_EC2_METADATA_DISABLED": "true",
            }
            with factory(env_overrides=env) as server, AvelisClient(server.base_url) as client:
                assert client.login(*server.admin_creds).status_code == 200
                yield client, state, server
        finally:
            endpoint.shutdown()
            thread.join(timeout=5)
