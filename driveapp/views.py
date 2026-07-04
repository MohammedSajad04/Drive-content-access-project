import os
import jwt
import requests
from django.conf import settings
from django.shortcuts import redirect
from django.http import JsonResponse, HttpResponse, StreamingHttpResponse, Http404
from django.contrib.auth.models import User
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.authentication import JWTAuthentication
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
import google.oauth2.credentials
import google.auth.transport.requests

from .models import GoogleDriveAccount, Favorite, Album, AlbumFile

SCOPES = ['https://www.googleapis.com/auth/drive.readonly']
REDIRECT_URI = "http://127.0.0.1:8000/auth/callback"


def get_drive_service(account):
    """Helper to build authorized Drive service and return active token, refreshing it if needed."""
    from datetime import datetime, timezone

    expiry_naive = None
    if account.expiry:
        if account.expiry.tzinfo is not None:
            expiry_naive = account.expiry.astimezone(timezone.utc).replace(tzinfo=None)
        else:
            expiry_naive = account.expiry

    creds = google.oauth2.credentials.Credentials(
        token=account.access_token,
        refresh_token=account.refresh_token,
        token_uri=account.token_uri,
        client_id=account.client_id,
        client_secret=account.client_secret,
        scopes=account.scopes.split(','),
        expiry=expiry_naive
    )
    if creds.expired and creds.refresh_token:
        try:
            req = google.auth.transport.requests.Request()
            creds.refresh(req)
            account.access_token = creds.token
            if creds.expiry:
                account.expiry = creds.expiry.replace(tzinfo=timezone.utc)
            account.save()
        except Exception as e:
            print(f"Error refreshing token for {account.email}: {e}")
    
    return build('drive', 'v3', credentials=creds), creds.token


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_google_auth_url(request):
    """Generates a Google authorization URL containing signed user info and PKCE code verifier in the state."""
    flow = Flow.from_client_config(
        {
            "web": {
                "client_id": os.getenv("GOOGLE_CLIENT_ID"),
                "client_secret": os.getenv("GOOGLE_CLIENT_SECRET"),
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        },
        scopes=SCOPES,
    )
    flow.redirect_uri = REDIRECT_URI

    # Generate auth URL; this internally triggers google-auth-oauthlib to generate flow.code_verifier
    authorization_url, _ = flow.authorization_url(
        access_type='offline',
        include_granted_scopes='true',
        prompt='consent'
    )
    code_verifier = flow.code_verifier

    # Securely sign user ID and the code verifier into state to map credentials back
    state_payload = {
        "user_id": request.user.id,
        "code_verifier": code_verifier
    }
    state_token = jwt.encode(state_payload, settings.SECRET_KEY, algorithm="HS256")

    # Replace the default state query param in the URL with our signed JWT
    from urllib.parse import urlparse, parse_qs, urlencode, urlunparse
    url_parts = list(urlparse(authorization_url))
    query = dict(parse_qs(url_parts[4]))
    query['state'] = [state_token]
    url_parts[4] = urlencode(query, doseq=True)
    final_auth_url = urlunparse(url_parts)

    return Response({"auth_url": final_auth_url})


def auth_callback(request):
    """Callback redirected to by Google. Processes tokens and redirects back to Next.js dashboard."""
    state_token = request.GET.get('state')
    code = request.GET.get('code')
    error = request.GET.get('error')

    frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3000")

    if error:
        return redirect(f"{frontend_url}/dashboard?error={error}")

    try:
        payload = jwt.decode(state_token, settings.SECRET_KEY, algorithms=["HS256"])
        user_id = payload['user_id']
        code_verifier = payload['code_verifier']
        user = User.objects.get(id=user_id)
    except Exception as e:
        return redirect(f"{frontend_url}/dashboard?error=invalid_state")

    try:
        flow = Flow.from_client_config(
            {
                "web": {
                    "client_id": os.getenv("GOOGLE_CLIENT_ID"),
                    "client_secret": os.getenv("GOOGLE_CLIENT_SECRET"),
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            },
            scopes=SCOPES,
        )
        flow.redirect_uri = REDIRECT_URI
        # Pass the extracted code_verifier to fetch_token to satisfy PKCE requirements
        flow.fetch_token(code=code, code_verifier=code_verifier)
        creds = flow.credentials

        # Get Google User Info (specifically email)
        service = build('drive', 'v3', credentials=creds)
        about = service.about().get(fields="user").execute()
        google_user = about.get("user", {})
        email = google_user.get("emailAddress", "unknown@gmail.com")
        display_name = google_user.get("displayName", "")

        # Save/Update drive credentials
        account, created = GoogleDriveAccount.objects.get_or_create(user=user, email=email)
        account.display_name = display_name
        account.access_token = creds.token
        if creds.refresh_token:
            account.refresh_token = creds.refresh_token
        account.token_uri = creds.token_uri
        account.client_id = creds.client_id
        account.client_secret = creds.client_secret
        account.scopes = ','.join(creds.scopes)
        account.expiry = creds.expiry
        account.save()

        return redirect(f"{frontend_url}/dashboard?connected=true&email={email}")

    except Exception as e:
        return redirect(f"{frontend_url}/dashboard?error={str(e)}")


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def google_status(request):
    """Returns connected Google accounts."""
    accounts = GoogleDriveAccount.objects.filter(user=request.user)
    return Response({
        "connected": accounts.exists(),
        "accounts": [
            {
                "id": acc.id,
                "email": acc.email,
                "display_name": acc.display_name,
                "created_at": acc.created_at
            } for acc in accounts
        ]
    })


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def google_disconnect(request, account_id):
    """Removes a connected Google account and its associations."""
    try:
        account = GoogleDriveAccount.objects.get(id=account_id, user=request.user)
        account.delete()
        return Response({"message": "Account disconnected successfully"})
    except GoogleDriveAccount.DoesNotExist:
        return Response({"error": "Account not found"}, status=404)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def list_drive_files(request):
    """Unified file fetch across all or a specific account. Supports search, types, and folder navigation."""
    accounts = GoogleDriveAccount.objects.filter(user=request.user)
    if not accounts.exists():
        return Response({"files": [], "message": "No Google Drive accounts connected"}, status=200)

    # Filter by specific account if requested
    account_id = request.GET.get('account_id')
    if account_id:
        accounts = accounts.filter(id=account_id)

    filter_type = request.GET.get('type', 'all')  # 'all', 'photos', 'videos', 'folders'
    folder_id = request.GET.get('folder_id')       # for hierarchical navigation
    search_query = request.GET.get('search')       # keyword search
    mode = request.GET.get('mode', 'gallery')      # 'gallery' (flat media) or 'files' (hierarchical navigation)

    # Compile files list
    all_files = []
    favorite_ids = set(Favorite.objects.filter(user=request.user).values_list('file_id', flat=True))

    for account in accounts:
        try:
            service, _ = get_drive_service(account)

            # Build Google Q parameter
            conditions = ["trashed = false"]

            if mode == 'files':
                # Hierarchical navigation
                parent = folder_id if folder_id else 'root'
                conditions.append(f"'{parent}' in parents")
                if filter_type == 'photos':
                    conditions.append("mimeType contains 'image/'")
                elif filter_type == 'videos':
                    conditions.append("mimeType contains 'video/'")
                elif filter_type == 'folders':
                    conditions.append("mimeType = 'application/vnd.google-apps.folder'")
                else:
                    conditions.append("(mimeType = 'application/vnd.google-apps.folder' or mimeType contains 'image/' or mimeType contains 'video/')")
            else:
                # Gallery mode: Flat lists of images & videos
                if filter_type == 'photos':
                    conditions.append("mimeType contains 'image/'")
                elif filter_type == 'videos':
                    conditions.append("mimeType contains 'video/'")
                else:
                    conditions.append("(mimeType contains 'image/' or mimeType contains 'video/')")

            if search_query:
                # Sanitize search string (replace single quotes)
                clean_search = search_query.replace("'", "\\'")
                conditions.append(f"name contains '{clean_search}'")

            q = " and ".join(conditions)

            # Execute API call
            results = service.files().list(
                q=q,
                pageSize=100,
                fields="files(id, name, mimeType, thumbnailLink, size, createdTime)",
                orderBy="createdTime desc"
            ).execute()

            files = results.get('files', [])

            for f in files:
                all_files.append({
                    "id": f.get("id"),
                    "name": f.get("name"),
                    "mimeType": f.get("mimeType"),
                    "thumbnailLink": f.get("thumbnailLink"),
                    "size": int(f.get("size", 0)) if f.get("size") else 0,
                    "createdTime": f.get("createdTime"),
                    "account_id": account.id,
                    "account_email": account.email,
                    "is_favorite": f.get("id") in favorite_ids
                })
        except Exception as e:
            print(f"Error fetching files for {account.email}: {e}")
            continue

    # Sort merged files by creation time
    all_files.sort(key=lambda x: x.get("createdTime", ""), reverse=True)

    return Response({"files": all_files})


@api_view(['GET'])
@permission_classes([])  # Custom auth logic inside view to support media tags
def stream_media(request, file_id):
    """Proxies and streams files from Google Drive. Handles authentication and HTTP Range requests for video seeking."""
    user = None
    auth_header = request.headers.get('Authorization')
    token = request.GET.get('token')

    if auth_header:
        try:
            auth = JWTAuthentication()
            validated_token = auth.get_validated_token(auth_header.split(' ')[1])
            user = auth.get_user(validated_token)
        except Exception:
            pass
    elif token:
        try:
            auth = JWTAuthentication()
            validated_token = auth.get_validated_token(token)
            user = auth.get_user(validated_token)
        except Exception:
            pass

    if not user:
        return HttpResponse("Unauthorized", status=401)

    # Find the Google Account that can access this file
    # We query the DB to see if the user has connected drives.
    # To determine which drive has the file, we try connecting or look at request parameter
    account_id = request.GET.get('account_id')
    accounts = GoogleDriveAccount.objects.filter(user=user)
    if account_id:
        accounts = accounts.filter(id=account_id)

    if not accounts.exists():
        return HttpResponse("No connected Drive account found", status=404)

    target_account = None
    target_token = None
    target_mime = None
    target_name = None

    for account in accounts:
        try:
            _, token_val = get_drive_service(account)
            # Try to get metadata first to confirm file exists and get size/mime
            url = f"https://www.googleapis.com/drive/v3/files/{file_id}"
            headers = {"Authorization": f"Bearer {token_val}"}
            meta_resp = requests.get(url, headers=headers)
            if meta_resp.status_code == 200:
                meta = meta_resp.json()
                target_account = account
                target_token = token_val
                target_mime = meta.get("mimeType", "video/mp4")
                target_name = meta.get("name", "media")
                break
        except Exception:
            continue

    if not target_account:
        return HttpResponse("File not found on any connected Google Drive accounts", status=404)

    # Build streaming request
    download_url = f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media"
    drive_headers = {"Authorization": f"Bearer {target_token}"}

    # Forward the Range header if sent by browser/player
    range_header = request.headers.get('Range', None)
    if range_header:
        drive_headers['Range'] = range_header

    # Request content stream
    drive_resp = requests.get(download_url, headers=drive_headers, stream=True)

    # Build Response
    response_headers = {
        'Content-Type': target_mime,
        'Content-Disposition': f'inline; filename="{target_name}"'
    }

    # Pass range response details if Google returned a sub-range
    if 'Content-Range' in drive_resp.headers:
        response_headers['Content-Range'] = drive_resp.headers['Content-Range']
    if 'Content-Length' in drive_resp.headers:
        response_headers['Content-Length'] = drive_resp.headers['Content-Length']
    if 'Accept-Ranges' in drive_resp.headers:
        response_headers['Accept-Ranges'] = drive_resp.headers['Accept-Ranges']
    else:
        response_headers['Accept-Ranges'] = 'bytes'

    def chunk_generator():
        # Yield video content in chunks (e.g. 128KB chunks)
        for chunk in drive_resp.iter_content(chunk_size=131072):
            yield chunk

    response = StreamingHttpResponse(
        chunk_generator(),
        status=drive_resp.status_code,
        headers=response_headers
    )
    return response


# --- Favorites APIs ---

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def favorites_list(request):
    """GET list of favorite files; POST to add a file to favorites."""
    if request.method == 'GET':
        favs = Favorite.objects.filter(user=request.user)
        # To display details, we can resolve files from Google Drive
        # For speed, we return the DB references first.
        # But we can also query metadata from Drive to display in Favorites section!
        # Let's fetch metadata for favorites so they display nicely!
        fav_list = []
        for fav in favs:
            try:
                _, token = get_drive_service(fav.drive_account)
                url = f"https://www.googleapis.com/drive/v3/files/{fav.file_id}?fields=id,name,mimeType,thumbnailLink,size,createdTime"
                resp = requests.get(url, headers={"Authorization": f"Bearer {token}"})
                if resp.status_code == 200:
                    meta = resp.json()
                    fav_list.append({
                        "id": meta.get("id"),
                        "name": meta.get("name"),
                        "mimeType": meta.get("mimeType"),
                        "thumbnailLink": meta.get("thumbnailLink"),
                        "size": int(meta.get("size", 0)) if meta.get("size") else 0,
                        "createdTime": meta.get("createdTime"),
                        "account_id": fav.drive_account.id,
                        "account_email": fav.drive_account.email,
                        "is_favorite": True
                    })
            except Exception:
                # If file not found, clean it up or skip
                continue
        return Response({"files": fav_list})

    elif request.method == 'POST':
        file_id = request.data.get('file_id')
        account_id = request.data.get('account_id')

        if not file_id or not account_id:
            return Response({"error": "file_id and account_id are required"}, status=400)

        try:
            account = GoogleDriveAccount.objects.get(id=account_id, user=request.user)
        except GoogleDriveAccount.DoesNotExist:
            return Response({"error": "Account not found"}, status=404)

        fav, created = Favorite.objects.get_or_create(
            user=request.user,
            file_id=file_id,
            defaults={'drive_account': account}
        )

        return Response({"message": "Added to favorites", "created": created})


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def favorite_detail(request, file_id):
    """DELETE a file from favorites."""
    try:
        fav = Favorite.objects.get(user=request.user, file_id=file_id)
        fav.delete()
        return Response({"message": "Removed from favorites"})
    except Favorite.DoesNotExist:
        return Response({"error": "Favorite not found"}, status=404)


# --- Albums APIs ---

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def albums_list(request):
    """GET list of user's albums; POST to create a new album."""
    if request.method == 'GET':
        albums = Album.objects.filter(user=request.user)
        return Response([
            {
                "id": a.id,
                "name": a.name,
                "description": a.description,
                "created_at": a.created_at,
                "file_count": a.files.count()
            } for a in albums
        ])

    elif request.method == 'POST':
        name = request.data.get('name')
        description = request.data.get('description', '')

        if not name:
            return Response({"error": "Album name is required"}, status=400)

        album = Album.objects.create(user=request.user, name=name, description=description)
        return Response({
            "id": album.id,
            "name": album.name,
            "description": album.description,
            "created_at": album.created_at
        })


@api_view(['GET', 'POST', 'DELETE'])
@permission_classes([IsAuthenticated])
def album_detail(request, album_id):
    """
    GET: List all files in the album (with metadata fetched from Google Drive).
    POST: Add a file reference to the album.
    DELETE: Delete the album.
    """
    try:
        album = Album.objects.get(id=album_id, user=request.user)
    except Album.DoesNotExist:
        return Response({"error": "Album not found"}, status=404)

    if request.method == 'GET':
        files_qs = AlbumFile.objects.filter(album=album)
        album_files = []
        for af in files_qs:
            try:
                _, token = get_drive_service(af.drive_account)
                url = f"https://www.googleapis.com/drive/v3/files/{af.file_id}?fields=id,name,mimeType,thumbnailLink,size,createdTime"
                resp = requests.get(url, headers={"Authorization": f"Bearer {token}"})
                if resp.status_code == 200:
                    meta = resp.json()
                    album_files.append({
                        "id": meta.get("id"),
                        "name": meta.get("name"),
                        "mimeType": meta.get("mimeType"),
                        "thumbnailLink": meta.get("thumbnailLink"),
                        "size": int(meta.get("size", 0)) if meta.get("size") else 0,
                        "createdTime": meta.get("createdTime"),
                        "account_id": af.drive_account.id,
                        "account_email": af.drive_account.email,
                    })
            except Exception:
                continue

        return Response({
            "id": album.id,
            "name": album.name,
            "description": album.description,
            "files": album_files
        })

    elif request.method == 'POST':
        file_id = request.data.get('file_id')
        account_id = request.data.get('account_id')

        if not file_id or not account_id:
            return Response({"error": "file_id and account_id are required"}, status=400)

        try:
            account = GoogleDriveAccount.objects.get(id=account_id, user=request.user)
        except GoogleDriveAccount.DoesNotExist:
            return Response({"error": "Account not found"}, status=404)

        af, created = AlbumFile.objects.get_or_create(
            album=album,
            file_id=file_id,
            defaults={'drive_account': account}
        )

        return Response({"message": "File added to album", "created": created})

    elif request.method == 'DELETE':
        album.delete()
        return Response({"message": "Album deleted successfully"})


@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def album_remove_file(request, album_id, file_id):
    """Removes a file from the specific album."""
    try:
        album = Album.objects.get(id=album_id, user=request.user)
        af = AlbumFile.objects.get(album=album, file_id=file_id)
        af.delete()
        return Response({"message": "File removed from album"})
    except (Album.DoesNotExist, AlbumFile.DoesNotExist):
        return Response({"error": "Album or file reference not found"}, status=404)
