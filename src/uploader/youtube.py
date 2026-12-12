from datetime import datetime, timezone
from pathlib import Path
from typing import List, Literal

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from src.config import MAX_YOUTUBE_UPLOADS_PER_DAY, ROOT_DIR
from src.db import get_connection, log_quota
from src.schemas import Storyboard

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
CLIENT_SECRETS_FILE = ROOT_DIR / "credentials" / "client_secrets.json"
TOKEN_FILE = ROOT_DIR / "credentials" / "token.json"

CORE_HASHTAGS = ["#Shorts", "#Viral", "#Trending", "#HowItWorks", "#Facts"]


def _get_today_uploads() -> int:
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with get_connection() as conn:
        row = conn.execute(
            "SELECT youtube_uploads_used FROM quota_usage WHERE date_utc = ?",
            (today_utc,),
        ).fetchone()
    return int(row["youtube_uploads_used"]) if row else 0


def _build_hashtags(tags: List[str], max_total: int = 7) -> str:
    hashtags = list(CORE_HASHTAGS)
    for tag in tags:
        clean = "".join(ch for ch in tag.title() if ch.isalnum())
        if not clean:
            continue
        ht = f"#{clean}"
        if ht.lower() not in {h.lower() for h in hashtags}:
            hashtags.append(ht)
        if len(hashtags) >= max_total:
            break
    return " ".join(hashtags)


def _get_youtube_service():
    creds = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not CLIENT_SECRETS_FILE.exists():
                raise FileNotFoundError(
                    f"Missing {CLIENT_SECRETS_FILE}. Download OAuth Desktop credentials from Google Cloud Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRETS_FILE), SCOPES)
            creds = flow.run_local_server(port=0)

        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")

    return build("youtube", "v3", credentials=creds)


def upload_short(
    video_path: Path,
    storyboard: Storyboard,
    privacy_status: Literal["private", "unlisted", "public"] = "private",
) -> str:
    """Uploads a 9:16 Short via resumable upload and returns the YouTube video ID."""
    used_today = _get_today_uploads()
    if used_today >= MAX_YOUTUBE_UPLOADS_PER_DAY:
        raise RuntimeError(f"Daily YouTube upload safety cap reached ({used_today}).")

    youtube = _get_youtube_service()

    hashtag_line = _build_hashtags(storyboard.metadata.tags, max_total=7)
    description = f"{storyboard.metadata.description.strip()}\n\n{hashtag_line}"

    title = storyboard.metadata.title.strip()
    if "#shorts" not in title.lower() and len(title) <= 87:
        title = f"{title} #Shorts"

    body = {
        "snippet": {
            "title": title[:95],
            "description": description,
            "tags": storyboard.metadata.tags[:15],
            "categoryId": "27",  # 27 = Education
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }

    media = MediaFileUpload(str(video_path), mimetype="video/mp4", resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"[YouTube] Upload {int(status.progress() * 100)}%")

    video_id = response["id"]
    log_quota(uploads=1)
    return video_id
