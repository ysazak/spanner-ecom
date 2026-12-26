"""Small Spanner REST client. REST is used because it returns the execution plan as plain JSON."""
import os
import queue
import time

import google.auth
import google.auth.transport.requests
import requests

DATABASE = "projects/{}/instances/{}/databases/{}".format(
    os.environ.get("SPANNER_PROJECT", "project-573dc2c3-5486-4226-928"),
    os.environ.get("SPANNER_INSTANCE", "ecom-contextual-layer"),
    os.environ.get("SPANNER_DATABASE", "thelook"))
API = "https://spanner.googleapis.com/v1/"


class SpannerError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Spanner:
    def __init__(self):
        self._sessions = queue.LifoQueue()
        self._http = requests.Session()
        self._http.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=16))
        self._token = os.environ.get("SPANNER_ACCESS_TOKEN")
        self._creds = None

    def _headers(self):
        if self._token:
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

    def _post(self, path, body):
        for attempt in range(6):
            r = self._http.post(API + path, json=body, headers=self._headers(), timeout=60)
            if r.status_code in (409, 429, 503) and attempt < 5:
                time.sleep(0.3 * 2 ** attempt)
                continue
            if r.ok:
                return r.json()
            try:
                message = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                message = r.text[:500]
            raise SpannerError(r.status_code, message)

    def _with_session(self, action, body):
        try:
            name = self._sessions.get_nowait()
        except queue.Empty:
            name = self._post(DATABASE + "/sessions", {})["name"]
        try:
            result = self._post(name + action, body)
        except SpannerError as e:
            if e.status == 404 and "Session" in str(e):  # Idle sessions are deleted after 1 hour.
                name = self._post(DATABASE + "/sessions", {})["name"]
                result = self._post(name + action, body)
            else:
                self._sessions.put(name)
                raise
        self._sessions.put(name)
        return result

    def query(self, sql, params=None, types=None, profile=False):
        """Returns (rows as dicts, stats). With profile=True, stats has the plan and run numbers."""
        body = {"sql": sql, "params": params or {}, "paramTypes": types or {}}
        if profile:
            body["queryMode"] = "PROFILE"
        r = self._with_session(":executeSql", body)
        names = [f["name"] for f in r["metadata"]["rowType"].get("fields", [])]
        return [dict(zip(names, row)) for row in r.get("rows", [])], r.get("stats", {})

    def update(self, table, columns, rows):
        self.commit([{"update": {"table": table, "columns": columns, "values": rows}}])

    def commit(self, mutations):
        self._with_session(":commit", {"singleUseTransaction": {"readWrite": {}},
                                       "mutations": mutations})
