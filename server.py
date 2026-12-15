"""Time-tracking backend API — Python stdlib only (psycopg2 optional).

Run:  DATABASE_URL=postgresql://... AUTH_SECRET=long-random python3 server.py
Port: env PORT (default 8000). See README.md.

Endpoints (JSON; all except /health and /api/login need
'Authorization: Bearer <token>'):
  GET  /  (dashboard HTML)   GET  /dashboard (same)
  GET  /health
  POST /api/login                      {email, password} -> {token, user}
  GET  /api/me
  GET  /api/employees                  (manager+ see company, else self)
  GET  /api/employees/<id>/detail?month=YYYY-MM
                                        (manager+ anyone, employee own only;
                                        rate/amount sirf owner/admin ko)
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
#empDetailDaily,#empDetailProjects,#empDetailAttendance,#empDetailLeave{overflow-x:auto}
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
<div id="banner">Server jaag raha hai... pehli dafa khulne mein takreeban 1 minute lag sakta hai, intezaar karein.</div>

<!-- LOGIN -->
<div id="loginView" class="hidden">
  <div class="login-card">
    <div class="logo"><div class="mark">DM</div>
      <div><h1>DM Time Tracking</h1><div class="sub">Login karein apne account se</div></div></div>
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
        <a href="#dashboard" data-nav="dashboard" class="active"><span class="ico">▦</span> Dashboard</a>
        <a href="#timer" data-nav="timer"><span class="ico">◷</span> Mera Timer</a>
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
          <h2 id="pageTitle">Dashboard</h2>
          <div class="sub" id="todayLine"></div>
        </div>
      </div>

      <nav class="mobile-nav" aria-label="Main">
        <a href="#dashboard" data-nav="dashboard" class="active">Dashboard</a>
        <a href="#timer" data-nav="timer">Timer</a>
        <a href="#attendance" data-nav="attendance">Attendance</a>
        <a href="#reports" data-nav="reports">Report</a>
        <a href="#approvals" data-nav="approvals" id="approvalsNavMobile" class="hidden">Approvals</a>
        <a href="#leave" data-nav="leave">Leave</a>
        <a href="#screenshots" data-nav="screenshots">Screenshots</a>
        <a href="#employees" data-nav="employees">Employees</a>
        <a href="#projects" data-nav="projects">Projects</a>
        <a href="#payroll" data-nav="payroll" id="payrollNavMobile" class="hidden">Payroll</a>
      </nav>

      <!-- DASHBOARD — sirf overview: KPI + mukhtasar jhalak -->
      <section class="page-section active-section" id="section-dashboard" data-section="dashboard">
      <div class="kpis">
        <div class="kpi"><div class="l">Employees</div><div class="n" id="kEmployees">–</div><div class="hint">Team ke kul members</div></div>
        <div class="kpi"><div class="l">Projects</div><div class="n" id="kProjects">–</div><div class="hint">Active projects</div></div>
        <div class="kpi"><div class="l">Aaj ke Hours (sab)</div><div class="n teal num" id="kToday">–</div><div class="hint">Aaj approved time</div></div>
        <div class="kpi"><div class="l">Is Haftay ke Hours</div><div class="n teal num" id="kWeek">–</div><div class="hint">Peer se aaj tak</div></div>
        <div class="kpi"><div class="l">Pending Approvals</div><div class="n" id="kPending">–</div><div class="hint">Manual entries</div></div>
      </div>

      <div class="grid">
        <div class="card">
          <h2>Aaj ki Attendance</h2>
          <div class="card-sub">Kaun clock-in hai — mukhtasar jhalak</div>
          <div id="overviewAttendance" class="muted">Load ho raha hai...</div>
          <a class="summary-link" href="#attendance">Poori attendance dekho →</a>
        </div>
        <div class="card hidden" id="overviewApprovalsCard">
          <h2>Pending Approvals</h2>
          <div class="card-sub">Manual entries jin ka faisla baaki hai</div>
          <div id="overviewApprovals" class="muted">Load ho raha hai...</div>
          <a class="summary-link" href="#approvals">Approvals kholo →</a>
        </div>
        <div class="card">
          <h2>Hours Report — Khulasa</h2>
          <div class="card-sub">Is haftay sab se zyada kaam karne walay</div>
          <div id="overviewReport" class="muted">Load ho raha hai...</div>
          <a class="summary-link" href="#reports">Poori report dekho →</a>
        </div>
        <div class="card hidden" id="overviewProductivityCard">
          <h2>Productivity — Khulasa</h2>
          <div class="card-sub">Is haftay tracker activity aur productive waqt (andaza)</div>
          <div id="overviewProductivity" class="muted">Load ho raha hai...</div>
          <a class="summary-link" href="#reports">Poori productivity report dekho →</a>
        </div>
      </div>
      </section>

      <!-- MERA TIMER + MANUAL ENTRY -->
      <section class="page-section" id="section-timer" data-section="timer">
      <div class="grid">
        <div class="card timer-card" id="timerSection">
          <h2>Mera Timer</h2>
          <div class="card-sub">Project chuno aur kaam shuru karo</div>
          <div class="timer num" id="timerClock">00:00:00</div>
          <div class="timer-state" id="timerState"><span class="dot"></span><span id="timerStateText">Timer band hai</span></div>
          <label for="timerProject">Project</label><select id="timerProject"></select>
          <label for="timerTask">Task (optional)</label><input id="timerTask" placeholder="Masalan: Homepage design">
          <div class="row">
            <button id="timerStart">▶ Start</button>
            <button id="timerStop" class="danger" disabled>■ Stop</button>
          </div>
          <div id="timerMsg" class="msg"></div>
        </div>

        <div class="card">
          <h2>Manual Time Entry</h2>
          <div class="card-sub">Purana kaam baad mein darj karein — manager approve karega</div>
          <label for="manualProject">Project</label><select id="manualProject"></select>
          <div class="row">
            <div><label for="manualDate">Tareekh</label><input id="manualDate" type="date"></div>
            <div><label for="manualStart">Shuru</label><input id="manualStart" type="time" value="09:00"></div>
            <div><label for="manualEnd">Khatam</label><input id="manualEnd" type="time" value="17:00"></div>
          </div>
          <label for="manualNote">Note</label><input id="manualNote" placeholder="Kya kaam kiya?">
          <button id="manualBtn">Entry bhejo (approval ke liye)</button>
          <div id="manualMsg" class="msg"></div>
        </div>
      </div>
      </section>

      <!-- ATTENDANCE -->
      <section class="page-section" id="section-attendance" data-section="attendance">
        <div class="card" id="attendanceSection">
          <h2>Aaj ki Attendance</h2>
          <div class="card-sub">Kaun clock-in hai, kaun nahi</div>
          <div id="attendanceList" class="muted">Load ho raha hai...</div>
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
        <div class="card-sub">Date range chuno — hours, productivity aur
        attendance report usi range ki banegi. Sirf approved time ginna jata hai.</div>
        <div class="preset-row" id="reportPresets">
          <button type="button" class="ghost small" data-preset="today">Aaj</button>
          <button type="button" class="ghost small" data-preset="week">Is haftay</button>
          <button type="button" class="ghost small" data-preset="month">Is mahine</button>
          <button type="button" class="ghost small" data-preset="custom">Apni range</button>
        </div>
        <div class="payroll-controls">
          <div><label for="reportFrom">From</label><input id="reportFrom" type="date"></div>
          <div><label for="reportTo">To</label><input id="reportTo" type="date"></div>
          <button id="reportRunBtn">Report chalao</button>
          <button id="reportHoursCsvBtn" class="ghost">Hours CSV</button>
          <button id="reportProductivityCsvBtn" class="ghost">Productivity CSV</button>
        </div>
        <div id="reportMsg" class="msg"></div>
        <div class="kpis" id="reportKpis"></div>

        <h2 style="margin-top:6px">Roz ke Total Hours</h2>
        <div class="card-sub">Har din kul kitna approved kaam hua (sab employees)</div>
        <div id="reportDaily" class="muted">Load ho raha hai...</div>

        <h2 style="margin-top:24px">Employee ke Hours</h2>
        <div class="card-sub">Naam par click karo — us employee ki poori detail popup mein khulegi</div>
        <div id="reportEmployees" class="muted">Load ho raha hai...</div>

        <h2 style="margin-top:24px">Project ke Hours</h2>
        <div class="card-sub">Kis project par kitna waqt laga</div>
        <div id="reportProjects" class="muted">Load ho raha hai...</div>
      </div>

      <div class="card" id="productivitySection">
        <h2>Productivity Report</h2>
        <div class="card-sub">Desktop tracker ke activity % aur app usage se.
        Productive/unproductive app ke naam se <b>andaza</b> hai — kaam wali
        apps (Figma, VS Code, Excel) productive, social/video (YouTube,
        Facebook, TikTok) unproductive, browser neutral gina jata hai kyunke
        browser mein kaam bhi ho sakta hai.</div>
        <div id="productivityTable" class="muted">Load ho raha hai...</div>
        <h2 style="margin-top:24px">Sab se Zyada Istemal Hone Wali Apps</h2>
        <div class="card-sub">Classification andaza hai, pakki haqeeqat nahi</div>
        <div id="productivityApps" class="muted">Load ho raha hai...</div>
      </div>

      <div class="card" id="attendanceReportSection">
        <h2>Attendance Report</h2>
        <div class="card-sub">Mahine ki hazri — hazir din, chhutti din aur
        ghair hazir. Expected din Peer se Jumma (Mon-Fri) gine jate hain jo
        guzar chuke hain; ghair hazir woh expected din hain jin par na hazri
        hai na approved chhutti.</div>
        <div class="payroll-controls">
          <div><label for="attendanceMonth">Mahina</label>
            <input id="attendanceMonth" type="month"></div>
          <button id="attendanceReportBtn">Report chalao</button>
          <button id="attendanceCsvBtn" class="ghost">Attendance CSV</button>
        </div>
        <div id="attendanceReportTable" class="muted">Load ho raha hai...</div>
        <div id="attendanceReportMsg" class="msg"></div>
      </div>
      </section>

      <!-- APPROVALS -->
      <section class="page-section" id="section-approvals" data-section="approvals">
      <div class="card hidden" id="approvalsCard">
        <h2>Pending Approvals</h2>
        <div class="card-sub">Manual time entries jin ka faisla baaki hai</div>
        <div id="approvalsList" class="muted">Load ho raha hai...</div>
      </div>
      </section>

      <!-- LEAVE -->
      <section class="page-section" id="section-leave" data-section="leave">
      <div class="card" id="leaveSection">
        <h2>Leave (Chhutti)</h2>
        <div class="card-sub">Chhutti ki request bhejo — manager approve karega</div>
        <div class="row">
          <div><label for="leaveType">Type</label><select id="leaveType">
            <option value="casual">Casual</option>
            <option value="sick">Sick (bemaari)</option>
            <option value="annual">Annual (salaana)</option>
            <option value="other">Other</option></select></div>
          <div><label for="leaveStart">Shuru tareekh</label><input id="leaveStart" type="date"></div>
          <div><label for="leaveEnd">Aakhri tareekh</label><input id="leaveEnd" type="date"></div>
        </div>
        <label for="leaveReason">Wajah</label>
        <input id="leaveReason" placeholder="Masalan: ghar ka kaam / tabiyat kharab">
        <div class="row" style="align-items:center">
          <button id="leaveBtn">Leave request bhejo</button>
          <span class="muted" id="leaveDays" style="align-self:center"></span>
        </div>
        <div id="leaveMsg" class="msg"></div>

        <div id="leavePendingBox" class="hidden">
          <h2 style="margin-top:24px">Pending Leave Requests <span class="muted" id="leavePendingCount"></span></h2>
          <div class="card-sub">Team ki chhuttiyon ka faisla karo</div>
          <div id="leavePendingList" class="muted">Load ho raha hai...</div>
        </div>

        <h2 style="margin-top:24px">Meri Leave Requests</h2>
        <div id="myLeaveList" class="muted">Load ho raha hai...</div>

        <h2 style="margin-top:24px">Aane Wali Approved Chhuttiyan</h2>
        <div id="upcomingLeaveList" class="muted">Load ho raha hai...</div>
      </div>
      </section>

      <!-- EMPLOYEES -->
      <section class="page-section" id="section-employees" data-section="employees">
        <div class="card" id="employeesSection">
          <h2>Employees</h2>
          <div class="card-sub">Team ke tamam members</div>
          <div id="employeesTable" class="muted">Load ho raha hai...</div>
          <div id="addUserBox" class="hidden">
            <label for="nuName">Naya employee — naam</label><input id="nuName">
            <div class="row">
              <div><label for="nuEmail">Email</label><input id="nuEmail" type="email"></div>
              <div><label for="nuPassword">Password</label><input id="nuPassword" type="text"></div>
              <div><label for="nuRole">Role</label><select id="nuRole">
                <option value="employee">Employee</option>
                <option value="manager">Manager</option>
                <option value="admin">Admin</option></select></div>
            </div>
            <button id="addUserBtn">Employee banao</button>
            <div id="nuMsg" class="msg"></div>
          </div>
        </div>
      </section>

      <!-- PROJECTS -->
      <section class="page-section" id="section-projects" data-section="projects">
        <div class="card" id="projectsSection">
          <h2>Projects</h2>
          <div class="card-sub">Projects aur un ke tasks</div>
          <div id="projectsList" class="muted">Load ho raha hai...</div>
          <div id="addProjectBox" class="hidden">
            <div class="row">
              <div><label for="npName">Naya project</label><input id="npName" placeholder="Project ka naam"></div>
              <div><label for="npClient">Client</label><input id="npClient" placeholder="Client ka naam"></div>
            </div>
            <button id="addProjectBtn">Project banao</button>
            <div id="npMsg" class="msg"></div>
          </div>
          <div id="tasksBox"></div>
        </div>
      </section>

      <!-- PAYROLL (sirf owner/admin) -->
      <section class="page-section" id="section-payroll" data-section="payroll">
      <div class="card hidden" id="payrollSection">
        <h2>Payroll</h2>
        <div class="card-sub">Sirf owner/admin ke liye — approved hours x hourly rate = banti hui raqam</div>

        <h2 style="margin-top:6px">Hourly Rates</h2>
        <div class="card-sub">Har employee ka rate set karo, phir Save dabao. Currency default PKR hai.</div>
        <div id="payrollRatesTable" class="muted">Load ho raha hai...</div>
        <div class="row">
          <button id="payrollSaveRatesBtn">Rates save karo</button>
          <button id="payrollDummyRatesBtn" class="ghost">Dummy rates bhar do</button>
        </div>
        <div id="payrollRatesMsg" class="msg"></div>

        <h2 style="margin-top:24px">Payroll Report</h2>
        <div class="card-sub">Mahina chuno ya apni date range do — sirf approved time ginna jayega</div>
        <div class="payroll-controls">
          <div><label for="payrollMonth">Mahina</label><input id="payrollMonth" type="month"></div>
          <div><label for="payrollFrom">From</label><input id="payrollFrom" type="date"></div>
          <div><label for="payrollTo">To</label><input id="payrollTo" type="date"></div>
          <button id="payrollReportBtn">Report chalao</button>
          <button id="payrollCsvBtn" class="ghost">CSV download</button>
        </div>
        <div id="payrollReportTable" class="muted">Report load ho rahi hai...</div>
        <div id="payrollMsg" class="msg"></div>
      </div>
      </section>

      <!-- SCREENSHOTS -->
      <section class="page-section" id="section-screenshots" data-section="screenshots">
      <div class="card" id="screenshotsSection">
        <div class="shots-head">
          <div>
            <h2>Screenshots</h2>
            <div class="card-sub" style="margin-bottom:0">Desktop tracker se aayi taaza screenshots (tasveer par click = bari)</div>
          </div>
          <label><input type="checkbox" id="shotBlurToggle" checked> Blur rakho (privacy)</label>
        </div>
        <div id="screenshotsGrid" class="muted" style="margin-top:14px">Load ho raha hai...</div>
      </div>
      </section>

      <p class="footer-note">DM Time Tracking — data asal database (Neon) se aa raha hai.
      Free server so jata hai, pehli request slow ho sakti hai.</p>
    </main>
  </div>
</div>

<!-- EMPLOYEE DETAIL POPUP — naam par click = sirf usi ki detail, bara popup -->
<div id="employeeDetailModal" class="modal-overlay hidden" role="dialog"
     aria-modal="true" aria-labelledby="empDetailName">
  <div class="modal-box">
    <div class="modal-head">
      <div class="detail-head">
        <div class="detail-person">
          <div class="avatar" id="empDetailAvatar">–</div>
          <div>
            <h2 id="empDetailName">Employee Detail</h2>
            <div class="muted" id="empDetailMeta"></div>
          </div>
        </div>
        <div class="detail-controls">
          <div><label for="empDetailMonth">Mahina</label>
            <input id="empDetailMonth" type="month"></div>
          <button id="empDetailClose" class="modal-close" type="button"
                  aria-label="Band karo" title="Band karo (Esc)">✕</button>
        </div>
      </div>
      <div id="empDetailMsg" class="msg"></div>
    </div>

    <div class="modal-body" id="empDetailBody">
      <div class="kpis" id="empDetailKpis"></div>

      <div id="empDetailPay"></div>

      <div class="grid">
        <div class="card">
          <h2>Roz ke Hours</h2>
          <div class="card-sub">Is mahine har din kitna approved kaam hua</div>
          <div id="empDetailDaily" class="muted">Load ho raha hai...</div>
        </div>
        <div class="card">
          <h2>Projects par Waqt</h2>
          <div class="card-sub">Kis project par kitne ghante lage</div>
          <div id="empDetailProjects" class="muted">Load ho raha hai...</div>
          <div id="empDetailActivity"></div>
        </div>
      </div>

      <div class="card">
        <h2>Attendance — Is Mahine</h2>
        <div class="card-sub">Kis din clock in/out hua</div>
        <div id="empDetailAttendance" class="muted">Load ho raha hai...</div>
      </div>

      <div class="card">
        <h2>Chhuttiyan (Leave)</h2>
        <div class="card-sub" id="empDetailLeaveSummary"></div>
        <div id="empDetailLeave" class="muted">Load ho raha hai...</div>
      </div>

      <div class="card">
        <div class="shots-head">
          <div>
            <h2>Taaza Screenshots</h2>
            <div class="card-sub" style="margin-bottom:0">Desktop tracker se aayi aakhri screenshots (tasveer par click = bari)</div>
          </div>
          <label><input type="checkbox" id="empDetailBlur" checked> Blur rakho (privacy)</label>
        </div>
        <div id="empDetailShots" class="muted" style="margin-top:14px">Load ho raha hai...</div>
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
  var days = ['Itwaar','Peer','Mangal','Budh','Jumerat','Jumma','Hafta'];
  var now = new Date();
  $('todayLine').textContent = days[now.getDay()] + ', ' + isoDate(now) + ' — asal data live hai';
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
  $('overviewApprovalsCard').classList.toggle('hidden', !manager);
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
  loadEmployees(); loadProjects(); loadReport(); loadApprovals(); loadAttendance();
  loadScreenshots(); loadLeave(); loadReports(); loadAttendanceReport();
  loadProductivityOverview();
  if(isAdmin()) loadPayroll();
}

/* Section navigation — sidebar click = sirf woh section, scroll nahi.
   Hash routing: #dashboard #timer #attendance #reports #approvals
   #leave #screenshots #employees #projects #payroll */
var SECTION_TITLES = {
  dashboard:'Dashboard', timer:'Mera Timer', attendance:'Attendance',
  reports:'Reports', approvals:'Approvals', leave:'Leave (Chhutti)',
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
  if(name === 'dashboard'){ loadReport(); loadAttendance(); loadApprovals(); loadProductivityOverview(); }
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

/* Employee detail — naam par click = bara popup, sirf usi ki detail */
var currentDetailUserId = null;
function empLink(userId, name){
  if(userId == null) return esc(name);
  return '<a href="#" class="emp-link" data-emp-detail="' + esc(userId) +
    '" title="Poori detail dekho">' + esc(name) + '</a>';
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
function openEmployeeDetail(userId){
  currentDetailUserId = userId;
  var now = new Date();
  if(!$('empDetailMonth').value)
    $('empDetailMonth').value = now.getFullYear() + '-' + pad(now.getMonth()+1);
  /* Popup kholo — peeche wala page wahin ruk jaye, scroll na ho */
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
  /* Page ki scroll position waisi ki waisi — hum ne usay chhua hi nahi */
}
function loadEmployeeDetail(){
  if(currentDetailUserId == null) return;
  var month = $('empDetailMonth').value;
  setMsg('empDetailMsg', 'Detail load ho rahi hai...', true);
  api('/api/employees/' + currentDetailUserId + '/detail?month=' +
      encodeURIComponent(month)).then(function(r){
    if(!r.ok){
      setMsg('empDetailMsg', 'Detail load nahi hui: ' +
        (r.data.error || r.status), false);
      return;
    }
    setMsg('empDetailMsg', '', true);
    renderEmployeeDetail(r.data);
  }).catch(function(){
    setMsg('empDetailMsg', 'Server tak nahi pahuncha, dobara try karo.', false);
  });
}
function renderEmployeeDetail(d){
  var emp = d.employee || {}, s = d.summary || {};
  $('empDetailAvatar').textContent = initials(emp.name);
  $('empDetailName').textContent = emp.name || 'Employee';
  $('empDetailMeta').innerHTML = esc(emp.email || '') +
    ' &nbsp;<span class="badge ' + esc(emp.role) + '">' + esc(emp.role) +
    '</span> &nbsp;•&nbsp; ' + esc(d.from) + ' se ' + esc(d.to) + ' tak';
  var kpis = [
    ['Kul Hours (mahina)', Number(s.total_hours || 0).toFixed(2) + 'h',
     (s.approved_entries || 0) + ' approved entries'],
    ['Kaam walay Din', s.working_days || 0,
     'Rozana average ' + Number(s.avg_hours_per_working_day || 0).toFixed(2) + 'h'],
    ['Hazir Din (attendance)', s.present_days || 0, 'Clock-in walay din'],
    ['Pending Hours', Number(s.pending_hours || 0).toFixed(2) + 'h',
     (s.pending_entries || 0) + ' entries approval ke intezaar mein']
  ];
  if(d.leave) kpis.push(['Approved Chhutti (mahina)',
    (d.leave.month_approved_days || 0) + ' din',
    'Saal bhar: ' + (d.leave.year_approved_days || 0) + ' din • Pending: ' +
    (d.leave.pending_requests || 0) + ' request']);
  $('empDetailKpis').innerHTML = kpis.map(function(k){
    return '<div class="kpi"><div class="l">' + esc(k[0]) +
      '</div><div class="n teal num">' + esc(k[1]) +
      '</div><div class="hint">' + esc(k[2]) + '</div></div>';
  }).join('');

  /* Paise — sirf owner/admin ko API deta hai, baakiyon ko card hi nahi */
  if(d.pay){
    if(d.pay.rate_set){
      $('empDetailPay').innerHTML =
        '<div class="kpis"><div class="kpi"><div class="l">Hourly Rate</div>' +
        '<div class="n num">' + fmtMoney(d.pay.hourly_rate, d.pay.currency) +
        '</div><div class="hint">Per hour</div></div>' +
        '<div class="kpi"><div class="l">Is Mahine ke Paise</div>' +
        '<div class="n teal num">' + fmtMoney(d.pay.amount, d.pay.currency) +
        '</div><div class="hint">' + Number(d.pay.hours || 0).toFixed(2) +
        'h x ' + fmtMoney(d.pay.hourly_rate, d.pay.currency) + '</div></div></div>';
    } else {
      $('empDetailPay').innerHTML =
        '<div class="warn-box">Is employee ka <b>rate set nahi</b> hai, ' +
        'is liye paise nahi ginne gaye. <a href="#payroll" ' +
        'onclick="closeEmployeeDetail()">Payroll</a> section mein hourly ' +
        'rate set karo, phir yahan raqam ' +
        'khud aa jayegi.</div>';
    }
  } else $('empDetailPay').innerHTML = '';

  /* Roz ke hours — chart + table (sirf kaam walay din table mein) */
  var daily = d.daily || [];
  var maxDay = Math.max.apply(null, daily.map(function(x){
    return x.seconds || 0; }).concat([1]));
  var chart = '<div class="daily-chart">' + daily.map(function(x){
    var h = Math.max(2, Math.round((x.seconds || 0) / maxDay * 82));
    return '<div class="col" title="' + esc(x.date) + ': ' +
      Number(x.hours || 0).toFixed(2) + 'h"><i style="height:' + h +
      'px"></i><span>' + esc(String(x.date).slice(8)) + '</span></div>';
  }).join('') + '</div>';
  var worked = daily.filter(function(x){ return x.seconds > 0; });
  $('empDetailDaily').innerHTML = chart + (worked.length ?
    '<table><tr><th>Tareekh</th><th>Hours</th><th></th></tr>' +
    worked.map(function(x){
      return '<tr><td>' + esc(x.date) + '</td><td class="num">' +
        Number(x.hours || 0).toFixed(2) + 'h</td>' +
        '<td><div class="bar"><i style="width:' +
        Math.round(x.seconds / maxDay * 100) + '%"></i></div></td></tr>';
    }).join('') + '</table>'
    : 'Is mahine abhi koi approved kaam nahi.');

  var projects = d.projects || [];
  var maxProj = Math.max.apply(null, projects.map(function(p){
    return p.seconds || 0; }).concat([1]));
  $('empDetailProjects').innerHTML = projects.length ?
    '<table><tr><th>Project</th><th>Hours</th><th></th></tr>' +
    projects.map(function(p){
      return '<tr><td>' + esc(p.name) + '</td><td class="num">' +
        Number(p.hours || 0).toFixed(2) + 'h</td>' +
        '<td><div class="bar"><i style="width:' +
        Math.round(p.seconds / maxProj * 100) + '%"></i></div></td></tr>';
    }).join('') + '</table>'
    : 'Is mahine kisi project par approved time nahi.';

  /* Activity / productivity — data ho tabhi dikhao */
  if(d.activity){
    var act = d.activity, bits = [];
    if(act.avg_activity_percent != null)
      bits.push('Average activity: <b>' + esc(act.avg_activity_percent) + '%</b>');
    if(act.productive_percent != null)
      bits.push('Productive waqt: <b>' + esc(act.productive_percent) + '%</b>');
    var apps = (act.top_apps || []).map(function(a){
      return '<tr><td>' + esc(a.app_name) + '</td><td class="num">' +
        Number(a.hours || 0).toFixed(2) + 'h</td></tr>'; }).join('');
    $('empDetailActivity').innerHTML =
      '<h2 style="margin-top:20px">Activity / Productivity</h2>' +
      '<div class="card-sub">Desktop tracker se</div>' +
      (bits.length ? '<p>' + bits.join(' &nbsp;•&nbsp; ') + '</p>' : '') +
      (apps ? '<table><tr><th>App</th><th>Waqt</th></tr>' + apps + '</table>' : '');
  } else $('empDetailActivity').innerHTML = '';

  var att = d.attendance || [];
  $('empDetailAttendance').innerHTML = att.length ?
    '<table><tr><th>Tareekh</th><th>Clock In</th><th>Clock Out</th><th>Status</th></tr>' +
    att.map(function(a){
      return '<tr><td>' + esc(a.work_date) + '</td><td>' + fmtTime(a.clock_in) +
        '</td><td>' + fmtTime(a.clock_out) + '</td><td><span class="status-' +
        esc(a.status) + '">' + esc(a.status) + '</span></td></tr>';
    }).join('') + '</table>'
    : 'Is mahine attendance ka koi record nahi.';

  if(d.leave){
    $('empDetailLeaveSummary').textContent =
      'Is mahine approved: ' + (d.leave.month_approved_days || 0) +
      ' din • Is saal approved: ' + (d.leave.year_approved_days || 0) +
      ' din • Pending: ' + (d.leave.pending_requests || 0) + ' request (' +
      (d.leave.pending_days || 0) + ' din)';
    var reqs = d.leave.requests || [];
    $('empDetailLeave').innerHTML = reqs.length ? leaveTable(reqs, false) :
      'Is saal koi leave request nahi.';
  }

  renderShotGrid($('empDetailShots'), d.screenshots || [],
                 $('empDetailBlur').checked,
                 'Abhi is employee ka koi screenshot nahi aaya.');
}
/* Popup band karne ke teen tareeqay: X button, bahar dhundli jagah, Esc */
$('empDetailClose').onclick = closeEmployeeDetail;
$('employeeDetailModal').addEventListener('click', function(e){
  if(e.target === this) closeEmployeeDetail();
});
document.addEventListener('keydown', function(e){
  if(e.key === 'Escape' || e.keyCode === 27) closeEmployeeDetail();
});
$('empDetailMonth').addEventListener('change', loadEmployeeDetail);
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
    $('kEmployees').textContent = rows.length;
    var html = '<table><tr><th>Naam</th><th>Email</th><th>Role</th><th></th></tr>';
    rows.forEach(function(u){
      html += '<tr><td><span class="emp"><span class="avatar">' +
        esc(initials(u.name)) +
        '</span>' + empLink(u.id, u.name) + '</span></td><td>' + esc(u.email) +
        '</td><td><span class="badge ' + esc(u.role) + '">' + esc(u.role) +
        '</span></td><td><button class="ghost small" data-emp-detail="' + u.id +
        '">Detail</button></td></tr>';
    });
    $('employeesTable').innerHTML = html + '</table>' +
      '<p class="muted" style="margin-top:8px">Naam par click karo — ' +
      'us employee ki poori detail bare popup mein khul jayegi.</p>';
    bindEmpLinks();
  }).catch(function(){ $('employeesTable').textContent = 'Employees load nahi hue.'; });
}

function fillProjectSelects(){
  var opts = projectsCache.map(function(p){
    return '<option value="' + p.id + '">' + esc(p.name) + '</option>'; }).join('');
  $('timerProject').innerHTML = opts || '<option value="">Koi project nahi</option>';
  $('manualProject').innerHTML = opts || '<option value="">Koi project nahi</option>';
}
function loadProjects(){
  return api('/api/projects').then(function(r){
    if(!r.ok) return;
    projectsCache = r.data.projects || [];
    $('kProjects').textContent = projectsCache.length;
    fillProjectSelects();
    if(!projectsCache.length){ $('projectsList').textContent = 'Abhi koi project nahi.'; return; }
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
  }).catch(function(){ $('projectsList').textContent = 'Projects load nahi hue.'; });
}
function loadTasks(pid, name){
  api('/api/projects/' + pid + '/tasks').then(function(r){
    var tasks = (r.data && r.data.tasks) || [];
    var html = '<h2 style="margin-top:16px">' + esc(name) + ' — Tasks</h2>';
    if(tasks.length){
      html += '<table><tr><th>Task</th><th>Status</th></tr>' + tasks.map(function(t){
        return '<tr><td>' + esc(t.title) + '</td><td>' +
          (t.is_done ? 'Ho gaya' : 'Chal raha hai') + '</td></tr>'; }).join('') + '</table>';
    } else html += '<p class="muted">Abhi koi task nahi.</p>';
    html += '<div class="row"><input id="newTask" placeholder="Naya task likho">' +
      '<button class="small" id="addTaskBtn" style="flex:0 0 auto">Task dalo</button></div>' +
      '<div id="taskMsg" class="msg"></div>';
    $('tasksBox').innerHTML = html;
    $('addTaskBtn').onclick = function(){
      var title = $('newTask').value.trim();
      if(!title) return;
      api('/api/projects/' + pid + '/tasks', {method:'POST', body:{title:title}})
        .then(function(rr){
          if(rr.ok) loadTasks(pid, name);
          else setMsg('taskMsg', 'Masla: ' + (rr.data.error || rr.status), false);
        });
    };
  });
}

function loadReport(){
  var now = new Date();
  var monday = new Date(now); monday.setDate(now.getDate() - ((now.getDay() + 6) % 7));
  var path = '/api/reports/hours?from=' + isoDate(monday) + '&to=' + isoDate(now) + '&group=day';
  return api(path).then(function(r){
    if(!r.ok){ $('overviewReport').textContent = 'Report load nahi hui.'; return; }
    var rows = r.data.report || [];
    var today = isoDate(now), perUser = {}, todayTotal = 0, weekTotal = 0;
    rows.forEach(function(row){
      var u = perUser[row.user_id] || (perUser[row.user_id] =
        {id: row.user_id, name: row.name, today:0, week:0});
      u.week += row.seconds; weekTotal += row.seconds;
      if(row.period === today){ u.today += row.seconds; todayTotal += row.seconds; }
    });
    $('kToday').textContent = fmtHours(todayTotal);
    $('kWeek').textContent = fmtHours(weekTotal);
    var list = Object.keys(perUser).map(function(k){ return perUser[k]; })
      .sort(function(a,b){ return b.week - a.week; });
    if(!list.length){
      $('overviewReport').textContent = 'Is haftay abhi koi approved time nahi.';
      return;
    }
    $('overviewReport').innerHTML = '<table><tr><th>Employee</th><th>Aaj</th>' +
      '<th>Is haftay</th></tr>' + list.slice(0, 5).map(function(u){
        return '<tr><td>' + empLink(u.id, u.name) + '</td><td>' +
          fmtHours(u.today) + '</td><td>' + fmtHours(u.week) + '</td></tr>';
      }).join('') + '</table>';
    bindEmpLinks();
  }).catch(function(){
    $('overviewReport').textContent = 'Report load nahi hui.';
  });
}

function loadApprovals(){
  if(!me || ['owner','admin','manager'].indexOf(me.role) < 0){ $('kPending').textContent = '—'; return; }
  return api('/api/approvals').then(function(r){
    if(!r.ok) return;
    var rows = r.data.pending || [];
    $('kPending').textContent = rows.length;
    $('overviewApprovals').innerHTML = rows.length ?
      '<p style="margin:0"><b>' + rows.length + '</b> manual ' +
      (rows.length === 1 ? 'entry' : 'entries') +
      ' faislay ke intezaar mein hai — ' +
      rows.slice(0, 3).map(function(row){ return esc(row.name); }).join(', ') +
      (rows.length > 3 ? ' aur baaki' : '') + '.</p>' :
      'Koi pending entry nahi. Sab approve hai.';
    if(!rows.length){ $('approvalsList').textContent = 'Koi pending entry nahi. Sab approve hai.'; return; }
    var html = '<table><tr><th>Employee</th><th>Tareekh</th><th>Hours</th><th>Note</th><th></th></tr>';
    rows.forEach(function(row){
      html += '<tr><td>' + empLink(row.user_id, row.name) + '</td><td>' +
        esc(String(row.started_at || '').slice(0,10)) + ' ' + fmtTime(row.started_at) +
        '</td><td>' + fmtHours(row.duration_seconds || 0) + '</td><td>' + esc(row.note || '—') +
        '</td><td><button class="small" data-approve="' + row.id + '">Approve</button> ' +
        '<button class="small danger" data-reject="' + row.id + '">Reject</button></td></tr>';
    });
    $('approvalsList').innerHTML = html + '</table>';
    bindEmpLinks();
    function decide(id, decision){
      api('/api/approvals/' + id, {method:'POST', body:{decision:decision}})
        .then(function(){ loadApprovals(); loadReport(); });
    }
    Array.prototype.forEach.call(document.querySelectorAll('[data-approve]'), function(b){
      b.onclick = function(){ decide(b.getAttribute('data-approve'), 'approved'); }; });
    Array.prototype.forEach.call(document.querySelectorAll('[data-reject]'), function(b){
      b.onclick = function(){ decide(b.getAttribute('data-reject'), 'rejected'); }; });
  });
}

var LEAVE_TYPE_LABELS = {casual:'Casual', sick:'Sick (bemaari)',
  annual:'Annual (salaana)', other:'Other'};
function isManager(){ return !!(me && ['owner','admin','manager'].indexOf(me.role) >= 0); }
function leaveDaysCount(start, end){
  var a = new Date(start + 'T00:00:00'), b = new Date(end + 'T00:00:00');
  if(isNaN(a) || isNaN(b)) return null;
  return Math.round((b - a) / 86400000) + 1;
}
function updateLeaveDays(){
  var days = leaveDaysCount($('leaveStart').value, $('leaveEnd').value);
  $('leaveDays').textContent = (days === null) ? '' :
    (days < 1 ? 'Aakhri tareekh shuru se pehle hai!' :
      'Kul ' + days + (days === 1 ? ' din' : ' din') + ' ki chhutti');
}
function leaveTable(rows, showName){
  var html = '<table><tr>' + (showName ? '<th>Employee</th>' : '') +
    '<th>Tareekh</th><th>Din</th><th>Type</th><th>Wajah</th><th>Status</th></tr>';
  rows.forEach(function(r){
    var extra = '';
    if(r.status === 'rejected' && r.decision_note)
      extra = '<br><span class="muted">Reject wajah: ' + esc(r.decision_note) + '</span>';
    else if(r.decided_by_name && r.status !== 'pending')
      extra = '<br><span class="muted">Faisla: ' + esc(r.decided_by_name) + '</span>';
    html += '<tr>' + (showName ? '<td>' + empLink(r.user_id, r.name) + '</td>' : '') +
      '<td>' + esc(r.start_date) + ' se ' + esc(r.end_date) + '</td><td>' +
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
      $('myLeaveList').textContent = 'Leave requests load nahi hueen.';
      $('upcomingLeaveList').textContent = '—';
      return;
    }
    var rows = r.data.leave_requests || [];
    var today = isoDate(new Date());
    var mine = rows.filter(function(x){ return me && x.user_id === me.id; });
    $('myLeaveList').innerHTML = mine.length ? leaveTable(mine, false) :
      'Abhi koi leave request nahi bheji.';
    var upcoming = rows.filter(function(x){
      return x.status === 'approved' && String(x.end_date) >= today;
    }).sort(function(a, b){ return String(a.start_date) < String(b.start_date) ? -1 : 1; });
    $('upcomingLeaveList').innerHTML = upcoming.length ?
      leaveTable(upcoming, isManager()) : 'Aane wali koi approved chhutti nahi.';
    var pending = rows.filter(function(x){ return x.status === 'pending'; });
    $('leavePendingBox').classList.toggle('hidden', !isManager());
    if(isManager()){
      $('leavePendingCount').textContent = pending.length ? '(' + pending.length + ')' : '';
      if(!pending.length){
        $('leavePendingList').textContent = 'Koi pending leave request nahi.';
      } else {
        var html = '<table><tr><th>Employee</th><th>Tareekh</th><th>Din</th>' +
          '<th>Type</th><th>Wajah</th><th></th></tr>';
        pending.forEach(function(row){
          html += '<tr><td>' + empLink(row.user_id, row.name) + '</td><td>' + esc(row.start_date) +
            ' se ' + esc(row.end_date) + '</td><td>' + esc(row.days) + '</td><td>' +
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
            note = window.prompt('Reject karne ki wajah likho (employee ko nazar aayegi):');
            if(note === null) return;
            note = note.trim();
            if(!note){ setMsg('leaveMsg', 'Reject ke liye wajah lazmi hai.', false); return; }
          }
          api('/api/leave/' + id, {method:'POST', body:{decision:decision, note:note}})
            .then(function(rr){
              if(rr.ok){ setMsg('leaveMsg', 'Faisla ho gaya: ' + decision, true); loadLeave(); }
              else setMsg('leaveMsg', 'Masla: ' + (rr.data.error || rr.status), false);
            });
        }
        Array.prototype.forEach.call(document.querySelectorAll('[data-leave-approve]'), function(b){
          b.onclick = function(){ decideLeave(b.getAttribute('data-leave-approve'), 'approved'); }; });
        Array.prototype.forEach.call(document.querySelectorAll('[data-leave-reject]'), function(b){
          b.onclick = function(){ decideLeave(b.getAttribute('data-leave-reject'), 'rejected'); }; });
      }
    }
    bindEmpLinks();
  }).catch(function(){ $('myLeaveList').textContent = 'Leave requests load nahi hueen.'; });
}
$('leaveStart').addEventListener('change', updateLeaveDays);
$('leaveEnd').addEventListener('change', updateLeaveDays);
$('leaveBtn').onclick = function(){
  var start = $('leaveStart').value, end = $('leaveEnd').value;
  var days = leaveDaysCount(start, end);
  if(!start || !end){ setMsg('leaveMsg', 'Dono tareekhen chuno.', false); return; }
  if(days === null || days < 1){
    setMsg('leaveMsg', 'Aakhri tareekh shuru tareekh se pehle nahi ho sakti.', false); return;
  }
  $('leaveBtn').disabled = true;
  api('/api/leave', {method:'POST', body:{start_date:start, end_date:end,
      leave_type:$('leaveType').value, reason:$('leaveReason').value.trim()}})
    .then(function(r){
      $('leaveBtn').disabled = false;
      if(r.ok){
        setMsg('leaveMsg', 'Leave request bhej di gayi (' + days +
          ' din). Manager ke faislay ka intezaar karo.', true);
        $('leaveReason').value = '';
        loadLeave();
      } else setMsg('leaveMsg', 'Masla: ' + (r.data.error || r.status), false);
    })
    .catch(function(){
      $('leaveBtn').disabled = false;
      setMsg('leaveMsg', 'Server tak nahi pahuncha, dobara try karo.', false);
    });
};

function loadAttendance(){
  return api('/api/attendance?date=' + isoDate(new Date())).then(function(r){
    if(!r.ok) return;
    var rows = r.data.attendance || [];
    if(!rows.length){
      $('attendanceList').textContent = 'Aaj abhi kisi ne clock-in nahi kiya.';
      $('overviewAttendance').textContent = 'Aaj abhi kisi ne clock-in nahi kiya.';
      return;
    }
    var present = rows.filter(function(a){ return a.clock_in; });
    $('overviewAttendance').innerHTML =
      '<p style="margin:0 0 8px"><b>' + present.length + '</b> employees aaj hazir hain.</p>' +
      present.slice(0, 5).map(function(a){
        return '<div><span class="pill' + (a.clock_in && !a.clock_out ? ' on' : '') +
          '"></span>' + empLink(a.user_id, a.name || ('User ' + a.user_id)) +
          ' <span class="muted">' + fmtTime(a.clock_in) + ' se</span></div>';
      }).join('');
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
      : '<img alt="screenshot (tasveer nahi, sirf record)">';
    var when = String(s.taken_at || '').slice(0, 10) + ' ' + fmtTime(s.taken_at);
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
    if(!r.ok){ box.textContent = 'Screenshots load nahi hue.'; return; }
    renderShotGrid(box, r.data.screenshots || [], $('shotBlurToggle').checked,
      'Abhi koi screenshot nahi aaya. Desktop tracker mein ' +
      'Settings se screenshots ON kar ke timer chalao, phir yahan nazar aayega.');
  }).catch(function(){ $('screenshotsGrid').textContent = 'Screenshots load nahi hue.'; });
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
    setMsg('reportMsg', 'Date range sahi chuno — To, From se pehle nahi ho sakta.', false);
    return Promise.resolve();
  }
  setMsg('reportMsg', '', true);
  var qs = '?from=' + encodeURIComponent(range.from) +
           '&to=' + encodeURIComponent(range.to);
  return Promise.all([
    api('/api/reports/summary' + qs).then(function(r){
      if(!r.ok){
        $('reportEmployees').textContent =
          'Hours report load nahi hui: ' + (r.data.error || r.status);
        return;
      }
      hoursReportCache = r.data;
      renderHoursReport(r.data);
    }).catch(function(){
      $('reportEmployees').textContent = 'Hours report load nahi hui.';
    }),
    api('/api/reports/productivity' + qs).then(function(r){
      if(!r.ok){
        $('productivityTable').textContent =
          'Productivity report load nahi hui: ' + (r.data.error || r.status);
        return;
      }
      productivityReportCache = r.data;
      renderProductivityReport(r.data);
    }).catch(function(){
      $('productivityTable').textContent = 'Productivity report load nahi hui.';
    })
  ]);
}
function renderHoursReport(d){
  var emps = d.employees || [], projs = d.projects || [], daily = d.daily || [];
  var prod = productivityReportCache;
  var kpis = [
    ['Kul Hours', Number(d.total_hours || 0).toFixed(2) + 'h',
     esc(d.from) + ' se ' + esc(d.to) + ' tak'],
    ['Employees', emps.length, 'Report mein shamil'],
    ['Projects', projs.length, 'Jin par kaam hua'],
    ['Average Activity',
     (prod && prod.avg_activity_percent != null)
       ? prod.avg_activity_percent + '%' : '—',
     (prod && prod.has_data) ? 'Tracker screenshots se'
                             : 'Tracker data aayega to dikhega']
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
      return '<div class="col" title="' + esc(x.date) + ': ' +
        Number(x.hours || 0).toFixed(2) + 'h (' + x.employees +
        ' employees)"><i style="height:' + h + 'px"></i><span>' +
        esc(String(x.date).slice(8)) + '</span></div>';
    }).join('') + '</div>' : 'Is range mein koi din nahi.';

  var maxEmp = Math.max.apply(null, emps.map(function(u){
    return u.seconds || 0; }).concat([1]));
  $('reportEmployees').innerHTML = emps.length ?
    '<table><tr><th>Employee</th><th>Hours</th><th>Entries</th>' +
    '<th>Kaam walay Din</th><th>Rozana Average</th><th></th></tr>' +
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
    : 'Is range mein koi employee nahi.';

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
    : 'Is range mein kisi project par approved time nahi.';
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
      'Abhi productivity data nahi hai. Desktop tracker se screenshots ' +
      'aur app usage aayega to yahan har employee ki average activity ' +
      'aur productive waqt nazar aayega.';
    $('productivityApps').textContent = 'Abhi koi app usage data nahi.';
    if(hoursReportCache) renderHoursReport(hoursReportCache);
    return;
  }
  var emps = d.employees || [];
  $('productivityTable').innerHTML =
    '<p style="margin:0 0 12px">Sab ki average activity: <b>' +
    (d.avg_activity_percent == null ? '—' : d.avg_activity_percent + '%') +
    '</b> &nbsp;•&nbsp; Productive waqt: <b>' +
    (d.productive_percent == null ? '—' : d.productive_percent + '%') +
    '</b> &nbsp;•&nbsp; Unproductive: <b>' +
    (d.unproductive_percent == null ? '—' : d.unproductive_percent + '%') +
    '</b> <span class="muted">(andaza, app ke naam se)</span></p>' +
    '<table><tr><th>Employee</th><th>Average Activity</th>' +
    '<th>App Waqt</th><th>Productive</th><th>Unproductive</th>' +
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
    '<table><tr><th>App</th><th>Waqt</th><th>Employees</th>' +
    '<th>Classification (andaza)</th><th></th></tr>' +
    apps.map(function(a){
      return '<tr><td>' + esc(a.app_name) + '</td><td class="num">' +
        Number(a.hours || 0).toFixed(2) + 'h</td><td>' + a.employees +
        '</td><td>' + classBadge(a.classification) + '</td>' +
        '<td><div class="bar"><i style="width:' +
        Math.round((a.seconds || 0) / maxApp * 100) + '%"></i></div></td></tr>';
    }).join('') + '</table>'
    : 'Abhi koi app usage data nahi.';
  bindEmpLinks();
  if(hoursReportCache) renderHoursReport(hoursReportCache);
}
function loadAttendanceReport(){
  initReportControls();
  var month = $('attendanceMonth').value;
  if(!/^\d{4}-\d{2}$/.test(month)){
    setMsg('attendanceReportMsg', 'Mahina chuno.', false);
    return Promise.resolve();
  }
  setMsg('attendanceReportMsg', '', true);
  return api('/api/reports/attendance?month=' + encodeURIComponent(month))
    .then(function(r){
      var box = $('attendanceReportTable');
      if(!r.ok){
        box.textContent = 'Attendance report load nahi hui: ' +
          (r.data.error || r.status);
        return;
      }
      attendanceReportCache = r.data;
      var rows = r.data.employees || [];
      box.innerHTML = rows.length ?
        '<table><tr><th>Employee</th><th>Hazir Din</th><th>Late</th>' +
        '<th>Chhutti Din</th><th>Ghair Hazir</th><th>Expected Din</th></tr>' +
        rows.map(function(u){
          return '<tr><td>' + empLink(u.user_id, u.name) + '</td><td>' +
            u.present_days + '</td><td>' + u.late_days + '</td><td>' +
            u.leave_days + '</td><td>' + u.absent_days + '</td><td>' +
            u.expected_days + '</td></tr>';
        }).join('') + '</table>' +
        '<p class="muted" style="margin-top:10px">' + esc(r.data.from) +
        ' se ' + esc(r.data.to) + ' tak. ' + esc(r.data.note || '') + '</p>'
        : 'Is mahine koi employee nahi.';
      bindEmpLinks();
    }).catch(function(){
      $('attendanceReportTable').textContent = 'Attendance report load nahi hui.';
    });
}
function loadProductivityOverview(){
  var now = new Date();
  var qs = '?from=' + isoDate(mondayOf(now)) + '&to=' + isoDate(now);
  return api('/api/reports/productivity' + qs).then(function(r){
    var card = $('overviewProductivityCard');
    if(!r.ok || !r.data.has_data){ card.classList.add('hidden'); return; }
    card.classList.remove('hidden');
    var d = r.data;
    var top = (d.employees || []).filter(function(u){
      return u.avg_activity_percent != null; })[0];
    $('overviewProductivity').innerHTML =
      '<p style="margin:0 0 8px">Is haftay average activity <b>' +
      (d.avg_activity_percent == null ? '—' : d.avg_activity_percent + '%') +
      '</b> hai, productive waqt <b>' +
      (d.productive_percent == null ? '—' : d.productive_percent + '%') +
      '</b> <span class="muted">(andaza)</span>.</p>' +
      (top ? '<div>Sab se zyada activity: ' + empLink(top.user_id, top.name) +
        ' <span class="muted">' + top.avg_activity_percent + '%</span></div>' : '');
    bindEmpLinks();
  }).catch(function(){ $('overviewProductivityCard').classList.add('hidden'); });
}
function downloadReportCsv(path, filename, msgId){
  setMsg(msgId, 'CSV ban raha hai...', true);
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
    setMsg(msgId, 'CSV download ho gaya.', true);
  }).catch(function(){
    setMsg(msgId, 'CSV download nahi hua, dobara try karo.', false);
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
  if(!range){ setMsg('reportMsg', 'Date range sahi chuno.', false); return; }
  downloadReportCsv('/api/reports/summary?format=csv&from=' + range.from +
    '&to=' + range.to,
    'hours-report-' + range.from + '-to-' + range.to + '.csv', 'reportMsg');
};
$('reportProductivityCsvBtn').onclick = function(){
  var range = reportRange();
  if(!range){ setMsg('reportMsg', 'Date range sahi chuno.', false); return; }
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
    setMsg('attendanceReportMsg', 'Mahina chuno.', false); return;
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
    if(!r.ok){ box.textContent = 'Rates load nahi hue: ' + (r.data.error || r.status); return; }
    payrollRatesCache = r.data.rates || [];
    if(!payrollRatesCache.length){ box.textContent = 'Abhi koi employee nahi.'; return; }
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
  }).catch(function(){ $('payrollRatesTable').textContent = 'Rates load nahi hue.'; });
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
      setMsg('payrollRatesMsg', 'Rate sahi likho — negative nahi ho sakta.', false);
      return Promise.resolve();
    }
    if(!/^[A-Z]{3}$/.test(rates[i].currency)){
      setMsg('payrollRatesMsg', 'Currency 3 harf ki likho, masalan PKR ya USD.', false);
      return Promise.resolve();
    }
  }
  $('payrollSaveRatesBtn').disabled = true;
  setMsg('payrollRatesMsg', 'Rates save ho rahe hain...', true);
  return api('/api/payroll/rates', {method:'POST', body:{rates:rates}}).then(function(r){
    $('payrollSaveRatesBtn').disabled = false;
    if(!r.ok){ setMsg('payrollRatesMsg', 'Masla: ' + (r.data.error || r.status), false); return; }
    setMsg('payrollRatesMsg', 'Rates save ho gaye. Report taaza kar di hai.', true);
    return loadPayrollRates().then(loadPayrollReport);
  }).catch(function(){
    $('payrollSaveRatesBtn').disabled = false;
    setMsg('payrollRatesMsg', 'Server tak nahi pahuncha, dobara try karo.', false);
  });
}
function loadPayrollReport(){
  payrollDefaultDates();
  var from = $('payrollFrom').value, to = $('payrollTo').value;
  if(!from || !to || to < from){
    setMsg('payrollMsg', 'Date range sahi chuno — To, From se pehle nahi ho sakta.', false);
    return Promise.resolve();
  }
  setMsg('payrollMsg', '', true);
  return api('/api/payroll?from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to))
    .then(function(r){
      var box = $('payrollReportTable');
      if(!r.ok){ box.textContent = 'Payroll report load nahi hui: ' + (r.data.error || r.status); return; }
      payrollReportCache = r.data;
      var rows = r.data.rows || [];
      if(!rows.length){ box.textContent = 'Is range mein koi employee nahi.'; return; }
      var html = '<table><tr><th>Employee</th><th>Approved Hours</th><th>Rate</th><th>Banti Hui Raqam</th></tr>';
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
        '<p class="muted" style="margin-top:10px">Range: ' + esc(r.data.from) + ' se ' +
        esc(r.data.to) + ' tak. Rate 0 ho to raqam 0 aayegi — pehle rates set karo.</p>';
      bindEmpLinks();
    }).catch(function(){ $('payrollReportTable').textContent = 'Payroll report load nahi hui.'; });
}
function downloadPayrollCsv(){
  if(!payrollReportCache || !(payrollReportCache.rows || []).length){
    setMsg('payrollMsg', 'Pehle report chalao, phir CSV download karo.', false); return;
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
  setMsg('payrollMsg', 'CSV download ho gaya.', true);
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
    setMsg('payrollRatesMsg', 'Dummy employees nahi mile — rates khud likh kar save karo.', false);
    return;
  }
  setMsg('payrollRatesMsg', filled + ' dummy rates bhar diye, save kar raha hoon...', true);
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
  $('timerStateText').textContent = running ? 'Timer chal raha hai...' : 'Timer band hai';
  $('timerState').classList.toggle('on', running);
  clearInterval(timerInt);
  if(running){ tick(); timerInt = setInterval(tick, 1000); }
  else $('timerClock').textContent = '00:00:00';
}
function restoreTimer(){ setTimerUI(!!timerStartStamp()); }

/* Events */
$('loginBtn').onclick = function(){
  var email = $('loginEmail').value.trim(), pw = $('loginPassword').value;
  if(!email || !pw){ setMsg('loginMsg', 'Email aur password dono likho.', false); return; }
  $('loginBtn').disabled = true;
  setMsg('loginMsg', 'Login ho raha hai...', true);
  api('/api/login', {method:'POST', body:{email:email, password:pw}}).then(function(r){
    $('loginBtn').disabled = false;
    if(!r.ok){ setMsg('loginMsg', 'Login nahi hua: ' + (r.data.error || r.status), false); return; }
    token = r.data.token; me = r.data.user;
    localStorage.setItem('dm_token', token);
    localStorage.setItem('dm_user', JSON.stringify(me));
    setMsg('loginMsg', '', true);
    showApp();
  }).catch(function(){
    $('loginBtn').disabled = false;
    setMsg('loginMsg', 'Server tak nahi pahuncha, dobara try karo.', false);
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
        setMsg('timerMsg', r.ok ? 'Timer shuru ho gaya.' : 'Timer pehle se chal raha tha.', true);
      } else setMsg('timerMsg', 'Masla: ' + (r.data.error || r.status), false);
    }).catch(function(){ setMsg('timerMsg', 'Server tak nahi pahuncha.', false); });
};
$('timerStop').onclick = function(){
  api('/api/time/stop', {method:'POST', body:{}}).then(function(r){
    localStorage.removeItem('dm_timer_start');
    setTimerUI(false);
    if(r.ok){
      setMsg('timerMsg', 'Timer band. Kaam: ' + fmtHours(r.data.duration_seconds || 0), true);
      loadReport();
    } else setMsg('timerMsg', 'Masla: ' + (r.data.error || r.status), false);
  }).catch(function(){ setMsg('timerMsg', 'Server tak nahi pahuncha.', false); });
};

$('manualBtn').onclick = function(){
  var date = $('manualDate').value, st = $('manualStart').value, en = $('manualEnd').value;
  if(!date || !st || !en){ setMsg('manualMsg', 'Tareekh aur time dono likho.', false); return; }
  if(en <= st){ setMsg('manualMsg', 'Khatam ka time shuru se baad hona chahiye.', false); return; }
  var pid = $('manualProject').value;
  api('/api/time/manual', {method:'POST', body:{
      project_id: pid ? parseInt(pid, 10) : null,
      started_at: date + 'T' + st + ':00+05:00',
      ended_at: date + 'T' + en + ':00+05:00',
      note: $('manualNote').value.trim() || null}})
    .then(function(r){
      if(r.ok){
        setMsg('manualMsg', 'Entry bhej di, manager ke approval ka intezaar hai.', true);
        loadApprovals();
      } else setMsg('manualMsg', 'Masla: ' + (r.data.error || r.status), false);
    }).catch(function(){ setMsg('manualMsg', 'Server tak nahi pahuncha.', false); });
};

$('clockInBtn').onclick = function(){
  api('/api/attendance/clock-in', {method:'POST', body:{}}).then(function(r){
    setMsg('attMsg', r.ok ? 'Clock-in ho gaya.' : 'Masla: ' + (r.data.error || r.status), r.ok);
    if(r.ok) loadAttendance();
  });
};
$('clockOutBtn').onclick = function(){
  api('/api/attendance/clock-out', {method:'POST', body:{}}).then(function(r){
    setMsg('attMsg', r.ok ? 'Clock-out ho gaya.' : 'Masla: ' + (r.data.error || r.status), r.ok);
    if(r.ok) loadAttendance();
  });
};

$('addProjectBtn').onclick = function(){
  var name = $('npName').value.trim();
  if(!name){ setMsg('npMsg', 'Project ka naam likho.', false); return; }
  api('/api/projects', {method:'POST', body:{name:name, client_name:$('npClient').value.trim() || null}})
    .then(function(r){
      if(r.ok){ $('npName').value = ''; $('npClient').value = '';
        setMsg('npMsg', 'Project ban gaya.', true); loadProjects(); }
      else setMsg('npMsg', 'Masla: ' + (r.data.error || r.status), false);
    });
};
$('addUserBtn').onclick = function(){
  var name = $('nuName').value.trim(), email = $('nuEmail').value.trim(), pw = $('nuPassword').value;
  if(!name || !email || pw.length < 6){
    setMsg('nuMsg', 'Naam, email aur kam az kam 6 harf ka password likho.', false); return; }
  api('/api/users', {method:'POST', body:{name:name, email:email, password:pw, role:$('nuRole').value}})
    .then(function(r){
      if(r.ok){ $('nuName').value = ''; $('nuEmail').value = ''; $('nuPassword').value = '';
        setMsg('nuMsg', 'Employee ban gaya. Password usay bata do.', true); loadEmployees(); }
      else setMsg('nuMsg', 'Masla: ' + (r.data.error || r.status), false);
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
        return None, "from/to tareekh YYYY-MM-DD ki shakal mein likho"
    if d_to < d_from:
        return None, "To tareekh From se pehle nahi ho sakti"
    if (d_to - d_from).days > 366:
        return None, "Date range bohat bara hai (zyada se zyada 366 din)"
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
        return None, "Mahina YYYY-MM ki shakal mein likho"
    year, month = int(m.group(1)), int(m.group(2))
    try:
        d_from = date(year, month, 1)
    except ValueError:
        return None, "Mahina YYYY-MM ki shakal mein likho"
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
            "Productive/unproductive app ke naam se andaza hai — "
            "kaam wali apps (Figma, VS Code, Excel waghera) productive, "
            "social/video (YouTube, Facebook, TikTok waghera) "
            "unproductive, aur browser neutral gina jata hai kyunke "
            "browser mein kaam bhi ho sakta hai."),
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
        "note": ("Expected din Peer se Jumma (Mon-Fri) gine gaye hain jo "
                 "guzar chuke hain. Ghair hazir = expected din jin par na "
                 "hazri hai na approved chhutti."),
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
         "Expected Days (Mon-Fri, guzre hue)"], rows)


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
                    return self._send(403, {"error": "Setup pehle ho chuka hai — owner account ban gaya hai"})
                if not body.get("email") or not body.get("password"):
                    return self._send(400, {"error": "Email aur password dono lazmi hain"})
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
                return self._send(401, {"error": "Pehle login karo"})
            db = get_db()
            uid, cid, role = user["uid"], user["cid"], user["role"]

            if path == "/api/me":
                row = db.query_one(
                    "SELECT id, company_id, name, email, role FROM users WHERE id=%s", (uid,))
                return self._send(200, {"user": row})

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
                    return self._send(403, {"error": "employee sirf apni"
                                                     " detail dekh sakta hai"})
                rng, err = parse_detail_range(q)
                if err:
                    return self._send(400, {"error": err})
                detail = employee_detail(db, cid, role, target_id,
                                         rng[0], rng[1])
                if detail is None:
                    return self._send(404, {"error": "Employee nahi mila"})
                detail["month"] = rng[2]
                return self._send(200, detail)

            if path == "/api/users" and method == "POST":
                if role not in ADMIN_ROLES:
                    return self._send(403, {"error": "Ye sirf owner/admin ke liye hai"})
                if not body.get("email") or not body.get("password"):
                    return self._send(400, {"error": "Email aur password dono lazmi hain"})
                rate = clean_rate(body.get("hourly_rate", 0))
                currency = clean_currency(body.get("currency"))
                if rate is None or currency is None:
                    return self._send(400, {"error": "Hourly rate ya currency ghalat hai"})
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
                    return self._send(403, {"error": "Ye sirf manager ya owner/admin ke liye hai"})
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
                    return self._send(409, {"error": "Timer pehle se chal raha hai",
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
                    return self._send(404, {"error": "Koi timer chal nahi raha"})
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
                    return self._send(400, {"error": "started_at lazmi hai"})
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
                    return self._send(400, {"error": "Screenshot ki tasveer ya image_url lazmi hai"})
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
                        return self._send(403, {"error": "Doosre employee ka data sirf manager ya owner/admin dekh sakta hai"})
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
                        return self._send(403, {"error": "Doosre employee ka data sirf manager ya owner/admin dekh sakta hai"})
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
                        return self._send(400, {"error": "user_id number hona chahiye"})
                    if role not in MANAGER_ROLES and target_id != uid:
                        return self._send(403, {"error": "employee sirf apni"
                                                         " report dekh sakta hai"})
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
                    return self._send(403, {"error": "Ye sirf manager ya owner/admin ke liye hai"})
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
                    return self._send(403, {"error": "Ye sirf manager ya owner/admin ke liye hai"})
                decision = body.get("decision")
                if decision not in ("approved", "rejected"):
                    return self._send(400, {"error": "Faisla approved ya rejected hona chahiye"})
                rows = db.execute(
                    "UPDATE time_entries SET approval_status=%s WHERE id=%s"
                    " AND user_id IN (SELECT id FROM users WHERE company_id=%s)"
                    " RETURNING id, approval_status",
                    (decision, int(m.group(1)), cid))
                if not rows:
                    return self._send(404, {"error": "Entry nahi mili"})
                return self._send(200, {"entry": rows[0]})

            if path == "/api/leave" and method == "POST":
                start = _as_date(body.get("start_date"))
                end = _as_date(body.get("end_date"))
                if not start or not end:
                    return self._send(400, {"error": "start_date aur end_date"
                                                     " (YYYY-MM-DD) lazmi hain"})
                if end < start:
                    return self._send(400, {"error": "end_date start_date se"
                                                     " pehle nahi ho sakti"})
                days = (end - start).days + 1
                if days > LEAVE_MAX_DAYS:
                    return self._send(400, {"error": "leave zyada lambi hai"
                                                     " (max %d din)" % LEAVE_MAX_DAYS})
                leave_type = str(body.get("leave_type") or body.get("type")
                                 or "casual").strip().lower()
                if leave_type not in LEAVE_TYPES:
                    return self._send(400, {"error": "leave_type sick, casual, annual ya other hona chahiye"})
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
                        "error": "in tareekhon mein pehle se %s leave hai"
                                 " (%s se %s) — pehle us ka faisla ho jaye"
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
                    return self._send(400, {"error": "status pending, approved ya rejected hona chahiye"})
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
                    return self._send(403, {"error": "Ye sirf manager ya owner/admin ke liye hai"})
                decision = body.get("decision")
                if decision not in ("approved", "rejected"):
                    return self._send(400, {"error": "Faisla approved ya rejected hona chahiye"})
                note = str(body.get("note") or body.get("reason")
                           or "").strip()[:500] or None
                if decision == "rejected" and not note:
                    return self._send(400, {"error": "reject karne ki wajah likho"})
                ensure_leave_schema(db)
                target = db.query_one(
                    "SELECT lr.id, lr.user_id, lr.status FROM leave_requests lr"
                    " JOIN users u ON u.id = lr.user_id"
                    " WHERE lr.id=%s AND u.company_id=%s",
                    (int(m.group(1)), cid))
                if not target:
                    return self._send(404, {"error": "Leave request nahi mili"})
                if target["user_id"] == uid and role != "owner":
                    return self._send(403, {"error": "apni leave request khud"
                                                     " approve/reject nahi kar sakte"})
                if target["status"] != "pending":
                    return self._send(409, {"error": "is request ka faisla"
                                                     " pehle ho chuka hai"})
                rows = db.execute(
                    "UPDATE leave_requests SET status=%s, decided_by=%s,"
                    " decision_note=%s, decided_at=%s"
                    " WHERE id=%s AND status='pending'"
                    " RETURNING id, user_id, start_date, end_date, leave_type,"
                    " reason, status, decided_by, decision_note, decided_at",
                    (decision, uid, note, datetime.now(timezone.utc),
                     int(m.group(1))))
                if not rows:
                    return self._send(409, {"error": "is request ka faisla"
                                                     " pehle ho chuka hai"})
                return self._send(200, {"leave": leave_row_out(rows[0])})

            if path == "/api/payroll/rates" and method == "GET":
                if role not in ADMIN_ROLES:
                    return self._send(403, {"error": "Ye sirf owner/admin ke liye hai"})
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
                    return self._send(403, {"error": "Ye sirf owner/admin ke liye hai"})
                items = body.get("rates")
                if items is None and body.get("user_id") is not None:
                    items = [body]
                if not isinstance(items, list) or not items:
                    return self._send(400, {"error": "Rates ki list bhejo"})
                if len(items) > 200:
                    return self._send(400, {"error": "Bohat zyada rates hain (zyada se zyada 200)"})
                cleaned = []
                for item in items:
                    if not isinstance(item, dict):
                        return self._send(400, {"error": "Har rate ek object hona chahiye"})
                    try:
                        target_id = int(item.get("user_id"))
                    except (TypeError, ValueError):
                        return self._send(400, {"error": "user_id lazmi hai"})
                    rate = clean_rate(item.get("hourly_rate"))
                    currency = clean_currency(item.get("currency"))
                    if rate is None:
                        return self._send(400, {"error": "Hourly rate ghalat hai"})
                    if currency is None:
                        return self._send(400, {"error": "Currency 3 harf ki likho, masalan PKR"})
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
                        return self._send(404, {"error": "Employee nahi mila: %s"
                                                 % target_id})
                    row = rows[0]
                    row["hourly_rate"] = round(float(row.get("hourly_rate") or 0), 2)
                    updated.append(row)
                return self._send(200, {"ok": True, "rates": updated})

            if path == "/api/payroll" and method == "GET":
                if role not in ADMIN_ROLES:
                    return self._send(403, {"error": "Ye sirf owner/admin ke liye hai"})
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
                    return self._send(404, {"error": "Pehle clock-in karo"})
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

            return self._send(404, {"error": "Ye page nahi mila: %s %s — link check karo" % (method, path)})
        except DBError:
            traceback.print_exc()
            return self._send(500, {"error": "Database masla aa gaya hai —"
                                             " thodi dair baad dobara try karo"})
        except Exception:
            traceback.print_exc()
            return self._send(500, {"error": "Server par masla aa gaya hai —"
                                             " thodi dair baad dobara try karo"})

    def login(self, body):
        email = (body.get("email") or "").strip().lower()
        password = body.get("password") or ""
        if not email or not password:
            return self._send(400, {"error": "Email aur password dono lazmi hain"})
        db = get_db()
        row = db.query_one(
            "SELECT id, company_id, name, email, role, password_hash, is_active"
            " FROM users WHERE email=%s", (email,))
        if not row or not row.get("is_active", True) \
                or not auth.verify_password(password, row["password_hash"]):
            return self._send(401, {"error": "Email ya password ghalat hai"})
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
