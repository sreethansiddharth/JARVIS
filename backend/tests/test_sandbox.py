import os
import subprocess

import pytest

from backend.security.sandbox import SandboxError, resolve_safe_path


def make_link(link, target):
    """Symlink, or a directory junction on Windows without symlink privilege (same escape risk)."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if os.name != "nt":
            pytest.skip("symlinks unavailable")
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if r.returncode != 0:
            pytest.skip("cannot create symlink or junction")


@pytest.fixture
def ws(tmp_path):
    w = tmp_path / "ws"
    w.mkdir()
    return w


def test_relative_path_inside_workspace(ws):
    assert resolve_safe_path("proj/file.txt", ws) == (ws / "proj" / "file.txt").resolve()


def test_absolute_path_inside_workspace(ws):
    assert resolve_safe_path(str(ws / "a.txt"), ws) == (ws / "a.txt").resolve()


def test_workspace_itself_allowed(ws):
    assert resolve_safe_path(str(ws), ws) == ws.resolve()


@pytest.mark.parametrize("bad", ["../secret.txt", "a/../../secret.txt", "..\\secret.txt", "a/..", ".."])
def test_traversal_rejected(ws, bad):
    with pytest.raises(SandboxError):
        resolve_safe_path(bad, ws)


@pytest.mark.parametrize("bad", ["C:\\Windows\\win.ini", "/etc/passwd", "\\\\server\\share\\x", "C:foo", ""])
def test_outside_or_odd_paths_rejected(ws, bad):
    with pytest.raises(SandboxError):
        resolve_safe_path(bad, ws)


def test_nul_byte_rejected(ws):
    with pytest.raises(SandboxError):
        resolve_safe_path("a\x00b", ws)


def test_sibling_with_same_prefix_rejected(ws):
    sibling = ws.parent / (ws.name + "-evil")
    sibling.mkdir()
    with pytest.raises(SandboxError):
        resolve_safe_path(str(sibling / "x.txt"), ws)


def test_symlink_escaping_root_rejected(ws, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s")
    link = ws / "link"
    make_link(link, outside)
    with pytest.raises(SandboxError):
        resolve_safe_path("link/secret.txt", ws)


def test_symlink_inside_root_allowed(ws):
    (ws / "real").mkdir()
    link = ws / "alias"
    make_link(link, ws / "real")
    assert resolve_safe_path("alias/x.txt", ws) == (ws / "real" / "x.txt").resolve()
