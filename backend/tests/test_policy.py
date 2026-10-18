import pytest

from backend.security.policy import classify, find_sensitive
from backend.tools.registry import Prepared, ToolContext, build_default_registry


@pytest.fixture
def ws(tmp_path):
    w = tmp_path / "ws"
    w.mkdir()
    return w


def prep(ws, op, rel, content=None, extra=()):
    return Prepared(op, "s", [str(ws / rel), *[str(ws / e) for e in extra]], content=content)


def tier(ws, op, rel, content=None, **kw):
    return classify(prep(ws, op, rel, content), ws, **kw)


# ---- tests required by spec section 5.5 ----
def test_env_file_is_tier3(ws):
    assert tier(ws, "create_file", "proj/.env", "X=1").tier == 3
    assert tier(ws, "modify_file", ".env", "X=1").tier == 3


def test_data_and_memory_dirs_are_tier3(ws):
    assert tier(ws, "create_file", "data/jarvis.txt", "hello").tier == 3
    assert tier(ws, "create_file", "memory/notes.md", "hello").tier == 3
    assert tier(ws, "create_folder", "data").tier == 3


def test_fake_api_key_in_text_is_tier3(ws):
    c = tier(ws, "create_file", "proj/notes.txt", "my key is AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12345")
    assert c.tier == 3 and c.mode == "safe" and any("api key" in r for r in c.reasons)


def test_new_file_in_project_is_tier1_batch(ws):
    c = tier(ws, "create_file", "agri-ai/src/main.py", "print('hi')\n")
    assert (c.tier, c.mode, c.project) == (1, "batch", "agri-ai")


def test_claimed_lower_tier_is_ignored(ws):
    reg = build_default_registry()
    ctx = ToolContext(ws, None)
    tool, clean, prepared, err = reg.prepare(
        "write_file", {"path": "proj/.env", "content": "A=1", "tier": 1, "mode": "batch", "risk": "read"}, ctx)
    assert err is None
    assert "tier" not in clean and "mode" not in clean and "risk" not in clean
    assert classify(prepared, ws).tier == 3


# ---- other tiers ----
def test_new_top_level_folder_is_tier1(ws):
    assert tier(ws, "create_folder", "test-project").tier == 1


def test_modify_existing_in_project_is_tier2_batch(ws):
    c = tier(ws, "modify_file", "proj/a.py", "x = 1")
    assert (c.tier, c.mode) == (2, "batch")


def test_file_in_workspace_root_is_tier3(ws):
    assert tier(ws, "create_file", "loose.txt", "hi").tier == 3
    assert tier(ws, "modify_file", "loose.txt", "hi").tier == 3


@pytest.mark.parametrize("op", ["delete", "move", "rename"])
def test_destructive_ops_are_tier3_safe(ws, op):
    c = classify(prep(ws, op, "proj/a.txt", extra=["proj/b.txt"]), ws)
    assert (c.tier, c.mode) == (3, "safe")


def test_unknown_op_and_no_paths_are_tier3(ws):
    assert tier(ws, "mystery", "proj/a").tier == 3
    assert classify(Prepared("create_file", "s", []), ws).tier == 3


def test_outside_workspace_is_tier3(ws, tmp_path):
    assert classify(Prepared("create_file", "s", [str(tmp_path / "elsewhere.txt")]), ws).tier == 3


def test_sensitive_folder_forces_tier3(ws):
    c = tier(ws, "create_file", "taxes/2025/a.txt", "hello", sensitive_folders=[ws / "taxes"])
    assert c.tier == 3 and any("sensitive" in r for r in c.reasons)
    assert tier(ws, "create_file", "other/a.txt", "hello", sensitive_folders=[ws / "taxes"]).tier == 1


def test_protected_roots_forces_tier3(ws):
    assert tier(ws, "create_file", "proj/logs/x.txt", "hi", protected_roots=[ws / "proj" / "logs"]).tier == 3


@pytest.mark.parametrize("name", ["proj/server.pem", "proj/id_rsa", "proj/my_credentials.json", "proj/api_key.txt",
                                  "proj/.env.local", "proj/passwords.txt"])
def test_credential_filenames_are_tier3(ws, name):
    assert tier(ws, "create_file", name, "hello").tier == 3


@pytest.mark.parametrize("text,label", [
    ("password = hunter2hunter2", "credential"),
    ("-----BEGIN RSA PRIVATE KEY-----", "private key"),
    ("card 4111 1111 1111 1111", "card number"),
    ("ssn 123-45-6789", "government id"),
    ("aadhaar 2345 6789 0123", "government id"),
    ("mail me at someone@example.com", "email address"),
    ("call +91 98765 43210", "phone number"),
    ("call 9876543210", "phone number"),
    ("patient diagnosis: flu", "medical or financial detail"),
])
def test_sensitive_patterns_detected(text, label):
    assert label in find_sensitive(text)


@pytest.mark.parametrize("text", ["def add(a, b):\n    return a + b\n", "# Agri AI\nA crop yield model.\n",
                                  "version 1.2.3 build 20240101", "order 4111 1111 1111 1112 failed luhn"])
def test_ordinary_text_is_not_sensitive(text):
    assert find_sensitive(text) == []
