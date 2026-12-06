import sqlite3

from conftest import make_file


def test_upsert_is_idempotent(db):
    db.upsert_files([make_file("a", name="old.txt")])
    db.upsert_files([make_file("a", name="new.txt")])
    files = db.get_all_files()
    assert len(files) == 1
    assert files[0]["name"] == "new.txt"


def test_duplicates_matched_by_checksum_even_with_different_names(db):
    db.upsert_files([
        make_file("a", name="photo.jpg", md5="abc"),
        make_file("b", name="photo (1).jpg", md5="abc"),
        make_file("c", name="other.jpg", md5="xyz"),
    ])
    groups = db.get_duplicate_groups()
    assert len(groups) == 1
    assert sorted(groups[0]["ids"]) == ["a", "b"]
    assert sorted(groups[0]["names"]) == ["photo (1).jpg", "photo.jpg"]


def test_same_name_and_size_but_different_checksum_is_not_a_duplicate(db):
    db.upsert_files([
        make_file("a", name="notes.txt", md5="abc"),
        make_file("b", name="notes.txt", md5="def"),
    ])
    assert db.get_duplicate_groups() == []


def test_files_without_checksum_fall_back_to_name_and_size(db):
    # Google-native files (Docs, Forms...) have no md5Checksum
    db.upsert_files([
        make_file("a", name="Untitled form"),
        make_file("b", name="Untitled form"),
        make_file("c", name="Untitled form", size=999),
    ])
    groups = db.get_duplicate_groups()
    assert len(groups) == 1
    assert sorted(groups[0]["ids"]) == ["a", "b"]


def test_names_containing_commas_are_kept_intact(db):
    db.upsert_files([
        make_file("a", name="Report, final.pdf", md5="abc"),
        make_file("b", name="Report, final v2.pdf", md5="abc"),
    ])
    names = db.get_duplicate_groups()[0]["names"]
    assert sorted(names) == ["Report, final v2.pdf", "Report, final.pdf"]


def test_zero_size_files_are_never_duplicates(db):
    db.upsert_files([make_file("a", name="x", size=0), make_file("b", name="x", size=0)])
    assert db.get_duplicate_groups() == []


def test_get_copy_ids(db):
    db.upsert_files([
        make_file("a", md5="abc"), make_file("b", md5="abc"), make_file("c", md5="xyz"),
    ])
    assert sorted(db.get_copy_ids("a")) == ["a", "b"]
    assert db.get_copy_ids("c") == ["c"]


def test_largest_files_sorted_and_limited(db):
    db.upsert_files([make_file(str(i), size=s) for i, s in enumerate([5, 50, 500, 1])])
    largest = db.get_largest_files(limit=2)
    assert [f["size"] for f in largest] == [500, 50]


def test_delete_files_only_removes_given_ids(db):
    db.upsert_files([make_file("a"), make_file("b")])
    db.delete_files(["a"])
    assert db.get_all_ids() == {"b"}


def test_init_db_adds_checksum_column_to_old_database(tmp_path, monkeypatch):
    from src import database
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE files (id TEXT PRIMARY KEY, name TEXT, size INTEGER, "
                 "mime_type TEXT, modified_time TEXT, owned_by_me INTEGER, shared INTEGER)")
    conn.execute("INSERT INTO files VALUES ('a', 'x', 1, 't', 'm', 1, 0)")
    conn.commit()
    conn.close()

    monkeypatch.setattr(database, "DB_PATH", str(path))
    database.init_db()
    database.upsert_files([make_file("b", md5="abc")])  # would fail without the column
    assert database.get_all_ids() == {"a", "b"}


def test_duplicate_groups_report_ownership_per_copy(db):
    db.upsert_files([
        make_file("a", md5="abc", owned=False),
        make_file("b", md5="abc", owned=True),
    ])
    group = db.get_duplicate_groups()[0]
    owned = dict(zip(group["ids"], group["owned_by_me"]))
    assert owned == {"a": False, "b": True}
