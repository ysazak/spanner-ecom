"""Google sign-in for the REST calls to Spanner and Gemini."""
import os
import threading

import google.auth
import google.auth.transport.requests

PROJECT = os.environ.get("SPANNER_PROJECT", "project-573dc2c3-5486-4226-928")
_lock, _creds = threading.Lock(), None


def headers(name_project=False):
    """name_project: some Google services refuse a personal login that names no project."""
    global _creds
    token = os.environ.get("SPANNER_ACCESS_TOKEN")  # Set by hand, for tests.
    if token:
        return _with_project({"Authorization": f"Bearer {token}"}, name_project)
    with _lock:
        if _creds is None:
            _creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        if not _creds.valid:
            _creds.refresh(google.auth.transport.requests.Request())
        result = {"Authorization": f"Bearer {_creds.token}"}
        if getattr(_creds, "quota_project_id", None):
            result["x-goog-user-project"] = _creds.quota_project_id
    return _with_project(result, name_project)


def _with_project(result, name_project):
    # K_SERVICE is set on Cloud Run. The app has its own account there and needs no project name.
    if name_project and "K_SERVICE" not in os.environ:
        result.setdefault("x-goog-user-project", PROJECT)
    return result
