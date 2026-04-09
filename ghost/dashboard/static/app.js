// ── State ────────────────────────────────────────────────────────────────
let _snap = null;
let _pollTimer = null;
let _configData = {};  // schema + valores vindos de /api/config

// ── Sidebar toggle ───────────────────────────────────────────────────────
function toggleSidebar() {
  const sidebar = document.getElementById('sidebar');
  const container = document.querySelector('.app-container');
  const collapsed = sidebar.classList.toggle('collapsed');
  container.classList.toggle('sidebar-collapsed', collapsed);
  localStorage.setItem('sidebarCollapsed', collapsed ? '1' : '0');
}

// Restaurar estado do sidebar ao carregar
(function initSidebar() {
  if (localStorage.getItem('sidebarCollapsed') === '1') {
    document.addEventListener('DOMContentLoaded', () => {
      document.getElementById('sidebar')?.classList.add('collapsed');
      document.querySelector('.app-container')?.classList.add('sidebar-collapsed');
    });
  }
})();

// ── Init ─────────────────────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  updateDateBadge();
  fetchSnapshot();
  fetchBotControl();
  _pollTimer = setInterval(() => { fetchSnapshot(); fetchBotControl(); }, 5000);
});

// ── Navigation ───────────────────────────────────────────────────────────
function showSection(name) {
  document.querySelectorAll('.section').forEach(s => s.classList.remove('active'));
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
  document.getElementById(`section-${name}`).classList.add('active');
  event.currentTarget.classList.add('active');
  if (name === 'params') fetchConfig();
  if (name === 'strategies') fetchStrategies();
  if (name === 'report') fetchReport();
}

// ── Fetch ─────────────────────────────────────────────────────────────────
async function fetchSnapshot() {
  try {
    const res = await fetch('/api/snapshot');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    _snap = await res.json();
    renderAll(_snap);
    setLastUpdate();
  } catch (e) {
    setBotStatus('offline');
    document.getElementById('lastUpdate').textContent = 'Erro na conexão';
  }
}

// ── Render All ────────────────────────────────────────────────────────────
function renderAll(snap) {
  renderOperational(snap.operational, snap.session);
  renderPause(snap.pause);
  renderComponents(snap.events);
  renderOpenPositions(snap.open_positions);
  renderEventsOverview(snap.events);
  renderTradesTable(snap.trades);
  renderEventsTable(snap.events);
  inferBotStatus(snap);
  renderXpBar(snap);
}

// ── Operational KPIs ──────────────────────────────────────────────────────
function renderOperational(op, sess) {
  setText('balance',      fmt_currency(op.balance));
  setText('equity',       fmt_currency(op.equity));
  setText('cycleCounter', '#' + op.cycle_counter);
  setText('openPositions', op.open_positions);
  setText('executedOrders', sess.executed_orders ?? '--');

  const floatEl = document.getElementById('profitFloat');
  floatEl.textContent = fmt_pnl(op.profit_floating);
  colorPnl(floatEl, op.profit_floating);

  const pnlEl = document.getElementById('sessionPnl');
  pnlEl.textContent = fmt_pnl(op.session_pnl);
  colorPnl(pnlEl, op.session_pnl);

  setText('totalTrades', sess.total_trades ?? '--');

  const wr = sess.win_rate_pct;
  const wrEl = document.getElementById('winRate');
  wrEl.textContent = wr != null ? wr.toFixed(1) + '%' : '--';
  if (wr >= 50) wrEl.className = 'stat-value stat-value--sm positive';
  else if (wr > 0) wrEl.className = 'stat-value stat-value--sm negative';

  const pnlDiaEl = document.getElementById('pnlDia');
  const pnlDia = sess.total_pnl;
  pnlDiaEl.textContent = pnlDia != null ? fmt_pnl(pnlDia) : '--';
  colorPnl(pnlDiaEl, pnlDia);
}

// ── Pause Panel ───────────────────────────────────────────────────────────
function renderPause(pause) {
  const badge = document.getElementById('pauseBadge');
  const panel = document.getElementById('pausePanel');

  if (pause.is_paused) {
    badge.textContent = 'PAUSADO';
    badge.className = 'badge badge--danger';
    panel.style.borderColor = 'rgba(255,77,77,.3)';
  } else {
    badge.textContent = 'RODANDO';
    badge.className = 'badge badge--ok';
    panel.style.borderColor = '';
  }

  setText('pauseState',  pause.is_paused ? 'Pausado' : 'Operacional');
  setText('pauseReason', pause.pause_reason  ?? '—');
  setText('pauseDetail', pause.detail        || '—');
  setText('pauseResume', pause.auto_resume_after ? fmt_iso(pause.auto_resume_after) : '—');
  setText('pauseTotal',  pause.total_pauses ?? 0);
}

// ── Components (derived from recent events) ───────────────────────────────
let _mt5WasOk = true;  // rastreia estado anterior para detectar transição ok → erro

function renderComponents(events) {
  // Conta erros recentes por componente nos últimos 20 eventos
  const errs = { MT5: 0, Telegram: 0, AI: 0, Feed: 0 };
  for (const ev of (events || []).slice(0, 20)) {
    const p = ev.payload || {};
    if (ev.event_type === 'operational_paused') {
      const mtErr = (p.mt5 || {}).consecutive_errors;
      if (mtErr != null) errs.MT5 = mtErr;
      const tgErr = (p.telegram || {}).consecutive_errors;
      if (tgErr != null) errs.Telegram = tgErr;
      const aiErr = (p.ai || {}).consecutive_errors;
      if (aiErr != null) errs.AI = aiErr;
    }
    if (p.connection_unavailable) errs.MT5 = Math.max(errs.MT5, 1);
  }

  // ── Alerta de MT5 desconectado ────────────────────────────────────────
  const mt5Ok = errs.MT5 === 0;
  let alertBanner = document.getElementById('mt5AlertBanner');
  if (!alertBanner) {
    alertBanner = document.createElement('div');
    alertBanner.id = 'mt5AlertBanner';
    alertBanner.style.cssText = 'display:none;position:fixed;top:0;left:0;right:0;z-index:9999;background:#c0392b;color:#fff;font-weight:700;text-align:center;padding:10px 16px;font-size:.95rem;letter-spacing:.03em;';
    alertBanner.innerHTML = '⚠️ MT5 DESCONECTADO — O terminal MetaTrader 5 precisa estar aberto e conectado para o robô operar. Verifique e não feche o MT5.';
    document.body.prepend(alertBanner);
  }
  if (!mt5Ok) {
    alertBanner.style.display = 'block';
    if (_mt5WasOk) {
      // Transição ok → erro: toca notificação sonora se disponível
      try { new Audio('data:audio/wav;base64,UklGRl9vT19XQVZFZm10IBAAAA').play(); } catch {}
    }
  } else {
    alertBanner.style.display = 'none';
  }
  _mt5WasOk = mt5Ok;
  // ─────────────────────────────────────────────────────────────────────

  const grid = document.getElementById('componentsGrid');
  grid.innerHTML = '';
  const items = [
    { name: 'MT5',      errs: errs.MT5,      max: 3 },
    { name: 'Telegram', errs: errs.Telegram,  max: 5 },
    { name: 'AI',       errs: errs.AI,        max: 3 },
    { name: 'Feed',     errs: errs.Feed,      max: 2 },
  ];
  items.forEach(item => {
    const cls = item.errs === 0 ? 'ok' : item.errs >= item.max ? 'danger' : 'warn';
    const stat = item.errs === 0 ? '✓ ok' : `${item.errs} erros`;
    grid.insertAdjacentHTML('beforeend', `
      <div class="comp-card ${cls}">
        <span class="comp-name">${item.name}</span>
        <span class="comp-stat">${stat}</span>
      </div>
    `);
  });
}

// ── Open Positions ────────────────────────────────────────────────────────
function renderOpenPositions(positions) {
  document.getElementById('openPosBadge').textContent = (positions || []).length;
  const tbody = document.getElementById('openPositionsBody');
  if (!positions || positions.length === 0) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty-row">Nenhuma posição aberta</td></tr>';
    return;
  }
  tbody.innerHTML = positions.map(p => `
    <tr>
      <td>${p.symbol ?? '--'}</td>
      <td>${p.direction ?? p.side ?? '--'}</td>
      <td>${fmt_lot(p.lot_size)}</td>
      <td>${fmt_price(p.entry_price)}</td>
      <td class="${pnl_class(p.current_profit ?? p.profit ?? p.pnl ?? 0)}">${fmt_pnl(p.current_profit ?? p.profit ?? p.pnl ?? 0)}</td>
      <td>${fmt_ts_short(p.opened_at)}</td>
    </tr>
  `).join('');
}

// ── Events Overview ───────────────────────────────────────────────────────
function renderEventsOverview(events) {
  const tbody = document.getElementById('eventsOverviewBody');
  const rows = (events || []).slice(0, 10);
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="4" class="empty-row">Sem eventos</td></tr>';
    return;
  }
  tbody.innerHTML = rows.map(ev => `
    <tr>
      <td>${fmt_ts_short(ev.timestamp)}</td>
      <td>${event_tag(ev.event_type)}</td>
      <td>${ev.symbol ?? '—'}</td>
      <td>${event_summary(ev)}</td>
    </tr>
  `).join('');
}

// ── Trades Table ──────────────────────────────────────────────────────────
function renderTradesTable(trades) {
  const tbody = document.getElementById('tradesBody');
  if (!trades || trades.length === 0) {
    tbody.innerHTML = '<tr><td colspan="9" class="empty-row">Sem trades hoje</td></tr>';
    return;
  }
  tbody.innerHTML = trades.map(t => `
    <tr>
      <td>${fmt_ts_short(t.timestamp)}</td>
      <td>${t.symbol}</td>
      <td>${t.direction ?? '--'}</td>
      <td>${fmt_lot(t.lot_size)}</td>
      <td>${fmt_price(t.entry_price)}</td>
      <td>${fmt_price(t.exit_price)}</td>
      <td class="${pnl_class(t.pnl)}">${fmt_pnl(t.pnl)}</td>
      <td>${t.duration_minutes != null ? t.duration_minutes.toFixed(0) : '--'}</td>
      <td class="txt-dim">${fmt_exit_reason(t.exit_reason)}</td>
    </tr>
  `).join('');
}

// ── Events Table ──────────────────────────────────────────────────────────
function renderEventsTable(events) {
  const tbody = document.getElementById('eventsBody');
  if (!events || events.length === 0) {
    tbody.innerHTML = '<tr><td colspan="5" class="empty-row">--</td></tr>';
    return;
  }
  tbody.innerHTML = events.map(ev => `
    <tr>
      <td>${fmt_ts_short(ev.timestamp)}</td>
      <td>${event_tag(ev.event_type)}</td>
      <td>${ev.symbol ?? '—'}</td>
      <td class="txt-dim" style="font-size:.7rem">${ev.cycle_id ? ev.cycle_id.slice(-8) : '—'}</td>
      <td class="txt-dim" style="font-size:.7rem;max-width:300px;overflow:hidden;text-overflow:ellipsis">${payload_summary(ev.payload)}</td>
    </tr>
  `).join('');
}

// ── Bot Control ───────────────────────────────────────────────────────────
async function fetchBotControl() {
  try {
    const res = await fetch('/api/control/status');
    if (!res.ok) return;
    const data = await res.json();
    _updateCtrlButtons(data.running);
  } catch { /* servidor offline — botões ficam no estado anterior */ }
}

async function startBot() {
  _ctrlMsg('Iniciando…');
  _setCtrlBusy(true);
  const liveOrders = !!(document.getElementById('chkLiveOrders')?.checked);
  try {
    const res = await fetch('/api/control/start', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ live_orders: liveOrders }),
    });
    const data = await res.json();
    _ctrlMsg(data.message ?? (data.ok ? 'Iniciado.' : 'Erro.'), !data.ok);
    if (data.ok) _updateCtrlButtons(true);
  } catch (e) {
    _ctrlMsg('Falha de conexão.', true);
  } finally {
    _setCtrlBusy(false);
  }
}

async function stopBot() {
  _ctrlMsg('Parando…');
  _setCtrlBusy(true);
  try {
    const res = await fetch('/api/control/stop', { method: 'POST' });
    const data = await res.json();
    _ctrlMsg(data.message ?? (data.ok ? 'Parado.' : 'Erro.'), !data.ok);
    if (data.ok) _updateCtrlButtons(false);
  } catch (e) {
    _ctrlMsg('Falha de conexão.', true);
  } finally {
    _setCtrlBusy(false);
  }
}

function _updateCtrlButtons(running) {
  const btnStart = document.getElementById('btnStart');
  const btnStop  = document.getElementById('btnStop');
  if (!btnStart || !btnStop) return;
  btnStart.disabled = running;
  btnStop.disabled  = !running;
}

function _setCtrlBusy(busy) {
  const btnStart = document.getElementById('btnStart');
  const btnStop  = document.getElementById('btnStop');
  if (!btnStart || !btnStop) return;
  if (busy) { btnStart.disabled = true; btnStop.disabled = true; }
}

function _ctrlMsg(msg, isError = false) {
  const el = document.getElementById('ctrlMsg');
  if (!el) return;
  el.textContent = msg;
  el.className = isError ? 'ctrl-msg ctrl-msg--error' : 'ctrl-msg';
}

// ── Bot Status Indicator ──────────────────────────────────────────────────
function inferBotStatus(snap) {
  if (snap.pause?.is_paused) { setBotStatus('paused'); return; }
  const ts = snap.operational?.last_event_ts;
  if (!ts) { setBotStatus('offline'); return; }
  const diff = (Date.now() - new Date(ts).getTime()) / 1000;
  setBotStatus(diff < 120 ? 'online' : 'offline');
}

function setBotStatus(state) {
  const pill = document.getElementById('botStatusPill');
  if (state === 'online')  { pill.textContent = '⬤ Rodando';  pill.className = 'status-pill'; }
  if (state === 'paused')  { pill.textContent = '⏸ Pausado';  pill.className = 'status-pill paused'; }
  if (state === 'offline') { pill.textContent = '● Offline';  pill.className = 'status-pill offline'; }
}

// ── Helpers ───────────────────────────────────────────────────────────────
function setText(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val != null ? val : '--';
}

function colorPnl(el, val) {
  el.classList.remove('positive', 'negative', 'neutral');
  if (val > 0) el.classList.add('positive');
  else if (val < 0) el.classList.add('negative');
  else el.classList.add('neutral');
}

function pnl_class(val) {
  if (val > 0) return 'pnl-pos';
  if (val < 0) return 'pnl-neg';
  return 'pnl-zero';
}

function fmt_exit_reason(r) {
  if (!r || r === '--') return '--';
  const s = String(r).trim();

  // [tp 1.23456] ou [sl 1.23456] — preco exato do MT5
  const tp = s.match(/^\[tp\s+([\d.]+)\]$/i);
  if (tp) return `Take Profit (${parseFloat(tp[1]).toFixed(5)})`;
  const sl = s.match(/^\[sl\s+([\d.]+)\]$/i);
  if (sl) return `Stop Loss (${parseFloat(sl[1]).toFixed(5)})`;

  // GHOST_CLOSE_xxx — comentario de fechamento do MT5
  const ghost = s.match(/^GHOST_CLOSE_(.+)$/i);
  if (ghost) {
    const inner = ghost[1].toLowerCase();
    if (inner.startsWith('supp')) return 'Fechado em suporte';
    if (inner.startsWith('res'))  return 'Fechado em resistência';
    if (inner.startsWith('trai')) return 'Stop móvel ativado';
    if (inner.startsWith('tp'))   return 'Take Profit';
    if (inner.startsWith('sl'))   return 'Stop Loss';
    if (inner.startsWith('dail')) return 'Meta diária atingida';
    if (inner.startsWith('inst')) return 'Mercado instável';
    return `Fechado (${ghost[1]})`;
  }

  // valores do enum ExitReason
  const map = {
    stop_loss:          'Stop Loss',
    take_profit:        'Take Profit',
    trailing_stop:      'Stop móvel ativado',
    resistance_level:   'Fechado em resistência',
    support_level:      'Fechado em suporte',
    daily_target:       'Meta diária atingida',
    market_instability: 'Mercado instável',
    manual:             'Fechamento manual',
    end_of_data:        'Fim dos dados',
    sl_tp_ou_manual:    'SL/TP ou manual (MT5)',
    trailing_atr:       'Stop móvel (ATR)',
    'trailing_stop: stop móvel fechou no lucro': 'Stop móvel no lucro',
  };
  const key = s.toLowerCase();
  if (map[key]) return map[key];

  // fallback: retorna o original mas legível
  return s.replace(/_/g, ' ');
}

function fmt_currency(v) {
  if (v == null) return '--';
  return v.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmt_pnl(v) {
  if (v == null) return '--';
  const s = v >= 0 ? '+' : '';
  return s + v.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmt_lot(v) {
  if (v == null) return '--';
  return parseFloat(v).toFixed(2);
}

function fmt_price(v) {
  if (v == null) return '--';
  return parseFloat(v).toFixed(5);
}

function fmt_ts_short(ts) {
  if (!ts) return '--';
  try {
    const d = new Date(ts);
    return d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch { return ts; }
}

function fmt_iso(ts) {
  if (!ts) return '--';
  try {
    const d = new Date(ts);
    return d.toLocaleString('pt-BR');
  } catch { return ts; }
}

function event_tag(type) {
  if (!type) return '<span class="ev-tag ev-tag--default">?</span>';
  if (type.includes('blocked') || type.includes('budget')) return `<span class="ev-tag ev-tag--blocked">${type}</span>`;
  if (type.includes('paused') || type.includes('pause'))   return `<span class="ev-tag ev-tag--paused">${type}</span>`;
  if (type.includes('decision'))                           return `<span class="ev-tag ev-tag--decision">${type}</span>`;
  return `<span class="ev-tag ev-tag--default">${type}</span>`;
}

function event_summary(ev) {
  const p = ev.payload || {};
  if (p.reason) return p.reason;
  if (p.signal) return `sinal=${p.signal}`;
  if (p.is_paused != null) return `paused=${p.is_paused}`;
  return '—';
}

function payload_summary(p) {
  if (!p) return '{}';
  try {
    const s = JSON.stringify(p);
    return s.length > 120 ? s.slice(0, 117) + '...' : s;
  } catch { return '{}'; }
}

function updateDateBadge() {
  const now = new Date();
  document.getElementById('dateBadge').textContent =
    now.toLocaleDateString('pt-BR', { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' });
}

function setLastUpdate() {
  const now = new Date();
  document.getElementById('lastUpdate').textContent =
    'Atualizado: ' + now.toLocaleTimeString('pt-BR');
}

// ── Parâmetros ────────────────────────────────────────────────────────────
const _SYMBOLS_ALL = ['EURUSD','GBPUSD','USDJPY','AUDUSD','USDCAD','USDCHF','NZDUSD','BTCUSD','ETHUSD'];

async function fetchConfig() {
  try {
    const res = await fetch('/api/config');
    if (!res.ok) return;
    _configData = await res.json();
    renderParams(_configData);
  } catch (e) {
    document.getElementById('paramsFeedback').textContent = 'Erro ao carregar parâmetros.';
  }
}

// Descrições exibidas em tooltip (popup ao passar o mouse no ícone ?)
const _PARAM_HINTS = {
  INITIAL_LOT:                          'Tamanho base do lote para cada abertura de ordem.',
  FIXED_SL_POINTS:                      'Stop Loss em pontos MT5. 0 = calculado automaticamente pela volatilidade do ativo (ATR).',
  FIXED_TP_POINTS:                      'Take Profit em pontos MT5. 0 = calculado automaticamente pela volatilidade do ativo (ATR).',
  MAX_RISK_PER_TRADE_PCT:               'Percentual máximo da banca arriscado em cada trade individual.',
  MAX_DAILY_LOSS_PCT:                   'Bot interrompe operações quando a perda acumulada no dia atingir este percentual.',
  MAX_CONCURRENT_POSITIONS:             'Número máximo de posições abertas simultaneamente pelo bot.',
  FOREX_DIRECIONAL_MIN_CONFIDENCE:      'Nota mínima (0–100) exigida para entrar em trades direcionais de Forex.',
  FOREX_LATERAL_MIN_CONFIDENCE:         'Nota mínima (0–100) exigida para entrar em trades de range/lateral de Forex.',
  CRYPTO_MOMENTUM_MIN_CONFIDENCE:       'Nota mínima (0–100) exigida para entrar em trades de momentum em Crypto.',
  SESSION_BUDGET_MAX_EXECUTIONS_TOTAL:  'Total máximo de ordens que o bot pode executar nesta sessão.',
  SESSION_BUDGET_MAX_EXECUTIONS_PER_SYMBOL: 'Máximo de ordens por símbolo individual nesta sessão.',
  SESSION_BUDGET_MAX_EXECUTIONS_FOREX:  'Total máximo de ordens em Forex nesta sessão.',
  SESSION_BUDGET_MAX_EXECUTIONS_CRYPTO: 'Total máximo de ordens em Crypto nesta sessão.',
  ACTIVE_SYMBOLS:                       'Pares de moeda que o bot monitora e pode operar.',
};

function renderParams(schema) {
  const grid = document.getElementById('paramsGrid');
  if (!grid) return;
  grid.innerHTML = '';

  const groups = [
    {
      title: 'Execução',
      tooltip: 'Como o robô abre operações: tamanho do lote, risco por trade, limite de perda diária e stop/take profit fixos em pontos.',
      keys: ['INITIAL_LOT','FIXED_SL_POINTS','FIXED_TP_POINTS','MAX_RISK_PER_TRADE_PCT','MAX_DAILY_LOSS_PCT','MAX_CONCURRENT_POSITIONS'],
    },
    {
      title: 'Confiança mínima',
      tooltip: 'Nota mínima (0–100) que o robô exige para entrar em um trade. Quanto maior, mais seletivo e menos operações ele faz.',
      keys: ['FOREX_DIRECIONAL_MIN_CONFIDENCE','FOREX_LATERAL_MIN_CONFIDENCE','CRYPTO_MOMENTUM_MIN_CONFIDENCE'],
    },
    {
      title: 'Budget por sessão',
      tooltip: 'Limite de operações que o robô pode abrir por sessão, no total e separado por tipo de ativo. Zera a cada reinício.',
      keys: ['SESSION_BUDGET_MAX_EXECUTIONS_TOTAL','SESSION_BUDGET_MAX_EXECUTIONS_PER_SYMBOL','SESSION_BUDGET_MAX_EXECUTIONS_FOREX','SESSION_BUDGET_MAX_EXECUTIONS_CRYPTO'],
    },
    {
      title: 'Símbolos ativos',
      tooltip: 'Quais pares de moeda o robô vai monitorar e operar. Alterações valem a partir do próximo ciclo.',
      keys: ['ACTIVE_SYMBOLS'],
    },
  ];

  for (const group of groups) {
    const card = document.createElement('div');
    card.className = 'params-card';

    const titleDiv = document.createElement('div');
    titleDiv.className = 'params-card-title';
    titleDiv.innerHTML = `<span>${group.title}</span>`
      + (group.tooltip
        ? `<span class="tooltip-btn" data-tooltip="${group.tooltip}">?</span>`
        : '');
    card.appendChild(titleDiv);

    for (const key of group.keys) {
      const item = schema[key];
      if (!item) continue;
      card.appendChild(_buildParamRow(key, item));
    }
    grid.appendChild(card);
  }
}

function _buildParamRow(key, item) {
  const row = document.createElement('div');
  row.className = 'param-row';

  const label = document.createElement('label');
  label.htmlFor = `param-${key}`;
  label.className = 'param-label';
  label.textContent = item.label;
  if (item.overridden) {
    const badge = document.createElement('span');
    badge.className = 'param-badge param-badge--custom';
    badge.textContent = 'personalizado';
    label.appendChild(badge);
  }
  const hint = _PARAM_HINTS[key];
  if (hint) {
    const infoBtn = document.createElement('span');
    infoBtn.className = 'tooltip-btn param-tooltip-btn';
    infoBtn.textContent = '?';
    infoBtn.dataset.tooltip = hint;
    label.appendChild(infoBtn);
  }

  let input;
  if (item.type === 'list') {
    input = document.createElement('div');
    input.className = 'param-symbols';
    input.id = `param-${key}`;
    const active = Array.isArray(item.value) ? item.value : [];
    for (const sym of _SYMBOLS_ALL) {
      const lbl = document.createElement('label');
      lbl.className = 'sym-chip';
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.value = sym;
      cb.checked = active.includes(sym);
      lbl.appendChild(cb);
      lbl.appendChild(document.createTextNode(sym));
      input.appendChild(lbl);
    }
  } else {
    input = document.createElement('input');
    input.type = 'number';
    input.id = `param-${key}`;
    input.className = 'param-input';
    input.value = item.value;
    input.min = item.min;
    input.max = item.max;
    input.step = item.step;
  }

  const def = document.createElement('span');
  def.className = 'param-default';
  def.textContent = `padrão: ${item.default}`;

  row.appendChild(label);
  row.appendChild(input);
  row.appendChild(def);

  return row;
}

async function saveConfig() {
  const body = {};
  for (const key of Object.keys(_configData)) {
    const item = _configData[key];
    if (item.type === 'list') {
      const container = document.getElementById(`param-${key}`);
      if (container) {
        body[key] = Array.from(container.querySelectorAll('input[type=checkbox]:checked')).map(cb => cb.value);
      }
    } else {
      const el = document.getElementById(`param-${key}`);
      if (el) body[key] = item.type === 'int' ? parseInt(el.value) : parseFloat(el.value);
    }
  }
  const fb = document.getElementById('paramsFeedback');
  fb.textContent = 'Salvando…';
  try {
    const res = await fetch('/api/config', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) });
    const data = await res.json();
    fb.textContent = data.message ?? (data.ok ? 'Salvo.' : 'Erro ao salvar.');
    fb.className = data.ok ? 'params-feedback params-feedback--ok' : 'params-feedback params-feedback--err';
    if (data.ok) {
      document.getElementById('paramsNotice').style.display = 'block';
      await fetchConfig();
    }
  } catch (e) {
    fb.textContent = 'Falha de conexão.';
    fb.className = 'params-feedback params-feedback--err';
  }
}

async function resetConfig() {
  if (!confirm('Restaurar todos os parâmetros para o padrão?\nEssa ação não pode ser desfeita.')) return;
  const fb = document.getElementById('paramsFeedback');
  try {
    const res = await fetch('/api/config/reset', { method: 'POST' });
    const data = await res.json();
    fb.textContent = data.message ?? 'Resetado.';
    fb.className = 'params-feedback params-feedback--ok';
    document.getElementById('paramsNotice').style.display = data.ok ? 'block' : 'none';
    await fetchConfig();
  } catch (e) {
    fb.textContent = 'Falha de conexão.';
  }
}

// ── Estratégias ───────────────────────────────────────────────────────────────────
let _stratData = null;
const _ALL_SYMBOLS = ['EURUSD','GBPUSD','USDJPY','AUDUSD','USDCAD','USDCHF','NZDUSD','BTCUSD','ETHUSD'];

async function fetchStrategies() {
  try {
    const res = await fetch('/api/strategies');
    if (!res.ok) return;
    _stratData = await res.json();
    renderStrategies(_stratData);
  } catch (e) {
    document.getElementById('stratFeedback').textContent = 'Erro ao carregar estratégias.';
  }
}

function renderStrategies(data) {
  _renderStrategyCards(data);
  _renderSymbolStrategyGrid(data);
  _updateStratDesc();
  // Esconder avaliação ao recarregar
  const ep = document.getElementById('stratEvalPanel');
  if (ep) ep.style.display = 'none';
}

/* ── Strategy Cards visuais (catálogo) ─────────────────────────────────────── */
function _renderStrategyCards(data) {
  const container = document.getElementById('stratCardsContainer');
  if (!container) return;
  container.innerHTML = '';

  for (const strat of data.strategies) {
    const riskColors = { conservador: '#22c55e', moderado: '#f59e0b', agressivo: '#ef4444' };
    const riskColor = riskColors[strat.risk_level] || '#6b7280';
    const autoTag = strat.auto_routed
      ? '<span class="strat-tag strat-tag--auto">auto</span>'
      : '<span class="strat-tag strat-tag--manual">manual</span>';

    const card = document.createElement('div');
    card.className = 'strat-card';
    card.innerHTML = `
      <div class="strat-card-top">
        <span class="strat-card-icon">${strat.icon}</span>
        <div class="strat-card-title-group">
          <span class="strat-card-name">${strat.label}</span>
          <div class="strat-card-tags">
            ${autoTag}
            <span class="strat-tag" style="color:${riskColor};border-color:${riskColor}40">${strat.risk_level}</span>
          </div>
        </div>
      </div>
      <p class="strat-card-desc">${strat.description}</p>
      <div class="strat-card-details">
        <div class="strat-card-detail">
          <span class="strat-card-detail-label">Entrada</span>
          <span class="strat-card-detail-value">${strat.entry}</span>
        </div>
        <div class="strat-card-detail">
          <span class="strat-card-detail-label">Saída</span>
          <span class="strat-card-detail-value">${strat.exit}</span>
        </div>
        <div class="strat-card-detail">
          <span class="strat-card-detail-label">Melhor para</span>
          <span class="strat-card-detail-value">${strat.best_for}</span>
        </div>
        <div class="strat-card-detail">
          <span class="strat-card-detail-label">Evitar quando</span>
          <span class="strat-card-detail-value strat-card-detail--warn">${strat.avoid_when}</span>
        </div>
      </div>
    `;
    container.appendChild(card);
  }
}

/* ── Grid de seleção por símbolo ───────────────────────────────────────────── */
function _renderSymbolStrategyGrid(data) {
  const grid = document.getElementById('stratSymbolGrid');
  const symStrat = data.symbol_strategy || {};
  grid.innerHTML = '';
  for (const sym of _ALL_SYMBOLS) {
    const forced = symStrat[sym] || [];
    const row = document.createElement('div');
    row.className = 'strat-sym-row';

    // Histórico do símbolo
    const hist = (data.history || {})[sym];
    let histHtml = '';
    if (hist && hist.total_trades > 0) {
      const pnlClass = hist.total_pnl >= 0 ? 'strat-pnl--pos' : 'strat-pnl--neg';
      histHtml = `<span class="strat-sym-hist">${hist.total_trades}t · ${hist.win_rate}% · <span class="${pnlClass}">$${hist.total_pnl > 0 ? '+' : ''}${hist.total_pnl.toFixed(0)}</span></span>`;
    }

    const lbl = document.createElement('div');
    lbl.className = 'strat-sym-info';
    lbl.innerHTML = `<span class="strat-sym-label">${sym}</span>${histHtml}`;
    row.appendChild(lbl);

    const chips = document.createElement('div');
    chips.className = 'strat-chips';
    for (const s of data.strategies) {
      const chip = document.createElement('label');
      chip.className = 'strat-chip' + (forced.includes(s.id) ? ' strat-chip--on' : '');
      chip.title = s.description;
      const cb = document.createElement('input');
      cb.type = 'checkbox';
      cb.value = s.id;
      cb.dataset.sym = sym;
      cb.checked = forced.includes(s.id);
      cb.addEventListener('change', () => {
        chip.classList.toggle('strat-chip--on', cb.checked);
        _updateStratDesc();
      });
      chip.appendChild(cb);
      chip.appendChild(document.createTextNode(s.icon + ' ' + s.label));
      chips.appendChild(chip);
    }
    row.appendChild(chips);
    grid.appendChild(row);
  }
}

function _renderStratParamsCards(data) {
  const container = document.getElementById('stratParamsContainer');
  container.innerHTML = '';
  for (const strat of data.strategies) {
    const schema = data.param_schema[strat.id];
    if (!schema) continue;
    const saved = (data.strategy_params || {})[strat.id] || {};
    const panel = document.createElement('div');
    panel.className = 'panel strat-params-panel';
    panel.dataset.stratId = strat.id;
    panel.innerHTML = `
      <div class="panel-header">
        <span class="panel-title">${strat.icon} ${strat.label}
          <span class="tooltip-btn" data-tooltip="${strat.description}">?</span>
        </span>
      </div>
    `;
    const body = document.createElement('div');
    body.className = 'panel-body';
    for (const [key, s] of Object.entries(schema)) {
      const val = saved[key] !== undefined ? saved[key] : s.default;
      const row = document.createElement('div');
      row.className = 'param-row';
      const hint = _stratParamHint(key);
      row.innerHTML = `
        <label class="param-label" for="sp-${strat.id}-${key}">${s.label}
          ${hint ? `<span class="tooltip-btn param-tooltip-btn" data-tooltip="${hint}">?</span>` : ''}
        </label>
      `;
      if (s.type === 'bool') {
        const tog = document.createElement('label');
        tog.className = 'bool-toggle';
        const cb = document.createElement('input');
        cb.type = 'checkbox'; cb.id = `sp-${strat.id}-${key}`;
        cb.checked = val; cb.addEventListener('change', _updateStratDesc);
        const span = document.createElement('span'); span.className = 'bool-toggle-track';
        tog.appendChild(cb); tog.appendChild(span);
        row.appendChild(tog);
      } else {
        const inp = document.createElement('input');
        inp.type = 'number'; inp.id = `sp-${strat.id}-${key}`;
        inp.className = 'param-input'; inp.value = val;
        inp.min = s.min; inp.max = s.max; inp.step = s.step;
        inp.addEventListener('input', _updateStratDesc);
        const def = document.createElement('span');
        def.className = 'param-default';
        def.textContent = `padrão: ${s.default}`;
        row.appendChild(inp); row.appendChild(def);
      }
      body.appendChild(row);
    }
    panel.appendChild(body);
    container.appendChild(panel);
  }
}

const _STRAT_PARAM_HINTS = {
  lot_multiplier:       'Multiplica o lote base do parâmetro global. 1.0 = usa o padrão, 0.5 = metade, 2.0 = dobro.',
  sl_multiplier:        'Multiplica o Stop Loss calculado. Valores maiores = mais espaço para a operação respirar.',
  tp_multiplier:        'Multiplica o Take Profit calculado. Valores maiores = busca ganhos maiores mas fecha menos.',
  min_confidence:       'Nota mínima (0–100) que o robô exige para entrar. Maior = mais seletivo, menos operações.',
  trailing_atr_factor:  'Fator do stop móvel em relação ao ATR. Maior = stop mais distânte, deixa o trade correr mais.',
  max_reentry_count:    'Quantas vezes o robô pode reentrar no mesmo símbolo após sair com lucro.',
  block_on_neutral_rsi: 'Se ativado, bloqueia entradas quando o RSI estiver na zona neutra (45–55).',
  require_volume_spike: 'Exige confirmação de volume alto antes de entrar. Reduz falsas entradas em cripto.',
};
function _stratParamHint(key) { return _STRAT_PARAM_HINTS[key] || ''; }

function _getStratFormState() {
  if (!_stratData) return null;
  const symStrat = {};
  document.querySelectorAll('#stratSymbolGrid input[type=checkbox]').forEach(cb => {
    if (cb.checked) {
      if (!symStrat[cb.dataset.sym]) symStrat[cb.dataset.sym] = [];
      symStrat[cb.dataset.sym].push(cb.value);
    }
  });
  const stratParams = {};
  document.querySelectorAll('#stratParamsContainer .strat-params-panel').forEach(panel => {
    const id = panel.dataset.stratId;
    const schema = _stratData.param_schema[id];
    if (!schema) return;
    stratParams[id] = {};
    for (const [key, s] of Object.entries(schema)) {
      const el = document.getElementById(`sp-${id}-${key}`);
      if (!el) continue;
      stratParams[id][key] = s.type === 'bool' ? el.checked
        : s.type === 'int' ? parseInt(el.value)
        : parseFloat(el.value);
    }
  });
  return { symStrat, stratParams };
}

function _updateStratDesc() {
  if (!_stratData) return;
  const state = _getStratFormState();
  if (!state) return;
  const panel = document.getElementById('stratDescPanel');
  const desc = document.getElementById('stratDesc');
  const lines = [];

  // Símbolos com override
  const forced = Object.entries(state.symStrat).filter(([,v]) => v.length > 0);
  if (forced.length === 0) {
    lines.push('ℹ️ <b>Seleção automática:</b> o robô vai identificar o regime de cada par e escolher a melhor estratégia sozinho a cada ciclo.');
  } else {
    lines.push('📌 <b>Estratégias forçadas por símbolo:</b>');
    for (const [sym, ids] of forced) {
      const names = ids.map(id => _stratData.strategies.find(s => s.id === id)?.label || id).join(' + ');
      lines.push(`  • <b>${sym}</b>: usar sempre <em>${names}</em>`);
    }
  }

  // Parâmetros que diferem do padrão
  const diffs = [];
  for (const strat of _stratData.strategies) {
    const schema = _stratData.param_schema[strat.id];
    if (!schema) continue;
    const params = state.stratParams[strat.id] || {};
    for (const [key, s] of Object.entries(schema)) {
      const val = params[key];
      if (val === undefined || val === s.default) continue;
      diffs.push({ strat: strat.label, key, label: s.label, val, def: s.default });
    }
  }
  if (diffs.length > 0) {
    lines.push('⚙️ <b>Ajustes personalizados:</b>');
    for (const d of diffs) {
      let impact = '';
      if (d.key === 'lot_multiplier') impact = d.val > d.def ? 'lote maior → mais lucro e mais risco' : 'lote menor → menos risco';
      else if (d.key === 'sl_multiplier') impact = d.val > d.def ? 'stop mais largo → menos stops levados' : 'stop mais curto → para mais rápido no prejuízo';
      else if (d.key === 'tp_multiplier') impact = d.val > d.def ? 'TP maior → busca ganhos maiores, fecha menos vezes' : 'TP menor → fecha mais rápido com menos lucro';
      else if (d.key === 'min_confidence') impact = d.val > d.def ? 'mais seletivo → menos trades' : 'menos seletivo → mais trades (maior risco)';
      else if (d.key === 'trailing_atr_factor') impact = d.val > d.def ? 'stop móvel mais distante → deixa o trade correr mais' : 'stop móvel mais próximo → trava lucro mais cedo';
      else if (d.key === 'max_reentry_count') impact = d.val > d.def ? 'mais reentradas permitidas' : 'reentradas bloqueadas';
      else if (d.key === 'block_on_neutral_rsi') impact = d.val ? 'RSI neutro bloqueia entrada' : 'ignora RSI neutro';
      else if (d.key === 'require_volume_spike') impact = d.val ? 'exige confirmação de volume alto' : 'entra sem spike de volume';
      lines.push(`  • <b>${d.strat}</b> — ${d.label}: <em>${d.val}</em> (padrão: ${d.def})${impact ? ' → ' + impact : ''}`);
    }
  } else {
    lines.push('✅ Todos os parâmetros estão no padrão recomendado.');
  }

  desc.innerHTML = lines.join('<br>');
  panel.style.display = 'block';
}

async function saveStrategies() {
  const state = _getStratFormState();
  if (!state) return;
  const fb = document.getElementById('stratFeedback');
  fb.textContent = 'Analisando e salvando…';
  fb.className = 'params-feedback';

  const payload = { symbol_strategy: state.symStrat, strategy_params: state.stratParams };

  try {
    const res = await fetch('/api/strategies', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    fb.textContent = data.message ?? (data.ok ? 'Salvo.' : 'Erro.');
    fb.className = data.ok ? 'params-feedback params-feedback--ok' : 'params-feedback params-feedback--err';
    if (data.ok) {
      document.getElementById('stratNotice').style.display = 'block';
      if (data.evaluations) {
        _renderPerformanceEvaluation(data.evaluations);
      }
    }
  } catch {
    fb.textContent = 'Falha de conexão.';
    fb.className = 'params-feedback params-feedback--err';
  }
}

function _renderPerformanceEvaluation(evaluations) {
  const panel = document.getElementById('stratEvalPanel');
  const body = document.getElementById('stratEvalBody');
  if (!panel || !body) return;
  if (!evaluations || evaluations.length === 0) {
    panel.style.display = 'none';
    return;
  }

  let html = '';
  for (const ev of evaluations) {
    if (ev.type === 'info') {
      html += `
        <div class="eval-card eval-card--info">
          <div class="eval-card-header">
            <span class="eval-icon">${ev.icon}</span>
            <span class="eval-title">${ev.title}</span>
            <span class="eval-badge eval-badge--${ev.rating}">${ev.rating}</span>
          </div>
          <div class="eval-text">${_nl2br(ev.text)}</div>
        </div>`;
      continue;
    }

    const ratingMap = { excelente: 'good', bom: 'ok', 'atenção': 'warn', arriscado: 'bad' };
    const ratingClass = ratingMap[ev.rating] || 'ok';
    const riskColors = { conservador: 'low', moderado: 'mid', agressivo: 'high' };
    const riskClass = riskColors[ev.risk_level] || 'mid';

    let histHtml = '';
    if (ev.history) {
      const h = ev.history;
      const pnlClass = h.total_pnl >= 0 ? 'eval-pnl--pos' : 'eval-pnl--neg';
      histHtml = `
        <div class="eval-hist-bar">
          <div class="eval-hist-item">
            <span class="eval-hist-label">Trades</span>
            <span class="eval-hist-val">${h.total_trades}</span>
          </div>
          <div class="eval-hist-item">
            <span class="eval-hist-label">Win Rate</span>
            <span class="eval-hist-val">${h.win_rate}%</span>
          </div>
          <div class="eval-hist-item">
            <span class="eval-hist-label">PnL Total</span>
            <span class="eval-hist-val ${pnlClass}">$${h.total_pnl > 0 ? '+' : ''}${h.total_pnl.toFixed(2)}</span>
          </div>
          <div class="eval-hist-item">
            <span class="eval-hist-label">Melhor</span>
            <span class="eval-hist-val eval-pnl--pos">$${h.best_trade > 0 ? '+' : ''}${h.best_trade.toFixed(2)}</span>
          </div>
          <div class="eval-hist-item">
            <span class="eval-hist-label">Pior</span>
            <span class="eval-hist-val eval-pnl--neg">$${h.worst_trade.toFixed(2)}</span>
          </div>
        </div>`;
    }

    html += `
      <div class="eval-card eval-card--${ratingClass}">
        <div class="eval-card-header">
          <span class="eval-icon">${ev.icon}</span>
          <span class="eval-title">${ev.title}</span>
          <span class="eval-badge eval-badge--${ev.rating}">${ev.rating}</span>
          <span class="eval-badge eval-badge--risk" style="color:var(--eval-risk-${riskClass})">${ev.risk_level}</span>
          ${!ev.asset_compatible ? '<span class="eval-badge eval-badge--arriscado">⚠ incompatível</span>' : ''}
        </div>
        ${histHtml}
        <div class="eval-text">${_nl2br(ev.text)}</div>
      </div>`;
  }

  body.innerHTML = html;
  panel.style.display = 'block';
  panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function _nl2br(text) {
  return (text || '').replace(/\n/g, '<br>').replace(/  •/g, '&nbsp;&nbsp;•');
}

async function resetStrategies() {
  if (!confirm('Restaurar seleção automática de estratégias?')) return;
  const fb = document.getElementById('stratFeedback');
  try {
    const res = await fetch('/api/strategies/reset', { method: 'POST' });
    const data = await res.json();
    fb.textContent = data.message ?? 'Resetado.';
    fb.className = 'params-feedback params-feedback--ok';
    await fetchStrategies();
  } catch {
    fb.textContent = 'Falha de conexão.';
  }
}

// ── XP do Robô ───────────────────────────────────────────────────────────────────
const _XP_LEVELS = [
  { name: 'Iniciante',    min: 0,     max: 500,   color: '#6b7280' },
  { name: 'Aprendiz',     min: 500,   max: 1500,  color: '#3b82f6' },
  { name: 'Operador',     min: 1500,  max: 4000,  color: '#8b5cf6' },
  { name: 'Especialista', min: 4000,  max: 10000, color: '#f59e0b' },
  { name: 'Mestre',       min: 10000, max: Infinity, color: '#00f2ff' },
];

function _calcXp(snap) {
  if (!snap) return 0;
  const op  = snap.operational || {};
  const ses = snap.session || {};
  let xp = 0;
  xp += (op.cycle_counter  || 0) * 0.5;   // 0.5 XP por ciclo
  xp += (ses.total_trades  || 0) * 10;     // 10 XP por trade fechado
  xp += Math.max(0, (ses.win_rate_pct || 0) - 50) * 5; // bonus pelo win rate
  return Math.round(xp);
}

function renderXpBar(snap) {
  const xp = _calcXp(snap);
  const level = _XP_LEVELS.find(l => xp >= l.min && xp < l.max) || _XP_LEVELS[0];
  const next  = _XP_LEVELS.find(l => l.min > xp);
  const pct   = next ? ((xp - level.min) / (level.max - level.min)) * 100 : 100;

  const nameEl = document.getElementById('xpLevelName');
  const ptsEl  = document.getElementById('xpPoints');
  const fillEl = document.getElementById('xpBarFill');
  const nextEl = document.getElementById('xpNext');

  if (nameEl) nameEl.textContent = level.name;
  if (ptsEl)  ptsEl.textContent  = xp + ' XP';
  if (fillEl) { fillEl.style.width = pct.toFixed(1) + '%'; fillEl.style.background = level.color; }
  if (nextEl) nextEl.textContent = next ? `próximo nível: ${next.min - xp} XP` : '🌟 Nível máximo!';
}

// ── Relatório Inteligente ─────────────────────────────────────────────────────
let _reportPeriod = 'today';

function selectReportPeriod(period, btn) {
  _reportPeriod = period;
  document.querySelectorAll('.report-period-btn').forEach(b => b.classList.remove('report-period-btn--active'));
  if (btn) btn.classList.add('report-period-btn--active');
  fetchReport();
}

async function fetchReport() {
  const loading = document.getElementById('reportLoading');
  const content = document.getElementById('reportContent');
  loading.style.display = 'flex';
  content.style.display = 'none';
  try {
    const res = await fetch(`/api/report?period=${_reportPeriod}`);
    const data = await res.json();
    renderReport(data);
    content.style.display = 'block';
  } catch (err) {
    content.innerHTML = '<p style="color:#ef4444;text-align:center">Erro ao gerar relatório.</p>';
    content.style.display = 'block';
  } finally {
    loading.style.display = 'none';
  }
}

function renderReport(data) {
  renderReportKpis(data.performance || {});
  renderReportComparison(data.comparison || []);
  renderReportSymbols(data.by_symbol || []);
  renderReportHeatmap(data.heatmap || {});
  renderReportLearning(data.learning || []);
  renderReportRecommendations(data.recommendations || []);
  fetchReportHistory();
}

function _fmtMoney(val) {
  const n = Number(val) || 0;
  return (n >= 0 ? '+' : '') + '$' + n.toFixed(2);
}

function _pnlColor(val) {
  const n = Number(val) || 0;
  return n > 0 ? '#22c55e' : n < 0 ? '#ef4444' : '#94a3b8';
}

function renderReportKpis(perf) {
  const el = document.getElementById('reportKpis');
  if (!perf || !perf.total_trades) {
    el.innerHTML = '<p style="color:#94a3b8;text-align:center;grid-column:1/-1">Sem trades no período.</p>';
    return;
  }
  const kpis = [
    { label: 'PnL Total',        value: _fmtMoney(perf.pnl),              color: _pnlColor(perf.pnl) },
    { label: 'Trades',           value: perf.total_trades,                 color: '#00f2ff' },
    { label: 'Win Rate',         value: perf.win_rate + '%',               color: perf.win_rate >= 50 ? '#22c55e' : '#ef4444' },
    { label: 'Profit Factor',    value: perf.profit_factor + 'x',          color: perf.profit_factor >= 1 ? '#22c55e' : '#ef4444' },
    { label: 'R:R Médio',        value: perf.avg_rr + 'x',                color: perf.avg_rr >= 1 ? '#22c55e' : '#f59e0b' },
    { label: 'Melhor Trade',     value: _fmtMoney(perf.best_trade),        color: '#22c55e' },
    { label: 'Pior Trade',       value: _fmtMoney(perf.worst_trade),       color: '#ef4444' },
    { label: 'Duração Média',    value: perf.avg_duration + ' min',        color: '#94a3b8' },
    { label: '🔥 Win Streak',    value: perf.max_win_streak,               color: '#22c55e' },
    { label: '❄️ Loss Streak',   value: perf.max_loss_streak,              color: perf.max_loss_streak >= 4 ? '#ef4444' : '#94a3b8' },
  ];
  el.innerHTML = kpis.map(k => `
    <div class="report-kpi-card">
      <div class="report-kpi-value" style="color:${k.color}">${k.value}</div>
      <div class="report-kpi-label">${k.label}</div>
    </div>
  `).join('');
}

function renderReportComparison(comparisons) {
  const panel = document.getElementById('reportComparisonPanel');
  const el = document.getElementById('reportComparison');
  if (!comparisons.length || comparisons[0]?.metric === 'first_period') {
    el.innerHTML = '<p style="color:#94a3b8">Sem dados do período anterior para comparação.</p>';
    return;
  }
  panel.style.display = '';
  el.innerHTML = comparisons.map(c => {
    const icon = c.direction === 'improved' ? '📈' : c.direction === 'worsened' ? '📉' : '➡️';
    const color = c.direction === 'improved' ? '#22c55e' : c.direction === 'worsened' ? '#ef4444' : '#94a3b8';
    const diffStr = c.diff > 0 ? `+${c.diff}` : String(c.diff);
    return `
      <div class="report-comparison-item" style="border-left:3px solid ${color}">
        <div class="report-comp-label">${icon} ${c.label}</div>
        <div class="report-comp-values">
          <span style="color:#fff">${c.current}${c.suffix}</span>
          <span style="color:#64748b;font-size:.85em">vs ${c.previous}${c.suffix}</span>
          <span style="color:${color};font-weight:600">${diffStr}${c.suffix}</span>
        </div>
      </div>`;
  }).join('');
}

function renderReportSymbols(symbols) {
  const el = document.getElementById('reportSymbols');
  if (!symbols.length) { el.innerHTML = '<p style="color:#94a3b8">Sem dados.</p>'; return; }
  let html = `<table class="report-table">
    <thead><tr><th>#</th><th>Ativo</th><th>Trades</th><th>PnL</th><th>Win Rate</th><th>Melhor</th><th>Pior</th></tr></thead><tbody>`;
  symbols.forEach((s, i) => {
    const medal = i === 0 ? '🥇' : i === 1 ? '🥈' : i === 2 ? '🥉' : (i + 1);
    html += `<tr>
      <td>${medal}</td>
      <td style="font-weight:600">${s.symbol}</td>
      <td>${s.trades}</td>
      <td style="color:${_pnlColor(s.pnl)};font-weight:600">${_fmtMoney(s.pnl)}</td>
      <td>${s.win_rate}%</td>
      <td style="color:#22c55e">${_fmtMoney(s.best)}</td>
      <td style="color:#ef4444">${_fmtMoney(s.worst)}</td>
    </tr>`;
  });
  html += '</tbody></table>';
  el.innerHTML = html;
}

function renderReportHeatmap(heatmap) {
  const el = document.getElementById('reportHeatmap');
  const hours = Object.keys(heatmap).map(Number).sort((a, b) => a - b);
  if (!hours.length) { el.innerHTML = '<p style="color:#94a3b8">Sem dados por horário.</p>'; return; }

  const pnls = hours.map(h => heatmap[String(h)]?.pnl || 0);
  const maxAbs = Math.max(...pnls.map(Math.abs), 1);

  let html = '<div class="report-heatmap-grid">';
  for (let h = 0; h < 24; h++) {
    const data = heatmap[String(h)];
    if (!data) {
      html += `<div class="report-heatmap-cell report-heatmap-cell--empty" title="${h}h UTC: sem trades">
        <div class="report-heatmap-hour">${h}h</div>
        <div class="report-heatmap-val">—</div>
      </div>`;
      continue;
    }
    const intensity = Math.min(Math.abs(data.pnl) / maxAbs, 1);
    const bg = data.pnl >= 0
      ? `rgba(34,197,94,${0.15 + intensity * 0.55})`
      : `rgba(239,68,68,${0.15 + intensity * 0.55})`;
    html += `<div class="report-heatmap-cell" style="background:${bg}" title="${h}h UTC: ${data.trades} trades, PnL ${_fmtMoney(data.pnl)}, WR ${data.win_rate}%">
      <div class="report-heatmap-hour">${h}h</div>
      <div class="report-heatmap-val" style="color:${_pnlColor(data.pnl)}">${_fmtMoney(data.pnl)}</div>
      <div class="report-heatmap-trades">${data.trades}t</div>
    </div>`;
  }
  html += '</div>';
  el.innerHTML = html;
}

function renderReportLearning(insights) {
  const el = document.getElementById('reportLearning');
  if (!insights.length) { el.innerHTML = '<p style="color:#94a3b8">Sem insights disponíveis.</p>'; return; }
  el.innerHTML = insights.map(ins => `
    <div class="report-insight-card">
      <div class="report-insight-icon">${ins.icon}</div>
      <div class="report-insight-body">
        <div class="report-insight-title">${ins.title}</div>
        <div class="report-insight-text">${ins.text}</div>
      </div>
    </div>
  `).join('');
}

function renderReportRecommendations(recs) {
  const el = document.getElementById('reportRecommendations');
  if (!recs.length) { el.innerHTML = '<p style="color:#94a3b8">Sem recomendações.</p>'; return; }
  const priorityColors = { alta: '#ef4444', média: '#f59e0b', info: '#22c55e' };
  el.innerHTML = recs.map(r => {
    const bcolor = priorityColors[r.priority] || '#64748b';
    return `
    <div class="report-rec-card" style="border-left:3px solid ${bcolor}">
      <div class="report-rec-header">
        <span class="report-rec-icon">${r.icon}</span>
        <span class="report-rec-title">${r.title}</span>
        <span class="report-rec-badge" style="background:${bcolor}20;color:${bcolor}">${r.priority}</span>
      </div>
      <div class="report-rec-text">${r.text}</div>
    </div>`;
  }).join('');
}

// ── Histórico de Relatórios ──────────────────────────────────────────────────
async function fetchReportHistory() {
  const el = document.getElementById('reportHistory');
  el.innerHTML = '<p style="color:#94a3b8">Carregando…</p>';
  try {
    const res = await fetch('/api/reports/history');
    const items = await res.json();
    renderReportHistory(items);
  } catch { el.innerHTML = '<p style="color:#ef4444">Erro ao carregar histórico.</p>'; }
}

function renderReportHistory(items) {
  const el = document.getElementById('reportHistory');
  if (!items.length) { el.innerHTML = '<p style="color:#94a3b8">Nenhum relatório salvo ainda.</p>'; return; }
  const periodLabels = { today: 'Hoje (24h)', week: '7 dias', month: '30 dias', total: 'Total' };
  let html = `<table class="report-table">
    <thead><tr><th>Data</th><th>Período</th><th>Trades</th><th>PnL</th><th>Win Rate</th><th></th></tr></thead><tbody>`;
  items.forEach(it => {
    const dt = it.generated_at ? new Date(it.generated_at).toLocaleString('pt-BR', { day:'2-digit', month:'2-digit', year:'numeric', hour:'2-digit', minute:'2-digit' }) : '—';
    html += `<tr>
      <td>${dt}</td>
      <td>${periodLabels[it.period] || it.period}</td>
      <td>${it.total_trades}</td>
      <td style="color:${_pnlColor(it.pnl)};font-weight:600">${_fmtMoney(it.pnl)}</td>
      <td>${it.win_rate}%</td>
      <td class="report-history-actions">
        <button class="btn btn-sm" onclick="viewSavedReport('${it.filename}')">Ver</button>
        <button class="btn btn-sm" onclick="downloadReport('${it.filename}')">Baixar</button>
        <button class="btn btn-sm btn-danger" onclick="deleteReport('${it.filename}')">🗑️</button>
      </td>
    </tr>`;
  });
  html += '</tbody></table>';
  el.innerHTML = html;
}

async function viewSavedReport(filename) {
  const loading = document.getElementById('reportLoading');
  const content = document.getElementById('reportContent');
  loading.style.display = 'flex';
  content.style.display = 'none';
  try {
    const res = await fetch(`/api/reports/download/${encodeURIComponent(filename)}`);
    const data = await res.json();
    renderReport(data);
    content.style.display = 'block';
    content.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch { content.innerHTML = '<p style="color:#ef4444">Erro ao carregar relatório.</p>'; content.style.display = 'block'; }
  finally { loading.style.display = 'none'; }
}

function downloadReport(filename) {
  const a = document.createElement('a');
  a.href = `/api/reports/download/${encodeURIComponent(filename)}`;
  a.download = filename;
  a.click();
}

async function deleteReport(filename) {
  if (!confirm('Tem certeza que deseja excluir este relatório? Esta ação não pode ser desfeita.')) return;
  try {
    const res = await fetch(`/api/reports/${encodeURIComponent(filename)}`, { method: 'DELETE' });
    const data = await res.json();
    if (data.ok) fetchReportHistory();
  } catch {}
}
