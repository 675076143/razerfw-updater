from importlib.metadata import version as package_version

import razerfw


def test_package_imports():
    assert razerfw.__version__


def test_version_matches_the_installed_distribution():
    """Pinned to the metadata, not to a literal.

    This used to assert `== "0.1.0"`, which is satisfied by a stale
    `__version__` for as long as nobody edits the test -- so at 0.2.0,
    `pyproject.toml`, the git tag and `razerfw --version` would all say 0.2.0
    while `razerfw.__version__` said 0.1.0, with this test green. That is the
    exact drift the publish workflow's tag check exists to kill.
    """
    installed = package_version("razerfw")
    assert razerfw.__version__ == installed
    # `package_version` raises if the tree is not installed, so reaching here
    # means the real lookup ran; this only rules out the fallback having been
    # what matched.
    assert "unknown" not in razerfw.__version__
