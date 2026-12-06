import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(__file__), '..', 'data', 'drive_index.db')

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
            shared INTEGER
        )
    ''')
    conn.commit()
    conn.close()

def upsert_file(file_data):
    """
    Insert a file, or update it if it already exists (matched by Drive's file id).
    This is what makes it safe to re-run the indexer without creating duplicate rows.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('''
        INSERT INTO files (id, name, size, mime_type, modified_time, owned_by_me, shared)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name=excluded.name, size=excluded.size, mime_type=excluded.mime_type,
            modified_time=excluded.modified_time, owned_by_me=excluded.owned_by_me,
            shared=excluded.shared
    ''', (
        file_data['id'], file_data['name'], int(file_data.get('size', 0) or 0),
        file_data['mimeType'], file_data['modifiedTime'],
        int(file_data.get('ownedByMe', False)), int(file_data.get('shared', False))
    ))
    conn.commit()
    conn.close()

def get_duplicate_groups():
    """
    Uses SQL itself to find duplicates — GROUP BY groups rows sharing the
    same (name, size), HAVING COUNT(*) > 1 keeps only groups with more than
    one file. This pushes the work to the database engine instead of Python,
    and only pulls back the duplicate groups, not every row in the table.
    """
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('''
        SELECT name, size, GROUP_CONCAT(id) as ids, GROUP_CONCAT(modified_time) as modified_times, COUNT(*) as copies
        FROM files
        WHERE size > 0
        GROUP BY name, size
        HAVING COUNT(*) > 1
    ''')
    rows = cur.fetchall()
    conn.close()

    groups = []
    for name, size, ids, modified_times, copies in rows:
        groups.append({
            'name': name,
            'size': size,
            'ids': ids.split(','),
            'modified_times': modified_times.split(','),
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


def get_copy_ids(name, size):
    """All ids in the index sharing this (name, size), i.e. every copy of a file."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT id FROM files WHERE name = ? AND size = ?', (name, size))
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


def get_all_files():
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT id, name, size, mime_type, modified_time, owned_by_me, shared FROM files')
    rows = cur.fetchall()
    conn.close()
    return [
        {'id': r[0], 'name': r[1], 'size': r[2], 'mime_type': r[3],
         'modified_time': r[4], 'owned_by_me': bool(r[5]), 'shared': bool(r[6])}
        for r in rows
    ]