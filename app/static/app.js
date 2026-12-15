/* CNC Power & Energy Monitor — frontend (vanilla JS, no external dependencies) */
(() => {
  'use strict';

  const state = {
    me: null,
    activeTab: 'overview',
    reportDate: '',
  };

  // -------------------------------------------------------------------------
  // Small helpers
  // -------------------------------------------------------------------------
  const esc = (v) =>
    String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const num = (v) => Number(v || 0);
  const fmt2 = (v) => num(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const fmtKwh = (v) => num(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 3 });
  const fmtRs = (v) => '₹' + fmt2(v);

  function parseUtc(s) {
    if (!s) return null;
    // JS Date handles 3 fractional digits reliably; normalise longer ISO fractions.
    const cleaned = String(s).replace(/(\.\d{3})\d+/, '$1');
    const d = new Date(cleaned);
    return isNaN(d.getTime()) ? null : d;
  }

  function fmtIst(utcIso) {
    if (!utcIso) return '—';
    const d = parseUtc(utcIso);
    if (!d) return String(utcIso);
    return d.toLocaleString('en-IN', {
      timeZone: 'Asia/Kolkata',
      year: 'numeric',
      month: 'short',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
      timeZoneName: 'short',
    });
  }

  function fmtDuration(sec) {
    const s = Math.max(0, Math.round(Number(sec) || 0));
    if (s >= 3600) {
      const h = Math.floor(s / 3600);
      const m = Math.floor((s % 3600) / 60);
      return `${h}h ${m}m`;
    }
    if (s >= 60) {
      const m = Math.floor(s / 60);
      return `${m}m ${s % 60}s`;
    }
    return `${s}s`;
  }

  const roleLabel = (role) =>
    ({ supervisor: 'Supervisor', maintenance: 'Maintenance', manager: 'Manager', it_admin: 'IT Admin' }[role] || role);

  async function api(path, opts = {}) {
    const init = {
      method: opts.method || 'GET',
      credentials: 'same-origin',
      headers: { ...(opts.headers || {}) },
    };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
    }
    let res;
    try {
      res = await fetch(path, init);
    } catch (e) {
      throw new Error('Network error: is the server running?');
    }
    let data = null;
    try {
      data = await res.json();
    } catch (e) {
      /* non-JSON response */
    }
    if (!res.ok) {
      const msg = (data && (data.detail || data.message)) || `Request failed (${res.status})`;
      if (res.status === 401 && !path.startsWith('/api/login')) {
        state.me = null;
        showLogin();
      }
      throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
    }
    return data;
  }

  let toastTimer = null;
  function toast(msg, type = 'info') {
    const el = document.getElementById('toast');
    if (!el) return;
    el.textContent = msg;
    el.className = `toast ${type}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), 4500);
  }

  // -------------------------------------------------------------------------
  // Auth views
  // -------------------------------------------------------------------------
  function showLogin() {
    document.getElementById('appView').classList.add('hidden');
    document.getElementById('loginView').classList.remove('hidden');
    const pin = document.getElementById('pinInput');
    pin.value = '';
    document.getElementById('loginError').textContent = '';
    setTimeout(() => pin.focus(), 30);
  }

  function showApp() {
    document.getElementById('loginView').classList.add('hidden');
    document.getElementById('appView').classList.remove('hidden');
    const badge = document.getElementById('userBadge');
    const ro = state.me.permissions && state.me.permissions.can_ack ? '' : ' · read-only';
    badge.textContent = `${state.me.display_name} · ${roleLabel(state.me.role)}${ro}`;
    switchTab(state.activeTab);
  }

  async function doLogin() {
    const input = document.getElementById('pinInput');
    const err = document.getElementById('loginError');
    err.textContent = '';
    const pin = input.value.trim();
    if (!pin) {
      err.textContent = 'Enter your PIN';
      return;
    }
    try {
      const res = await api('/api/login', { method: 'POST', body: { pin } });
      state.me = res.user;
      showApp();
    } catch (e) {
      err.textContent = e.message;
      input.select();
    }
  }

  async function doLogout() {
    try {
      await api('/api/logout', { method: 'POST' });
    } catch (e) {
      /* ignore */
    }
    state.me = null;
    state.reportDate = '';
    showLogin();
  }

  // -------------------------------------------------------------------------
  // Tabs / refresh
  // -------------------------------------------------------------------------
  const LOADERS = {
    overview: loadOverview,
    alerts: loadAlerts,
    reports: loadReports,
    faults: loadFaults,
    raw: loadRaw,
  };

  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll('.tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    document.querySelectorAll('.tab-panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${tab}`));
    refreshActive();
  }

  async function refreshActive() {
    const loader = LOADERS[state.activeTab];
    if (!loader) return;
    try {
      await loader();
    } catch (e) {
      if (state.me) toast(e.message, 'error');
    }
  }

  async function loadSample() {
    const btn = document.getElementById('loadSampleBtn');
    btn.disabled = true;
    try {
      const res = await api('/api/sample/load', { method: 'POST' });
      const r = res.result || {};
      toast(
        `Sample feed: ${r.inserted} inserted, ${r.duplicates} duplicate(s) ignored, ${r.faults} fault(s) stored (${r.received} received).`,
        'success'
      );
      await refreshActive();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false;
    }
  }

  // -------------------------------------------------------------------------
  // Overview
  // -------------------------------------------------------------------------
  const STATE_ORDER = ['CUTTING', 'IDLE', 'OFF', 'OVERLOAD', 'NO_DATA'];
  const STATE_SUBTITLES = {
    CUTTING: 'In production',
    IDLE: 'Spindle/coolant on',
    OFF: 'Powered off',
    OVERLOAD: 'Above rated max',
    NO_DATA: 'No valid reading yet',
  };

  async function loadOverview() {
    const data = await api('/api/machines');
    const machines = data.machines || [];
    const counts = {};
    machines.forEach((m) => (counts[m.state] = (counts[m.state] || 0) + 1));

    document.getElementById('overviewSummary').innerHTML = STATE_ORDER.map(
      (st) =>
        `<div class="summary-card"><div class="label"><span class="badge state-${st}">${st.replace('_', ' ')}</span></div>` +
        `<div class="value">${counts[st] || 0}</div><div class="sub">${STATE_SUBTITLES[st]}</div></div>`
    ).join('');

    const latest = machines
      .map((m) => m.ts_utc)
      .filter(Boolean)
      .sort()
      .pop();
    document.getElementById('overviewMeta').textContent = latest
      ? `Latest valid reading: ${fmtIst(latest)} · state = held from last valid reading`
      : 'No valid telemetry yet — load the sample feed.';

    const cells = ['C1', 'C2', 'C3'];
    document.getElementById('overviewCells').innerHTML = cells
      .map((cell) => {
        const ms = machines.filter((m) => m.cell === cell);
        const cards = ms
          .map(
            (m) => `
            <div class="machine-card" data-state="${esc(m.state)}" title="Packet ${esc(m.packet_id || '—')}">
              <div class="m-top">
                <span class="m-id">${esc(m.machine_id)}</span>
                <span class="badge state-${esc(m.state)}">${esc(m.state.replace('_', ' '))}</span>
              </div>
              <div class="m-type">${esc(m.machine_type)} · rated ${fmt2(m.rated_max_kw)} kW</div>
              <div class="m-kw">${m.kw === null || m.kw === undefined ? '—' : fmt2(m.kw) + ' kW'}</div>
              <div class="m-meta">${m.ts_utc ? esc(fmtIst(m.ts_utc)) : 'No valid readings'}${
                m.meter_id ? ` · ${esc(m.meter_id)}` : ''
              }</div>
            </div>`
          )
          .join('');
        return `<div class="cell-card"><div class="cell-title"><span>Cell ${cell}</span><span class="muted">${ms.length} machines</span></div><div class="machine-grid">${cards}</div></div>`;
      })
      .join('');
  }

  // -------------------------------------------------------------------------
  // Alerts
  // -------------------------------------------------------------------------
  const DETAIL_LABELS = {
    peak_kw: 'Peak kW',
    rated_max_kw: 'Rated max kW',
    debounce_seconds: 'Debounce (s)',
    opening_packet: 'Opening packet',
    closing_packet: 'Closing packet',
    avg_kw_while_idle: 'Avg kW while idle',
    idle_threshold_minutes: 'Idle threshold (min)',
    meter_id: 'Meter',
    previous_kwh_total: 'Previous kwh_total',
    new_kwh_total: 'New kwh_total',
    energy_after_reset_kwh: 'Energy after reset (kWh)',
    packet_id: 'Packet',
  };

  function fmtDetailValue(key, value) {
    if (value === null || value === undefined) return '—';
    if (typeof value === 'number') {
      if (key.includes('kw')) return fmt2(value) + ' kW';
      if (key.includes('kwh')) return fmtKwh(value) + ' kWh';
      if (key.includes('threshold_minutes')) return fmt2(value) + ' min';
      if (key.includes('seconds')) return fmt2(value) + ' s';
      return String(value);
    }
    return esc(value);
  }

  async function loadAlerts() {
    const data = await api('/api/alerts');
    const list = data.alerts || [];
    const open = list.filter((a) => a.status === 'open').length;
    const pill = document.getElementById('alertCount');
    pill.textContent = String(open || list.length);
    pill.classList.toggle('hidden', list.length === 0);
    document.getElementById('alertsMeta').textContent = `${list.length} alert(s) · ${open} open`;

    const wrap = document.getElementById('alertsList');
    if (!list.length) {
      wrap.innerHTML = `<div class="card"><b>No alerts right now.</b><p class="muted" style="margin-top:6px">This is the expected result for the brief's sample feed. To see alerts, ingest telemetry with a sustained overload (≥ 60 s above rated max), more than 15 min of idle state, or an odometer reset (trip).</p></div>`;
      return;
    }

    wrap.innerHTML = list
      .map((a, i) => {
        const details = Object.entries(a.details || {})
          .map(
            ([k, v]) =>
              `<div class="kv"><span>${esc(DETAIL_LABELS[k] || k.replace(/_/g, ' '))}</span><b>${fmtDetailValue(k, v)}</b></div>`
          )
          .join('');
        let ackHtml = '';
        if (a.status === 'acknowledged') {
          ackHtml = `<div class="rca"><b>RCA note:</b> ${a.rca_note ? esc(a.rca_note) : '<i>(no note)</i>'}<div class="by">Acknowledged by ${esc(
            a.acknowledged_by_name || a.acknowledged_by
          )} · ${esc(fmtIst(a.acknowledged_at_utc))}</div></div>`;
        } else if (state.me && state.me.permissions && state.me.permissions.can_ack) {
          ackHtml = `<div class="ack-box">
              <textarea class="ack-note" id="ack-note-${i}" placeholder="RCA note, e.g. operator left coolant pump on during tea break"></textarea>
              <button class="btn primary ack-btn" type="button" data-alert-id="${esc(a.alert_id)}" data-note-id="ack-note-${i}">Acknowledge</button>
            </div>`;
        } else {
          ackHtml = `<p class="muted" style="margin-top:10px">Read-only role — acknowledgement is limited to supervisors, maintenance and IT admin.</p>`;
        }
        return `<div class="card alert-card type-${esc(a.type)}">
            <div class="alert-top">
              <div>
                <span class="badge type-${esc(a.type)}">${esc(a.type)}</span>
                <span class="badge state-${esc(a.ongoing ? 'OVERLOAD' : 'OFF')}" style="margin-left:4px">${a.ongoing ? 'ONGOING' : a.type === 'TRIP' ? 'EVENT' : 'CLOSED'}</span>
                <span class="alert-title" style="margin-left:6px">${esc(a.title)}</span>
              </div>
              <span class="badge ${esc(a.status.toUpperCase())}">${esc(a.status)}</span>
            </div>
            <div class="alert-meta">
              <div class="kv"><span>Machine · cell</span><b>${esc(a.machine_id)} · ${esc(a.cell)} (${esc(a.machine_type)})</b></div>
              <div class="kv"><span>Started (IST)</span><b>${esc(fmtIst(a.started_at_utc))}</b></div>
              <div class="kv"><span>${a.ongoing ? 'Status' : 'Ended (IST)'}</span><b>${a.ongoing ? 'Still active at last reading' : esc(fmtIst(a.ended_at_utc))}</b></div>
              <div class="kv"><span>${a.type === 'TRIP' ? 'Detected' : 'Duration'}</span><b>${a.type === 'TRIP' ? 'reset event' : fmtDuration(a.duration_seconds)}</b></div>
              ${details}
            </div>
            ${ackHtml}
          </div>`;
      })
      .join('');

    wrap.querySelectorAll('.ack-btn').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = btn.dataset.alertId;
        const noteEl = document.getElementById(btn.dataset.noteId);
        const note = noteEl ? noteEl.value.trim() : '';
        btn.disabled = true;
        try {
          await api(`/api/alerts/${encodeURIComponent(id)}/ack`, { method: 'POST', body: { note } });
          toast('Alert acknowledged and RCA note saved.', 'success');
          await loadAlerts();
        } catch (e) {
          toast(e.message, 'error');
          btn.disabled = false;
        }
      });
    });
  }

  // -------------------------------------------------------------------------
  // Reports
  // -------------------------------------------------------------------------
  const TARIFF_LABELS = { normal: 'Normal', peak: 'Peak', off_peak: 'Off-peak' };
  const TARIFF_ORDER = ['normal', 'peak', 'off_peak'];
  const SHIFT_WINDOWS = { A: '06:00–14:00', B: '14:00–22:00', C: '22:00–06:00' };

  const summaryCard = (label, value, sub = '') =>
    `<div class="summary-card"><div class="label">${esc(label)}</div><div class="value">${value}</div><div class="sub">${sub}</div></div>`;

  function tariffLines(bt) {
    if (!bt) return '<span class="muted">—</span>';
    const lines = TARIFF_ORDER.filter((k) => bt[k] && bt[k].kwh > 1e-9).map(
      (k) => `<span>${TARIFF_LABELS[k]}: <b>${fmtKwh(bt[k].kwh)}</b> kWh · ${fmtRs(bt[k].cost)}</span>`
    );
    return lines.length ? `<div class="tariff-lines">${lines.join('')}</div>` : '<span class="muted">—</span>';
  }

  function top3Card(title, items) {
    const lis = (items || [])
      .map(
        (x) =>
          `<li><b>${esc(x.machine_id)}</b> <span class="muted">· ${esc(x.cell)}</span><br>Idle <b>${fmtKwh(
            x.idle_kwh
          )}</b> kWh · ${fmtRs(x.idle_cost)} <span class="muted">(total ${fmtKwh(x.kwh)} kWh)</span></li>`
      )
      .join('');
    return `<div class="top3-card"><h4>${esc(title)}</h4>${lis ? `<ol>${lis}</ol>` : '<div class="none">No idle waste recorded.</div>'}</div>`;
  }

  async function loadReports() {
    const qs = state.reportDate ? `?date=${encodeURIComponent(state.reportDate)}` : '';
    const rep = await api('/api/reports/summary' + qs);
    state.reportDate = rep.date;
    document.getElementById('reportDateInput').value = rep.date;
    document.getElementById('reportMeta').textContent = `Week ${rep.week_start} → ${rep.week_end} · generated ${fmtIst(rep.generated_at_utc)}`;

    const t = rep.total || {};
    const machines = rep.machines || {};
    const cells = rep.cells || {};

    let html = `<div class="summary-grid">
      ${summaryCard('Total energy', fmtKwh(t.kwh) + ' kWh', `Shift date ${esc(rep.date)}`)}
      ${summaryCard('Total energy cost', fmtRs(t.cost), 'Time-of-day tariff per slice')}
      ${summaryCard('Idle waste', fmtKwh(t.idle_kwh) + ' kWh', fmtRs(t.idle_cost) + ' while idle')}
      ${summaryCard('Peak demand', fmt2(t.peak_kw) + ' kW', 'Max valid reading; faults excluded')}
      ${summaryCard('Faults in period', String((rep.faults && rep.faults.total) || 0), 'Raw faults stored & excluded')}
    </div>`;

    // Shift summary
    html += `<div class="report-section"><h3>Per-shift summary (Shift C attributed to start date)</h3><div class="table-wrap"><table>
      <thead><tr><th>Shift</th><th>Window (IST)</th><th class="num">kWh</th><th class="num">Energy cost</th><th>By tariff</th><th class="num">Idle kWh</th><th class="num">Idle cost</th><th class="num">Peak kW</th></tr></thead>
      <tbody>${['A', 'B', 'C']
        .map((code) => {
          const s = (rep.shifts && rep.shifts[code]) || {};
          return `<tr>
            <td><b>Shift ${code}</b></td>
            <td>${SHIFT_WINDOWS[code]} <span class="muted">(C: 22:00 → next 06:00)</span></td>
            <td class="num"><b>${fmtKwh(s.kwh)}</b></td>
            <td class="num">${fmtRs(s.cost)}</td>
            <td>${tariffLines(s.by_tariff)}</td>
            <td class="num">${fmtKwh(s.idle_kwh)}</td>
            <td class="num">${fmtRs(s.idle_cost)}</td>
            <td class="num">${fmt2(s.peak_kw)}</td>
          </tr>`;
        })
        .join('')}</tbody>
    </table></div></div>`;

    // Cell summary
    html += `<div class="report-section"><h3>Per-cell summary</h3><div class="table-wrap"><table>
      <thead><tr><th>Cell</th><th class="num">Machines</th><th class="num">kWh</th><th class="num">Energy cost</th><th>By tariff</th><th class="num">Idle kWh</th><th class="num">Idle cost</th><th class="num">Peak kW</th></tr></thead>
      <tbody>${['C1', 'C2', 'C3']
        .map((cell) => {
          const c = cells[cell] || {};
          const count = Object.values(machines).filter((m) => m.cell === cell).length;
          return `<tr>
            <td><b>Cell ${cell}</b></td><td class="num">${count}</td>
            <td class="num"><b>${fmtKwh(c.kwh)}</b></td><td class="num">${fmtRs(c.cost)}</td>
            <td>${tariffLines(c.by_tariff)}</td>
            <td class="num">${fmtKwh(c.idle_kwh)}</td><td class="num">${fmtRs(c.idle_cost)}</td>
            <td class="num">${fmt2(c.peak_kw)}</td>
          </tr>`;
        })
        .join('')}</tbody>
    </table></div></div>`;

    // Top 3
    const top3 = rep.top3 || {};
    const weekByShift = top3.week_by_shift || {};
    const weekExtra = ['A', 'B', 'C']
      .filter((code) => (weekByShift[code] || []).length)
      .map(
        (code) =>
          `<div class="muted" style="margin-top:8px"><b>Shift ${code} this week:</b> ${(weekByShift[code] || [])
            .map((x) => `${esc(x.machine_id)} (${fmtKwh(x.idle_kwh)} kWh)`)
            .join(' · ')}</div>`
      )
      .join('');
    html += `<div class="report-section"><h3>Top 3 energy-wasting machines (by idle kWh)</h3>
      <div class="top3-grid">
        ${top3Card(`Shift A · ${rep.date}`, top3.shifts && top3.shifts.A)}
        ${top3Card(`Shift B · ${rep.date}`, top3.shifts && top3.shifts.B)}
        ${top3Card(`Shift C · ${rep.date}`, top3.shifts && top3.shifts.C)}
        <div class="top3-card"><h4>Week ${esc(rep.week_start)} → ${esc(rep.week_end)}</h4>${
          (top3.week || []).length
            ? `<ol>${(top3.week || [])
                .map(
                  (x) =>
                    `<li><b>${esc(x.machine_id)}</b> <span class="muted">· ${esc(x.cell)}</span><br>Idle <b>${fmtKwh(
                      x.idle_kwh
                    )}</b> kWh · ${fmtRs(x.idle_cost)}</li>`
                )
                .join('')}</ol>${weekExtra}`
            : '<div class="none">No idle waste recorded this week.</div>'
        }</div>
      </div>
    </div>`;

    // Per-machine table
    const mids = Object.keys(machines).sort();
    html += `<div class="report-section"><h3>Per-machine breakdown (all 12 machines)</h3><div class="table-wrap"><table>
      <thead><tr><th>Machine</th><th>Cell</th><th>Type</th><th class="num">kWh</th><th class="num">Cost</th><th>By tariff</th><th class="num">Idle kWh</th><th class="num">Idle cost</th><th class="num">Peak kW</th></tr></thead>
      <tbody>${mids
        .map((mid) => {
          const m = machines[mid] || {};
          return `<tr>
            <td><b>${esc(mid)}</b></td><td>${esc(m.cell)}</td><td>${esc(m.machine_type)}</td>
            <td class="num">${fmtKwh(m.kwh)}</td><td class="num">${fmtRs(m.cost)}</td>
            <td>${tariffLines(m.by_tariff)}</td>
            <td class="num">${fmtKwh(m.idle_kwh)}</td><td class="num">${fmtRs(m.idle_cost)}</td>
            <td class="num">${fmt2(m.peak_kw)}</td>
          </tr>`;
        })
        .join('')}</tbody>
    </table></div></div>`;

    // Faults/corrections footnote
    const byMeter = (rep.faults && rep.faults.by_meter) || {};
    const faultNote = Object.keys(byMeter).length
      ? Object.entries(byMeter)
          .map(([meter, n]) => `${esc(meter)}: ${n}`)
          .join(', ')
      : 'none';
    html += `<p class="muted" style="margin-top:14px">Raw faults in this period — ${faultNote}. Corrections folded into readings: ${
      rep.corrections_applied || 0
    }. Faults are excluded from kWh, tariff cost and peak kW.</p>`;

    document.getElementById('reportBody').innerHTML = html;
  }

  // -------------------------------------------------------------------------
  // Faults, corrections, meter mappings
  // -------------------------------------------------------------------------
  async function loadFaults() {
    const [fs, cs, ms] = await Promise.all([api('/api/faults'), api('/api/corrections'), api('/api/meters')]);
    const faults = fs.faults || [];
    const corrections = cs.corrections || [];
    const assignments = ms.assignments || [];

    document.getElementById('faultsMeta').textContent = `${fs.total || 0} raw fault packet(s) · ${corrections.length} correction(s)`;

    const chips = Object.keys(fs.by_meter || {}).length
      ? Object.entries(fs.by_meter).map(
          ([meter, n]) =>
            `<div class="summary-card"><div class="label">${esc(meter)}</div><div class="value">${n}</div><div class="sub">raw fault packet(s)</div></div>`
        )
      : [`<div class="summary-card"><div class="label">Raw faults</div><div class="value">0</div><div class="sub">all meters</div></div>`];

    const faultRows = faults.length
      ? faults
          .map(
            (f) => `<tr>
              <td class="mono">${esc(f.packet_id)}</td>
              <td>${esc(f.meter_id)}</td>
              <td>${esc(f.machine_id || '—')}</td>
              <td>${esc(fmtIst(f.ts_utc))}</td>
              <td class="num">${f.kw === null ? 'null' : esc(f.kw)}</td>
              <td class="num">${f.kwh_total === null ? 'null' : esc(f.kwh_total)}</td>
              <td>${
                (f.corrected_fields || []).length
                  ? `<span class="badge CORRECTED">${esc((f.corrected_fields || []).join(', '))}</span>`
                  : '<span class="muted">—</span>'
              }</td>
              <td>${
                f.effective_is_fault
                  ? '<span class="badge FAULT">Excluded (fault)</span>'
                  : '<span class="badge OK">Usable after correction</span>'
              }</td>
            </tr>`
          )
          .join('')
      : `<tr><td colspan="8" class="muted">No raw meter faults recorded.</td></tr>`;

    const correctionRows = corrections.length
      ? corrections
          .map(
            (c) => `<tr>
              <td class="num">${c.id}</td>
              <td>${esc(fmtIst(c.created_at))}</td>
              <td class="mono">${esc(c.packet_id)}</td>
              <td class="mono">${esc(c.field)}</td>
              <td class="num">${esc(c.corrected_value)}</td>
              <td>${esc(c.reason)}</td>
              <td>${esc(c.created_by_name || c.created_by)} <span class="muted">(${esc(c.created_by_role || '')})</span></td>
            </tr>`
          )
          .join('')
      : `<tr><td colspan="7" class="muted">No corrections yet. The raw packets are untouched; maintenance / IT admin can add ledger entries below.</td></tr>`;

    const canCorrect = state.me && state.me.permissions && state.me.permissions.can_correct;
    const formHtml = canCorrect
      ? `<div class="card" style="margin-top:14px">
          <h3>Add correction (append-only ledger)</h3>
          <p class="muted" style="margin-top:4px">Never edits the raw packet. The latest correction per (packet, field) wins in reports and alerts. Example: PKT-010 needs two entries — <span class="mono">kw = 9</span> and <span class="mono">kwh_total = 511</span> — to become usable.</p>
          <form id="correctionForm" class="form-grid">
            <div><label for="corrPacket">Packet ID</label><input id="corrPacket" name="packet_id" placeholder="PKT-010" required></div>
            <div><label for="corrField">Field</label><select id="corrField" name="field"><option value="kw">kw</option><option value="kwh_total">kwh_total</option></select></div>
            <div><label for="corrValue">Corrected value</label><input id="corrValue" name="corrected_value" type="number" step="any" required></div>
            <div><label for="corrReason">Reason</label><input id="corrReason" name="reason" placeholder="e.g. restored from gateway buffer after meter fault" required></div>
            <div><button class="btn primary" type="submit">Save correction</button></div>
          </form>
        </div>`
      : `<div class="note warn" style="margin-top:14px">Your role is read-only for corrections. Only maintenance (Meenakshi) and IT admin (Prakash) can add ledger entries.</div>`;

    const assignmentRows = assignments
      .map(
        (a) => `<tr>
          <td class="mono"><b>${esc(a.meter_id)}</b></td>
          <td><b>${esc(a.machine_id)}</b> <span class="muted">· ${esc(a.cell)} · ${esc(a.machine_type)}</span></td>
          <td>${esc(fmtIst(a.valid_from_utc))}</td>
          <td>${a.valid_to_utc ? esc(fmtIst(a.valid_to_utc)) : '<span class="badge OK">open-ended</span>'}</td>
          <td class="num">${esc(a.ct_ratio)}</td>
        </tr>`
      )
      .join('');

    document.getElementById('faultsBody').innerHTML = `
      <div class="summary-grid">${chips.join('')}</div>
      <div class="report-section"><h3>Raw fault packets (stored, not discarded)</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>Packet</th><th>Meter</th><th>Machine</th><th>Time (IST)</th><th class="num">Raw kW</th><th class="num">Raw kwh_total</th><th>Ledger</th><th>Report status</th></tr></thead>
          <tbody>${faultRows}</tbody>
        </table></div>
      </div>

      <div class="report-section"><h3>Corrections ledger</h3>
        <div class="table-wrap"><table>
          <thead><tr><th class="num">#</th><th>Recorded (IST)</th><th>Packet</th><th>Field</th><th class="num">Corrected value</th><th>Reason</th><th>By</th></tr></thead>
          <tbody>${correctionRows}</tbody>
        </table></div>
        ${formHtml}
      </div>

      <div class="report-section"><h3>Meter → machine assignments (time-bounded)</h3>
        <div class="table-wrap"><table>
          <thead><tr><th>Meter</th><th>Machine</th><th>Valid from (IST)</th><th>Valid to (IST)</th><th class="num">CT ratio</th></tr></thead>
          <tbody>${assignmentRows}</tbody>
        </table></div>
        <p class="muted" style="margin-top:8px">M05 is stitched across the 10:00 IST swap: EM-05A is mapped until 10:00 and EM-05B from 10:00 onward. Each first reading of a new meter is an odometer baseline.</p>
      </div>`;

    const form = document.getElementById('correctionForm');
    if (form) {
      form.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const fd = new FormData(form);
        const body = {
          packet_id: String(fd.get('packet_id') || '').trim(),
          field: String(fd.get('field') || 'kw'),
          corrected_value: Number(fd.get('corrected_value')),
          reason: String(fd.get('reason') || '').trim(),
        };
        const btn = form.querySelector('button[type="submit"]');
        if (btn) btn.disabled = true;
        try {
          await api('/api/corrections', { method: 'POST', body });
          toast('Correction saved to ledger (raw packet unchanged).', 'success');
          await loadFaults();
        } catch (e) {
          toast(e.message, 'error');
          if (btn) btn.disabled = false;
        }
      });
    }
  }

  // -------------------------------------------------------------------------
  // Raw telemetry
  // -------------------------------------------------------------------------
  async function loadRaw() {
    const data = await api('/api/raw');
    const packets = (data.packets || []).slice().reverse();
    document.getElementById('rawMeta').textContent = `${packets.length} packet(s) stored`;
    const rows = packets.length
      ? packets
          .map((p) => {
            const flags = [];
            if (p.raw_is_fault) flags.push('<span class="badge FAULT">FAULT</span>');
            if ((p.corrected_fields || []).length)
              flags.push(`<span class="badge CORRECTED">CORRECTED: ${esc((p.corrected_fields || []).join(', '))}</span>`);
            if (!flags.length) flags.push('<span class="badge OK">valid</span>');
            const show = (v) => (v === null || v === undefined ? 'null' : esc(v));
            return `<tr>
              <td class="mono"><b>${esc(p.packet_id)}</b></td>
              <td>${esc(p.meter_id)}</td>
              <td>${esc(p.machine_id || '—')}</td>
              <td>${esc(fmtIst(p.ts_utc))}<div class="muted mono">raw: ${esc(p.ts_raw)}</div></td>
              <td class="num">${show(p.kw)}</td>
              <td class="num">${show(p.kwh_total)}</td>
              <td class="num">${show(p.effective_kw)}</td>
              <td class="num">${show(p.effective_kwh_total)}</td>
              <td>${flags.join(' ')}</td>
            </tr>`;
          })
          .join('')
      : `<tr><td colspan="9" class="muted">No packets ingested yet — click “Load sample feed” above.</td></tr>`;

    document.getElementById('rawBody').innerHTML = `<div class="table-wrap"><table>
      <thead><tr><th>Packet</th><th>Meter</th><th>Machine</th><th>Timestamp (IST)</th><th class="num">Raw kW</th><th class="num">Raw kwh_total</th><th class="num">Effective kW</th><th class="num">Effective kwh_total</th><th>Flags</th></tr></thead>
      <tbody>${rows}</tbody>
    </table></div>`;
  }

  // -------------------------------------------------------------------------
  // Wiring
  // -------------------------------------------------------------------------
  function bindEvents() {
    document.getElementById('loginBtn').addEventListener('click', doLogin);
    document.getElementById('pinInput').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') doLogin();
    });
    document.getElementById('logoutBtn').addEventListener('click', doLogout);
    document.getElementById('refreshBtn').addEventListener('click', () => refreshActive());
    document.getElementById('loadSampleBtn').addEventListener('click', loadSample);
    document.querySelectorAll('.tab').forEach((tab) => tab.addEventListener('click', () => switchTab(tab.dataset.tab)));
    document.getElementById('reportLoadBtn').addEventListener('click', () => {
      state.reportDate = document.getElementById('reportDateInput').value;
      refreshActive();
    });
  }

  async function init() {
    bindEvents();
    try {
      const data = await api('/api/me');
      state.me = data.user;
      showApp();
    } catch (e) {
      showLogin();
    }
  }

  window.addEventListener('DOMContentLoaded', init);
})();
