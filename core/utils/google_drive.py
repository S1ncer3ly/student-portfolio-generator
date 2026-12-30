import json
import os
import pickle
import requests
import streamlit as st
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# If modifying these scopes, delete the file token.pickle.
SCOPES = ['https://www.googleapis.com/auth/drive', 'https://www.googleapis.com/auth/presentations'] # Changed to 'drive' (full access) and 'presentations' to allow uploads and video insertion

CREDENTIALS_FILE = "credentials.json"
TOKEN_FILE = "token.pickle"
CLOUD_OAUTH_ERROR = (
    "Interactive Google OAuth login cannot run on Streamlit Community Cloud. "
    "Add a service-account key as st.secrets['google_auth'], or run the app locally "
    "with an OAuth client credentials.json."
)
SERVICE_ACCOUNT_QUOTA_MESSAGE = (
    "Google Drive rejected this write because the service account has no storage quota. "
    "A service account on a personal Gmail account cannot create folders or upload files, "
    "and personal Google accounts cannot create Shared Drives. "
    "Choose 'Local Computer' as the save destination. Reading photos from shared folders still works."
)


def _plain_config(value):
    """Convert Streamlit secrets / JSON objects into a plain dict."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = json.loads(text)
        except json.JSONDecodeError:
            return None
    if hasattr(value, "to_dict"):
        try:
            value = value.to_dict()
        except Exception:
            pass
    if isinstance(value, dict):
        return dict(value)
    try:
        return dict(value)
    except Exception:
        return None


def _secrets_google_auth():
    try:
        if "google_auth" in st.secrets:
            return _plain_config(st.secrets.get("google_auth"))
    except Exception:
        return None
    return None


def _credentials_file_config(path=CREDENTIALS_FILE):
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as handle:
        return _plain_config(json.load(handle))


def resolve_google_auth_config(client_config=None):
    """Pick Google credentials in the required order.

    1. Explicit client_config, when the caller already resolved one
    2. st.secrets['google_auth']
    3. local credentials.json
    """
    explicit = _plain_config(client_config)
    if explicit:
        return explicit
    secrets_config = _secrets_google_auth()
    if secrets_config:
        return secrets_config
    return _credentials_file_config()


def is_service_account_config(config):
    config = _plain_config(config)
    if not config:
        return False
    if str(config.get("type", "")).strip().lower() == "service_account":
        return True
    return bool(config.get("client_email") and config.get("private_key"))


def running_on_streamlit_cloud():
    if os.environ.get("USER") == "appuser":
        return True
    if os.path.exists("/mount/src"):
        return True
    try:
        url = getattr(st.context, "url", "") or ""
        if "streamlit.app" in url:
            return True
    except Exception:
        pass
    return False


def is_storage_quota_error(error):
    text = str(error).lower()
    return "storagequotaexceeded" in text or "storage quota" in text


def format_drive_write_error(error, fallback_prefix):
    if is_storage_quota_error(error):
        return SERVICE_ACCOUNT_QUOTA_MESSAGE
    return f"{fallback_prefix}: {error}"


def get_drive_service(client_config=None):
    """
    Authenticates and returns a Google Drive service object.

    Credential order: explicit config, then st.secrets['google_auth'], then
    local credentials.json. Service-account configs never read or write
    token.pickle. OAuth client configs may reuse token.pickle and, on a local
    machine only, run InstalledAppFlow.
    """
    config = resolve_google_auth_config(client_config)
    if not config:
        raise FileNotFoundError(
            "Google credentials not found. Please upload credentials.json or set st.secrets['google_auth']."
        )

    if is_service_account_config(config):
        try:
            creds = service_account.Credentials.from_service_account_info(
                config, scopes=SCOPES
            )
        except Exception as e:
            raise ValueError(f"Failed to authenticate with Service Account: {e}")
        return build("drive", "v3", credentials=creds)

    creds = None
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "rb") as token:
            creds = pickle.load(token)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if running_on_streamlit_cloud():
                raise RuntimeError(CLOUD_OAUTH_ERROR)
            flow = InstalledAppFlow.from_client_config(config, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, "wb") as token:
            pickle.dump(creds, token)

    return build("drive", "v3", credentials=creds)

def list_public_folder_files(folder_id, api_key):
    url = f"https://www.googleapis.com/drive/v3/files?q='{folder_id}' in parents&key={api_key}&fields=files(id,name)&supportsAllDrives=true&includeItemsFromAllDrives=true"
    try:
        response = requests.get(url)
        response.raise_for_status()
        data = response.json()
        return {file['name']: file['id'] for file in data.get('files', [])}
    except Exception as e:
        st.error(f"Error listing Google Drive folder: {e}")
        return {}

def get_all_photos_from_weeks(root_folder_id, api_key):
    all_files_map = {}
    url = f"https://www.googleapis.com/drive/v3/files?q='{root_folder_id}' in parents and mimeType='application/vnd.google-apps.folder'&key={api_key}&fields=files(id,name)&supportsAllDrives=true&includeItemsFromAllDrives=true"
    try:
        response = requests.get(url)
        response.raise_for_status()
        folders = response.json().get('files', [])
        for folder in folders:
            if folder['name'].lower().startswith("week "):
                folder_id = folder['id']
                files_in_folder = list_public_folder_files(folder_id, api_key)
                all_files_map.update(files_in_folder)
    except Exception as e:
        st.error(f"Error scanning Google Drive sub-folders: {e}")
    return all_files_map

def download_public_file(file_id, api_key, destination_path):
    url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media&key={api_key}"
    try:
        response = requests.get(url, stream=True)
        response.raise_for_status()
        with open(destination_path, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
        return True, None
    except Exception as e:
        return False, str(e)

def list_drive_folder_files(service, folder_id):
    query = f"'{folder_id}' in parents"
    try:
        results = service.files().list(
            q=query,
            fields="nextPageToken, files(id, name)",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True
        ).execute()
        items = results.get('files', [])
        return {file['name']: file['id'] for file in items}
    except Exception as e:
        st.error(f"Error listing Drive folder: {e}")
        return {}

def get_all_photos_from_weeks_oauth(service, root_folder_id):
    all_files_map = {}
    query = f"'{root_folder_id}' in parents and mimeType='application/vnd.google-apps.folder'"
    try:
        results = service.files().list(
            q=query,
            fields="nextPageToken, files(id, name)",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True
        ).execute()
        folders = results.get('files', [])
        for folder in folders:
            if folder['name'].lower().startswith("week "):
                folder_id = folder['id']
                files_in_folder = list_drive_folder_files(service, folder_id)
                all_files_map.update(files_in_folder)
    except Exception as e:
        st.error(f"Error scanning Drive sub-folders: {e}")
    return all_files_map

def download_drive_file(service, file_id, destination_path):
    import io
    from googleapiclient.http import MediaIoBaseDownload
    try:
        request = service.files().get_media(fileId=file_id, supportsAllDrives=True)
        fh = io.FileIO(destination_path, 'wb')
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            status, done = downloader.next_chunk()
        return True, None
    except Exception as e:
        return False, str(e)

def create_drive_folder(service, folder_name, parent_id=None):
    """
    Creates a folder in Google Drive and returns its ID.
    """
    file_metadata = {
        'name': folder_name,
        'mimeType': 'application/vnd.google-apps.folder'
    }
    if parent_id:
        file_metadata['parents'] = [parent_id]

    try:
        folder = service.files().create(body=file_metadata, fields='id', supportsAllDrives=True).execute()
        return folder.get('id')
    except Exception as e:
        st.error(format_drive_write_error(e, f"Error creating folder {folder_name}"))
        return None

def upload_drive_file(service, local_path, folder_id, file_name):
    """
    Uploads a file to a specific Google Drive folder.
    """
    file_metadata = {
        'name': file_name,
        'parents': [folder_id]
    }
    try:
        media = MediaFileUpload(local_path, resumable=True)
        file = service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id',
            supportsAllDrives=True
        ).execute()
        return True, file.get('id')
    except Exception as e:
        return False, format_drive_write_error(e, "Upload failed")

def upload_as_google_slides(service, local_path, folder_id, file_name):
    """
    Uploads a .pptx file and converts it to a Google Slides presentation.
    """
    file_metadata = {
        'name': file_name.replace('.pptx', ''),
        'mimeType': 'application/vnd.google-apps.presentation',
        'parents': [folder_id]
    }
    try:
        media = MediaFileUpload(local_path, resumable=True)
        file = service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id',
            supportsAllDrives=True
        ).execute()
        return True, file.get('id')
    except Exception as e:
        return False, format_drive_write_error(e, "Upload failed")

def delete_drive_file(service, file_id):
    """
    Deletes a file from Google Drive.
    Returns (True, None) on success or if file is already gone (404).
    """
    try:
        service.files().delete(fileId=file_id, supportsAllDrives=True).execute()
        return True, None
    except Exception as e:
        if "404" in str(e) or "notFound" in str(e):
            return True, None
        return False, str(e)

def delete_file_by_name(service, folder_id, file_name):
    """
    Finds a file by name in a specific folder and deletes it.
    Returns (True, None) on success or if files are already gone.
    """
    try:
        # Remove extension for search if it's a converted Google Slide
        search_name = file_name.replace('.pptx', '')

        # Search for files that match the base name (covers both .pptx and converted Slides)
        query = f"'{folder_id}' in parents and name contains '{search_name}' and trashed = false"
        results = service.files().list(
            q=query,
            fields="files(id, name)",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True
        ).execute()
        files = results.get('files', [])

        if not files:
            return True, None

        for file in files:
            # Delete if it's exactly the .pptx or exactly the converted Slides name
            if file['name'] == file_name or file['name'] == search_name:
                try:
                    service.files().delete(fileId=file['id'], supportsAllDrives=True).execute()
                except Exception as e:
                    if "404" not in str(e) and "notFound" not in str(e):
                        continue

        return True, None
    except Exception as e:
        if "404" in str(e) or "notFound" in str(e):
            return True, None
        return False, str(e)

def get_slides_service(drive_service):
    """Return a Google Slides service using the same credentials as the Drive service."""
    return build('slides', 'v1', credentials=drive_service._http.credentials)


def insert_video_at_fixed_coords(slides_service, presentation_id, slide_index, video_file_id, coords):
    """
    Insert a Drive video onto a slide at the given EMU coordinates.
    coords = (left, top, width, height) in EMUs.
    Returns (True, None) on success or (False, error_message).
    """
    try:
        left, top, width, height = coords

        # Get the target slide's object ID
        presentation = slides_service.presentations().get(
            presentationId=presentation_id
        ).execute()
        slides = presentation.get('slides', [])
        if slide_index >= len(slides):
            return False, f"Slide index {slide_index} out of range"
        page_object_id = slides[slide_index]['objectId']

        # Create the video element
        request = {
            'createVideo': {
                'source': 'DRIVE',
                'id': video_file_id,
                'elementProperties': {
                    'pageObjectId': page_object_id,
                    'size': {
                        'width':  {'magnitude': width,  'unit': 'EMU'},
                        'height': {'magnitude': height, 'unit': 'EMU'}
                    },
                    'transform': {
                        'scaleX': 1,
                        'scaleY': 1,
                        'translateX': left,
                        'translateY': top,
                        'unit': 'EMU'
                    }
                }
            }
        }

        slides_service.presentations().batchUpdate(
            presentationId=presentation_id,
            body={'requests': [request]}
        ).execute()

        return True, None
    except Exception as e:
        return False, str(e)

def clear_drive_folder(service, folder_id):
    """
    Deletes all files inside a specific Google Drive folder.
    """
    try:
        # Use a broader query to ensure we catch everything including converted files
        query = f"'{folder_id}' in parents and trashed = false"
        results = service.files().list(
            q=query,
            fields="nextPageToken, files(id, name)",
            supportsAllDrives=True,
            includeItemsFromAllDrives=True
        ).execute()

        files = results.get('files', [])
        next_page_token = results.get('nextPageToken')

        # Process first page
        for file in files:
            try:
                # Instead of permanent delete, we move to trash.
                # For files in Shared Drives, we must use update with trashed: True.
                service.files().update(fileId=file['id'], body={'trashed': True}, supportsAllDrives=True).execute()
            except Exception:
                pass

        # Process subsequent pages if they exist
        while next_page_token:
            results = service.files().list(
                q=query,
                pageToken=next_page_token,
                fields="nextPageToken, files(id, name)",
                supportsAllDrives=True,
                includeItemsFromAllDrives=True
            ).execute()
            files = results.get('files', [])
            next_page_token = results.get('nextPageToken')
            for file in files:
                try:
                    service.files().update(fileId=file['id'], body={'trashed': True}, supportsAllDrives=True).execute()
                except Exception:
                    pass

        return True
    except Exception as e:
        st.error(f"Error clearing folder: {e}")
        return False
