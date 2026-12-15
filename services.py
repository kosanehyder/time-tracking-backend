"""Business logic. Pure helpers (duration, aggregation, event transform)
are unit-tested without a database; DB functions take a Database object.
"""
from datetime import datetime, timezone, timedelta, date


# ---------------- pure helpers ----------------

def parse_iso(value):
    """Parse ISO-8601 (with Z or offset) -> aware datetime, or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    s = str(value).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def duration_seconds(started_at, ended_at):
    """Whole seconds between two timestamps, never negative."""
    a, b = parse_iso(started_at), parse_iso(ended_at)
    if a is None or b is None:
        return 0
    return max(0, int((b - a).total_seconds()))


def aggregate_hours(entries, group="day"):
    """entries: dicts with user_id, started_at, duration_seconds.
    Returns sorted [{user_id, period, seconds, hours}] grouped by day or
    ISO week (period = Monday's date for week, the date for day)."""
    buckets = {}
    for e in entries:
        dt = parse_iso(e.get("started_at"))
        if dt is None:
            continue
        d = dt.date()
        if group == "week":
            d = d - timedelta(days=d.weekday())
        key = (e.get("user_id"), d.isoformat())
        buckets[key] = buckets.get(key, 0) + int(e.get("duration_seconds") or 0)
    out = [{"user_id": uid, "period": period, "seconds": secs,
            "hours": round(secs / 3600.0, 2)}
           for (uid, period), secs in buckets.items()]
    out.sort(key=lambda r: (r["period"], r["user_id"] or 0))
    return out


def tracker_event_to_entry(event):
    """Desktop-tracker 'time_entry' event -> normalized dict for insert.
    Tracker sends worked_seconds/manual_seconds; manual time needs approval."""
    started = parse_iso(event.get("started_at"))
    ended = parse_iso(event.get("ended_at"))
    worked = int(round(float(event.get("worked_seconds") or 0)))
    manual = int(round(float(event.get("manual_seconds") or 0)))
    total = worked + manual
    if total <= 0 and started and ended:
        total = duration_seconds(started, ended)
    return {
        "project_name": (event.get("project") or "").strip() or None,
        "task_name": (event.get("task") or "").strip() or None,
        "started_at": started,
        "ended_at": ended,
        "duration_seconds": total,
        "activity_percent": event.get("activity_percent"),
        "is_manual": manual > 0,
        "approval_status": "pending" if manual > 0 else "approved",
        "note": event.get("note"),
    }


# ---------------- DB operations ----------------

def get_or_create_project(db, company_id, name):
    if not name:
        return None
    row = db.query_one(
        "SELECT id FROM projects WHERE company_id=%s AND name=%s",
        (company_id, name))
    if row:
        return row["id"]
    row = db.query_one(
        "INSERT INTO projects (company_id, name) VALUES (%s,%s) RETURNING id",
        (company_id, name))
    return row["id"]


def get_or_create_task(db, project_id, title):
    if not project_id or not title:
        return None
    row = db.query_one(
        "SELECT id FROM tasks WHERE project_id=%s AND title=%s",
        (project_id, title))
    if row:
        return row["id"]
    row = db.query_one(
        "INSERT INTO tasks (project_id, title) VALUES (%s,%s) RETURNING id",
        (project_id, title))
    return row["id"]


def insert_time_entry(db, user_id, company_id, entry):
    project_id = entry.get("project_id") or get_or_create_project(
        db, company_id, entry.get("project_name"))
    task_id = entry.get("task_id") or get_or_create_task(
        db, project_id, entry.get("task_name"))
    row = db.query_one(
        "INSERT INTO time_entries (user_id, project_id, task_id, started_at,"
        " ended_at, duration_seconds, activity_percent, is_manual,"
        " approval_status, note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        " RETURNING id",
        (user_id, project_id, task_id, entry.get("started_at"),
         entry.get("ended_at"), entry.get("duration_seconds"),
         entry.get("activity_percent"), bool(entry.get("is_manual")),
         entry.get("approval_status", "approved"), entry.get("note")))
    return row["id"]


def sync_events(db, user_id, company_id, events):
    """Process a batch of desktop-tracker events. Returns counts."""
    counts = {"time_entries": 0, "app_usage": 0, "screenshots": 0, "skipped": 0}
    for ev in events or []:
        kind = ev.get("type")
        try:
            if kind == "time_entry":
                entry = tracker_event_to_entry(ev)
                if entry["started_at"] is None:
                    counts["skipped"] += 1
                    continue
                insert_time_entry(db, user_id, company_id, entry)
                counts["time_entries"] += 1
            elif kind == "app_usage":
                db.execute(
                    "INSERT INTO app_usage (user_id, app_name, window_title,"
                    " seconds_used, productivity, recorded_at)"
                    " VALUES (%s,%s,%s,%s,%s,%s)",
                    (user_id, ev.get("app") or ev.get("app_name") or "Unknown",
                     ev.get("window_title"),
                     int(round(float(ev.get("seconds") or ev.get("seconds_used") or 0))),
                     ev.get("productivity"),
                     parse_iso(ev.get("at") or ev.get("recorded_at")) or datetime.now(timezone.utc)))
                counts["app_usage"] += 1
            elif kind == "screenshot":
                db.execute(
                    "INSERT INTO screenshots (user_id, time_entry_id, image_url,"
                    " activity_percent, taken_at) VALUES (%s,%s,%s,%s,%s)",
                    (user_id, ev.get("time_entry_id"),
                     ev.get("image_url") or ev.get("file") or "",
                     ev.get("activity_percent"),
                     parse_iso(ev.get("taken_at")) or datetime.now(timezone.utc)))
                counts["screenshots"] += 1
            else:
                counts["skipped"] += 1
        except Exception:
            counts["skipped"] += 1
    return counts
