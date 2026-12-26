"""Google sign-in for the REST calls to Spanner and Gemini."""
import os
import threading

import google.auth
import google.auth.transport.requests

_lock, _creds = threading.Lock(), None


def headers():
    global _creds
    token = os.environ.get("SPANNER_ACCESS_TOKEN")  # Set by hand, for tests.
    if token:
        return {"Authorization": f"Bearer {token}"}
    with _lock:
        if _creds is None:
            _creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        if not _creds.valid:
            _creds.refresh(google.auth.transport.requests.Request())
        result = {"Authorization": f"Bearer {_creds.token}"}
        if getattr(_creds, "quota_project_id", None):
            result["x-goog-user-project"] = _creds.quota_project_id
    return result
