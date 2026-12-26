"""Small Spanner REST client. REST is used because it returns the execution plan as plain JSON."""
import os
import random
import threading
import time

import google.auth
import google.auth.transport.requests
import requests

DATABASE = "projects/{}/instances/{}/databases/{}".format(
    os.environ.get("SPANNER_PROJECT", "project-573dc2c3-5486-4226-928"),
    os.environ.get("SPANNER_INSTANCE", "ecom-contextual-layer"),
    os.environ.get("SPANNER_DATABASE", "thelook"))
API = os.environ.get("SPANNER_API", "https://spanner.googleapis.com/v1/")  # Or the local emulator.
SESSION_SECONDS = 7 * 24 * 3600  # Google ends a shared session after 28 days.


class SpannerError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Spanner:
    def __init__(self):
        self._session, self._session_until, self._lock = None, 0, threading.Lock()
        self._http = requests.Session()
        self._http.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=64))
        self._token = os.environ.get("SPANNER_ACCESS_TOKEN")
        self._creds = None

    def _headers(self):
        if self._token:  # Set by hand, for tests.
            return {"Authorization": f"Bearer {self._token}"}
        if self._creds is None:
            self._creds, _ = google.auth.default(
                scopes=["https://www.googleapis.com/auth/cloud-platform"])
        if not self._creds.valid:
            self._creds.refresh(google.auth.transport.requests.Request())
        headers = {"Authorization": f"Bearer {self._creds.token}"}
        if getattr(self._creds, "quota_project_id", None):
            headers["x-goog-user-project"] = self._creds.quota_project_id
        return headers

    def _post(self, path, body, timeout=15):
        for attempt in range(4):
            r = self._http.post(API + path, json=body, headers=self._headers(), timeout=timeout)
            if r.status_code in (409, 429, 503) and attempt < 3:
                # A random wait, so that many app copies do not try again at the same moment.
                time.sleep(random.uniform(0.5, 1) * 0.3 * 2 ** attempt)
                continue
            if r.ok:
                return r.json()
            try:
                message = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = r.text[:500]
            raise SpannerError(r.status_code, message)

    def _shared_session(self, old=None):
        """One multiplexed session serves all requests at the same time."""
        with self._lock:
            if self._session in (None, old) or time.monotonic() > self._session_until:
                self._session = self._post(DATABASE + "/sessions", {"session": {"multiplexed": True}})["name"]
                self._session_until = time.monotonic() + SESSION_SECONDS
            return self._session

    def query(self, sql, params=None, types=None, profile=False, timeout=15):
        """Returns (rows as dicts, stats). With profile=True, stats has the plan and run numbers."""
        body = {"sql": sql, "params": params or {}, "paramTypes": types or {}}
        if profile:
            body["queryMode"] = "PROFILE"
        session = self._shared_session()
        try:
            r = self._post(session + ":executeSql", body, timeout)
        except SpannerError as e:
            if e.status != 404 or "Session" not in str(e):
                raise
            r = self._post(self._shared_session(old=session) + ":executeSql", body, timeout)
        names = [f["name"] for f in r["metadata"]["rowType"].get("fields", [])]
        return [dict(zip(names, row)) for row in r.get("rows", [])], r.get("stats", {})

    def update(self, table, columns, rows):
        self.commit([{"update": {"table": table, "columns": columns, "values": rows}}])

    def commit(self, mutations):
        """For the load scripts. The app itself only reads."""
        session = self._post(DATABASE + "/sessions", {})["name"]
        try:
            self._post(session + ":commit", {"singleUseTransaction": {"readWrite": {}},
                                             "mutations": mutations}, timeout=120)
        finally:
            self._http.delete(API + session, headers=self._headers(), timeout=15)
