"""Time-tracking backend API — Python stdlib only (psycopg2 optional).

Run:  DATABASE_URL=postgresql://... AUTH_SECRET=long-random python3 server.py
Port: env PORT (default 8000). See README.md.

Endpoints (JSON; all except /health and /api/login need
'Authorization: Bearer <token>'):
  GET  /health
  POST /api/login                      {email, password} -> {token, user}
  GET  /api/me
  GET  /api/employees                  (manager+ see company, else self)
  POST /api/users                      (owner/admin) create employee
  GET  /api/projects                   POST /api/projects (manager+)
  GET  /api/projects/<id>/tasks        POST /api/projects/<id>/tasks
  POST /api/time/start                 {project_id|project, task_id|task}
  POST /api/time/stop                  {entry_id?} closes open entry
  POST /api/time/manual                {started_at, ended_at|duration_seconds,
                                        project..., note} -> pending approval
  POST /api/sync                       {events:[tracker events]}  (desktop app)
  POST /api/screenshots                {image_url, taken_at, activity_percent}
  GET  /api/reports/hours?from=YYYY-MM-DD&to=YYYY-MM-DD&group=day|week&user_id=
  GET  /api/approvals                  (manager+) pending manual entries
  POST /api/approvals/<entry_id>       {decision: approved|rejected}
  POST /api/attendance/clock-in        POST /api/attendance/clock-out
  GET  /api/attendance?date=YYYY-MM-DD
"""
import json
import os
import re
from datetime import datetime, timezone, date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import auth
import services
from db import Database, DBError

MANAGER_ROLES = ("owner", "admin", "manager")
ADMIN_ROLES = ("owner", "admin")

DEMO_HTML = """<!DOCTYPE html><html lang="ur"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DM Demo Data</title>
<style>body{font-family:system-ui,sans-serif;background:#0f1b2d;color:#e8eef6;
display:flex;justify-content:center;padding:24px}.card{background:#16263d;
padding:24px;border-radius:14px;max-width:520px;width:100%}
label{display:block;margin:12px 0 4px;font-size:14px}
input{width:100%;box-sizing:border-box;padding:11px;border-radius:8px;
border:1px solid #2c425f;background:#0f1b2d;color:#e8eef6}
button{width:100%;padding:13px;margin-top:18px;border:none;border-radius:8px;
background:#14b8a6;color:#04211d;font-weight:700;font-size:16px;cursor:pointer}
#msg{margin-top:14px;white-space:pre-wrap;font-size:14px}</style></head>
<body><div class="card"><h2>DM — Dummy Employees + Demo Data</h2>
<p>Apna owner login likho. 5 dummy employees, 2 projects aur aaj ke
time entries ban jayenge. Dummy password: <b>demo1234</b></p>
<label>Owner Email</label><input id="email" value="kosane.hyder@gmail.com">
<label>Owner Password</label><input id="password" type="password">
<button id="btn">Dummy data banao</button><div id="msg"></div></div>
<script>
var EMP=[["Ali Raza","ali@dm.demo","manager"],["Sara Khan","sara@dm.demo","employee"],
["Bilal Ahmed","bilal@dm.demo","employee"],["Fatima Noor","fatima@dm.demo","employee"],
["Usman Tariq","usman@dm.demo","employee"]];
document.getElementById('btn').onclick=async function(){
var msg=document.getElementById('msg'),btn=document.getElementById('btn');
btn.disabled=true;msg.textContent='Login ho raha hai...';
try{
var r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({email:document.getElementById('email').value,
password:document.getElementById('password').value})});
var d=await r.json();
if(!r.ok){msg.textContent='Login masla: '+(d.error||r.status);btn.disabled=false;return;}
var H={'Content-Type':'application/json','Authorization':'Bearer '+d.token};
var out='Login ho gaya.\\n';
for(var i=0;i<EMP.length;i++){
 var rr=await fetch('/api/users',{method:'POST',headers:H,
 body:JSON.stringify({name:EMP[i][0],email:EMP[i][1],role:EMP[i][2],password:'demo1234'})});
 out+=EMP[i][0]+' ('+EMP[i][1]+') : '+(rr.ok?'ban gaya':'pehle se hai ya masla')+'\\n';}
var projects=['Website Design','Mobile App'];
for(var j=0;j<projects.length;j++){
 var rp=await fetch('/api/projects',{method:'POST',headers:H,
 body:JSON.stringify({name:projects[j],client_name:'Demo Client'})});
 out+='Project '+projects[j]+' : '+(rp.ok?'ban gaya':'masla')+'\\n';}
msg.textContent=out+'\\nHo gaya! Dummy employees ka password: demo1234';
}catch(e){msg.textContent='Server tak nahi pahuncha, dobara try karo.';btn.disabled=false;}
};
</script></body></html>"""

SETUP_HTML = """<!DOCTYPE html><html lang="ur"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DM Owner Setup</title>
<style>body{font-family:system-ui,sans-serif;background:#0f1b2d;color:#e8eef6;
display:flex;justify-content:center;padding:24px} .card{background:#16263d;
padding:24px;border-radius:14px;max-width:420px;width:100%}
label{display:block;margin:12px 0 4px;font-size:14px}
input{width:100%;box-sizing:border-box;padding:11px;border-radius:8px;
border:1px solid #2c425f;background:#0f1b2d;color:#e8eef6}
button{width:100%;padding:13px;margin-top:18px;border:none;border-radius:8px;
background:#14b8a6;color:#04211d;font-weight:700;font-size:16px;cursor:pointer}
#msg{margin-top:14px}</style></head><body><div class="card">
<h2>DM — Owner Account Setup</h2>
<p>Apna password likho, account ban jayega.</p>
<label>Company</label><input id="company" value="DM">
<label>Naam</label><input id="name" value="Kosane">
<label>Email</label><input id="email" value="kosane.hyder@gmail.com">
<label>Password (kam az kam 8 harf)</label>
<input id="password" type="password" autocomplete="new-password">
<button id="btn">Account banao</button><div id="msg"></div></div>
<script>
document.getElementById('btn').onclick=async function(){
var msg=document.getElementById('msg'),btn=document.getElementById('btn');
var pw=document.getElementById('password').value;
if(pw.length<8){msg.textContent='Password kam az kam 8 harf ka rakho.';return;}
btn.disabled=true;msg.textContent='Ban raha hai, intezaar karo...';
try{var r=await fetch('/api/setup',{method:'POST',
headers:{'Content-Type':'application/json'},
body:JSON.stringify({company:document.getElementById('company').value,
name:document.getElementById('name').value,
email:document.getElementById('email').value,password:pw})});
var d=await r.json();
if(r.ok){msg.textContent='Ho gaya! Owner account ban gaya hai. Ab Muse ko bata do.';}
else{msg.textContent='Masla: '+(d.error||r.status);btn.disabled=false;}
}catch(e){msg.textContent='Server tak nahi pahuncha, dobara try karo.';btn.disabled=false;}
};
</script></body></html>"""

_db = None


def get_db():
    global _db
    if _db is None:
        _db = Database()
    return _db


def jsonable(obj):
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return str(obj)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    # ---------- plumbing ----------
    def log_message(self, fmt, *args):
        print("%s %s" % (self.command, self.path))

    def _send(self, code, obj):
        body = json.dumps(obj, default=jsonable).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode() or "{}")
        except Exception:
            return {}

    def _user(self):
        header = self.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            return auth.parse_token(header[7:].strip())
        return None

    def do_OPTIONS(self):
        self._send(200, {"ok": True})

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    # ---------- routing ----------
    def _route(self, method):
        parsed = urlparse(self.path)
        path, query = parsed.path.rstrip("/") or "/", parse_qs(parsed.query)
        q = {k: v[0] for k, v in query.items()}
        body = self._body() if method == "POST" else {}
        try:
            if path == "/health":
                return self._send(200, {"ok": True, "service": "time-tracking-backend"})
            if path == "/demo" and method == "GET":
                html = DEMO_HTML.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            if path == "/setup" and method == "GET":
                html = SETUP_HTML.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            if path == "/api/login" and method == "POST":
                return self.login(body)
            if path == "/api/setup" and method == "POST":
                # One-time first owner creation; locked once any user exists.
                db = get_db()
                existing = db.query_one("SELECT COUNT(*) AS n FROM users", ())
                if existing and int(existing["n"]) > 0:
                    return self._send(403, {"error": "setup already done"})
                if not body.get("email") or not body.get("password"):
                    return self._send(400, {"error": "email and password required"})
                comp = db.query_one(
                    "INSERT INTO companies (name) VALUES (%s) RETURNING id",
                    (body.get("company", "My Company"),))
                row = db.query_one(
                    "INSERT INTO users (company_id, name, email, password_hash, role)"
                    " VALUES (%s,%s,%s,%s,'owner') RETURNING id, email, role",
                    (comp["id"], body.get("name", ""), body["email"].lower(),
                     auth.hash_password(body["password"])))
                return self._send(201, {"user": row, "company_id": comp["id"]})
            user = self._user()
            if not user:
                return self._send(401, {"error": "login required"})
            db = get_db()
            uid, cid, role = user["uid"], user["cid"], user["role"]

            if path == "/api/me":
                row = db.query_one(
                    "SELECT id, company_id, name, email, role FROM users WHERE id=%s", (uid,))
                return self._send(200, {"user": row})

            if path == "/api/employees" and method == "GET":
                if role in MANAGER_ROLES:
                    rows = db.query(
                        "SELECT id, name, email, role, hourly_rate, is_active"
                        " FROM users WHERE company_id=%s ORDER BY name", (cid,))
                else:
                    rows = db.query(
                        "SELECT id, name, email, role FROM users WHERE id=%s", (uid,))
                return self._send(200, {"employees": rows})

            if path == "/api/users" and method == "POST":
                if role not in ADMIN_ROLES:
                    return self._send(403, {"error": "owner/admin only"})
                if not body.get("email") or not body.get("password"):
                    return self._send(400, {"error": "email and password required"})
                row = db.query_one(
                    "INSERT INTO users (company_id, name, email, password_hash, role,"
                    " hourly_rate) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id, email, role",
                    (cid, body.get("name", ""), body["email"].lower(),
                     auth.hash_password(body["password"]),
                     body.get("role", "employee"), body.get("hourly_rate", 0)))
                return self._send(201, {"user": row})

            if path == "/api/projects" and method == "GET":
                rows = db.query(
                    "SELECT id, name, client_name, is_active FROM projects"
                    " WHERE company_id=%s ORDER BY name", (cid,))
                return self._send(200, {"projects": rows})

            if path == "/api/projects" and method == "POST":
                if role not in MANAGER_ROLES:
                    return self._send(403, {"error": "manager+ only"})
                row = db.query_one(
                    "INSERT INTO projects (company_id, name, client_name)"
                    " VALUES (%s,%s,%s) RETURNING id, name",
                    (cid, body.get("name", "Untitled"), body.get("client_name")))
                return self._send(201, {"project": row})

            m = re.match(r"^/api/projects/(\d+)/tasks$", path)
            if m:
                pid = int(m.group(1))
                if method == "GET":
                    rows = db.query(
                        "SELECT id, title, is_done FROM tasks WHERE project_id=%s"
                        " ORDER BY id", (pid,))
                    return self._send(200, {"tasks": rows})
                row = db.query_one(
                    "INSERT INTO tasks (project_id, title) VALUES (%s,%s)"
                    " RETURNING id, title", (pid, body.get("title", "Untitled")))
                return self._send(201, {"task": row})

            if path == "/api/time/start" and method == "POST":
                open_row = db.query_one(
                    "SELECT id FROM time_entries WHERE user_id=%s AND ended_at IS NULL"
                    " ORDER BY started_at DESC LIMIT 1", (uid,))
                if open_row:
                    return self._send(409, {"error": "timer already running",
                                            "entry_id": open_row["id"]})
                entry_id = services.insert_time_entry(db, uid, cid, {
                    "project_id": body.get("project_id"),
                    "project_name": body.get("project"),
                    "task_id": body.get("task_id"),
                    "task_name": body.get("task"),
                    "started_at": services.parse_iso(body.get("started_at"))
                                  or datetime.now(timezone.utc),
                    "ended_at": None, "duration_seconds": None,
                    "is_manual": False, "approval_status": "approved"})
                return self._send(201, {"entry_id": entry_id, "running": True})

            if path == "/api/time/stop" and method == "POST":
                if body.get("entry_id"):
                    row = db.query_one(
                        "SELECT id, started_at FROM time_entries"
                        " WHERE id=%s AND user_id=%s AND ended_at IS NULL",
                        (body["entry_id"], uid))
                else:
                    row = db.query_one(
                        "SELECT id, started_at FROM time_entries"
                        " WHERE user_id=%s AND ended_at IS NULL"
                        " ORDER BY started_at DESC LIMIT 1", (uid,))
                if not row:
                    return self._send(404, {"error": "no running timer"})
                ended = services.parse_iso(body.get("ended_at")) or datetime.now(timezone.utc)
                secs = services.duration_seconds(row["started_at"], ended)
                db.execute(
                    "UPDATE time_entries SET ended_at=%s, duration_seconds=%s,"
                    " activity_percent=%s WHERE id=%s",
                    (ended, secs, body.get("activity_percent"), row["id"]))
                return self._send(200, {"entry_id": row["id"], "duration_seconds": secs})

            if path == "/api/time/manual" and method == "POST":
                started = services.parse_iso(body.get("started_at"))
                ended = services.parse_iso(body.get("ended_at"))
                if not started:
                    return self._send(400, {"error": "started_at required"})
                secs = body.get("duration_seconds")
                if secs is None and ended:
                    secs = services.duration_seconds(started, ended)
                entry_id = services.insert_time_entry(db, uid, cid, {
                    "project_id": body.get("project_id"),
                    "project_name": body.get("project"),
                    "task_id": body.get("task_id"),
                    "task_name": body.get("task"),
                    "started_at": started, "ended_at": ended,
                    "duration_seconds": int(secs or 0),
                    "is_manual": True, "approval_status": "pending",
                    "note": body.get("note")})
                return self._send(201, {"entry_id": entry_id,
                                        "approval_status": "pending"})

            if path == "/api/sync" and method == "POST":
                counts = services.sync_events(db, uid, cid, body.get("events", []))
                return self._send(200, {"ok": True, "synced": counts})

            if path == "/api/screenshots" and method == "POST":
                if not (body.get("image_url") or body.get("file")):
                    return self._send(400, {"error": "image_url required"})
                row = db.query_one(
                    "INSERT INTO screenshots (user_id, time_entry_id, image_url,"
                    " activity_percent, taken_at) VALUES (%s,%s,%s,%s,%s) RETURNING id",
                    (uid, body.get("time_entry_id"),
                     body.get("image_url") or body.get("file"),
                     body.get("activity_percent"),
                     services.parse_iso(body.get("taken_at"))
                     or datetime.now(timezone.utc)))
                return self._send(201, {"screenshot_id": row["id"]})

            if path == "/api/reports/hours" and method == "GET":
                today = date.today()
                d_from = q.get("from") or (today - timedelta(days=6)).isoformat()
                d_to = q.get("to") or today.isoformat()
                group = "week" if q.get("group") == "week" else "day"
                sql = ("SELECT te.user_id, u.name, te.started_at, te.duration_seconds"
                       " FROM time_entries te JOIN users u ON u.id = te.user_id"
                       " WHERE u.company_id=%s AND te.started_at >= %s"
                       " AND te.started_at < (%s::date + INTERVAL '1 day')"
                       " AND te.approval_status='approved'")
                params = [cid, d_from, d_to]
                if q.get("user_id"):
                    if role not in MANAGER_ROLES and int(q["user_id"]) != uid:
                        return self._send(403, {"error": "manager+ only for other users"})
                    sql += " AND te.user_id=%s"
                    params.append(int(q["user_id"]))
                elif role not in MANAGER_ROLES:
                    sql += " AND te.user_id=%s"
                    params.append(uid)
                rows = db.query(sql, params)
                names = {r["user_id"]: r["name"] for r in rows}
                report = services.aggregate_hours(rows, group)
                for r in report:
                    r["name"] = names.get(r["user_id"])
                return self._send(200, {"from": d_from, "to": d_to,
                                        "group": group, "report": report})

            if path == "/api/approvals" and method == "GET":
                if role not in MANAGER_ROLES:
                    return self._send(403, {"error": "manager+ only"})
                rows = db.query(
                    "SELECT te.id, te.user_id, u.name, te.started_at, te.ended_at,"
                    " te.duration_seconds, te.note FROM time_entries te"
                    " JOIN users u ON u.id = te.user_id"
                    " WHERE u.company_id=%s AND te.approval_status='pending'"
                    " ORDER BY te.started_at", (cid,))
                return self._send(200, {"pending": rows})

            m = re.match(r"^/api/approvals/(\d+)$", path)
            if m and method == "POST":
                if role not in MANAGER_ROLES:
                    return self._send(403, {"error": "manager+ only"})
                decision = body.get("decision")
                if decision not in ("approved", "rejected"):
                    return self._send(400, {"error": "decision must be approved|rejected"})
                rows = db.execute(
                    "UPDATE time_entries SET approval_status=%s WHERE id=%s"
                    " AND user_id IN (SELECT id FROM users WHERE company_id=%s)"
                    " RETURNING id, approval_status",
                    (decision, int(m.group(1)), cid))
                if not rows:
                    return self._send(404, {"error": "entry not found"})
                return self._send(200, {"entry": rows[0]})

            if path == "/api/attendance/clock-in" and method == "POST":
                now = datetime.now(timezone.utc)
                row = db.query_one(
                    "INSERT INTO attendance (user_id, work_date, clock_in, status)"
                    " VALUES (%s,%s,%s,'present')"
                    " ON CONFLICT (user_id, work_date)"
                    " DO UPDATE SET clock_in = COALESCE(attendance.clock_in, EXCLUDED.clock_in)"
                    " RETURNING id, work_date, clock_in",
                    (uid, now.date().isoformat(), now))
                return self._send(200, {"attendance": row})

            if path == "/api/attendance/clock-out" and method == "POST":
                now = datetime.now(timezone.utc)
                rows = db.execute(
                    "UPDATE attendance SET clock_out=%s"
                    " WHERE user_id=%s AND work_date=%s RETURNING id, clock_out",
                    (now, uid, now.date().isoformat()))
                if not rows:
                    return self._send(404, {"error": "clock in first"})
                return self._send(200, {"attendance": rows[0]})

            if path == "/api/attendance" and method == "GET":
                day = q.get("date") or date.today().isoformat()
                if role in MANAGER_ROLES:
                    rows = db.query(
                        "SELECT a.user_id, u.name, a.work_date, a.clock_in,"
                        " a.clock_out, a.status FROM attendance a"
                        " JOIN users u ON u.id = a.user_id"
                        " WHERE u.company_id=%s AND a.work_date=%s ORDER BY u.name",
                        (cid, day))
                else:
                    rows = db.query(
                        "SELECT user_id, work_date, clock_in, clock_out, status"
                        " FROM attendance WHERE user_id=%s AND work_date=%s",
                        (uid, day))
                return self._send(200, {"date": day, "attendance": rows})

            return self._send(404, {"error": "not found: %s %s" % (method, path)})
        except DBError as e:
            return self._send(500, {"error": str(e)})
        except Exception as e:
            return self._send(500, {"error": "%s: %s" % (type(e).__name__, e)})

    def login(self, body):
        email = (body.get("email") or "").strip().lower()
        password = body.get("password") or ""
        if not email or not password:
            return self._send(400, {"error": "email and password required"})
        db = get_db()
        row = db.query_one(
            "SELECT id, company_id, name, email, role, password_hash, is_active"
            " FROM users WHERE email=%s", (email,))
        if not row or not row.get("is_active", True) \
                or not auth.verify_password(password, row["password_hash"]):
            return self._send(401, {"error": "invalid email or password"})
        token = auth.make_token(row["id"], row["company_id"], row["role"])
        user = {k: row[k] for k in ("id", "company_id", "name", "email", "role")}
        return self._send(200, {"token": token, "user": user})


def main():
    port = int(os.environ.get("PORT", "8000"))
    if not os.environ.get("DATABASE_URL"):
        print("WARNING: DATABASE_URL not set — DB endpoints will fail until it is.")
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print("Time-tracking backend listening on port %d" % port)
    server.serve_forever()


if __name__ == "__main__":
    main()
