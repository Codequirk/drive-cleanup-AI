import os
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

# Scopes define WHAT this app is allowed to do. This scope = read-only file metadata.
# (We deliberately don't request delete/write access yet — that comes later, gated.)
SCOPES = ['https://www.googleapis.com/auth/drive.metadata.readonly']

def get_drive_service():
    creds = None

    # token.json holds your login from last time, so you don't have to
    # re-approve in the browser every single run
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)

    # If there's no saved token, or it's expired and can't refresh, log in fresh
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)  # opens your browser for approval

        # Save the token so next run skips the browser step
        with open('token.json', 'w') as token_file:
            token_file.write(creds.to_json())

    # This 'service' object is what every future Drive API call goes through
    service = build('drive', 'v3', credentials=creds)
    return service