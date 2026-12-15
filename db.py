"""Database access layer — works two ways:

1. Direct PostgreSQL via psycopg2 (normal server / Render / Railway).
2. Neon serverless HTTP SQL endpoint (when direct TCP port 5432 is blocked,
   e.g. behind a proxy). POST https://<host-without--pooler>/sql with the
   Neon-Connection-String header.

Mode is chosen by env DB_MODE = auto (default) | direct | http.
In auto mode: try a direct connection once (short timeout); if it fails and
the host is a Neon host, fall back to HTTP.

The connection string is read ONLY from env DATABASE_URL. Never hardcode it.
"""
import json
import os
import urllib.request
import urllib.error


class DBError(Exception):
    pass


def _database_url():
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise DBError("DATABASE_URL environment variable is not set")
    return url


def _neon_http_endpoint(url):
    # postgresql://user:pass@ep-xxx-pooler.region.aws.neon.tech/db?...
    host = url.split("@", 1)[1].split("/", 1)[0]
    host = host.replace("-pooler", "")
    return "https://" + host + "/sql", host


class Database:
    def __init__(self, url=None, mode=None):
        self.url = url or _database_url()
        self.mode = (mode or os.environ.get("DB_MODE", "auto")).lower()
        self._resolved = None  # 'direct' | 'http'
        self._conn = None

    # ---------- mode resolution ----------
    def _resolve(self):
        if self._resolved:
            return self._resolved
        if self.mode in ("direct", "http"):
            self._resolved = self.mode
            return self._resolved
        # auto: prefer direct, fall back to Neon HTTP
        try:
            self._direct_conn()
            self._resolved = "direct"
        except Exception:
            _, host = _neon_http_endpoint(self.url)
            if "neon.tech" in host:
                self._resolved = "http"
            else:
                raise
        return self._resolved

    # ---------- direct (psycopg2) ----------
    def _direct_conn(self):
        if self._conn is not None and not self._conn.closed:
            return self._conn
        import psycopg2  # optional dependency, only needed for direct mode
        self._conn = psycopg2.connect(self.url, connect_timeout=5)
        self._conn.autocommit = True
        return self._conn

    def _query_direct(self, sql, params):
        from psycopg2.extras import RealDictCursor
        conn = self._direct_conn()
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                cur.execute(sql, params)
                if cur.description:
                    return [dict(r) for r in cur.fetchall()]
                return []
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise

    # ---------- Neon HTTP ----------
    def _query_http(self, sql, params):
        endpoint, _ = _neon_http_endpoint(self.url)
        # Neon HTTP API uses $1, $2 ... placeholders; convert %s in order.
        converted, idx = [], 0
        i = 0
        while i < len(sql):
            if sql[i:i + 2] == "%s":
                idx += 1
                converted.append("$%d" % idx)
                i += 2
            elif sql[i:i + 2] == "%%":
                converted.append("%")
                i += 2
            else:
                converted.append(sql[i])
                i += 1
        body = json.dumps({"query": "".join(converted),
                           "params": [self._http_param(p) for p in params]}).encode()
        req = urllib.request.Request(
            endpoint, data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "Neon-Connection-String": self.url})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            raise DBError("Neon HTTP %s: %s" % (e.code, e.read().decode()[:400]))
        return data.get("rows", [])

    @staticmethod
    def _http_param(p):
        # JSON-safe: datetimes/dates -> ISO strings, bool/int/str/None pass through
        if p is None or isinstance(p, (bool, int, float, str)):
            return p
        return str(p)

    # ---------- public API ----------
    def query(self, sql, params=()):
        """Run SQL with %s placeholders, return list of dict rows."""
        params = list(params)
        if self._resolve() == "direct":
            return self._query_direct(sql, params)
        return self._query_http(sql, params)

    def query_one(self, sql, params=()):
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql, params=()):
        """INSERT/UPDATE/DELETE; returns rows if RETURNING was used."""
        return self.query(sql, params)
