# Time Tracking Backend

Desktop tracker + web dashboard ko Neon PostgreSQL database se jodne wala
backend API server. Python stdlib only (psycopg2 optional, sirf direct
database connection ke liye).

---

## Roman Urdu Guide

### Pehle ye karo (zaroori)
1. **Neon ka password reset karo** — purani connection string chat mein aa
   gayi thi, is liye Neon console mein ja kar password reset kar do.
2. Nayi connection string **chat mein mat bhejo**. Woh sirf server ki
   settings (environment variable) mein dalni hai, jaisa neeche likha hai.

### Apne computer par chalana (local test)
```
cd time-doctor-backend
set DATABASE_URL=postgresql://...tumhari-nayi-string...   (Windows)
export DATABASE_URL=postgresql://...                      (Mac/Linux)
set AUTH_SECRET=koi-lambi-random-string
python server.py
```
Phir browser mein `http://localhost:8000/health` kholo — `{"ok": true}`
aana chahiye.

### Pehli company + owner banana (seed)
```
python seed.py
```
Ye company ka naam, owner ka naam, email aur password poochega (password
likhte waqt screen par nahi dikhega). Tables bhi khud bana dega agar na hon.
Password kahin save nahi hota, sirf uska hash database mein jata hai.

### Free deploy (Render)
1. render.com par free account banao, "New Web Service" choose karo,
   ye folder GitHub se connect karo (ya zip upload karo).
2. Build command: `pip install -r requirements.txt`
   Start command: `python server.py`
3. Environment variables mein dalo:
   - `DATABASE_URL` = Neon ki nayi connection string
   - `AUTH_SECRET` = koi lambi random string (khud bana lo)
4. Deploy ke baad jo URL mile (masalan `https://xyz.onrender.com`),
   wohi tracker ki settings mein `server_url` hoga:
   `https://xyz.onrender.com/api/sync`
   Aur login se mila token `auth_token` mein dalna hai.

Note: Render free tier par server kuch dair istemal na ho to so jata hai,
pehli request par 30-60 second lag sakte hain. Railway bhi aisa hi hai
(free credits ke saath). Client ki team bari ho to $5-7/month wala plan
lena parega — ye kharcha client ka hai.

### Desktop tracker ko jodna
Tracker ki `config.json` mein:
```json
{
  "email": "employee@company.com",
  "server_url": "https://xyz.onrender.com/api/sync",
  "auth_token": "login-se-mila-token"
}
```
Token lene ke liye tracker ka `core.login(server_url_base, email, password)`
function hai, ya seedha API: `POST /api/login`.
Agar `auth_token` khaali ho to tracker pehle ki tarah local demo receiver
(`http://127.0.0.1:8765/api/sync`) se chalta rahega.

### Database connection ke do tareeqay
- **Direct** (psycopg2): aam server par yehi chalega.
- **Neon HTTP**: jahan direct port 5432 band ho (proxy waghera), wahan
  Neon ka HTTP SQL endpoint istemal hota hai.
- `DB_MODE=auto` (default) khud pehle direct try karta hai, na chale to
  HTTP par chala jata hai. Zabardasti chahiye to `DB_MODE=direct` ya
  `DB_MODE=http` set kar do.

---

## English Reference

### Environment variables
| Variable | Required | Meaning |
|---|---|---|
| `DATABASE_URL` | yes | PostgreSQL/Neon connection string. Never commit it. |
| `AUTH_SECRET` | yes (prod) | Long random string used to sign login tokens. |
| `PORT` | no | Listen port (default 8000; Render/Railway set it). |
| `DB_MODE` | no | `auto` (default), `direct`, or `http`. |

### Run locally
```bash
pip install -r requirements.txt   # only psycopg2, optional for HTTP mode
DATABASE_URL=postgresql://... AUTH_SECRET=change-me python3 server.py
DATABASE_URL=postgresql://... python3 seed.py   # first company + owner
python3 tests/test_backend.py                   # unit tests, no DB needed
```

### API endpoints
All except `/health` and `/api/login` need `Authorization: Bearer <token>`.

| Method | Path | Who | Purpose |
|---|---|---|---|
| GET | `/health` | public | liveness check |
| POST | `/api/login` | public | `{email, password}` → `{token, user}` |
| GET | `/api/me` | any | current user |
| GET | `/api/employees` | manager+ = company, else self | list employees |
| POST | `/api/users` | owner/admin | create employee |
| GET/POST | `/api/projects` | any / manager+ | list / create projects |
| GET/POST | `/api/projects/<id>/tasks` | any | list / create tasks |
| POST | `/api/time/start` | any | start timer (`project_id`/`project`, `task_id`/`task`) |
| POST | `/api/time/stop` | any | stop running timer, computes duration |
| POST | `/api/time/manual` | any | manual time → `pending` approval |
| POST | `/api/sync` | any | desktop tracker event batch |
| POST | `/api/screenshots` | any | screenshot metadata (`image_url`, …) |
| GET | `/api/reports/hours?from=&to=&group=day\|week&user_id=` | manager+ / self | hours report |
| GET | `/api/approvals` | manager+ | pending manual entries |
| POST | `/api/approvals/<id>` | manager+ | `{decision: approved\|rejected}` |
| POST | `/api/attendance/clock-in` / `clock-out` | any | attendance |
| GET | `/api/attendance?date=` | manager+ / self | attendance list |

Roles: `owner`, `admin`, `manager`, `employee`, `client`.
Passwords are PBKDF2-HMAC-SHA256 hashed; tokens are HMAC-signed, 7-day expiry.

### Files
- `server.py` — HTTP API (stdlib `http.server`)
- `db.py` — dual-mode database layer (direct psycopg2 / Neon HTTP)
- `auth.py` — password hashing + tokens
- `services.py` — business logic (sync, reports, duration)
- `seed.py` — first company + owner (password via prompt/env only)
- `schema.sql` — the 9 tables (already created on Neon; safe to re-run)
- `tests/test_backend.py` — unit tests with a fake DB layer

### Known limits
- Screenshot **images** are not uploaded here, only metadata/`image_url`.
  Image storage (Neon Object Storage / S3 / Cloudinary) is the next step.
- No password-reset email flow yet; owner/admin creates users via `/api/users`.
- Free hosting tiers sleep when idle; first request can be slow.
- Not load-tested; fine for a small team, revisit before 50+ employees.
