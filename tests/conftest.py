import pytest

from src import database


@pytest.fixture
def db(tmp_path, monkeypatch):
    """Points the app at a fresh, empty database for each test."""
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test.db"))
    database.init_db()
    return database


def make_file(id, name="file.txt", size=100, md5=None, owned=True, modified="2026-01-01T00:00:00Z"):
    """A file dict shaped like the Drive API returns it."""
    f = {"id": id, "name": name, "size": str(size), "mimeType": "text/plain",
         "modifiedTime": modified, "ownedByMe": owned, "shared": False}
    if md5:
        f["md5Checksum"] = md5
    return f
