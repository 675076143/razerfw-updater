"""Where the cache lives when the command that needs it runs under `sudo`.

The bug this exists to prevent was found by running the round-trip rehearsal for
real: flashing needs root on a keyboard, `Path.home()` under sudo is `/root`, so
the write path had its own cache. The installer was downloaded twice, and — the
part that mattered — the abort plan's "run `razerfw extract` first to catch a
broken download" verified a *different copy* from the one a flash would use.
"""

import pwd

import pytest

from razerfw.fetch import cache


def as_sudo(monkeypatch, tmp_path, name="alice", uid=1000, gid=1000):
    """Pretend to be root under `sudo -u <name>`, with `name`'s home at tmp_path."""
    monkeypatch.setenv("SUDO_USER", name)
    monkeypatch.setattr(cache.os, "geteuid", lambda: 0)
    entry = pwd.struct_passwd((name, "x", uid, gid, "", str(tmp_path), "/bin/sh"))
    monkeypatch.setattr(cache.pwd, "getpwnam",
                        lambda n: entry if n == name else (_ for _ in ()).throw(KeyError(n)))
    return entry


def test_without_sudo_the_cache_is_the_current_users(monkeypatch):
    monkeypatch.delenv("SUDO_USER", raising=False)
    assert cache.cache_root().parts[-2:] == (".cache", "razerfw")
    assert cache.invoking_user() is None


def test_under_sudo_the_cache_is_the_invoking_users_not_roots(monkeypatch, tmp_path):
    """The whole point. A rehearsal run as the user and a flash run as root must
    verify and write the same copy of the image."""
    as_sudo(monkeypatch, tmp_path)
    assert cache.cache_root() == tmp_path / ".cache" / "razerfw"


def test_sudo_from_root_is_not_treated_as_a_different_user(monkeypatch, tmp_path):
    """`sudo` from a root login sets SUDO_USER=root. There is nobody to hand
    anything back to."""
    as_sudo(monkeypatch, tmp_path, name="root", uid=0, gid=0)
    assert cache.invoking_user() is None


def test_an_unprivileged_process_is_never_under_sudo(monkeypatch, tmp_path):
    """SUDO_USER survives in the environment of anything the shell later spawns.
    Without euid 0 there is no privilege to have dropped from."""
    monkeypatch.setenv("SUDO_USER", "alice")
    monkeypatch.setattr(cache.os, "geteuid", lambda: 1000)
    assert cache.invoking_user() is None


def test_it_refuses_a_cache_directory_owned_by_someone_else(monkeypatch, tmp_path):
    """razerfw runs as root here. Writing firmware into a directory that is not
    the invoking user's is how a resolved path turns into someone else's."""
    as_sudo(monkeypatch, tmp_path, uid=1000)
    target = tmp_path / "cache"
    target.mkdir()
    monkeypatch.setattr(cache.Path, "stat", lambda self, **_: FakeStat(4242))
    with pytest.raises(cache.CacheError, match="does not belong"):
        cache.check_owner(target)


def test_a_cache_owned_by_the_invoking_user_is_accepted(monkeypatch, tmp_path):
    as_sudo(monkeypatch, tmp_path, uid=1000)
    target = tmp_path / "cache"
    target.mkdir()
    monkeypatch.setattr(cache.Path, "stat", lambda self, **_: FakeStat(1000))
    cache.check_owner(target)  # must not raise


def test_a_root_owned_cache_is_accepted(monkeypatch, tmp_path):
    """Left by an earlier run before this was fixed. Refusing would strand the
    operator behind a manual chown at the worst moment."""
    as_sudo(monkeypatch, tmp_path, uid=1000)
    target = tmp_path / "cache"
    target.mkdir()
    monkeypatch.setattr(cache.Path, "stat", lambda self, **_: FakeStat(0))
    cache.check_owner(target)


def test_check_owner_does_nothing_without_sudo(monkeypatch, tmp_path):
    monkeypatch.delenv("SUDO_USER", raising=False)
    cache.check_owner(tmp_path)  # must not raise, must not stat


def test_restore_owner_hands_back_every_file_it_created(monkeypatch, tmp_path):
    """Without this, a root-level flash leaves root-owned files in the user's
    cache and the next unprivileged `extract` cannot overwrite them."""
    as_sudo(monkeypatch, tmp_path, uid=1000, gid=1000)
    root = tmp_path / "extracted"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "image.bin").write_bytes(b"x")

    chowned = []
    monkeypatch.setattr(cache.os, "chown",
                        lambda p, u, g, **_: chowned.append((p.name, u, g)))
    cache.restore_owner(root)
    assert ("image.bin", 1000, 1000) in chowned
    assert ("sub", 1000, 1000) in chowned
    assert ("extracted", 1000, 1000) in chowned


def test_restore_owner_does_nothing_without_sudo(monkeypatch, tmp_path):
    monkeypatch.delenv("SUDO_USER", raising=False)
    monkeypatch.setattr(cache.os, "chown",
                        lambda *a, **k: pytest.fail("must not chown"))
    cache.restore_owner(tmp_path)


def test_a_failed_chown_is_not_fatal(monkeypatch, tmp_path):
    """The cache is a convenience. Refusing to proceed because a chown did not
    take would be worse than a wrongly-owned file."""
    as_sudo(monkeypatch, tmp_path)
    target = tmp_path / "f.bin"
    target.write_bytes(b"x")

    def boom(*_args, **_kwargs):
        raise OSError("read-only filesystem")

    monkeypatch.setattr(cache.os, "chown", boom)
    cache.restore_owner(target)  # must not raise


class FakeStat:
    def __init__(self, uid):
        self.st_uid = uid
