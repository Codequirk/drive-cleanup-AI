import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), '..', 'data', 'drive_index.db')

# Separator for GROUP_CONCAT of file names: names can contain commas, but
# never the ASCII "unit separator" control character.
NAME_SEP = '\x1f'

# Two files are "the same file" if Drive's md5Checksum matches. Google-native
# files (Docs, Sheets, Forms...) have no checksum, so for those we fall back
# to matching on name + size. Used by both duplicate detection and the
# keep-one-copy safety check, so the two always agree.
DUP_KEY_SQL = "COALESCE('md5:' || md5_checksum, 'name:' || name || ':' || size)"


def get_connection():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    return sqlite3.connect(DB_PATH)


def init_db():
    """Creates the files table if it doesn't already exist. Safe to call every run."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('''
        CREATE TABLE IF NOT EXISTS files (
            id TEXT PRIMARY KEY,
            name TEXT,
            size INTEGER,
            mime_type TEXT,
            modified_time TEXT,
            owned_by_me INTEGER,
            shared INTEGER,
            md5_checksum TEXT
        )
    ''')
    # Databases created before md5_checksum existed: add the column in place.
    columns = {row[1] for row in cur.execute('PRAGMA table_info(files)')}
    if 'md5_checksum' not in columns:
        cur.execute('ALTER TABLE files ADD COLUMN md5_checksum TEXT')
    conn.commit()
    conn.close()


def upsert_files(files):
    """
    Insert files, or update them if they already exist (matched by Drive's file id).
    This is what makes it safe to re-run the indexer without creating duplicate rows.
    Takes a whole page of files and writes them with one connection and one
    commit, instead of reconnecting for every file.
    """
    rows = [(
        f['id'], f['name'], int(f.get('size', 0) or 0),
        f['mimeType'], f['modifiedTime'],
        int(f.get('ownedByMe', False)), int(f.get('shared', False)),
        f.get('md5Checksum'),
    ) for f in files]

    conn = get_connection()
    conn.executemany('''
        INSERT INTO files (id, name, size, mime_type, modified_time, owned_by_me, shared, md5_checksum)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name=excluded.name, size=excluded.size, mime_type=excluded.mime_type,
            modified_time=excluded.modified_time, owned_by_me=excluded.owned_by_me,
            shared=excluded.shared, md5_checksum=excluded.md5_checksum
    ''', rows)
    conn.commit()
    conn.close()


def get_duplicate_groups():
    """
    Uses SQL itself to find duplicates: GROUP BY groups rows sharing the same
    content (md5 checksum, or name + size for Google-native files), and
    HAVING COUNT(*) > 1 keeps only groups with more than one file. This pushes
    the work to the database engine instead of Python, and only pulls back the
    duplicate groups, not every row in the table.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(f'''
        SELECT MIN(name), size,
               GROUP_CONCAT(id), GROUP_CONCAT(modified_time),
               GROUP_CONCAT(name, '{NAME_SEP}'), GROUP_CONCAT(owned_by_me), COUNT(*)
        FROM files
        WHERE size > 0
        GROUP BY {DUP_KEY_SQL}
        HAVING COUNT(*) > 1
    ''')
    rows = cur.fetchall()
    conn.close()

    groups = []
    for name, size, ids, modified_times, names, owned, copies in rows:
        groups.append({
            'name': name,
            'size': size,
            'ids': ids.split(','),
            'modified_times': modified_times.split(','),
            # With checksum matching, copies can have different names
            'names': names.split(NAME_SEP),
            # Per copy, same order as ids: only files you own can be trashed
            'owned_by_me': [o == '1' for o in owned.split(',')],
            'copies': copies
        })
    return groups


def get_files_by_ids(file_ids):
    """Returns {id: file_dict} for the given ids that exist in the index."""
    if not file_ids:
        return {}
    conn = get_connection()
    cur = conn.cursor()
    placeholders = ','.join('?' * len(file_ids))
    cur.execute(
        f'SELECT id, name, size, owned_by_me FROM files WHERE id IN ({placeholders})',
        list(file_ids)
    )
    rows = cur.fetchall()
    conn.close()
    return {r[0]: {'id': r[0], 'name': r[1], 'size': r[2], 'owned_by_me': bool(r[3])} for r in rows}


def get_copy_ids(file_id):
    """All ids in the index with the same content as this file (itself included)."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(f'''
        SELECT id FROM files
        WHERE {DUP_KEY_SQL} = (SELECT {DUP_KEY_SQL} FROM files WHERE id = ?)
    ''', (file_id,))
    ids = [r[0] for r in cur.fetchall()]
    conn.close()
    return ids


def delete_files(file_ids):
    """
    Removes rows from the LOCAL index only. This never touches Google Drive:
    it's used after a file was moved to Drive's Trash, so the agent stops
    seeing it. If the file is later restored from Trash, the next re-index
    adds it back.
    """
    if not file_ids:
        return
    conn = get_connection()
    cur = conn.cursor()
    cur.executemany('DELETE FROM files WHERE id = ?', [(fid,) for fid in file_ids])
    conn.commit()
    conn.close()


def get_all_ids():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT id FROM files')
    ids = {r[0] for r in cur.fetchall()}
    conn.close()
    return ids


FILE_COLUMNS = 'id, name, size, mime_type, modified_time, owned_by_me, shared'


def _row_to_file(r):
    return {'id': r[0], 'name': r[1], 'size': r[2] or 0, 'mime_type': r[3],
            'modified_time': r[4], 'owned_by_me': bool(r[5]), 'shared': bool(r[6])}


def get_all_files():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(f'SELECT {FILE_COLUMNS} FROM files')
    rows = cur.fetchall()
    conn.close()
    return [_row_to_file(r) for r in rows]


def get_largest_files(limit=10):
    """Sorting and limiting happen in SQL, so only `limit` rows are loaded."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute(f'SELECT {FILE_COLUMNS} FROM files ORDER BY size DESC LIMIT ?', (limit,))
    rows = cur.fetchall()
    conn.close()
    return [_row_to_file(r) for r in rows]
