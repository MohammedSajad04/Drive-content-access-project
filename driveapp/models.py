from django.db import models
from django.contrib.auth.models import User

class GoogleDriveAccount(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='drive_accounts')
    email = models.EmailField(max_length=255)
    display_name = models.CharField(max_length=255, null=True, blank=True)
    access_token = models.TextField()
    refresh_token = models.TextField(null=True, blank=True)
    token_uri = models.CharField(max_length=255, default="https://oauth2.googleapis.com/token")
    client_id = models.CharField(max_length=255)
    client_secret = models.CharField(max_length=255)
    scopes = models.TextField()
    expiry = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('user', 'email')

    def __str__(self):
        return f"{self.email} ({self.user.username})"


class Favorite(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='favorites')
    file_id = models.CharField(max_length=255)
    drive_account = models.ForeignKey(GoogleDriveAccount, on_delete=models.CASCADE, related_name='favorites')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'file_id')

    def __str__(self):
        return f"Fav: {self.file_id} by {self.user.username}"


class Album(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='albums')
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Album: {self.name} by {self.user.username}"


class AlbumFile(models.Model):
    album = models.ForeignKey(Album, on_delete=models.CASCADE, related_name='files')
    file_id = models.CharField(max_length=255)
    drive_account = models.ForeignKey(GoogleDriveAccount, on_delete=models.CASCADE, related_name='album_files')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('album', 'file_id')

    def __str__(self):
        return f"File {self.file_id} in Album {self.album.name}"
