"""元数据库联调的隔离和清理边界，不连接实际 Docker。"""

from __future__ import annotations

import subprocess

import pytest

from tests.metadb import engine_env


def test_external_engine_requires_opt_in_and_hides_credentials(monkeypatch):
    monkeypatch.delenv("AVELIS_HIVE_TEST_PORT", raising=False)
    with pytest.raises(pytest.skip.Exception, match="AVELIS_HIVE_TEST_PORT"):
        engine_env.configured_engine("hive")
    monkeypatch.setenv("AVELIS_HIVE_TEST_PORT", "20000")
    monkeypatch.setenv("AVELIS_HIVE_TEST_PASSWORD", "external-test-value")
    endpoint = engine_env.configured_engine("hive")
    assert endpoint["port"] == 20000 and endpoint["password"] == "external-test-value"
    assert endpoint["password"] not in repr(endpoint) and endpoint["password"] not in str(endpoint)


@pytest.fixture
def compose(monkeypatch):
    calls = []
    replies = {"context": "unix:///var/run/docker.sock", "ps": "", "up": "", "port": "127.0.0.1:40123", "down": ""}

    def run(cmd, **kwargs):
        if cmd[1] == "context":
            return replies["context"]
        assert cmd[1:3] == ["compose", "-p"] and cmd[4:6] == ["-f", "compose.yaml"]
        args = cmd[6:]
        calls.append((cmd[3], args))
        env = kwargs["env"]
        assert env["COMPOSE_DISABLE_ENV_FILE"] == "1" and "COMPOSE_FILE" not in env
        assert "AVELIS_HIVE_TEST_HOST" not in env and env["HIVE_PORT"] == "0"
        if args[0] == "up" and replies["up"] == "fail":
            raise subprocess.CalledProcessError(1, cmd)
        return replies[args[0]]

    monkeypatch.setenv("COMPOSE_FILE", "unrelated.yml")
    monkeypatch.setenv("AVELIS_HIVE_TEST_HOST", "unrelated.example")
    monkeypatch.setattr(subprocess, "check_output", run)
    return calls, replies


def test_engine_uses_ldap_waits_for_sql_and_cleans_up_on_test_failure(compose, monkeypatch):
    calls, _ = compose
    attempts = []
    monkeypatch.setattr(engine_env.time, "sleep", lambda _: None)

    def execute(endpoint, sql):
        assert endpoint["host"] == "127.0.0.1" and endpoint["port"] == 40123
        assert endpoint["auth"] == "LDAP" and endpoint["password"] and endpoint["password"] not in repr(endpoint)
        attempts.append(sql)
        if len(attempts) == 1:
            raise ConnectionRefusedError

    with pytest.raises(ValueError, match="fixture failed"):
        with engine_env.docker_engine("hive", execute):
            assert attempts == ["SELECT 1", "SELECT 1"]
            raise ValueError("fixture failed")
    assert len({project for project, _ in calls}) == 1
    assert calls[0][0].startswith("avelis-metadb-hive-")
    assert calls[-1][1][:2] == ["down", "--volumes"]


@pytest.mark.parametrize("key, response", [("context", "ssh://other"), ("ps", "already-running")])
def test_engine_does_not_touch_a_remote_or_existing_project(compose, key, response):
    calls, replies = compose
    replies[key] = response
    with pytest.raises(RuntimeError):
        with engine_env.docker_engine("hive", lambda *_: None):
            pytest.fail("unexpected startup")
    assert all(args[0] == "ps" for _, args in calls)


@pytest.mark.parametrize("key, response", [("up", "fail"), ("port", "0.0.0.0:40123")])
def test_partial_startup_is_cleaned_without_using_unverified_port(compose, key, response):
    calls, replies = compose
    replies[key] = response
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
        with engine_env.docker_engine("hive", lambda *_: pytest.fail("unexpected SQL")):
            pytest.fail("unexpected startup")
    assert calls[-1][1][:2] == ["down", "--volumes"]
