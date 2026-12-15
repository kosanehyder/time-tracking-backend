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

DASHBOARD_HTML = r'''<!DOCTYPE html>
<html lang="ur">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DM Time Tracking Dashboard</title>
<style>
:root{--bg:#0f1b2d;--card:#16263d;--card2:#1b2f4a;--line:#2c425f;--text:#e8eef6;
--muted:#93a7bf;--teal:#14b8a6;--teal-d:#04211d;--red:#f87171;--amber:#fbbf24}
*{box-sizing:border-box}
body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
background:linear-gradient(160deg,#0b1524,#0f1b2d 45%,#10283b);color:var(--text);min-height:100vh}
a{color:var(--teal)}
.wrap{max-width:1180px;margin:0 auto;padding:20px 16px 48px}
header{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between;margin-bottom:18px}
.logo{display:flex;align-items:center;gap:12px}
.logo .mark{width:44px;height:44px;border-radius:12px;background:var(--teal);color:var(--teal-d);
display:flex;align-items:center;justify-content:center;font-weight:800;font-size:18px}
h1{font-size:22px;margin:0}
.sub{color:var(--muted);font-size:13px;margin-top:2px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px;margin-bottom:16px}
.card h2{font-size:16px;margin:0 0 12px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:16px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px}
.kpi .n{font-size:28px;font-weight:800;color:var(--teal)}
.kpi .l{color:var(--muted);font-size:13px;margin-top:2px}
label{display:block;margin:10px 0 4px;font-size:13px;color:var(--muted)}
input,select{width:100%;padding:10px;border-radius:8px;border:1px solid var(--line);
background:var(--bg);color:var(--text);font-size:14px}
.row{display:flex;gap:10px;flex-wrap:wrap}
.row>*{flex:1;min-width:120px}
button{padding:11px 16px;border:none;border-radius:8px;background:var(--teal);
color:var(--teal-d);font-weight:700;font-size:14px;cursor:pointer;margin-top:14px}
button:disabled{opacity:.55;cursor:wait}
button.ghost{background:transparent;color:var(--text);border:1px solid var(--line)}
button.danger{background:var(--red);color:#2b0a0a}
button.small{padding:6px 12px;margin-top:0;font-size:13px}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:8px 6px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.badge{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:700;
background:var(--card2);color:var(--teal);border:1px solid var(--line)}
.badge.owner{color:var(--amber)} .badge.manager{color:#7dd3fc}
.muted{color:var(--muted);font-size:13px}
.msg{margin-top:12px;font-size:14px;white-space:pre-wrap}
.msg.err{color:var(--red)} .msg.ok{color:var(--teal)}
.bar{height:8px;border-radius:99px;background:var(--bg);overflow:hidden;min-width:90px}
.bar i{display:block;height:100%;background:var(--teal);border-radius:99px}
#banner{display:none;background:#3a2c07;border:1px solid var(--amber);color:#fde68a;
border-radius:10px;padding:12px 16px;margin-bottom:16px;font-size:14px}
#loginView{max-width:420px;margin:8vh auto 0}
.timer{font-size:40px;font-weight:800;font-variant-numeric:tabular-nums;color:var(--teal);margin:6px 0}
.hidden{display:none!important}
.pill{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--muted);margin-right:6px}
.pill.on{background:var(--teal)}
@media(max-width:640px){.timer{font-size:32px}th:nth-child(2),td:nth-child(2){display:none}}
</style>
</head>
<body>
<div class="wrap">
  <div id="banner">Server jaag raha hai... pehli dafa khulne mein takreeban 1 minute lag sakta hai, intezaar karein.</div>

  <!-- LOGIN -->
  <div id="loginView" class="card hidden">
    <div class="logo" style="margin-bottom:8px"><div class="mark">DM</div>
      <div><h1>DM Time Tracking</h1><div class="sub">Login karein apne account se</div></div></div>
    <label>Email</label>
    <input id="loginEmail" type="email" autocomplete="username" placeholder="kosane.hyder@gmail.com">
    <label>Password</label>
    <input id="loginPassword" type="password" autocomplete="current-password">
    <button id="loginBtn" style="width:100%">Login</button>
    <div id="loginMsg" class="msg"></div>
    <p class="muted">Demo employees: ali@dm.demo / sara@dm.demo (password: demo1234)</p>
  </div>

  <!-- APP -->
  <div id="appView" class="hidden">
    <header>
      <div class="logo"><div class="mark">DM</div>
        <div><h1>DM Time Tracking</h1><div class="sub" id="todayLine"></div></div></div>
      <div class="row" style="flex:0 1 auto;align-items:center">
        <span id="whoami" class="badge"></span>
        <button class="ghost small" id="refreshBtn">Refresh</button>
        <button class="ghost small" id="logoutBtn">Logout</button>
      </div>
    </header>

    <div class="kpis">
      <div class="kpi"><div class="n" id="kEmployees">–</div><div class="l">Employees</div></div>
      <div class="kpi"><div class="n" id="kProjects">–</div><div class="l">Projects</div></div>
      <div class="kpi"><div class="n" id="kToday">–</div><div class="l">Aaj ke hours (sab)</div></div>
      <div class="kpi"><div class="n" id="kWeek">–</div><div class="l">Is haftay ke hours</div></div>
      <div class="kpi"><div class="n" id="kPending">–</div><div class="l">Pending approvals</div></div>
    </div>

    <div class="grid">
      <div class="card">
        <h2>Mera Timer</h2>
        <div class="timer" id="timerClock">00:00:00</div>
        <div class="muted" id="timerState">Timer band hai</div>
        <label>Project</label><select id="timerProject"></select>
        <label>Task (optional)</label><input id="timerTask" placeholder="Masalan: Homepage design">
        <div class="row">
          <button id="timerStart">▶ Start</button>
          <button id="timerStop" class="danger" disabled>■ Stop</button>
        </div>
        <div id="timerMsg" class="msg"></div>
      </div>

      <div class="card">
        <h2>Manual Time Entry</h2>
        <label>Project</label><select id="manualProject"></select>
        <div class="row">
          <div><label>Tareekh</label><input id="manualDate" type="date"></div>
          <div><label>Shuru</label><input id="manualStart" type="time" value="09:00"></div>
          <div><label>Khatam</label><input id="manualEnd" type="time" value="17:00"></div>
        </div>
        <label>Note</label><input id="manualNote" placeholder="Kya kaam kiya?">
        <button id="manualBtn">Entry bhejo (approval ke liye)</button>
        <div id="manualMsg" class="msg"></div>
      </div>

      <div class="card">
        <h2>Aaj ki Attendance</h2>
        <div id="attendanceList" class="muted">Load ho raha hai...</div>
        <div class="row">
          <button id="clockInBtn">Clock In</button>
          <button id="clockOutBtn" class="ghost">Clock Out</button>
        </div>
        <div id="attMsg" class="msg"></div>
      </div>
    </div>

    <div class="card">
      <h2>Hours Report — aaj aur is haftay</h2>
      <div id="reportTable" class="muted">Load ho raha hai...</div>
    </div>

    <div class="card hidden" id="approvalsCard">
      <h2>Pending Approvals</h2>
      <div id="approvalsList" class="muted">Load ho raha hai...</div>
    </div>

    <div class="grid">
      <div class="card">
        <h2>Employees</h2>
        <div id="employeesTable" class="muted">Load ho raha hai...</div>
        <div id="addUserBox" class="hidden">
          <label>Naya employee — naam</label><input id="nuName">
          <div class="row">
            <div><label>Email</label><input id="nuEmail" type="email"></div>
            <div><label>Password</label><input id="nuPassword" type="text"></div>
            <div><label>Role</label><select id="nuRole">
              <option value="employee">Employee</option>
              <option value="manager">Manager</option>
              <option value="admin">Admin</option></select></div>
          </div>
          <button id="addUserBtn">Employee banao</button>
          <div id="nuMsg" class="msg"></div>
        </div>
      </div>

      <div class="card">
        <h2>Projects</h2>
        <div id="projectsList" class="muted">Load ho raha hai...</div>
        <div id="addProjectBox" class="hidden">
          <div class="row">
            <div><label>Naya project</label><input id="npName" placeholder="Project ka naam"></div>
            <div><label>Client</label><input id="npClient" placeholder="Client ka naam"></div>
          </div>
          <button id="addProjectBtn">Project banao</button>
          <div id="npMsg" class="msg"></div>
        </div>
        <div id="tasksBox"></div>
      </div>
    </div>

    <p class="muted">DM Time Tracking — data asal database (Neon) se aa raha hai.
    Free server so jata hai, pehli request slow ho sakti hai.</p>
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
function fmtHours(sec){ return (Math.round(sec/360) / 10).toFixed(1) + ' h'; }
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
  if(me) $('whoami').textContent = me.name + ' (' + me.role + ')';
  $('manualDate').value = isoDate(now);
  var manager = me && ['owner','admin','manager'].indexOf(me.role) >= 0;
  var admin = me && ['owner','admin'].indexOf(me.role) >= 0;
  $('approvalsCard').classList.toggle('hidden', !manager);
  $('addProjectBox').classList.toggle('hidden', !manager);
  $('addUserBox').classList.toggle('hidden', !admin);
  restoreTimer();
  loadAll();
}
function showLogin(){
  $('appView').classList.add('hidden');
  $('loginView').classList.remove('hidden');
}
function logout(){
  token = ''; me = null;
  localStorage.removeItem('dm_token'); localStorage.removeItem('dm_user');
  showLogin();
}

function loadAll(){
  loadEmployees(); loadProjects(); loadReport(); loadApprovals(); loadAttendance();
}

function loadEmployees(){
  return api('/api/employees').then(function(r){
    if(!r.ok) return;
    var rows = r.data.employees || [];
    $('kEmployees').textContent = rows.length;
    var html = '<table><tr><th>Naam</th><th>Email</th><th>Role</th></tr>';
    rows.forEach(function(u){
      html += '<tr><td>' + esc(u.name) + '</td><td>' + esc(u.email) +
        '</td><td><span class="badge ' + esc(u.role) + '">' + esc(u.role) + '</span></td></tr>';
    });
    $('employeesTable').innerHTML = html + '</table>';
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
    if(!r.ok){ $('reportTable').textContent = 'Report load nahi hui.'; return; }
    var rows = r.data.report || [];
    var today = isoDate(now), perUser = {}, todayTotal = 0, weekTotal = 0;
    rows.forEach(function(row){
      var u = perUser[row.user_id] || (perUser[row.user_id] = {name: row.name, today:0, week:0});
      u.week += row.seconds; weekTotal += row.seconds;
      if(row.period === today){ u.today += row.seconds; todayTotal += row.seconds; }
    });
    $('kToday').textContent = fmtHours(todayTotal);
    $('kWeek').textContent = fmtHours(weekTotal);
    var list = Object.keys(perUser).map(function(k){ return perUser[k]; })
      .sort(function(a,b){ return b.week - a.week; });
    if(!list.length){ $('reportTable').textContent = 'Is haftay abhi koi approved time nahi.'; return; }
    var max = Math.max.apply(null, list.map(function(u){ return u.week; }).concat([1]));
    var html = '<table><tr><th>Employee</th><th>Aaj</th><th>Is haftay</th><th></th></tr>';
    list.forEach(function(u){
      html += '<tr><td>' + esc(u.name) + '</td><td>' + fmtHours(u.today) + '</td><td>' +
        fmtHours(u.week) + '</td><td><div class="bar"><i style="width:' +
        Math.round(u.week / max * 100) + '%"></i></div></td></tr>';
    });
    $('reportTable').innerHTML = html + '</table>';
  }).catch(function(){ $('reportTable').textContent = 'Report load nahi hui.'; });
}

function loadApprovals(){
  if(!me || ['owner','admin','manager'].indexOf(me.role) < 0){ $('kPending').textContent = '—'; return; }
  return api('/api/approvals').then(function(r){
    if(!r.ok) return;
    var rows = r.data.pending || [];
    $('kPending').textContent = rows.length;
    if(!rows.length){ $('approvalsList').textContent = 'Koi pending entry nahi. Sab approve hai.'; return; }
    var html = '<table><tr><th>Employee</th><th>Tareekh</th><th>Hours</th><th>Note</th><th></th></tr>';
    rows.forEach(function(row){
      html += '<tr><td>' + esc(row.name) + '</td><td>' +
        esc(String(row.started_at || '').slice(0,10)) + ' ' + fmtTime(row.started_at) +
        '</td><td>' + fmtHours(row.duration_seconds || 0) + '</td><td>' + esc(row.note || '—') +
        '</td><td><button class="small" data-approve="' + row.id + '">Approve</button> ' +
        '<button class="small danger" data-reject="' + row.id + '">Reject</button></td></tr>';
    });
    $('approvalsList').innerHTML = html + '</table>';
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

function loadAttendance(){
  return api('/api/attendance?date=' + isoDate(new Date())).then(function(r){
    if(!r.ok) return;
    var rows = r.data.attendance || [];
    if(!rows.length){ $('attendanceList').textContent = 'Aaj abhi kisi ne clock-in nahi kiya.'; return; }
    var html = '<table><tr><th>Employee</th><th>Clock In</th><th>Clock Out</th><th>Status</th></tr>';
    rows.forEach(function(a){
      html += '<tr><td><span class="pill' + (a.clock_in && !a.clock_out ? ' on' : '') +
        '"></span>' + esc(a.name || ('User ' + a.user_id)) + '</td><td>' + fmtTime(a.clock_in) +
        '</td><td>' + fmtTime(a.clock_out) + '</td><td>' + esc(a.status) + '</td></tr>';
    });
    $('attendanceList').innerHTML = html + '</table>';
  });
}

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
  $('timerState').textContent = running ? 'Timer chal raha hai...' : 'Timer band hai';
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

    def _send_html(self, html):
        body = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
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
