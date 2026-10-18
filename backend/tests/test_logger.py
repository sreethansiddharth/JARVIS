import json

from backend.core.db import init_db
from backend.core.logger import REDACTED, ActivityLogger, Redactor

from .conftest import FAKE_GEMINI_KEY


def make(tmp_path, secret=None):
    db = tmp_path / "t.db"
    init_db(db)
    r = Redactor()
    r.add_secret(secret)
    return ActivityLogger(tmp_path / "logs", db, r)


def read_all(tmp_path):
    return "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "logs").glob("*.jsonl"))


def test_writes_jsonl_with_date_name(tmp_path):
    lg = make(tmp_path)
    lg.log("test", "hello", a=1)
    files = list((tmp_path / "logs").glob("*.jsonl"))
    assert len(files) == 1 and len(files[0].stem) == 10
    entry = json.loads(files[0].read_text(encoding="utf-8").splitlines()[0])
    assert entry["type"] == "test" and entry["data"] == {"a": 1}


def test_redacts_patterns_and_registered_secret(tmp_path):
    lg = make(tmp_path, secret="my-custom-secret-value")
    lg.log(
        "t",
        f"key {FAKE_GEMINI_KEY} and my-custom-secret-value and Bearer abcdefghijklmnop1234567890",
        nested={"api_key": "plainvalue", "list": ["sk-abcdefghijklmnopqrstuv", "password=hunter2"]},
        digest="a" * 64,
    )
    out = read_all(tmp_path)
    for leaked in (FAKE_GEMINI_KEY, "my-custom-secret-value", "abcdefghijklmnop1234567890",
                   "plainvalue", "sk-abcdefghijklmnopqrstuv", "hunter2", "a" * 64):
        assert leaked not in out
    assert REDACTED in out


def test_db_mirror_is_redacted_and_queryable(tmp_path):
    lg = make(tmp_path)
    lg.log("x", f"token={FAKE_GEMINI_KEY}")
    lg.log("y", "ok")
    rows = lg.recent()
    assert [r["type"] for r in rows] == ["y", "x"]
    assert FAKE_GEMINI_KEY not in json.dumps(rows)
    assert [r["type"] for r in lg.recent(type="x")] == ["x"]
