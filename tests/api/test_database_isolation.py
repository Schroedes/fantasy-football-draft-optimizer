"""Guards the autouse fixture in conftest.py that keeps tests off `data/ffdo.db`."""

from __future__ import annotations

from ffdo.api import app as app_mod


def test_every_database_object_points_at_the_temporary_folder(tmp_path):
    # Found by attribute rather than listed by name, so a ledger added to
    # app.py later fails here until conftest.py isolates it too.
    paths = {name: obj._path for name, obj in vars(app_mod).items()
             if hasattr(obj, "_path")}
    assert "_STORE" in paths and len(paths) >= 5
    leaks = {name: path for name, path in paths.items()
             if not path.is_relative_to(tmp_path)}
    assert leaks == {}
