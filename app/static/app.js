/* Unit-2 · CNC Power & Energy Monitor — frontend (vanilla JS, local assets only) */
(() => {
  'use strict';

  const state = {
    me: null,
    activeTab: 'overview',
    reportDate: '',
    rawPackets: null,
    rawFilter: 'all',
    rawQuery: '',
  };

  // -------------------------------------------------------------------------
  // Formatting & small helpers
  // -------------------------------------------------------------------------
  const esc = (v) =>
    String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  const num = (v) => Number(v || 0);
  const fmt2 = (v) => num(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const fmtKwh = (v) => num(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 3 });
  const fmtRs = (v) => '₹' + fmt2(v);

  function parseUtc(s) {
    if (!s) return null;
    // Normalise ISO fractions to 3 digits for reliable Date parsing across engines.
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
      hourCycle: 'h23',
      timeZoneName: 'short',
    });
  }

  function fmtIstShort(utcIso) {
    if (!utcIso) return '—';
    const d = parseUtc(utcIso);
    if (!d) return String(utcIso);
    const date = d.toLocaleDateString('en-IN', { timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short' });
    const time = d.toLocaleTimeString('en-IN', {
      timeZone: 'Asia/Kolkata',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hourCycle: 'h23',
    });
    return `${date} · ${time}`;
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

  function initialsFor(name) {
    const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '—';
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }

  const stateKey = (st) =>
    ({ CUTTING: 'cutting', IDLE: 'idle', OFF: 'off', OVERLOAD: 'overload', NO_DATA: 'nodata' }[st] || 'nodata');

  const stateTag = (st) =>
    `<span class="tag tag-${stateKey(st)}">${esc(st === 'NO_DATA' ? 'NO DATA' : st)}</span>`;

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
    document.querySelectorAll('.roster-user').forEach((b) => b.classList.remove('selected'));
    setTimeout(() => pin.focus(), 30);
  }

  function showApp() {
    document.getElementById('loginView').classList.add('hidden');
    document.getElementById('appView').classList.remove('hidden');
    document.getElementById('userName').textContent = state.me.display_name;
    const ro = state.me.permissions && state.me.permissions.can_ack ? '' : ' · read-only';
    document.getElementById('userRole').textContent = `${roleLabel(state.me.role)}${ro}`;
    document.getElementById('userInitials').textContent = initialsFor(state.me.display_name);
    switchTab(state.activeTab);
    refreshAlertBadge();
  }

  async function doLogin() {
    const input = document.getElementById('pinInput');
    const err = document.getElementById('loginError');
    err.textContent = '';
    const pin = input.value.trim();
    if (!pin) {
      err.textContent = 'Enter your PIN to continue.';
      return;
    }
    try {
      const res = await api('/api/login', { method: 'POST', body: { pin } });
      state.me = res.user;
      input.value = '';
      document.querySelectorAll('.roster-user').forEach((b) => b.classList.remove('selected'));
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
      /* ignore network/logout errors */
    }
    state.me = null;
    state.reportDate = '';
    state.rawPackets = null;
    showLogin();
  }

  // -------------------------------------------------------------------------
  // Navigation & page metadata
  // -------------------------------------------------------------------------
  const PAGE_META = {
    overview: {
      crumb: 'Overview',
      title: 'Plant overview',
      subtitle: 'Live machine states across cells C1–C3',
    },
    alerts: {
      crumb: 'Alerts',
      title: 'Alert desk',
      subtitle: 'Acknowledge exceptions and record root-cause notes',
    },
    reports: {
      crumb: 'Reports',
      title: 'Shift & cost reports',
      subtitle: 'Energy, time-of-day cost, idle waste and peak demand',
    },
    faults: {
      crumb: 'Faults & corrections',
      title: 'Data integrity',
      subtitle: 'Raw fault packets, append-only ledger and meter assignments',
    },
    raw: {
      crumb: 'Raw telemetry',
      title: 'Raw telemetry log',
      subtitle: 'Append-only gateway packets with effective values after corrections',
    },
  };

  const LOADERS = {
    overview: loadOverview,
    alerts: loadAlerts,
    reports: loadReports,
    faults: loadFaults,
    raw: loadRaw,
  };

  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll('.tab').forEach((b) => {
      const active = b.dataset.tab === tab;
      b.classList.toggle('active', active);
      if (active) b.setAttribute('aria-current', 'page');
      else b.removeAttribute('aria-current');
    });
    document.querySelectorAll('.tab-panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${tab}`));
    const meta = PAGE_META[tab] || PAGE_META.overview;
    document.getElementById('pageCrumb').textContent = meta.crumb;
    document.getElementById('pageTitle').textContent = meta.title;
    document.getElementById('pageSubtitle').textContent = meta.subtitle;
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

  function updateAlertBadge(list) {
    const open = list.filter((a) => a.status === 'open').length;
    const pill = document.getElementById('alertCount');
    pill.textContent = String(open || list.length);
    pill.classList.toggle('hidden', list.length === 0);
  }

  async function refreshAlertBadge() {
    try {
      const data = await api('/api/alerts');
      updateAlertBadge(data.alerts || []);
    } catch (e) {
      /* badge is non-critical */
    }
  }

  async function loadSample() {
    const btn = document.getElementById('loadSampleBtn');
    btn.disabled = true;
    try {
      const res = await api('/api/sample/load', { method: 'POST' });
      const r = res.result || {};
      state.reportDate = '';
      toast(
        `Sample feed: ${r.inserted} inserted, ${r.duplicates} duplicate(s) ignored, ${r.faults} fault(s) stored (${r.received} received).`,
        'success'
      );
      await refreshActive();
      await refreshAlertBadge();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false;
    }
  }

  // -------------------------------------------------------------------------
  // Overview
  // -------------------------------------------------------------------------
  async function loadOverview() {
    const data = await api('/api/machines');
    const machines = data.machines || [];
    const count = (st) => machines.filter((m) => m.state === st).length;
    const reporting = machines.filter((m) => m.state !== 'NO_DATA').length;
    const other = count('OFF') + count('NO_DATA');

    const kpis = [
      { label: 'Reporting', value: reporting, unit: `/ ${machines.length}`, sub: 'machines with valid telemetry', dot: '' },
      { label: 'Cutting', value: count('CUTTING'), sub: 'in production', dot: 'is-cutting' },
      { label: 'Idle', value: count('IDLE'), sub: 'spindle / coolant on', dot: 'is-idle' },
      { label: 'Overload', value: count('OVERLOAD'), sub: 'above rated maximum', dot: 'is-overload' },
      {
        label: 'Off / no data',
        value: other,
        sub: `${count('OFF')} off · ${count('NO_DATA')} awaiting data`,
        dot: 'is-off',
      },
    ];
    document.getElementById('overviewSummary').innerHTML = kpis
      .map(
        (k) =>
          `<div class="kpi"><div class="kpi-label">${k.dot ? `<span class="kpi-dot ${k.dot}"></span>` : ''}${esc(
            k.label
          )}</div><div class="kpi-value">${k.value}${k.unit ? `<small>${esc(k.unit)}</small>` : ''}</div><div class="kpi-sub">${esc(
            k.sub
          )}</div></div>`
      )
      .join('');

    const latest = machines
      .map((m) => m.ts_utc)
      .filter(Boolean)
      .sort()
      .pop();
    document.getElementById('overviewMeta').textContent = latest
      ? `Latest valid reading · ${fmtIst(latest)}`
      : 'No telemetry ingested yet';

    const cellNames = { C1: 'Cell 1', C2: 'Cell 2', C3: 'Cell 3' };
    document.getElementById('overviewCells').innerHTML = ['C1', 'C2', 'C3']
      .map((cell) => {
        const ms = machines.filter((m) => m.cell === cell);
        const cutting = ms.filter((m) => m.state === 'CUTTING').length;
        const idle = ms.filter((m) => m.state === 'IDLE').length;
        const overload = ms.filter((m) => m.state === 'OVERLOAD').length;
        const otherInCell = ms.length - cutting - idle - overload;
        const types = [...new Set(ms.map((m) => m.machine_type))].join(' · ');

        const cards = ms
          .map((m) => {
            const hasData = m.state !== 'NO_DATA' && m.kw !== null && m.kw !== undefined;
            const rated = Number(m.rated_max_kw) || 0;
            const scaleMax = rated * 1.2;
            const pct = hasData && scaleMax > 0 ? Math.min(100, Math.max(0, (Number(m.kw) / scaleMax) * 100)) : 0;
            return `<article class="machine-card" data-state="${esc(m.state)}" title="Packet ${esc(m.packet_id || '—')}">
              <div class="machine-top">
                <span class="machine-id">${esc(m.machine_id)}</span>
                ${stateTag(m.state)}
              </div>
              <div class="machine-type">${esc(m.machine_type)}</div>
              <div class="machine-reading">
                <span class="kw-value">${hasData ? fmt2(m.kw) : '—'}</span>
                ${hasData ? `<span class="kw-unit">kW</span><span class="kw-rated">rated ${fmt2(rated)}</span>` : ''}
              </div>
              <div class="load-track" title="Load against rated maximum (marker = rated max)"><span class="load-fill" style="width:${pct.toFixed(
                1
              )}%"></span></div>
              <div class="machine-foot">
                <span>${hasData ? esc(m.meter_id || '—') : 'Awaiting reading'}</span>
                <span>${hasData ? esc(fmtIstShort(m.ts_utc)) : '—'}</span>
              </div>
            </article>`;
          })
          .join('');

        return `<section class="cell-block" aria-label="${esc(cellNames[cell] || cell)}">
          <div class="cell-head">
            <div class="cell-ident">
              <span class="cell-code">${esc(cell)}</span>
              <div>
                <div class="cell-name">${esc(cellNames[cell] || cell)}</div>
                <div class="cell-sub">${ms.length} machines · ${esc(types)}</div>
              </div>
            </div>
            <div class="cell-counts">
              <span><b>${cutting}</b> cutting</span>
              <span><b>${idle}</b> idle</span>
              <span><b>${overload}</b> overload</span>
              <span><b>${otherInCell}</b> other</span>
            </div>
          </div>
          <div class="machine-grid">${cards}</div>
        </section>`;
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
    return String(value);
  }

  async function loadAlerts() {
    const data = await api('/api/alerts');
    const list = data.alerts || [];
    updateAlertBadge(list);
    const open = list.filter((a) => a.status === 'open').length;
    document.getElementById('alertsMeta').textContent = `${list.length} total · ${open} open`;

    const wrap = document.getElementById('alertsList');
    if (!list.length) {
      wrap.innerHTML = `<div class="empty-state">
        <span class="empty-icon"><svg class="icon" aria-hidden="true"><use href="#i-check"></use></svg></span>
        <div>
          <h3>All clear — no alerts raised</h3>
          <p>This is the correct result for the sample feed. The 8-second 17.5 kW spike is below the 60-second overload debounce and M01's 10-minute idle sits under the 15-minute threshold. Ingest a sustained overload, more than 15 minutes of idle, or an odometer reset to see an alert here.</p>
        </div>
      </div>`;
      return;
    }

    wrap.innerHTML = list
      .map((a, i) => {
        const statusClass = a.status === 'acknowledged' ? 'tag-ack' : 'tag-open';
        const statusLabel = a.status === 'acknowledged' ? 'Acknowledged' : 'Open';

        const facts = [
          ['Machine', `${a.machine_id} · ${a.cell} · ${a.machine_type}`],
          ['Started (IST)', fmtIst(a.started_at_utc)],
        ];
        if (a.ongoing) {
          facts.push(['Status', 'Active at last reading']);
        } else if (a.type === 'TRIP') {
          facts.push(['Event', 'Odometer reset']);
        } else {
          facts.push(['Ended (IST)', fmtIst(a.ended_at_utc)]);
        }
        if (a.type !== 'TRIP') facts.push(['Duration', fmtDuration(a.duration_seconds)]);
        Object.entries(a.details || {}).forEach(([k, v]) => {
          facts.push([DETAIL_LABELS[k] || k.replace(/_/g, ' '), fmtDetailValue(k, v)]);
        });
        const factsHtml = facts
          .map(([label, value]) => `<div class="fact"><span>${esc(label)}</span><b>${esc(value)}</b></div>`)
          .join('');

        let ackHtml = '';
        if (a.status === 'acknowledged') {
          ackHtml = `<div class="rca-box">
            <span class="rca-label">RCA note</span>
            <div class="rca-text">${a.rca_note ? esc(a.rca_note) : '<i>No note recorded</i>'}</div>
            <div class="rca-by">Acknowledged by ${esc(a.acknowledged_by_name || a.acknowledged_by)} · ${esc(
            fmtIst(a.acknowledged_at_utc)
          )}</div>
          </div>`;
        } else if (state.me && state.me.permissions && state.me.permissions.can_ack) {
          ackHtml = `<div class="ack-box">
            <div>
              <label for="ack-note-${i}">Root-cause note</label>
              <textarea class="ack-note" id="ack-note-${i}" placeholder="e.g. Operator left coolant pump on during tea break"></textarea>
            </div>
            <button class="btn btn-primary ack-btn" type="button" data-alert-id="${esc(a.alert_id)}" data-note-id="ack-note-${i}">Acknowledge</button>
          </div>`;
        } else {
          ackHtml = `<p class="read-only-note">Your role is read-only for acknowledgements. Supervisors, maintenance and IT admin can acknowledge alerts.</p>`;
        }

        return `<article class="alert-card type-${esc(a.type)}">
          <div class="alert-head">
            <div class="alert-head-left">
              <span class="type-chip type-${esc(a.type)}">${esc(a.type)}</span>
              <span class="tag tag-cond">${esc(a.machine_id)} · ${esc(a.cell)}</span>
              <span class="tag ${statusClass}">${statusLabel}</span>
              ${a.ongoing ? '<span class="tag tag-warn">Ongoing</span>' : ''}
            </div>
            <span class="alert-time">${esc(fmtIstShort(a.started_at_utc))} IST</span>
          </div>
          <h3 class="alert-title">${esc(a.title)}</h3>
          <div class="alert-facts">${factsHtml}</div>
          ${ackHtml}
        </article>`;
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

  const metric = (label, valueHtml, sub) =>
    `<div class="metric"><div class="metric-label">${esc(label)}</div><div class="metric-value">${valueHtml}</div><div class="metric-sub">${esc(
      sub
    )}</div></div>`;

  function tariffLines(bt) {
    if (!bt) return '<span class="muted">—</span>';
    const lines = TARIFF_ORDER.filter((k) => bt[k] && bt[k].kwh > 1e-9).map(
      (k) => `<span><b>${TARIFF_LABELS[k]}</b> ${fmtKwh(bt[k].kwh)} kWh · ${fmtRs(bt[k].cost)}</span>`
    );
    return lines.length ? `<div class="tariff-lines">${lines.join('')}</div>` : '<span class="muted">—</span>';
  }

  function top3Card(label, dateLabel, items, extrasHtml = '') {
    const list = items || [];
    const maxIdle = Math.max(...list.map((x) => Number(x.idle_kwh) || 0), 0);
    const rows = list
      .map((x, i) => {
        const pct = maxIdle > 0 ? Math.max(4, Math.round((num(x.idle_kwh) / maxIdle) * 100)) : 0;
        return `<li class="rank-item">
          <span class="rank-no">${String(i + 1).padStart(2, '0')}</span>
          <div class="rank-body">
            <div class="rank-top">
              <b>${esc(x.machine_id)} <span class="muted">· ${esc(x.cell)}</span></b>
              <span class="rank-val">${fmtKwh(x.idle_kwh)} kWh · ${fmtRs(x.idle_cost)}</span>
            </div>
            <div class="rank-sub">Idle waste · ${fmtKwh(x.kwh)} kWh total</div>
            <div class="rank-bar"><span style="width:${pct}%"></span></div>
          </div>
        </li>`;
      })
      .join('');
    return `<article class="top3-card">
      <div class="top3-head"><span class="eyebrow">${esc(label)}</span><span class="top3-date">${esc(dateLabel)}</span></div>
      ${list.length ? `<ol class="rank-list">${rows}</ol>${extrasHtml || ''}` : '<div class="empty-mini">No idle waste recorded.</div>'}
    </article>`;
  }

  async function loadReports() {
    const qs = state.reportDate ? `?date=${encodeURIComponent(state.reportDate)}` : '';
    const rep = await api('/api/reports/summary' + qs);
    state.reportDate = rep.date;
    document.getElementById('reportDateInput').value = rep.date;
    document.getElementById('reportMeta').textContent = `${rep.week_start} → ${rep.week_end} · generated ${fmtIst(rep.generated_at_utc)}`;

    const t = rep.total || {};
    const machines = rep.machines || {};
    const cells = rep.cells || {};

    let html = `<div class="metrics-panel">
      <div class="metrics-head"><span class="eyebrow">Shift-attribution date · ${esc(rep.date)}</span><span class="muted">Raw meter faults are excluded from energy, cost and peak</span></div>
      <div class="metrics-grid">
        ${metric('Total energy', `${fmtKwh(t.kwh)} <small>kWh</small>`, `Shift date ${rep.date}`)}
        ${metric('Energy cost', fmtRs(t.cost), 'Time-of-day tariff per slice')}
        ${metric('Idle waste', `${fmtKwh(t.idle_kwh)} <small>kWh</small>`, `${fmtRs(t.idle_cost)} burned while idle`)}
        ${metric('Peak demand', `${fmt2(t.peak_kw)} <small>kW</small>`, 'Max valid reading; faults excluded')}
        ${metric('Raw faults', String((rep.faults && rep.faults.total) || 0), 'Stored + counted, excluded from totals')}
      </div>
    </div>`;

    // Shift summary
    html += `<section class="panel report-section">
      <div class="panel-head"><h3>Per-shift performance</h3><span class="panel-hint">Shift C is attributed to its start date</span></div>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>Shift</th><th class="num">kWh</th><th class="num">Energy cost</th><th>By tariff</th><th class="num">Idle kWh</th><th class="num">Idle cost</th><th class="num">Peak kW</th></tr></thead>
        <tbody>${['A', 'B', 'C']
          .map((code) => {
            const s = (rep.shifts && rep.shifts[code]) || {};
            return `<tr>
              <td><b>Shift ${code}</b><span class="cell-sub">${SHIFT_WINDOWS[code]} IST${
              code === 'C' ? ' · ends next 06:00' : ''
            }</span></td>
              <td class="num"><b>${fmtKwh(s.kwh)}</b></td>
              <td class="num">${fmtRs(s.cost)}</td>
              <td>${tariffLines(s.by_tariff)}</td>
              <td class="num">${fmtKwh(s.idle_kwh)}</td>
              <td class="num">${fmtRs(s.idle_cost)}</td>
              <td class="num">${fmt2(s.peak_kw)}</td>
            </tr>`;
          })
          .join('')}</tbody>
      </table></div>
    </section>`;

    // Cell summary
    html += `<section class="panel report-section">
      <div class="panel-head"><h3>Per-cell summary</h3><span class="panel-hint">Cells C1–C3 · all machines included</span></div>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>Cell</th><th class="num">Machines</th><th class="num">kWh</th><th class="num">Energy cost</th><th>By tariff</th><th class="num">Idle kWh</th><th class="num">Idle cost</th><th class="num">Peak kW</th></tr></thead>
        <tbody>${['C1', 'C2', 'C3']
          .map((cell) => {
            const c = cells[cell] || {};
            const count = Object.values(machines).filter((m) => m.cell === cell).length;
            return `<tr>
              <td><b>Cell ${cell}</b></td>
              <td class="num">${count}</td>
              <td class="num"><b>${fmtKwh(c.kwh)}</b></td>
              <td class="num">${fmtRs(c.cost)}</td>
              <td>${tariffLines(c.by_tariff)}</td>
              <td class="num">${fmtKwh(c.idle_kwh)}</td>
              <td class="num">${fmtRs(c.idle_cost)}</td>
              <td class="num">${fmt2(c.peak_kw)}</td>
            </tr>`;
          })
          .join('')}</tbody>
      </table></div>
    </section>`;

    // Top 3 wasting machines
    const top3 = rep.top3 || {};
    const weekByShift = top3.week_by_shift || {};
    const weekExtraLines = ['A', 'B', 'C']
      .filter((code) => (weekByShift[code] || []).length)
      .map(
        (code) =>
          `<p><b>Shift ${code}:</b> ${(weekByShift[code] || [])
            .map((x) => `${esc(x.machine_id)} (${fmtKwh(x.idle_kwh)} kWh)`)
            .join(' · ')}</p>`
      )
      .join('');
    const weekExtras = weekExtraLines
      ? `<div class="week-extra"><span class="eyebrow">Week split by shift</span>${weekExtraLines}</div>`
      : '';
    html += `<div class="section-head">
        <div><p class="eyebrow">Idle waste ranking</p><h2>Top 3 energy-wasting machines</h2></div>
        <span class="meta-line">Ranked by idle kWh · ties broken by idle cost</span>
      </div>
      <div class="top3-grid">
        ${top3Card('Shift A', rep.date, top3.shifts && top3.shifts.A)}
        ${top3Card('Shift B', rep.date, top3.shifts && top3.shifts.B)}
        ${top3Card('Shift C', rep.date, top3.shifts && top3.shifts.C)}
        ${top3Card('Week', `${rep.week_start} → ${rep.week_end}`, top3.week, weekExtras)}
      </div>`;

    // Per-machine breakdown
    const mids = Object.keys(machines).sort();
    html += `<section class="panel report-section">
      <div class="panel-head"><h3>Per-machine breakdown</h3><span class="panel-hint">All 12 machines · values for ${esc(rep.date)}</span></div>
      <div class="table-wrap"><table class="data-table">
        <thead><tr><th>Machine</th><th>Cell</th><th>Type</th><th class="num">kWh</th><th class="num">Cost</th><th>By tariff</th><th class="num">Idle kWh</th><th class="num">Idle cost</th><th class="num">Peak kW</th></tr></thead>
        <tbody>${mids
          .map((mid) => {
            const m = machines[mid] || {};
            return `<tr>
              <td><b>${esc(mid)}</b></td>
              <td>${esc(m.cell)}</td>
              <td>${esc(m.machine_type)}</td>
              <td class="num">${fmtKwh(m.kwh)}</td>
              <td class="num">${fmtRs(m.cost)}</td>
              <td>${tariffLines(m.by_tariff)}</td>
              <td class="num">${fmtKwh(m.idle_kwh)}</td>
              <td class="num">${fmtRs(m.idle_cost)}</td>
              <td class="num">${fmt2(m.peak_kw)}</td>
            </tr>`;
          })
          .join('')}</tbody>
      </table></div>
    </section>`;

    const byMeter = (rep.faults && rep.faults.by_meter) || {};
    const faultNote = Object.keys(byMeter).length
      ? Object.entries(byMeter)
          .map(([meter, n]) => `${esc(meter)}: ${n}`)
          .join(', ')
      : 'none';
    html += `<p class="footnote"><b>Raw faults in period:</b> ${faultNote}. <b>Corrections folded into readings:</b> ${
      rep.corrections_applied || 0
    }. Faults are stored and counted, but excluded from kWh, tariff cost and peak kW.</p>`;

    document.getElementById('reportBody').innerHTML = html;
  }

  // -------------------------------------------------------------------------
  // Faults, corrections & meter assignments
  // -------------------------------------------------------------------------
  async function loadFaults() {
    const [fs, cs, ms] = await Promise.all([api('/api/faults'), api('/api/corrections'), api('/api/meters')]);
    const faults = fs.faults || [];
    const corrections = cs.corrections || [];
    const assignments = ms.assignments || [];

    document.getElementById('faultsMeta').textContent = `${fs.total || 0} raw fault packet(s) · ${corrections.length} ledger correction(s)`;

    const faultMeters = Object.entries(fs.by_meter || {});
    const strip = faultMeters.length
      ? faultMeters
          .map(
            ([meter, n]) =>
              `<div class="fault-chip"><span class="fault-meter">${esc(meter)}</span><span class="fault-count">${n}</span><span class="fault-label">raw fault packet(s)</span></div>`
          )
          .join('')
      : `<div class="fault-chip"><span class="fault-meter">All meters</span><span class="fault-count" style="color:var(--green)">0</span><span class="fault-label">raw faults recorded</span></div>`;

    const faultRows = faults.length
      ? faults
          .map(
            (f) => `<tr class="is-fault-row">
              <td class="mono"><b>${esc(f.packet_id)}</b></td>
              <td>${esc(f.meter_id)}</td>
              <td>${esc(f.machine_id || '—')}</td>
              <td>${esc(fmtIst(f.ts_utc))}</td>
              <td class="num">${f.kw === null ? 'null' : esc(f.kw)}</td>
              <td class="num">${f.kwh_total === null ? 'null' : esc(f.kwh_total)}</td>
              <td>${
                (f.corrected_fields || []).length
                  ? `<span class="tag tag-corrected">${esc((f.corrected_fields || []).join(', '))}</span>`
                  : '<span class="muted">—</span>'
              }</td>
              <td>${
                f.effective_is_fault
                  ? '<span class="tag tag-fault">Excluded · fault</span>'
                  : '<span class="tag tag-ok">Usable after correction</span>'
              }</td>
            </tr>`
          )
          .join('')
      : `<tr><td colspan="8" class="empty-cell">No raw meter faults recorded.</td></tr>`;

    const correctionRows = corrections.length
      ? corrections
          .map(
            (c) => `<tr>
              <td class="num">${c.id}</td>
              <td>${esc(fmtIst(c.created_at))}</td>
              <td class="mono"><b>${esc(c.packet_id)}</b></td>
              <td class="mono">${esc(c.field)}</td>
              <td class="num">${esc(c.corrected_value)}</td>
              <td>${esc(c.reason)}</td>
              <td>${esc(c.created_by_name || c.created_by)} <span class="muted">(${esc(c.created_by_role || '')})</span></td>
            </tr>`
          )
          .join('')
      : `<tr><td colspan="7" class="empty-cell">No corrections yet. Raw packets remain untouched; maintenance or IT admin can add ledger entries.</td></tr>`;

    const canCorrect = state.me && state.me.permissions && state.me.permissions.can_correct;
    const formHtml = canCorrect
      ? `<div class="form-panel">
          <h3>Add ledger correction</h3>
          <p class="muted">Never edits the raw packet. The latest correction per (packet, field) wins in reports and alerts. Example: PKT-010 needs two entries — <span class="mono">kw = 9</span> and <span class="mono">kwh_total = 511</span> — to become usable.</p>
          <form id="correctionForm" class="correction-form">
            <div class="field"><label for="corrPacket">Packet ID</label><input id="corrPacket" name="packet_id" placeholder="PKT-010" required></div>
            <div class="field"><label for="corrField">Field</label><select id="corrField" name="field"><option value="kw">kw</option><option value="kwh_total">kwh_total</option></select></div>
            <div class="field"><label for="corrValue">Corrected value</label><input id="corrValue" name="corrected_value" type="number" step="any" required></div>
            <div class="field"><label for="corrReason">Reason</label><input id="corrReason" name="reason" placeholder="e.g. restored from gateway buffer after meter fault" required></div>
            <div><button class="btn btn-primary" type="submit">Save correction</button></div>
          </form>
        </div>`
      : `<div class="readonly-note">Your role is read-only for corrections. Only maintenance (Meenakshi) and IT admin (Prakash) can add ledger entries.</div>`;

    const assignmentRows = assignments
      .map(
        (a) => `<tr>
          <td class="mono"><b>${esc(a.meter_id)}</b></td>
          <td><b>${esc(a.machine_id)}</b> <span class="tag tag-cond">${esc(a.cell)} · ${esc(a.machine_type)}</span></td>
          <td>${esc(fmtIst(a.valid_from_utc))}</td>
          <td>${a.valid_to_utc ? esc(fmtIst(a.valid_to_utc)) : '<span class="tag tag-ok">Open-ended</span>'}</td>
          <td class="num">${esc(a.ct_ratio)}</td>
        </tr>`
      )
      .join('');

    document.getElementById('faultsBody').innerHTML = `
      <div class="fault-strip">${strip}</div>

      <section class="panel">
        <div class="panel-head"><h3>Raw fault packets</h3><span class="panel-hint">Stored and counted — never discarded</span></div>
        <div class="table-wrap"><table class="data-table">
          <thead><tr><th>Packet</th><th>Meter</th><th>Machine</th><th>Time (IST)</th><th class="num">Raw kW</th><th class="num">Raw kwh_total</th><th>Ledger</th><th>Report status</th></tr></thead>
          <tbody>${faultRows}</tbody>
        </table></div>
      </section>

      <section class="panel" style="margin-top:16px">
        <div class="panel-head"><h3>Corrections ledger</h3><span class="panel-hint">Append-only · who and why are stored with every entry</span></div>
        <div class="table-wrap"><table class="data-table">
          <thead><tr><th class="num">#</th><th>Recorded (IST)</th><th>Packet</th><th>Field</th><th class="num">Corrected value</th><th>Reason</th><th>By</th></tr></thead>
          <tbody>${correctionRows}</tbody>
        </table></div>
      </section>
      ${formHtml}

      <section class="panel" style="margin-top:16px">
        <div class="panel-head"><h3>Meter → machine assignments</h3><span class="panel-hint">Time-bounded mapping · M05 swapped at 10:00 IST</span></div>
        <div class="table-wrap"><table class="data-table">
          <thead><tr><th>Meter</th><th>Machine</th><th>Valid from (IST)</th><th>Valid to (IST)</th><th class="num">CT ratio</th></tr></thead>
          <tbody>${assignmentRows}</tbody>
        </table></div>
        <p class="footnote" style="padding:0 16px 14px">M05 is stitched across the 10:00 IST swap: EM-05A is mapped until 10:00 and EM-05B from 10:00 onward. Each new meter's first valid reading is an odometer baseline.</p>
      </section>`;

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
    state.rawPackets = data.packets || [];
    renderRawTable();
  }

  function renderRawTable() {
    const all = state.rawPackets || [];
    const q = state.rawQuery.trim().toLowerCase();
    const filter = state.rawFilter;
    const filtered = all
      .slice()
      .reverse()
      .filter((p) => {
        if (filter === 'valid' && (p.raw_is_fault || p.effective_is_fault)) return false;
        if (filter === 'fault' && !p.raw_is_fault) return false;
        if (filter === 'corrected' && !(p.corrected_fields || []).length) return false;
        if (q) {
          const hay = `${p.packet_id} ${p.meter_id} ${p.machine_id || ''}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

    document.getElementById('rawMeta').textContent = `${filtered.length} of ${all.length} packet(s) shown`;

    const showNum = (v) => (v === null || v === undefined ? '<span class="muted mono">null</span>' : esc(v));

    const rows = filtered.length
      ? filtered
          .map((p) => {
            const flags = [];
            if (p.raw_is_fault) flags.push('<span class="tag tag-fault">Fault</span>');
            if ((p.corrected_fields || []).length)
              flags.push(`<span class="tag tag-corrected">Corrected · ${esc((p.corrected_fields || []).join(', '))}</span>`);
            if (p.effective_is_fault) flags.push('<span class="tag tag-warn">Excluded</span>');
            else if (!p.raw_is_fault && !(p.corrected_fields || []).length) flags.push('<span class="tag tag-ok">Valid</span>');
            return `<tr class="${p.raw_is_fault ? 'is-fault-row' : ''}">
              <td class="mono"><b>${esc(p.packet_id)}</b></td>
              <td>${esc(p.meter_id)}</td>
              <td>${esc(p.machine_id || '—')}</td>
              <td>${esc(fmtIst(p.ts_utc))}<span class="raw-ts-sub">raw: ${esc(p.ts_raw)}</span></td>
              <td class="num">${showNum(p.kw)}</td>
              <td class="num">${showNum(p.kwh_total)}</td>
              <td class="num">${showNum(p.effective_kw)}</td>
              <td class="num">${showNum(p.effective_kwh_total)}</td>
              <td><div class="flag-stack">${flags.join('')}</div></td>
            </tr>`;
          })
          .join('')
      : `<tr><td colspan="9" class="empty-cell">No packets match the current filter${
          all.length ? '.' : ' — ingest telemetry or load the sample feed first.'
        }</td></tr>`;

    document.getElementById('rawBody').innerHTML = `<section class="panel">
      <div class="panel-head"><h3>Stored packets</h3><span class="panel-hint">Newest first · append-only</span></div>
      <div class="table-wrap"><table class="data-table raw-table">
        <thead><tr><th>Packet</th><th>Meter</th><th>Machine</th><th>Timestamp (IST)</th><th class="num">Raw kW</th><th class="num">Raw kwh_total</th><th class="num">Effective kW</th><th class="num">Effective kwh_total</th><th>Flags</th></tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
    </section>`;
  }

  // -------------------------------------------------------------------------
  // Wiring
  // -------------------------------------------------------------------------
  function bindEvents() {
    document.getElementById('loginForm').addEventListener('submit', (ev) => {
      ev.preventDefault();
      doLogin();
    });

    document.querySelectorAll('.roster-user').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.roster-user').forEach((b) => b.classList.remove('selected'));
        btn.classList.add('selected');
        const pin = document.getElementById('pinInput');
        pin.value = btn.dataset.pin || '';
        document.getElementById('loginError').textContent = '';
        document.getElementById('loginBtn').focus();
      });
    });

    document.getElementById('logoutBtn').addEventListener('click', doLogout);
    document.getElementById('refreshBtn').addEventListener('click', () => {
      refreshActive();
      refreshAlertBadge();
    });
    document.getElementById('loadSampleBtn').addEventListener('click', loadSample);

    document.querySelectorAll('.tab').forEach((tab) => {
      tab.addEventListener('click', () => switchTab(tab.dataset.tab));
    });

    document.getElementById('reportLoadBtn').addEventListener('click', () => {
      state.reportDate = document.getElementById('reportDateInput').value;
      refreshActive();
    });

    const rawSearch = document.getElementById('rawSearch');
    rawSearch.addEventListener('input', () => {
      state.rawQuery = rawSearch.value;
      if (state.rawPackets) renderRawTable();
    });
    document.querySelectorAll('#rawFilter .seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.rawFilter = btn.dataset.filter || 'all';
        document.querySelectorAll('#rawFilter .seg-btn').forEach((b) => b.classList.toggle('active', b === btn));
        if (state.rawPackets) renderRawTable();
      });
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
