"""Credentials are redacted as syntax units, including malformed imported snippets."""

from statistics import median
from time import perf_counter

import pytest

import avelis.importer.candidates as candidates
from avelis.importer.candidates import _redact_lines, _redact_units, _SecretValueReader, redact


def _timed_redact(source: str):
    """连测 3 次取最快一次：排除机器负载的偶发抖动，仍能抓住二次方级的回溯。"""
    best = None
    for _ in range(3):
        started = perf_counter()
        result = redact(source)
        elapsed = perf_counter() - started
        best = elapsed if best is None else min(best, elapsed)
    return result, best


def _paired_growth(samples: list[tuple[str, tuple[str, int]]], *, floor: float) -> float:
    """交替测量大小样本，取相邻耗时比的中位数，避免把不同时段的最快值相除。"""
    assert len(samples) == 2
    ratios = []
    for i in range(9):
        durations = [0.0, 0.0]
        for index in (0, 1) if i % 2 == 0 else (1, 0):
            source, expected = samples[index]
            started = perf_counter()
            result = redact(source)
            durations[index] = perf_counter() - started
            assert result == expected
        ratios.append(durations[1] / max(durations[0], floor))
    return median(ratios)


def assert_redacted(source: str, expected: str, count: int = 1) -> None:
    assert redact(source) == (expected, count)
    assert redact(expected) == (expected, 0)


@pytest.fixture
def block_comment_scans(monkeypatch):
    pattern = candidates._SQL_BLOCK_COMMENT_MARKER
    counts = {"scans": 0, "markers": 0}

    class CountingPattern:
        def finditer(self, text, start):
            counts["scans"] += 1
            for marker in pattern.finditer(text, start):
                counts["markers"] += 1
                yield marker

    monkeypatch.setattr(candidates, "_SQL_BLOCK_COMMENT_MARKER", CountingPattern())
    return counts


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            """cur.execute("CREATE ROLE r PASSWORD /**/'SYNTH';")""",
            """cur.execute("CREATE ROLE r PASSWORD /**/'<redacted>';")""",
        ),
        ("ALTER ROLE r PASSWORD /* x */ 'SYNTH';", "ALTER ROLE r PASSWORD /* x */ '<redacted>';"),
        ("ALTER ROLE r PASSWORD -- c\n 'SYNTH';", "ALTER ROLE r PASSWORD -- c\n '<redacted>';"),
        ("ALTER ROLE r PASSWORD 'first\\'SYNTH\nlast';", "ALTER ROLE r PASSWORD '<redacted>';"),
        (
            "sql = r'''ALTER ROLE r PASSWORD 'first\\'SYNTH\nlast';'''",
            "sql = r'''ALTER ROLE r PASSWORD '<redacted>';'''",
        ),
    ],
    ids=["empty-block-comment", "block-comment", "line-comment", "plain-escape", "raw-host-escape"],
)
def test_sql_password_comments_and_plain_backslash_escapes(newline: str, source: str, expected: str) -> None:
    source = source.replace("\n", newline)
    expected = expected.replace("\n", newline)
    # 第一层必须读完整个值；兜底处理之后也不能留下原始口令。
    assert _redact_units(source) == (expected, 1)
    cleaned, count = redact(source)
    assert "SYNTH" not in cleaned
    assert count >= 1
    assert redact(cleaned) == (cleaned, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("comments", ["/**/", " /* x */ -- c\n /* y */ ", "-- c\n\t"])
def test_sql_password_skips_repeated_comments_before_the_value(newline: str, comments: str) -> None:
    prefix = ("ALTER ROLE r PASSWORD " + comments).replace("\n", newline)
    source = prefix + "'SYNTH';" + newline + "SELECT 1;"
    assert _redact_units(source) == (prefix + "'<redacted>';" + newline + "SELECT 1;", 1)
    assert "SYNTH" not in redact(source)[0]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("suffix", ["/*SYNTH", "/* x SYNTH", "/*\n 'SYNTH';"])
def test_unclosed_sql_password_comments_are_values(newline: str, suffix: str) -> None:
    source = ("ALTER ROLE r PASSWORD " + suffix).replace("\n", newline)
    reader = _SecretValueReader(source)
    for masked_values in (False, True):
        assert reader.password_value_start(len("ALTER ROLE r PASSWORD"), masked_values=masked_values) == source.index(
            "/*"
        )
    assert _redact_units(source)[1] == 1
    assert _redact_lines(source)[1] >= 1


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("structure", ["FROM users;", "::text FROM users;", "+ 1 FROM users;"])
def test_sql_password_structure_is_checked_after_comments(newline: str, structure: str) -> None:
    source = ("SELECT password /* x */ -- c\n /**/ " + structure).replace("\n", newline)
    for redactor in (_redact_units, _redact_lines, redact):
        assert redactor(source) == (source, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_line_fallback_does_not_treat_sql_comments_as_column_operators(newline: str) -> None:
    source = "ALTER ROLE r PASSWORD /* x */ 'SYNTH';" + newline + "SELECT 1;"
    assert _redact_lines(source) == ("ALTER ROLE r PASSWORD<redacted>" + newline + "SELECT 1;", 1)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    "value",
    [
        '(\n    "SYNTH"\n)',
        '[\n    "SYNTH"\n]',
        '{\n    "credential": "SYNTH"\n}',
        '({"nested": ["SYNTH", "fake ) ] }", "escaped\\" )"]})',
        "(['SYNTH', 'escaped\\' ] )', {'nested': (1, 2)}])",
        '(\n    """SYNTH\n    ) ] }\n    """\n)',
    ],
    ids=["parentheses", "list", "dict", "nested-double-quotes", "nested-single-quotes", "triple-quote"],
)
def test_bracketed_values_are_complete_syntax_units(newline: str, value: str) -> None:
    source = f"db_password = {value}; public = 1\nprint('public')".replace("\n", newline)
    expected = f"db_password = <redacted>; public = 1{newline}print('public')"
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    "value",
    [
        '(\n    "SYNTH"',
        '[\n    {"nested": "SYNTH"}',
        '{\n    "nested": ["SYNTH"]',
        '(\n    "SYNTH )\npublic = 1',
    ],
    ids=["parentheses", "nested-list", "dict", "unclosed-inner-quote"],
)
def test_unclosed_bracketed_values_cover_the_remaining_input(newline: str, value: str) -> None:
    source = ("password = " + value).replace("\n", newline)
    assert_redacted(source, "password = <redacted>")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("value", "replacement"),
    [
        ('("abc"\n    "SYNTH")', "<redacted>"),
        ('"a" "b"', '"<redacted>"'),
        ("'a'\t'b'", "'<redacted>'"),
        ("\"a\" 'SYNTH'", '"<redacted>"'),
        ('"a" "b" "SYNTH"', '"<redacted>"'),
        ('"""a""" "SYNTH"', '"""<redacted>"""'),
        ("'''a''' 'SYNTH'", "'''<redacted>'''"),
        ("\"\"\"a\"\"\" '''SYNTH'''", '"""<redacted>"""'),
        ('r"a" r"SYNTH"', "<redacted>"),
        ('b"a" b"SYNTH"', "<redacted>"),
        ('u"a" u"SYNTH"', "<redacted>"),
        ('br"a" BR"SYNTH"', "<redacted>"),
        ('f"a" FR"SYNTH"', "<redacted>"),
        ('"a" r"SYNTH"', '"<redacted>"'),
        ("r'''first\nSYNTH'''", "<redacted>"),
        ("\"a\" b'''first\nSYNTH'''", '"<redacted>"'),
    ],
    ids=[
        "parenthesized",
        "spaces",
        "tabs",
        "mixed-quotes",
        "three-literals",
        "triple-double-first",
        "triple-single-first",
        "mixed-triple-literals",
        "raw-prefix",
        "bytes-prefix",
        "unicode-prefix",
        "mixed-case-bytes-raw",
        "mixed-case-formatted-raw",
        "quoted-then-prefixed",
        "raw-multiline-triple",
        "quoted-then-bytes-multiline-triple",
    ],
)
def test_adjacent_string_literals_are_one_value(newline: str, value: str, replacement: str) -> None:
    source = f"API_KEY = {value}; public = 1\nprint('public')".replace("\n", newline)
    expected = f"API_KEY = {replacement}; public = 1{newline}print('public')"
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("indicator", [">", "|", ">-", "|+", ">2", "|2", ">2-", ">-2", "|2+", "|+2"])
def test_yaml_block_scalars_cover_indented_lines_and_internal_blanks(newline: str, indicator: str) -> None:
    source = (
        f"  password: {indicator}\n    SYNTH\n\n      nested text\n    \n  public: visible\noutside: visible"
    ).replace("\n", newline)
    expected = f"  password: <redacted>{newline}  public: visible{newline}outside: visible"
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("password: >2- # scalar\n  SYNTH\npublic: visible", "password: <redacted>\npublic: visible"),
        ("password: |\n  SYNTH", "password: <redacted>"),
        ("password: >\npublic: visible", "password: <redacted>\npublic: visible"),
        ("  password: |+\n    SYNTH\npublic: visible", "  password: <redacted>\npublic: visible"),
        ('password: r"a" r"SYNTH"\npublic: visible', "password: <redacted>\npublic: visible"),
        ('password: "a" r"SYNTH"\npublic: visible', 'password: "<redacted>"\npublic: visible'),
    ],
    ids=[
        "header-comment",
        "end-of-input",
        "empty-block",
        "outer-indent-boundary",
        "prefixed-adjacent-value",
        "quoted-then-prefixed",
    ],
)
def test_yaml_scalar_header_and_dedent_boundaries(newline: str, source: str, expected: str) -> None:
    assert_redacted(source.replace("\n", newline), expected.replace("\n", newline))


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("clause", "replacement"),
    [
        ("CREATE USER u IDENTIFIED BY 'SYNTH'", "CREATE USER u IDENTIFIED BY '<redacted>'"),
        ('ALTER USER u IDENTIFIED BY "SYNTH"', 'ALTER USER u IDENTIFIED BY "<redacted>"'),
        ("create user u identified by 'SYNTH'", "create user u identified by '<redacted>'"),
        (
            "CREATE USER u IDENTIFIED WITH plugin BY 'SYNTH'",
            "CREATE USER u IDENTIFIED WITH plugin BY '<redacted>'",
        ),
        (
            'ALTER USER u iDeNtIfIeD wItH plugin bY "SYNTH"',
            'ALTER USER u iDeNtIfIeD wItH plugin bY "<redacted>"',
        ),
        (
            "CREATE USER u IDENTIFIED WITH 'plugin' BY 'SYNTH'",
            "CREATE USER u IDENTIFIED WITH 'plugin' BY '<redacted>'",
        ),
        (
            'CREATE USER u IDENTIFIED WITH "plugin" BY "SYNTH"',
            'CREATE USER u IDENTIFIED WITH "plugin" BY "<redacted>"',
        ),
        (
            'CREATE USER u IDENTIFIED BY r"a" r"SYNTH"',
            "CREATE USER u IDENTIFIED BY <redacted>",
        ),
        ("CREATE ROLE u PASSWORD 'SYNTH'", "CREATE ROLE u PASSWORD '<redacted>'"),
        ("ALTER ROLE u WITH PASSWORD 'SYNTH'", "ALTER ROLE u WITH PASSWORD '<redacted>'"),
        ('alter role u with password "SYNTH"', 'alter role u with password "<redacted>"'),
        ("CREATE USER u IDENTIFIED BY SYNTH", "CREATE USER u IDENTIFIED BY <redacted>"),
        (
            "ALTER USER u IDENTIFIED BY VALUES 'SYNTH'",
            "ALTER USER u IDENTIFIED BY VALUES '<redacted>'",
        ),
    ],
    ids=[
        "identified-single",
        "identified-double",
        "identified-lowercase",
        "plugin-single",
        "plugin-mixed-case",
        "plugin-single-quoted",
        "plugin-double-quoted",
        "prefixed-adjacent-value",
        "postgres-create-role",
        "postgres-alter-role",
        "postgres-lowercase",
        "oracle-bare",
        "oracle-values",
    ],
)
def test_sql_password_clauses_read_the_following_value(newline: str, clause: str, replacement: str) -> None:
    assert_redacted(f"{clause};{newline}SELECT 1;", f"{replacement};{newline}SELECT 1;")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("# password: user's choice", "# password: <redacted>"),
        ("password = admin's choice", "password = <redacted>"),
        ("password = 123's choice", "password = <redacted>"),
        ("password = l'étudiant", "password = <redacted>"),
        ("password = foo'unclosed", "password = <redacted>"),
        ('password = foo"bar baz"; public = 1', "password = <redacted>; public = 1"),
        ("password = foo'bar baz'; public = 1", "password = <redacted>; public = 1"),
        ('password = foo"bar\nbaz"; public = 1', "password = <redacted>; public = 1"),
    ],
    ids=[
        "comment-apostrophe",
        "assignment-apostrophe",
        "numeric-apostrophe",
        "unicode-apostrophe",
        "unmatched-word-quote",
        "shell-double",
        "shell-single",
        "shell-multiline-double",
    ],
)
def test_apostrophes_preserve_following_code_and_shell_quotes_stay_complete(
    newline: str, source: str, expected: str
) -> None:
    source = source.replace("\n", newline) + f"{newline}public = 1{newline}print('public')"
    expected = expected.replace("\n", newline) + f"{newline}public = 1{newline}print('public')"
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    "value",
    [
        '(\n    "SYNTH"\n); also_covered = 1',
        '[\n    {"nested": "SYNTH"}\n]; also_covered = 1',
        '"first\nsecond"; also_covered = 1',
        ">2-\n    SYNTH\n\n    more",
        "user's choice",
    ],
    ids=["parentheses", "nested-list", "multiline-quote", "yaml-scalar", "apostrophe"],
)
def test_pending_values_expand_through_the_complete_syntax_unit(newline: str, value: str) -> None:
    prefix = f"password ={newline} \t{newline}"
    source = prefix + f"  {value}\npublic = 1".replace("\n", newline)
    assert_redacted(source, prefix + f"<redacted>{newline}public = 1")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("kind", ["brackets", "yaml", "apostrophe", "repeated-apostrophes"])
def test_pathological_syntax_units_finish_quickly(newline: str, kind: str) -> None:
    if kind == "brackets":
        source = "password = " + "(" * 20000 + f'{newline}"SYNTH"{newline}' + ")" * 20000
        source += f"{newline}public = 1"
        expected = f"password = <redacted>{newline}public = 1"
    elif kind == "yaml":
        source = f"password: >{newline}" + f"  SYNTH{newline}" * 20000 + "public: visible"
        expected = f"password: <redacted>{newline}public: visible"
    elif kind == "apostrophe":
        source = "# password: user'" + "x" * 20000 + f" choice{newline}public = 1"
        expected = f"# password: <redacted>{newline}public = 1"
    else:
        source = "password=" + "a'a'" * 20000 + f"{newline}public = 1"
        expected = f"password=<redacted>{newline}public = 1"
    actual, elapsed = _timed_redact(source)
    assert elapsed < 0.5, f"{kind}: {len(source)} chars took {elapsed:.6f}s"
    assert actual == (expected, 1)
    assert redact(expected) == (expected, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_repeated_malformed_sql_plugins_finish_quickly(newline: str) -> None:
    source = "IDENTIFIED WITH (" * 2000 + f"{newline}SELECT 1;"
    actual, elapsed = _timed_redact(source)
    assert elapsed < 0.5, f"{len(source)} chars took {elapsed:.6f}s"
    assert actual == (source, 0)
    assert redact(source) == (source, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("prefix", ["password=", "TOKEN=", "--password=", "client --api-key="])
@pytest.mark.parametrize("value", ["foo'bar\nSYNTH'", 'abc"x\nSYNTH"', "foo-'bar\nSYNTH'", "foo'bar\nSYNTH'tail"])
def test_compact_assignments_mask_complete_multiline_shell_values(newline: str, prefix: str, value: str) -> None:
    source = f"{prefix}{value}; public = 1\necho next".replace("\n", newline)
    assert_redacted(source, f"{prefix}<redacted>; public = 1{newline}echo next")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("prefix", ["password=", "TOKEN=", "--password="])
@pytest.mark.parametrize("quote", ["'", '"'])
def test_compact_assignments_with_unclosed_inner_quotes_mask_to_end(newline: str, prefix: str, quote: str) -> None:
    assert_redacted(f"{prefix}abc{quote}first{newline}SYNTH{newline}echo next", f"{prefix}<redacted>")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("flag", ["--password", "--api-key"])
@pytest.mark.parametrize("separator", [" ", "\t", "=", " = ", "\t=\t"])
@pytest.mark.parametrize("quote", ["'", '"'])
@pytest.mark.parametrize("tail", ["", "suffix"])
def test_cli_inner_quotes_mask_complete_multiline_values(newline, flag, separator, quote, tail):
    prefix = f"client {flag}{separator}"
    source = f"{prefix}foo{quote}bar{newline}SYNTH-tail{quote}{tail}; echo public{newline}echo next"
    assert_redacted(source, f"{prefix}<redacted>; echo public{newline}echo next")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("flag", ["--password", "--api-key"])
@pytest.mark.parametrize("separator", [" ", "\t", "=", " = ", "\t=\t"])
@pytest.mark.parametrize("quote", ["'", '"'])
def test_cli_unclosed_inner_quotes_mask_to_end(newline, flag, separator, quote):
    prefix = f"client {flag}{separator}"
    assert_redacted(f"{prefix}foo{quote}bar{newline}SYNTH-tail; echo public", f"{prefix}<redacted>")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("separator", [" ", "\t", "=", " = "])
@pytest.mark.parametrize("boundary", [" ", "\t", "\n", ";", "|", "&", ")", "(", "<", ">"])
def test_cli_shell_word_boundaries_keep_only_safe_following_lines(newline, separator, boundary):
    prefix = f"client --api-key{separator}"
    suffix = f'{boundary}"public"; echo public\necho next'.replace("\n", newline)
    source = f"{prefix}foo'bar{newline}SYNTH-tail'" + suffix
    if boundary == "\n":
        # 单元层保留 shell 换行边界；兜底层继续遮蔽下一行开头的字面量。
        assert _redact_units(source) == (f"{prefix}<redacted>" + suffix, 1)
        assert_redacted(source, f"{prefix}<redacted>{newline}echo next", 3)
    elif boundary == "(":
        # 值内未闭合括号由第一层直接读到全文末尾。
        assert_redacted(source, f"{prefix}<redacted>")
    else:
        # 第一层留下同一行的引号内容，兜底将该行剩余内容一并遮蔽。
        assert_redacted(source, f"{prefix}<redacted>{newline}echo next", 2)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("flag", ["--password", "--api-key"])
@pytest.mark.parametrize("space", ["", " ", "\t"])
def test_only_cli_flags_with_a_value_separator_consume_the_next_line(newline, flag, space):
    source = f"client {flag}{space}{newline}echo public"
    if space:
        assert_redacted(source, f"client {flag}{space}<redacted>", 2)
    else:
        assert_redacted(source, source, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    "value",
    [
        "foo'bar\nSYNTH-tail'",
        'foo"bar\nSYNTH-tail"',
        "foo'bar\\'tail",
        'foo"bar\\"\nSYNTH-tail"',
        "foo\\;bar'\nSYNTH-tail'",
        "foo,bar'\nSYNTH-tail'",
    ],
)
def test_cli_shell_quotes_and_escapes_preserve_later_commands(newline, value):
    source = f"client --password {value}; echo public\necho next".replace("\n", newline)
    assert_redacted(source, f"client --password <redacted>; echo public{newline}echo next")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("prefix", ["password=", "client --password=", "client --password "])
@pytest.mark.parametrize("closed", [True, False])
def test_shell_ansi_c_escaped_quote_masks_complete_value(newline, prefix, closed):
    value = "$'first" + chr(92) + "'" + newline + "SYNTH"
    suffix = "' --other x" if closed else " --other x"
    source = prefix + value + suffix
    expected = prefix + "<redacted>" + (" --other x" if closed else "")
    assert _redact_units(source) == (expected, 1)
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("prefix", ["password=", "client --password=", "client --password "])
def test_shell_ansi_c_escaped_backslash_closes_normally(newline, prefix):
    source = prefix + "$'a" + chr(92) * 2 + "b' --other x" + newline + "echo next"
    expected = prefix + "<redacted> --other x" + newline + "echo next"
    assert _redact_units(source) == (expected, 1)
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("prefix", ["client --password=", "client --password "])
def test_shell_plain_single_quote_does_not_escape_closing_quote(newline, prefix):
    source = prefix + "'a" + chr(92) + "' --other x" + newline + "echo next"
    expected = prefix + "'<redacted>' --other x" + newline + "echo next"
    assert _redact_units(source) == (expected, 1)
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("closed", [False, True])
def test_repeated_password_block_comments_finish_quickly(newline, closed):
    samples = []
    for size in (4000, 8000, 20000):
        source = (
            "sql = '''"
            + newline
            + ("ALTER ROLE r PASSWORD /* x" + newline) * size
            + ("*/" + newline if closed else "")
            + "'''"
            + newline
        )
        actual, elapsed = _timed_redact(source)
        if closed:
            # 一个 */ 只关闭最内层；其余起点未闭合，必须保守按值处理。
            expected = (
                "sql = '''"
                + newline
                + ("ALTER ROLE r PASSWORD <redacted> x" + newline) * (size - 1)
                + "ALTER ROLE r PASSWORD<redacted>"
                + newline
            )
            count = size + 2
        else:
            # 已有值以 x 结尾，不是相邻字面量拼接；保留宿主的闭合三引号。
            expected = "sql = '''" + newline + ("ALTER ROLE r PASSWORD <redacted> x" + newline) * size + "'''" + newline
            count = size
        assert actual == (expected, count)
        assert elapsed < 0.5, f"{size=}: {elapsed:.6f}s"
        if size in (4000, 8000):
            samples.append((source, (expected, count)))
    assert _paired_growth(samples, floor=1e-6) <= 2.3


@pytest.mark.parametrize("prefix", ["", "/* closed earlier */ "])
def test_unclosed_password_block_comments_do_not_search_suffix(prefix, block_comment_scans):
    source = prefix + "PASSWORD /* x " * 1000
    reader = _SecretValueReader(source)
    for index in range(1000):
        end = len(prefix) + index * len("PASSWORD /* x ") + len("PASSWORD")
        assert reader.password_value_start(end) == end + 1
    assert block_comment_scans == {"scans": 0, "markers": 0}


@pytest.mark.parametrize("masked_values", [False, True])
def test_password_block_comments_reuse_the_same_closing_search(masked_values, block_comment_scans):
    source = "PASSWORD /* x " * 1000 + "*/ FROM users"
    reader = _SecretValueReader(source)
    for index in range(1000):
        end = index * len("PASSWORD /* x ") + len("PASSWORD")
        # 只有最内层已闭合，外层不能借用它的终点而放过凭据。
        expected = None if index == 999 else end + 1
        assert reader.password_value_start(end, masked_values=masked_values) == expected
    assert block_comment_scans == {"scans": 1, "markers": 1000}


def test_block_comment_search_cache_respects_nested_pairs(block_comment_scans):
    source = "/*outer /*inner*/ tail*/ /*next*/ /*unclosed"
    reader = _SecretValueReader(source)
    outer = 2
    inner = source.index("/*", outer) + 2
    following = source.index("/*", inner) + 2
    unclosed = source.index("/*", following) + 2
    inner_end = source.index("*/")
    outer_end = source.index("*/", inner_end + 2)
    next_end = source.index("*/", outer_end + 2)
    for start, expected, searches in (
        (outer, outer_end, 1),
        (inner, inner_end, 1),  # 内层已缓存，不能借用外层终点。
        (following, next_end, 2),
        (outer, outer_end, 2),  # 回退到先前起点也不重复扫描。
        (inner, inner_end, 2),
        (unclosed, -1, 2),  # 最后一个闭合符之后无需搜索。
    ):
        assert reader.block_comment_end(start) == expected
        assert block_comment_scans["scans"] == searches
    assert block_comment_scans["markers"] == 4


def test_password_line_comment_end_is_searched_once():
    class CountingText(str):
        newline_searches = 0

        def find(self, sub, start=0, end=None):
            if sub == chr(10):
                self.newline_searches += 1
            return super().find(sub, start, len(self) if end is None else end)

    source = CountingText("PASSWORD -- x " * 1000 + chr(10) + "FROM users")
    reader = _SecretValueReader(source)
    for index in range(1000):
        assert reader.password_value_start(index * len("PASSWORD -- x ") + len("PASSWORD")) is None
    assert source.newline_searches == 1


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("filler", [0, 18, 19, 25])
@pytest.mark.parametrize("key, separator", [("password", "="), ("client --password", "="), ("client --password", " ")])
def test_shell_command_substitution_is_complete_without_line_fallback(newline, filler, key, separator):
    prefix = key + separator
    value = "$(\n" + "# filler\n" * filler + "printf '%s' 'synthetic-tail'\n)"
    source = (prefix + value + "; echo public").replace("\n", newline)
    expected = f"{prefix}<redacted>; echo public"
    assert _redact_units(source) == (expected, 1)
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("key, separator", [("password", "="), ("client --api-key", "="), ("client --password", "\t")])
@pytest.mark.parametrize(
    "value",
    [
        "${name:-\n" + "# filler\n" * 25 + "'synthetic-tail }'\n}",
        "`printf '%s'\n" + "# filler\n" * 25 + r"synthetic\`tail" + "\n`",
        "pre$(printf '%s' ')'; printf '%s' \"escaped\\\" )\")tail",
        "pre${name:-'}'}$(printf '%s' ')')`printf tail`post",
        "pre(\n'quoted )'\n(escaped\\) synthetic-tail)\n)post",
        'pre"$(printf "%s" "quoted )")"post',
        "pre$(printf `echo )`\nsynthetic-tail)post",
    ],
    ids=["parameter", "backtick", "quoted-closers", "concatenated", "parentheses", "double-quoted", "inner-backtick"],
)
def test_shell_paired_units_and_suffixes_are_one_word(newline, key, separator, value):
    prefix = key + separator
    source = f"{prefix}{value}; echo public\necho next".replace("\n", newline)
    expected = f"{prefix}<redacted>; echo public{newline}echo next"
    assert _redact_units(source) == (expected, 1)
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("key, separator", [("password", "="), ("client --password", "="), ("client --password", " ")])
@pytest.mark.parametrize("opening", ["$(", "${", "`", "pre("])
def test_unclosed_shell_units_cover_the_remaining_text(newline, key, separator, opening):
    prefix = key + separator
    source = f"{prefix}{opening}{newline}synthetic-tail{newline}echo next"
    expected = f"{prefix}<redacted>"
    assert _redact_units(source) == (expected, 1)
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("kind", ["nested", "lines"])
@pytest.mark.parametrize("closed", [True, False])
def test_large_shell_substitutions_finish_quickly(newline, kind, closed):
    samples = []
    for size in (10000, 20000):
        value = "(" * size + "'synthetic-tail'" if kind == "nested" else f"# filler{newline}" * size
        suffix = ")" * size if kind == "nested" else ""
        prefix = "client --password" + "="
        source = prefix + "$(" + value
        if closed:
            source += suffix + "); echo public"
        expected = "client --password=<redacted>" + ("; echo public" if closed else "")
        actual, elapsed = _timed_redact(source)
        assert actual == (expected, 1)
        assert elapsed < 0.5, f"{kind}, {closed=}, {size=}: {elapsed:.6f}s"
        samples.append((source, (expected, 1)))
    # 小样本只有几毫秒，比值会被机器负载放大；分母设 10ms 下限，真正的二次方回溯在 20000 时是秒级，照样能抓住
    assert _paired_growth(samples, floor=0.01) < 2.6


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("kind", ["repeated-quotes", "unclosed-quote", "repeated-values"])
def test_cli_shell_values_finish_quickly(newline, kind):
    if kind == "repeated-quotes":
        source = "client --password " + "a'a'" * 20000 + f"; echo public{newline}echo next"
        expected, count = f"client --password <redacted>; echo public{newline}echo next", 1
    elif kind == "unclosed-quote":
        source = "client --password foo'" + f"SYNTH{newline}" * 20000
        expected, count = "client --password <redacted>", 1
    else:
        source = f"client --password foo'first{newline}SYNTH'; echo public{newline}" * 2000
        expected = f"client --password <redacted>; echo public{newline}" * 2000
        count = 2000
    actual, elapsed = _timed_redact(source)
    assert elapsed < 0.5, f"{kind}: {len(source)} chars took {elapsed:.6f}s"
    assert actual == (expected, count)
    assert redact(expected) == (expected, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    "prefix",
    ["# password: ", "password:", "password = ", "password= ", "password =", "password\t=\t"],
)
def test_prose_apostrophes_keep_following_code_with_non_shell_separators(newline: str, prefix: str) -> None:
    assert_redacted(f"{prefix}user's choice{newline}import os", f"{prefix}<redacted>{newline}import os")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    "source",
    [
        "SELECT password FROM users;",
        "SELECT u.password, name FROM t WHERE password IS NOT NULL;",
        "SELECT password IS NULL FROM users;",
        "ORDER BY password",
        "GROUP BY password",
        "SELECT password > 1, password < 2, password != 3 FROM users;",
        "SELECT password_hash, u.password_hash FROM users;",
        'SELECT "password" FROM users;',
        "SELECT \"password\" 'public' FROM users;",
        "SELECT `password` 'public' FROM users;",
        "SELECT [password] 'public' FROM users;",
        "SELECT 'password' 'public' FROM users;",
        '"password" \n : \n "public"',
        "PASSWORD NULL;",
        "CREATE ROLE r PASSWORD NULL;",
        "ALTER USER u WITH UNENCRYPTED PASSWORD NULL;",
        "CREATE ROLE r; SELECT password FROM users;",
        "-- CREATE ROLE r\nSELECT password FROM users;",
        "SELECT PASSWORD <> other, PASSWORD IS NULL FROM t;",
        "PASSWORD ORDER BY name;",
        "PASSWORD GROUP BY name;",
        "SELECT password, name FROM users;",
        "SELECT password::text FROM users;",
        "ALTER ROLE r PASSWORD DISABLE;",
    ],
)
def test_sql_password_columns_and_null_are_preserved(newline: str, source: str) -> None:
    source = source.replace("\n", newline)
    assert_redacted(source, source, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_bare_secret_key_family_with_quoted_tail_triggers_line_fallback(newline: str) -> None:
    # 完整键名族包含 myPASSWORD；同一行的引号内容由整行兜底遮蔽。
    source = "myPASSWORD 'public'; PASSWORD_hash 'public';"
    assert_redacted(source.replace("\n", newline), "myPASSWORD<redacted>")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("PASSWORD\nSELECT 1;", "PASSWORD\n<redacted> 1;"),
        ("SELECT 1; PASSWORD SYNTH;", "SELECT 1; PASSWORD <redacted>;"),
        ("SELECT 'CREATE ROLE r;'; PASSWORD SYNTH;", "SELECT 'CREATE ROLE r;'; PASSWORD <redacted>;"),
        ("CREATE ROLE r PASSWORD SYNTH;", "CREATE ROLE r PASSWORD <redacted>;"),
        (
            "ALTER USER u WITH UNENCRYPTED PASSWORD SYNTH;",
            "ALTER USER u WITH UNENCRYPTED PASSWORD <redacted>;",
        ),
        (
            "CREATE\nROLE r WITH LOGIN ENCRYPTED PASSWORD SYNTH;",
            "CREATE\nROLE r WITH LOGIN ENCRYPTED PASSWORD <redacted>;",
        ),
        ('ALTER ROLE "name;quoted" WITH PASSWORD SYNTH;', 'ALTER ROLE "name;quoted" WITH PASSWORD <redacted>;'),
        ("/* heading; */ ALTER USER u PASSWORD SYNTH;", "/* heading; */ ALTER USER u PASSWORD <redacted>;"),
        ("PASSWORD $1tag$public$1tag$;", "PASSWORD <redacted>;"),
        ("PASSWORD $tag-name$public$tag-name$;", "PASSWORD <redacted>;"),
        ("PASSWORD Q'public';", "PASSWORD <redacted>;"),
    ],
)
def test_sql_password_unknown_units_are_redacted_by_default(newline: str, source: str, expected: str) -> None:
    # 旧期望只接受已列出的字面量；反向规则下，这些单元都不属于可保留的结构。
    assert_redacted(source.replace("\n", newline), expected.replace("\n", newline))


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("host_quote", ["'", '"'])
@pytest.mark.parametrize("quote", ["'", '"'])
@pytest.mark.parametrize("value", ["SYNTH", "first\nSYNTH", "", "first; ) SYNTH"])
@pytest.mark.parametrize("command", ["CREATE", "ALTER"])
def test_host_escaped_sql_password_quotes_are_complete_units(newline, host_quote, quote, value, command):
    prefix = f"cur.execute({host_quote}{command} ROLE r PASSWORD "
    suffix = f";{host_quote}); token=next\nSELECT 1;"
    source = prefix + "\\" + quote + value + "\\" + quote + suffix
    # 第一层遮住口令与 token；兜底只补遮当前行，保留下一条 SQL。
    expected = f"cur.execute({host_quote}{command} ROLE r PASSWORD<redacted>{newline}SELECT 1;"
    assert_redacted(source.replace("\n", newline), expected, 3)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("quote", ["'", '"', "'''", '"""'])
@pytest.mark.parametrize("suffix", [" + pw", ")", ", pw)", "", "\npublic = 1"])
def test_password_at_end_of_host_string_preserves_only_clear_concatenation(newline, quote, suffix):
    source = f"sql = {quote}ALTER ROLE r PASSWORD {quote}{suffix}".replace("\n", newline)
    if suffix == " + pw":
        assert_redacted(source, source, 0)
    else:
        expected = f"sql = {quote}ALTER ROLE r PASSWORD<redacted>"
        # 关键字后只有宿主闭合引号时，下一非空行也属于保守遮蔽范围。
        assert_redacted(source, expected, 2 if suffix.startswith("\n") else 1)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("quote", ["'", '"'])
@pytest.mark.parametrize("value", [" + ", ")", ",", ";", "", "SYNTH"])
def test_sql_literal_punctuation_is_not_a_host_string_end(newline, quote, value):
    # 与宿主引号不同的 SQL 引号，以及没有宿主字符串的 SQL，均按完整字面量遮蔽。
    host_quote = '"' if quote == "'" else "'"
    clause = f"ALTER ROLE r PASSWORD {quote}{value}{quote};"
    expected = f"ALTER ROLE r PASSWORD {quote}<redacted>{quote};"
    for wrapper in ("{}", f"cur.execute({host_quote}{{}}{host_quote})"):
        source = wrapper.format(clause) + newline
        if wrapper == "{}":
            assert_redacted(source, expected + newline)
        else:
            assert_redacted(source, f"cur.execute({host_quote}ALTER ROLE r PASSWORD<redacted>{newline}", 2)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    "word",
    "FROM WHERE AND OR NOT IS NULL AS ON IN LIKE ILIKE BETWEEN ORDER GROUP BY HAVING LIMIT OFFSET ASC DESC "
    "UNION JOIN LEFT RIGHT INNER OUTER WHEN THEN ELSE END SET VALUES INTO RETURNING DISABLE".split(),
)
def test_password_structure_keywords_are_preserved_after_whitespace(newline, word):
    for space in (" ", "\t", newline + " \t"):
        source = f"SELECT pAsSwOrD{space}{word.lower()}"
        assert_redacted(source, source, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("symbol", list(",);=<>!.+-*/|%:"))
def test_password_structure_symbols_are_preserved_after_whitespace(newline, symbol):
    for space in (" ", "\t", newline + " \t"):
        source = f"SELECT password{space}{symbol}"
        assert_redacted(source, source, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("space", ["", " ", "\t"])
def test_password_type_cast_is_not_an_assignment(newline, space):
    source = f"SELECT password{space}::text, password{space}::varchar FROM users;{newline}SELECT 1;"
    assert_redacted(source, source, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("value", "replacement"),
    [
        ("SYNTH", "<redacted>"),
        ("from_secret", "<redacted>"),
        ("$PW", "<redacted>"),
        ("${PW}", "<redacted>"),
        ("%(pw)s", "<redacted>"),
        (":pw", ":<redacted>"),
        ("Q'SYNTH with space'", "<redacted>"),
        ('unknown"SYNTH with space"', "<redacted>"),
        (r"custom\'SYNTH with space\'", "<redacted>"),
        (r"custom\"SYNTH with space\"", "<redacted>"),
        (r"\'first\'\'SYNTH\'", "<redacted>"),
        (r"\"first\"\"SYNTH\"", "<redacted>"),
        (r"E\'first\\\'SYNTH\'", "<redacted>"),
    ],
)
def test_password_bare_values_variables_and_unknown_prefixes_are_redacted(newline, value, replacement):
    source = f"cur.execute('ALTER ROLE r PASSWORD {value};'){newline}SELECT 1;"
    # 首值已经遮蔽时仍检查行内剩余内容，后续 SQL 原样保留。
    if replacement == ":<redacted>":
        expected = "cur.execute('ALTER ROLE r PASSWORD :<redacted>"
    else:
        expected = "cur.execute('ALTER ROLE r PASSWORD<redacted>"
    assert_redacted(source, expected + newline + "SELECT 1;", 2)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("quote", ["'", '"'])
def test_unclosed_host_escaped_password_literal_masks_to_end(newline, quote):
    source = f"cur.execute('ALTER ROLE r PASSWORD \\{quote}first{newline}SYNTH"
    assert_redacted(source, "cur.execute('ALTER ROLE r PASSWORD <redacted>")


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_password_uses_word_boundaries_and_preserves_bare_cli_flag(newline):
    source = f"pre-PASSWORD SYNTH;{newline}client --password{newline}public = 1"
    expected = f"pre-PASSWORD <redacted>;{newline}client --password{newline}public = 1"
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("kind", ["escaped-literal", "bare-value", "host-end", "long-escaped-literal"])
def test_default_password_units_finish_quickly(newline, kind):
    if kind == "escaped-literal":
        source = f"cur.execute('CREATE ROLE r PASSWORD \\'SYNTH\\';'){newline}" * 2000
        expected, count = f"cur.execute('CREATE ROLE r PASSWORD<redacted>{newline}" * 2000, 4000
    elif kind == "bare-value":
        source = f"cur.execute('ALTER ROLE r PASSWORD SYNTH'){newline}" * 2000
        expected, count = f"cur.execute('ALTER ROLE r PASSWORD<redacted>{newline}" * 2000, 4000
    elif kind == "host-end":
        source = f"sql = 'ALTER ROLE r PASSWORD ' + pw{newline}" * 2000
        expected, count = source, 0
    else:
        source = "PASSWORD \\" + '"' + f"SYNTH{newline}" * 20000 + '\\"; SELECT 1;'
        expected, count = "PASSWORD <redacted>; SELECT 1;", 1
    actual, elapsed = _timed_redact(source)
    assert elapsed < 0.5, f"{kind}: {len(source)} chars took {elapsed:.6f}s"
    assert actual == (expected, count)
    assert redact(expected) == (expected, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("clause", "expected"),
    [
        ("CREATE ROLE r PASSWORD 'SYNTH'", "CREATE ROLE r PASSWORD '<redacted>'"),
        ("ALTER ROLE r WITH ENCRYPTED PASSWORD 'SYNTH'", "ALTER ROLE r WITH ENCRYPTED PASSWORD '<redacted>'"),
        ("ALTER USER u PASSWORD 'SYNTH'", "ALTER USER u PASSWORD '<redacted>'"),
        ("PASSWORD 'SYNTH'", "PASSWORD '<redacted>'"),
        ("PASSWORD'SYNTH'", "PASSWORD'<redacted>'"),
        ('PASSWORD "SYNTH"', 'PASSWORD "<redacted>"'),
        ('PASSWORD"SYNTH"', 'PASSWORD"<redacted>"'),
        ("PASSWORD E'SYNTH with space'", "PASSWORD <redacted>"),
        ("PASSWORD e'first\nSYNTH'", "PASSWORD <redacted>"),
        ("PASSWORD $$SYNTH with space$$", "PASSWORD <redacted>"),
        ("PASSWORD$$SYNTH with space$$", "PASSWORD<redacted>"),
        ("PASSWORD $$first\nSYNTH$$", "PASSWORD <redacted>"),
        ("PASSWORD\n  'SYNTH'", "PASSWORD\n  '<redacted>'"),
        # 双引号跟在独立 PASSWORD 后面时按字面量处理，不再判断列引用语境。
        ('SELECT u.password "display_name" FROM users', 'SELECT u.password "<redacted>" FROM users'),
        ('SELECT u. password "display_name" FROM users', 'SELECT u. password "<redacted>" FROM users'),
        (
            "CREATE ROLE \"reporting\"PASSWORD 'SYNTH'",
            "CREATE ROLE \"reporting\"PASSWORD '<redacted>'",
        ),
        ("UPDATE users SET password = 'SYNTH'", "UPDATE users SET password = '<redacted>'"),
        ("ALTER USER u IDENTIFIED BY SYNTH", "ALTER USER u IDENTIFIED BY <redacted>"),
        ("ALTER USER u IDENTIFIED WITH plugin BY SYNTH", "ALTER USER u IDENTIFIED WITH plugin BY <redacted>"),
    ],
)
def test_sql_password_credentials_remain_redacted(newline: str, clause: str, expected: str) -> None:
    source = f"{clause};\nSELECT password FROM users;".replace("\n", newline)
    expected = f"{expected};\nSELECT password FROM users;".replace("\n", newline)
    assert_redacted(source, expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_repeated_sql_password_columns_finish_quickly(newline: str) -> None:
    source = f"SELECT password FROM users;{newline}" * 2000
    actual, elapsed = _timed_redact(source)
    assert elapsed < 0.5, f"{len(source)} chars took {elapsed:.6f}s"
    assert actual == (source, 0)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("wrapper", ["{}", 'psql -c "{}"', 'cur.execute("{}")'])
@pytest.mark.parametrize("keyword", ["PASSWORD", "pAsSwOrD"])
@pytest.mark.parametrize(
    ("literal", "replacement"),
    [
        ("'SYNTH'", "'<redacted>'"),
        ('"SYNTH"', '"<redacted>"'),
        ("E'first\\'SYNTH\nlast'", "<redacted>"),
        ("e'first\\\\'", "<redacted>"),
        ("U&'first\\0061SYNTH\nlast'", "<redacted>"),
        ("u&'SYNTH'", "<redacted>"),
        ("N'SYNTH'", "<redacted>"),
        ("n'SYNTH'", "<redacted>"),
        ("B'010101'", "<redacted>"),
        ("b'010101'", "<redacted>"),
        ("X'ABCD'", "<redacted>"),
        ("x'ABCD'", "<redacted>"),
        ("$$first\nSYNTH$$", "<redacted>"),
        ("$pw$SYNTH$pw$", "<redacted>"),
        ("$tag_1$first\nSYNTH$tag_1$", "<redacted>"),
        ("$_标签1$first$other$SYNTH$_标签1$", "<redacted>"),
        ("'first''SYNTH\nlast'", "'<redacted>'"),
        ('"first""SYNTH\nlast"', '"<redacted>"'),
        ("U&'first''SYNTH'", "<redacted>"),
        ("N'first''SYNTH'", "<redacted>"),
        ("'SYNTH\\'", "'<redacted>'"),
        ('"SYNTH\\"', '"<redacted>"'),
    ],
)
def test_sql_password_literals_are_redacted_inside_any_wrapper(
    newline: str, wrapper: str, keyword: str, literal: str, replacement: str
) -> None:
    source = wrapper.format(f"CREATE ROLE reporting {keyword} {literal};") + "\nSELECT 1;"
    expected = wrapper.format(f"CREATE ROLE reporting {keyword} {replacement};") + "\nSELECT 1;"
    if literal in ("'SYNTH\\'", '"SYNTH\\"'):
        # 末尾引号被反斜杠转义：没有后续同类引号时覆盖到全文末尾。
        expected = wrapper.split("{}")[0] + f"CREATE ROLE reporting {keyword} {replacement}"
        if literal.startswith('"') and wrapper != "{}":
            # 双引号宿主的闭合引号成为 SQL 值终点，后续行仍然保留。
            expected += (")" if wrapper == 'cur.execute("{}")' else "") + newline + "SELECT 1;"
        assert_redacted(source.replace("\n", newline), expected)
        return
    if wrapper != "{}":
        # 剩余宿主语法只影响当前行，不能让下一条 SQL 消失。
        if wrapper == 'psql -c "{}"':
            expected = f'psql -c "CREATE ROLE reporting {keyword}<redacted>'
        else:
            expected = f'cur.execute("CREATE ROLE reporting {keyword}<redacted>'
        assert_redacted(source.replace("\n", newline), expected + newline + "SELECT 1;", 2)
    else:
        assert_redacted(source.replace("\n", newline), expected.replace("\n", newline))


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("literal", ["'SYNTH'", "U&'SYNTH'", "N'SYNTH'", "$$SYNTH$$", "$tag$SYNTH$tag$"])
@pytest.mark.parametrize("space", ["", " \t", "\n  "])
def test_sql_password_literal_boundaries_preserve_surrounding_text(newline: str, literal: str, space: str) -> None:
    # 前一个角色名的闭合引号不应把 PASSWORD 误判成引号标识符。
    prefix = f'cur.execute("ALTER ROLE "reporting"PASSWORD{space}'
    replacement = "'<redacted>'" if literal.startswith("'") else "<redacted>"
    source = prefix + literal + '); PUBLIC;"  # visible\nSELECT 1;'
    expected = prefix + replacement + '); PUBLIC;"  # visible\nSELECT 1;'
    if not space and literal.startswith(("U", "N")):
        # PASSWORDU / PASSWORDN 没有词边界，不是独立关键字。
        assert_redacted(source.replace("\n", newline), source.replace("\n", newline), 0)
        return
    if space != "\n  ":
        assert_redacted(
            source.replace("\n", newline),
            'cur.execute("ALTER ROLE "reporting"PASSWORD<redacted>' + newline + "SELECT 1;",
            2,
        )
        return
    assert_redacted(source.replace("\n", newline), expected.replace("\n", newline))


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize(
    ("literal", "replacement"),
    [
        ("'first\nSYNTH", "'<redacted>'"),
        ('"first\nSYNTH', '"<redacted>"'),
        ("E'first\\'\nSYNTH", "<redacted>"),
        ("U&'first\nSYNTH", "<redacted>"),
        ("N'first\nSYNTH", "<redacted>"),
        ("B'0101\n0101", "<redacted>"),
        ("X'ABCD\nABCD", "<redacted>"),
        ("$$first\nSYNTH", "<redacted>"),
        ("$pw$first\nSYNTH", "<redacted>"),
        ("$Tag$SYNTH$tag$", "<redacted>"),
    ],
)
def test_unclosed_sql_password_literals_cover_to_end(newline: str, literal: str, replacement: str) -> None:
    source = 'cur.execute("ALTER ROLE r PASSWORD ' + literal + "\nremaining input"
    expected = 'cur.execute("ALTER ROLE r PASSWORD ' + replacement
    assert_redacted(source.replace("\n", newline), expected)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_sql_literal_closing_resumes_redaction_on_the_same_line(newline: str) -> None:
    source = "PASSWORD E'first\\'SYNTH'; PASSWORD $pw$second$pw$; token=third;\nSELECT 1;"
    expected = "PASSWORD <redacted>; PASSWORD <redacted>; token=<redacted>;\nSELECT 1;"
    assert_redacted(source.replace("\n", newline), expected.replace("\n", newline), 3)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("kind", ["doubled-quotes", "dollar-body", "long-tag", "repeated-literals"])
def test_sql_password_literals_finish_quickly(newline: str, kind: str) -> None:
    if kind == "doubled-quotes":
        source = "PASSWORD '" + "''" * 20000 + "SYNTH'"
        expected, count = "PASSWORD '<redacted>'", 1
    elif kind == "dollar-body":
        source = "PASSWORD $pw$" + (f"$other$SYNTH{newline}" * 20000) + "$pw$"
        expected, count = "PASSWORD <redacted>", 1
    elif kind == "long-tag":
        delimiter = "$" + "t" * 20000 + "$"
        source = "PASSWORD " + delimiter + "SYNTH" + delimiter
        expected, count = "PASSWORD <redacted>", 1
    else:
        source = f'cur.execute("ALTER ROLE r PASSWORD $pw$SYNTH$pw$"){newline}' * 2000
        expected, count = f'cur.execute("ALTER ROLE r PASSWORD<redacted>{newline}' * 2000, 4000
    actual, elapsed = _timed_redact(source)
    assert elapsed < 0.5, f"{kind}: {len(source)} chars took {elapsed:.6f}s"
    assert actual == (expected, count)
    assert redact(expected) == (expected, 0)
