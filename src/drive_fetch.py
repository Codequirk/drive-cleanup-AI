from .auth import get_drive_service
from .database import init_db, upsert_files, get_all_ids, delete_files

from googleapiclient.errors import HttpError

def fetch_and_store_all_files():
    service = get_drive_service()
    init_db()

    page_token = None
    total = 0
    seen_ids = set()

    while True:
        results = service.files().list(
            q="trashed=false",  # without this, Drive also returns files already in Trash
            pageSize=1000,
            fields="nextPageToken, files(id, name, size, mimeType, modifiedTime, ownedByMe, shared, md5Checksum)",
            pageToken=page_token
        ).execute()

        files = results.get('files', [])
        upsert_files(files)  # whole page in one transaction
        seen_ids.update(f['id'] for f in files)
        total += len(files)

        page_token = results.get('nextPageToken')
        print(f"Indexed {total} files so far...")

        if not page_token:
            break

    # Only reached after a COMPLETE listing (an API error above stops before
    # this), so anything in the index that Drive didn't return has been
    # trashed or deleted since the last run. Drop it from the local index.
    stale_ids = get_all_ids() - seen_ids
    delete_files(stale_ids)

    print(f"Done. {total} files indexed, {len(stale_ids)} stale entries removed.")



def trash_file(file_id: str) -> dict:
    """Moves a file to Trash. Returns success/failure instead of crashing,
    so one problematic file doesn't stop the rest of a batch."""
    service = get_drive_service()
    try:
        service.files().update(fileId=file_id, body={'trashed': True}).execute()
        return {"file_id": file_id, "success": True}
    except HttpError as e:
        return {"file_id": file_id, "success": False, "error": str(e.reason)}

if __name__ == '__main__':
    fetch_and_store_all_files()