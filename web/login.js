const $ = id => document.getElementById(id);
const form = $('authForm');
const local = ['127.0.0.1','localhost','[::1]'].includes(location.hostname);
let mode, token, session;
let submitting = false;
function nextPage() {
  const link = new URL(location.href);
  const raw = link.searchParams.get('next') || '/';
  try {
    const next = new URL(raw, location.origin);
    if (next.origin !== location.origin || !['/','/index.html','/demo.html'].includes(next.pathname)) return '/';
    const hash = next.hash || link.hash;
    return next.pathname + (/^#(?:project=[0-9a-f]{32}|workspace|history)$/.test(hash) ? hash : '');
  } catch {return '/';}
}
function report(message) {
  $('authError').textContent = message;
  $('authError').hidden = !message;
}

function accountLink(view) {
  const url = new URL('/login.html',location.origin);
  const next = nextPage();
  if (next !== '/') url.searchParams.set('next',next);
  url.hash = view;
  return url.pathname + url.search + url.hash;
}

function noteLink(text, href) {
  const a = document.createElement('a');
  a.textContent = text;
  a.href = href;
  $('authNote').replaceChildren(a);
  $('authNote').hidden = false;
}

const copy = {
  login:['登录工作室','登录后可继续自己的设计项目并下载图纸。','登录'],
  register:['创建工作室账号','设置账号和密码，注册后即可开始自己的设计项目。','注册并进入工作室'],
  invite:['加入室内设计助理','设置账号和密码，使用这份邀请加入工作室。','接受邀请并加入'],
  setup:['设置工作室管理员','设置主机管理员的登录账号和密码，以便管理工作室成员。','创建管理员账号']
};

function render() {
  const fragment = new URLSearchParams(location.hash.slice(1));
  const view = fragment.has('setup') ? 'setup' : fragment.has('invite') ? 'invite' :
    fragment.has('register') ? 'register' : 'login';
  if (mode && mode !== view) {
    form.elements.password.value = '';
    form.elements.confirmation.value = '';
  }
  mode = view;
  token = fragment.get(mode);
  report('');
  const special = mode === 'setup' || mode === 'invite';
  const register = mode !== 'login';
  $('authModes').hidden = special;
  for (const [element, name] of [[$('loginMode'),'login'],[$('registerMode'),'register']]) {
    element.href = accountLink(name);
    if (mode === name) element.setAttribute('aria-current','page');
    else element.removeAttribute('aria-current');
  }
  const [title,description,submitLabel] = copy[mode];
  $('authTitle').textContent = title;
  document.title = title + ' · 室内设计助理';
  $('authCopy').textContent = description;
  $('authSubmit').textContent = submitLabel;
  $('confirmField').hidden = !register;
  form.elements.confirmation.required = register;
  form.elements.confirmation.disabled = !register;
  form.elements.password.minLength = register ? 8 : 1;
  form.elements.password.autocomplete = register ? 'new-password' : 'current-password';
  $('authNote').textContent = register ? '账号可使用中文、字母或数字。密码至少 8 个字符。' : '';
  $('authNote').hidden = !register;
  form.hidden = false;
  if (session?.user) {
    if (!register) {location.replace(nextPage());return;}
    form.hidden = true;
    $('authCopy').textContent = '你已登录工作室。如需创建另一个账号，请先退出当前账号。';
    noteLink('返回工作室',nextPage());
  } else if (mode === 'setup' && (!local || session?.setup_required === false)) {
    form.hidden = true;
    $('authCopy').textContent = local ? '工作室已完成管理员设置。' : '请在绘图工作站本机完成管理员设置。';
    noteLink('前往登录或注册',accountLink('login'));
  } else if (special && !token) {
    form.hidden = true;
    $('authCopy').textContent = mode === 'setup' ? '管理员设置链接不完整，请在主机上运行「设置工作台管理员.cmd」。' : '邀请链接不完整，你也可以直接注册工作室账号。';
    noteLink('前往注册',accountLink('register'));
  }
}

async function load() {
  try {
    const resp = await fetch('/api/auth/me', {cache:'no-store'});
    if (!resp.ok) throw Error('无法读取工作室账号状态，请刷新重试。');
    session = await resp.json();
    render();
  } catch (error) { report(error.message); }
}
form.addEventListener('submit', async event => {
  event.preventDefault();
  const submit = $('authSubmit');
  if (submitting || form.hidden) return;
  const username = form.elements.username.value.trim();
  const password = form.elements.password.value;
  if (!username) {report('请输入账号。');return;}
  const register = mode !== 'login';
  if (register && password !== form.elements.confirmation.value) {
    report('两次输入的密码不同。');
    return;
  }
  submitting = submit.disabled = true;
  report('');
  try {
    const body = {username,password};
    if (mode === 'invite' || mode === 'setup') body.token = token;
    const resp = await fetch('/api/auth/' + (register ? 'register' : 'login'), {
      method:'POST',credentials:'same-origin', headers:{'Content-Type':'application/json'},
      body:JSON.stringify(body)
    });
    const data = await resp.json();
    if (!resp.ok) {
      if (mode === 'invite') noteLink('直接注册工作室账号',accountLink('register'));
      throw Error(data.error || '身份验证未完成，请重试。');
    }
    try {localStorage.removeItem('studioProject');localStorage.setItem('studio-auth-change',String(Date.now()));} catch {}
    location.replace(nextPage());
  } catch (error) { report(error.message); submitting = submit.disabled = false; }
});
window.addEventListener('hashchange',render);
render();
load();

// Cross-section of a small studio. The canvas scales with the two-column layout.
const canvas = $('accessDrawing');
function draw() {
  const {width:w,height:h} = canvas.getBoundingClientRect();
  if (!w || !h) return;
  const dpr = Math.min(devicePixelRatio || 1,2);
  canvas.width = Math.round(w*dpr);canvas.height = Math.round(h*dpr);
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr,dpr);ctx.fillStyle='#1d3240';ctx.fillRect(0,0,w,h);
  const mobile = h < 290;
  const scale = Math.min((w-40)/440,(h-30)/(mobile?190:350));
  ctx.translate(w/2,h/2);ctx.scale(scale,scale);
  ctx.lineWidth=.6;ctx.strokeStyle='#35505a';
  for(let x=-Math.ceil(w/scale/40)*20;x<=w/scale/2;x+=20){ctx.beginPath();ctx.moveTo(x,-h/scale/2);ctx.lineTo(x,h/scale/2);ctx.stroke();}
  for(let y=-Math.ceil(h/scale/40)*20;y<=h/scale/2;y+=20){ctx.beginPath();ctx.moveTo(-w/scale/2,y);ctx.lineTo(w/scale/2,y);ctx.stroke();}
  const wall = segment => {ctx.beginPath();ctx.moveTo(...segment[0]);for(const pt of segment.slice(1))ctx.lineTo(...pt);ctx.stroke();};
  ctx.translate(0,mobile?26:7);
  ctx.strokeStyle='#c1d1c9';ctx.lineWidth=6;ctx.lineJoin='miter';
  wall([[-112,98],[-175,98],[-175,-104],[167,-104],[167,98],[-67,98]]);
  ctx.lineWidth=3;wall([[35,-104],[35,-13]]);wall([[35,23],[35,98]]);
  ctx.lineWidth=1.4;ctx.strokeStyle='#96bcaf';
  ctx.strokeRect(-143,-80,88,39);ctx.strokeRect(-141,-77,84,8);
  ctx.strokeRect(-134,-14,68,27);ctx.strokeRect(64,-25,72,48);
  for (const x of [73,108]) {ctx.strokeRect(x,-40,17,12);ctx.strokeRect(x,26,17,12);}
  ctx.strokeStyle='#e0b878';wall([[-112,98],[-112,53]]);
  ctx.beginPath();ctx.arc(-112,98,45,-Math.PI/2,0);ctx.stroke();
  ctx.lineWidth=.85;wall([[-175,-118],[-175,-140]]);wall([[167,-118],[167,-140]]);wall([[-179,-132],[171,-132]]);
  ctx.textAlign='center';ctx.font='12px Consolas, monospace';ctx.fillStyle='#e5c99c';ctx.fillText('8 400',-4,-140);
  if (!mobile) {ctx.textAlign='left';ctx.font='11px Consolas, monospace';ctx.fillStyle='#9cafb1';ctx.fillText('1 : 100',-175,140);}
}
new ResizeObserver(draw).observe(canvas);
