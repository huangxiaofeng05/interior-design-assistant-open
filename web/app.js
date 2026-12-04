'use strict';

const byId = id => document.getElementById(id);
const form = byId('params');
const fields = form.elements;
const canvas = byId('planCanvas');
const defaults = {length: 6000, width: 4000, door_width: 900, furniture: true};
const limits = {length: [3600, 12000], width: [2800, 10000], door_width: [700, 1200]};
const names = {length: '净长', width: '净宽', door_width: '门洞宽度'};
const svgNS = 'http://www.w3.org/2000/svg';
let layout;
let previewVersion = 0;
let previewTimer;
let zoom = 1;
let gridVisible = true;
let submitting = false;
let localCadAvailable = true;
let previewReady = false;
let jobsVersion = 0;
let jobsTimer;
let pan = {x: 0, y: 0};

function formParams() {
  return {length: lengthInput.valueAsNumber, width: fields.width.valueAsNumber,
    door_width: fields.door_width.valueAsNumber, furniture: fields.furniture.checked};
}
// HTMLFormControlsCollection.length is the collection size; use namedItem for the length input.
const lengthInput = fields.namedItem('length');
for (const [key, [min, max]] of Object.entries(limits)) {
  const input = fields.namedItem(key);
  input.min = min;
  input.max = max;
  input.title = names[key] + '范围 ' + min + ' 至 ' + max + ' 毫米';
}

async function api(path, options) {
  const response = await fetch(path, {cache: 'no-store', ...options});
  if (response.status === 401) {
    location.replace('/login.html?next='+encodeURIComponent(location.pathname+location.hash));
    throw Error('请重新登录。');
  }
  if (!response.headers.get('content-type')?.includes('application/json')) throw Error('工作室服务响应异常，请刷新页面重试。');
  const data = await response.json();
  if (!response.ok) throw Error(data.error || '读取工作室服务失败，请重试。');
  return data;
}

function setState(message = '', error = false) {
  const elem = byId('formState');
  elem.textContent = message;
  elem.hidden = !message;
  elem.classList.toggle('error', error);
}

function setHint(message = '') {
  byId('canvasHint').textContent = message;
  byId('canvasHint').hidden = !message;
}

function updateSubmit() {
  const button = byId('generate');
  button.disabled = !previewReady || submitting || !localCadAvailable;
  button.querySelector('span').textContent = submitting ? '正在提交…' : '生成 DWG 图纸';
}

function validate(params) {
  for (const [key, [min, max]] of Object.entries(limits)) {
    const value = params[key];
    if (!Number.isInteger(value) || value < min || value > max) return names[key] + '需为 ' + min + ' 至 ' + max + ' mm 的整数。';
  }
  return '';
}

function refreshPreview(immediate = false) {
  clearTimeout(previewTimer);
  const params = formParams();
  const version = ++previewVersion;
  const error = validate(params);
  previewReady = false;
  updateSubmit();
  if (error) {
    setHint('参数待修正');
    setState(error, true);
    return;
  }
  setState();
  setHint();
  previewTimer = setTimeout(async () => {
    try {
      const result = await api('/api/layout?' + new URLSearchParams(params));
      if (version !== previewVersion) return;
      layout = result;
      previewReady = true;
      byId('area').replaceChildren(document.createTextNode(result.area.toFixed(2) + ' '), Object.assign(document.createElement('small'), {textContent: 'm²'}));
      draw();
      if (!localCadAvailable) setState('未检测到 AutoCAD 2025，仍可预览。', true);
    } catch (e) {
      if (version !== previewVersion) return;
      setHint('预览暂不可用');
      setState(e.message, true);
    } finally {
      if (version === previewVersion) updateSubmit();
    }
  }, immediate ? 0 : 130);
}

function paintGrid(ctx, width, height, interval, originX, originY) {
  // The minor grid follows model coordinates as the view scales and pans.
  const axis = (value, spacing) => ((value % spacing) + spacing) % spacing;
  for (const [step, color] of [[interval, '#263f4c'], [interval * 5, '#314c59']]) {
    ctx.strokeStyle = color;
    ctx.lineWidth = .7;
    ctx.beginPath();
    for (let x = axis(originX, step); x < width; x += step) {ctx.moveTo(x, 0); ctx.lineTo(x, height);}
    for (let y = axis(originY, step); y < height; y += step) {ctx.moveTo(0, y); ctx.lineTo(width, y);}
    ctx.stroke();
  }
}

function draw() {
  const box = canvas.getBoundingClientRect();
  if (box.width < 1 || box.height < 1) return;
  const ctx = canvas.getContext('2d');
  const ratio = Math.min(window.devicePixelRatio || 1, 2.5);
  const w = box.width, h = box.height;
  if (canvas.width !== Math.round(w * ratio) || canvas.height !== Math.round(h * ratio)) {
    canvas.width = Math.round(w * ratio);
    canvas.height = Math.round(h * ratio);
  }
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.fillStyle = '#182d3b';
  ctx.fillRect(0, 0, w, h);
  if (!layout) return;
  const p = layout.params;
  const minX = -1000, maxX = p.length + 480, minY = -900, maxY = p.width + 350;
  const scale = Math.min((w - (w < 450 ? 30 : 78)) / (maxX - minX), (h - (w < 450 ? 77 : 90)) / (maxY - minY)) * zoom;
  const ox = w * .5 - .5 * (minX + maxX) * scale + pan.x;
  const oy = h * .5 + .5 * (minY + maxY) * scale + pan.y;
  const px = x => ox + x * scale, py = y => oy - y * scale;
  if (gridVisible) paintGrid(ctx, w, h, Math.max(6, 250 * scale), ox, oy);

  function line(ax, ay, bx, by) {
    ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(bx, by); ctx.stroke();
  }
  const fillRect = (rect, fill) => {
    ctx.fillStyle = fill;
    ctx.fillRect(px(rect.x), py(rect.y + rect.h), rect.w * scale, rect.h * scale);
  };
  for (const rect of layout.walls) {
    fillRect(rect, '#bac9c9');
    const x = px(rect.x), y = py(rect.y + rect.h), rw = rect.w * scale, rh = rect.h * scale;
    ctx.save();
    ctx.beginPath(); ctx.rect(x, y, rw, rh); ctx.clip();
    ctx.strokeStyle = '#69848c'; ctx.lineWidth = .8;
    for (let a = -rh; a < rw; a += 5) line(x + a, y + rh, x + a + rh, y);
    ctx.restore();
  }
  for (const item of layout.furnishings) fillRect(item, '#2c4b53');
  const colors = {WALL: '#e1e9e6', DOOR: '#e8b97b', FURNITURE: '#92bdb7'};
  for (const seg of layout.lines) {
    ctx.lineWidth = seg.layer === 'WALL' ? 1.35 : 1.15;
    ctx.strokeStyle = colors[seg.layer] || '#d4dfdf';
    line(px(seg.x1), py(seg.y1), px(seg.x2), py(seg.y2));
  }
  for (const arc of layout.arcs) {
    ctx.strokeStyle = colors[arc.layer] || '#e6b975';
    ctx.lineWidth = 1.05;
    ctx.beginPath();
    ctx.arc(px(arc.cx), py(arc.cy), arc.r * scale, -arc.start * Math.PI / 180, -arc.end * Math.PI / 180, true);
    ctx.stroke();
  }
  for (const dim of layout.dimensions) {
    const dx = dim.x2 - dim.x1, dy = dim.y2 - dim.y1;
    const dist = Math.hypot(dx, dy);
    const offsetX = -dy / dist * dim.offset, offsetY = dx / dist * dim.offset;
    const ax = px(dim.x1 + offsetX), ay = py(dim.y1 + offsetY), bx = px(dim.x2 + offsetX), by = py(dim.y2 + offsetY);
    ctx.strokeStyle = '#c6a776'; ctx.lineWidth = .8;
    line(ax, ay, bx, by);
    for (const [x, y] of [[dim.x1, dim.y1], [dim.x2, dim.y2]]) {
      const factor = 1 + 70 / Math.abs(dim.offset);
      line(px(x + offsetX*.42), py(y + offsetY*.42), px(x + offsetX*factor), py(y + offsetY*factor));
      const ex = px(x + offsetX), ey = py(y + offsetY);
      ctx.lineWidth = 1.7; line(ex - 3, ey + 3, ex + 3, ey - 3); ctx.lineWidth = .8;
    }
    ctx.save(); ctx.translate((ax + bx) / 2, (ay + by) / 2); ctx.rotate(-Math.atan2(dy, dx));
    ctx.textAlign = 'center'; ctx.fillStyle = '#f1cd96'; ctx.font = '12px Consolas, monospace';
    ctx.fillText(String(Math.round(dist)), 0, -5); ctx.restore();
  }
  for (const label of layout.labels) {
    const x = px(label.x), y = py(label.y);
    ctx.fillStyle = '#e8eeeb'; ctx.textAlign = 'center';
    ctx.font = '600 ' + (w < 450 ? 13 : 16) + 'px "Microsoft YaHei", sans-serif';
    ctx.fillText(label.text, x, y - 2);
    ctx.fillStyle = '#a7bfbd'; ctx.font = '11px Consolas, monospace';
    ctx.fillText(layout.area.toFixed(2) + ' m²', x, y + 14);
  }
  // Model coordinate orientation remains fixed while dragging and zooming.
  const x = 24, y = h - 24;
  ctx.strokeStyle = '#b6c4c3'; ctx.lineWidth = 1.1;
  line(x, y, x + 20, y); line(x, y, x, y - 20);
  line(x, y - 20, x - 2, y - 15); line(x + 20, y, x + 15, y + 2);
  ctx.fillStyle = '#afc1c0'; ctx.font = '9px Consolas, monospace'; ctx.textAlign = 'left';
  ctx.fillText('X', x + 23, y + 3); ctx.fillText('Y', x - 3, y - 24);
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function icon(name) {
  const svg = document.createElementNS(svgNS, 'svg'), use = document.createElementNS(svgNS, 'use');
  svg.setAttribute('class', 'icon'); svg.setAttribute('aria-hidden', 'true'); use.setAttribute('href', '#i-' + name);
  svg.append(use); return svg;
}

function applyParams(params) {
  for (const key of Object.keys(limits)) fields.namedItem(key).value = params[key];
  fields.furniture.checked = params.furniture;
  setZoom(1, true);
  refreshPreview(true);
}

function jobRow(job) {
  const labels = {queued: '排队中', running: '正在绘制', done: '已生成', failed: '生成失败'};
  const row = element('div', 'history-row');
  const glyph = element('div', 'file-icon'); glyph.append(icon('plan'));
  const info = element('div', 'row-info');
  const date = new Date(job.created_at);
  const when = Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', {hour12: false});
  info.append(element('div', 'row-title', '起居室 · ' + job.params.length + ' × ' + job.params.width + ' mm'), element('div', 'row-note', when));
  const status = element('span', 'status ' + job.status, labels[job.status] || '状态待确认');
  if (job.status === 'done' && job.validation?.verified) {
    status.textContent = '已复核 · ' + job.validation.entityCount + ' 个实体';
    status.title = job.validation.validation || '图纸已由 AutoCAD 重新打开并核验';
  }
  const actions = element('div', 'row-actions');
  const reuse = element('button', 'quiet', job.status === 'failed' ? '载入参数重试' : '载入参数');
  reuse.type = 'button';
  reuse.addEventListener('click', () => {
    applyParams(job.params);
    location.hash = 'workspace';
    byId('workspace').scrollIntoView({block:'start'});
    lengthInput.focus({preventScroll:true});
  });
  actions.append(reuse);
  if (job.status === 'done' && job.download_url) {
    const a = element('a','small-action');
    a.href = job.download_url; a.download = '';
    a.append(icon('download'), document.createTextNode('下载 DWG')); actions.append(a);
  }
  row.append(glyph, info, status, actions);
  if (job.error) row.append(element('div', 'job-error', job.error));
  return row;
}

function showJobs(jobs) {
  const list = byId('jobs');
  if (!jobs.length) {
    const empty = element('div', 'empty'); empty.append(icon('history'), document.createTextNode('暂无出图记录，生成的 DWG 图纸会显示在这里。'));
    list.replaceChildren(empty);
  } else list.replaceChildren(...jobs.map(jobRow));
}

async function refreshJobs() {
  const version = ++jobsVersion;
  clearTimeout(jobsTimer);
  try {
    const {jobs} = await api('/api/jobs');
    if (version !== jobsVersion) return;
    showJobs(jobs);
    if (jobs.some(job => ['running','queued'].includes(job.status))) jobsTimer = setTimeout(refreshJobs, 1500);
  } catch (e) {
    if (version !== jobsVersion) return;
    byId('jobs').replaceChildren(element('div', 'empty', '读取记录失败，点击刷新可重试。'));
  }
}

form.addEventListener('input', () => refreshPreview());
form.addEventListener('submit', async event => {
  event.preventDefault();
  if (submitting || !previewReady) return;
  const params = formParams();
  if (validate(params)) return;
  submitting = true; updateSubmit();
  try {
    await api('/api/jobs', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(params)});
    setState('已提交，可在出图记录中查看进度。');
    await refreshJobs();
  } catch (e) {setState(e.message, true);}
  finally {submitting = false; updateSubmit();}
});

function setZoom(value, center = false) {
  zoom = Math.min(2, Math.max(.6, Math.round(value * 10) / 10));
  if (center || zoom <= 1) pan = {x:0, y:0};
  byId('zoomLabel').value = Math.round(zoom * 100) + '%';
  byId('zoomOut').disabled = zoom <= .6;
  byId('zoomIn').disabled = zoom >= 2;
  canvas.style.cursor = zoom > 1 ? 'grab' : '';
  canvas.style.touchAction = zoom > 1 ? 'none' : 'pan-y';
  draw();
}
byId('zoomOut').onclick = () => setZoom(zoom - .2);
byId('zoomIn').onclick = () => setZoom(zoom + .2);
byId('fit').onclick = () => setZoom(1, true);
byId('grid').onclick = () => {gridVisible = !gridVisible; byId('grid').setAttribute('aria-pressed', gridVisible); draw();};
byId('refresh').onclick = refreshJobs;
byId('reset').onclick = () => applyParams(defaults);
let drag;
canvas.addEventListener('pointerdown', e => {
  if (zoom <= 1) return;
  drag = {x:e.clientX, y:e.clientY, ox:pan.x, oy:pan.y};
  canvas.setPointerCapture(e.pointerId); canvas.style.cursor = 'grabbing';
});
canvas.addEventListener('pointermove', e => {
  if (!drag) return;
  pan = {x:drag.ox + e.clientX - drag.x, y:drag.oy + e.clientY - drag.y}; draw();
});
canvas.addEventListener('lostpointercapture', () => {drag = null; canvas.style.cursor = zoom > 1 ? 'grab' : '';});
function syncNav() {
  const tab = location.hash === '#history' ? 'history' : 'workspace';
  for (const a of document.querySelectorAll('[data-nav]')) {
    a.classList.toggle('active', a.dataset.nav === tab);
    if (a.dataset.nav === tab) a.setAttribute('aria-current','location'); else a.removeAttribute('aria-current');
  }
}
window.addEventListener('hashchange', syncNav);
new ResizeObserver(draw).observe(canvas);
api('/api/status').then(state => {
  localCadAvailable = state.cad_available;
  if (!localCadAvailable) setState('未检测到 AutoCAD 2025，仍可预览。', true);
  updateSubmit();
}).catch(() => {});
syncNav(); refreshPreview(true); refreshJobs();
