"""razerfw -- Linux firmware updater for Razer peripherals."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version

try:
    #: Read from the installed distribution rather than restated here, so it
    #: cannot drift from `pyproject.toml`. The publish workflow already checks
    #: the git tag against `pyproject.toml`; a hand-maintained literal here was
    #: the one copy nothing checked, and the smoke test that pinned it to
    #: "0.1.0" would have stayed green through a 0.2.0 release.
    #:
    #: The lookup is not free, and this module is imported on every CLI run --
    #: but `cli/main.py` already imports `importlib.metadata` at module scope
    #: for `--version`, so the expensive part (the import itself) is paid
    #: either way and the lookup adds well under a millisecond.
    __version__ = _package_version("razerfw")
except PackageNotFoundError:
    # A checkout run without `pip install -e .` has no distribution metadata.
    # Say so rather than invent a number, exactly as `cli/main.py`'s
    # `_version_string()` does -- it keeps its own friendlier wording for the
    # `--version` output, which is prose; this one has to stay a version string.
    __version__ = "0+unknown"
