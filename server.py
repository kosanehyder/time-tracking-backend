"""Time-tracking backend API — Python stdlib only (psycopg2 optional).

Run:  DATABASE_URL=postgresql://... AUTH_SECRET=long-random python3 server.py
Port: env PORT (default 8000). See README.md.

Endpoints (JSON; all except /health and /api/login need
'Authorization: Bearer <token>'):
  GET  /  (dashboard HTML)   GET  /dashboard (same)
  GET  /health
  POST /api/login                      {email, password} -> {token, user}
  GET  /api/me
  GET  /api/my-dashboard?from&to[&format=csv]
                                        signed-in user's own dashboard
                                        (Karachi days; own data only)
  GET  /api/employees                  (manager+ see company, else self)
  GET  /api/employees/<id>/dashboard?from&to[&format=csv]
                                        employee popup: same structure as
                                        /api/my-dashboard for that employee
                                        (manager+ anyone, employee own only;
                                        pay/rate only for owner/admin)
  GET  /api/employees/<id>/detail?month=YYYY-MM
                                        (legacy detail; manager+ anyone,
                                        employee own only; rate owner/admin)
  POST /api/users                      (owner/admin) create employee
  GET  /api/projects                   POST /api/projects (manager+)
  GET  /api/projects/<id>/tasks        POST /api/projects/<id>/tasks
  POST /api/time/start                 {project_id|project, task_id|task}
  POST /api/time/stop                  {entry_id?} closes open entry
  POST /api/time/manual                {started_at, ended_at|duration_seconds,
                                        project..., note} -> pending approval
  POST /api/sync                       {events:[tracker events]}  (desktop app;
                                        screenshot events may carry image_base64
                                        JPEG <=~200KB, stored in DB, latest 200/user)
  POST /api/screenshots                {image_url|image_base64, taken_at, ...}
  GET  /api/screenshots?limit=12       (manager+ company, else own only)
  GET  /api/reports/hours?from=YYYY-MM-DD&to=YYYY-MM-DD&group=day|week&user_id=
  GET  /api/reports/summary?from&to[&user_id][&format=csv]
                                        hours report: per employee/project/
                                        roz ke total (manager+ sab, employee
                                        sirf apna; sirf approved time)
  GET  /api/reports/productivity?from&to[&user_id][&format=csv]
                                        activity % + app usage se productive/
                                        unproductive andaza (naam se)
  GET  /api/reports/attendance?month=YYYY-MM[&user_id][&format=csv]
                                        hazir/chhutti/ghair-hazir din
  GET  /api/approvals                  (manager+) pending manual entries
  POST /api/approvals/<entry_id>       {decision: approved|rejected}
  POST /api/attendance/clock-in        POST /api/attendance/clock-out
  GET  /api/attendance?date=YYYY-MM-DD
  GET  /api/payroll/rates              (owner/admin) hourly rates + currency
  POST /api/payroll/rates              (owner/admin) {rates:[{user_id,
                                        hourly_rate, currency}]} or single rate
  GET  /api/payroll?from=YYYY-MM-DD&to=YYYY-MM-DD
                                        (owner/admin) approved hours x rate
  POST /api/leave                      {start_date, end_date, leave_type
                                        sick|casual|annual|other, reason}
  GET  /api/leave?status=pending|approved|rejected
                                        (manager+ company, else own only)
  POST /api/leave/<id>                 (manager+) {decision, note}
                                        reject par note lazmi hai
"""
import csv
import io
import json
import os
import re
import traceback
from datetime import datetime, timezone, date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import auth
import services
from db import Database, DBError

MANAGER_ROLES = ("owner", "admin", "manager")
ADMIN_ROLES = ("owner", "admin")

DASHBOARD_HTML = r'''<!DOCTYPE html>
<html lang="en" dir="ltr" translate="no">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="google" content="notranslate">
<title>DM Time Tracking Dashboard</title>
<style>
:root{
  --bg:#f3f6f8; --surface:#ffffff; --text:#16232e; --dim:#64748b;
  --border:#e2e8f0; --accent:#0e9f8a; --accent-dark:#0b7c6c;
  --navy:#0e2a3f; --navy-2:#123650; --red:#dc2626;
  --radius:16px; --shadow:0 1px 2px rgba(14,42,63,.05),0 4px 16px rgba(14,42,63,.04);
}
*{box-sizing:border-box}
html,body{direction:ltr;text-align:left}
body{margin:0;font-family:"Segoe UI",system-ui,-apple-system,"Helvetica Neue",Arial,sans-serif;
  background:var(--bg);color:var(--text);min-height:100vh;font-variant-numeric:tabular-nums;
  -webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration:none}
.hidden{display:none!important}
.muted{color:var(--dim);font-size:13px}
.num{direction:ltr;unicode-bidi:isolate;white-space:nowrap}
#banner{display:none;position:fixed;top:14px;left:50%;transform:translateX(-50%);z-index:50;
  background:#fffbeb;border:1px solid #fcd34d;color:#92400e;border-radius:10px;
  padding:11px 18px;font-size:14px;box-shadow:0 8px 24px rgba(14,42,63,.14);max-width:92vw;text-align:center}
#loginView{max-width:420px;margin:9vh auto 0;padding:0 16px}
.login-card{background:var(--surface);border:1px solid var(--border);border-radius:20px;
  box-shadow:var(--shadow);padding:32px 30px}
.logo{display:flex;align-items:center;gap:12px}
.logo .mark{width:46px;height:46px;border-radius:13px;background:linear-gradient(135deg,var(--accent),#12b981);
  color:#fff;display:flex;align-items:center;justify-content:center;font-weight:800;font-size:18px;flex:0 0 auto}
.logo h1{font-size:21px;margin:0;letter-spacing:-.01em}
.logo .sub{color:var(--dim);font-size:13px;margin-top:2px}
.shell{display:flex;min-height:100vh}
aside.sidebar{position:sticky;top:0;height:100vh;width:240px;flex:0 0 240px;
  background:linear-gradient(180deg,var(--navy),#0a1f30);color:#fff;
  display:flex;flex-direction:column;padding:22px 14px}
.sidebar .logo .mark{width:42px;height:42px;font-size:16px}
.sidebar .logo h1{font-size:17px;color:#fff}
.sidebar .logo .sub{color:#9db8cc;font-size:12px}
nav.main{margin-top:30px;display:flex;flex-direction:column;gap:4px}
nav.main a{display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:10px;
  color:#c7d8e6;font-size:14px;font-weight:500}
nav.main a:hover{background:rgba(255,255,255,.07);color:#fff}
nav.main a.active{background:rgba(20,184,166,.24);color:#fff;font-weight:650;
  box-shadow:inset 3px 0 0 #2dd4bf}
nav.main .ico{width:18px;text-align:center;flex:0 0 18px;font-size:15px}
.sidebar .spacer{flex:1}
.user-card{display:flex;align-items:center;gap:10px;background:rgba(255,255,255,.06);
  border:1px solid rgba(255,255,255,.09);border-radius:12px;padding:11px 12px}
.avatar{width:36px;height:36px;border-radius:50%;background:var(--accent);color:#fff;
  display:flex;align-items:center;justify-content:center;font-weight:700;font-size:14px;flex:0 0 auto}
.user-card .who{font-size:13.5px;font-weight:600;line-height:1.25;word-break:break-word}
.user-card .role{font-size:12px;color:#9db8cc;text-transform:capitalize}
.sidebar .side-btns{display:flex;gap:8px;margin-top:10px}
.sidebar .side-btns button{flex:1;margin:0;background:transparent;color:#c7d8e6;
  border:1px solid rgba(255,255,255,.18);padding:8px 10px;font-size:13px}
.sidebar .side-btns button:hover{background:rgba(255,255,255,.08);color:#fff}
main.content{flex:1;min-width:0;padding:26px 28px 48px;max-width:1240px;margin:0 auto;width:100%}
.topbar{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end;justify-content:space-between;margin-bottom:20px}
.topbar h2{font-size:24px;margin:0;letter-spacing:-.02em}
.topbar .sub{color:var(--dim);font-size:13.5px;margin-top:3px}
.mobile-nav{display:none;flex-wrap:wrap;gap:6px;margin-bottom:16px}
.mobile-nav a{padding:7px 13px;border-radius:999px;border:1px solid var(--border);
  background:var(--surface);color:var(--dim);font-size:13px;font-weight:500}
.mobile-nav a.active{background:var(--navy);color:#fff;border-color:var(--navy);font-weight:650}
/* Section navigation — ek waqt mein sirf ek section, lamba scroll nahi */
.page-section{display:none}
.page-section.active-section{display:block;animation:sectionIn .16s ease-out}
@keyframes sectionIn{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.summary-link{display:inline-block;margin-top:12px;font-weight:650;font-size:13.5px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
  box-shadow:var(--shadow);padding:20px;margin-bottom:16px}
.card h2{font-size:15px;font-weight:650;margin:0}
.card .card-sub{color:var(--dim);font-size:12.5px;margin:3px 0 14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(310px,1fr));gap:16px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:14px;margin-bottom:16px}
.kpi{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
  box-shadow:var(--shadow);padding:17px 18px}
.kpi .l{color:var(--dim);font-size:12.5px;font-weight:550}
.kpi .n{font-size:29px;font-weight:750;letter-spacing:-.02em;margin-top:5px;color:var(--text)}
.kpi .n.teal{color:var(--accent-dark)}
.kpi .hint{color:var(--dim);font-size:12px;margin-top:3px}
.timer-card{background:linear-gradient(140deg,var(--navy),var(--navy-2));border:none;color:#fff}
.timer-card h2{color:#fff}
.timer-card .card-sub{color:#9db8cc}
.timer-card label{color:#b9cfdf}
.timer{font-size:44px;font-weight:800;letter-spacing:.01em;color:#fff;margin:4px 0 2px;line-height:1.1}
.timer-state{color:#9db8cc;font-size:13px;display:flex;align-items:center;gap:7px}
.timer-state .dot{width:9px;height:9px;border-radius:50%;background:#64748b;flex:0 0 auto}
.timer-state.on .dot{background:#2dd4bf;box-shadow:0 0 0 4px rgba(45,212,191,.18)}
.timer-card input,.timer-card select{background:rgba(255,255,255,.09);
  border:1px solid rgba(255,255,255,.2);color:#fff}
.timer-card select option{color:#16232e}
.timer-card input::placeholder{color:#8fa9bd}
label{display:block;margin:12px 0 5px;font-size:13px;font-weight:550;color:var(--dim)}
input,select{width:100%;padding:10px 12px;border-radius:10px;border:1px solid var(--border);
  background:#fff;color:var(--text);font-size:14px;min-height:40px}
input:focus,select:focus{outline:2px solid rgba(14,159,138,.35);border-color:var(--accent)}
.row{display:flex;gap:10px;flex-wrap:wrap}
.row>*{flex:1;min-width:120px}
button{padding:11px 18px;border:none;border-radius:10px;background:var(--accent);
  color:#fff;font-weight:650;font-size:14px;cursor:pointer;margin-top:16px;min-height:40px}
button:hover{background:var(--accent-dark)}
button:disabled{opacity:.5;cursor:not-allowed}
button.ghost{background:#fff;color:var(--text);border:1px solid var(--border)}
button.ghost:hover{background:#f1f5f9}
button.danger{background:var(--red);color:#fff}
button.danger:hover{background:#b91c1c}
button.small{padding:7px 13px;margin-top:0;font-size:13px;min-height:32px}
.msg{margin-top:12px;font-size:14px;white-space:pre-wrap}
.msg.err{color:var(--red)} .msg.ok{color:var(--accent-dark)}
.timer-card .msg.ok{color:#5eead4} .timer-card .msg.err{color:#fca5a5}
.table-wrap,#employeesTable,#projectsList,#approvalsList,#attendanceList,#payrollRatesTable,#payrollReportTable,#leavePendingList,#myLeaveList,#upcomingLeaveList{overflow-x:auto}
.payroll-controls{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end;margin-bottom:14px}
.payroll-controls>div{flex:1;min-width:150px}
.payroll-controls label{margin-top:0}
.payroll-controls button{margin-top:0}
.preset-row{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px}
.preset-row button{margin-top:0}
.preset-row button.active-preset{background:var(--navy);color:#fff;border-color:var(--navy);font-weight:700}
#reportEmployees,#reportProjects,#reportDaily,#productivityTable,#productivityApps,#attendanceReportTable{overflow-x:auto}
.badge.productive{background:#ccfbf1;color:#115e59}
.badge.neutral{background:#e2e8f0;color:#475569}
.badge.unproductive{background:#fee2e2;color:#991b1b}
td input.rate-input{width:120px;min-height:36px;padding:7px 10px}
td input.currency-input{width:76px;min-height:36px;padding:7px 10px;text-transform:uppercase}
tr.total-row td{font-weight:750;background:#f0fdfa;border-top:2px solid var(--border)}
.amount{font-weight:700;color:var(--accent-dark)}
table{width:100%;border-collapse:collapse;font-size:14px;min-width:420px}
th,td{text-align:left;padding:10px 12px;border-bottom:1px solid #eef2f6;vertical-align:middle;white-space:nowrap}
th{color:var(--dim);font-weight:600;font-size:11.5px;text-transform:uppercase;letter-spacing:.05em}
tbody tr:hover{background:#f8fafc}
td .emp{display:flex;align-items:center;gap:10px}
td .emp .avatar{width:30px;height:30px;font-size:12px}
.badge{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:650;
  background:#f1f5f9;color:#475569;text-transform:capitalize}
.badge.owner{background:#fef3c7;color:#92400e}
.badge.admin{background:#ede9fe;color:#5b21b6}
.badge.manager{background:#e0f2fe;color:#075985}
.badge.employee{background:#ccfbf1;color:#115e59}
.badge.pending{background:#fef3c7;color:#92400e}
.badge.approved{background:#ccfbf1;color:#115e59}
.badge.rejected{background:#fee2e2;color:#991b1b}
.bar{height:8px;border-radius:99px;background:#e8eef3;overflow:hidden;min-width:110px}
.bar i{display:block;height:100%;background:linear-gradient(90deg,var(--accent),#12b981);border-radius:99px}
.pill{display:inline-block;width:9px;height:9px;border-radius:50%;background:#cbd5e1;margin-right:8px;vertical-align:1px}
.pill.on{background:#12b981;box-shadow:0 0 0 3px rgba(18,185,129,.16)}
.status-present{color:var(--accent-dark);font-weight:600;text-transform:capitalize}
.footer-note{color:var(--dim);font-size:12.5px;margin-top:6px}
a.emp-link{color:var(--text);font-weight:600;cursor:pointer}
a.emp-link:hover{color:var(--accent-dark);text-decoration:underline}
/* Employee detail — bara popup (modal), page peeche dhundla */
body.modal-open{overflow:hidden}
.modal-overlay{position:fixed;inset:0;z-index:100;background:rgba(10,31,48,.58);
  -webkit-backdrop-filter:blur(3px);backdrop-filter:blur(3px);
  display:flex;align-items:center;justify-content:center;padding:22px}
.modal-box{background:var(--bg);width:min(1060px,100%);
  max-height:calc(100vh - 44px);max-height:calc(100dvh - 44px);
  display:flex;flex-direction:column;border-radius:20px;overflow:hidden;
  box-shadow:0 24px 70px rgba(10,31,48,.4)}
.modal-head{flex:0 0 auto;background:var(--surface);
  border-bottom:1px solid var(--border);padding:16px 20px 14px}
.modal-head .msg{margin-top:8px}
.modal-head .msg:empty{display:none}
.modal-body{flex:1 1 auto;overflow-y:auto;-webkit-overflow-scrolling:touch;
  overscroll-behavior:contain;padding:18px 20px 8px}
.modal-body .card{margin-bottom:16px}
.modal-close{flex:0 0 auto;width:42px;height:42px;border-radius:50%;
  padding:0;margin:0;font-size:19px;line-height:1;background:#f1f5f9;
  color:var(--text);border:1px solid var(--border)}
.modal-close:hover{background:#fee2e2;color:var(--red)}
.detail-head{display:flex;flex-wrap:wrap;gap:14px;align-items:center;justify-content:space-between}
.detail-person{display:flex;align-items:center;gap:14px;min-width:0}
.detail-person .avatar{width:54px;height:54px;font-size:19px}
.detail-person h2{font-size:21px;margin:0}
.detail-controls{display:flex;flex-wrap:wrap;gap:10px;align-items:flex-end}
.detail-controls>div{min-width:160px}
.detail-controls label{margin-top:0}
.detail-controls button{margin-top:0}
#empAttendance,#empLeave{overflow-x:auto}
.modal-body .my-head{margin-bottom:16px}
.modal-body .my-grid{margin-bottom:16px}
.modal-body .my-note{margin-bottom:16px}
#empPay .warn-box{margin:0 0 16px}
.daily-chart{display:flex;align-items:flex-end;gap:3px;height:110px;
  border-bottom:1px solid var(--border);padding-top:8px;margin-bottom:14px;overflow-x:auto}
.daily-chart .col{flex:1 0 14px;display:flex;flex-direction:column;align-items:center;
  justify-content:flex-end;height:100%;gap:5px}
.daily-chart .col i{display:block;width:100%;max-width:26px;border-radius:5px 5px 0 0;
  background:linear-gradient(180deg,#12b981,var(--accent));min-height:2px}
.daily-chart .col span{font-size:10px;color:var(--dim)}
.warn-box{background:#fffbeb;border:1px solid #fcd34d;color:#92400e;
  border-radius:10px;padding:11px 14px;font-size:14px;margin-top:12px}
.shots{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:14px}
.shot{border:1px solid var(--border);border-radius:12px;overflow:hidden;background:#f8fafc}
.shot img{width:100%;height:140px;object-fit:cover;display:block;cursor:pointer;background:#e2e8f0}
.shot.blurred img{filter:blur(10px)}
.shot .meta{padding:9px 11px;font-size:12.5px;color:var(--dim);line-height:1.45}
.shot .meta b{color:var(--text);font-size:13px}
.shots-head{display:flex;flex-wrap:wrap;gap:10px;align-items:center;justify-content:space-between}
.shots-head label{display:flex;align-items:center;gap:7px;margin:0;cursor:pointer}
.shots-head input[type=checkbox]{width:auto;min-height:0}
/* My Dashboard — employee's own view, DM branding, white cards on
   light gray-blue, green productive / red unproductive / taupe neutral */
.my-head{background:linear-gradient(135deg,var(--navy),var(--navy-2));
  color:#fff;border-radius:var(--radius);padding:20px 22px;margin-bottom:16px;
  box-shadow:var(--shadow)}
.my-head-top{display:flex;flex-wrap:wrap;gap:12px;align-items:center;
  justify-content:space-between}
.my-head h2{font-size:23px;margin:0;letter-spacing:-.02em;color:#fff}
.my-head .my-sub{color:#b9cfdf;font-size:13px;margin-top:3px}
.my-head-actions{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.my-tz{color:#dbeafe;font-size:13px;font-weight:600;white-space:nowrap}
.my-export{margin:0;background:#fff;color:var(--navy);padding:9px 16px}
.my-export:hover{background:#e0f2fe}
.my-tabs{display:flex;flex-wrap:wrap;gap:6px;margin-top:18px;align-items:center}
.my-tabs button{margin:0;padding:8px 14px;min-height:36px;font-size:12.5px;
  font-weight:700;letter-spacing:.04em;text-transform:uppercase;
  background:rgba(255,255,255,.1);color:#dbeafe;
  border:1px solid rgba(255,255,255,.22)}
.my-tabs button:hover{background:rgba(255,255,255,.2)}
.my-tabs button.active-tab{background:#fff;color:var(--navy);border-color:#fff}
.my-range{display:none;flex-wrap:wrap;gap:8px;align-items:flex-end;margin-top:14px}
.my-range.open{display:flex}
.my-range label{color:#b9cfdf;margin:0 0 4px}
.my-range input{width:auto;min-width:150px}
.my-range button{margin:0}
.my-range-label{color:#dbeafe;font-size:13px;font-weight:600;margin-left:4px}
.my-head .msg.ok{color:#5eead4}.my-head .msg.err{color:#fca5a5}
.my-head .msg:empty{display:none}
.my-kpi-strip{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));
  background:var(--surface);border:1px solid var(--border);
  border-radius:var(--radius);box-shadow:var(--shadow);
  margin-bottom:16px;overflow:hidden}
.my-kpi{padding:18px 20px;border-right:1px solid #eef2f6}
.my-kpi:last-child{border-right:none}
.my-kpi .l{color:var(--dim);font-size:12.5px;font-weight:600}
.my-kpi .n{font-size:27px;font-weight:780;letter-spacing:-.02em;margin-top:5px}
.my-kpi .hint{color:var(--dim);font-size:12px;margin-top:3px}
.my-meter{height:8px;border-radius:99px;background:#e8eef3;overflow:hidden;margin-top:10px}
.my-meter i{display:block;height:100%;background:#22c55e;border-radius:99px}
.my-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px}
.my-grid .card{margin-bottom:0}
.my-section-gap{margin-bottom:16px}
.my-legend{display:flex;flex-wrap:wrap;gap:14px;color:var(--dim);
  font-size:12.5px;margin:0 0 12px}
.my-legend span{display:inline-flex;align-items:center;gap:6px}
.my-swatch{width:12px;height:12px;border-radius:3px;display:inline-block}
.sw-computer{background:#22c55e}.sw-manual{background:#eab308}
.sw-leave{background:#cbd5e1}.sw-productive{background:#22c55e}
.sw-neutral{background:#a89a8c}.sw-unproductive{background:#ef4444}
.patterns-wrap{overflow:auto;max-height:430px}
table.patterns{min-width:760px}
table.patterns td,table.patterns th{white-space:nowrap}
tr.weekend-row td{background:#fff7f7}
tr.weekend-row .pattern-date{color:var(--red);font-weight:700}
.timeline{position:relative;height:22px;min-width:340px;border-radius:6px;
  background:repeating-linear-gradient(90deg,#f1f5f9 0,#f1f5f9 calc(100%/24 - 1px),
  #dbe4ee calc(100%/24 - 1px),#dbe4ee calc(100%/24))}
.timeline .seg{position:absolute;top:3px;height:16px;border-radius:4px;min-width:3px}
.timeline .seg.computer{background:#22c55e}
.timeline .seg.manual{background:#eab308}
.timeline .leave-band{position:absolute;inset:0;border-radius:6px;
  background:rgba(148,163,184,.28)}
.timeline-hours{display:flex;justify-content:space-between;color:var(--dim);
  font-size:10.5px;min-width:340px;margin-top:4px}
.my-chart{display:flex;align-items:flex-end;gap:5px;height:190px;
  border-bottom:1px solid var(--border);padding-top:12px;overflow-x:auto}
.my-chart .col{flex:1 0 24px;height:100%;display:flex;flex-direction:column;
  align-items:center;justify-content:flex-end;gap:6px}
.my-chart .stack{width:100%;max-width:34px;display:flex;flex-direction:column-reverse;
  border-radius:5px 5px 0 0;overflow:hidden}
.my-chart .stack i{display:block;width:100%}
.my-chart .col .bar-fill{width:100%;max-width:34px;border-radius:5px 5px 0 0}
.my-chart .col span{font-size:10.5px;color:var(--dim);white-space:nowrap}
.bar-over{background:#15803d}.bar-normal{background:#22c55e}.bar-under{background:#86efac}
.stack-productive{background:#22c55e}.stack-neutral{background:#a89a8c}
.stack-unproductive{background:#ef4444}
.app-row{display:grid;grid-template-columns:minmax(110px,1fr) 2fr 64px;
  gap:12px;align-items:center;padding:8px 0;border-bottom:1px solid #eef2f6;
  font-size:13.5px}
.app-row:last-child{border-bottom:none}
.app-bar{height:12px;border-radius:99px;background:#eef2f6;overflow:hidden}
.app-bar i{display:block;height:100%;border-radius:99px}
.app-bar.green i{background:#22c55e}.app-bar.red i{background:#ef4444}
.app-time{text-align:right;font-weight:650}
.donut-wrap{display:flex;flex-wrap:wrap;gap:18px;align-items:center}
.donut{position:relative;width:168px;height:168px;flex:0 0 auto}
.donut svg{transform:rotate(-90deg)}
.donut-center{position:absolute;inset:0;display:flex;flex-direction:column;
  align-items:center;justify-content:center;text-align:center}
.donut-center b{font-size:24px;letter-spacing:-.02em}
.donut-center span{color:var(--dim);font-size:11.5px}
.donut-legend{flex:1;min-width:180px}
.donut-legend .app-row{grid-template-columns:minmax(100px,1fr) 64px 48px}
.project-dot{width:11px;height:11px;border-radius:50%;display:inline-block;margin-right:8px}
.task-row{display:flex;justify-content:space-between;gap:12px;padding:10px 0;
  border-bottom:1px solid #eef2f6;font-size:14px}
.task-row:last-child{border-bottom:none}
.project-tag{display:inline-block;background:#e0f2fe;color:#075985;
  border-radius:999px;padding:2px 9px;font-size:11.5px;font-weight:650;margin-top:4px}
.my-empty{color:var(--dim);font-size:14px;padding:18px 0}
.my-note{color:var(--dim);font-size:12.5px;margin-top:4px}
@media(max-width:860px){
  .my-head{padding:16px}
  .my-kpi{border-right:none;border-bottom:1px solid #eef2f6}
  .my-grid{grid-template-columns:1fr}
  .app-row{grid-template-columns:minmax(90px,1fr) 1.4fr 56px}
}
@media(max-width:860px){
  aside.sidebar{display:none}
  .mobile-nav{display:flex}
  main.content{padding:18px 14px 40px}
  .timer{font-size:36px}
  .kpis{grid-template-columns:repeat(auto-fit,minmax(140px,1fr))}
  /* Mobile par popup poori screen, close button hamesha oopar dikhe */
  .modal-overlay{padding:0}
  .modal-box{width:100%;height:100%;max-height:100dvh;border-radius:0}
  .modal-head{padding:12px 14px 10px}
  .modal-body{padding:14px 14px 4px}
  .detail-person .avatar{width:44px;height:44px;font-size:16px}
  .detail-person h2{font-size:18px}
  .detail-controls{flex-wrap:nowrap;align-items:flex-end}
  .detail-controls>div{min-width:0;flex:1}
}
</style>
</head>
<body>
<div id="banner">Server is waking up... the first load can take about a minute, please wait.</div>

<!-- LOGIN -->
<div id="loginView" class="hidden">
  <div class="login-card">
    <div class="logo"><div class="mark">DM</div>
      <div><h1>DM Time Tracking</h1><div class="sub">Sign in to your account</div></div></div>
    <label for="loginEmail">Email</label>
    <input id="loginEmail" type="email" autocomplete="username" placeholder="kosane.hyder@gmail.com">
    <label for="loginPassword">Password</label>
    <input id="loginPassword" type="password" autocomplete="current-password">
    <button id="loginBtn" style="width:100%">Login</button>
    <div id="loginMsg" class="msg"></div>
    <p class="muted" style="margin-top:16px">Demo employees: ali@dm.demo / sara@dm.demo (password: demo1234)</p>
  </div>
</div>

<!-- APP -->
<div id="appView" class="hidden">
  <div class="shell">
    <aside class="sidebar">
      <div class="logo"><div class="mark">DM</div>
        <div><h1>DM Time Tracking</h1><div class="sub">Employee time tracking</div></div></div>
      <nav class="main" aria-label="Main">
        <a href="#dashboard" data-nav="dashboard" class="active"><span class="ico">▦</span> My Dashboard</a>
        <a href="#timer" data-nav="timer"><span class="ico">◷</span> My Timer</a>
        <a href="#attendance" data-nav="attendance"><span class="ico">✓</span> Attendance</a>
        <a href="#reports" data-nav="reports"><span class="ico">▥</span> Reports</a>
        <a href="#approvals" data-nav="approvals" id="approvalsNav" class="hidden"><span class="ico">☑</span> Approvals</a>
        <a href="#leave" data-nav="leave"><span class="ico">✈</span> Leave</a>
        <a href="#screenshots" data-nav="screenshots"><span class="ico">▣</span> Screenshots</a>
        <a href="#employees" data-nav="employees"><span class="ico">◉</span> Employees</a>
        <a href="#projects" data-nav="projects"><span class="ico">▤</span> Projects</a>
        <a href="#payroll" data-nav="payroll" id="payrollNav" class="hidden"><span class="ico">₨</span> Payroll</a>
      </nav>
      <div class="spacer"></div>
      <div class="user-card">
        <div class="avatar" id="whoAvatar">–</div>
        <div><div class="who" id="whoami">—</div><div class="role" id="whoRole"></div></div>
      </div>
      <div class="side-btns">
        <button id="refreshBtn">Refresh</button>
        <button id="logoutBtn">Logout</button>
      </div>
    </aside>

    <main class="content">
      <div class="topbar">
        <div>
          <h2 id="pageTitle">My Dashboard</h2>
          <div class="sub" id="todayLine"></div>
        </div>
      </div>

      <nav class="mobile-nav" aria-label="Main">
        <a href="#dashboard" data-nav="dashboard" class="active">My Dashboard</a>
        <a href="#timer" data-nav="timer">Timer</a>
        <a href="#attendance" data-nav="attendance">Attendance</a>
        <a href="#reports" data-nav="reports">Reports</a>
        <a href="#approvals" data-nav="approvals" id="approvalsNavMobile" class="hidden">Approvals</a>
        <a href="#leave" data-nav="leave">Leave</a>
        <a href="#screenshots" data-nav="screenshots">Screenshots</a>
        <a href="#employees" data-nav="employees">Employees</a>
        <a href="#projects" data-nav="projects">Projects</a>
        <a href="#payroll" data-nav="payroll" id="payrollNavMobile" class="hidden">Payroll</a>
      </nav>

      <!-- MY DASHBOARD — employee's own view (DM design) -->
      <section class="page-section active-section" id="section-dashboard" data-section="dashboard">
        <div class="my-head">
          <div class="my-head-top">
            <div>
              <h2>My Dashboard</h2>
              <div class="my-sub" id="myDashboardSub">Your tracked time and productivity</div>
            </div>
            <div class="my-head-actions">
              <span class="my-tz">(UTC +05:00) Karachi</span>
              <button type="button" class="my-export" id="myExportBtn">Export</button>
            </div>
          </div>
          <div class="my-tabs" id="myTabs" role="tablist" aria-label="Date range">
            <button type="button" data-my-range="today" class="active-tab">Today</button>
            <button type="button" data-my-range="yesterday">Yesterday</button>
            <button type="button" data-my-range="7">Past 7 Days</button>
            <button type="button" data-my-range="30">Past 30 Days</button>
            <button type="button" data-my-range="custom">Date Range</button>
            <span class="my-range-label" id="myRangeLabel"></span>
          </div>
          <div class="my-range" id="myCustomRange">
            <div><label for="myFrom">From</label><input id="myFrom" type="date"></div>
            <div><label for="myTo">To</label><input id="myTo" type="date"></div>
            <button type="button" id="myRangeApply">Apply</button>
          </div>
          <div id="myDashboardMsg" class="msg"></div>
        </div>

        <div class="my-kpi-strip" id="myKpis">
          <div class="my-empty" style="padding:20px">Loading your dashboard...</div>
        </div>

        <div class="card my-section-gap">
          <h2>My Working Patterns</h2>
          <div class="card-sub">When you worked each day (Karachi time)</div>
          <div class="my-legend">
            <span><i class="my-swatch sw-computer"></i>Computer Time</span>
            <span><i class="my-swatch sw-manual"></i>Manual Time</span>
            <span><i class="my-swatch sw-leave"></i>Leave Time</span>
          </div>
          <div id="myPatterns" class="muted">Loading...</div>
        </div>

        <div class="my-grid my-section-gap">
          <div class="card">
            <h2>Hours Tracked</h2>
            <div class="card-sub">Dark green is over 9h, light green is under 6h</div>
            <div id="myHoursChart" class="muted">Loading...</div>
          </div>
          <div class="card">
            <h2>Productivity</h2>
            <div class="card-sub">Based on web and app usage</div>
            <div class="my-legend">
              <span><i class="my-swatch sw-productive"></i>Productive</span>
              <span><i class="my-swatch sw-neutral"></i>Neutral</span>
              <span><i class="my-swatch sw-unproductive"></i>Unproductive</span>
            </div>
            <div id="myProductivityChart" class="muted">Loading...</div>
          </div>
        </div>

        <div class="my-grid my-section-gap">
          <div class="card">
            <h2>Top Used Websites &amp; Apps</h2>
            <div class="card-sub">Productive websites and apps</div>
            <div id="myTopApps" class="muted">Loading...</div>
          </div>
          <div class="card">
            <h2>Top Used Unproductive Websites &amp; Apps</h2>
            <div class="card-sub">Unproductive websites and apps</div>
            <div id="myTopUnproductive" class="muted">Loading...</div>
          </div>
        </div>

        <div class="my-grid">
          <div class="card">
            <h2>Top Projects</h2>
            <div class="card-sub">Where your tracked time went</div>
            <div id="myTopProjects" class="muted">Loading...</div>
          </div>
          <div class="card">
            <h2>Top Tasks</h2>
            <div class="card-sub">Your most worked-on tasks</div>
            <div id="myTopTasks" class="muted">Loading...</div>
          </div>
        </div>
        <p class="my-note" id="myDashboardNote"></p>
      </section>

      <!-- MY TIMER + MANUAL ENTRY -->
      <section class="page-section" id="section-timer" data-section="timer">
      <div class="grid">
        <div class="card timer-card" id="timerSection">
          <h2>My Timer</h2>
          <div class="card-sub">Choose a project and start working</div>
          <div class="timer num" id="timerClock">00:00:00</div>
          <div class="timer-state" id="timerState"><span class="dot"></span><span id="timerStateText">Timer is stopped</span></div>
          <label for="timerProject">Project</label><select id="timerProject"></select>
          <label for="timerTask">Task (optional)</label><input id="timerTask" placeholder="e.g. Homepage design">
          <div class="row">
            <button id="timerStart">▶ Start</button>
            <button id="timerStop" class="danger" disabled>■ Stop</button>
          </div>
          <div id="timerMsg" class="msg"></div>
        </div>

        <div class="card">
          <h2>Manual Time Entry</h2>
          <div class="card-sub">Log past work for manager approval</div>
          <label for="manualProject">Project</label><select id="manualProject"></select>
          <div class="row">
            <div><label for="manualDate">Date</label><input id="manualDate" type="date"></div>
            <div><label for="manualStart">Start</label><input id="manualStart" type="time" value="09:00"></div>
            <div><label for="manualEnd">End</label><input id="manualEnd" type="time" value="17:00"></div>
          </div>
          <label for="manualNote">Note</label><input id="manualNote" placeholder="What did you work on?">
          <button id="manualBtn">Submit Entry (for Approval)</button>
          <div id="manualMsg" class="msg"></div>
        </div>
      </div>
      </section>

      <!-- ATTENDANCE -->
      <section class="page-section" id="section-attendance" data-section="attendance">
        <div class="card" id="attendanceSection">
          <h2>Today's Attendance</h2>
          <div class="card-sub">Who is clocked in and who is not</div>
          <div id="attendanceList" class="muted">Loading...</div>
          <div class="row">
            <button id="clockInBtn">Clock In</button>
            <button id="clockOutBtn" class="ghost">Clock Out</button>
          </div>
          <div id="attMsg" class="msg"></div>
        </div>
      </section>

      <!-- REPORTS — hours, productivity, attendance -->
      <section class="page-section" id="section-reports" data-section="reports">
      <div class="card" id="reportSection">
        <h2>Reports</h2>
        <div class="card-sub">Choose a date range for the hours, productivity and
        attendance reports. Only approved time is counted.</div>
        <div class="preset-row" id="reportPresets">
          <button type="button" class="ghost small" data-preset="today">Today</button>
          <button type="button" class="ghost small" data-preset="week">This Week</button>
          <button type="button" class="ghost small" data-preset="month">This Month</button>
          <button type="button" class="ghost small" data-preset="custom">Custom Range</button>
        </div>
        <div class="payroll-controls">
          <div><label for="reportFrom">From</label><input id="reportFrom" type="date"></div>
          <div><label for="reportTo">To</label><input id="reportTo" type="date"></div>
          <button id="reportRunBtn">Run Report</button>
          <button id="reportHoursCsvBtn" class="ghost">Hours CSV</button>
          <button id="reportProductivityCsvBtn" class="ghost">Productivity CSV</button>
        </div>
        <div id="reportMsg" class="msg"></div>
        <div class="kpis" id="reportKpis"></div>

        <h2 style="margin-top:6px">Daily Total Hours</h2>
        <div class="card-sub">Total approved work per day (all employees)</div>
        <div id="reportDaily" class="muted">Loading...</div>

        <h2 style="margin-top:24px">Employee Hours</h2>
        <div class="card-sub">Click a name to open that employee's full detail popup</div>
        <div id="reportEmployees" class="muted">Loading...</div>

        <h2 style="margin-top:24px">Project Hours</h2>
        <div class="card-sub">Time spent on each project</div>
        <div id="reportProjects" class="muted">Loading...</div>
      </div>

      <div class="card" id="productivitySection">
        <h2>Productivity Report</h2>
        <div class="card-sub">Based on desktop tracker activity % and app usage.
        Productive/unproductive is <b>estimated</b> from the app name — work
        apps (Figma, VS Code, Excel) are productive, social/video (YouTube,
        Facebook, TikTok) unproductive, and browsers are neutral because
        work can also happen in a browser.</div>
        <div id="productivityTable" class="muted">Loading...</div>
        <h2 style="margin-top:24px">Most Used Apps</h2>
        <div class="card-sub">Classification is an estimate, not a certainty</div>
        <div id="productivityApps" class="muted">Loading...</div>
      </div>

      <div class="card" id="attendanceReportSection">
        <h2>Attendance Report</h2>
        <div class="card-sub">Monthly attendance — present days, leave days and
        absences. Expected days are Monday to Friday (Mon-Fri) that have
        already passed; absent days are expected days with neither
        attendance nor approved leave.</div>
        <div class="payroll-controls">
          <div><label for="attendanceMonth">Month</label>
            <input id="attendanceMonth" type="month"></div>
          <button id="attendanceReportBtn">Run Report</button>
          <button id="attendanceCsvBtn" class="ghost">Attendance CSV</button>
        </div>
        <div id="attendanceReportTable" class="muted">Loading...</div>
        <div id="attendanceReportMsg" class="msg"></div>
      </div>
      </section>

      <!-- APPROVALS -->
      <section class="page-section" id="section-approvals" data-section="approvals">
      <div class="card hidden" id="approvalsCard">
        <h2>Pending Approvals</h2>
        <div class="card-sub">Manual time entries awaiting a decision</div>
        <div id="approvalsList" class="muted">Loading...</div>
      </div>
      </section>

      <!-- LEAVE -->
      <section class="page-section" id="section-leave" data-section="leave">
      <div class="card" id="leaveSection">
        <h2>Leave</h2>
        <div class="card-sub">Submit a leave request for manager approval</div>
        <div class="row">
          <div><label for="leaveType">Type</label><select id="leaveType">
            <option value="casual">Casual</option>
            <option value="sick">Sick</option>
            <option value="annual">Annual</option>
            <option value="other">Other</option></select></div>
          <div><label for="leaveStart">Start Date</label><input id="leaveStart" type="date"></div>
          <div><label for="leaveEnd">End Date</label><input id="leaveEnd" type="date"></div>
        </div>
        <label for="leaveReason">Reason</label>
        <input id="leaveReason" placeholder="e.g. Family commitment / feeling unwell">
        <div class="row" style="align-items:center">
          <button id="leaveBtn">Submit Leave Request</button>
          <span class="muted" id="leaveDays" style="align-self:center"></span>
        </div>
        <div id="leaveMsg" class="msg"></div>

        <div id="leavePendingBox" class="hidden">
          <h2 style="margin-top:24px">Pending Leave Requests <span class="muted" id="leavePendingCount"></span></h2>
          <div class="card-sub">Review team leave requests</div>
          <div id="leavePendingList" class="muted">Loading...</div>
        </div>

        <h2 style="margin-top:24px">My Leave Requests</h2>
        <div id="myLeaveList" class="muted">Loading...</div>

        <h2 style="margin-top:24px">Upcoming Approved Leave</h2>
        <div id="upcomingLeaveList" class="muted">Loading...</div>
      </div>
      </section>

      <!-- EMPLOYEES -->
      <section class="page-section" id="section-employees" data-section="employees">
        <div class="card" id="employeesSection">
          <h2>Employees</h2>
          <div class="card-sub">All team members</div>
          <div id="employeesTable" class="muted">Loading...</div>
          <div id="addUserBox" class="hidden">
            <label for="nuName">New Employee — Name</label><input id="nuName">
            <div class="row">
              <div><label for="nuEmail">Email</label><input id="nuEmail" type="email"></div>
              <div><label for="nuPassword">Password</label><input id="nuPassword" type="text"></div>
              <div><label for="nuRole">Role</label><select id="nuRole">
                <option value="employee">Employee</option>
                <option value="manager">Manager</option>
                <option value="admin">Admin</option></select></div>
            </div>
            <button id="addUserBtn">Create Employee</button>
            <div id="nuMsg" class="msg"></div>
          </div>
        </div>
      </section>

      <!-- PROJECTS -->
      <section class="page-section" id="section-projects" data-section="projects">
        <div class="card" id="projectsSection">
          <h2>Projects</h2>
          <div class="card-sub">Projects and their tasks</div>
          <div id="projectsList" class="muted">Loading...</div>
          <div id="addProjectBox" class="hidden">
            <div class="row">
              <div><label for="npName">New Project</label><input id="npName" placeholder="Project name"></div>
              <div><label for="npClient">Client</label><input id="npClient" placeholder="Client name"></div>
            </div>
            <button id="addProjectBtn">Create Project</button>
            <div id="npMsg" class="msg"></div>
          </div>
          <div id="tasksBox"></div>
        </div>
      </section>

      <!-- PAYROLL (sirf owner/admin) -->
      <section class="page-section" id="section-payroll" data-section="payroll">
      <div class="card hidden" id="payrollSection">
        <h2>Payroll</h2>
        <div class="card-sub">Owner/admin only — approved hours x hourly rate = payable amount</div>

        <h2 style="margin-top:6px">Hourly Rates</h2>
        <div class="card-sub">Set each employee's rate, then click Save. Default currency is PKR.</div>
        <div id="payrollRatesTable" class="muted">Loading...</div>
        <div class="row">
          <button id="payrollSaveRatesBtn">Save Rates</button>
          <button id="payrollDummyRatesBtn" class="ghost">Fill Dummy Rates</button>
        </div>
        <div id="payrollRatesMsg" class="msg"></div>

        <h2 style="margin-top:24px">Payroll Report</h2>
        <div class="card-sub">Choose a month or a custom date range — only approved time is counted</div>
        <div class="payroll-controls">
          <div><label for="payrollMonth">Month</label><input id="payrollMonth" type="month"></div>
          <div><label for="payrollFrom">From</label><input id="payrollFrom" type="date"></div>
          <div><label for="payrollTo">To</label><input id="payrollTo" type="date"></div>
          <button id="payrollReportBtn">Run Report</button>
          <button id="payrollCsvBtn" class="ghost">Download CSV</button>
        </div>
        <div id="payrollReportTable" class="muted">Loading report...</div>
        <div id="payrollMsg" class="msg"></div>
      </div>
      </section>

      <!-- SCREENSHOTS -->
      <section class="page-section" id="section-screenshots" data-section="screenshots">
      <div class="card" id="screenshotsSection">
        <div class="shots-head">
          <div>
            <h2>Screenshots</h2>
            <div class="card-sub" style="margin-bottom:0">Latest screenshots from the desktop tracker (click an image to enlarge)</div>
          </div>
          <label><input type="checkbox" id="shotBlurToggle" checked> Keep Blur (Privacy)</label>
        </div>
        <div id="screenshotsGrid" class="muted" style="margin-top:14px">Loading...</div>
      </div>
      </section>

      <p class="footer-note">DM Time Tracking — live data from the database (Neon).
      The free server sleeps when idle, so the first request can be slow.</p>
    </main>
  </div>
</div>

<!-- EMPLOYEE POPUP — same My Dashboard view, for the clicked employee -->
<div id="employeeDetailModal" class="modal-overlay hidden" role="dialog"
     aria-modal="true" aria-labelledby="empDetailName">
  <div class="modal-box">
    <div class="modal-head">
      <div class="detail-head">
        <div class="detail-person">
          <div class="avatar" id="empDetailAvatar">–</div>
          <div>
            <h2 id="empDetailName">Employee Dashboard</h2>
            <div class="muted" id="empDetailMeta"></div>
          </div>
        </div>
        <button id="empDetailClose" class="modal-close" type="button"
                aria-label="Close" title="Close (Esc)">✕</button>
      </div>
      <div id="empDetailMsg" class="msg"></div>
    </div>

    <div class="modal-body" id="empDetailBody">
      <div class="my-head">
        <div class="my-head-top">
          <div>
            <h2 id="empDashboardTitle">Dashboard</h2>
            <div class="my-sub" id="empDashboardSub">Tracked time and productivity</div>
          </div>
          <div class="my-head-actions">
            <span class="my-tz">(UTC +05:00) Karachi</span>
            <button type="button" class="my-export" id="empExportBtn">Export</button>
          </div>
        </div>
        <div class="my-tabs" id="empTabs" role="tablist" aria-label="Date range">
          <button type="button" data-emp-range="today" class="active-tab">Today</button>
          <button type="button" data-emp-range="yesterday">Yesterday</button>
          <button type="button" data-emp-range="7">Past 7 Days</button>
          <button type="button" data-emp-range="30">Past 30 Days</button>
          <button type="button" data-emp-range="custom">Date Range</button>
          <span class="my-range-label" id="empRangeLabel"></span>
        </div>
        <div class="my-range" id="empCustomRange">
          <div><label for="empFrom">From</label><input id="empFrom" type="date"></div>
          <div><label for="empTo">To</label><input id="empTo" type="date"></div>
          <button type="button" id="empRangeApply">Apply</button>
        </div>
      </div>

      <div class="my-kpi-strip" id="empKpis">
        <div class="my-empty" style="padding:20px">Loading dashboard...</div>
      </div>

      <div id="empPay"></div>

      <div class="card my-section-gap">
        <h2>Working Patterns</h2>
        <div class="card-sub">When this employee worked each day (Karachi time)</div>
        <div class="my-legend">
          <span><i class="my-swatch sw-computer"></i>Computer Time</span>
          <span><i class="my-swatch sw-manual"></i>Manual Time</span>
          <span><i class="my-swatch sw-leave"></i>Leave Time</span>
        </div>
        <div id="empPatterns" class="muted">Loading...</div>
      </div>

      <div class="my-grid">
        <div class="card">
          <h2>Hours Tracked</h2>
          <div class="card-sub">Dark green is over 9h, light green is under 6h</div>
          <div id="empHoursChart" class="muted">Loading...</div>
        </div>
        <div class="card">
          <h2>Productivity</h2>
          <div class="card-sub">Based on web and app usage</div>
          <div class="my-legend">
            <span><i class="my-swatch sw-productive"></i>Productive</span>
            <span><i class="my-swatch sw-neutral"></i>Neutral</span>
            <span><i class="my-swatch sw-unproductive"></i>Unproductive</span>
          </div>
          <div id="empProductivityChart" class="muted">Loading...</div>
        </div>
      </div>

      <div class="my-grid">
        <div class="card">
          <h2>Top Used Websites &amp; Apps</h2>
          <div class="card-sub">Productive websites and apps</div>
          <div id="empTopApps" class="muted">Loading...</div>
        </div>
        <div class="card">
          <h2>Top Used Unproductive Websites &amp; Apps</h2>
          <div class="card-sub">Unproductive websites and apps</div>
          <div id="empTopUnproductive" class="muted">Loading...</div>
        </div>
      </div>

      <div class="my-grid">
        <div class="card">
          <h2>Top Projects</h2>
          <div class="card-sub">Where the tracked time went</div>
          <div id="empTopProjects" class="muted">Loading...</div>
        </div>
        <div class="card">
          <h2>Top Tasks</h2>
          <div class="card-sub">Most worked-on tasks</div>
          <div id="empTopTasks" class="muted">Loading...</div>
        </div>
      </div>
      <p class="my-note" id="empDashboardNote"></p>

      <div class="my-grid">
        <div class="card">
          <h2>Attendance</h2>
          <div class="card-sub" id="empAttendanceSummary">Clock-in/out in this period</div>
          <div id="empAttendance" class="muted">Loading...</div>
        </div>
        <div class="card">
          <h2>Leave</h2>
          <div class="card-sub" id="empLeaveSummary"></div>
          <div id="empLeave" class="muted">Loading...</div>
        </div>
      </div>

      <div class="card">
        <div class="shots-head">
          <div>
            <h2>Latest Screenshots</h2>
            <div class="card-sub" style="margin-bottom:0">Latest screenshots from the desktop tracker (click an image to enlarge)</div>
          </div>
          <label><input type="checkbox" id="empDetailBlur" checked> Keep Blur (Privacy)</label>
        </div>
        <div id="empDetailShots" class="muted" style="margin-top:14px">Loading...</div>
      </div>
    </div>
  </div>
</div>

<script>
'use strict';
var token = localStorage.getItem('dm_token') || '';
var me = null;
try { me = JSON.parse(localStorage.getItem('dm_user') || 'null'); } catch (e) { me = null; }
var projectsCache = [];

function $(id){ return document.getElementById(id); }
function esc(s){ return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]; }); }
function pad(n){ return (n < 10 ? '0' : '') + n; }
function isoDate(d){ return d.getFullYear() + '-' + pad(d.getMonth()+1) + '-' + pad(d.getDate()); }
function fmtDate(v){
  if(!v) return '—';
  var parts = String(v).slice(0, 10).split('-');
  if(parts.length !== 3) return esc(v);
  var months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  var m = parseInt(parts[1], 10);
  if(!(m >= 1 && m <= 12)) return esc(v);
  return parseInt(parts[2], 10) + ' ' + months[m - 1] + ' ' + parts[0];
}
function fmtHours(sec){ return (Math.round(sec/360) / 10).toFixed(1) + 'h'; }
function fmtMoney(amount, currency){
  var n = Number(amount || 0);
  return esc(currency || 'PKR') + ' ' + n.toLocaleString('en-PK',
    {minimumFractionDigits:2, maximumFractionDigits:2});
}
function isAdmin(){ return !!(me && ['owner','admin'].indexOf(me.role) >= 0); }
function fmtTime(iso){
  if(!iso) return '—';
  var d = new Date(iso);
  return isNaN(d) ? esc(iso) : pad(d.getHours()) + ':' + pad(d.getMinutes());
}
function setMsg(id, text, ok){
  var el = $(id); el.textContent = text || '';
  el.className = 'msg ' + (text ? (ok ? 'ok' : 'err') : '');
}

var slowTimer = null;
function api(path, opts){
  opts = opts || {};
  var headers = {'Content-Type':'application/json'};
  if(token) headers['Authorization'] = 'Bearer ' + token;
  clearTimeout(slowTimer);
  slowTimer = setTimeout(function(){ $('banner').style.display = 'block'; }, 2500);
  var ctrl = ('AbortController' in window) ? new AbortController() : null;
  var killer = ctrl ? setTimeout(function(){ ctrl.abort(); }, 90000) : null;
  return fetch(path, {method: opts.method || 'GET', headers: headers,
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      signal: ctrl ? ctrl.signal : undefined})
    .then(function(r){
      return r.json().catch(function(){ return {}; }).then(function(d){
        if(r.status === 401 && token){ logout(); }
        return {status: r.status, ok: r.ok, data: d};
      });
    })
    .finally(function(){
      clearTimeout(slowTimer); if(killer) clearTimeout(killer);
      $('banner').style.display = 'none';
    });
}

function showApp(){
  $('loginView').classList.add('hidden');
  $('appView').classList.remove('hidden');
  var days = ['Sunday','Monday','Tuesday','Wednesday','Thursday','Friday','Saturday'];
  var now = new Date();
  $('todayLine').textContent = days[now.getDay()] + ', ' + fmtDate(isoDate(now)) + ' — live data';
  if(me){ $('whoami').textContent = me.name; $('whoRole').textContent = me.role;
    $('whoAvatar').textContent = me.name.split(' ').map(function(w){return w[0];}).join('').slice(0,2).toUpperCase(); }
  $('manualDate').value = isoDate(now);
  $('leaveStart').value = isoDate(now);
  $('leaveEnd').value = isoDate(now);
  updateLeaveDays();
  var manager = me && ['owner','admin','manager'].indexOf(me.role) >= 0;
  var admin = me && ['owner','admin'].indexOf(me.role) >= 0;
  $('approvalsCard').classList.toggle('hidden', !manager);
  $('approvalsNav').classList.toggle('hidden', !manager);
  $('approvalsNavMobile').classList.toggle('hidden', !manager);
  $('addProjectBox').classList.toggle('hidden', !manager);
  $('addUserBox').classList.toggle('hidden', !admin);
  $('payrollSection').classList.toggle('hidden', !admin);
  $('payrollNav').classList.toggle('hidden', !admin);
  $('payrollNavMobile').classList.toggle('hidden', !admin);
  initReportControls();
  restoreTimer();
  /* Hash (#payroll waghera) ya aakhri section — refresh par wohi khule */
  showSection(sectionFromHash() ||
    localStorage.getItem('dm_section') || 'dashboard', false);
  loadAll();
}
function showLogin(){
  $('appView').classList.add('hidden');
  $('loginView').classList.remove('hidden');
}
function logout(){
  closeEmployeeDetail();
  token = ''; me = null;
  localStorage.removeItem('dm_token'); localStorage.removeItem('dm_user');
  showLogin();
}

function loadAll(){
  loadMyDashboard(); loadEmployees(); loadProjects(); loadApprovals(); loadAttendance();
  loadScreenshots(); loadLeave(); loadReports(); loadAttendanceReport();
  if(isAdmin()) loadPayroll();
}

/* Section navigation — sidebar click = sirf woh section, scroll nahi.
   Hash routing: #dashboard #timer #attendance #reports #approvals
   #leave #screenshots #employees #projects #payroll */
var SECTION_TITLES = {
  dashboard:'My Dashboard', timer:'My Timer', attendance:'Attendance',
  reports:'Reports', approvals:'Approvals', leave:'Leave',
  screenshots:'Screenshots', employees:'Employees', projects:'Projects',
  payroll:'Payroll'
};
/* Puranay anchor links bhi chalein */
var LEGACY_HASH = {
  overview:'dashboard', timerSection:'timer',
  attendanceSection:'attendance', reportSection:'reports',
  approvalsCard:'approvals', leaveSection:'leave',
  screenshotsSection:'screenshots', employeesSection:'employees',
  projectsSection:'projects', payrollSection:'payroll'
};
var currentSection = 'dashboard';
function sectionFromHash(){
  var h = String(window.location.hash || '').replace(/^#/, '');
  if(SECTION_TITLES[h]) return h;
  if(LEGACY_HASH[h]) return LEGACY_HASH[h];
  return null;
}
function sectionAllowed(name){
  if(name === 'payroll') return isAdmin();
  if(name === 'approvals') return isManager();
  return true;
}
function refreshSection(name){
  /* Section badalte hi us ka data taaza — sirf wohi loader, slow nahi */
  if(name === 'dashboard'){ loadMyDashboard(); }
  else if(name === 'timer'){ loadProjects(); }
  else if(name === 'attendance'){ loadAttendance(); }
  else if(name === 'reports'){ loadReports(); loadAttendanceReport(); }
  else if(name === 'approvals'){ loadApprovals(); }
  else if(name === 'leave'){ loadLeave(); }
  else if(name === 'screenshots'){ loadScreenshots(); }
  else if(name === 'employees'){ loadEmployees(); }
  else if(name === 'projects'){ loadProjects(); }
  else if(name === 'payroll' && isAdmin()){ loadPayroll(); }
}
function showSection(name, refresh){
  if(!SECTION_TITLES[name] || !sectionAllowed(name)) name = 'dashboard';
  currentSection = name;
  Array.prototype.forEach.call(
    document.querySelectorAll('.page-section'), function(el){
      el.classList.toggle('active-section',
        el.getAttribute('data-section') === name);
    });
  /* Sidebar + mobile nav — khula section highlight */
  Array.prototype.forEach.call(
    document.querySelectorAll('[data-nav]'), function(a){
      var on = a.getAttribute('data-nav') === name;
      a.classList.toggle('active', on);
      if(on) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
  $('pageTitle').textContent = SECTION_TITLES[name];
  localStorage.setItem('dm_section', name);
  if(window.location.hash !== '#' + name){
    if(window.history && history.replaceState)
      history.replaceState(null, '', '#' + name);
    else window.location.hash = name;
  }
  window.scrollTo(0, 0);
  if(refresh) refreshSection(name);
}
Array.prototype.forEach.call(document.querySelectorAll('[data-nav]'), function(a){
  a.addEventListener('click', function(e){
    e.preventDefault();
    showSection(a.getAttribute('data-nav'), true);
  });
});
window.addEventListener('hashchange', function(){
  /* Summary card links, modal ka Payroll link, back/forward button */
  if($('appView').classList.contains('hidden')) return;
  var name = sectionFromHash();
  if(name && name !== currentSection) showSection(name, true);
  else if(name) showSection(name, false);
});

/* Employee popup + My Dashboard — one shared dashboard design.
   Clicking an employee opens the same dashboard view the employee
   sees, for that employee (pay card only for owner/admin). */
var currentDetailUserId = null;
var myRangePreset = 'today';
var empRangePreset = 'today';
var myDashboardCache = null;
var empDashboardCache = null;
var MY_DASH_IDS = {kpis:'myKpis', patterns:'myPatterns',
  hours:'myHoursChart', productivity:'myProductivityChart',
  topApps:'myTopApps', topUnproductive:'myTopUnproductive',
  topProjects:'myTopProjects', topTasks:'myTopTasks',
  note:'myDashboardNote'};
var EMP_DASH_IDS = {kpis:'empKpis', patterns:'empPatterns',
  hours:'empHoursChart', productivity:'empProductivityChart',
  topApps:'empTopApps', topUnproductive:'empTopUnproductive',
  topProjects:'empTopProjects', topTasks:'empTopTasks',
  note:'empDashboardNote'};

function empLink(userId, name){
  if(userId == null) return esc(name);
  return '<a href="#" class="emp-link" data-emp-detail="' + esc(userId) +
    '" title="View dashboard">' + esc(name) + '</a>';
}
function bindEmpLinks(){
  Array.prototype.forEach.call(document.querySelectorAll('[data-emp-detail]'), function(a){
    a.onclick = function(e){
      e.preventDefault();
      openEmployeeDetail(parseInt(a.getAttribute('data-emp-detail'), 10));
    };
  });
}
function initials(name){
  return String(name || '?').split(' ').map(function(w){ return w[0]; })
    .join('').slice(0,2).toUpperCase();
}

/* Shared date-range tabs: Today / Yesterday / Past 7 / Past 30 / Custom */
function rangeForPreset(preset, fromId, toId){
  var now = new Date(), today = isoDate(now);
  if(preset === 'today') return {from: today, to: today};
  if(preset === 'yesterday'){
    var y = new Date(now); y.setDate(y.getDate() - 1);
    return {from: isoDate(y), to: isoDate(y)};
  }
  if(preset === '7' || preset === '30'){
    var start = new Date(now);
    start.setDate(start.getDate() - (parseInt(preset, 10) - 1));
    return {from: isoDate(start), to: today};
  }
  var from = $(fromId).value, to = $(toId).value;
  if(!from || !to || to < from) return null;
  return {from: from, to: to};
}
function setRangeTabs(tabsId, attr, preset, customId, fromId, toId){
  Array.prototype.forEach.call(
    document.querySelectorAll('#' + tabsId + ' [data-' + attr + ']'),
    function(b){
      var on = b.getAttribute('data-' + attr) === preset;
      b.classList.toggle('active-tab', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
  $(customId).classList.toggle('open', preset === 'custom');
  if(preset === 'custom' && !$(fromId).value){
    var now = new Date(), start = new Date(now);
    start.setDate(start.getDate() - 6);
    $(fromId).value = isoDate(start);
    $(toId).value = isoDate(now);
  }
}
function myRange(){ return rangeForPreset(myRangePreset, 'myFrom', 'myTo'); }
function empRange(){ return rangeForPreset(empRangePreset, 'empFrom', 'empTo'); }
function setMyRangePreset(name){
  myRangePreset = name;
  setRangeTabs('myTabs', 'my-range', name, 'myCustomRange', 'myFrom', 'myTo');
}
function setEmpRangePreset(name){
  empRangePreset = name;
  setRangeTabs('empTabs', 'emp-range', name, 'empCustomRange',
               'empFrom', 'empTo');
}
function rangeLabel(range){
  return fmtDate(range.from) +
    (range.to === range.from ? '' : ' – ' + fmtDate(range.to));
}
function fmtDuration(sec){
  sec = Math.max(0, Math.round(sec || 0));
  var h = Math.floor(sec / 3600), m = Math.round((sec % 3600) / 60);
  if(m === 60){ h += 1; m = 0; }
  if(h && m) return h + 'h ' + m + 'm';
  if(h) return h + 'h';
  return m + 'm';
}
function dashAppRows(rows, color){
  if(!rows || !rows.length)
    return '<div class="my-empty">No data for this period yet. ' +
      'App usage from the desktop tracker will appear here.</div>';
  var max = Math.max.apply(null, rows.map(function(a){
    return a.seconds || 0; }).concat([1]));
  return rows.map(function(a){
    return '<div class="app-row"><div>' + esc(a.app_name) + '</div>' +
      '<div class="app-bar ' + color + '"><i style="width:' +
      Math.round((a.seconds || 0) / max * 100) + '%"></i></div>' +
      '<div class="app-time num">' + fmtDuration(a.seconds) + '</div></div>';
  }).join('');
}

/* The one dashboard renderer — My Dashboard and the employee popup
   both use it, so the two views can never drift apart. */
function renderDashboardView(d, ids){
  var k = d.kpis || {}, daily = d.daily || [];
  var prod = k.productive_percent;
  var kpis = [
    ['Time Tracked', fmtDuration(k.time_tracked_seconds),
     'Approved time in this period', null],
    ['Productive Websites & Apps',
     prod == null ? '—' : prod + '%',
     prod == null ? 'No app usage data yet' : 'Of tracked app time',
     prod == null ? null : prod],
    ['Average Activity',
     k.avg_activity_percent == null ? '—' : k.avg_activity_percent + '%',
     k.activity_samples ? k.activity_samples + ' tracker samples'
                        : 'No tracker activity yet',
     k.avg_activity_percent],
    ['Manual Time', fmtDuration(k.manual_seconds),
     k.pending_manual_seconds
       ? fmtDuration(k.pending_manual_seconds) + ' pending approval'
       : 'Approved manual entries', null],
    ['Paid Leave Time', (k.leave_days || 0) +
       (k.leave_days === 1 ? ' day' : ' days'),
     'Approved leave in this period', null]
  ];
  $(ids.kpis).innerHTML = kpis.map(function(x){
    return '<div class="my-kpi"><div class="l">' + esc(x[0]) +
      '</div><div class="n num">' + esc(x[1]) + '</div>' +
      (x[3] == null ? '' : '<div class="my-meter"><i style="width:' +
        Math.max(0, Math.min(100, x[3])) + '%"></i></div>') +
      '<div class="hint">' + esc(x[2]) + '</div></div>';
  }).join('');

  /* Working Patterns — 24-hour timeline per day */
  var patterns = d.working_patterns || [];
  $(ids.patterns).innerHTML = patterns.length ?
    '<div class="patterns-wrap"><table class="patterns"><tr><th>Date</th>' +
    '<th>Time Worked</th><th>Start Time</th><th>End Time</th>' +
    '<th>24-Hour Timeline</th></tr>' +
    patterns.map(function(day){
      var segs = (day.leave ? '<div class="leave-band" title="Leave"></div>' : '') +
        (day.segments || []).map(function(s){
          var left = s.start_minutes / 1440 * 100;
          var width = Math.max(0.35,
            (s.end_minutes - s.start_minutes) / 1440 * 100);
          return '<div class="seg ' + esc(s.type) + '\" style="left:' + left +
            '%;width:' + width + '%" title="' +
            esc((s.type === 'manual' ? 'Manual Time' : 'Computer Time') +
              ' • ' + (s.project || '') + (s.task ? ' / ' + s.task : '')) +
            '"></div>';
        }).join('');
      return '<tr' + (day.is_weekend ? ' class="weekend-row"' : '') +
        '><td class="pattern-date">' + fmtDate(day.date) +
        ' <span class="muted">' + esc(day.weekday) + '</span></td>' +
        '<td class="num">' + fmtDuration(day.seconds) + '</td>' +
        '<td class="num">' + esc(day.start_time || '—') + '</td>' +
        '<td class="num">' + esc(day.end_time || '—') + '</td>' +
        '<td><div class="timeline">' + segs + '</div></td></tr>';
    }).join('') + '</table></div>' +
    '<div class="timeline-hours"><span>12 AM</span><span>6 AM</span>' +
    '<span>12 PM</span><span>6 PM</span><span>12 AM</span></div>'
    : '<div class="my-empty">No days in this period.</div>';

  /* Hours Tracked — over 9h dark green, under 6h light green */
  var maxHours = Math.max.apply(null, daily.map(function(x){
    return x.seconds || 0; }).concat([9 * 3600]));
  $(ids.hours).innerHTML = daily.length ?
    '<div class="my-chart">' + daily.map(function(x){
      var h = Math.max(2, Math.round((x.seconds || 0) / maxHours * 145));
      var cls = x.seconds > 9 * 3600 ? 'bar-over'
        : (x.seconds < 6 * 3600 ? 'bar-under' : 'bar-normal');
      return '<div class="col" title="' + fmtDate(x.date) + ': ' +
        fmtDuration(x.seconds) + '"><div class="bar-fill ' + cls +
        '" style="height:' + h + 'px"></div><span>' +
        esc(String(x.date).slice(8)) + ' ' + esc(x.weekday) + '</span></div>';
    }).join('') + '</div>'
    : '<div class="my-empty">No tracked time in this period.</div>';

  /* Productivity — stacked productive / neutral / unproductive */
  var maxAppDay = Math.max.apply(null, daily.map(function(x){
    return (x.productive_seconds || 0) + (x.neutral_seconds || 0) +
      (x.unproductive_seconds || 0); }).concat([1]));
  var hasAppData = daily.some(function(x){
    return (x.productive_seconds || 0) + (x.neutral_seconds || 0) +
      (x.unproductive_seconds || 0) > 0; });
  $(ids.productivity).innerHTML = hasAppData ?
    '<div class="my-chart">' + daily.map(function(x){
      var total = (x.productive_seconds || 0) + (x.neutral_seconds || 0) +
        (x.unproductive_seconds || 0);
      var height = Math.max(2, Math.round(total / maxAppDay * 145));
      function part(secs, cls){
        if(!secs) return '';
        return '<i class="' + cls + '" style="height:' +
          Math.max(2, Math.round(secs / maxAppDay * 145)) + 'px"></i>';
      }
      return '<div class="col" title="' + fmtDate(x.date) +
        ' • Productive ' + fmtDuration(x.productive_seconds) +
        ' • Neutral ' + fmtDuration(x.neutral_seconds) +
        ' • Unproductive ' + fmtDuration(x.unproductive_seconds) +
        '"><div class="stack" style="height:' + height + 'px">' +
        part(x.productive_seconds, 'stack-productive') +
        part(x.neutral_seconds, 'stack-neutral') +
        part(x.unproductive_seconds, 'stack-unproductive') +
        '</div><span>' + esc(String(x.date).slice(8)) + ' ' +
        esc(x.weekday) + '</span></div>';
    }).join('') + '</div>'
    : '<div class="my-empty">No web and app usage yet. Once the desktop ' +
      'tracker sends app usage, productivity will appear here.</div>';

  $(ids.topApps).innerHTML = dashAppRows(d.top_productive_apps, 'green');
  $(ids.topUnproductive).innerHTML =
    dashAppRows(d.top_unproductive_apps, 'red');

  /* Top Projects — donut with total in the centre */
  var projects = d.top_projects || [];
  var colors = ['#22c55e', '#0e9f8a', '#38bdf8', '#a78bfa',
                '#f59e0b', '#f472b6', '#94a3b8', '#a89a8c'];
  if(projects.length && k.time_tracked_seconds){
    var circumference = 2 * Math.PI * 64, offset = 0;
    var circles = projects.map(function(p, i){
      var frac = (p.seconds || 0) / k.time_tracked_seconds;
      var dash = frac * circumference;
      var circle = '<circle cx="84" cy="84" r="64" fill="none" stroke="' +
        colors[i % colors.length] + '" stroke-width="24" ' +
        'stroke-dasharray="' + dash + ' ' + (circumference - dash) +
        '" stroke-dashoffset="' + (-offset) + '"></circle>';
      offset += dash;
      return circle;
    }).join('');
    $(ids.topProjects).innerHTML = '<div class="donut-wrap">' +
      '<div class="donut"><svg width="168" height="168" viewBox="0 0 168 168">' +
      '<circle cx="84" cy="84" r="64" fill="none" stroke="#eef2f6" ' +
      'stroke-width="24"></circle>' + circles + '</svg>' +
      '<div class="donut-center"><b class="num">' +
      fmtDuration(k.time_tracked_seconds) + '</b><span>Total</span></div></div>' +
      '<div class="donut-legend">' + projects.map(function(p, i){
        return '<div class="app-row"><div><span class="project-dot" ' +
          'style="background:' + colors[i % colors.length] + '"></span>' +
          esc(p.name) + '</div><div class="app-time num">' +
          fmtDuration(p.seconds) + '</div><div class="muted num">' +
          Number(p.percent || 0).toFixed(1) + '%</div></div>';
      }).join('') + '</div></div>';
  } else {
    $(ids.topProjects).innerHTML =
      '<div class="my-empty">No project time in this period yet.</div>';
  }

  var tasks = d.top_tasks || [];
  $(ids.topTasks).innerHTML = tasks.length ? tasks.map(function(t){
    return '<div class="task-row"><div>' + esc(t.title) +
      '<br><span class="project-tag">' + esc(t.project) + '</span></div>' +
      '<div class="app-time num">' + fmtDuration(t.seconds) + '</div></div>';
  }).join('')
    : '<div class="my-empty">No tasks in this period yet.</div>';

  $(ids.note).textContent = d.classification_note || '';
}

/* My Dashboard — signed-in user's own view */
function loadMyDashboard(){
  var range = myRange();
  if(!range){
    setMsg('myDashboardMsg',
      'Please choose a valid date range — To cannot be before From.', false);
    return Promise.resolve();
  }
  setMsg('myDashboardMsg', '', true);
  $('myRangeLabel').textContent = rangeLabel(range);
  var qs = '?from=' + encodeURIComponent(range.from) +
           '&to=' + encodeURIComponent(range.to);
  return api('/api/my-dashboard' + qs).then(function(r){
    if(!r.ok){
      setMsg('myDashboardMsg', 'Could not load your dashboard: ' +
        (r.data.error || r.status), false);
      return;
    }
    myDashboardCache = r.data;
    if(me) $('myDashboardSub').textContent =
      me.name + ' — your tracked time and productivity';
    renderDashboardView(r.data, MY_DASH_IDS);
  }).catch(function(){
    setMsg('myDashboardMsg',
      'Could not reach the server. Please try again.', false);
  });
}
Array.prototype.forEach.call(
  document.querySelectorAll('#myTabs [data-my-range]'), function(b){
    b.onclick = function(){
      setMyRangePreset(b.getAttribute('data-my-range'));
      if(myRangePreset !== 'custom') loadMyDashboard();
    };
  });
$('myRangeApply').onclick = loadMyDashboard;
$('myExportBtn').onclick = function(){
  var range = myRange();
  if(!range){
    setMsg('myDashboardMsg', 'Please choose a valid date range.', false);
    return;
  }
  downloadReportCsv('/api/my-dashboard?format=csv&from=' + range.from +
    '&to=' + range.to,
    'my-dashboard-' + range.from + '-to-' + range.to + '.csv',
    'myDashboardMsg');
};

/* Employee popup — same dashboard, for the clicked employee */
function openEmployeeDetail(userId){
  currentDetailUserId = userId;
  setEmpRangePreset(empRangePreset);
  /* Popup opens on top; the page behind stays exactly where it was */
  $('employeeDetailModal').classList.remove('hidden');
  document.body.classList.add('modal-open');
  $('empDetailBody').scrollTop = 0;
  $('empDetailClose').focus();
  loadEmployeeDetail();
}
function closeEmployeeDetail(){
  var modal = $('employeeDetailModal');
  if(!modal || modal.classList.contains('hidden')) return;
  modal.classList.add('hidden');
  document.body.classList.remove('modal-open');
  currentDetailUserId = null;
}
function loadEmployeeDetail(){
  if(currentDetailUserId == null) return;
  var range = empRange();
  if(!range){
    setMsg('empDetailMsg',
      'Please choose a valid date range — To cannot be before From.', false);
    return;
  }
  setMsg('empDetailMsg', 'Loading dashboard...', true);
  $('empRangeLabel').textContent = rangeLabel(range);
  api('/api/employees/' + currentDetailUserId + '/dashboard?from=' +
      encodeURIComponent(range.from) + '&to=' +
      encodeURIComponent(range.to)).then(function(r){
    if(!r.ok){
      setMsg('empDetailMsg', 'Could not load dashboard: ' +
        (r.data.error || r.status), false);
      return;
    }
    setMsg('empDetailMsg', '', true);
    empDashboardCache = r.data;
    renderEmployeeDetail(r.data);
  }).catch(function(){
    setMsg('empDetailMsg', 'Could not reach the server. Please try again.', false);
  });
}
function renderEmployeeDetail(d){
  var emp = d.employee || d.user || {};
  $('empDetailAvatar').textContent = initials(emp.name);
  $('empDetailName').textContent = emp.name || 'Employee';
  $('empDetailMeta').innerHTML = esc(emp.email || '') +
    ' &nbsp;<span class="badge ' + esc(emp.role) + '">' + esc(emp.role) +
    '</span> &nbsp;•&nbsp; ' + fmtDate(d.from) + ' to ' + fmtDate(d.to);
  $('empDashboardTitle').textContent =
    (emp.name ? emp.name + "'s Dashboard" : 'Dashboard');
  $('empDashboardSub').textContent = 'Tracked time and productivity';

  renderDashboardView(d, EMP_DASH_IDS);

  /* Pay — the API only sends it to owner/admin; no card for managers */
  if(d.pay){
    if(d.pay.rate_set){
      $('empPay').innerHTML =
        '<div class="kpis"><div class="kpi"><div class="l">Hourly Rate</div>' +
        '<div class="n num">' + fmtMoney(d.pay.hourly_rate, d.pay.currency) +
        '</div><div class="hint">Per hour</div></div>' +
        '<div class="kpi"><div class="l">Pay for Selected Period</div>' +
        '<div class="n teal num">' + fmtMoney(d.pay.amount, d.pay.currency) +
        '</div><div class="hint">' + Number(d.pay.hours || 0).toFixed(2) +
        'h x ' + fmtMoney(d.pay.hourly_rate, d.pay.currency) + '</div></div></div>';
    } else {
      $('empPay').innerHTML =
        '<div class="warn-box">No <b>hourly rate is set</b> for this employee, ' +
        'so pay has not been calculated. Open the <a href="#payroll" ' +
        'onclick="closeEmployeeDetail()">Payroll</a> section to set the ' +
        'hourly rate, and the amount will appear here automatically.</div>';
    }
  } else $('empPay').innerHTML = '';

  var att = d.attendance || {};
  var attRows = att.records || [];
  $('empAttendanceSummary').textContent =
    'Present days in this period: ' + (att.present_days || 0);
  $('empAttendance').innerHTML = attRows.length ?
    '<table><tr><th>Date</th><th>Clock In</th><th>Clock Out</th><th>Status</th></tr>' +
    attRows.map(function(a){
      return '<tr><td>' + fmtDate(a.work_date) + '</td><td>' + fmtTime(a.clock_in) +
        '</td><td>' + fmtTime(a.clock_out) + '</td><td><span class="status-' +
        esc(a.status) + '">' + esc(a.status) + '</span></td></tr>';
    }).join('') + '</table>'
    : 'No attendance record in this period.';

  var leave = d.leave || {};
  $('empLeaveSummary').textContent =
    'Approved in this period: ' + (leave.approved_days || 0) +
    ' days • Pending: ' + (leave.pending_requests || 0) + ' requests (' +
    (leave.pending_days || 0) + ' days)';
  var reqs = leave.requests || [];
  $('empLeave').innerHTML = reqs.length ? leaveTable(reqs, false) :
    'No leave requests in this period.';

  renderShotGrid($('empDetailShots'), d.screenshots || [],
                 $('empDetailBlur').checked,
                 'No screenshots for this employee yet.');
}
/* Close the popup three ways: X button, blurred backdrop, Esc */
$('empDetailClose').onclick = closeEmployeeDetail;
$('employeeDetailModal').addEventListener('click', function(e){
  if(e.target === this) closeEmployeeDetail();
});
document.addEventListener('keydown', function(e){
  if(e.key === 'Escape' || e.keyCode === 27) closeEmployeeDetail();
});
Array.prototype.forEach.call(
  document.querySelectorAll('#empTabs [data-emp-range]'), function(b){
    b.onclick = function(){
      setEmpRangePreset(b.getAttribute('data-emp-range'));
      if(empRangePreset !== 'custom') loadEmployeeDetail();
    };
  });
$('empRangeApply').onclick = loadEmployeeDetail;
$('empExportBtn').onclick = function(){
  var range = empRange();
  if(currentDetailUserId == null || !range){
    setMsg('empDetailMsg', 'Please choose a valid date range.', false);
    return;
  }
  downloadReportCsv('/api/employees/' + currentDetailUserId +
    '/dashboard?format=csv&from=' + range.from + '&to=' + range.to,
    'employee-dashboard-' + range.from + '-to-' + range.to + '.csv',
    'empDetailMsg');
};
$('empDetailBlur').onchange = function(){
  var blur = $('empDetailBlur').checked;
  Array.prototype.forEach.call(
    document.querySelectorAll('#empDetailShots .shot'), function(el){
      el.classList.toggle('blurred', blur);
    });
};

function loadEmployees(){
  return api('/api/employees').then(function(r){
    if(!r.ok) return;
    var rows = r.data.employees || [];
    var html = '<table><tr><th>Name</th><th>Email</th><th>Role</th><th></th></tr>';
    rows.forEach(function(u){
      html += '<tr><td><span class="emp"><span class="avatar">' +
        esc(initials(u.name)) +
        '</span>' + empLink(u.id, u.name) + '</span></td><td>' + esc(u.email) +
        '</td><td><span class="badge ' + esc(u.role) + '">' + esc(u.role) +
        '</span></td><td><button class="ghost small" data-emp-detail="' + u.id +
        '">Detail</button></td></tr>';
    });
    $('employeesTable').innerHTML = html + '</table>' +
      '<p class="muted" style="margin-top:8px">Click a name to open ' +
      'that employee\'s full details in a popup.</p>';
    bindEmpLinks();
  }).catch(function(){ $('employeesTable').textContent = 'Could not load employees.'; });
}

function fillProjectSelects(){
  var opts = projectsCache.map(function(p){
    return '<option value="' + p.id + '">' + esc(p.name) + '</option>'; }).join('');
  $('timerProject').innerHTML = opts || '<option value="">No projects</option>';
  $('manualProject').innerHTML = opts || '<option value="">No projects</option>';
}
function loadProjects(){
  return api('/api/projects').then(function(r){
    if(!r.ok) return;
    projectsCache = r.data.projects || [];
    fillProjectSelects();
    if(!projectsCache.length){ $('projectsList').textContent = 'No projects yet.'; return; }
    var html = '<table><tr><th>Project</th><th>Client</th><th></th></tr>';
    projectsCache.forEach(function(p){
      html += '<tr><td>' + esc(p.name) + '</td><td>' + esc(p.client_name || '—') +
        '</td><td><button class="ghost small" data-tasks="' + p.id +
        '" data-name="' + esc(p.name) + '">Tasks</button></td></tr>';
    });
    $('projectsList').innerHTML = html + '</table>';
    Array.prototype.forEach.call(document.querySelectorAll('[data-tasks]'), function(btn){
      btn.onclick = function(){ loadTasks(btn.getAttribute('data-tasks'), btn.getAttribute('data-name')); };
    });
  }).catch(function(){ $('projectsList').textContent = 'Could not load projects.'; });
}
function loadTasks(pid, name){
  api('/api/projects/' + pid + '/tasks').then(function(r){
    var tasks = (r.data && r.data.tasks) || [];
    var html = '<h2 style="margin-top:16px">' + esc(name) + ' — Tasks</h2>';
    if(tasks.length){
      html += '<table><tr><th>Task</th><th>Status</th></tr>' + tasks.map(function(t){
        return '<tr><td>' + esc(t.title) + '</td><td>' +
          (t.is_done ? 'Done' : 'In Progress') + '</td></tr>'; }).join('') + '</table>';
    } else html += '<p class="muted">No tasks yet.</p>';
    html += '<div class="row"><input id="newTask" placeholder="Enter a new task">' +
      '<button class="small" id="addTaskBtn" style="flex:0 0 auto">Add Task</button></div>' +
      '<div id="taskMsg" class="msg"></div>';
    $('tasksBox').innerHTML = html;
    $('addTaskBtn').onclick = function(){
      var title = $('newTask').value.trim();
      if(!title) return;
      api('/api/projects/' + pid + '/tasks', {method:'POST', body:{title:title}})
        .then(function(rr){
          if(rr.ok) loadTasks(pid, name);
          else setMsg('taskMsg', 'Error: ' + (rr.data.error || rr.status), false);
        });
    };
  });
}

function loadApprovals(){
  if(!me || ['owner','admin','manager'].indexOf(me.role) < 0){ return; }
  return api('/api/approvals').then(function(r){
    if(!r.ok) return;
    var rows = r.data.pending || [];
    if(!rows.length){ $('approvalsList').textContent = 'No pending entries. Everything is approved.'; return; }
    var html = '<table><tr><th>Employee</th><th>Date</th><th>Hours</th><th>Note</th><th></th></tr>';
    rows.forEach(function(row){
      html += '<tr><td>' + empLink(row.user_id, row.name) + '</td><td>' +
        fmtDate(row.started_at) + ' ' + fmtTime(row.started_at) +
        '</td><td>' + fmtHours(row.duration_seconds || 0) + '</td><td>' + esc(row.note || '—') +
        '</td><td><button class="small" data-approve="' + row.id + '">Approve</button> ' +
        '<button class="small danger" data-reject="' + row.id + '">Reject</button></td></tr>';
    });
    $('approvalsList').innerHTML = html + '</table>';
    bindEmpLinks();
    function decide(id, decision){
      api('/api/approvals/' + id, {method:'POST', body:{decision:decision}})
        .then(function(){ loadApprovals(); loadMyDashboard(); });
    }
    Array.prototype.forEach.call(document.querySelectorAll('[data-approve]'), function(b){
      b.onclick = function(){ decide(b.getAttribute('data-approve'), 'approved'); }; });
    Array.prototype.forEach.call(document.querySelectorAll('[data-reject]'), function(b){
      b.onclick = function(){ decide(b.getAttribute('data-reject'), 'rejected'); }; });
  });
}

var LEAVE_TYPE_LABELS = {casual:'Casual', sick:'Sick',
  annual:'Annual', other:'Other'};
function isManager(){ return !!(me && ['owner','admin','manager'].indexOf(me.role) >= 0); }
function leaveDaysCount(start, end){
  var a = new Date(start + 'T00:00:00'), b = new Date(end + 'T00:00:00');
  if(isNaN(a) || isNaN(b)) return null;
  return Math.round((b - a) / 86400000) + 1;
}
function updateLeaveDays(){
  var days = leaveDaysCount($('leaveStart').value, $('leaveEnd').value);
  $('leaveDays').textContent = (days === null) ? '' :
    (days < 1 ? 'End date is before the start date!' :
      'Total ' + days + (days === 1 ? ' day' : ' days') + ' of leave');
}
function leaveTable(rows, showName){
  var html = '<table><tr>' + (showName ? '<th>Employee</th>' : '') +
    '<th>Date</th><th>Days</th><th>Type</th><th>Reason</th><th>Status</th></tr>';
  rows.forEach(function(r){
    var extra = '';
    if(r.status === 'rejected' && r.decision_note)
      extra = '<br><span class="muted">Rejection reason: ' + esc(r.decision_note) + '</span>';
    else if(r.decided_by_name && r.status !== 'pending')
      extra = '<br><span class="muted">Decided by: ' + esc(r.decided_by_name) + '</span>';
    html += '<tr>' + (showName ? '<td>' + empLink(r.user_id, r.name) + '</td>' : '') +
      '<td>' + fmtDate(r.start_date) + ' to ' + fmtDate(r.end_date) + '</td><td>' +
      esc(r.days) + '</td><td>' + esc(LEAVE_TYPE_LABELS[r.leave_type] || r.leave_type) +
      '</td><td>' + esc(r.reason || '—') + extra +
      '</td><td><span class="badge ' + esc(r.status) + '">' + esc(r.status) +
      '</span></td></tr>';
  });
  return html + '</table>';
}
function loadLeave(){
  return api('/api/leave').then(function(r){
    if(!r.ok){
      $('myLeaveList').textContent = 'Could not load leave requests.';
      $('upcomingLeaveList').textContent = '—';
      return;
    }
    var rows = r.data.leave_requests || [];
    var today = isoDate(new Date());
    var mine = rows.filter(function(x){ return me && x.user_id === me.id; });
    $('myLeaveList').innerHTML = mine.length ? leaveTable(mine, false) :
      'No leave requests submitted yet.';
    var upcoming = rows.filter(function(x){
      return x.status === 'approved' && String(x.end_date) >= today;
    }).sort(function(a, b){ return String(a.start_date) < String(b.start_date) ? -1 : 1; });
    $('upcomingLeaveList').innerHTML = upcoming.length ?
      leaveTable(upcoming, isManager()) : 'No upcoming approved leave.';
    var pending = rows.filter(function(x){ return x.status === 'pending'; });
    $('leavePendingBox').classList.toggle('hidden', !isManager());
    if(isManager()){
      $('leavePendingCount').textContent = pending.length ? '(' + pending.length + ')' : '';
      if(!pending.length){
        $('leavePendingList').textContent = 'No pending leave requests.';
      } else {
        var html = '<table><tr><th>Employee</th><th>Date</th><th>Days</th>' +
          '<th>Type</th><th>Reason</th><th></th></tr>';
        pending.forEach(function(row){
          html += '<tr><td>' + empLink(row.user_id, row.name) + '</td><td>' + fmtDate(row.start_date) +
            ' to ' + fmtDate(row.end_date) + '</td><td>' + esc(row.days) + '</td><td>' +
            esc(LEAVE_TYPE_LABELS[row.leave_type] || row.leave_type) + '</td><td>' +
            esc(row.reason || '—') + '</td><td>' +
            '<button class="small" data-leave-approve="' + row.id + '">Approve</button> ' +
            '<button class="small danger" data-leave-reject="' + row.id + '">Reject</button>' +
            '</td></tr>';
        });
        $('leavePendingList').innerHTML = html + '</table>';
        function decideLeave(id, decision){
          var note = '';
          if(decision === 'rejected'){
            note = window.prompt('Enter the reason for rejection (the employee will see this):');
            if(note === null) return;
            note = note.trim();
            if(!note){ setMsg('leaveMsg', 'A reason is required to reject.', false); return; }
          }
          api('/api/leave/' + id, {method:'POST', body:{decision:decision, note:note}})
            .then(function(rr){
              if(rr.ok){ setMsg('leaveMsg', 'Decision saved: ' + decision, true); loadLeave(); }
              else setMsg('leaveMsg', 'Error: ' + (rr.data.error || rr.status), false);
            });
        }
        Array.prototype.forEach.call(document.querySelectorAll('[data-leave-approve]'), function(b){
          b.onclick = function(){ decideLeave(b.getAttribute('data-leave-approve'), 'approved'); }; });
        Array.prototype.forEach.call(document.querySelectorAll('[data-leave-reject]'), function(b){
          b.onclick = function(){ decideLeave(b.getAttribute('data-leave-reject'), 'rejected'); }; });
      }
    }
    bindEmpLinks();
  }).catch(function(){ $('myLeaveList').textContent = 'Could not load leave requests.'; });
}
$('leaveStart').addEventListener('change', updateLeaveDays);
$('leaveEnd').addEventListener('change', updateLeaveDays);
$('leaveBtn').onclick = function(){
  var start = $('leaveStart').value, end = $('leaveEnd').value;
  var days = leaveDaysCount(start, end);
  if(!start || !end){ setMsg('leaveMsg', 'Please select both dates.', false); return; }
  if(days === null || days < 1){
    setMsg('leaveMsg', 'End date cannot be before the start date.', false); return;
  }
  $('leaveBtn').disabled = true;
  api('/api/leave', {method:'POST', body:{start_date:start, end_date:end,
      leave_type:$('leaveType').value, reason:$('leaveReason').value.trim()}})
    .then(function(r){
      $('leaveBtn').disabled = false;
      if(r.ok){
        setMsg('leaveMsg', 'Leave request submitted (' + days +
          ' days). Please wait for the manager\'s decision.', true);
        $('leaveReason').value = '';
        loadLeave();
      } else setMsg('leaveMsg', 'Error: ' + (r.data.error || r.status), false);
    })
    .catch(function(){
      $('leaveBtn').disabled = false;
      setMsg('leaveMsg', 'Could not reach the server. Please try again.', false);
    });
};

function loadAttendance(){
  return api('/api/attendance?date=' + isoDate(new Date())).then(function(r){
    if(!r.ok) return;
    var rows = r.data.attendance || [];
    if(!rows.length){
      $('attendanceList').textContent = 'No one has clocked in yet today.';
      return;
    }
    var html = '<table><tr><th>Employee</th><th>Clock In</th><th>Clock Out</th><th>Status</th></tr>';
    rows.forEach(function(a){
      html += '<tr><td><span class="pill' + (a.clock_in && !a.clock_out ? ' on' : '') +
        '"></span>' + empLink(a.user_id, a.name || ('User ' + a.user_id)) + '</td><td>' + fmtTime(a.clock_in) +
        '</td><td>' + fmtTime(a.clock_out) + '</td><td><span class="status-' + esc(a.status) + '">' + esc(a.status) + '</span></td></tr>';
    });
    $('attendanceList').innerHTML = html + '</table>';
    bindEmpLinks();
  });
}

var shotsCache = {};
function renderShotGrid(box, rows, blur, emptyText){
  if(!rows.length){
    box.className = 'muted';
    box.innerHTML = emptyText;
    return;
  }
  box.className = 'shots';
  box.innerHTML = rows.map(function(s){
    shotsCache[s.id] = s;
    var img = s.image_base64
      ? '<img data-shot="' + s.id + '" alt="screenshot" src="data:image/jpeg;base64,' + s.image_base64 + '">'
      : '<img alt="screenshot (record only, no image)">';
    var when = fmtDate(s.taken_at) + ' ' + fmtTime(s.taken_at);
    var act = (s.activity_percent == null) ? '' : ' • Activity ' + s.activity_percent + '%';
    var proj = s.project ? '<br>' + esc(s.project) + (s.task ? ' / ' + esc(s.task) : '') : '';
    return '<div class="shot' + (blur ? ' blurred' : '') + '">' + img +
      '<div class="meta"><b>' + empLink(s.user_id, s.name || ('User ' + s.user_id)) + '</b><br>' +
      esc(when) + act + proj + '</div></div>';
  }).join('');
  Array.prototype.forEach.call(box.querySelectorAll('[data-shot]'), function(im){
    im.onclick = function(){
      var s = shotsCache[im.getAttribute('data-shot')];
      if(!s || !s.image_base64) return;
      var bin = atob(s.image_base64), bytes = new Uint8Array(bin.length);
      for(var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      window.open(URL.createObjectURL(new Blob([bytes], {type:'image/jpeg'})), '_blank');
    };
  });
  bindEmpLinks();
}
function loadScreenshots(){
  return api('/api/screenshots?limit=12').then(function(r){
    var box = $('screenshotsGrid');
    if(!r.ok){ box.textContent = 'Could not load screenshots.'; return; }
    renderShotGrid(box, r.data.screenshots || [], $('shotBlurToggle').checked,
      'No screenshots yet. Turn screenshots ON in the desktop tracker ' +
      'Settings and run the timer; screenshots will appear here.');
  }).catch(function(){ $('screenshotsGrid').textContent = 'Could not load screenshots.'; });
}
$('shotBlurToggle').onchange = function(){
  var blur = $('shotBlurToggle').checked;
  Array.prototype.forEach.call(document.querySelectorAll('.shot'), function(el){
    el.classList.toggle('blurred', blur);
  });
};

/* Reports — hours, productivity, attendance (date range ke saath) */
var reportPreset = 'week';
var hoursReportCache = null;
var productivityReportCache = null;
var attendanceReportCache = null;

function mondayOf(d){
  var m = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  m.setDate(m.getDate() - ((m.getDay() + 6) % 7));
  return m;
}
function setReportPreset(name){
  reportPreset = name;
  var now = new Date(), from = null, to = isoDate(now);
  if(name === 'today') from = to;
  else if(name === 'week') from = isoDate(mondayOf(now));
  else if(name === 'month') from = isoDate(new Date(now.getFullYear(), now.getMonth(), 1));
  if(from){ $('reportFrom').value = from; $('reportTo').value = to; }
  Array.prototype.forEach.call(
    document.querySelectorAll('#reportPresets [data-preset]'), function(b){
      b.classList.toggle('active-preset',
        b.getAttribute('data-preset') === name);
    });
}
function initReportControls(){
  var now = new Date();
  if(!$('reportFrom').value) setReportPreset('week');
  if(!$('attendanceMonth').value)
    $('attendanceMonth').value = now.getFullYear() + '-' + pad(now.getMonth()+1);
}
function reportRange(){
  var from = $('reportFrom').value, to = $('reportTo').value;
  if(!from || !to || to < from) return null;
  return {from: from, to: to};
}
function loadReports(){
  initReportControls();
  var range = reportRange();
  if(!range){
    setMsg('reportMsg', 'Please choose a valid date range — To cannot be before From.', false);
    return Promise.resolve();
  }
  setMsg('reportMsg', '', true);
  var qs = '?from=' + encodeURIComponent(range.from) +
           '&to=' + encodeURIComponent(range.to);
  return Promise.all([
    api('/api/reports/summary' + qs).then(function(r){
      if(!r.ok){
        $('reportEmployees').textContent =
          'Could not load the hours report: ' + (r.data.error || r.status);
        return;
      }
      hoursReportCache = r.data;
      renderHoursReport(r.data);
    }).catch(function(){
      $('reportEmployees').textContent = 'Could not load the hours report.';
    }),
    api('/api/reports/productivity' + qs).then(function(r){
      if(!r.ok){
        $('productivityTable').textContent =
          'Could not load the productivity report: ' + (r.data.error || r.status);
        return;
      }
      productivityReportCache = r.data;
      renderProductivityReport(r.data);
    }).catch(function(){
      $('productivityTable').textContent = 'Could not load the productivity report.';
    })
  ]);
}
function renderHoursReport(d){
  var emps = d.employees || [], projs = d.projects || [], daily = d.daily || [];
  var prod = productivityReportCache;
  var kpis = [
    ['Total Hours', Number(d.total_hours || 0).toFixed(2) + 'h',
     esc(d.from) + ' to ' + fmtDate(d.to)],
    ['Employees', emps.length, 'Included in report'],
    ['Projects', projs.length, 'With logged work'],
    ['Average Activity',
     (prod && prod.avg_activity_percent != null)
       ? prod.avg_activity_percent + '%' : '—',
     (prod && prod.has_data) ? 'From tracker screenshots'
                             : 'Will appear when tracker data arrives']
  ];
  $('reportKpis').innerHTML = kpis.map(function(k){
    return '<div class="kpi"><div class="l">' + esc(k[0]) +
      '</div><div class="n teal num">' + esc(k[1]) +
      '</div><div class="hint">' + k[2] + '</div></div>';
  }).join('');

  var maxDay = Math.max.apply(null, daily.map(function(x){
    return x.seconds || 0; }).concat([1]));
  $('reportDaily').innerHTML = daily.length ?
    '<div class="daily-chart">' + daily.map(function(x){
      var h = Math.max(2, Math.round((x.seconds || 0) / maxDay * 82));
      return '<div class="col" title="' + fmtDate(x.date) + ': ' +
        Number(x.hours || 0).toFixed(2) + 'h (' + x.employees +
        ' employees)"><i style="height:' + h + 'px"></i><span>' +
        esc(String(x.date).slice(8)) + '</span></div>';
    }).join('') + '</div>' : 'No days in this range.';

  var maxEmp = Math.max.apply(null, emps.map(function(u){
    return u.seconds || 0; }).concat([1]));
  $('reportEmployees').innerHTML = emps.length ?
    '<table><tr><th>Employee</th><th>Hours</th><th>Entries</th>' +
    '<th>Working Days</th><th>Daily Average</th><th></th></tr>' +
    emps.map(function(u){
      return '<tr><td>' + empLink(u.user_id, u.name) +
        '<div class="muted">' + esc(u.email || '') + '</div></td>' +
        '<td class="num">' + Number(u.hours || 0).toFixed(2) + 'h</td>' +
        '<td>' + u.entries + '</td><td>' + u.working_days + '</td>' +
        '<td class="num">' +
        Number(u.avg_hours_per_working_day || 0).toFixed(2) + 'h</td>' +
        '<td><div class="bar"><i style="width:' +
        Math.round((u.seconds || 0) / maxEmp * 100) + '%"></i></div></td></tr>';
    }).join('') +
    '<tr class="total-row"><td>Total</td><td class="num">' +
    Number(d.total_hours || 0).toFixed(2) + 'h</td><td colspan="4"></td></tr></table>'
    : 'No employees in this range.';

  var maxProj = Math.max.apply(null, projs.map(function(p){
    return p.seconds || 0; }).concat([1]));
  $('reportProjects').innerHTML = projs.length ?
    '<table><tr><th>Project</th><th>Hours</th><th>Entries</th>' +
    '<th>Employees</th><th></th></tr>' +
    projs.map(function(p){
      return '<tr><td>' + esc(p.name) + '</td><td class="num">' +
        Number(p.hours || 0).toFixed(2) + 'h</td><td>' + p.entries +
        '</td><td>' + p.employees + '</td>' +
        '<td><div class="bar"><i style="width:' +
        Math.round((p.seconds || 0) / maxProj * 100) + '%"></i></div></td></tr>';
    }).join('') + '</table>'
    : 'No approved time on any project in this range.';
  bindEmpLinks();
}
function classBadge(label){
  var text = {productive:'Productive', neutral:'Neutral',
              unproductive:'Unproductive'}[label] || label;
  return '<span class="badge ' + esc(label) + '">' + esc(text) + '</span>';
}
function renderProductivityReport(d){
  if(!d.has_data){
    $('productivityTable').innerHTML =
      'No productivity data yet. Once screenshots and app usage arrive ' +
      'from the desktop tracker, each employee\'s average activity ' +
      'and productive time will appear here.';
    $('productivityApps').textContent = 'No app usage data yet.';
    if(hoursReportCache) renderHoursReport(hoursReportCache);
    return;
  }
  var emps = d.employees || [];
  $('productivityTable').innerHTML =
    '<p style="margin:0 0 12px">Overall average activity: <b>' +
    (d.avg_activity_percent == null ? '—' : d.avg_activity_percent + '%') +
    '</b> &nbsp;•&nbsp; Productive time: <b>' +
    (d.productive_percent == null ? '—' : d.productive_percent + '%') +
    '</b> &nbsp;•&nbsp; Unproductive: <b>' +
    (d.unproductive_percent == null ? '—' : d.unproductive_percent + '%') +
    '</b> <span class="muted">(estimated from app names)</span></p>' +
    '<table><tr><th>Employee</th><th>Average Activity</th>' +
    '<th>App Time</th><th>Productive</th><th>Unproductive</th>' +
    '<th>Top Apps</th></tr>' +
    emps.map(function(u){
      var apps = (u.top_apps || []).map(function(a){
        return esc(a.app_name) + ' ' + Number(a.hours || 0).toFixed(2) +
          'h ' + classBadge(a.classification);
      }).join('<br>');
      return '<tr><td>' + empLink(u.user_id, u.name) + '</td>' +
        '<td class="num">' + (u.avg_activity_percent == null ? '—'
          : u.avg_activity_percent + '%') +
        (u.activity_samples ? '<div class="muted">' + u.activity_samples +
          ' samples</div>' : '') + '</td>' +
        '<td class="num">' + Number(u.app_hours || 0).toFixed(2) + 'h</td>' +
        '<td class="num">' + (u.productive_percent == null ? '—'
          : u.productive_percent + '%') + '</td>' +
        '<td class="num">' + (u.unproductive_percent == null ? '—'
          : u.unproductive_percent + '%') + '</td>' +
        '<td>' + (apps || '—') + '</td></tr>';
    }).join('') + '</table>';
  var apps = d.top_apps || [];
  var maxApp = Math.max.apply(null, apps.map(function(a){
    return a.seconds || 0; }).concat([1]));
  $('productivityApps').innerHTML = apps.length ?
    '<table><tr><th>App</th><th>Time</th><th>Employees</th>' +
    '<th>Classification (Estimated)</th><th></th></tr>' +
    apps.map(function(a){
      return '<tr><td>' + esc(a.app_name) + '</td><td class="num">' +
        Number(a.hours || 0).toFixed(2) + 'h</td><td>' + a.employees +
        '</td><td>' + classBadge(a.classification) + '</td>' +
        '<td><div class="bar"><i style="width:' +
        Math.round((a.seconds || 0) / maxApp * 100) + '%"></i></div></td></tr>';
    }).join('') + '</table>'
    : 'No app usage data yet.';
  bindEmpLinks();
  if(hoursReportCache) renderHoursReport(hoursReportCache);
}
function loadAttendanceReport(){
  initReportControls();
  var month = $('attendanceMonth').value;
  if(!/^\d{4}-\d{2}$/.test(month)){
    setMsg('attendanceReportMsg', 'Please select a month.', false);
    return Promise.resolve();
  }
  setMsg('attendanceReportMsg', '', true);
  return api('/api/reports/attendance?month=' + encodeURIComponent(month))
    .then(function(r){
      var box = $('attendanceReportTable');
      if(!r.ok){
        box.textContent = 'Could not load the attendance report: ' +
          (r.data.error || r.status);
        return;
      }
      attendanceReportCache = r.data;
      var rows = r.data.employees || [];
      box.innerHTML = rows.length ?
        '<table><tr><th>Employee</th><th>Present Days</th><th>Late</th>' +
        '<th>Leave Days</th><th>Absent</th><th>Expected Days</th></tr>' +
        rows.map(function(u){
          return '<tr><td>' + empLink(u.user_id, u.name) + '</td><td>' +
            u.present_days + '</td><td>' + u.late_days + '</td><td>' +
            u.leave_days + '</td><td>' + u.absent_days + '</td><td>' +
            u.expected_days + '</td></tr>';
        }).join('') + '</table>' +
        '<p class="muted" style="margin-top:10px">' + fmtDate(r.data.from) +
        ' to ' + fmtDate(r.data.to) + '. ' + esc(r.data.note || '') + '</p>'
        : 'No employees this month.';
      bindEmpLinks();
    }).catch(function(){
      $('attendanceReportTable').textContent = 'Could not load the attendance report.';
    });
}
function downloadReportCsv(path, filename, msgId){
  setMsg(msgId, 'Preparing CSV...', true);
  var headers = {};
  if(token) headers['Authorization'] = 'Bearer ' + token;
  return fetch(path, {headers: headers}).then(function(r){
    if(!r.ok) throw new Error('status ' + r.status);
    return r.blob();
  }).then(function(blob){
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function(){ URL.revokeObjectURL(a.href); }, 1000);
    setMsg(msgId, 'CSV downloaded.', true);
  }).catch(function(){
    setMsg(msgId, 'CSV download failed. Please try again.', false);
  });
}
Array.prototype.forEach.call(
  document.querySelectorAll('#reportPresets [data-preset]'), function(b){
    b.onclick = function(){
      setReportPreset(b.getAttribute('data-preset'));
      if(reportPreset !== 'custom') loadReports();
    };
  });
$('reportFrom').addEventListener('change', function(){ setReportPreset('custom'); });
$('reportTo').addEventListener('change', function(){ setReportPreset('custom'); });
$('reportRunBtn').onclick = loadReports;
$('reportHoursCsvBtn').onclick = function(){
  var range = reportRange();
  if(!range){ setMsg('reportMsg', 'Please choose a valid date range.', false); return; }
  downloadReportCsv('/api/reports/summary?format=csv&from=' + range.from +
    '&to=' + range.to,
    'hours-report-' + range.from + '-to-' + range.to + '.csv', 'reportMsg');
};
$('reportProductivityCsvBtn').onclick = function(){
  var range = reportRange();
  if(!range){ setMsg('reportMsg', 'Please choose a valid date range.', false); return; }
  downloadReportCsv('/api/reports/productivity?format=csv&from=' + range.from +
    '&to=' + range.to,
    'productivity-report-' + range.from + '-to-' + range.to + '.csv',
    'reportMsg');
};
$('attendanceReportBtn').onclick = loadAttendanceReport;
$('attendanceMonth').addEventListener('change', loadAttendanceReport);
$('attendanceCsvBtn').onclick = function(){
  var month = $('attendanceMonth').value;
  if(!/^\d{4}-\d{2}$/.test(month)){
    setMsg('attendanceReportMsg', 'Please select a month.', false); return;
  }
  downloadReportCsv('/api/reports/attendance?format=csv&month=' + month,
    'attendance-report-' + month + '.csv', 'attendanceReportMsg');
};


/* Payroll (owner/admin only) */
var payrollRatesCache = [];
var payrollReportCache = null;
var DUMMY_RATES = {'ali@dm.demo':800, 'sara@dm.demo':600, 'bilal@dm.demo':650,
                   'fatima@dm.demo':550, 'usman@dm.demo':500};

function payrollDefaultDates(){
  var now = new Date();
  if(!$('payrollMonth').value)
    $('payrollMonth').value = now.getFullYear() + '-' + pad(now.getMonth()+1);
  if(!$('payrollFrom').value)
    $('payrollFrom').value = isoDate(new Date(now.getFullYear(), now.getMonth(), 1));
  if(!$('payrollTo').value) $('payrollTo').value = isoDate(now);
}
function loadPayroll(){
  payrollDefaultDates();
  return loadPayrollRates().then(loadPayrollReport);
}
function loadPayrollRates(){
  return api('/api/payroll/rates').then(function(r){
    var box = $('payrollRatesTable');
    if(!r.ok){ box.textContent = 'Could not load rates: ' + (r.data.error || r.status); return; }
    payrollRatesCache = r.data.rates || [];
    if(!payrollRatesCache.length){ box.textContent = 'No employees yet.'; return; }
    var html = '<table><tr><th>Employee</th><th>Role</th><th>Hourly Rate</th><th>Currency</th></tr>';
    payrollRatesCache.forEach(function(u){
      html += '<tr><td><span class="emp"><span class="avatar">' +
        esc(initials(u.name)) +
        '</span>' + empLink(u.user_id, u.name) + '</span><div class="muted">' + esc(u.email) + '</div></td>' +
        '<td><span class="badge ' + esc(u.role) + '">' + esc(u.role) + '</span></td>' +
        '<td><input class="rate-input" type="number" min="0" step="0.01" data-rate-user="' + u.user_id +
        '" value="' + esc(u.hourly_rate == null ? 0 : u.hourly_rate) + '"></td>' +
        '<td><input class="currency-input" type="text" maxlength="3" data-currency-user="' + u.user_id +
        '" value="' + esc(u.currency || 'PKR') + '"></td></tr>';
    });
    box.innerHTML = html + '</table>';
    bindEmpLinks();
  }).catch(function(){ $('payrollRatesTable').textContent = 'Could not load rates.'; });
}
function collectPayrollRates(){
  return payrollRatesCache.map(function(u){
    var rateEl = document.querySelector('[data-rate-user="' + u.user_id + '"]');
    var curEl = document.querySelector('[data-currency-user="' + u.user_id + '"]');
    return {user_id: u.user_id,
            hourly_rate: rateEl ? parseFloat(rateEl.value || '0') : 0,
            currency: curEl ? (curEl.value.trim().toUpperCase() || 'PKR') : 'PKR'};
  });
}
function savePayrollRates(){
  var rates = collectPayrollRates();
  for(var i = 0; i < rates.length; i++){
    if(isNaN(rates[i].hourly_rate) || rates[i].hourly_rate < 0){
      setMsg('payrollRatesMsg', 'Please enter a valid rate — it cannot be negative.', false);
      return Promise.resolve();
    }
    if(!/^[A-Z]{3}$/.test(rates[i].currency)){
      setMsg('payrollRatesMsg', 'Enter a 3-letter currency, e.g. PKR or USD.', false);
      return Promise.resolve();
    }
  }
  $('payrollSaveRatesBtn').disabled = true;
  setMsg('payrollRatesMsg', 'Saving rates...', true);
  return api('/api/payroll/rates', {method:'POST', body:{rates:rates}}).then(function(r){
    $('payrollSaveRatesBtn').disabled = false;
    if(!r.ok){ setMsg('payrollRatesMsg', 'Error: ' + (r.data.error || r.status), false); return; }
    setMsg('payrollRatesMsg', 'Rates saved. The report has been refreshed.', true);
    return loadPayrollRates().then(loadPayrollReport);
  }).catch(function(){
    $('payrollSaveRatesBtn').disabled = false;
    setMsg('payrollRatesMsg', 'Could not reach the server. Please try again.', false);
  });
}
function loadPayrollReport(){
  payrollDefaultDates();
  var from = $('payrollFrom').value, to = $('payrollTo').value;
  if(!from || !to || to < from){
    setMsg('payrollMsg', 'Please choose a valid date range — To cannot be before From.', false);
    return Promise.resolve();
  }
  setMsg('payrollMsg', '', true);
  return api('/api/payroll?from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to))
    .then(function(r){
      var box = $('payrollReportTable');
      if(!r.ok){ box.textContent = 'Could not load the payroll report: ' + (r.data.error || r.status); return; }
      payrollReportCache = r.data;
      var rows = r.data.rows || [];
      if(!rows.length){ box.textContent = 'No employees in this range.'; return; }
      var html = '<table><tr><th>Employee</th><th>Approved Hours</th><th>Rate</th><th>Payable Amount</th></tr>';
      rows.forEach(function(u){
        html += '<tr><td>' + empLink(u.user_id, u.name) + '<div class="muted">' + esc(u.email) + '</div></td>' +
          '<td class="num">' + Number(u.hours || 0).toFixed(2) + 'h</td>' +
          '<td class="num">' + fmtMoney(u.hourly_rate, u.currency) + '/hour</td>' +
          '<td class="num amount">' + fmtMoney(u.amount, u.currency) + '</td></tr>';
      });
      (r.data.totals || []).forEach(function(t){
        html += '<tr class="total-row"><td>Total (' + esc(t.currency) + ')</td>' +
          '<td class="num">' + Number(t.hours || 0).toFixed(2) + 'h</td><td></td>' +
          '<td class="num">' + fmtMoney(t.amount, t.currency) + '</td></tr>';
      });
      box.innerHTML = html + '</table>' +
        '<p class="muted" style="margin-top:10px">Range: ' + fmtDate(r.data.from) + ' to ' +
        fmtDate(r.data.to) + '. If the rate is 0, the amount will be 0 — set the rates first.</p>';
      bindEmpLinks();
    }).catch(function(){ $('payrollReportTable').textContent = 'Could not load the payroll report.'; });
}
function downloadPayrollCsv(){
  if(!payrollReportCache || !(payrollReportCache.rows || []).length){
    setMsg('payrollMsg', 'Run the report first, then download the CSV.', false); return;
  }
  function cell(v){
    var s = String(v == null ? '' : v);
    return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }
  var lines = [['Employee','Email','Role','From','To','Approved Hours','Hourly Rate','Currency','Amount'].join(',')];
  payrollReportCache.rows.forEach(function(u){
    lines.push([u.name, u.email, u.role, payrollReportCache.from, payrollReportCache.to,
                Number(u.hours || 0).toFixed(2), Number(u.hourly_rate || 0).toFixed(2),
                u.currency || 'PKR', Number(u.amount || 0).toFixed(2)].map(cell).join(','));
  });
  (payrollReportCache.totals || []).forEach(function(t){
    lines.push(['TOTAL', '', '', payrollReportCache.from, payrollReportCache.to,
                Number(t.hours || 0).toFixed(2), '', t.currency,
                Number(t.amount || 0).toFixed(2)].map(cell).join(','));
  });
  var blob = new Blob(['\ufeff' + lines.join('\r\n')], {type:'text/csv;charset=utf-8'});
  var a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'payroll-' + payrollReportCache.from + '-to-' + payrollReportCache.to + '.csv';
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(function(){ URL.revokeObjectURL(a.href); }, 1000);
  setMsg('payrollMsg', 'CSV downloaded.', true);
}
$('payrollSaveRatesBtn').onclick = savePayrollRates;
$('payrollDummyRatesBtn').onclick = function(){
  var filled = 0;
  payrollRatesCache.forEach(function(u){
    var rate = DUMMY_RATES[String(u.email || '').toLowerCase()];
    if(rate == null) return;
    var rateEl = document.querySelector('[data-rate-user="' + u.user_id + '"]');
    var curEl = document.querySelector('[data-currency-user="' + u.user_id + '"]');
    if(rateEl){ rateEl.value = rate; filled++; }
    if(curEl) curEl.value = 'PKR';
  });
  if(!filled){
    setMsg('payrollRatesMsg', 'Dummy employees not found — enter the rates manually and save.', false);
    return;
  }
  setMsg('payrollRatesMsg', filled + ' dummy rates filled in, saving...', true);
  savePayrollRates();
};
$('payrollReportBtn').onclick = loadPayrollReport;
$('payrollCsvBtn').onclick = downloadPayrollCsv;
$('payrollMonth').onchange = function(){
  var v = $('payrollMonth').value;
  if(!/^\d{4}-\d{2}$/.test(v)) return;
  var y = parseInt(v.slice(0,4), 10), m = parseInt(v.slice(5,7), 10);
  $('payrollFrom').value = isoDate(new Date(y, m - 1, 1));
  $('payrollTo').value = isoDate(new Date(y, m, 0));
  loadPayrollReport();
};

/* Timer */
var timerInt = null;
function timerStartStamp(){ return parseInt(localStorage.getItem('dm_timer_start') || '0', 10); }
function tick(){
  var start = timerStartStamp();
  if(!start){ $('timerClock').textContent = '00:00:00'; return; }
  var sec = Math.max(0, Math.floor((Date.now() - start) / 1000));
  $('timerClock').textContent = pad(Math.floor(sec/3600)) + ':' +
    pad(Math.floor(sec/60) % 60) + ':' + pad(sec % 60);
}
function setTimerUI(running){
  $('timerStart').disabled = running;
  $('timerStop').disabled = !running;
  $('timerStateText').textContent = running ? 'Timer is running...' : 'Timer is stopped';
  $('timerState').classList.toggle('on', running);
  clearInterval(timerInt);
  if(running){ tick(); timerInt = setInterval(tick, 1000); }
  else $('timerClock').textContent = '00:00:00';
}
function restoreTimer(){ setTimerUI(!!timerStartStamp()); }

/* Events */
$('loginBtn').onclick = function(){
  var email = $('loginEmail').value.trim(), pw = $('loginPassword').value;
  if(!email || !pw){ setMsg('loginMsg', 'Please enter both email and password.', false); return; }
  $('loginBtn').disabled = true;
  setMsg('loginMsg', 'Signing in...', true);
  api('/api/login', {method:'POST', body:{email:email, password:pw}}).then(function(r){
    $('loginBtn').disabled = false;
    if(!r.ok){ setMsg('loginMsg', 'Login failed: ' + (r.data.error || r.status), false); return; }
    token = r.data.token; me = r.data.user;
    localStorage.setItem('dm_token', token);
    localStorage.setItem('dm_user', JSON.stringify(me));
    setMsg('loginMsg', '', true);
    showApp();
  }).catch(function(){
    $('loginBtn').disabled = false;
    setMsg('loginMsg', 'Could not reach the server. Please try again.', false);
  });
};
$('loginPassword').addEventListener('keydown', function(e){ if(e.key === 'Enter') $('loginBtn').click(); });
$('logoutBtn').onclick = logout;
$('refreshBtn').onclick = loadAll;

$('timerStart').onclick = function(){
  var pid = $('timerProject').value;
  api('/api/time/start', {method:'POST', body:{
      project_id: pid ? parseInt(pid, 10) : null,
      task: $('timerTask').value.trim() || null}})
    .then(function(r){
      if(r.ok || r.status === 409){
        if(!timerStartStamp()) localStorage.setItem('dm_timer_start', String(Date.now()));
        setTimerUI(true);
        setMsg('timerMsg', r.ok ? 'Timer started.' : 'Timer was already running.', true);
      } else setMsg('timerMsg', 'Error: ' + (r.data.error || r.status), false);
    }).catch(function(){ setMsg('timerMsg', 'Could not reach the server.', false); });
};
$('timerStop').onclick = function(){
  api('/api/time/stop', {method:'POST', body:{}}).then(function(r){
    localStorage.removeItem('dm_timer_start');
    setTimerUI(false);
    if(r.ok){
      setMsg('timerMsg', 'Timer stopped. Worked: ' + fmtHours(r.data.duration_seconds || 0), true);
      loadMyDashboard();
    } else setMsg('timerMsg', 'Error: ' + (r.data.error || r.status), false);
  }).catch(function(){ setMsg('timerMsg', 'Could not reach the server.', false); });
};

$('manualBtn').onclick = function(){
  var date = $('manualDate').value, st = $('manualStart').value, en = $('manualEnd').value;
  if(!date || !st || !en){ setMsg('manualMsg', 'Please enter both date and time.', false); return; }
  if(en <= st){ setMsg('manualMsg', 'End time must be after the start time.', false); return; }
  var pid = $('manualProject').value;
  api('/api/time/manual', {method:'POST', body:{
      project_id: pid ? parseInt(pid, 10) : null,
      started_at: date + 'T' + st + ':00+05:00',
      ended_at: date + 'T' + en + ':00+05:00',
      note: $('manualNote').value.trim() || null}})
    .then(function(r){
      if(r.ok){
        setMsg('manualMsg', 'Entry submitted, awaiting manager approval.', true);
        loadApprovals();
      } else setMsg('manualMsg', 'Error: ' + (r.data.error || r.status), false);
    }).catch(function(){ setMsg('manualMsg', 'Could not reach the server.', false); });
};

$('clockInBtn').onclick = function(){
  api('/api/attendance/clock-in', {method:'POST', body:{}}).then(function(r){
    setMsg('attMsg', r.ok ? 'Clocked in.' : 'Error: ' + (r.data.error || r.status), r.ok);
    if(r.ok) loadAttendance();
  });
};
$('clockOutBtn').onclick = function(){
  api('/api/attendance/clock-out', {method:'POST', body:{}}).then(function(r){
    setMsg('attMsg', r.ok ? 'Clocked out.' : 'Error: ' + (r.data.error || r.status), r.ok);
    if(r.ok) loadAttendance();
  });
};

$('addProjectBtn').onclick = function(){
  var name = $('npName').value.trim();
  if(!name){ setMsg('npMsg', 'Please enter a project name.', false); return; }
  api('/api/projects', {method:'POST', body:{name:name, client_name:$('npClient').value.trim() || null}})
    .then(function(r){
      if(r.ok){ $('npName').value = ''; $('npClient').value = '';
        setMsg('npMsg', 'Project created.', true); loadProjects(); }
      else setMsg('npMsg', 'Error: ' + (r.data.error || r.status), false);
    });
};
$('addUserBtn').onclick = function(){
  var name = $('nuName').value.trim(), email = $('nuEmail').value.trim(), pw = $('nuPassword').value;
  if(!name || !email || pw.length < 6){
    setMsg('nuMsg', 'Please enter a name, email and a password of at least 6 characters.', false); return; }
  api('/api/users', {method:'POST', body:{name:name, email:email, password:pw, role:$('nuRole').value}})
    .then(function(r){
      if(r.ok){ $('nuName').value = ''; $('nuEmail').value = ''; $('nuPassword').value = '';
        setMsg('nuMsg', 'Employee created. Please share the password with them.', true); loadEmployees(); }
      else setMsg('nuMsg', 'Error: ' + (r.data.error || r.status), false);
    });
};

/* Boot */
if(token && me){
  api('/api/me').then(function(r){
    if(r.ok){ me = r.data.user; localStorage.setItem('dm_user', JSON.stringify(me)); showApp(); }
    else showLogin();
  }).catch(function(){ showApp(); });
} else showLogin();
</script>
</body>
</html>
'''

DEMO_HTML = """<!DOCTYPE html><html lang="en" dir="ltr" translate="no"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="google" content="notranslate">
<title>DM Demo Data</title>
<style>html,body{direction:ltr;text-align:left}
body{font-family:"Segoe UI",system-ui,-apple-system,Arial,sans-serif;background:#f3f6f8;color:#16232e;
display:flex;justify-content:center;padding:24px;margin:0}.card{background:#ffffff;
border:1px solid #e2e8f0;box-shadow:0 1px 2px rgba(14,42,63,.05),0 4px 16px rgba(14,42,63,.04);
padding:28px;border-radius:16px;max-width:520px;width:100%}
h2{margin:0 0 8px;font-size:20px}
label{display:block;margin:12px 0 5px;font-size:13px;font-weight:550;color:#64748b}
input{width:100%;box-sizing:border-box;padding:11px 12px;border-radius:10px;
border:1px solid #e2e8f0;background:#fff;color:#16232e;font-size:14px}
button{width:100%;padding:13px;margin-top:18px;border:none;border-radius:10px;
background:#0e9f8a;color:#fff;font-weight:700;font-size:15px;cursor:pointer}
button:hover{background:#0b7c6c}
#msg{margin-top:14px;white-space:pre-wrap;font-size:14px}</style></head>
<body><div class="card"><h2>DM — Dummy Employees + Demo Data</h2>
<p>Enter your owner login. This will create 5 dummy employees, 2 projects
and today's time entries. Dummy password: <b>demo1234</b></p>
<label>Owner Email</label><input id="email" value="kosane.hyder@gmail.com">
<label>Owner Password</label><input id="password" type="password">
<button id="btn">Create Dummy Data</button><div id="msg"></div></div>
<script>
var EMP=[["Ali Raza","ali@dm.demo","manager"],["Sara Khan","sara@dm.demo","employee"],
["Bilal Ahmed","bilal@dm.demo","employee"],["Fatima Noor","fatima@dm.demo","employee"],
["Usman Tariq","usman@dm.demo","employee"]];
document.getElementById('btn').onclick=async function(){
var msg=document.getElementById('msg'),btn=document.getElementById('btn');
btn.disabled=true;msg.textContent='Signing in...';
try{
var r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({email:document.getElementById('email').value,
password:document.getElementById('password').value})});
var d=await r.json();
if(!r.ok){msg.textContent='Login failed: '+(d.error||r.status);btn.disabled=false;return;}
var H={'Content-Type':'application/json','Authorization':'Bearer '+d.token};
var out='Logged in.\\n';
for(var i=0;i<EMP.length;i++){
 var rr=await fetch('/api/users',{method:'POST',headers:H,
 body:JSON.stringify({name:EMP[i][0],email:EMP[i][1],role:EMP[i][2],password:'demo1234'})});
 out+=EMP[i][0]+' ('+EMP[i][1]+') : '+(rr.ok?'created':'already exists or failed')+'\\n';}
var projects=['Website Design','Mobile App'];
for(var j=0;j<projects.length;j++){
 var rp=await fetch('/api/projects',{method:'POST',headers:H,
 body:JSON.stringify({name:projects[j],client_name:'Demo Client'})});
 out+='Project '+projects[j]+' : '+(rp.ok?'created':'failed')+'\\n';}
msg.textContent=out+'\\nDone! Dummy employee password: demo1234';
}catch(e){msg.textContent='Could not reach the server. Please try again.';btn.disabled=false;}
};
</script></body></html>"""

SETUP_HTML = """<!DOCTYPE html><html lang="en" dir="ltr" translate="no"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="google" content="notranslate">
<title>DM Owner Setup</title>
<style>html,body{direction:ltr;text-align:left}
body{font-family:"Segoe UI",system-ui,-apple-system,Arial,sans-serif;background:#f3f6f8;color:#16232e;
display:flex;justify-content:center;padding:24px;margin:0}.card{background:#ffffff;
border:1px solid #e2e8f0;box-shadow:0 1px 2px rgba(14,42,63,.05),0 4px 16px rgba(14,42,63,.04);
padding:28px;border-radius:16px;max-width:420px;width:100%}
h2{margin:0 0 8px;font-size:20px}
label{display:block;margin:12px 0 5px;font-size:13px;font-weight:550;color:#64748b}
input{width:100%;box-sizing:border-box;padding:11px 12px;border-radius:10px;
border:1px solid #e2e8f0;background:#fff;color:#16232e;font-size:14px}
button{width:100%;padding:13px;margin-top:18px;border:none;border-radius:10px;
background:#0e9f8a;color:#fff;font-weight:700;font-size:15px;cursor:pointer}
button:hover{background:#0b7c6c}
#msg{margin-top:14px}</style></head><body><div class="card">
<h2>DM — Owner Account Setup</h2>
<p>Enter your password to create the account.</p>
<label>Company</label><input id="company" value="DM">
<label>Name</label><input id="name" value="Kosane">
<label>Email</label><input id="email" value="kosane.hyder@gmail.com">
<label>Password (at least 8 characters)</label>
<input id="password" type="password" autocomplete="new-password">
<button id="btn">Create Account</button><div id="msg"></div></div>
<script>
document.getElementById('btn').onclick=async function(){
var msg=document.getElementById('msg'),btn=document.getElementById('btn');
var pw=document.getElementById('password').value;
if(pw.length<8){msg.textContent='Password must be at least 8 characters.';return;}
btn.disabled=true;msg.textContent='Creating account, please wait...';
try{var r=await fetch('/api/setup',{method:'POST',
headers:{'Content-Type':'application/json'},
body:JSON.stringify({company:document.getElementById('company').value,
name:document.getElementById('name').value,
email:document.getElementById('email').value,password:pw})});
var d=await r.json();
if(r.ok){msg.textContent='Done! Your owner account has been created.';}
else{msg.textContent='Error: '+(d.error||r.status);btn.disabled=false;}
}catch(e){msg.textContent='Could not reach the server. Please try again.';btn.disabled=false;}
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


# ---------- screenshot images (stored in DB, no extra service) ----------
# Tracker sends a small JPEG as base64 (~<=200KB). Neon free tier is 1GB,
# so cap each image and keep only the latest SHOTS_KEEP_PER_USER per user.
MAX_IMAGE_B64_CHARS = 300000          # ~225KB decoded
SHOTS_KEEP_PER_USER = 200
_shot_schema_ready = False


def ensure_screenshot_schema(db):
    """Self-migration: add image columns if missing (no manual step)."""
    global _shot_schema_ready
    if _shot_schema_ready:
        return
    for col, ddl in (
            ("image_data", "TEXT"),
            ("blurred", "BOOLEAN NOT NULL DEFAULT FALSE"),
            ("project", "TEXT"),
            ("task", "TEXT")):
        db.execute("ALTER TABLE screenshots ADD COLUMN IF NOT EXISTS %s %s"
                   % (col, ddl))
    _shot_schema_ready = True


def clean_image_b64(value):
    """Accept raw base64 or a data: URI; return clean base64 or None."""
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if s.startswith("data:"):
        s = s.split(",", 1)[-1]
    s = "".join(s.split())
    if not s or len(s) > MAX_IMAGE_B64_CHARS:
        return None
    if not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", s):
        return None
    return s


def store_screenshot(db, user_id, ev):
    """Insert one screenshot event (image optional); prune old ones."""
    ensure_screenshot_schema(db)
    image = clean_image_b64(ev.get("image_base64") or ev.get("image_data"))
    activity = ev.get("activity_percent")
    try:
        activity = max(0, min(100, int(activity))) if activity is not None else None
    except (TypeError, ValueError):
        activity = None
    row = db.query_one(
        "INSERT INTO screenshots (user_id, time_entry_id, image_url,"
        " activity_percent, taken_at, image_data, blurred, project, task)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (user_id, ev.get("time_entry_id"),
         ev.get("image_url") or ev.get("file") or "",
         activity,
         services.parse_iso(ev.get("taken_at")) or datetime.now(timezone.utc),
         image, bool(ev.get("blurred")),
         (ev.get("project") or None), (ev.get("task") or None)))
    # Free-tier guard: keep only the latest N screenshots per employee.
    db.execute(
        "DELETE FROM screenshots WHERE user_id=%s AND id NOT IN"
        " (SELECT id FROM screenshots WHERE user_id=%s"
        "  ORDER BY taken_at DESC, id DESC LIMIT %s)",
        (user_id, user_id, SHOTS_KEEP_PER_USER))
    return row["id"] if row else None


# ---------- payroll (owner/admin only) ----------
_payroll_schema_ready = False


def ensure_payroll_schema(db):
    """Self-migration: hourly_rate/currency columns if missing."""
    global _payroll_schema_ready
    if _payroll_schema_ready:
        return
    db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS hourly_rate"
               " NUMERIC(10,2) DEFAULT 0")
    db.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS currency"
               " TEXT NOT NULL DEFAULT 'PKR'")
    _payroll_schema_ready = True


def clean_rate(value):
    """Hourly rate -> float >= 0 (max 1,000,000), or None if invalid."""
    try:
        rate = float(value)
    except (TypeError, ValueError):
        return None
    if rate < 0 or rate > 1000000:
        return None
    return round(rate, 2)


def clean_currency(value):
    """Currency label -> 3-letter uppercase code, default PKR, or None."""
    if value is None or str(value).strip() == "":
        return "PKR"
    cur = str(value).strip().upper()
    return cur if re.fullmatch(r"[A-Z]{3}", cur) else None


def parse_payroll_range(q):
    """?from&to -> (from_date, to_date) or (None, error_message).
    Default: current month's 1st to today. Max range 366 days."""
    today = date.today()
    raw_from = q.get("from") or today.replace(day=1).isoformat()
    raw_to = q.get("to") or today.isoformat()
    try:
        d_from = date.fromisoformat(raw_from)
        d_to = date.fromisoformat(raw_to)
    except ValueError:
        return None, "Enter from/to dates in YYYY-MM-DD format"
    if d_to < d_from:
        return None, "To date cannot be before From date"
    if (d_to - d_from).days > 366:
        return None, "Date range is too large (maximum 366 days)"
    return (d_from, d_to), None


def payroll_report(db, company_id, d_from, d_to):
    """Approved hours x hourly rate per employee + totals by currency."""
    ensure_payroll_schema(db)
    rows = db.query(
        "SELECT u.id AS user_id, u.name, u.email, u.role,"
        " COALESCE(u.hourly_rate, 0) AS hourly_rate,"
        " COALESCE(u.currency, 'PKR') AS currency,"
        " COALESCE(SUM(te.duration_seconds), 0) AS seconds,"
        " COUNT(te.id) AS entries"
        " FROM users u"
        " LEFT JOIN time_entries te ON te.user_id = u.id"
        "   AND te.approval_status = 'approved'"
        "   AND te.duration_seconds IS NOT NULL"
        "   AND te.started_at >= %s"
        "   AND te.started_at < (%s::date + INTERVAL '1 day')"
        " WHERE u.company_id = %s AND u.is_active = TRUE"
        " GROUP BY u.id, u.name, u.email, u.role, u.hourly_rate, u.currency"
        " ORDER BY u.name",
        (d_from.isoformat(), d_to.isoformat(), company_id))
    out, totals = [], {}
    for r in rows:
        seconds = int(float(r.get("seconds") or 0))
        rate = float(r.get("hourly_rate") or 0)
        currency = clean_currency(r.get("currency")) or "PKR"
        hours = seconds / 3600.0
        amount = round(hours * rate, 2)
        out.append({
            "user_id": r["user_id"], "name": r["name"], "email": r["email"],
            "role": r["role"], "seconds": seconds,
            "hours": round(hours, 2), "entries": int(r.get("entries") or 0),
            "hourly_rate": round(rate, 2), "currency": currency,
            "amount": amount})
        t = totals.setdefault(currency, {"currency": currency, "seconds": 0,
                                         "amount": 0.0})
        t["seconds"] += seconds
        t["amount"] = round(t["amount"] + amount, 2)
    total_list = [{"currency": t["currency"], "seconds": t["seconds"],
                   "hours": round(t["seconds"] / 3600.0, 2),
                   "amount": t["amount"]}
                  for t in sorted(totals.values(), key=lambda x: x["currency"])]
    return {"from": d_from.isoformat(), "to": d_to.isoformat(),
            "rows": out, "totals": total_list}


# ---------- leave requests ----------
LEAVE_TYPES = ("sick", "casual", "annual", "other")
LEAVE_STATUSES = ("pending", "approved", "rejected")
LEAVE_MAX_DAYS = 180
_leave_schema_ready = False


def ensure_leave_schema(db):
    """Self-migration: leave_requests table/columns if missing.

    The table already exists on Neon (id, user_id, start_date, end_date,
    reason, status, created_at); only the newer columns are added.
    """
    global _leave_schema_ready
    if _leave_schema_ready:
        return
    db.execute(
        "CREATE TABLE IF NOT EXISTS leave_requests ("
        " id SERIAL PRIMARY KEY,"
        " user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,"
        " start_date DATE NOT NULL,"
        " end_date DATE NOT NULL,"
        " leave_type TEXT NOT NULL DEFAULT 'casual',"
        " reason TEXT,"
        " status TEXT NOT NULL DEFAULT 'pending'"
        " CHECK (status IN ('pending','approved','rejected')),"
        " decided_by INTEGER REFERENCES users(id) ON DELETE SET NULL,"
        " decision_note TEXT,"
        " decided_at TIMESTAMPTZ,"
        " created_at TIMESTAMPTZ NOT NULL DEFAULT now())")
    for col, ddl in (
            ("leave_type", "TEXT NOT NULL DEFAULT 'casual'"),
            ("decided_by", "INTEGER REFERENCES users(id) ON DELETE SET NULL"),
            ("decision_note", "TEXT"),
            ("decided_at", "TIMESTAMPTZ")):
        db.execute("ALTER TABLE leave_requests ADD COLUMN IF NOT EXISTS %s %s"
                   % (col, ddl))
    _leave_schema_ready = True


def _as_date(value):
    """date/datetime/'YYYY-MM-DD...' -> date, or None if unparsable."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def leave_row_out(row):
    """Leave row with ISO dates + inclusive day count for the API."""
    out = dict(row)
    start, end = _as_date(row.get("start_date")), _as_date(row.get("end_date"))
    if start:
        out["start_date"] = start.isoformat()
    if end:
        out["end_date"] = end.isoformat()
    out["days"] = (end - start).days + 1 if start and end else None
    return out


# ---------- employee detail (click employee -> poori detail) ----------
def parse_detail_range(q):
    """?month=YYYY-MM (default is mahina) ya ?from&to ->
    ((from_date, to_date, month_label), None) or (None, error)."""
    if q.get("from") or q.get("to"):
        rng, err = parse_payroll_range(q)
        if err:
            return None, err
        return (rng[0], rng[1], rng[0].strftime("%Y-%m")), None
    raw = (q.get("month") or date.today().strftime("%Y-%m")).strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})", raw)
    if not m:
        return None, "Enter the month in YYYY-MM format"
    year, month = int(m.group(1)), int(m.group(2))
    try:
        d_from = date(year, month, 1)
    except ValueError:
        return None, "Enter the month in YYYY-MM format"
    d_to = (date(year + (month == 12), month % 12 + 1, 1)
            - timedelta(days=1))
    return (d_from, d_to, raw), None


def _overlap_days(start, end, lo, hi):
    """Inclusive days of [start,end] jo [lo,hi] ke andar aate hain."""
    a, b = max(start, lo), min(end, hi)
    return max(0, (b - a).days + 1)


def employee_detail(db, company_id, viewer_role, target_id, d_from, d_to):
    """Ek employee ki poori detail ek mahine/range ke liye.

    Rate/raqam (pay) sirf owner/admin ke response mein jata hai —
    manager ko bhi nahi (payroll privacy rule). Employee doosre ki
    detail maange to caller pehle hi 403 de deta hai.
    Returns dict, ya None agar employee is company mein nahi."""
    admin = viewer_role in ADMIN_ROLES
    if admin:
        ensure_payroll_schema(db)
        emp = db.query_one(
            "SELECT id, name, email, role, is_active,"
            " COALESCE(hourly_rate, 0) AS hourly_rate,"
            " COALESCE(currency, 'PKR') AS currency"
            " FROM users WHERE id=%s AND company_id=%s",
            (target_id, company_id))
    else:
        emp = db.query_one(
            "SELECT id, name, email, role, is_active"
            " FROM users WHERE id=%s AND company_id=%s",
            (target_id, company_id))
    if not emp:
        return None

    entries = db.query(
        "SELECT te.id, te.project_id, p.name AS project_name,"
        " te.started_at, te.ended_at, te.duration_seconds,"
        " te.activity_percent, te.approval_status, te.is_manual, te.note"
        " FROM time_entries te"
        " LEFT JOIN projects p ON p.id = te.project_id"
        " WHERE te.user_id=%s AND te.started_at >= %s"
        " AND te.started_at < (%s::date + INTERVAL '1 day')"
        " ORDER BY te.started_at",
        (target_id, d_from.isoformat(), d_to.isoformat()))

    total_seconds = pending_seconds = 0
    approved_entries = pending_entries = 0
    daily = {}
    day = d_from
    while day <= d_to:
        daily[day.isoformat()] = 0
        day += timedelta(days=1)
    projects = {}
    activity_values = []
    for e in entries:
        secs = int(float(e.get("duration_seconds") or 0))
        if e.get("approval_status") == "approved":
            total_seconds += secs
            approved_entries += 1
            started = _as_date(e.get("started_at"))
            if started and started.isoformat() in daily:
                daily[started.isoformat()] += secs
            pname = e.get("project_name") or "Bina project"
            proj = projects.setdefault(
                pname, {"project_id": e.get("project_id"), "name": pname,
                        "seconds": 0, "entries": 0})
            proj["seconds"] += secs
            proj["entries"] += 1
            if e.get("activity_percent") is not None:
                try:
                    activity_values.append(float(e["activity_percent"]))
                except (TypeError, ValueError):
                    pass
        elif e.get("approval_status") == "pending":
            pending_seconds += secs
            pending_entries += 1
    daily_list = [{"date": d, "seconds": s, "hours": round(s / 3600.0, 2)}
                  for d, s in sorted(daily.items())]
    working_days = sum(1 for d in daily_list if d["seconds"] > 0)
    project_list = sorted(projects.values(),
                          key=lambda p: -p["seconds"])
    for p in project_list:
        p["hours"] = round(p["seconds"] / 3600.0, 2)

    attendance = db.query(
        "SELECT work_date, clock_in, clock_out, status FROM attendance"
        " WHERE user_id=%s AND work_date >= %s AND work_date <= %s"
        " ORDER BY work_date",
        (target_id, d_from.isoformat(), d_to.isoformat()))
    att_list, present_days = [], 0
    for a in attendance:
        wd = _as_date(a.get("work_date"))
        att_list.append({
            "work_date": wd.isoformat() if wd else str(a.get("work_date")),
            "clock_in": a.get("clock_in"), "clock_out": a.get("clock_out"),
            "status": a.get("status")})
        if a.get("clock_in") or a.get("status") in ("present", "late"):
            present_days += 1

    ensure_leave_schema(db)
    year_lo, year_hi = date(d_from.year, 1, 1), date(d_from.year, 12, 31)
    leave_rows = db.query(
        "SELECT lr.id, lr.user_id, lr.start_date, lr.end_date,"
        " lr.leave_type, lr.reason, lr.status, lr.decided_by,"
        " d.name AS decided_by_name, lr.decision_note, lr.decided_at,"
        " lr.created_at FROM leave_requests lr"
        " LEFT JOIN users d ON d.id = lr.decided_by"
        " WHERE lr.user_id=%s AND lr.end_date >= %s AND lr.start_date <= %s"
        " ORDER BY lr.start_date DESC, lr.id DESC LIMIT 200",
        (target_id, year_lo.isoformat(), year_hi.isoformat()))
    leave_list = []
    month_approved = year_approved = pending_days = pending_requests = 0
    for r in leave_rows:
        row = leave_row_out(r)
        start, end = _as_date(r.get("start_date")), _as_date(r.get("end_date"))
        if start and end:
            if r.get("status") == "approved":
                month_approved += _overlap_days(start, end, d_from, d_to)
                year_approved += _overlap_days(start, end, year_lo, year_hi)
            elif r.get("status") == "pending":
                pending_requests += 1
                pending_days += _overlap_days(start, end, year_lo, year_hi)
        leave_list.append(row)

    ensure_screenshot_schema(db)
    shots = db.query(
        "SELECT s.id, s.user_id, s.taken_at, s.activity_percent,"
        " s.blurred, s.project, s.task, s.image_data AS image_base64"
        " FROM screenshots s WHERE s.user_id=%s"
        " ORDER BY s.taken_at DESC, s.id DESC LIMIT 12",
        (target_id,))
    shot_activity = []
    for s in shots:
        s["name"] = emp["name"]
        if s.get("activity_percent") is not None:
            try:
                shot_activity.append(float(s["activity_percent"]))
            except (TypeError, ValueError):
                pass

    # Activity / productivity — data ho tabhi, warna None (UI chhupa dega)
    app_rows = db.query(
        "SELECT app_name, seconds_used, productivity, recorded_at"
        " FROM app_usage WHERE user_id=%s AND recorded_at >= %s"
        " AND recorded_at < (%s::date + INTERVAL '1 day')"
        " ORDER BY recorded_at",
        (target_id, d_from.isoformat(), d_to.isoformat()))
    activity = None
    avg_activity = None
    values = activity_values or shot_activity
    if values:
        avg_activity = round(sum(values) / len(values), 1)
    if app_rows or avg_activity is not None:
        apps = {}
        app_total = productive = labelled = 0
        for a in app_rows:
            secs = int(float(a.get("seconds_used") or 0))
            app_total += secs
            name = a.get("app_name") or "Unknown"
            apps[name] = apps.get(name, 0) + secs
            # Tracker label nahi bhejta — naam se andaza (classify_app)
            label = classify_app(name, a.get("productivity"))
            labelled += secs
            if label == "productive":
                productive += secs
        activity = {
            "avg_activity_percent": avg_activity,
            "app_seconds": app_total,
            "productive_percent": (round(productive * 100.0 / labelled, 1)
                                   if labelled else None),
            "top_apps": [{"app_name": n, "seconds": s,
                          "hours": round(s / 3600.0, 2)}
                         for n, s in sorted(apps.items(),
                                            key=lambda kv: -kv[1])[:5]],
        }

    hours = total_seconds / 3600.0
    out = {
        "employee": {k: emp.get(k) for k in
                     ("id", "name", "email", "role", "is_active")},
        "from": d_from.isoformat(), "to": d_to.isoformat(),
        "summary": {
            "total_seconds": total_seconds, "total_hours": round(hours, 2),
            "approved_entries": approved_entries,
            "pending_seconds": pending_seconds,
            "pending_hours": round(pending_seconds / 3600.0, 2),
            "pending_entries": pending_entries,
            "working_days": working_days,
            "avg_hours_per_working_day": (
                round(hours / working_days, 2) if working_days else 0),
            "present_days": present_days,
        },
        "daily": daily_list,
        "projects": project_list,
        "attendance": att_list,
        "leave": {
            "month_approved_days": month_approved,
            "year_approved_days": year_approved,
            "pending_requests": pending_requests,
            "pending_days": pending_days,
            "requests": leave_list,
        },
        "screenshots": shots,
        "activity": activity,
    }
    if admin:
        rate = float(emp.get("hourly_rate") or 0)
        out["pay"] = {
            "hourly_rate": round(rate, 2),
            "currency": clean_currency(emp.get("currency")) or "PKR",
            "rate_set": rate > 0,
            "hours": round(hours, 2),
            "amount": round(hours * rate, 2),
        }
    return out



# ---------- reports: hours / productivity / attendance ----------
# Productivity classification app ke naam se ANDAZA hai (tracker label
# nahi bhejta). List saaf rakhi hai taake client ko samjhaya ja sake:
# kaam wali apps = productive, social/video/games = unproductive,
# browser waghera = neutral (browser mein kaam bhi ho sakta hai).
PRODUCTIVE_APP_KEYWORDS = (
    "visual studio", "vscode", "code", "figma", "photoshop",
    "illustrator", "premiere", "after effects", "indesign", "excel",
    "word", "powerpoint", "sheets", "docs", "slides", "notion",
    "jira", "trello", "asana", "slack", "teams", "zoom", "meet",
    "outlook", "gmail", "terminal", "powershell", "git", "postman",
    "android studio", "xcode", "blender", "autocad", "pycharm",
    "intellij", "phpstorm", "sublime", "notepad++", "libreoffice",
    "canva", "sketch", "xd", "coreldraw", "capcut", "davinci",
)
UNPRODUCTIVE_APP_KEYWORDS = (
    "youtube", "facebook", "instagram", "tiktok", "twitter", "netflix",
    "twitch", "reddit", "snapchat", "pinterest", "steam", "epic games",
    "spotify", "vlc", "media player", "solitaire", "candy crush",
    "pubg", "free fire", "roblox", "minecraft",
)
NEUTRAL_APP_KEYWORDS = (
    "chrome", "firefox", "edge", "safari", "browser", "explorer",
    "finder", "unknown", "settings", "whatsapp", "telegram",
)


def classify_app(app_name, stored=None):
    """App productive/neutral/unproductive — stored label ho to wohi,
    warna naam ke keywords se andaza (browser = neutral)."""
    if stored in ("productive", "neutral", "unproductive"):
        return stored
    name = str(app_name or "").strip().lower()
    if not name:
        return "neutral"
    # Unproductive pehle: "YouTube - Google Chrome" jaisi window title
    # mein asal app YouTube hai, browser nahi.
    for kw in UNPRODUCTIVE_APP_KEYWORDS:
        if kw in name:
            return "unproductive"
    for kw in PRODUCTIVE_APP_KEYWORDS:
        if kw in name:
            return "productive"
    for kw in NEUTRAL_APP_KEYWORDS:
        if kw in name:
            return "neutral"
    return "neutral"


def _visible_users(db, company_id, role, uid, target_id=None):
    """Report mein kaun nazar aaye: manager+ sab, employee sirf khud.
    target_id diya ho to sirf wohi employee (caller role check kare)."""
    if target_id is not None:
        return db.query(
            "SELECT id, name, email, role FROM users"
            " WHERE id=%s AND company_id=%s AND is_active=TRUE",
            (target_id, company_id))
    if role in MANAGER_ROLES:
        return db.query(
            "SELECT id, name, email, role FROM users"
            " WHERE company_id=%s AND is_active=TRUE ORDER BY name",
            (company_id,))
    return db.query(
        "SELECT id, name, email, role FROM users WHERE id=%s", (uid,))


def _user_filter_sql(role, uid, target_id, column):
    """(sql_fragment, params) — employee hamesha sirf apna data dekhe."""
    if target_id is not None:
        return " AND %s=%%s" % column, [target_id]
    if role not in MANAGER_ROLES:
        return " AND %s=%%s" % column, [uid]
    return "", []


def hours_report(db, company_id, role, uid, d_from, d_to, target_id=None):
    """Date range ki hours report: per employee, per project, roz ke total.
    Sirf approved time ginna jata hai."""
    users = _visible_users(db, company_id, role, uid, target_id)
    frag, extra = _user_filter_sql(role, uid, target_id, "te.user_id")
    entries = db.query(
        "SELECT te.user_id, te.project_id, p.name AS project_name,"
        " te.started_at, te.duration_seconds"
        " FROM time_entries te"
        " JOIN users u ON u.id = te.user_id"
        " LEFT JOIN projects p ON p.id = te.project_id"
        " WHERE u.company_id=%s AND te.approval_status='approved'"
        " AND te.duration_seconds IS NOT NULL"
        " AND te.started_at >= %s"
        " AND te.started_at < (%s::date + INTERVAL '1 day')" + frag +
        " ORDER BY te.started_at",
        [company_id, d_from.isoformat(), d_to.isoformat()] + extra)

    per_user = {u["id"]: {"user_id": u["id"], "name": u["name"],
                          "email": u["email"], "role": u["role"],
                          "seconds": 0, "entries": 0, "days": set()}
                for u in users}
    projects = {}
    daily = {}
    day = d_from
    while day <= d_to:
        daily[day.isoformat()] = {"date": day.isoformat(), "seconds": 0,
                                  "entries": 0, "users": set()}
        day += timedelta(days=1)
    total_seconds = 0
    for e in entries:
        secs = int(float(e.get("duration_seconds") or 0))
        total_seconds += secs
        started = _as_date(e.get("started_at"))
        u = per_user.get(e.get("user_id"))
        if u is None:  # inactive/removed user ka purana time bhi gin lo
            u = per_user[e["user_id"]] = {
                "user_id": e["user_id"], "name": "User %s" % e["user_id"],
                "email": None, "role": None, "seconds": 0,
                "entries": 0, "days": set()}
        u["seconds"] += secs
        u["entries"] += 1
        if started:
            u["days"].add(started.isoformat())
            d = daily.get(started.isoformat())
            if d is not None:
                d["seconds"] += secs
                d["entries"] += 1
                d["users"].add(e.get("user_id"))
        pname = e.get("project_name") or "Bina project"
        proj = projects.setdefault(
            pname, {"project_id": e.get("project_id"), "name": pname,
                    "seconds": 0, "entries": 0, "users": set()})
        proj["seconds"] += secs
        proj["entries"] += 1
        proj["users"].add(e.get("user_id"))

    employee_rows = []
    for u in per_user.values():
        working = len(u["days"])
        employee_rows.append({
            "user_id": u["user_id"], "name": u["name"], "email": u["email"],
            "role": u["role"], "seconds": u["seconds"],
            "hours": round(u["seconds"] / 3600.0, 2),
            "entries": u["entries"], "working_days": working,
            "avg_hours_per_working_day": (
                round(u["seconds"] / 3600.0 / working, 2) if working else 0)})
    employee_rows.sort(key=lambda r: (-r["seconds"], r["name"] or ""))
    project_rows = [{
        "project_id": p["project_id"], "name": p["name"],
        "seconds": p["seconds"], "hours": round(p["seconds"] / 3600.0, 2),
        "entries": p["entries"], "employees": len(p["users"])}
        for p in projects.values()]
    project_rows.sort(key=lambda r: (-r["seconds"], r["name"]))
    daily_rows = [{
        "date": d["date"], "seconds": d["seconds"],
        "hours": round(d["seconds"] / 3600.0, 2),
        "entries": d["entries"], "employees": len(d["users"])}
        for d in (daily[k] for k in sorted(daily))]
    return {
        "from": d_from.isoformat(), "to": d_to.isoformat(),
        "total_seconds": total_seconds,
        "total_hours": round(total_seconds / 3600.0, 2),
        "employees": employee_rows,
        "projects": project_rows,
        "daily": daily_rows,
    }


def productivity_report(db, company_id, role, uid, d_from, d_to,
                        target_id=None):
    """Activity % (screenshots, warna time entries) + app usage se
    productive/unproductive andaza. Data na ho to has_data=False."""
    ensure_screenshot_schema(db)
    users = _visible_users(db, company_id, role, uid, target_id)
    frag_s, extra_s = _user_filter_sql(role, uid, target_id, "s.user_id")
    shots = db.query(
        "SELECT s.user_id, s.activity_percent FROM screenshots s"
        " JOIN users u ON u.id = s.user_id"
        " WHERE u.company_id=%s AND s.activity_percent IS NOT NULL"
        " AND s.taken_at >= %s"
        " AND s.taken_at < (%s::date + INTERVAL '1 day')" + frag_s,
        [company_id, d_from.isoformat(), d_to.isoformat()] + extra_s)
    frag_t, extra_t = _user_filter_sql(role, uid, target_id, "te.user_id")
    entry_activity = db.query(
        "SELECT te.user_id, te.activity_percent FROM time_entries te"
        " JOIN users u ON u.id = te.user_id"
        " WHERE u.company_id=%s AND te.activity_percent IS NOT NULL"
        " AND te.approval_status='approved'"
        " AND te.started_at >= %s"
        " AND te.started_at < (%s::date + INTERVAL '1 day')" + frag_t,
        [company_id, d_from.isoformat(), d_to.isoformat()] + extra_t)
    frag_a, extra_a = _user_filter_sql(role, uid, target_id, "a.user_id")
    app_rows = db.query(
        "SELECT a.user_id, a.app_name, a.seconds_used, a.productivity"
        " FROM app_usage a JOIN users u ON u.id = a.user_id"
        " WHERE u.company_id=%s AND a.recorded_at >= %s"
        " AND a.recorded_at < (%s::date + INTERVAL '1 day')" + frag_a,
        [company_id, d_from.isoformat(), d_to.isoformat()] + extra_a)

    per_user = {u["id"]: {
        "user_id": u["id"], "name": u["name"], "email": u["email"],
        "role": u["role"], "_shot": [], "_entry": [], "app_seconds": 0,
        "productive_seconds": 0, "neutral_seconds": 0,
        "unproductive_seconds": 0, "_apps": {}}
        for u in users}

    def bucket(user_id):
        if user_id not in per_user:
            per_user[user_id] = {
                "user_id": user_id, "name": "User %s" % user_id,
                "email": None, "role": None, "_shot": [], "_entry": [],
                "app_seconds": 0, "productive_seconds": 0,
                "neutral_seconds": 0, "unproductive_seconds": 0,
                "_apps": {}}
        return per_user[user_id]

    for s in shots:
        try:
            bucket(s["user_id"])["_shot"].append(float(s["activity_percent"]))
        except (TypeError, ValueError):
            pass
    for e in entry_activity:
        try:
            bucket(e["user_id"])["_entry"].append(
                float(e["activity_percent"]))
        except (TypeError, ValueError):
            pass

    overall_apps = {}
    for a in app_rows:
        secs = int(float(a.get("seconds_used") or 0))
        if secs <= 0:
            continue
        label = classify_app(a.get("app_name"), a.get("productivity"))
        u = bucket(a["user_id"])
        u["app_seconds"] += secs
        u[label + "_seconds"] += secs
        name = a.get("app_name") or "Unknown"
        app = u["_apps"].setdefault(
            name, {"app_name": name, "seconds": 0, "productive_seconds": 0,
                   "neutral_seconds": 0, "unproductive_seconds": 0})
        app["seconds"] += secs
        app[label + "_seconds"] += secs
        oapp = overall_apps.setdefault(
            name, {"app_name": name, "seconds": 0, "productive_seconds": 0,
                   "neutral_seconds": 0, "unproductive_seconds": 0,
                   "users": set()})
        oapp["seconds"] += secs
        oapp[label + "_seconds"] += secs
        oapp["users"].add(a["user_id"])

    def dominant_label(app):
        return max(("productive", "neutral", "unproductive"),
                   key=lambda k: app[k + "_seconds"])

    employee_rows = []
    all_values = []
    tot_app = tot_prod = tot_neutral = tot_unprod = 0
    for u in per_user.values():
        values = u["_shot"] or u["_entry"]  # screenshots pehle, warna entries
        all_values.extend(values)
        labelled = (u["productive_seconds"] + u["neutral_seconds"]
                    + u["unproductive_seconds"])
        top = sorted(u["_apps"].values(), key=lambda x: -x["seconds"])[:3]
        employee_rows.append({
            "user_id": u["user_id"], "name": u["name"], "email": u["email"],
            "role": u["role"],
            "avg_activity_percent": (
                round(sum(values) / len(values), 1) if values else None),
            "activity_samples": len(values),
            "app_seconds": u["app_seconds"],
            "app_hours": round(u["app_seconds"] / 3600.0, 2),
            "productive_seconds": u["productive_seconds"],
            "neutral_seconds": u["neutral_seconds"],
            "unproductive_seconds": u["unproductive_seconds"],
            "productive_percent": (
                round(u["productive_seconds"] * 100.0 / labelled, 1)
                if labelled else None),
            "unproductive_percent": (
                round(u["unproductive_seconds"] * 100.0 / labelled, 1)
                if labelled else None),
            "top_apps": [{
                "app_name": a["app_name"], "seconds": a["seconds"],
                "hours": round(a["seconds"] / 3600.0, 2),
                "classification": dominant_label(a)} for a in top],
        })
        tot_app += u["app_seconds"]
        tot_prod += u["productive_seconds"]
        tot_neutral += u["neutral_seconds"]
        tot_unprod += u["unproductive_seconds"]
    employee_rows.sort(key=lambda r: (
        r["avg_activity_percent"] is None,
        -(r["avg_activity_percent"] or 0), r["name"] or ""))
    labelled_total = tot_prod + tot_neutral + tot_unprod
    top_apps = [{
        "app_name": a["app_name"], "seconds": a["seconds"],
        "hours": round(a["seconds"] / 3600.0, 2),
        "employees": len(a["users"]),
        "classification": dominant_label(a),
        "productive_seconds": a["productive_seconds"],
        "neutral_seconds": a["neutral_seconds"],
        "unproductive_seconds": a["unproductive_seconds"]}
        for a in sorted(overall_apps.values(), key=lambda x: -x["seconds"])[:10]]
    return {
        "from": d_from.isoformat(), "to": d_to.isoformat(),
        "has_data": bool(all_values or tot_app),
        "avg_activity_percent": (
            round(sum(all_values) / len(all_values), 1)
            if all_values else None),
        "activity_samples": len(all_values),
        "app_seconds": tot_app,
        "app_hours": round(tot_app / 3600.0, 2),
        "productive_percent": (
            round(tot_prod * 100.0 / labelled_total, 1)
            if labelled_total else None),
        "unproductive_percent": (
            round(tot_unprod * 100.0 / labelled_total, 1)
            if labelled_total else None),
        "employees": employee_rows,
        "top_apps": top_apps,
        "classification_note": (
            "Productive/unproductive is estimated from the app name — "
            "work apps (Figma, VS Code, Excel, etc.) are productive, "
            "social/video (YouTube, Facebook, TikTok, etc.) "
            "unproductive, and browsers are neutral because "
            "work can also happen in a browser."),
        "classification_lists": {
            "productive": list(PRODUCTIVE_APP_KEYWORDS),
            "unproductive": list(UNPRODUCTIVE_APP_KEYWORDS),
            "neutral": list(NEUTRAL_APP_KEYWORDS),
        },
    }


def attendance_report(db, company_id, role, uid, d_from, d_to,
                      target_id=None):
    """Mahine/range ki hazri: hazir din, chhutti din, ghair hazir.

    Expected din = Peer se Jumma (Mon-Fri) jo guzar chuke hain.
    Ghair hazir = expected - (hazir ya approved chhutti walay din).
    Hafta/Itwaar expected mein nahi gine jate."""
    ensure_leave_schema(db)
    users = _visible_users(db, company_id, role, uid, target_id)
    frag, extra = _user_filter_sql(role, uid, target_id, "a.user_id")
    att_rows = db.query(
        "SELECT a.user_id, a.work_date, a.clock_in, a.clock_out, a.status"
        " FROM attendance a JOIN users u ON u.id = a.user_id"
        " WHERE u.company_id=%s AND a.work_date >= %s AND a.work_date <= %s"
        + frag,
        [company_id, d_from.isoformat(), d_to.isoformat()] + extra)
    frag_l, extra_l = _user_filter_sql(role, uid, target_id, "lr.user_id")
    leave_rows = db.query(
        "SELECT lr.user_id, lr.start_date, lr.end_date"
        " FROM leave_requests lr JOIN users u ON u.id = lr.user_id"
        " WHERE u.company_id=%s AND lr.status='approved'"
        " AND lr.end_date >= %s AND lr.start_date <= %s" + frag_l,
        [company_id, d_from.isoformat(), d_to.isoformat()] + extra_l)

    today = date.today()
    expected = set()
    day = d_from
    while day <= min(d_to, today):
        if day.weekday() < 5:
            expected.add(day)
        day += timedelta(days=1)

    per_user = {u["id"]: {
        "user_id": u["id"], "name": u["name"], "email": u["email"],
        "role": u["role"], "_present": set(), "_late": set(),
        "_leave_weekdays": set(), "leave_days": 0, "records": 0}
        for u in users}

    def bucket(user_id):
        if user_id not in per_user:
            per_user[user_id] = {
                "user_id": user_id, "name": "User %s" % user_id,
                "email": None, "role": None, "_present": set(),
                "_late": set(), "_leave_weekdays": set(),
                "leave_days": 0, "records": 0}
        return per_user[user_id]

    for a in att_rows:
        u = bucket(a["user_id"])
        u["records"] += 1
        wd = _as_date(a.get("work_date"))
        if wd and (a.get("clock_in")
                   or a.get("status") in ("present", "late")):
            u["_present"].add(wd)
            if a.get("status") == "late":
                u["_late"].add(wd)
    for lr in leave_rows:
        start, end = _as_date(lr.get("start_date")), _as_date(lr.get("end_date"))
        if not start or not end:
            continue
        u = bucket(lr["user_id"])
        day = max(start, d_from)
        last = min(end, d_to)
        while day <= last:
            if day.weekday() < 5:
                u["_leave_weekdays"].add(day)
                u["leave_days"] += 1
            day += timedelta(days=1)

    rows = []
    for u in per_user.values():
        covered = (u["_present"] | u["_leave_weekdays"]) & expected
        rows.append({
            "user_id": u["user_id"], "name": u["name"], "email": u["email"],
            "role": u["role"],
            "present_days": len(u["_present"]),
            "late_days": len(u["_late"]),
            "leave_days": u["leave_days"],
            "absent_days": max(0, len(expected) - len(covered)),
            "expected_days": len(expected),
            "records": u["records"],
        })
    rows.sort(key=lambda r: (-r["present_days"], r["name"] or ""))
    return {
        "from": d_from.isoformat(), "to": d_to.isoformat(),
        "expected_days": len(expected),
        "note": ("Expected days are Monday to Friday (Mon-Fri) that have "
                 "already passed. Absent = expected days with neither "
                 "attendance nor approved leave."),
        "employees": rows,
    }


def _csv_text(header, rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue()


def hours_csv(report):
    rows = [[e["name"], e.get("email") or "", e.get("role") or "",
             report["from"], report["to"], "%.2f" % e["hours"],
             e["entries"], e["working_days"],
             "%.2f" % e["avg_hours_per_working_day"]]
            for e in report["employees"]]
    rows.append(["TOTAL", "", "", report["from"], report["to"],
                 "%.2f" % report["total_hours"], "", "", ""])
    rows.append([])
    rows.append(["Project", "Hours", "Entries", "Employees"])
    rows += [[p["name"], "%.2f" % p["hours"], p["entries"], p["employees"]]
             for p in report["projects"]]
    rows.append([])
    rows.append(["Date", "Hours", "Entries", "Employees"])
    rows += [[d["date"], "%.2f" % d["hours"], d["entries"], d["employees"]]
             for d in report["daily"]]
    return _csv_text(
        ["Employee", "Email", "Role", "From", "To", "Approved Hours",
         "Entries", "Working Days", "Avg Hours Per Working Day"], rows)


def productivity_csv(report):
    rows = []
    for e in report["employees"]:
        rows.append([
            e["name"], e.get("email") or "", e.get("role") or "",
            report["from"], report["to"],
            "" if e["avg_activity_percent"] is None
            else "%.1f" % e["avg_activity_percent"],
            e["activity_samples"], "%.2f" % e["app_hours"],
            "" if e["productive_percent"] is None
            else "%.1f" % e["productive_percent"],
            "" if e["unproductive_percent"] is None
            else "%.1f" % e["unproductive_percent"],
            "; ".join("%s (%.2fh, %s)" % (a["app_name"], a["hours"],
                                          a["classification"])
                      for a in e["top_apps"])])
    rows.append([])
    rows.append(["Top App", "Hours", "Employees", "Classification"])
    rows += [[a["app_name"], "%.2f" % a["hours"], a["employees"],
              a["classification"]] for a in report["top_apps"]]
    rows.append([])
    rows.append(["Note", report["classification_note"]])
    return _csv_text(
        ["Employee", "Email", "Role", "From", "To", "Avg Activity %",
         "Activity Samples", "App Hours", "Productive %",
         "Unproductive %", "Top Apps"], rows)


def attendance_csv(report):
    rows = [[e["name"], e.get("email") or "", e.get("role") or "",
             report["from"], report["to"], e["present_days"],
             e["late_days"], e["leave_days"], e["absent_days"],
             e["expected_days"]]
            for e in report["employees"]]
    rows.append([])
    rows.append(["Note", report["note"]])
    return _csv_text(
        ["Employee", "Email", "Role", "From", "To", "Present Days",
         "Late Days", "Leave Days (Mon-Fri)", "Absent Days",
         "Expected Days (Mon-Fri, elapsed)"], rows)


# ---------- my dashboard (employee's own Time Doctor-style view) ----------
# DM's own design/branding; layout inspired by common time-tracking
# dashboards. Only the signed-in user's data is ever returned.
# Meeting/mobile time are not tracked by DM yet, so they are omitted
# rather than shown as invented numbers.
PKT = timezone(timedelta(hours=5), "PKT")


def parse_my_dashboard_range(q):
    """?from&to -> ((from_date, to_date), None) or (None, error).
    Default: today (Karachi). Max range 366 days."""
    today = datetime.now(PKT).date()
    raw_from = q.get("from") or today.isoformat()
    raw_to = q.get("to") or raw_from
    try:
        d_from = date.fromisoformat(raw_from)
        d_to = date.fromisoformat(raw_to)
    except ValueError:
        return None, "Enter from/to dates in YYYY-MM-DD format"
    if d_to < d_from:
        return None, "To date cannot be before From date"
    if (d_to - d_from).days > 366:
        return None, "Date range is too large (maximum 366 days)"
    return (d_from, d_to), None


def _pkt(value):
    dt = services.parse_iso(value)
    return dt.astimezone(PKT) if dt else None


def my_dashboard(db, company_id, uid, d_from, d_to):
    """Signed-in user's own dashboard data for a Karachi date range.

    Approved time only (a running timer counts up to now). Manual time
    is split out; pending manual entries are reported separately and
    never counted in totals. Working-pattern segments and daily totals
    use Asia/Karachi (UTC+05:00) days.
    """
    ensure_leave_schema(db)
    ensure_screenshot_schema(db)
    user = db.query_one(
        "SELECT id, name, email, role FROM users"
        " WHERE id=%s AND company_id=%s", (uid, company_id))
    if not user:
        return None
    # Query a little wider than the range: a Karachi day starts at
    # 19:00 UTC the previous day, and entries can cross midnight.
    q_from = (d_from - timedelta(days=2)).isoformat()
    q_to = (d_to + timedelta(days=2)).isoformat()
    entries = db.query(
        "SELECT te.id, te.project_id, p.name AS project_name,"
        " te.task_id, t.title AS task_title, te.started_at, te.ended_at,"
        " te.duration_seconds, te.activity_percent, te.is_manual,"
        " te.approval_status, te.note"
        " FROM time_entries te"
        " LEFT JOIN projects p ON p.id = te.project_id"
        " LEFT JOIN tasks t ON t.id = te.task_id"
        " WHERE te.user_id=%s AND te.started_at >= %s"
        " AND te.started_at < (%s::date + INTERVAL '1 day')"
        " AND te.approval_status IN ('approved','pending')"
        " ORDER BY te.started_at",
        (uid, q_from, q_to))
    app_rows = db.query(
        "SELECT app_name, seconds_used, productivity, recorded_at"
        " FROM app_usage WHERE user_id=%s AND recorded_at >= %s"
        " AND recorded_at < (%s::date + INTERVAL '1 day')"
        " ORDER BY recorded_at",
        (uid, q_from, q_to))
    shots = db.query(
        "SELECT activity_percent, taken_at FROM screenshots"
        " WHERE user_id=%s AND activity_percent IS NOT NULL"
        " AND taken_at >= %s"
        " AND taken_at < (%s::date + INTERVAL '1 day')",
        (uid, q_from, q_to))
    leave_rows = db.query(
        "SELECT start_date, end_date, leave_type FROM leave_requests"
        " WHERE user_id=%s AND status='approved'"
        " AND end_date >= %s AND start_date <= %s",
        (uid, d_from.isoformat(), d_to.isoformat()))

    days = {}
    day = d_from
    while day <= d_to:
        days[day.isoformat()] = {
            "date": day.isoformat(),
            "weekday": day.strftime("%a"),
            "is_weekend": day.weekday() >= 5,
            "seconds": 0, "computer_seconds": 0, "manual_seconds": 0,
            "start_time": None, "end_time": None, "segments": [],
            "leave": False, "leave_types": [],
            "productive_seconds": 0, "neutral_seconds": 0,
            "unproductive_seconds": 0,
        }
        day += timedelta(days=1)

    leave_days = 0
    for lr in leave_rows:
        start, end = _as_date(lr.get("start_date")), _as_date(lr.get("end_date"))
        if not start or not end:
            continue
        day = max(start, d_from)
        last = min(end, d_to)
        while day <= last:
            info = days[day.isoformat()]
            if not info["leave"]:
                leave_days += 1
            info["leave"] = True
            ltype = lr.get("leave_type") or "casual"
            if ltype not in info["leave_types"]:
                info["leave_types"].append(ltype)
            day += timedelta(days=1)

    now_pkt = datetime.now(PKT)
    total_seconds = manual_seconds = pending_manual_seconds = 0
    projects, tasks = {}, {}
    entry_activity = []
    for e in entries:
        started = _pkt(e.get("started_at"))
        if not started:
            continue
        ended = _pkt(e.get("ended_at"))
        running = ended is None
        if running:
            ended = now_pkt
        if ended < started:
            ended = started
        span = int((ended - started).total_seconds())
        if e.get("duration_seconds") is not None:
            duration = int(float(e["duration_seconds"]))
        else:
            duration = span
        # Only count entries that touch the requested Karachi range.
        if ended.date() < d_from or started.date() > d_to:
            continue
        if e.get("approval_status") == "pending":
            if e.get("is_manual"):
                pending_manual_seconds += duration
            continue
        total_seconds += duration
        if e.get("is_manual"):
            manual_seconds += duration
        if e.get("activity_percent") is not None:
            try:
                entry_activity.append(float(e["activity_percent"]))
            except (TypeError, ValueError):
                pass
        pname = e.get("project_name") or "No Project"
        proj = projects.setdefault(
            pname, {"project_id": e.get("project_id"), "name": pname,
                    "seconds": 0, "entries": 0})
        proj["seconds"] += duration
        proj["entries"] += 1
        tname = e.get("task_title") or (e.get("note") or "").strip() or None
        if tname:
            key = (tname, pname)
            task = tasks.setdefault(
                key, {"title": tname, "project": pname,
                      "seconds": 0, "entries": 0})
            task["seconds"] += duration
            task["entries"] += 1
        # Split the clock span across Karachi days for the timeline.
        # If tracked duration differs from the span (breaks), scale the
        # per-day seconds so daily totals still add up to the KPI total.
        scale = (duration / span) if span > 0 else 0
        cursor = started
        while cursor.date() <= ended.date():
            day_start = datetime(cursor.year, cursor.month, cursor.day,
                                 tzinfo=PKT)
            day_end = day_start + timedelta(days=1)
            seg_start = max(cursor, day_start)
            seg_end = min(ended, day_end)
            if seg_end > seg_start and seg_start.date().isoformat() in days:
                info = days[seg_start.date().isoformat()]
                seg_seconds = int(round(
                    (seg_end - seg_start).total_seconds() * scale))
                info["seconds"] += seg_seconds
                if e.get("is_manual"):
                    info["manual_seconds"] += seg_seconds
                else:
                    info["computer_seconds"] += seg_seconds
                start_min = seg_start.hour * 60 + seg_start.minute
                end_min = seg_end.hour * 60 + seg_end.minute
                if seg_end == day_end:
                    end_min = 1440
                if end_min <= start_min:
                    end_min = min(1440, start_min + 1)
                info["segments"].append({
                    "start_minutes": start_min,
                    "end_minutes": end_min,
                    "type": "manual" if e.get("is_manual") else "computer",
                    "project": pname,
                    "task": tname,
                    "running": running,
                })
                start_label = seg_start.strftime("%H:%M")
                end_label = ("24:00" if seg_end == day_end
                             else seg_end.strftime("%H:%M"))
                if info["start_time"] is None or start_label < info["start_time"]:
                    info["start_time"] = start_label
                if info["end_time"] is None or end_label > info["end_time"]:
                    info["end_time"] = end_label
            cursor = day_end
            if cursor >= ended:
                break

    apps = {}
    app_total = productive = neutral = unproductive = 0
    for a in app_rows:
        recorded = _pkt(a.get("recorded_at"))
        if not recorded or not (d_from <= recorded.date() <= d_to):
            continue
        secs = int(float(a.get("seconds_used") or 0))
        if secs <= 0:
            continue
        label = classify_app(a.get("app_name"), a.get("productivity"))
        name = a.get("app_name") or "Unknown"
        app = apps.setdefault(name, {
            "app_name": name, "seconds": 0, "productive_seconds": 0,
            "neutral_seconds": 0, "unproductive_seconds": 0})
        app["seconds"] += secs
        app[label + "_seconds"] += secs
        app_total += secs
        if label == "productive":
            productive += secs
        elif label == "unproductive":
            unproductive += secs
        else:
            neutral += secs
        info = days[recorded.date().isoformat()]
        info[label + "_seconds"] += secs

    def app_list(label, limit=5):
        rows = []
        for app in apps.values():
            secs = app[label + "_seconds"]
            if secs > 0:
                rows.append({"app_name": app["app_name"], "seconds": secs,
                             "hours": round(secs / 3600.0, 2),
                             "classification": label})
        rows.sort(key=lambda r: (-r["seconds"], r["app_name"]))
        return rows[:limit]

    shot_values = []
    for s in shots:
        taken = _pkt(s.get("taken_at"))
        if taken and d_from <= taken.date() <= d_to:
            try:
                shot_values.append(float(s["activity_percent"]))
            except (TypeError, ValueError):
                pass
    activity_values = shot_values or entry_activity
    labelled = productive + neutral + unproductive

    daily = []
    for key in sorted(days):
        info = days[key]
        info["hours"] = round(info["seconds"] / 3600.0, 2)
        info["segments"].sort(key=lambda s: s["start_minutes"])
        daily.append(info)
    project_list = sorted(projects.values(), key=lambda p: -p["seconds"])
    for p in project_list:
        p["hours"] = round(p["seconds"] / 3600.0, 2)
        p["percent"] = (round(p["seconds"] * 100.0 / total_seconds, 1)
                        if total_seconds else 0)
    task_list = sorted(tasks.values(), key=lambda t: -t["seconds"])[:8]
    for t in task_list:
        t["hours"] = round(t["seconds"] / 3600.0, 2)

    return {
        "user": user,
        "from": d_from.isoformat(), "to": d_to.isoformat(),
        "timezone": "(UTC +05:00) Karachi",
        "kpis": {
            "time_tracked_seconds": total_seconds,
            "time_tracked_hours": round(total_seconds / 3600.0, 2),
            "manual_seconds": manual_seconds,
            "manual_hours": round(manual_seconds / 3600.0, 2),
            "pending_manual_seconds": pending_manual_seconds,
            "pending_manual_hours": round(pending_manual_seconds / 3600.0, 2),
            "computer_seconds": total_seconds - manual_seconds,
            "leave_days": leave_days,
            "productive_percent": (
                round(productive * 100.0 / labelled, 1) if labelled else None),
            "unproductive_percent": (
                round(unproductive * 100.0 / labelled, 1)
                if labelled else None),
            "neutral_percent": (
                round(neutral * 100.0 / labelled, 1) if labelled else None),
            "avg_activity_percent": (
                round(sum(activity_values) / len(activity_values), 1)
                if activity_values else None),
            "activity_samples": len(activity_values),
            "app_seconds": app_total,
            "app_hours": round(app_total / 3600.0, 2),
        },
        "daily": daily,
        "working_patterns": list(reversed(daily)),
        "top_productive_apps": app_list("productive"),
        "top_unproductive_apps": app_list("unproductive"),
        "top_neutral_apps": app_list("neutral"),
        "top_projects": project_list[:8],
        "top_tasks": task_list,
        "classification_note": (
            "Productive/unproductive is estimated from the app name. "
            "Meeting and mobile time are not tracked in DM yet."),
    }


def employee_dashboard(db, company_id, viewer_role, target_id, d_from, d_to):
    """Employee popup data: exactly the My Dashboard structure for the
    clicked employee, plus attendance, leave requests, latest
    screenshots, and pay (owner/admin only — a manager's response
    never contains hourly_rate or any pay figure).
    Returns dict, or None if the employee is not in this company."""
    report = my_dashboard(db, company_id, target_id, d_from, d_to)
    if report is None:
        return None
    report["employee"] = report["user"]

    attendance = db.query(
        "SELECT work_date, clock_in, clock_out, status FROM attendance"
        " WHERE user_id=%s AND work_date >= %s AND work_date <= %s"
        " ORDER BY work_date",
        (target_id, d_from.isoformat(), d_to.isoformat()))
    att_list, present_days = [], 0
    for a in attendance:
        wd = _as_date(a.get("work_date"))
        att_list.append({
            "work_date": wd.isoformat() if wd else str(a.get("work_date")),
            "clock_in": a.get("clock_in"), "clock_out": a.get("clock_out"),
            "status": a.get("status")})
        if a.get("clock_in") or a.get("status") in ("present", "late"):
            present_days += 1
    report["attendance"] = {"present_days": present_days,
                            "records": att_list}

    ensure_leave_schema(db)
    leave_rows = db.query(
        "SELECT lr.id, lr.user_id, lr.start_date, lr.end_date,"
        " lr.leave_type, lr.reason, lr.status, lr.decided_by,"
        " d.name AS decided_by_name, lr.decision_note, lr.decided_at,"
        " lr.created_at FROM leave_requests lr"
        " LEFT JOIN users d ON d.id = lr.decided_by"
        " WHERE lr.user_id=%s AND lr.end_date >= %s AND lr.start_date <= %s"
        " ORDER BY lr.start_date DESC, lr.id DESC LIMIT 200",
        (target_id, d_from.isoformat(), d_to.isoformat()))
    leave_list = []
    pending_requests = pending_days = 0
    for r in leave_rows:
        leave_list.append(leave_row_out(r))
        if r.get("status") == "pending":
            start, end = _as_date(r.get("start_date")), _as_date(r.get("end_date"))
            pending_requests += 1
            if start and end:
                pending_days += _overlap_days(start, end, d_from, d_to)
    report["leave"] = {
        "approved_days": report["kpis"]["leave_days"],
        "pending_requests": pending_requests,
        "pending_days": pending_days,
        "requests": leave_list,
    }

    ensure_screenshot_schema(db)
    shots = db.query(
        "SELECT s.id, s.user_id, s.taken_at, s.activity_percent,"
        " s.blurred, s.project, s.task, s.image_data AS image_base64"
        " FROM screenshots s WHERE s.user_id=%s"
        " ORDER BY s.taken_at DESC, s.id DESC LIMIT 12",
        (target_id,))
    for shot in shots:
        shot["name"] = report["user"]["name"]
    report["screenshots"] = shots

    if viewer_role in ADMIN_ROLES:
        ensure_payroll_schema(db)
        emp = db.query_one(
            "SELECT COALESCE(hourly_rate, 0) AS hourly_rate,"
            " COALESCE(currency, 'PKR') AS currency"
            " FROM users WHERE id=%s AND company_id=%s",
            (target_id, company_id))
        rate = float((emp or {}).get("hourly_rate") or 0)
        hours = report["kpis"]["time_tracked_seconds"] / 3600.0
        report["pay"] = {
            "hourly_rate": round(rate, 2),
            "currency": clean_currency((emp or {}).get("currency")) or "PKR",
            "rate_set": rate > 0,
            "hours": round(hours, 2),
            "amount": round(hours * rate, 2),
        }
    return report


def my_dashboard_csv(report):
    k = report["kpis"]
    rows = [
        ["Name", report["user"]["name"]],
        ["Email", report["user"].get("email") or ""],
        ["From", report["from"]], ["To", report["to"]],
        ["Timezone", report["timezone"]],
        ["Time Tracked (hours)", "%.2f" % k["time_tracked_hours"]],
        ["Manual Time (hours)", "%.2f" % k["manual_hours"]],
        ["Pending Manual Time (hours)",
         "%.2f" % k["pending_manual_hours"]],
        ["Paid Leave (days)", k["leave_days"]],
        ["Productive Websites & Apps %",
         "" if k["productive_percent"] is None
         else "%.1f" % k["productive_percent"]],
        ["Average Activity %",
         "" if k["avg_activity_percent"] is None
         else "%.1f" % k["avg_activity_percent"]],
    ]
    if report.get("pay"):
        pay = report["pay"]
        rows += [
            ["Hourly Rate (%s)" % pay["currency"],
             "%.2f" % pay["hourly_rate"]],
            ["Pay for Selected Period (%s)" % pay["currency"],
             "%.2f" % pay["amount"]],
        ]
    rows += [
        [],
        ["Date", "Time Worked (hours)", "Start Time", "End Time",
         "Manual (hours)", "Leave"],
    ]
    rows += [[d["date"], "%.2f" % d["hours"], d["start_time"] or "",
              d["end_time"] or "",
              "%.2f" % (d["manual_seconds"] / 3600.0),
              "Yes" if d["leave"] else ""]
             for d in report["daily"]]
    rows.append([])
    rows.append(["Top Productive Websites & Apps", "Hours"])
    rows += [[a["app_name"], "%.2f" % a["hours"]]
             for a in report["top_productive_apps"]]
    rows.append([])
    rows.append(["Top Unproductive Websites & Apps", "Hours"])
    rows += [[a["app_name"], "%.2f" % a["hours"]]
             for a in report["top_unproductive_apps"]]
    rows.append([])
    rows.append(["Top Projects", "Hours", "%"])
    rows += [[p["name"], "%.2f" % p["hours"], "%.1f" % p["percent"]]
             for p in report["top_projects"]]
    rows.append([])
    rows.append(["Top Tasks", "Project", "Hours"])
    rows += [[t["title"], t["project"], "%.2f" % t["hours"]]
             for t in report["top_tasks"]]
    rows.append([])
    rows.append(["Note", report["classification_note"]])
    return _csv_text(["My Dashboard"], rows)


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

    def _send_html(self, html):
        body = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_csv(self, filename, text):
        body = ("\ufeff" + text).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition",
                         'attachment; filename="%s"' % filename)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, Authorization")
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
            if path in ("/", "/dashboard") and method == "GET":
                return self._send_html(DASHBOARD_HTML)
            if path == "/demo" and method == "GET":
                return self._send_html(DEMO_HTML)
            if path == "/setup" and method == "GET":
                return self._send_html(SETUP_HTML)
            if path == "/api/login" and method == "POST":
                return self.login(body)
            if path == "/api/setup" and method == "POST":
                # One-time first owner creation; locked once any user exists.
                db = get_db()
                existing = db.query_one("SELECT COUNT(*) AS n FROM users", ())
                if existing and int(existing["n"]) > 0:
                    return self._send(403, {"error": "Setup is already complete — the owner account already exists"})
                if not body.get("email") or not body.get("password"):
                    return self._send(400, {"error": "Email and password are both required"})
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
                return self._send(401, {"error": "Please log in first"})
            db = get_db()
            uid, cid, role = user["uid"], user["cid"], user["role"]

            if path == "/api/me":
                row = db.query_one(
                    "SELECT id, company_id, name, email, role FROM users WHERE id=%s", (uid,))
                return self._send(200, {"user": row})

            if path == "/api/my-dashboard" and method == "GET":
                # Own data only — even managers/owners see only themselves
                # here; team views live in Employees/Reports.
                if q.get("user_id"):
                    try:
                        requested = int(q["user_id"])
                    except ValueError:
                        return self._send(400, {"error": "user_id must be a number"})
                    if requested != uid:
                        return self._send(403, {"error": "My Dashboard only shows your own data"})
                rng, err = parse_my_dashboard_range(q)
                if err:
                    return self._send(400, {"error": err})
                report = my_dashboard(db, cid, uid, rng[0], rng[1])
                if report is None:
                    return self._send(404, {"error": "Employee not found"})
                if (q.get("format") or "").lower() == "csv":
                    return self._send_csv(
                        "my-dashboard-%s-to-%s.csv"
                        % (report["from"], report["to"]),
                        my_dashboard_csv(report))
                return self._send(200, report)

            if path == "/api/employees" and method == "GET":
                if role in ADMIN_ROLES:
                    # Rates are payroll data: owner/admin only, never manager.
                    ensure_payroll_schema(db)
                    rows = db.query(
                        "SELECT id, name, email, role, hourly_rate, currency,"
                        " is_active FROM users WHERE company_id=%s ORDER BY name",
                        (cid,))
                elif role in MANAGER_ROLES:
                    rows = db.query(
                        "SELECT id, name, email, role, is_active"
                        " FROM users WHERE company_id=%s ORDER BY name", (cid,))
                else:
                    rows = db.query(
                        "SELECT id, name, email, role FROM users WHERE id=%s", (uid,))
                return self._send(200, {"employees": rows})

            m = re.match(r"^/api/employees/(\d+)/detail$", path)
            if m and method == "GET":
                target_id = int(m.group(1))
                if role not in MANAGER_ROLES and target_id != uid:
                    return self._send(403, {"error": "Employees can only view their own"
                                                     " details"})
                rng, err = parse_detail_range(q)
                if err:
                    return self._send(400, {"error": err})
                detail = employee_detail(db, cid, role, target_id,
                                         rng[0], rng[1])
                if detail is None:
                    return self._send(404, {"error": "Employee not found"})
                detail["month"] = rng[2]
                return self._send(200, detail)

            m = re.match(r"^/api/employees/(\d+)/dashboard$", path)
            if m and method == "GET":
                target_id = int(m.group(1))
                if role not in MANAGER_ROLES and target_id != uid:
                    return self._send(403, {"error": "Employees can only view their own"
                                                     " dashboard"})
                rng, err = parse_my_dashboard_range(q)
                if err:
                    return self._send(400, {"error": err})
                report = employee_dashboard(db, cid, role, target_id,
                                            rng[0], rng[1])
                if report is None:
                    return self._send(404, {"error": "Employee not found"})
                if (q.get("format") or "").lower() == "csv":
                    return self._send_csv(
                        "employee-dashboard-%s-to-%s.csv"
                        % (report["from"], report["to"]),
                        my_dashboard_csv(report))
                return self._send(200, report)

            if path == "/api/users" and method == "POST":
                if role not in ADMIN_ROLES:
                    return self._send(403, {"error": "Owner/admin only"})
                if not body.get("email") or not body.get("password"):
                    return self._send(400, {"error": "Email and password are both required"})
                rate = clean_rate(body.get("hourly_rate", 0))
                currency = clean_currency(body.get("currency"))
                if rate is None or currency is None:
                    return self._send(400, {"error": "Invalid hourly rate or currency"})
                ensure_payroll_schema(db)
                row = db.query_one(
                    "INSERT INTO users (company_id, name, email, password_hash, role,"
                    " hourly_rate, currency) VALUES (%s,%s,%s,%s,%s,%s,%s)"
                    " RETURNING id, email, role",
                    (cid, body.get("name", ""), body["email"].lower(),
                     auth.hash_password(body["password"]),
                     body.get("role", "employee"), rate, currency))
                return self._send(201, {"user": row})

            if path == "/api/projects" and method == "GET":
                rows = db.query(
                    "SELECT id, name, client_name, is_active FROM projects"
                    " WHERE company_id=%s ORDER BY name", (cid,))
                return self._send(200, {"projects": rows})

            if path == "/api/projects" and method == "POST":
                if role not in MANAGER_ROLES:
                    return self._send(403, {"error": "Manager or owner/admin only"})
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
                    return self._send(409, {"error": "Timer is already running",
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
                    return self._send(404, {"error": "No timer is running"})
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
                    return self._send(400, {"error": "started_at is required"})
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
                events = [e for e in (body.get("events", []) or [])
                          if isinstance(e, dict)]
                shots = [e for e in events if e.get("type") == "screenshot"]
                rest = [e for e in events if e.get("type") != "screenshot"]
                counts = services.sync_events(db, uid, cid, rest)
                for ev in shots:
                    try:
                        store_screenshot(db, uid, ev)
                        counts["screenshots"] += 1
                    except Exception:
                        counts["skipped"] += 1
                return self._send(200, {"ok": True, "synced": counts})

            if path == "/api/screenshots" and method == "POST":
                if not (body.get("image_url") or body.get("file")
                        or body.get("image_base64")):
                    return self._send(400, {"error": "A screenshot image or image_url is required"})
                shot_id = store_screenshot(db, uid, body)
                return self._send(201, {"screenshot_id": shot_id})

            if path == "/api/screenshots" and method == "GET":
                ensure_screenshot_schema(db)
                try:
                    limit = max(1, min(24, int(q.get("limit", 12))))
                except ValueError:
                    limit = 12
                sql = ("SELECT s.id, s.user_id, u.name, s.taken_at,"
                       " s.activity_percent, s.blurred, s.project, s.task,"
                       " s.image_data AS image_base64"
                       " FROM screenshots s JOIN users u ON u.id = s.user_id"
                       " WHERE u.company_id=%s")
                params = [cid]
                if q.get("user_id"):
                    if role not in MANAGER_ROLES and int(q["user_id"]) != uid:
                        return self._send(403, {"error": "Only a manager or owner/admin can view another employee's data"})
                    sql += " AND s.user_id=%s"
                    params.append(int(q["user_id"]))
                elif role not in MANAGER_ROLES:
                    sql += " AND s.user_id=%s"
                    params.append(uid)
                sql += " ORDER BY s.taken_at DESC, s.id DESC LIMIT %s"
                params.append(limit)
                rows = db.query(sql, params)
                return self._send(200, {"screenshots": rows})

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
                        return self._send(403, {"error": "Only a manager or owner/admin can view another employee's data"})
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

            if path in ("/api/reports/summary",
                        "/api/reports/productivity",
                        "/api/reports/attendance") and method == "GET":
                target_id = None
                if q.get("user_id"):
                    try:
                        target_id = int(q["user_id"])
                    except ValueError:
                        return self._send(400, {"error": "user_id must be a number"})
                    if role not in MANAGER_ROLES and target_id != uid:
                        return self._send(403, {"error": "Employees can only view their own"
                                                         " report"})
                if path == "/api/reports/attendance":
                    rng, err = parse_detail_range(q)
                else:
                    rng, err = parse_payroll_range(q)
                    if not err:
                        rng = (rng[0], rng[1], None)
                if err:
                    return self._send(400, {"error": err})
                d_from, d_to = rng[0], rng[1]
                want_csv = (q.get("format") or "").lower() == "csv"
                if path == "/api/reports/summary":
                    report = hours_report(db, cid, role, uid,
                                          d_from, d_to, target_id)
                    if want_csv:
                        return self._send_csv(
                            "hours-report-%s-to-%s.csv"
                            % (report["from"], report["to"]),
                            hours_csv(report))
                    return self._send(200, report)
                if path == "/api/reports/productivity":
                    report = productivity_report(db, cid, role, uid,
                                                 d_from, d_to, target_id)
                    if want_csv:
                        return self._send_csv(
                            "productivity-report-%s-to-%s.csv"
                            % (report["from"], report["to"]),
                            productivity_csv(report))
                    return self._send(200, report)
                report = attendance_report(db, cid, role, uid,
                                           d_from, d_to, target_id)
                if want_csv:
                    return self._send_csv(
                        "attendance-report-%s-to-%s.csv"
                        % (report["from"], report["to"]),
                        attendance_csv(report))
                return self._send(200, report)

            if path == "/api/approvals" and method == "GET":
                if role not in MANAGER_ROLES:
                    return self._send(403, {"error": "Manager or owner/admin only"})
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
                    return self._send(403, {"error": "Manager or owner/admin only"})
                decision = body.get("decision")
                if decision not in ("approved", "rejected"):
                    return self._send(400, {"error": "Decision must be approved or rejected"})
                rows = db.execute(
                    "UPDATE time_entries SET approval_status=%s WHERE id=%s"
                    " AND user_id IN (SELECT id FROM users WHERE company_id=%s)"
                    " RETURNING id, approval_status",
                    (decision, int(m.group(1)), cid))
                if not rows:
                    return self._send(404, {"error": "Entry not found"})
                return self._send(200, {"entry": rows[0]})

            if path == "/api/leave" and method == "POST":
                start = _as_date(body.get("start_date"))
                end = _as_date(body.get("end_date"))
                if not start or not end:
                    return self._send(400, {"error": "start_date and end_date"
                                                     " (YYYY-MM-DD) are required"})
                if end < start:
                    return self._send(400, {"error": "end_date cannot be before"
                                                     " start_date"})
                days = (end - start).days + 1
                if days > LEAVE_MAX_DAYS:
                    return self._send(400, {"error": "Leave is too long"
                                                     " (max %d days)" % LEAVE_MAX_DAYS})
                leave_type = str(body.get("leave_type") or body.get("type")
                                 or "casual").strip().lower()
                if leave_type not in LEAVE_TYPES:
                    return self._send(400, {"error": "leave_type must be sick, casual, annual or other"})
                reason = str(body.get("reason") or body.get("note")
                             or "").strip()[:500] or None
                ensure_leave_schema(db)
                # Saaf rule: pending/approved leave se overlap mana hai.
                clash = db.query_one(
                    "SELECT id, start_date, end_date, status FROM leave_requests"
                    " WHERE user_id=%s AND status IN ('pending','approved')"
                    " AND start_date <= %s AND end_date >= %s"
                    " ORDER BY start_date LIMIT 1",
                    (uid, end.isoformat(), start.isoformat()))
                if clash:
                    return self._send(400, {
                        "error": "There is already %s leave on these dates"
                                 " (%s to %s) — please wait for that decision first"
                                 % (clash["status"],
                                    _as_date(clash["start_date"]),
                                    _as_date(clash["end_date"]))})
                row = db.query_one(
                    "INSERT INTO leave_requests"
                    " (user_id, start_date, end_date, leave_type, reason)"
                    " VALUES (%s,%s,%s,%s,%s)"
                    " RETURNING id, user_id, start_date, end_date, leave_type,"
                    " reason, status, created_at",
                    (uid, start.isoformat(), end.isoformat(), leave_type, reason))
                return self._send(201, {"leave": leave_row_out(row)})

            if path == "/api/leave" and method == "GET":
                status = q.get("status")
                if status and status not in LEAVE_STATUSES:
                    return self._send(400, {"error": "status must be pending, approved or rejected"})
                ensure_leave_schema(db)
                sql = ("SELECT lr.id, lr.user_id, u.name, u.email,"
                       " lr.start_date, lr.end_date, lr.leave_type, lr.reason,"
                       " lr.status, lr.decided_by, d.name AS decided_by_name,"
                       " lr.decision_note, lr.decided_at, lr.created_at"
                       " FROM leave_requests lr"
                       " JOIN users u ON u.id = lr.user_id"
                       " LEFT JOIN users d ON d.id = lr.decided_by"
                       " WHERE u.company_id=%s")
                params = [cid]
                if role not in MANAGER_ROLES:
                    sql += " AND lr.user_id=%s"
                    params.append(uid)
                if status:
                    sql += " AND lr.status=%s"
                    params.append(status)
                sql += " ORDER BY lr.start_date DESC, lr.id DESC LIMIT 200"
                rows = [leave_row_out(r) for r in db.query(sql, params)]
                return self._send(200, {"leave_requests": rows})

            m = re.match(r"^/api/leave/(\d+)$", path)
            if m and method == "POST":
                if role not in MANAGER_ROLES:
                    return self._send(403, {"error": "Manager or owner/admin only"})
                decision = body.get("decision")
                if decision not in ("approved", "rejected"):
                    return self._send(400, {"error": "Decision must be approved or rejected"})
                note = str(body.get("note") or body.get("reason")
                           or "").strip()[:500] or None
                if decision == "rejected" and not note:
                    return self._send(400, {"error": "Please enter a reason for rejection"})
                ensure_leave_schema(db)
                target = db.query_one(
                    "SELECT lr.id, lr.user_id, lr.status FROM leave_requests lr"
                    " JOIN users u ON u.id = lr.user_id"
                    " WHERE lr.id=%s AND u.company_id=%s",
                    (int(m.group(1)), cid))
                if not target:
                    return self._send(404, {"error": "Leave request not found"})
                if target["user_id"] == uid and role != "owner":
                    return self._send(403, {"error": "You cannot approve/reject your own"
                                                     " leave request"})
                if target["status"] != "pending":
                    return self._send(409, {"error": "This request has already"
                                                     " been decided"})
                rows = db.execute(
                    "UPDATE leave_requests SET status=%s, decided_by=%s,"
                    " decision_note=%s, decided_at=%s"
                    " WHERE id=%s AND status='pending'"
                    " RETURNING id, user_id, start_date, end_date, leave_type,"
                    " reason, status, decided_by, decision_note, decided_at",
                    (decision, uid, note, datetime.now(timezone.utc),
                     int(m.group(1))))
                if not rows:
                    return self._send(409, {"error": "This request has already"
                                                     " been decided"})
                return self._send(200, {"leave": leave_row_out(rows[0])})

            if path == "/api/payroll/rates" and method == "GET":
                if role not in ADMIN_ROLES:
                    return self._send(403, {"error": "Owner/admin only"})
                ensure_payroll_schema(db)
                rows = db.query(
                    "SELECT id AS user_id, name, email, role,"
                    " COALESCE(hourly_rate, 0) AS hourly_rate,"
                    " COALESCE(currency, 'PKR') AS currency"
                    " FROM users WHERE company_id=%s AND is_active=TRUE"
                    " ORDER BY name", (cid,))
                for r in rows:
                    r["hourly_rate"] = round(float(r.get("hourly_rate") or 0), 2)
                    r["currency"] = clean_currency(r.get("currency")) or "PKR"
                return self._send(200, {"rates": rows})

            if path == "/api/payroll/rates" and method == "POST":
                if role not in ADMIN_ROLES:
                    return self._send(403, {"error": "Owner/admin only"})
                items = body.get("rates")
                if items is None and body.get("user_id") is not None:
                    items = [body]
                if not isinstance(items, list) or not items:
                    return self._send(400, {"error": "Please send a list of rates"})
                if len(items) > 200:
                    return self._send(400, {"error": "Too many rates (maximum 200)"})
                cleaned = []
                for item in items:
                    if not isinstance(item, dict):
                        return self._send(400, {"error": "Each rate must be an object"})
                    try:
                        target_id = int(item.get("user_id"))
                    except (TypeError, ValueError):
                        return self._send(400, {"error": "user_id is required"})
                    rate = clean_rate(item.get("hourly_rate"))
                    currency = clean_currency(item.get("currency"))
                    if rate is None:
                        return self._send(400, {"error": "Invalid hourly rate"})
                    if currency is None:
                        return self._send(400, {"error": "Enter a 3-letter currency, e.g. PKR"})
                    cleaned.append((target_id, rate, currency))
                ensure_payroll_schema(db)
                updated = []
                for target_id, rate, currency in cleaned:
                    rows = db.execute(
                        "UPDATE users SET hourly_rate=%s, currency=%s"
                        " WHERE id=%s AND company_id=%s"
                        " RETURNING id AS user_id, name, email, role,"
                        " hourly_rate, currency",
                        (rate, currency, target_id, cid))
                    if not rows:
                        return self._send(404, {"error": "Employee not found: %s"
                                                 % target_id})
                    row = rows[0]
                    row["hourly_rate"] = round(float(row.get("hourly_rate") or 0), 2)
                    updated.append(row)
                return self._send(200, {"ok": True, "rates": updated})

            if path == "/api/payroll" and method == "GET":
                if role not in ADMIN_ROLES:
                    return self._send(403, {"error": "Owner/admin only"})
                rng, err = parse_payroll_range(q)
                if err:
                    return self._send(400, {"error": err})
                return self._send(200, payroll_report(db, cid, rng[0], rng[1]))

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
                    return self._send(404, {"error": "Please clock in first"})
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

            return self._send(404, {"error": "Page not found: %s %s — please check the link" % (method, path)})
        except DBError:
            traceback.print_exc()
            return self._send(500, {"error": "A database error occurred —"
                                             " please try again shortly"})
        except Exception:
            traceback.print_exc()
            return self._send(500, {"error": "A server error occurred —"
                                             " please try again shortly"})

    def login(self, body):
        email = (body.get("email") or "").strip().lower()
        password = body.get("password") or ""
        if not email or not password:
            return self._send(400, {"error": "Email and password are both required"})
        db = get_db()
        row = db.query_one(
            "SELECT id, company_id, name, email, role, password_hash, is_active"
            " FROM users WHERE email=%s", (email,))
        if not row or not row.get("is_active", True) \
                or not auth.verify_password(password, row["password_hash"]):
            return self._send(401, {"error": "Incorrect email or password"})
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
