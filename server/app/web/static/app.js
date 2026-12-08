(function () {
  'use strict';

  const el = (id) => document.getElementById(id);
  const state = {
    devices: [],
    selected: null,
    device: null,
    dragging: false,
    pendingLevel: null
  };

  function toast(message, bad) {
    const node = el('toast');
    node.textContent = message;
    node.className = 'toast show' + (bad ? ' bad' : '');
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => { node.className = 'toast'; }, 2400);
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: { 'Content-Type': 'application/json' } }, options || {});
    const response = await fetch(path, opts);
    if (response.status === 401) { location.href = '/login'; throw new Error('unauthorized'); }
    let data = null;
    try { data = await response.json(); } catch (e) { data = { ok: false, message: '响应解析失败' }; }
    if (!response.ok && data && data.message) throw new Error(data.message);
    return data;
  }

  const pct = (value) => (typeof value === 'number' && isFinite(value)) ? Math.round(value) : null;

  function fmtBytes(bytes) {
    if (!bytes && bytes !== 0) return '--';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let value = bytes;
    let i = 0;
    while (value >= 1024 && i < units.length - 1) { value /= 1024; i += 1; }
    return value.toFixed(value >= 10 || i === 0 ? 0 : 1) + ' ' + units[i];
  }

  function fmtUptime(seconds) {
    if (!seconds && seconds !== 0) return '--';
    const days = Math.floor(seconds / 86400);
    const hours = Math.floor((seconds % 86400) / 3600);
    const mins = Math.floor((seconds % 3600) / 60);
    if (days > 0) return days + ' 天 ' + hours + ' 小时';
    if (hours > 0) return hours + ' 小时 ' + mins + ' 分';
    return mins + ' 分';
  }

  function relTime(ts) {
    if (!ts) return '从未';
    const diff = Date.now() / 1000 - ts;
    if (diff < 5) return '刚刚';
    if (diff < 60) return Math.round(diff) + ' 秒前';
    if (diff < 3600) return Math.round(diff / 60) + ' 分钟前';
    if (diff < 86400) return Math.round(diff / 3600) + ' 小时前';
    return Math.round(diff / 86400) + ' 天前';
  }

  function clockTime(ts) {
    if (!ts) return '--';
    const d = new Date(ts * 1000);
    return d.toLocaleTimeString('zh-CN', { hour12: false });
  }

  // ---------- 设备列表 ----------
  function renderDevices(devices) {
    state.devices = devices || [];
    el('device-count').textContent = String(state.devices.length);
    const list = el('device-list');

    if (!state.devices.length) {
      list.innerHTML = '<li class="placeholder">暂无设备</li>';
      return;
    }

    list.innerHTML = '';
    state.devices.forEach((device) => {
      const li = document.createElement('li');
      li.className = 'item' + (device.id === state.selected ? ' active' : '');
      li.addEventListener('click', () => selectDevice(device.id));

      const name = document.createElement('span');
      name.className = 'name';
      const pip = document.createElement('span');
      pip.className = 'pip ' + (device.online ? 'on' : 'off');
      name.appendChild(pip);
      name.appendChild(document.createTextNode(device.name));

      const sub = document.createElement('span');
      sub.className = 'sub';
      const cpu = device.metrics && pct(device.metrics.cpu);
      sub.textContent = (cpu === null ? '--' : cpu + '% CPU') + ' · ' + relTime(device.last_seen);

      li.appendChild(name);
      li.appendChild(sub);
      list.appendChild(li);
    });
  }

  // ---------- 详情 ----------
  function renderStats(device) {
    const m = device.metrics || {};
    const cpu = pct(m.cpu);
    el('stat-cpu').textContent = cpu === null ? '--' : String(cpu);

    const memPct = m.mem_total ? pct(m.mem_used / m.mem_total * 100) : null;
    el('stat-mem').textContent = memPct === null ? '--' : String(memPct);
    el('stat-mem').parentElement.title = m.mem_total
      ? fmtBytes(m.mem_used) + ' / ' + fmtBytes(m.mem_total)
      : '';

    const diskPct = m.disk_total ? pct(m.disk_used / m.disk_total * 100) : null;
    el('stat-disk').textContent = diskPct === null ? '--' : String(diskPct);
    el('stat-disk').parentElement.title = m.disk_total
      ? fmtBytes(m.disk_used) + ' / ' + fmtBytes(m.disk_total)
      : '';

    el('stat-uptime').textContent = fmtUptime(m.uptime);
  }

  function renderChart(history) {
    const W = 600, H = 140;
    const points = (key, totalKey) => {
      if (!history.length) return '';
      const step = history.length > 1 ? W / (history.length - 1) : 0;
      return history.map((row, index) => {
        let value = 0;
        if (totalKey) {
          value = row[totalKey] ? (row[key] / row[totalKey]) * 100 : 0;
        } else {
          value = row[key] || 0;
        }
        const x = (index * step).toFixed(1);
        const y = (H - Math.max(0, Math.min(100, value)) / 100 * H).toFixed(1);
        return x + ',' + y;
      }).join(' ');
    };
    el('line-cpu').setAttribute('points', points('cpu', null));
    el('line-mem').setAttribute('points', points('mem_used', 'mem_total'));
  }

  function renderVolume(device) {
    const vol = device.volume || {};
    const level = (typeof vol.level === 'number') ? vol.level : 0;
    const range = el('vol-range');

    if (!state.dragging) {
      range.value = String(level);
      range.style.setProperty('--fill', level + '%');
      el('vol-big').textContent = String(level);
    }
    el('vol-state').textContent = vol.muted ? '静音' : (level + '%');
    el('vol-mute').textContent = vol.muted ? '取消静音' : '静音';
    el('vol-mute').classList.toggle('active', !!vol.muted);
    el('vol-note').textContent = device.online
      ? '指令会在下一次上报时下发（最长约 10 秒）。'
      : '设备当前离线，指令会排队等待下次上线。';
  }

  function renderCommands(commands) {
    const rows = el('cmd-rows');
    el('cmd-state').textContent = commands.length + ' 条';
    if (!commands.length) {
      rows.innerHTML = '<tr><td class="placeholder">暂无</td></tr>';
      return;
    }
    rows.innerHTML = '';
    commands.forEach((command) => {
      let payload = {};
      try { payload = JSON.parse(command.payload || '{}'); } catch (e) { payload = {}; }
      const summary = command.kind === 'volume.set'
        ? '设为 ' + payload.level + '%'
        : (payload.muted ? '静音' : '取消静音');

      const tr = document.createElement('tr');
      const tdTime = document.createElement('td');
      tdTime.className = 'muted';
      tdTime.textContent = clockTime(command.created);
      const tdWhat = document.createElement('td');
      tdWhat.textContent = summary;
      const tdState = document.createElement('td');
      const statusText = { pending: '待下发', delivered: '已下发', done: '已执行', failed: '失败' }[command.status] || command.status;
      tdState.className = command.status === 'done' ? 'ok' : (command.status === 'failed' ? 'bad' : 'muted');
      tdState.textContent = statusText;

      tr.appendChild(tdTime);
      tr.appendChild(tdWhat);
      tr.appendChild(tdState);
      rows.appendChild(tr);
    });
  }

  function renderAudit(rows) {
    const body = el('audit-rows');
    if (!rows || !rows.length) {
      body.innerHTML = '<tr><td colspan="4" class="placeholder">暂无</td></tr>';
      return;
    }
    body.innerHTML = '';
    rows.forEach((row) => {
      const tr = document.createElement('tr');
      const tdTime = document.createElement('td');
      tdTime.className = 'muted';
      tdTime.textContent = clockTime(row.ts);
      const tdIp = document.createElement('td');
      tdIp.className = 'muted';
      tdIp.textContent = row.ip || '--';
      const tdAction = document.createElement('td');
      tdAction.textContent = row.action;
      const tdDetail = document.createElement('td');
      tdDetail.className = 'muted cut';
      tdDetail.textContent = row.detail || '';
      tdDetail.title = row.detail || '';
      tr.appendChild(tdTime);
      tr.appendChild(tdIp);
      tr.appendChild(tdAction);
      tr.appendChild(tdDetail);
      body.appendChild(tr);
    });
  }

  function renderDevice(payload) {
    const device = payload.device;
    state.device = device;

    el('empty').classList.add('hidden');
    el('detail').classList.remove('hidden');

    el('dev-name').textContent = device.name;
    el('dev-meta').textContent = [
      device.hostname || '未知主机',
      device.os || '',
      device.arch || '',
      'agent ' + (device.agent_version || '--'),
      '最近上报 ' + relTime(device.last_seen)
    ].filter(Boolean).join(' · ');

    el('dev-status').textContent = device.online ? '在线' : '离线';
    el('dev-status').className = 'status ' + (device.online ? 'on' : 'off');

    renderStats(device);
    renderChart(payload.history || []);
    renderVolume(device);
    renderCommands(payload.commands || []);
  }

  // ---------- 数据拉取 ----------
  async function refreshOverview() {
    try {
      const data = await api('/api/overview');
      renderDevices(data.devices);
      renderAudit(data.audit);
      el('server-info').textContent = '端口 ' + data.server.port;
      el('interval').textContent = data.server.interval;
      el('offline-after').textContent = data.server.offline_after;

      if (!state.selected && data.devices.length) selectDevice(data.devices[0].id);
      if (state.selected && !data.devices.some((d) => d.id === state.selected)) {
        state.selected = null;
        el('detail').classList.add('hidden');
        el('empty').classList.remove('hidden');
      }
    } catch (err) {
      if (err.message !== 'unauthorized') el('server-info').textContent = '连接中断';
    }
  }

  async function refreshDevice() {
    if (!state.selected) return;
    try {
      const data = await api('/api/devices/' + encodeURIComponent(state.selected));
      renderDevice(data);
    } catch (err) {
      if (err.message !== 'unauthorized') toast(err.message, true);
    }
  }

  function selectDevice(id) {
    state.selected = id;
    renderDevices(state.devices);
    refreshDevice();
  }

  // ---------- 音量操作 ----------
  const range = el('vol-range');
  range.addEventListener('input', function () {
    state.dragging = true;
    const value = parseInt(range.value, 10);
    range.style.setProperty('--fill', value + '%');
    el('vol-big').textContent = String(value);
  });
  range.addEventListener('change', function () {
    state.dragging = false;
    state.pendingLevel = parseInt(range.value, 10);
  });

  async function sendVolume(level) {
    if (!state.selected) return;
    try {
      await api('/api/devices/' + encodeURIComponent(state.selected) + '/volume', {
        method: 'POST',
        body: JSON.stringify({ level: level })
      });
      toast('音量指令已排队');
      setTimeout(refreshDevice, 600);
    } catch (err) { toast(err.message, true); }
  }

  el('vol-apply').addEventListener('click', function () {
    const level = state.pendingLevel !== null ? state.pendingLevel : parseInt(range.value, 10);
    state.pendingLevel = null;
    sendVolume(level);
  });

  el('vol-mute').addEventListener('click', async function () {
    if (!state.selected) return;
    const muted = !(state.device && state.device.volume && state.device.volume.muted);
    try {
      await api('/api/devices/' + encodeURIComponent(state.selected) + '/volume', {
        method: 'POST',
        body: JSON.stringify({ muted: muted })
      });
      toast(muted ? '已下发静音指令' : '已下发取消静音指令');
      setTimeout(refreshDevice, 600);
    } catch (err) { toast(err.message, true); }
  });

  el('logout').addEventListener('click', async function () {
    try { await api('/api/logout', { method: 'POST' }); } catch (e) { /* ignore */ }
    location.href = '/login';
  });

  refreshOverview();
  setInterval(refreshOverview, 5000);
  setInterval(refreshDevice, 3000);
})();
