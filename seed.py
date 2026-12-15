"""Create the first company + owner user. Run once.

Usage (password is asked on the terminal, never hardcoded, never in chat):
    DATABASE_URL=postgresql://... python3 seed.py
Or non-interactive via env:
    COMPANY_NAME="Client Co" OWNER_NAME="Kosane" OWNER_EMAIL=you@example.com \
    OWNER_PASSWORD='...' DATABASE_URL=... python3 seed.py
"""
import getpass
import os
import sys

import auth
from db import Database


def main():
    company = os.environ.get("COMPANY_NAME") or input("Company name: ").strip()
    name = os.environ.get("OWNER_NAME") or input("Owner name: ").strip()
    email = (os.environ.get("OWNER_EMAIL") or input("Owner email: ")).strip().lower()
    password = os.environ.get("OWNER_PASSWORD") or getpass.getpass("Owner password: ")
    if not (company and name and email and password):
        sys.exit("All fields are required.")
    if len(password) < 8:
        sys.exit("Password must be at least 8 characters.")

    db = Database()
    # Make sure tables exist (safe to re-run; schema uses IF NOT EXISTS).
    schema_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")
    with open(schema_path) as f:
        sql = f.read()
    for stmt in sql.split(";\n"):
        lines = [l for l in stmt.splitlines() if not l.strip().startswith("--")]
        q = "\n".join(lines).strip().rstrip(";")
        if q:
            db.execute(q)

    existing = db.query_one("SELECT id FROM users WHERE email=%s", (email,))
    if existing:
        sys.exit("A user with this email already exists (id=%s). Nothing changed."
                 % existing["id"])
    comp = db.query_one("INSERT INTO companies (name) VALUES (%s) RETURNING id",
                        (company,))
    user = db.query_one(
        "INSERT INTO users (company_id, name, email, password_hash, role)"
        " VALUES (%s,%s,%s,%s,'owner') RETURNING id",
        (comp["id"], name, email, auth.hash_password(password)))
    print("Done. Company id=%s, owner user id=%s, email=%s"
          % (comp["id"], user["id"], email))
    print("Now log in via POST /api/login with this email + password.")


if __name__ == "__main__":
    main()
