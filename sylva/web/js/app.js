// Sylva 记忆控制台 — 原生 ES Module，无框架、无 CDN。
// 鉴权：HttpOnly cookie（同源 fetch 自动携带）；token 不进 localStorage / URL。
// XSS：所有动态文本一律经 textContent 写入，禁止 innerHTML 拼接数据。

const $ = (sel, root = document) => root.querySelector(sel);

/** 创建元素；text 一律 textContent。attrs 支持 class、aria 属性、普通属性与 on 事件。 */
function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k === 'text') node.textContent = String(v);
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
    else if (k === 'checked' || k === 'disabled' || k === 'selected') node[k] = Boolean(v);
    else node.setAttribute(k, String(v));
  }
  for (const c of [].concat(children)) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
  return node;
}
const svgEl = (tag, attrs = {}) => {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
};

/* ---------------- API ---------------- */
class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}
let onUnauthorized = () => {};
async function api(path, { method = 'GET', body } = {}) {
  let res;
  try {
    res = await fetch(path, {
      method,
      credentials: 'same-origin',
      headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, '网络错误：无法连接 Sylva 服务');
  }
  if (res.status === 401) { onUnauthorized(); throw new ApiError(401, '未登录或会话已过期'); }
  const text = await res.text();
  let data = null;
  if (text) { try { data = JSON.parse(text); } catch { data = text; } }
  if (!res.ok) {
    const detail = (data && (data.detail || data.message || data.error)) || `请求失败（HTTP ${res.status}）`;
    throw new ApiError(res.status, typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data;
}
const qs = (params) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== '' && v !== null && v !== undefined) p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : '';
};
/** 归一化列表响应：{items,total} / {mental_models} / 裸数组。 */
function asList(data) {
  if (Array.isArray(data)) return { items: data, total: data.length };
  if (data && typeof data === 'object') {
    const items = data.items || data.mental_models || data.results || data.data || [];
    return { items: Array.isArray(items) ? items : [], total: data.total ?? (Array.isArray(items) ? items.length : 0) };
  }
  return { items: [], total: 0 };
}

/* ---------------- 通用格式化 ---------------- */
const RING_LABELS = { fact: '事实', rule: '规则', decision: '决策', interaction: '互动' };
const STATUS_LABELS = { active: '活跃', archived: '已归档', trashed: '回收站', trash: '回收站', deleted: '已删除', pending: '待审核', accepted: '已接受', rejected: '已拒绝' };
const FIELD_LABELS = {
  id: 'ID', ring_type: '类型', content: '内容', importance: '重要度', created_at: '创建于',
  updated_at: '更新于', status: '状态', source_type: '来源', source: '来源',
  recall_count: '召回次数', last_recalled_at: '最近召回', consolidated: '已巩固',
  key: '键', module: '模块', topic: '主题', principle: '原则', rationale: '理由',
  is_active: '启用中', kind: '类别', payload: '内容', entity: '实体', degree: '度数',
  subject: '主体', predicate: '关系', object: '客体', char_count: '字符数',
  truncated: '已截断', ok: '成功', path: '路径', detail: '详情', name: '名称',
  count: '数量', total: '总数', health: '健康', jobs: '任务', audit: '审计',
  settings: '设置', counts: '计数', memories: '记忆', core: '核心', mental: '心智规则',
  review_pending: '待审核', pending_review: '待审核', relations: '关系', entities: '实体',
  archived: '已归档', trashed: '回收站', active: '活跃', db: '数据库', version: '版本',
  model: '模型', provider: '提供方', last_run: '最近运行', next_run: '下次运行',
  action: '动作', actor: '操作者', ts: '时间', time: '时间', error: '错误',
};
const label = (k) => FIELD_LABELS[k] || k;
function fmtDate(v) {
  if (v === null || v === undefined || v === '') return '—';
  const d = new Date(typeof v === 'number' && v < 1e12 ? v * 1000 : v);
  if (Number.isNaN(d.getTime())) return String(v);
  return d.toLocaleString('zh-CN', { hour12: false });
}
function fmtValue(v) {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v === 'boolean') return v ? '是' : '否';
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : v.toFixed(3).replace(/0+$/, '').replace(/\.$/, '');
  if (typeof v === 'string') {
    if (/^\d{4}-\d{2}-\d{2}[T ]/.test(v)) return fmtDate(v);
    return STATUS_LABELS[v] && v.length < 12 ? `${STATUS_LABELS[v]}（${v}）` : v;
  }
  return JSON.stringify(v);
}
const badge = (text, cls = '') => el('span', { class: `badge ${cls}`.trim(), text });
const ringBadge = (t) => badge(RING_LABELS[t] || t || '未知', `badge-${t || ''}`);
const statusBadge = (s) => (s ? badge(STATUS_LABELS[s] || s, `badge-${s}`) : null);
function importanceEl(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return null;
  const pct = Math.max(0, Math.min(100, n <= 1 ? n * 100 : n * 10));
  const fill = el('span', { class: 'imp-fill' });
  fill.style.width = `${pct}%`;
  return el('span', { class: 'imp', title: `重要度 ${fmtValue(n)}` }, [
    el('span', { class: 'imp-bar' }, [fill]),
    el('span', { text: fmtValue(n) }),
  ]);
}

/* ---------------- Toast / 模态 / 抽屉 / 确认 ---------------- */
function toast(msg, isError = false) {
  const t = el('div', { class: `toast${isError ? ' toast-error' : ''}`, text: msg });
  $('#toasts').append(t);
  setTimeout(() => t.remove(), isError ? 5200 : 3200);
}
const errToast = (e) => { if (e && e.status !== 401) toast(e.message || String(e), true); };

let lastFocus = null;
function openModal(title, bodyNodes) {
  lastFocus = document.activeElement;
  $('#modal-title').textContent = title;
  $('#modal-body').replaceChildren(...[].concat(bodyNodes));
  $('#modal-scrim').hidden = false;
  const focusable = $('#modal-body').querySelector('textarea, input, select, button:not([disabled])')
    || $('#modal-close');
  focusable.focus();
  if (focusable.select) focusable.select();
}
function closeModal() {
  $('#modal-scrim').hidden = true;
  $('#modal-body').replaceChildren();
  if (lastFocus && lastFocus.focus) lastFocus.focus();
}
const modalOpen = () => !$('#modal-scrim').hidden;

function openDrawer(title, bodyNodes) {
  lastFocus = document.activeElement;
  $('#drawer-title').textContent = title;
  $('#drawer-body').replaceChildren(...[].concat(bodyNodes));
  $('#drawer-scrim').hidden = false;
  $('#drawer').hidden = false;
  $('#drawer-close').focus();
}
function closeDrawer() {
  $('#drawer-scrim').hidden = true;
  $('#drawer').hidden = true;
  $('#drawer-body').replaceChildren();
  if (lastFocus && lastFocus.focus) lastFocus.focus();
}
const drawerOpen = () => !$('#drawer').hidden;

/** 确认框：返回 Promise<boolean>。danger 时主按钮为红色。 */
function confirmDialog(title, text, { confirmText = '确认', danger = false } = {}) {
  return new Promise((resolve) => {
    const done = (v) => { closeModal(); resolve(v); };
    openModal(title, [
      el('p', { class: 'confirm-text', text }),
      el('div', { class: 'modal-foot' }, [
        el('button', { class: 'btn', type: 'button', text: '取消', onclick: () => done(false) }),
        el('button', {
          class: `btn ${danger ? 'btn-danger' : 'btn-primary'}`, type: 'button', text: confirmText,
          onclick: () => done(true),
        }),
      ]),
    ]);
    // 点遮罩/Esc 关闭视为取消
    const scrim = $('#modal-scrim');
    const watcher = setInterval(() => {
      if (scrim.hidden) { clearInterval(watcher); resolve(false); }
    }, 120);
  });
}

/** 表单字段构建器：返回 {node, input}。 */
function field(labelText, input) {
  return { node: el('label', { class: 'field' }, [el('span', { text: labelText }), input]), input };
}
function textInput(value = '', attrs = {}) {
  const i = el('input', { type: 'text', ...attrs }); i.value = value ?? ''; return i;
}
function textArea(value = '', attrs = {}) {
  const t = el('textarea', attrs); t.value = value ?? ''; return t;
}
function selectInput(options, value) {
  const s = el('select');
  for (const [v, text] of options) s.append(el('option', { value: v, text, selected: v === value }));
  s.value = value ?? options[0]?.[0] ?? '';
  return s;
}
function formFoot(submitText, onSubmit) {
  const btn = el('button', { class: 'btn btn-primary', type: 'button', text: submitText });
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    try { await onSubmit(); } catch (e) { errToast(e); } finally { btn.disabled = false; }
  });
  return el('div', { class: 'modal-foot' }, [
    el('button', { class: 'btn', type: 'button', text: '取消', onclick: closeModal }),
    btn,
  ]);
}

/* ---------------- 通用数据渲染（形状未知时防御式呈现，绝不编造） ---------------- */
function kvTable(obj, { skip = [] } = {}) {
  const dl = el('dl', { class: 'kv' });
  for (const [k, v] of Object.entries(obj || {})) {
    if (skip.includes(k) || v === null || v === undefined) continue;
    if (typeof v === 'object') continue; // 嵌套结构由调用方单独渲染
    dl.append(el('dt', { text: label(k) }), el('dd', { text: fmtValue(v) }));
  }
  return dl.children.length ? dl : el('p', { class: 'muted small', text: '（无标量字段）' });
}
function dataTable(rows, { maxCols = 6 } = {}) {
  if (!rows.length) return el('p', { class: 'muted small', text: '暂无记录' });
  const keys = [];
  for (const r of rows) {
    if (r && typeof r === 'object') for (const k of Object.keys(r)) {
      if (!keys.includes(k) && keys.length < maxCols) keys.push(k);
    }
  }
  if (!keys.length) {
    return el('ul', {}, rows.map((r) => el('li', { text: fmtValue(r) })));
  }
  const thead = el('thead', {}, [el('tr', {}, keys.map((k) => el('th', { text: label(k) })))]);
  const tbody = el('tbody', {}, rows.map((r) => el('tr', {},
    keys.map((k) => el('td', { text: fmtValue(r ? r[k] : null) })))));
  return el('div', { class: 'table-wrap' }, [el('table', { class: 'data' }, [thead, tbody])]);
}
function statCards(obj, prefix = '') {
  const cards = [];
  for (const [k, v] of Object.entries(obj || {})) {
    if (typeof v === 'number' || typeof v === 'boolean') {
      cards.push(el('div', { class: 'stat' }, [
        el('div', { class: 'stat-label', text: prefix + label(k) }),
        el('div', { class: 'stat-value', text: fmtValue(v) }),
      ]));
    } else if (v && typeof v === 'object' && !Array.isArray(v)) {
      cards.push(...statCards(v, `${label(k)} · `));
    }
  }
  return cards;
}
const loadingBox = (text = '加载中…') => el('div', { class: 'loading' }, [
  el('div', { class: 'spinner', 'aria-hidden': 'true' }), el('div', { text }),
]);
const emptyBox = (title, sub = '') => el('div', { class: 'empty' }, [
  el('div', { class: 'empty-title', text: title }),
  sub ? el('div', { class: 'small', text: sub }) : null,
]);
function errorBox(e, retry) {
  return el('div', { class: 'error-box' }, [
    el('div', { class: 'empty-title', text: '加载失败' }),
    el('p', { class: 'small', text: e.message || String(e) }),
    retry ? el('button', { class: 'btn btn-sm', type: 'button', text: '重试', onclick: retry }) : null,
  ]);
}
function pager(total, limit, offset, onPage) {
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.max(1, Math.ceil(total / limit));
  if (pages <= 1) return el('div', { class: 'pager' }, [el('span', { text: `共 ${total} 条` })]);
  return el('div', { class: 'pager' }, [
    el('button', {
      class: 'btn btn-sm', type: 'button', text: '← 上一页', disabled: page <= 1,
      onclick: () => onPage(Math.max(0, offset - limit)),
    }),
    el('span', { text: `第 ${page} / ${pages} 页 · 共 ${total} 条` }),
    el('button', {
      class: 'btn btn-sm', type: 'button', text: '下一页 →', disabled: page >= pages,
      onclick: () => onPage(offset + limit),
    }),
  ]);
}
async function copyText(text, okMsg = '已复制到剪贴板') {
  try { await navigator.clipboard.writeText(text); toast(okMsg); }
  catch { toast('复制失败：浏览器未授予剪贴板权限', true); }
}

/* ---------------- 导航与路由 ---------------- */
const ICONS = {
  overview: 'M4 4h7v7H4zM13 4h7v4h-7zM13 10h7v10h-7zM4 13h7v7H4z',
  memories: 'M12 3a9 9 0 1 0 9 9M12 7a5 5 0 1 0 5 5M12 11a1.6 1.6 0 1 0 .01 0',
  core: 'M12 3l2.2 5.3L20 9l-4.2 3.9L17 18.5 12 15.6 7 18.5l1.2-5.6L4 9l5.8-.7z',
  review: 'M5 4h14v16H5zM9 12l2.2 2.2L15.5 10',
  recall: 'M5 5a7 7 0 1 0 7 7M5 5v5h5M12 9v3l2.2 1.6',
  graph: 'M6 6h.01M18 8h.01M9 18h.01M17 17h.01M6 6l12 2M6 6l3 12M18 8l-1 9M9 18l8-1M6 6l11 11',
  system: 'M12 8.5A3.5 3.5 0 1 0 12 15.5 3.5 3.5 0 0 0 12 8.5ZM12 2.8v3M12 18.2v3M2.8 12h3M18.2 12h3M5.5 5.5l2.1 2.1M16.4 16.4l2.1 2.1M18.5 5.5l-2.1 2.1M7.6 16.4l-2.1 2.1',
};
function navIcon(path) {
  const svg = svgEl('svg', { viewBox: '0 0 24 24', width: 20, height: 20, 'aria-hidden': 'true' });
  svg.append(svgEl('path', {
    d: path, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.7,
    'stroke-linecap': 'round', 'stroke-linejoin': 'round',
  }));
  return svg;
}
const VIEWS = [
  { id: 'overview', title: '总览', sub: '记忆引擎的整体状态', render: renderOverview },
  { id: 'memories', title: '记忆库', sub: '年轮记忆的检索、编辑与生命周期', render: renderMemories },
  { id: 'core', title: '核心与规则', sub: '长青树心与心智规则', render: renderCore },
  { id: 'review', title: '待审核', sub: '自动沉淀先经人工确认', render: renderReview },
  { id: 'recall', title: '召回实验室', sub: '预览注入上下文的构成', render: renderRecall },
  { id: 'graph', title: '图谱', sub: '实体关系 · 1–2 跳邻居', render: renderGraph },
  { id: 'system', title: '系统', sub: '健康、任务、审计与维护', render: renderSystem },
];
let currentView = 'overview';
let renderSeq = 0; // 防止慢请求覆盖已切换的页面
const viewEl = () => $('#view');

function buildNav() {
  const nav = $('#main-nav');
  nav.replaceChildren(...VIEWS.map((v, i) => {
    const btn = el('button', {
      class: 'nav-item', type: 'button', 'data-view': v.id,
      'aria-current': v.id === currentView ? 'page' : null,
      title: `${v.title}（快捷键 ${i + 1}）`,
      onclick: () => navigate(v.id),
    }, [navIcon(ICONS[v.id]), el('span', { text: v.title })]);
    if (v.id === 'review') btn.append(el('span', { class: 'nav-badge', id: 'review-badge', hidden: true }));
    return btn;
  }));
}
function navigate(id) {
  currentView = id;
  const view = VIEWS.find((v) => v.id === id) || VIEWS[0];
  $('#page-title').textContent = view.title;
  $('#page-subtitle').textContent = view.sub;
  for (const btn of document.querySelectorAll('.nav-item')) {
    if (btn.dataset.view === id) btn.setAttribute('aria-current', 'page');
    else btn.removeAttribute('aria-current');
  }
  if (location.hash !== `#${id}`) history.replaceState(null, '', `#${id}`);
  closeDrawer(); closeModal();
  const seq = ++renderSeq;
  viewEl().replaceChildren(loadingBox());
  Promise.resolve(view.render(viewEl(), seq)).catch((e) => {
    if (seq === renderSeq && e.status !== 401) viewEl().replaceChildren(errorBox(e, () => navigate(id)));
  });
}
const isCurrent = (seq) => seq === renderSeq;
async function refreshReviewBadge() {
  try {
    const { items, total } = asList(await api('/api/v2/review?status=pending'));
    const n = total ?? items.length;
    const b = $('#review-badge');
    if (b) { b.textContent = String(n); b.hidden = !n; }
  } catch { /* 角标失败不打扰主流程 */ }
}

/* ---------------- 鉴权 ---------------- */
function showLogin(message = '') {
  $('#app').hidden = true;
  $('#login-gate').hidden = false;
  const err = $('#login-error');
  err.textContent = message;
  err.hidden = !message;
  $('#login-token').value = '';
  $('#login-token').focus();
}
function showApp(me) {
  $('#login-gate').hidden = true;
  $('#app').hidden = false;
  const name = me && (me.username || me.name || me.user || me.role);
  const labelEl = $('#me-label');
  labelEl.textContent = name ? String(name) : '';
  labelEl.hidden = !name;
  buildNav();
  const fromHash = location.hash.replace('#', '');
  navigate(VIEWS.some((v) => v.id === fromHash) ? fromHash : 'overview');
  refreshReviewBadge();
}
onUnauthorized = () => { if (!$('#app').hidden) showLogin('会话已过期，请重新登录'); };

$('#login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const token = $('#login-token').value.trim();
  if (!token) return;
  const btn = $('#login-submit');
  btn.disabled = true;
  try {
    await api('/api/v2/auth/login', { method: 'POST', body: { token } });
    $('#login-token').value = '';
    let me = null;
    try { me = await api('/api/v2/auth/me'); } catch { /* 登录成功即可进入 */ }
    showApp(me);
    toast('已登录');
  } catch (err) {
    showLogin(err.status === 401 ? '令牌不正确，请重试' : err.message);
  } finally { btn.disabled = false; }
});
$('#logout-btn').addEventListener('click', async () => {
  try { await api('/api/v2/auth/logout', { method: 'POST' }); } catch { /* 仍回到登录页 */ }
  showLogin();
});
$('#theme-toggle').addEventListener('click', () => {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('sylva-theme', next); } catch { /* 仅主题，失败忽略 */ }
});
$('#drawer-close').addEventListener('click', closeDrawer);
$('#drawer-scrim').addEventListener('click', closeDrawer);
$('#modal-close').addEventListener('click', closeModal);
$('#modal-scrim').addEventListener('click', (e) => { if (e.target === e.currentTarget) closeModal(); });

/* ---------------- 总览 ---------------- */
async function renderOverview(root, seq) {
  const data = await api('/api/v2/overview');
  if (!isCurrent(seq)) return;
  const nodes = [];
  const cards = statCards(data);
  if (cards.length) nodes.push(el('div', { class: 'grid grid-stats' }, cards));

  // 嵌套对象（如 counts/health）与数组（如 recent）分区呈现
  const sections = [];
  for (const [k, v] of Object.entries(data || {})) {
    if (Array.isArray(v)) {
      sections.push(el('section', { class: 'card' }, [
        el('h3', { text: label(k) }),
        v.length && typeof v[0] === 'object'
          ? dataTable(v.slice(0, 8))
          : (v.length ? el('ul', {}, v.slice(0, 12).map((x) => el('li', { text: fmtValue(x) })))
                      : el('p', { class: 'muted small', text: '暂无' })),
      ]));
    } else if (v && typeof v === 'object') {
      const inner = statCards(v);
      sections.push(el('section', { class: 'card' }, [
        el('h3', { text: label(k) }),
        inner.length ? el('div', { class: 'grid grid-stats' }, inner) : kvTable(v),
      ]));
    }
  }
  if (sections.length) nodes.push(el('div', { class: 'grid grid-2', style: 'margin-top:16px' }, sections));

  const scalars = kvTable(data);
  if (scalars.tagName === 'DL') {
    nodes.push(el('section', { class: 'card', style: 'margin-top:16px' }, [
      el('h3', { text: '状态详情' }), scalars,
    ]));
  }
  if (!nodes.length) nodes.push(emptyBox('总览暂无数据', '后端未返回可展示的字段'));
  nodes.push(el('div', { class: 'toolbar', style: 'margin-top:20px' }, [
    el('button', { class: 'btn', type: 'button', text: '去记忆库', onclick: () => navigate('memories') }),
    el('button', { class: 'btn', type: 'button', text: '处理待审核', onclick: () => navigate('review') }),
    el('button', { class: 'btn', type: 'button', text: '召回实验室', onclick: () => navigate('recall') }),
    el('button', { class: 'btn', type: 'button', text: '刷新', onclick: () => navigate('overview') }),
  ]));
  root.replaceChildren(...nodes);
}

/* ---------------- 记忆库 ---------------- */
const memState = { query: '', type: '', status: '', sort: 'created_at_desc', limit: 20, offset: 0, selected: new Map() };
const SORT_OPTIONS = [
  ['created_at_desc', '最新创建'], ['created_at_asc', '最早创建'],
  ['importance_desc', '重要度高→低'], ['importance_asc', '重要度低→高'],
  ['updated_at_desc', '最近更新'], ['recall_count_desc', '召回最多'],
];
async function renderMemories(root, seq) {
  const search = el('input', {
    type: 'search', id: 'mem-search', placeholder: '搜索记忆内容…（/ 聚焦）',
    'aria-label': '搜索记忆', value: memState.query,
  });
  search.value = memState.query;
  let debounce = null;
  search.addEventListener('input', () => {
    clearTimeout(debounce);
    debounce = setTimeout(() => { memState.query = search.value.trim(); memState.offset = 0; load(); }, 320);
  });
  const typeSel = selectInput(
    [['', '全部类型'], ...Object.entries(RING_LABELS)], memState.type);
  typeSel.setAttribute('aria-label', '按类型筛选');
  typeSel.addEventListener('change', () => { memState.type = typeSel.value; memState.offset = 0; load(); });
  const statusSel = selectInput(
    [['', '全部状态'], ['active', '活跃'], ['archived', '已归档'], ['trashed', '回收站']], memState.status);
  statusSel.setAttribute('aria-label', '按状态筛选');
  statusSel.addEventListener('change', () => { memState.status = statusSel.value; memState.offset = 0; load(); });
  const sortSel = selectInput(SORT_OPTIONS, memState.sort);
  sortSel.setAttribute('aria-label', '排序方式');
  sortSel.addEventListener('change', () => { memState.sort = sortSel.value; memState.offset = 0; load(); });
  const limitSel = selectInput([['20', '每页 20'], ['50', '每页 50'], ['100', '每页 100']], String(memState.limit));
  limitSel.setAttribute('aria-label', '每页条数');
  limitSel.addEventListener('change', () => { memState.limit = Number(limitSel.value); memState.offset = 0; load(); });

  const listWrap = el('div');
  const barWrap = el('div');
  root.replaceChildren(
    el('div', { class: 'toolbar' }, [
      el('div', { class: 'search-wrap' }, [search]),
      typeSel, statusSel, sortSel, limitSel,
      el('button', { class: 'btn btn-primary', type: 'button', text: '＋ 新建记忆', onclick: () => memoryForm(null, load) }),
    ]),
    barWrap, listWrap,
  );

  function renderSelectBar() {
    const n = memState.selected.size;
    if (!n) { barWrap.replaceChildren(); return; }
    const batch = async (action, verb) => {
      if (!(await confirmDialog(`批量${verb}`, `确定将选中的 ${n} 条记忆${verb}吗？`, { danger: action === 'trash' }))) return;
      try {
        await api('/api/v2/memories/batch', { method: 'POST', body: { ids: [...memState.selected.keys()], action } });
        toast(`已${verb} ${n} 条记忆`);
        memState.selected.clear(); load();
      } catch (e) { errToast(e); }
    };
    barWrap.replaceChildren(el('div', { class: 'select-bar' }, [
      el('strong', { text: `已选 ${n} 条` }),
      el('button', {
        class: 'btn btn-sm', type: 'button', text: '合并为一条', disabled: n < 2,
        onclick: () => mergeDialog(load),
      }),
      el('button', { class: 'btn btn-sm', type: 'button', text: '批量归档', onclick: () => batch('archive', '归档') }),
      el('button', { class: 'btn btn-sm', type: 'button', text: '批量恢复', onclick: () => batch('restore', '恢复') }),
      el('button', { class: 'btn btn-sm btn-danger', type: 'button', text: '移入回收站', onclick: () => batch('trash', '移入回收站') }),
      el('button', {
        class: 'btn btn-sm btn-ghost', type: 'button', text: '清空选择',
        onclick: () => { memState.selected.clear(); load(); },
      }),
    ]));
  }

  async function act(mem, action, verb, danger = false) {
    if (!(await confirmDialog(verb, `确定将这条记忆${verb}吗？${action === 'trash' ? '删除将进入回收站，可恢复。' : ''}`, { danger }))) return;
    try {
      await api(`/api/v2/memories/${encodeURIComponent(mem.id)}/${action}`, { method: 'POST' });
      toast(`已${verb}`);
      memState.selected.delete(mem.id);
      load();
    } catch (e) { errToast(e); }
  }

  function memRow(mem) {
    const check = el('input', {
      type: 'checkbox', checked: memState.selected.has(mem.id),
      'aria-label': `选择记忆 ${mem.id}`,
    });
    check.addEventListener('change', () => {
      if (check.checked) memState.selected.set(mem.id, mem); else memState.selected.delete(mem.id);
      row.classList.toggle('selected', check.checked);
      renderSelectBar();
    });
    const isTrashed = mem.status === 'trashed' || mem.status === 'trash' || mem.status === 'deleted';
    const isArchived = mem.status === 'archived';
    const actions = [
      el('button', { class: 'btn btn-sm', type: 'button', text: '详情', onclick: () => memoryDetail(mem, load) }),
      el('button', { class: 'btn btn-sm', type: 'button', text: '编辑', onclick: () => memoryForm(mem, load) }),
    ];
    if (isTrashed || isArchived) {
      actions.push(el('button', { class: 'btn btn-sm', type: 'button', text: '恢复', onclick: () => act(mem, 'restore', '恢复') }));
    }
    if (!isArchived && !isTrashed) {
      actions.push(el('button', { class: 'btn btn-sm', type: 'button', text: '归档', onclick: () => act(mem, 'archive', '归档') }));
    }
    if (!isTrashed) {
      actions.push(el('button', { class: 'btn btn-sm btn-danger', type: 'button', text: '回收站', onclick: () => act(mem, 'trash', '移入回收站', true) }));
    }
    const row = el('article', { class: `mem-row${memState.selected.has(mem.id) ? ' selected' : ''}` }, [
      check,
      el('div', { class: 'mem-main' }, [
        el('p', {
          class: 'mem-content', text: mem.content ?? '', tabindex: '0', role: 'button',
          title: '查看详情',
          onclick: () => memoryDetail(mem, load),
          onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); memoryDetail(mem, load); } },
        }),
        el('div', { class: 'mem-meta' }, [
          ringBadge(mem.ring_type), statusBadge(mem.status),
          importanceEl(mem.importance),
          el('span', { text: `#${mem.id}` }),
          mem.created_at ? el('span', { text: fmtDate(mem.created_at) }) : null,
          mem.source_type ? el('span', { text: `来源 ${mem.source_type}` }) : null,
          mem.recall_count != null ? el('span', { text: `召回 ${mem.recall_count} 次` }) : null,
          mem.consolidated ? badge('已巩固', 'badge-ok') : null,
        ]),
      ]),
      el('div', { class: 'mem-actions' }, actions),
    ]);
    return row;
  }

  async function load() {
    renderSelectBar();
    listWrap.replaceChildren(loadingBox('加载记忆…'));
    try {
      const data = await api(`/api/v2/memories${qs({
        query: memState.query, type: memState.type, status: memState.status,
        limit: memState.limit, offset: memState.offset, sort: memState.sort,
      })}`);
      if (!isCurrent(seq) || currentView !== 'memories') return;
      const { items, total } = asList(data);
      if (!items.length) {
        listWrap.replaceChildren(emptyBox(
          memState.query || memState.type || memState.status ? '没有匹配的记忆' : '记忆库还是空的',
          '可调整筛选条件，或新建一条记忆'));
        return;
      }
      listWrap.replaceChildren(
        el('div', { class: 'mem-list' }, items.map(memRow)),
        pager(total, memState.limit, memState.offset, (off) => { memState.offset = off; load(); }),
      );
    } catch (e) {
      if (e.status !== 401) listWrap.replaceChildren(errorBox(e, load));
    }
  }
  await load();
}

function memoryForm(mem, onDone) {
  const isNew = !mem;
  const content = field('内容', textArea(mem?.content ?? '', { rows: 7, placeholder: '写下要记住的事…' }));
  const type = field('类型', selectInput(Object.entries(RING_LABELS), mem?.ring_type ?? 'fact'));
  const impInput = el('input', { type: 'number', min: '0', max: '1', step: '0.05' });
  impInput.value = mem?.importance ?? 0.5;
  const importance = field('重要度（0–1）', impInput);
  openModal(isNew ? '新建记忆' : `编辑记忆 #${mem.id}`, [
    content.node,
    el('div', { class: 'field-row' }, [type.node, importance.node]),
    formFoot(isNew ? '创建' : '保存', async () => {
      const body = {
        content: content.input.value.trim(),
        ring_type: type.input.value,
        importance: Math.max(0, Math.min(1, Number(impInput.value) || 0)),
      };
      if (!body.content) { toast('内容不能为空', true); return; }
      if (isNew) await api('/api/v2/memories', { method: 'POST', body });
      else await api(`/api/v2/memories/${encodeURIComponent(mem.id)}`, { method: 'PATCH', body });
      closeModal();
      toast(isNew ? '记忆已创建' : '记忆已保存');
      onDone && onDone();
    }),
  ]);
}

function mergeDialog(onDone) {
  const mems = [...memState.selected.values()];
  const content = field('合并后的内容（可编辑）',
    textArea(mems.map((m) => m.content ?? '').join('\n'), { rows: 9 }));
  openModal(`合并 ${mems.length} 条记忆`, [
    el('p', { class: 'muted small', text: `将把选中的 ${mems.length} 条记忆合并为一条新记忆，原条目按后端策略处理。` }),
    content.node,
    formFoot('确认合并', async () => {
      const text = content.input.value.trim();
      if (!text) { toast('合并内容不能为空', true); return; }
      await api('/api/v2/memories/merge', {
        method: 'POST', body: { ids: mems.map((m) => m.id), content: text },
      });
      memState.selected.clear();
      closeModal();
      toast('合并完成');
      onDone && onDone();
    }),
  ]);
}

async function memoryDetail(memStub, onDone) {
  openDrawer(`记忆 #${memStub.id}`, [loadingBox('加载详情…')]);
  let mem = memStub;
  try {
    const data = await api(`/api/v2/memories/${encodeURIComponent(memStub.id)}`);
    if (data && typeof data === 'object') mem = data.item || data.memory || data;
  } catch (e) {
    if (e.status === 401) return;
    // 详情接口失败时退回列表数据展示，并提示
    toast(`详情加载失败，显示列表数据：${e.message}`, true);
  }
  const act = async (action, verb, danger = false) => {
    if (!(await confirmDialog(verb, `确定将这条记忆${verb}吗？${action === 'trash' ? '删除将进入回收站，可恢复。' : ''}`, { danger }))) return;
    try {
      await api(`/api/v2/memories/${encodeURIComponent(mem.id)}/${action}`, { method: 'POST' });
      toast(`已${verb}`);
      closeDrawer();
      onDone && onDone();
    } catch (e) { errToast(e); }
  };
  const isTrashed = ['trashed', 'trash', 'deleted'].includes(mem.status);
  const isArchived = mem.status === 'archived';
  const similarWrap = el('div', {}, [el('p', { class: 'muted small', text: '加载相似记忆…' })]);
  openDrawer(`记忆 #${mem.id}`, [
    el('div', { class: 'mem-meta', style: 'margin-bottom:12px' }, [
      ringBadge(mem.ring_type), statusBadge(mem.status), importanceEl(mem.importance),
      mem.consolidated ? badge('已巩固', 'badge-ok') : null,
    ]),
    el('p', { class: 'full-content', text: mem.content ?? '' }),
    kvTable(mem, { skip: ['content', 'ring_type', 'status', 'importance', 'consolidated'] }),
    el('div', { class: 'drawer-actions' }, [
      el('button', { class: 'btn btn-sm', type: 'button', text: '编辑', onclick: () => memoryForm(mem, () => { closeDrawer(); onDone && onDone(); }) }),
      el('button', { class: 'btn btn-sm', type: 'button', text: '复制内容', onclick: () => copyText(mem.content ?? '') }),
      (isTrashed || isArchived)
        ? el('button', { class: 'btn btn-sm', type: 'button', text: '恢复', onclick: () => act('restore', '恢复') })
        : el('button', { class: 'btn btn-sm', type: 'button', text: '归档', onclick: () => act('archive', '归档') }),
      !isTrashed
        ? el('button', { class: 'btn btn-sm btn-danger', type: 'button', text: '移入回收站', onclick: () => act('trash', '移入回收站', true) })
        : null,
    ]),
    el('div', { class: 'section-label', text: '相似记忆' }),
    similarWrap,
  ]);
  try {
    const { items } = asList(await api(`/api/v2/memories/${encodeURIComponent(mem.id)}/similar`));
    similarWrap.replaceChildren(...(items.length
      ? items.map((s) => el('button', {
          class: 'similar-item', type: 'button',
          onclick: () => memoryDetail(s, onDone),
        }, [
          el('p', { text: s.content ?? fmtValue(s) }),
          el('div', { class: 'mem-meta' }, [
            ringBadge(s.ring_type),
            s.score != null ? el('span', { text: `相似度 ${fmtValue(s.score)}` }) : null,
            s.similarity != null ? el('span', { text: `相似度 ${fmtValue(s.similarity)}` }) : null,
          ]),
        ]))
      : [el('p', { class: 'muted small', text: '暂无相似记忆' })]));
  } catch (e) {
    similarWrap.replaceChildren(el('p', { class: 'muted small', text: `相似记忆加载失败：${e.message}` }));
  }
}

/* ---------------- 核心与规则 ---------------- */
async function renderCore(root, seq) {
  const coreWrap = el('div', {}, [loadingBox('加载核心记忆…')]);
  const mentalWrap = el('div', {}, [loadingBox('加载心智规则…')]);
  root.replaceChildren(
    el('section', { class: 'card' }, [
      el('h3', {}, ['核心记忆', el('span', { class: 'card-actions' }, [
        el('button', { class: 'btn btn-sm btn-primary', type: 'button', text: '＋ 新增核心', onclick: () => coreForm(null, loadCore) }),
      ])]),
      el('p', { class: 'muted small', text: '长期不变的事实、偏好与铁律（长青树心），按 key 组织。' }),
      coreWrap,
    ]),
    el('section', { class: 'card' }, [
      el('h3', {}, ['心智规则', el('span', { class: 'card-actions' }, [
        el('button', { class: 'btn btn-sm btn-primary', type: 'button', text: '＋ 新增规则', onclick: () => mentalForm(null, loadMental) }),
      ])]),
      el('p', { class: 'muted small', text: '按模块沉淀的原则与理由；停用后不再参与召回注入。' }),
      mentalWrap,
    ]),
  );

  async function loadCore() {
    try {
      const { items } = asList(await api('/api/v2/core'));
      if (!isCurrent(seq)) return;
      coreWrap.replaceChildren(...(items.length ? items.map((item) => el('article', { class: 'core-item' }, [
        el('div', { class: 'item-head' }, [
          el('span', { class: 'item-title', text: item.key ?? '' }),
          item.updated_at ? el('span', { class: 'muted small', text: `更新于 ${fmtDate(item.updated_at)}` }) : null,
          el('span', { class: 'item-actions' }, [
            el('button', { class: 'btn btn-sm', type: 'button', text: '编辑', onclick: () => coreForm(item, loadCore) }),
            el('button', {
              class: 'btn btn-sm btn-danger', type: 'button', text: '删除',
              onclick: async () => {
                if (!(await confirmDialog('删除核心记忆', `确定删除核心「${item.key}」吗？此操作不可恢复。`, { danger: true, confirmText: '删除' }))) return;
                try {
                  await api(`/api/v2/core/${encodeURIComponent(item.key)}`, { method: 'DELETE' });
                  toast('核心记忆已删除'); loadCore();
                } catch (e) { errToast(e); }
              },
            }),
          ]),
        ]),
        el('p', { class: 'item-body', text: item.content ?? '' }),
      ])) : [emptyBox('暂无核心记忆', '点击「新增核心」写入第一条长青记忆')]));
    } catch (e) {
      if (e.status !== 401) coreWrap.replaceChildren(errorBox(e, loadCore));
    }
  }

  async function loadMental() {
    try {
      const { items } = asList(await api('/api/v2/mental'));
      if (!isCurrent(seq)) return;
      mentalWrap.replaceChildren(...(items.length ? items.map((m) => {
        const toggle = el('input', { type: 'checkbox', checked: Boolean(m.is_active), 'aria-label': `启用规则 ${m.topic ?? m.id}` });
        toggle.addEventListener('change', async () => {
          try {
            await api(`/api/v2/mental/${encodeURIComponent(m.id)}`, {
              method: 'PATCH', body: { is_active: toggle.checked },
            });
            toast(toggle.checked ? '规则已启用' : '规则已停用');
            loadMental();
          } catch (e) { toggle.checked = !toggle.checked; errToast(e); }
        });
        return el('article', { class: 'mental-item' }, [
          el('div', { class: 'item-head' }, [
            badge(m.module || '未分类', 'badge-decision'),
            el('span', { class: 'item-title', text: m.topic ?? '' }),
            m.is_active ? badge('启用中', 'badge-ok') : badge('已停用', 'badge-off'),
            el('span', { class: 'item-actions' }, [
              el('label', { class: 'switch' }, [toggle, el('span', { text: '启用' })]),
              el('button', { class: 'btn btn-sm', type: 'button', text: '编辑', onclick: () => mentalForm(m, loadMental) }),
              el('button', {
                class: 'btn btn-sm btn-danger', type: 'button', text: '删除',
                onclick: async () => {
                  if (!(await confirmDialog('删除心智规则', `确定删除规则「${m.topic ?? m.id}」吗？此操作不可恢复。`, { danger: true, confirmText: '删除' }))) return;
                  try {
                    await api(`/api/v2/mental/${encodeURIComponent(m.id)}`, { method: 'DELETE' });
                    toast('规则已删除'); loadMental();
                  } catch (e) { errToast(e); }
                },
              }),
            ]),
          ]),
          el('p', { class: 'mental-principle', text: m.principle ?? '' }),
          m.rationale ? el('p', { class: 'muted small', style: 'margin:8px 0 0', text: `理由：${m.rationale}` }) : null,
        ]);
      }) : [emptyBox('暂无心智规则', '点击「新增规则」沉淀第一条原则')]));
    } catch (e) {
      if (e.status !== 401) mentalWrap.replaceChildren(errorBox(e, loadMental));
    }
  }
  await Promise.all([loadCore(), loadMental()]);
}

function coreForm(item, onDone) {
  const isNew = !item;
  const key = field('键（key）', textInput(item?.key ?? '', {
    placeholder: '如 user_profile / iron_rules', disabled: !isNew,
  }));
  const content = field('内容', textArea(item?.content ?? '', { rows: 8, placeholder: '核心记忆内容…' }));
  openModal(isNew ? '新增核心记忆' : `编辑核心「${item.key}」`, [
    key.node, content.node,
    formFoot('保存', async () => {
      const k = key.input.value.trim();
      const c = content.input.value.trim();
      if (!k || !c) { toast('键与内容均不能为空', true); return; }
      await api(`/api/v2/core/${encodeURIComponent(k)}`, { method: 'PUT', body: { content: c } });
      closeModal(); toast('核心记忆已保存'); onDone && onDone();
    }),
  ]);
}

function mentalForm(m, onDone) {
  const isNew = !m;
  const moduleF = field('模块', textInput(m?.module ?? '', { placeholder: '如 coding / writing / life' }));
  const topic = field('主题', textInput(m?.topic ?? '', { placeholder: '规则主题' }));
  const principle = field('原则', textArea(m?.principle ?? '', { rows: 4, placeholder: '一条可执行的原则…' }));
  const rationale = field('理由（可选）', textArea(m?.rationale ?? '', { rows: 3, placeholder: '为什么这样做…' }));
  const activeInput = el('input', { type: 'checkbox', checked: m ? Boolean(m.is_active) : true });
  openModal(isNew ? '新增心智规则' : `编辑规则「${m.topic ?? m.id}」`, [
    el('div', { class: 'field-row' }, [moduleF.node, topic.node]),
    principle.node, rationale.node,
    el('label', { class: 'check-line' }, [activeInput, el('span', { text: '启用（参与召回注入）' })]),
    formFoot('保存', async () => {
      const body = {
        module: moduleF.input.value.trim(),
        topic: topic.input.value.trim(),
        principle: principle.input.value.trim(),
        rationale: rationale.input.value.trim(),
        is_active: activeInput.checked,
      };
      if (!body.module || !body.topic || !body.principle) { toast('模块、主题、原则均不能为空', true); return; }
      if (isNew) await api('/api/v2/mental', { method: 'POST', body });
      else await api(`/api/v2/mental/${encodeURIComponent(m.id)}`, { method: 'PATCH', body });
      closeModal(); toast('规则已保存'); onDone && onDone();
    }),
  ]);
}

/* ---------------- 待审核 ---------------- */
const reviewState = { status: 'pending' };
function parsePayload(payload) {
  if (typeof payload === 'string') {
    try { return JSON.parse(payload); } catch { return payload; }
  }
  return payload;
}
async function renderReview(root, seq) {
  const statusSel = selectInput(
    [['pending', '待审核'], ['accepted', '已接受'], ['rejected', '已拒绝'], ['', '全部']],
    reviewState.status);
  statusSel.setAttribute('aria-label', '审核状态筛选');
  statusSel.addEventListener('change', () => { reviewState.status = statusSel.value; load(); });
  const listWrap = el('div');
  root.replaceChildren(
    el('div', { class: 'toolbar' }, [
      statusSel,
      el('span', { class: 'muted small', text: '自动沉淀的内容先在此审核，接受后才正式写入记忆。' }),
      el('span', { class: 'spacer' }),
      el('button', { class: 'btn btn-sm', type: 'button', text: '刷新', onclick: load }),
    ]),
    listWrap,
  );

  async function decide(item, decision, payload) {
    const verb = decision === 'accept' ? '接受' : '拒绝';
    if (decision === 'reject'
      && !(await confirmDialog('拒绝该条目', '确定拒绝这条自动沉淀吗？它不会写入记忆。', { danger: true, confirmText: '拒绝' }))) return;
    try {
      await api(`/api/v2/review/${encodeURIComponent(item.id)}/${decision}`, {
        method: 'POST', body: payload !== undefined ? { payload } : {},
      });
      toast(`已${verb}`);
      refreshReviewBadge();
      load();
    } catch (e) { errToast(e); }
  }

  function editThenAccept(item) {
    const payload = parsePayload(item.payload);
    const isObj = payload && typeof payload === 'object';
    const editor = field(
      isObj ? '编辑 payload（JSON）后接受' : '编辑内容后接受',
      textArea(isObj ? JSON.stringify(payload, null, 2) : String(payload ?? ''), { rows: 10, class: 'mono' }));
    openModal(`编辑后接受 #${item.id}`, [
      editor.node,
      formFoot('保存并接受', async () => {
        let next = editor.input.value;
        if (isObj) {
          try { next = JSON.parse(next); }
          catch { toast('JSON 格式不正确，请检查后重试', true); return; }
        }
        closeModal();
        await decide(item, 'accept', next);
      }),
    ]);
  }

  function reviewRow(item) {
    const payload = parsePayload(item.payload);
    const isObj = payload && typeof payload === 'object';
    const mainText = isObj ? (payload.content || payload.principle || payload.text || '') : String(payload ?? '');
    const rest = isObj ? Object.fromEntries(Object.entries(payload).filter(([k]) => !['content', 'principle', 'text'].includes(k))) : {};
    const pending = !item.status || item.status === 'pending';
    return el('article', { class: 'review-item' }, [
      el('div', { class: 'item-head' }, [
        badge(item.kind || '沉淀', 'badge-rule'),
        statusBadge(item.status),
        el('span', { class: 'muted small', text: `#${item.id}` }),
        item.source ? el('span', { class: 'muted small', text: `来源 ${item.source}` }) : null,
        item.created_at ? el('span', { class: 'muted small', text: fmtDate(item.created_at) }) : null,
        pending ? el('span', { class: 'item-actions' }, [
          el('button', { class: 'btn btn-sm btn-primary', type: 'button', text: '接受', onclick: () => decide(item, 'accept') }),
          el('button', { class: 'btn btn-sm', type: 'button', text: '编辑后接受', onclick: () => editThenAccept(item) }),
          el('button', { class: 'btn btn-sm btn-danger', type: 'button', text: '拒绝', onclick: () => decide(item, 'reject') }),
        ]) : null,
      ]),
      el('div', { class: 'review-payload' }, [
        mainText ? el('p', { class: 'item-body', text: mainText }) : null,
        Object.keys(rest).length ? kvTable(rest) : null,
        !mainText && !Object.keys(rest).length
          ? el('pre', { class: 'pre', text: JSON.stringify(payload, null, 2) }) : null,
      ]),
    ]);
  }

  async function load() {
    listWrap.replaceChildren(loadingBox('加载审核队列…'));
    try {
      const { items, total } = asList(await api(`/api/v2/review${qs({ status: reviewState.status })}`));
      if (!isCurrent(seq) || currentView !== 'review') return;
      listWrap.replaceChildren(...(items.length
        ? [el('p', { class: 'muted small', text: `共 ${total ?? items.length} 条` }), ...items.map(reviewRow)]
        : [emptyBox(reviewState.status === 'pending' ? '审核队列已清空' : '该状态下暂无条目',
            '新的自动沉淀会出现在这里，等待你的确认')]));
    } catch (e) {
      if (e.status !== 401) listWrap.replaceChildren(errorBox(e, load));
    }
  }
  await load();
}

/* ---------------- 召回实验室 ---------------- */
async function renderRecall(root) {
  const query = field('查询 / 模拟用户消息', textArea('', {
    rows: 4, placeholder: '输入一段话，预览 Sylva 会为它注入哪些记忆…',
  }));
  const maxChars = field('注入字符上限 max_chars', (() => {
    const i = el('input', { type: 'number', min: '100', step: '100' }); i.value = 4000; return i;
  })());
  const limit = field('召回条数上限 recall_limit', (() => {
    const i = el('input', { type: 'number', min: '1', max: '100', step: '1' }); i.value = 12; return i;
  })());
  const resultWrap = el('div', {}, [
    emptyBox('尚未运行预览', '填写查询后点击「运行召回预览」，结果不会写入任何记忆'),
  ]);
  const runBtn = el('button', { class: 'btn btn-primary', type: 'button', text: '运行召回预览' });
  runBtn.addEventListener('click', async () => {
    const q = query.input.value.trim();
    if (!q) { toast('请先输入查询内容', true); query.input.focus(); return; }
    runBtn.disabled = true;
    resultWrap.replaceChildren(loadingBox('召回计算中…'));
    try {
      const data = await api('/api/v2/recall/preview', {
        method: 'POST',
        body: {
          query: q,
          max_chars: Number(maxChars.input.value) || 4000,
          recall_limit: Number(limit.input.value) || 12,
        },
      });
      resultWrap.replaceChildren(recallResult(data || {}));
    } catch (e) {
      if (e.status !== 401) resultWrap.replaceChildren(errorBox(e));
    } finally { runBtn.disabled = false; }
  });
  query.input.addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') runBtn.click();
  });
  root.replaceChildren(
    el('section', { class: 'card' }, [
      el('h3', { text: '注入预览' }),
      query.node,
      el('div', { class: 'field-row', style: 'margin-top:14px' }, [maxChars.node, limit.node]),
      el('div', { class: 'toolbar', style: 'margin:16px 0 0' }, [
        runBtn,
        el('span', { class: 'muted small', text: 'Ctrl/⌘ + Enter 快速运行 · 仅预览，不落库' }),
      ]),
    ]),
    el('div', { style: 'margin-top:16px' }, [resultWrap]),
  );
  query.input.focus();
}

function recallResult(data) {
  const nodes = [];
  const stats = el('div', { class: 'recall-result-stats' }, [
    data.char_count != null ? el('span', {}, ['注入字符 ', el('strong', { class: 'mono', text: String(data.char_count) })]) : null,
    data.truncated != null
      ? (data.truncated ? badge('已截断', 'badge-archived') : badge('未截断', 'badge-ok')) : null,
    Array.isArray(data.recalled) ? el('span', { text: `召回记忆 ${data.recalled.length} 条` }) : null,
    Array.isArray(data.mentals_selected) ? el('span', { text: `选中规则 ${data.mentals_selected.length} 条` }) : null,
  ]);
  nodes.push(el('section', { class: 'card' }, [el('h3', { text: '结果概览' }), stats,
    data.breakdown ? breakdownEl(data.breakdown) : null]));

  if (typeof data.context === 'string') {
    nodes.push(el('section', { class: 'card' }, [
      el('h3', {}, ['注入上下文 context', el('span', { class: 'card-actions' }, [
        el('button', { class: 'btn btn-sm', type: 'button', text: '复制', onclick: () => copyText(data.context) }),
      ])]),
      el('pre', { class: 'pre', text: data.context || '（空）' }),
    ]));
  }
  const listSection = (title, arr, renderItem) => {
    if (!Array.isArray(arr)) return;
    nodes.push(el('section', { class: 'card' }, [
      el('h3', { text: `${title}（${arr.length}）` }),
      ...(arr.length ? arr.map(renderItem) : [el('p', { class: 'muted small', text: '无' })]),
    ]));
  };
  listSection('召回的记忆 recalled', data.recalled, (m) => {
    if (!m || typeof m !== 'object') return el('p', { class: 'item-body', text: fmtValue(m) });
    return el('article', { class: 'core-item' }, [
      el('div', { class: 'item-head' }, [
        ringBadge(m.ring_type), statusBadge(m.status), importanceEl(m.importance),
        m.id != null ? el('span', { class: 'muted small', text: `#${m.id}` }) : null,
        m.score != null ? badge(`得分 ${fmtValue(m.score)}`) : null,
        m.rank != null ? badge(`排名 ${fmtValue(m.rank)}`) : null,
      ]),
      el('p', { class: 'item-body', text: m.content ?? '' }),
    ]);
  });
  listSection('选中的心智规则 mentals_selected', data.mentals_selected, (m) => {
    if (!m || typeof m !== 'object') return el('p', { class: 'item-body', text: fmtValue(m) });
    return el('article', { class: 'mental-item' }, [
      el('div', { class: 'item-head' }, [
        badge(m.module || '未分类', 'badge-decision'),
        el('span', { class: 'item-title', text: m.topic ?? '' }),
      ]),
      el('p', { class: 'mental-principle', text: m.principle ?? m.content ?? '' }),
      m.rationale ? el('p', { class: 'muted small', text: `理由：${m.rationale}` }) : null,
    ]);
  });
  // 其余未知字段如实呈现
  const known = ['context', 'char_count', 'breakdown', 'recalled', 'mentals_selected', 'truncated'];
  const rest = Object.fromEntries(Object.entries(data).filter(([k]) => !known.includes(k)));
  if (Object.keys(rest).length) {
    nodes.push(el('section', { class: 'card' }, [
      el('h3', { text: '其他返回字段' }),
      el('pre', { class: 'pre', text: JSON.stringify(rest, null, 2) }),
    ]));
  }
  return el('div', {}, nodes);
}
function breakdownEl(breakdown) {
  if (!breakdown || typeof breakdown !== 'object') {
    return el('p', { class: 'muted small', text: `构成：${fmtValue(breakdown)}` });
  }
  const numeric = Object.entries(breakdown).filter(([, v]) => typeof v === 'number');
  if (!numeric.length) return kvTable(breakdown);
  const max = Math.max(...numeric.map(([, v]) => v), 1);
  return el('div', {}, [
    el('div', { class: 'section-label', text: '构成 breakdown' }),
    ...numeric.map(([k, v]) => {
      const fill = el('div', { class: 'bar-fill' });
      fill.style.width = `${Math.round((v / max) * 100)}%`;
      return el('div', { class: 'bar-row' }, [
        el('span', { text: label(k) }),
        el('div', { class: 'bar-track' }, [fill]),
        el('span', { class: 'mono', text: fmtValue(v) }),
      ]);
    }),
  ]);
}

/* ---------------- 图谱 ---------------- */
const graphState = { query: '', offset: 0, limit: 30, center: '', depth: 1 };
const relSubject = (r) => r.subject ?? r.source ?? r.from ?? r.src ?? '';
const relObject = (r) => r.object ?? r.target ?? r.to ?? r.dst ?? '';
const relPredicate = (r) => r.predicate ?? r.relation ?? r.type ?? r.label ?? '';
async function renderGraph(root, seq) {
  const search = el('input', {
    type: 'search', id: 'entity-search', placeholder: '搜索实体…（/ 聚焦）', 'aria-label': '搜索实体',
  });
  search.value = graphState.query;
  let debounce = null;
  search.addEventListener('input', () => {
    clearTimeout(debounce);
    debounce = setTimeout(() => { graphState.query = search.value.trim(); graphState.offset = 0; loadEntities(); }, 320);
  });
  const entityWrap = el('div');
  const graphWrap = el('div', {}, [
    emptyBox('选择一个实体', '从左侧列表点选实体，查看它的 1–2 跳关系邻居'),
  ]);
  root.replaceChildren(el('div', { class: 'graph-layout' }, [
    el('section', { class: 'card' }, [
      el('h3', { text: '实体' }),
      el('div', { class: 'toolbar' }, [el('div', { class: 'search-wrap' }, [search])]),
      entityWrap,
    ]),
    graphWrap,
  ]));

  async function loadEntities() {
    entityWrap.replaceChildren(loadingBox('加载实体…'));
    try {
      const { items, total } = asList(await api(`/api/v2/relations/entities${qs({
        query: graphState.query, limit: graphState.limit, offset: graphState.offset,
      })}`));
      if (!isCurrent(seq) || currentView !== 'graph') return;
      if (!items.length) {
        entityWrap.replaceChildren(emptyBox('没有匹配的实体', '换个关键词试试'));
        return;
      }
      entityWrap.replaceChildren(
        el('div', { class: 'entity-list' }, items.map((it) => {
          const name = typeof it === 'string' ? it : (it.entity ?? it.name ?? '');
          return el('button', {
            class: 'entity-item', type: 'button',
            'aria-current': name === graphState.center ? 'true' : null,
            onclick: () => selectEntity(name),
          }, [
            el('span', { class: 'entity-name', text: name }),
            it.degree != null ? el('span', { class: 'degree', text: `度 ${it.degree}` }) : null,
          ]);
        })),
        pager(total, graphState.limit, graphState.offset, (off) => { graphState.offset = off; loadEntities(); }),
      );
    } catch (e) {
      if (e.status !== 401) entityWrap.replaceChildren(errorBox(e, loadEntities));
    }
  }

  async function selectEntity(name) {
    graphState.center = name;
    loadEntities(); // 刷新选中态
    await loadGraph();
  }

  async function loadGraph() {
    const center = graphState.center;
    if (!center) return;
    graphWrap.replaceChildren(loadingBox(`加载「${center}」的邻居…`));
    try {
      const { items, total } = asList(await api(`/api/v2/relations${qs({
        entity: center, depth: graphState.depth, limit: 200, offset: 0,
      })}`));
      if (!isCurrent(seq) || currentView !== 'graph') return;
      graphWrap.replaceChildren(graphPanel(center, items, total, {
        onDepth: (d) => { graphState.depth = d; loadGraph(); },
        onNode: (name) => selectEntity(name),
      }));
    } catch (e) {
      if (e.status !== 401) graphWrap.replaceChildren(errorBox(e, loadGraph));
    }
  }

  await loadEntities();
  if (graphState.center) await loadGraph();
}

function graphPanel(center, relations, total, { onDepth, onNode }) {
  const edges = relations
    .map((r) => ({ s: String(relSubject(r)), p: String(relPredicate(r)), o: String(relObject(r)), raw: r }))
    .filter((e) => e.s && e.o);
  // BFS 计算与中心的距离（跳数）
  const adj = new Map();
  for (const e of edges) {
    if (!adj.has(e.s)) adj.set(e.s, new Set());
    if (!adj.has(e.o)) adj.set(e.o, new Set());
    adj.get(e.s).add(e.o); adj.get(e.o).add(e.s);
  }
  const dist = new Map([[center, 0]]);
  let frontier = [center];
  while (frontier.length) {
    const next = [];
    for (const n of frontier) for (const m of adj.get(n) || []) {
      if (!dist.has(m)) { dist.set(m, dist.get(n) + 1); next.push(m); }
    }
    frontier = next;
  }
  const MAX_NODES = 72;
  let nodes = [...dist.entries()].sort((a, b) => a[1] - b[1]).map(([name, d]) => ({ name, d }));
  const truncatedNodes = Math.max(0, nodes.length - MAX_NODES);
  nodes = nodes.slice(0, MAX_NODES);
  const shown = new Set(nodes.map((n) => n.name));
  const shownEdges = edges.filter((e) => shown.has(e.s) && shown.has(e.o));

  const W = 820; const H = 560; const cx = W / 2; const cy = H / 2;
  const radiusFor = (d) => (d === 0 ? 0 : d === 1 ? 168 : 248);
  const byDist = new Map();
  for (const n of nodes) {
    if (!byDist.has(n.d)) byDist.set(n.d, []);
    byDist.get(n.d).push(n);
  }
  const pos = new Map();
  for (const [d, group] of byDist) {
    group.forEach((n, i) => {
      if (d === 0) { pos.set(n.name, { x: cx, y: cy }); return; }
      const angle = (i / group.length) * Math.PI * 2 - Math.PI / 2 + (d === 2 ? 0.22 : 0);
      const r = radiusFor(d);
      pos.set(n.name, { x: cx + Math.cos(angle) * r, y: cy + Math.sin(angle) * r * 0.86 });
    });
  }
  const svg = svgEl('svg', {
    class: 'graph', viewBox: `0 0 ${W} ${H}`, role: 'img',
    'aria-label': `实体「${center}」的关系图，共 ${nodes.length} 个节点、${shownEdges.length} 条边`,
  });
  for (const d of [1, 2]) {
    if (byDist.has(d)) {
      svg.append(svgEl('ellipse', {
        class: 'ring-guide', cx, cy, rx: radiusFor(d), ry: radiusFor(d) * 0.86,
      }));
    }
  }
  for (const e of shownEdges) {
    const a = pos.get(e.s); const b = pos.get(e.o);
    svg.append(svgEl('line', { class: 'edge', x1: a.x, y1: a.y, x2: b.x, y2: b.y }));
    if (e.p && shownEdges.length <= 40) {
      const t = svgEl('text', {
        class: 'edge-label', x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 - 3, 'text-anchor': 'middle',
      });
      t.textContent = e.p.length > 14 ? `${e.p.slice(0, 14)}…` : e.p;
      svg.append(t);
    }
  }
  for (const n of nodes) {
    const p = pos.get(n.name);
    const g = svgEl('g', {
      class: `node${n.d === 0 ? ' center' : ''}`, tabindex: '0', role: 'button',
      'aria-label': `实体 ${n.name}${n.d === 0 ? '（中心）' : `，${n.d} 跳`}，回车以此为中心`,
    });
    const title = svgEl('title'); title.textContent = n.name; g.append(title);
    g.append(svgEl('circle', { cx: p.x, cy: p.y, r: n.d === 0 ? 15 : n.d === 1 ? 10 : 7 }));
    const labelText = n.name.length > 12 ? `${n.name.slice(0, 12)}…` : n.name;
    const t = svgEl('text', { x: p.x, y: p.y - (n.d === 0 ? 22 : 15), 'text-anchor': 'middle' });
    t.textContent = labelText;
    g.append(t);
    if (n.d !== 0) {
      g.addEventListener('click', () => onNode(n.name));
      g.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); onNode(n.name); }
      });
    }
    svg.append(g);
  }

  const seg = el('div', { class: 'seg', role: 'group', 'aria-label': '邻居深度' }, [1, 2].map((d) =>
    el('button', {
      type: 'button', text: `${d} 跳`, 'aria-pressed': String(graphState.depth === d),
      onclick: () => onDepth(d),
    })));
  return el('div', {}, [
    el('div', { class: 'graph-canvas-wrap' }, [
      el('div', { class: 'graph-toolbar' }, [
        el('span', { class: 'graph-center-name', text: center }),
        badge(`${nodes.length} 节点`),
        badge(`${shownEdges.length} 条边`),
        total > relations.length ? badge(`共 ${total} 条关系，仅取前 ${relations.length}`, 'badge-archived') : null,
        truncatedNodes ? badge(`另有 ${truncatedNodes} 个节点未绘制`, 'badge-archived') : null,
        el('span', { class: 'spacer', style: 'flex:1' }),
        seg,
      ]),
      edges.length ? svg : emptyBox('该实体暂无关系', '图谱中还没有与它相连的三元组'),
    ]),
    edges.length ? el('section', { class: 'card', style: 'margin-top:16px' }, [
      el('h3', { text: `关系明细（${edges.length}）` }),
      dataTable(edges.map((e) => ({ subject: e.s, predicate: e.p, object: e.o })), { maxCols: 3 }),
    ]) : null,
  ]);
}

/* ---------------- 系统 ---------------- */
async function renderSystem(root, seq) {
  const data = await api('/api/v2/system');
  if (!isCurrent(seq)) return;
  const resultWrap = el('div', { class: 'sys-result' });

  const actionBtn = (text, fn, cls = 'btn') => {
    const b = el('button', { class: cls, type: 'button', text });
    b.addEventListener('click', async () => {
      b.disabled = true;
      try { await fn(); } catch (e) { errToast(e); } finally { b.disabled = false; }
    });
    return b;
  };
  const showResult = (title, payload) => {
    resultWrap.replaceChildren(el('section', { class: 'card' }, [
      el('h3', { text: title }),
      payload && typeof payload === 'object' ? kvTable(payload) : el('p', { text: fmtValue(payload) }),
      payload && typeof payload === 'object'
        ? el('pre', { class: 'pre', style: 'margin-top:12px', text: JSON.stringify(payload, null, 2) }) : null,
    ]));
  };

  const actions = el('section', { class: 'card' }, [
    el('h3', { text: '维护操作' }),
    el('div', { class: 'sys-actions' }, [
      actionBtn('立即备份', async () => {
        const r = await api('/api/v2/system/backup', { method: 'POST' });
        toast(r && r.path ? `备份完成：${r.path}` : '备份完成');
        showResult('备份结果', r);
      }, 'btn btn-primary'),
      actionBtn('导出 JSON', async () => {
        const res = await fetch('/api/v2/export', { credentials: 'same-origin' });
        if (res.status === 401) { onUnauthorized(); throw new ApiError(401, '未登录'); }
        if (!res.ok) throw new ApiError(res.status, `导出失败（HTTP ${res.status}）`);
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = el('a', { href: url, download: `sylva-export-${new Date().toISOString().slice(0, 10)}.json` });
        document.body.append(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 4000);
        toast('导出已开始下载');
      }),
      actionBtn('测试 LLM 连接', async () => {
        const r = await api('/api/v2/system/llm-test', { method: 'POST' });
        toast(r && r.ok ? 'LLM 连接正常' : 'LLM 连接异常，请查看详情', !(r && r.ok));
        showResult('LLM 测试结果', r);
      }),
      actionBtn('触发睡眠巩固', async () => {
        if (!(await confirmDialog('触发睡眠巩固',
          '将立即运行一次睡眠巩固（去重、衰减与关系提炼等后台任务），确定继续吗？',
          { confirmText: '触发' }))) return;
        const r = await api('/api/v2/system/sleep', { method: 'POST' });
        toast('睡眠巩固已触发');
        showResult('睡眠巩固结果', r);
      }),
      actionBtn('刷新状态', async () => navigate('system')),
    ]),
    resultWrap,
  ]);

  const nodes = [actions];
  const counts = data && (data.counts || null);
  if (counts && typeof counts === 'object') {
    const cards = statCards(counts);
    if (cards.length) nodes.unshift(el('div', { class: 'grid grid-stats', style: 'margin-bottom:16px' }, cards));
  }
  const health = data && data.health;
  if (health !== undefined) {
    const ok = health === true || health === 'ok'
      || (health && typeof health === 'object' && (health.ok === true || health.status === 'ok'));
    nodes.splice(counts ? 1 : 0, 0, el('section', { class: 'card' }, [
      el('h3', {}, [
        el('span', { class: `health-dot${ok ? '' : ' bad'}`, 'aria-hidden': 'true' }),
        `健康状态：${ok ? '正常' : '需关注'}`,
      ]),
      health && typeof health === 'object' ? kvTable(health)
        : el('p', { class: 'muted', text: fmtValue(health) }),
    ]));
  }
  const listCard = (title, arr) => {
    if (!Array.isArray(arr)) return null;
    return el('section', { class: 'card' }, [
      el('h3', { text: `${title}（${arr.length}）` }),
      arr.length ? dataTable(arr.slice(0, 30)) : el('p', { class: 'muted small', text: '暂无记录' }),
    ]);
  };
  const jobsCard = listCard('后台任务 jobs', data && data.jobs);
  if (jobsCard) nodes.push(jobsCard);
  const auditCard = listCard('审计日志 audit', data && data.audit);
  if (auditCard) nodes.push(auditCard);
  if (data && data.settings && typeof data.settings === 'object') {
    nodes.push(el('section', { class: 'card' }, [
      el('h3', { text: '设置（已脱敏）' }),
      kvTable(data.settings),
      ...Object.entries(data.settings)
        .filter(([, v]) => v && typeof v === 'object')
        .map(([k, v]) => el('div', {}, [
          el('div', { class: 'section-label', text: label(k) }),
          Array.isArray(v) ? dataTable(v) : kvTable(v),
        ])),
    ]));
  }
  const known = ['health', 'jobs', 'audit', 'settings', 'counts'];
  const rest = Object.fromEntries(Object.entries(data || {}).filter(([k]) => !known.includes(k)));
  if (Object.keys(rest).length) {
    const cards = statCards(rest);
    nodes.push(el('section', { class: 'card' }, [
      el('h3', { text: '其他状态' }),
      cards.length ? el('div', { class: 'grid grid-stats' }, cards) : kvTable(rest),
    ]));
  }

  // Hermes 核心记忆文件整理（MEMORY.md / USER.md）：扫描、生成压缩预览、审核应用
  try {
    const hm = await api('/api/v2/hermes-memory');
    const files = (hm.scan && hm.scan.files) || {};
    const rows = Object.entries(files).map(([name, f]) => el('div', { class: 'kv-row' }, [
      el('span', { text: `${name}：${f.chars}/${f.limit} 字符（${Math.round((f.usage || 0) * 100)}%），${f.entries} 条` }),
    ]));
    const previewRows = (hm.previews || []).map((pv) => el('div', { class: 'kv-row' }, [
      el('span', { text: `预览 #${pv.id} · ${pv.status} · ` +
        Object.entries(pv.summary || {}).map(([n, s]) => `${n} ${s.before_chars}→${s.after_chars}`).join('，') +
        ` · 移出 ${pv.moved_count || 0} 条` }),
      el('button', { class: 'btn btn-sm', type: 'button', text: '查看 diff', onclick: async () => {
        const d = await api(`/api/v2/hermes-memory/preview/${pv.id}`);
        const nodes = [];
        for (const [name, f] of Object.entries(d.payload.files || {})) {
          nodes.push(el('h4', { text: `${name} ${f.before_chars}→${f.after_chars} 字符` }));
          (f.risks || []).forEach((r) => nodes.push(el('p', { class: 'muted small', text: `风险：${r}` })));
          (f.decisions || []).forEach((x) => nodes.push(el('p', { class: 'small', text: `[${x.action}] ${x.summary} — ${x.reason}` })));
          nodes.push(el('pre', { class: 'pre', text: f.diff || '（无差异）' }));
        }
        if (d.status === 'pending') {
          nodes.push(el('div', { class: 'toolbar' }, [
            el('button', { class: 'btn btn-primary', type: 'button', text: '接受并应用（自动备份）', onclick: async () => {
              if (!(await confirmDialog('应用压缩', '将备份原文件后写入压缩版，移出项进入 Sylva 待审核。确定？', { confirmText: '应用' }))) return;
              const r = await api(`/api/v2/hermes-memory/preview/${pv.id}/apply`, { method: 'POST' });
              toast(`已应用，备份 ${r.backup_path}`); closeModal(); navigate('system');
            } }),
            el('button', { class: 'btn btn-danger', type: 'button', text: '拒绝预览', onclick: async () => {
              await api(`/api/v2/hermes-memory/preview/${pv.id}/reject`, { method: 'POST' });
              toast('已拒绝'); closeModal(); navigate('system');
            } }),
          ]));
        }
        if (d.status === 'applied') {
          nodes.push(el('button', { class: 'btn', type: 'button', text: '回滚到应用前备份', onclick: async () => {
            await api(`/api/v2/hermes-memory/preview/${pv.id}/rollback`, { method: 'POST' });
            toast('已回滚'); closeModal(); navigate('system');
          } }));
        }
        openModal(`核心记忆压缩预览 #${pv.id}`, nodes);
      } }),
    ]));
    nodes.push(el('section', { class: 'card' }, [
      el('h3', { text: 'Hermes 核心记忆文件' }),
      ...rows,
      el('div', { class: 'toolbar', style: 'margin-top:10px' }, [
        actionBtn('生成压缩预览', async () => {
          const r = await api('/api/v2/hermes-memory/preview', { method: 'POST' });
          toast(`预览 #${r.id} 已生成，待审核`); navigate('system');
        }, 'btn btn-primary'),
      ]),
      ...previewRows,
    ]));
  } catch (e) { if (e.status === 401) throw e; }
  root.replaceChildren(...nodes.filter(Boolean));
}

/* ---------------- 键盘与启动 ---------------- */
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    if (modalOpen()) closeModal();
    else if (drawerOpen()) closeDrawer();
    return;
  }
  const t = e.target;
  const typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable);
  if (typing || e.metaKey || e.ctrlKey || e.altKey || $('#app').hidden) return;
  if (e.key === '/') {
    const search = $('#mem-search') || $('#entity-search');
    if (search) { e.preventDefault(); search.focus(); search.select(); }
    return;
  }
  const idx = Number(e.key) - 1;
  if (idx >= 0 && idx < VIEWS.length) navigate(VIEWS[idx].id);
});
window.addEventListener('hashchange', () => {
  const id = location.hash.replace('#', '');
  if (!$('#app').hidden && id && id !== currentView && VIEWS.some((v) => v.id === id)) navigate(id);
});

(async function init() {
  try {
    const me = await api('/api/v2/auth/me');
    showApp(me);
  } catch (e) {
    showLogin(e.status === 401 ? '' : `无法连接服务：${e.message}`);
  }
})();
