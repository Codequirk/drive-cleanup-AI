from .auth import get_drive_service
from .database import init_db, upsert_file

def fetch_and_store_all_files():
    service = get_drive_service()
    init_db()

    page_token = None
    total = 0

    while True:
        results = service.files().list(
            pageSize=1000,  # Google's max per request
            fields="nextPageToken, files(id, name, size, mimeType, modifiedTime)",
            pageToken=page_token
        ).execute()

        files = results.get('files', [])
        for f in files:
            upsert_file(f)
            total += 1

        page_token = results.get('nextPageToken')
        print(f"Indexed {total} files so far...")

        if not page_token:
            break  # no more pages, we're done

    print(f"Done. {total} files indexed into the database.")

if __name__ == '__main__':
    fetch_and_store_all_files()