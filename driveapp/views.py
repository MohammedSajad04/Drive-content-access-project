from django.shortcuts import redirect
from google_auth_oauthlib.flow import Flow
from django.http import JsonResponse
import os


SCOPES = ['https://www.googleapis.com/auth/drive.readonly']


def google_login(request):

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

    flow.redirect_uri = "http://127.0.0.1:8000/auth/callback"

    authorization_url, state = flow.authorization_url(
        access_type='offline',
        include_granted_scopes='true'
    )

    return redirect(authorization_url)


def auth_callback(request):

    return JsonResponse({
        "message": "Google Login Successful"
    })

