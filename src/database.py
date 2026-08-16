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
            modified_time TEXT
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
        INSERT INTO files (id, name, size, mime_type, modified_time)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name=excluded.name,
            size=excluded.size,
            mime_type=excluded.mime_type,
            modified_time=excluded.modified_time
    ''', (
        file_data['id'],
        file_data['name'],
        int(file_data.get('size', 0) or 0),
        file_data['mimeType'],
        file_data['modifiedTime']
    ))
    conn.commit()
    conn.close()

def get_all_files():
    """Returns every stored file as a list of dicts — used later by duplicate detection."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute('SELECT id, name, size, mime_type, modified_time FROM files')
    rows = cur.fetchall()
    conn.close()
    return [
        {'id': r[0], 'name': r[1], 'size': r[2], 'mime_type': r[3], 'modified_time': r[4]}
        for r in rows
    ]