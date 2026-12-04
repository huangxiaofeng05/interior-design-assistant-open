const toggle = document.getElementById('accountToggle');
let session = null;
let dialog = null;
const node = (tag, text, cls) => {
  const item = document.createElement(tag);
  if (text) item.textContent = text;
  if (cls) item.className = cls;
  return item;
};
function goLogin() {
  location.replace('/login.html?next='+encodeURIComponent(location.pathname+location.hash));
}
function action(label, handler, cls = 'acct-btn') {
  const button = node('button',label,cls);
  button.type = 'button';button.addEventListener('click',handler);
  return button;
}
async function api(path, payload) {
  const options = {cache:'no-store',credentials:'same-origin'};
  if (payload !== undefined) {
    options.method = 'POST';
    options.body = JSON.stringify(payload);
    options.headers = {'Content-Type':'application/json'};
  }
  const res = await fetch('/api/auth/'+path,options);
  if (res.status === 401) {goLogin();throw Error('请重新登录。');}
  const result = await res.json();
  if (!res.ok) throw Error(result.error || '操作未完成，请重试。');
  return result;
}
async function refreshSession() {
  const latest = await api('me');
  if (!latest.user) {goLogin();return false;}
  if (session && session.user.id !== latest.user.id) {
    location.replace('/');return false;
  }
  session = latest;
  toggle.replaceChildren(node('span',session.user.username,'account-name'));
  toggle.title = '账号 · ' + session.user.username;
  toggle.setAttribute('aria-label',toggle.title);
  return true;
}
function linkBox(label,url,report) {
  const box = node('div','','access-link');
  const input = node('input');input.readOnly = true;input.value = url;
  input.setAttribute('aria-label',label);
  input.addEventListener('focus',()=>input.select());
  box.append(input, action('复制',async () => {
    try {
      if (!navigator.clipboard) throw Error();
      await navigator.clipboard.writeText(url);report('已复制'+label+'。');
    } catch {
      input.focus();input.select();
      let copied = false;
      try {copied = document.execCommand('copy');} catch {}
      report(copied ? '已复制'+label+'。' : '地址已选中，请手动复制。');
    }
  }));
  return box;
}
function stamp(value) {
  const date = new Date(value);
  return Number.isFinite(date.valueOf()) ? date.toLocaleString('zh-CN',{hour12:false}) : '';
}
function safeAddress(raw) {
  if (!raw) return null;
  try {
    const url = new URL(raw, location.origin);
    return ['http:','https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch {return null;}
}
async function showAccount() {
  if (dialog) return;
  dialog = node('dialog','','account-panel');
  const panel = dialog;
  const head = node('div','','account-head');
  const title = node('h2','工作室账号');title.id = 'acctTitle';
  panel.setAttribute('aria-labelledby',title.id);
  const close = action('×',()=>panel.close(),'');close.setAttribute('aria-label','关闭账号面板');
  head.append(title,close);
  const body = node('div','','account-body');
  const messages = node('p','','account-messages');messages.setAttribute('role','status');
  const report = (msg,error=false) => {messages.textContent=msg;messages.classList.toggle('error',error);};
  const bottom = node('div','','account-bottom');
  const logout = action('退出登录',async () => {
    logout.disabled=true;
    try {
      await api('logout',{});
      try {localStorage.removeItem('studioProject');localStorage.setItem('studio-auth-change',String(Date.now()));} catch {}
      location.replace('/login.html');
    } catch(e) {report(e.message,true);logout.disabled=false;}
  });
  bottom.append(messages,logout);
  panel.append(head,body,bottom);
  document.body.append(panel);
  panel.addEventListener('close',()=>{panel.remove();dialog=null;});
  panel.showModal();
  try {
    if (!await refreshSession()) return;
    const {user,lan_url,certificate_url} = session;
    const admin = user.role === 'admin';
    body.append(node('h3',user.username),node('p',admin?'工作室管理员':'工作室成员','account-help'));
    const url = safeAddress(lan_url);
    body.append(node('h3','分享团队网址'));
    if (url) {
      body.append(node('p','把此地址发给同一办公网络的同事。首次使用可直接在网页注册，已有账号的同事可直接登录。','account-help'),
        linkBox('团队网址',url,report));
    } else {
      body.append(node('p','暂时没有可分享的内网地址。请在工作站连接办公网络后重新启动工作台。','account-help'));
    }
    const cert = safeAddress(certificate_url);
    if (cert) {
      const note = node('p','','account-help');
      const anchor = node('a','下载工作室证书');anchor.href=cert;anchor.download='';
      note.append(anchor,'。同事首次接入时，请通过可信渠道提供证书和核对方法，再访问团队网址。');
      body.append(note);
    } else if (url && !admin) {
      body.append(node('p','首次连接的设备可向工作站维护人员领取 HTTPS 证书并核对指纹。','account-help'));
    }
    if (!admin) return;
    const inviteList = node('details');
    inviteList.append(node('summary','历史邀请记录'));
    const rows = node('div');inviteList.append(rows);
    async function populateInvites() {
      const result = await api('invites');
      const labels = {open:'待使用',used:'已使用',expired:'已到期',revoked:'已撤销'};
      rows.replaceChildren();
      for (const record of result.invites || []) {
        const row = node('div','','invite-row');
        const meta = node('span',labels[record.state] || '邀请');
        meta.append(node('small',stamp(record.created_at)+' 创建 · '+stamp(record.expires_at)+' 到期'));
        row.append(meta);
        if (record.state==='open') {
          const revoke = action('撤销',async () => {
            revoke.disabled=true;
            try {
              await api('revoke',{id:record.id});
              report('邀请已撤销。');
              await populateInvites();
            } catch(e) {report(e.message,true);revoke.disabled=false;}
          });
          row.append(revoke);
        }
        rows.append(row);
      }
      if (!rows.children.length) rows.append(node('p','尚无邀请记录。','account-help'));
    }
    inviteList.addEventListener('toggle',()=>{if(inviteList.open) populateInvites().catch(e=>report(e.message,true));});
    const team = node('details');
    team.append(node('summary','团队成员'));
    const members = node('div');team.append(members);
    async function populateMembers() {
      const result = await api('members');
      members.replaceChildren();
      for (const person of result.members || []) {
        if (person.role !== 'member') continue;
        const disabled = person.disabled || person.status === 'disabled';
        const row = node('div','','invite-row'), label = node('span',person.username);
        label.append(node('small',disabled ? '已停用' : '工作室成员'));
        row.append(label);
        if (!disabled) {
          const disable = action('停用账号',async () => {
            if (!confirm('停用「'+person.username+'」的账号？对方将退出所有设备，已有项目会保留。')) return;
            disable.disabled=true;
            try {await api('disable',{id:person.id});await populateMembers();report('已停用该成员。');}
            catch(e) {report(e.message,true);disable.disabled=false;}
          });
          row.append(disable);
        }
        members.append(row);
      }
      if (!members.children.length) members.append(node('p','还没有同事加入。','account-help'));
    }
    team.addEventListener('toggle',()=>{if(team.open) populateMembers().catch(e=>report(e.message,true));});
    body.append(team,inviteList);
  } catch(e) {report(e.message,true);}
}
toggle.addEventListener('click',showAccount);
refreshSession().catch(()=>{toggle.textContent='账号';});
window.addEventListener('storage',event => {if (event.key==='studio-auth-change') location.replace('/');});
window.addEventListener('pageshow',event => {if (event.persisted) refreshSession().catch(()=>goLogin());});
