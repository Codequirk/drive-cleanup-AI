from conftest import make_file
from src import drive_fetch


class FakeDrive:
    """Stands in for the Drive API: returns the given pages of files in order."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def files(self):
        return self

    def list(self, **kwargs):
        self.calls.append(kwargs)
        index = int(kwargs.get("pageToken") or 0)
        page = {"files": self.pages[index]}
        if index + 1 < len(self.pages):
            page["nextPageToken"] = str(index + 1)
        self._result = page
        return self

    def execute(self):
        return self._result


def test_indexes_all_pages_and_skips_trash(db, monkeypatch):
    fake = FakeDrive([[make_file("a"), make_file("b")], [make_file("c")]])
    monkeypatch.setattr(drive_fetch, "get_drive_service", lambda: fake)

    drive_fetch.fetch_and_store_all_files()

    assert db.get_all_ids() == {"a", "b", "c"}
    assert all(call["q"] == "trashed=false" for call in fake.calls)
    assert "md5Checksum" in fake.calls[0]["fields"]


def test_reindex_removes_files_no_longer_in_drive(db, monkeypatch):
    db.upsert_files([make_file("a"), make_file("gone")])
    monkeypatch.setattr(drive_fetch, "get_drive_service", lambda: FakeDrive([[make_file("a")]]))

    drive_fetch.fetch_and_store_all_files()

    assert db.get_all_ids() == {"a"}
