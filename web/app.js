/* 万镜 Agent · 本地版 — single-file vanilla JS front-end */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const S = {
  meta: null, pid: null, proj: null, rev: -1, tab: null, userTab: false, panelSig: '', chatSig: '',
  scriptEdit: false, poll: null, lastPid: localStorage.getItem('lastPid') || '',
  draft: { text: '', mode: 'create', skill: '', atts: [], files: [] },
  homeCat: '全部',
};
const SHOT_SIZES = ['大远景','远景','全景','中景','近景','特写','大特写'];
const ANGLES = ['平视','俯视','仰视','鸟瞰','过肩','主观视角','荷兰角'];
const MOVES = ['固定','缓慢推进','拉远','左摇','右摇','跟拍','环绕','升降','手持'];
const TRANS = ['切','淡入','淡出','叠化'];
const MODES = [['create','✦ 创作'],['video','▶ 视频'],['image','▣ 图片'],['music','♪ 音乐']];
// Homepage covers are static assets keyed by skill id (spec §3); a missing one shows a neutral fallback.

async function api(method, url, body, isForm) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) opt.body = body;
    else { opt.body = JSON.stringify(body); opt.headers['Content-Type'] = 'application/json'; }
  }
  const r = await fetch(url, opt);
  let data = null;
  try { data = await r.json(); } catch { data = null; }
  if (!r.ok) throw new Error((data && data.detail) || `HTTP ${r.status}`);
  return data;
}
function toast(msg, ms = 2600) {
  const t = document.createElement('div'); t.className = 'toast'; t.textContent = msg;
  document.body.appendChild(t); setTimeout(() => t.remove(), ms);
}
function lightbox(src, video) {
  const d = document.createElement('div'); d.className = 'lightbox';
  d.innerHTML = video ? `<video src="${src}" controls autoplay></video>` : `<img src="${src}">`;
  d.onclick = e => { if (e.target === d || !video) d.remove(); };
  document.body.appendChild(d);
}
const F = (rel, pid = S.pid) => rel ? `/files/${pid}/${rel.split('/').map(encodeURIComponent).join('/')}` : '';
function pickFiles(accept, multiple = true) {
  return new Promise(res => {
    const inp = $('#filepick'); inp.value = ''; inp.accept = accept || ''; inp.multiple = multiple;
    inp.onchange = () => res([...inp.files]); inp.click();
  });
}
// minimal, safe markdown for agent replies: **bold**, `code`, # headings, - / 1. lists
function md(text) {
  const inline = t => esc(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>');
  const out = []; let list = null;
  for (const raw of String(text || '').split('\n')) {
    const line = raw.trimEnd();
    const li = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (li) { if (!list) { list = []; } list.push(`<li>${inline(li[1])}</li>`); continue; }
    if (list) { out.push(`<ul>${list.join('')}</ul>`); list = null; }
    const h = line.match(/^#{1,4}\s+(.*)$/);
    if (h) out.push(`<div class="mdh">${inline(h[1])}</div>`);
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  if (list) out.push(`<ul>${list.join('')}</ul>`);
  return out.join('');
}
function ago(ts) { const d = (Date.now() / 1000 - ts); if (d < 60) return '刚刚'; if (d < 3600) return Math.floor(d / 60) + ' 分钟前'; if (d < 86400) return Math.floor(d / 3600) + ' 小时前'; return new Date(ts * 1000).toLocaleDateString(); }

// ============================================================ router
async function boot() {
  S.meta = await api('GET', '/api/meta');
  renderFoot();
  window.addEventListener('hashchange', route);
  route();
}
function renderFoot() {
  const st = S.meta.settings;
  $('#foot').innerHTML = `生成模式<br><span class="mode">${st._media_effective === 'real' ? '🟢 真实模型（百炼）' : '🟡 模拟模式'}</span>
    <br><span style="display:inline-block;margin-top:6px">${st._llm_ready ? '大模型已配置' : '<a href="#/settings" style="color:var(--warn)">⚠ 未配置大模型 Key</a>'}</span>`;
}
function route() {
  const h = location.hash.replace(/^#\/?/, '') || 'home';
  const [r, arg] = h.split('/');
  $$('#nav a').forEach(a => a.classList.toggle('on', a.dataset.r === r));
  clearInterval(S.poll); S.poll = null;
  if (r !== 'agent') { S.pid = null; }
  if (r === 'home') return renderHome();
  if (r === 'agent') {
    const pid = arg || S.lastPid;
    if (!pid) return renderHome();
    if (!arg) { location.hash = `#/agent/${pid}`; return; }
    return openWorkspace(pid);
  }
  if (r === 'projects') return renderProjects();
  if (r === 'assets') return renderAssets();
  if (r === 'settings') return renderSettings();
  renderHome();
}

// ============================================================ composer (shared)
function composerHTML(big) {
  const d = S.draft;
  const skill = S.meta.skills.find(s => s.id === d.skill);
  const st = S.meta.styles;
  const home = big;
  return `<div class="composer ${big ? 'big' : ''}" id="composer">
    <div class="modes">${MODES.map(([k, v]) => `<button data-mode="${k}" class="${d.mode === k ? 'on' : ''}">${v}</button>`).join('')}</div>
    <div class="attach" id="attachList">${attachHTML()}</div>
    <textarea id="cin" placeholder="${d.mode === 'music' ? '上传一段音乐作为配乐，或描述你想要的视频' : '使用 “/” 调用技能，例如 “/短剧创作”。或者输入创意、粘贴剧本、上传商品图……'}">${esc(d.text)}</textarea>
    <div class="crow">
      <button class="iconbtn" id="cup" title="上传图片 / 剧本txt / 音乐">＋</button>
      ${skill ? `<span class="pill on">/${esc(skill.name)} <a id="cskillx" style="cursor:pointer">✕</a></span>` : ''}
      ${home ? `<select id="caspect" title="画幅"><option value="">画幅 自动</option>${['16:9','9:16','1:1'].map(a => `<option ${d.aspect === a ? 'selected' : ''}>${a}</option>`).join('')}</select>
      <select id="cdur" title="时长"><option value="">时长 自动</option>${[15,30,45,60,90,120].map(a => `<option value="${a}" ${+d.duration === a ? 'selected' : ''}>${a} 秒</option>`).join('')}</select>
      <select id="cstyle" title="风格"><option value="">风格 自动</option>${st.map(s => `<option value="${s.id}" ${d.style === s.id ? 'selected' : ''}>${esc(s.name_zh)}</option>`).join('')}</select>` : ''}
      <span class="pill" title="在设置里切换模型">⚙ 自动模型</span>
      ${!home && S.proj && S.proj.running ? `<button class="stop" id="cstop">■ 停止</button>` : `<button class="send" id="csend" title="发送 (Ctrl+Enter)">➤</button>`}
    </div>
  </div>`;
}
function attachHTML() {
  return S.draft.atts.map((a, i) => `<span class="a">${a.kind === 'image' ? `<img src="${a.preview || F(a.path)}">` : a.kind === 'audio' ? '♪' : '📄'}
    ${esc(a.name)}<button data-rm="${i}">✕</button></span>`).join('');
}
function bindComposer(onSend) {
  const root = $('#composer'); if (!root) return;
  const ta = $('#cin', root);
  ta.oninput = () => { S.draft.text = ta.value; skillMenu(ta); };
  ta.onkeydown = e => {
    const menu = $('.skillmenu', root);
    if (menu && (e.key === 'Enter' || e.key === 'Tab')) { e.preventDefault(); const a = $('.act', menu) || $('div', menu); a && a.click(); return; }
    if (menu && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
      e.preventDefault(); const items = $$('div', menu); let i = items.findIndex(x => x.classList.contains('act'));
      items.forEach(x => x.classList.remove('act')); i = (i + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length; items[i].classList.add('act'); return;
    }
    if (e.key === 'Escape' && menu) { menu.remove(); return; }
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey || !e.shiftKey) && !e.isComposing) { e.preventDefault(); onSend(); }
  };
  $$('[data-mode]', root).forEach(b => b.onclick = () => { S.draft.mode = b.dataset.mode; rerenderComposer(onSend); });
  $('#csend', root) && ($('#csend', root).onclick = onSend);
  $('#cstop', root) && ($('#cstop', root).onclick = () => api('POST', `/api/projects/${S.pid}/cancel`).then(() => toast('正在停止…')));
  $('#cskillx', root) && ($('#cskillx', root).onclick = () => { S.draft.skill = ''; rerenderComposer(onSend); });
  $('#caspect', root) && ($('#caspect', root).onchange = e => S.draft.aspect = e.target.value);
  $('#cdur', root) && ($('#cdur', root).onchange = e => S.draft.duration = e.target.value);
  $('#cstyle', root) && ($('#cstyle', root).onchange = e => S.draft.style = e.target.value);
  $('#cup', root).onclick = async () => {
    const files = await pickFiles('image/*,.txt,.md,audio/*');
    for (const f of files) {
      const kind = f.type.startsWith('image') ? 'image' : f.type.startsWith('audio') ? 'audio' : 'text';
      if (S.pid) {
        const fd = new FormData(); fd.append('file', f);
        try { const it = await api('POST', `/api/projects/${S.pid}/upload`, fd, true); S.draft.atts.push(it); } catch (e) { toast(e.message); }
      } else {
        S.draft.atts.push({ name: f.name, kind, preview: kind === 'image' ? URL.createObjectURL(f) : '', file: f });
      }
    }
    $('#attachList').innerHTML = attachHTML(); bindAttachRm(onSend);
  };
  bindAttachRm(onSend);
}
function bindAttachRm(onSend) { $$('#attachList [data-rm]').forEach(b => b.onclick = () => { S.draft.atts.splice(+b.dataset.rm, 1); $('#attachList').innerHTML = attachHTML(); bindAttachRm(onSend); }); }
function rerenderComposer(onSend) { const c = $('#composer'); if (!c) return; c.outerHTML = composerHTML(!S.pid); bindComposer(onSend); }
function skillMenu(ta) {
  const root = $('#composer'); $('.skillmenu', root)?.remove();
  const m = ta.value.match(/(^|\s)\/([^\s/]*)$/); if (!m) return;
  const q = m[2];
  const list = S.meta.skills.filter(s => !q || s.name.includes(q) || s.id.includes(q));
  if (!list.length) return;
  const menu = document.createElement('div'); menu.className = 'skillmenu';
  menu.innerHTML = list.map((s, i) => `<div data-sk="${s.id}" class="${i === 0 ? 'act' : ''}"><span>/${esc(s.name)}</span><small>${esc(s.tagline)}</small></div>`).join('');
  root.appendChild(menu);
  $$('[data-sk]', menu).forEach(d => d.onclick = () => {
    S.draft.skill = d.dataset.sk; S.draft.text = ta.value.replace(/(^|\s)\/[^\s/]*$/, '$1').trimStart();
    applySkillDefaults(S.draft.skill);
    rerenderComposer(S.pid ? sendWorkspace : sendHome); $('#cin').focus();
  });
}
function applySkillDefaults(id) {
  const s = S.meta.skills.find(x => x.id === id); if (!s || S.pid) return;
  S.draft.aspect = s.defaults.aspect; S.draft.duration = s.defaults.target_duration; S.draft.style = s.defaults.style_id;
}

// ============================================================ home
async function renderHome() {
  const cats = ['全部', ...new Set(S.meta.skills.map(s => s.category))];
  const skills = S.meta.skills.filter(s => S.homeCat === '全部' || s.category === S.homeCat);
  $('#main').innerHTML = `<div class="home">
    <div class="hero"><h1>你想创作什么，告诉 <b>Agent</b></h1><div class="orb"></div></div>
    ${composerHTML(true)}
    <div class="chips">${S.meta.skills.slice(0, 5).map(s => `<span class="pill" data-skill="${s.id}">/ ${esc(s.name)}</span>`).join('')}
      <span class="pill" id="moreSkills">更多技能 ›</span></div>
    <div class="tabs">${cats.map(c => `<button class="${c === S.homeCat ? 'on' : ''}" data-cat="${esc(c)}">${esc(c)}</button>`).join('')}</div>
    <div class="tgrid">${skills.map((s, i) => `<div class="tcard" data-tpl="${s.id}" data-skill-id="${s.id}"><div class="cov ${s.cover ? '' : 'nocover'}">
        ${s.cover ? `<img src="${esc(s.cover)}" alt="${esc(s.cover_alt || s.name + '封面')}" ${i < 3 ? 'fetchpriority="high"' : 'loading="lazy"'} decoding="async" onerror="this.parentNode.classList.add('nocover');this.remove()">` : ''}
        <span class="cname">${esc(s.name)}</span></div>
      <div class="meta"><b>${esc(s.tagline)}</b><span>例：${esc(s.example)}</span></div></div>`).join('')}</div>
    <h3 class="sec">最近项目</h3><div class="pgrid" id="recent"></div>
  </div>`;
  bindComposer(sendHome);
  $$('[data-skill]').forEach(p => p.onclick = () => { S.draft.skill = p.dataset.skill; applySkillDefaults(p.dataset.skill); renderHome(); });
  $('#moreSkills').onclick = () => { const ta = $('#cin'); ta.value = '/'; S.draft.text = '/'; ta.focus(); skillMenu(ta); };
  $$('[data-cat]').forEach(b => b.onclick = () => { S.homeCat = b.dataset.cat; renderHome(); });
  $$('[data-tpl]').forEach(c => c.onclick = () => {
    const s = S.meta.skills.find(x => x.id === c.dataset.tpl); S.draft.skill = s.id; S.draft.text = s.example; applySkillDefaults(s.id); renderHome(); $('#cin').focus();
  });
  const list = await api('GET', '/api/projects');
  $('#recent').innerHTML = list.slice(0, 8).map(projCard).join('') || '<div class="stat">还没有项目，从上面开始创作吧。</div>';
  bindProjCards();
}
function projCard(p) {
  return `<div class="pcard" data-open="${p.id}"><div class="th" style="background-image:url('${p.cover ? F(p.cover, p.id) : ''}')"></div>
    <div class="t">${esc(p.title || '未命名')}<small>${p.shots} 个镜头 · ${p.has_video ? '已出片' : '制作中'} · ${ago(p.updated_at)}</small></div>
    <button class="del" data-delp="${p.id}">删除</button></div>`;
}
function bindProjCards() {
  $$('[data-open]').forEach(c => c.onclick = e => { if (e.target.dataset.delp) return; location.hash = `#/agent/${c.dataset.open}`; });
  $$('[data-delp]').forEach(b => b.onclick = async () => { if (!confirm('删除这个项目及其所有素材？')) return; await api('DELETE', `/api/projects/${b.dataset.delp}`); route(); });
}
async function sendHome() {
  const d = S.draft;
  const text = d.text.trim();
  if (!text && !d.atts.length) return toast('先说说你想做什么吧');
  if (!S.meta.settings._llm_ready) { toast('请先在「设置」里填写 API Key'); location.hash = '#/settings'; return; }
  const body = { brief: text, skill: d.skill };
  if (d.aspect) body.aspect = d.aspect;
  if (d.duration) body.target_duration = +d.duration;
  if (d.style) body.style_id = d.style;
  const { id } = await api('POST', '/api/projects', body);
  const paths = [];
  for (const a of d.atts) {
    if (!a.file) continue;
    const fd = new FormData(); fd.append('file', a.file);
    const it = await api('POST', `/api/projects/${id}/upload`, fd, true); paths.push(it.path);
  }
  await api('POST', `/api/projects/${id}/chat`, { text, mode: d.mode, skill: d.skill, attachments: paths });
  S.draft = { text: '', mode: 'create', skill: '', atts: [], files: [] };
  location.hash = `#/agent/${id}`;
}

// ============================================================ workspace
async function openWorkspace(pid) {
  S.pid = pid; S.rev = -1; S.panelSig = ''; S.chatSig = ''; S.tab = null; S.userTab = false; S.scriptEdit = false;
  localStorage.setItem('lastPid', pid); S.lastPid = pid;
  S.draft.atts = []; S.draft.text = '';
  try { S.proj = await api('GET', `/api/projects/${pid}`); } catch { toast('项目不存在'); location.hash = '#/home'; return; }
  S.rev = S.proj.rev;
  $('#main').innerHTML = `<div class="ws">
    <section class="chatcol">
      <div class="chathead"><input id="ptitle" value="${esc(S.proj.title)}"><span class="tag" id="mmode"></span></div>
      <div class="msgs" id="msgs"></div>
      <div class="quick" id="quick"></div>
      <div id="compWrap"></div>
    </section>
    <section class="panel">
      <div class="ptabs" id="ptabs"></div>
      <div class="pbody" id="pbody"></div>
    </section></div>`;
  $('#ptitle').onchange = e => api('PATCH', `/api/projects/${pid}/settings`, { title: e.target.value });
  $('#compWrap').innerHTML = composerHTML(false); bindComposer(sendWorkspace);
  renderAll(true);
  bindPanel();
  S.poll = setInterval(poll, 1200);
}
async function poll() {
  if (!S.pid) return;
  try {
    const r = await api('GET', `/api/projects/${S.pid}?rev=${S.rev}`);
    if (r.unchanged) return;
    const wasRunning = S.proj && S.proj.running;
    S.proj = r; S.rev = r.rev;
    renderAll(wasRunning !== r.running);
    if (wasRunning && !r.running) { S.meta = await api('GET', '/api/meta'); renderFoot(); }
  } catch (e) { /* server restarting */ }
}
function autoTab() {
  const p = S.proj;
  if (p.output && p.output.video && !p.output.stale) return 'film';
  if (p.shots.length) return 'storyboard';
  if (p.anchors.length) return 'anchors';
  if (p.script) return 'script';
  if (p.quick && p.quick.length) return 'film';
  return 'script';
}
function renderAll(composerToo) {
  const p = S.proj;
  $('#mmode').textContent = p.media_mode === 'real' ? '真实模型' : '模拟模式';
  $('#mmode').className = 'tag ' + (p.media_mode === 'real' ? 'ok' : 'warn');
  if (!S.userTab || !S.tab) S.tab = autoTab();
  renderChat();
  renderTabs();
  renderPanel();
  if (composerToo) { $('#compWrap').innerHTML = composerHTML(false); bindComposer(sendWorkspace); }
}
async function sendWorkspace() {
  const d = S.draft; const text = d.text.trim();
  if (!text && !d.atts.length) return;
  try {
    await api('POST', `/api/projects/${S.pid}/chat`, { text, mode: d.mode, skill: d.skill, attachments: d.atts.map(a => a.path) });
    S.draft.text = ''; S.draft.atts = []; S.userTab = false;
    S.proj.running = true; $('#compWrap').innerHTML = composerHTML(false); bindComposer(sendWorkspace);
    poll();
  } catch (e) { toast(e.message); }
}

// ------------------------------------------------------------ chat
const TOOL_ICON = { running: '', done: '✓', failed: '!', cancelled: '–' };
function summarize(e) {
  const r = e.result || {};
  if (r.error) return `<div class="res e">${esc(r.error)}</div>`;
  let s = '';
  switch (e.name) {
    case 'write_script': s = `《${r.title || ''}》${r.logline ? ' · ' + r.logline : ''}\n${r.scenes} 场 · ${r.lines} 行${r.style ? ' · 风格：' + r.style : ''}`; break;
    case 'design_anchors': s = (r.anchors || []).map(a => `${a.type === 'character' ? '👤' : a.type === 'scene' ? '🏞' : '🎁'} ${a.name}`).join('  '); break;
    case 'plan_storyboard': s = `${r.shots} 个镜头 · 共 ${r.total_duration}s`; break;
    case 'assemble_film': s = `成片 ${r.duration}s · ${r.shots} 镜（${r.real_video_shots} 镜为模型生成视频）`; break;
    case 'run_production': {
      const f = r.film; s = [r.anchors && `设定图 ${r.anchors.rendered}`, r.storyboard && `分镜 ${r.storyboard.shots} 镜`, r.keyframes && `首帧 ${r.keyframes.rendered}`,
        r.videos && `视频 ${r.videos.rendered}`, f && `成片 ${f.duration}s`].filter(Boolean).join(' · ');
      const errs = Object.values(r).flatMap(x => (x && x.errors) || []); if (errs.length) s += `\n⚠ ${errs.slice(0, 2).join('\n⚠ ')}`; break;
    }
    case 'quick_image': return `<div class="thumbs"><img src="${F(r.image)}" onclick="lightbox(this.src)"></div>`;
    case 'quick_video': return `<div class="thumbs"><video src="${F(r.video)}" controls></video></div>`;
    default:
      if (r.rendered !== undefined) s = `完成 ${r.rendered}${r.failed ? `，失败 ${r.failed}` : ''}${r.mode === 'mock' ? '（模拟）' : ''}` + (r.errors && r.errors.length ? `\n⚠ ${r.errors.join('\n⚠ ')}` : '');
      else if (r.lines !== undefined) s = `配音 ${r.lines} 条${r.failed ? `，失败 ${r.failed}` : ''}`;
      else if (r.video) s = `成片 ${r.duration}s`;
  }
  return s ? `<div class="res">${esc(s)}</div>` : '';
}
function renderChat() {
  const p = S.proj;
  const sig = JSON.stringify(p.chat) + p.running;
  if (sig === S.chatSig) return; S.chatSig = sig;
  const box = $('#msgs'); const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
  const html = p.chat.map(e => {
    if (e.role === 'user') {
      const sk = S.meta.skills.find(s => s.id === e.skill);
      return `<div class="msg user"><div><div class="who" style="text-align:right">${[sk ? '/' + esc(sk.name) : '', e.mode && e.mode !== 'create' ? MODES.find(m => m[0] === e.mode)[1] : ''].filter(Boolean).join(' · ')}</div>
        <div class="bubble">${esc(e.text)}${(e.attachments || []).map(a => a.kind === 'image' ? `<br><img src="${F(a.path)}" style="max-height:90px;border-radius:8px;margin-top:6px">` : `<br>📎 ${esc(a.name)}`).join('')}</div></div></div>`;
    }
    if (e.role === 'assistant') return `<div class="msg assistant"><div><div class="who">万镜 Agent</div><div class="bubble md ${e.error ? 'err' : ''}">${md(e.text)}</div></div></div>`;
    const pr = e.progress; const pct = pr && pr.total ? Math.round(pr.done / pr.total * 100) : 0;
    const el = e.elapsed !== undefined ? `${e.elapsed}s` : (e.status === 'running' ? `${Math.round(Date.now() / 1000 - e.started)}s` : '');
    return `<div class="tool"><div class="h"><span class="st ${e.status}">${TOOL_ICON[e.status] || ''}</span><b>${esc(e.label)}</b><span class="el">${el}</span></div>
      ${e.status === 'running' && pr ? `<div class="bar"><i style="width:${pct}%"></i></div><div class="res">${esc(pr.label)} ${pr.done}/${pr.total}</div>` : ''}
      ${e.status !== 'running' ? summarize(e) : ''}</div>`;
  }).join('');
  box.innerHTML = html || `<div class="empty"><b>告诉 Agent 你想做什么</b>例如：做一个 60 秒的国风短剧，雨夜狐仙借伞</div>`;
  if (p.running) box.innerHTML += `<div class="tool"><div class="h"><span class="st running"></span>Agent 思考中…</div></div>`;
  if (atBottom || p.running) box.scrollTop = box.scrollHeight;
  const q = [];
  if (!p.running) {
    if (!p.script) q.push('一键成片', '先出剧本给我看看');
    else if (!p.output || !p.output.video) q.push('继续，一键成片', '把画风换成国风动漫', '先只做分镜');
    else q.push(p.output.stale ? '重新合成成片' : '台词再有张力一点', '把第2个镜头改成特写', '换成竖屏 9:16 重做');
  }
  $('#quick').innerHTML = q.map(t => `<span class="pill" data-q="${esc(t)}">${esc(t)}</span>`).join('');
  $$('[data-q]').forEach(b => b.onclick = () => { S.draft.text = b.dataset.q; sendWorkspace(); });
}

// ------------------------------------------------------------ panel
const TABS = [['script', '剧本'], ['anchors', '主体'], ['storyboard', '故事板'], ['review', 'QA 审核'], ['ab', '新旧版对比'], ['film', '成片'], ['assets', '素材'], ['psettings', '项目设置']];
const hasSource = p => !!(p.source_project || p.v1_source_id);
function renderTabs() {
  const p = S.proj;
  const n = { anchors: p.anchors.length, storyboard: p.shots.length, review: p.shots.filter(x => stOf(x) === 'Needs Review').length };
  $('#ptabs').innerHTML = TABS.filter(([k]) => k !== 'ab' || hasSource(p)).map(([k, v]) => `<button data-tab="${k}" class="${S.tab === k ? 'on' : ''}">${v}${n[k] ? `<span class="n">${n[k]}</span>` : ''}</button>`).join('') +
    `<div class="right">${p.running ? '<span class="tag run">Agent 工作中</span>' : ''}</div>`;
  $$('[data-tab]').forEach(b => b.onclick = () => { S.tab = b.dataset.tab; S.userTab = true; S.panelSig = ''; renderTabs(); renderPanel(); });
}
function editing() {
  const a = document.activeElement;
  if (a && $('#pbody') && $('#pbody').contains(a) && ['INPUT', 'TEXTAREA', 'SELECT'].includes(a.tagName)) return true;
  return $$('#pbody video').some(v => !v.paused);
}
function renderPanel(force) {
  const p = S.proj;
  const sig = JSON.stringify([S.tab, p.cost, p.runs, S.tab === 'ab' ? null : p.ab, p.script, p.anchors, p.shots, p.output, p.settings, p.quick, p.bgm, p.running, S.scriptEdit, p.media_mode]);
  if (!force && sig === S.panelSig) return;
  if (!force && editing()) return;
  S.panelSig = sig;
  const body = $('#pbody'); const st = body.scrollTop;
  body.innerHTML = stagesHTML() + ({ script: scriptHTML, anchors: anchorsHTML, storyboard: boardHTML, film: filmHTML, review: reviewHTML, ab: abHTML, assets: assetsHTML, psettings: psettingsHTML }[S.tab] || scriptHTML)();
  body.scrollTop = st;
}
const disabled = () => S.proj.running ? 'disabled' : '';

// ---- live production stage tracker
function stagesHTML() {
  const p = S.proj, sh = p.shots, an = p.anchors;
  const cnt = (arr, f) => arr.filter(f).length;
  const run = (arr, k) => arr.some(x => (x.status || {})[k] === 'running');
  const fail = (arr, k) => arr.filter(x => (x.status || {})[k] === 'failed').length;
  const voiced = sh.filter(s => s.dialogue || s.narration);
  const st = [
    ['剧本', p.script ? 1 : 0, 1, false, 0],
    ['主体', cnt(an, a => a.image), an.length, run(an, 'image'), fail(an, 'image')],
    ['分镜', sh.length ? 1 : 0, 1, false, 0],
    ['首帧', cnt(sh, s => s.keyframe), sh.length, run(sh, 'keyframe'), fail(sh, 'keyframe')],
    ['配音', cnt(voiced, s => s.audio || s.narr_audio), voiced.length, false, 0],
    ['视频', cnt(sh, s => s.video_real), sh.length, run(sh, 'video'), fail(sh, 'video')],
    ['成片', p.output && p.output.video && !p.output.stale ? 1 : 0, 1, false, 0],
  ];
  const cur = p.chat.slice().reverse().find(e => e.role === 'tool' && e.status === 'running');
  return `<div class="stages">${st.map(([n, d, t, r, f]) => {
    const cls = r ? 'run' : (t && d >= t ? 'ok' : d ? 'part' : '');
    return `<div class="stg ${cls}"><b>${n}</b><span>${t > 1 || n === '首帧' || n === '视频' || n === '主体' || n === '配音' ? `${d}/${t}` : (d ? '✓' : '—')}</span>${f ? `<em>${f} 失败</em>` : ''}</div>`;
  }).join('<i class="arr">›</i>')}</div>
  ${cur ? `<div class="nowbar"><span class="st running"></span>${esc(cur.label)}${cur.progress ? ` · ${esc(cur.progress.label)} ${cur.progress.done}/${cur.progress.total}` : ''}<span class="stat" style="margin-left:auto">${Math.round(Date.now() / 1000 - cur.started)}s</span></div>` : ''}`;
}

// ---- every generated asset, previewable + downloadable
function assetsHTML() {
  const p = S.proj; const rows = [];
  p.anchors.forEach(a => (a.history || (a.image ? [a.image] : [])).forEach((h, i) => rows.push({ kind: 'image', grp: '主体设定图', name: `${a.name}${i ? ' v' + (i + 1) : ''}`, path: h })));
  p.shots.forEach(s => {
    (s.history || (s.keyframe ? [s.keyframe] : [])).forEach((h, i) => rows.push({ kind: 'image', grp: '分镜首帧', name: `${s.id}${i ? ' v' + (i + 1) : ''}`, path: h }));
    (s.history_video || (s.video ? [s.video] : [])).forEach((h, i) => rows.push({ kind: 'video', grp: '镜头视频', name: `${s.id}${i ? ' v' + (i + 1) : ''}${s.video === h ? (s.video_real ? ' · AI' : ' · 动态分镜') : ''}`, path: h }));
    if (s.audio) rows.push({ kind: 'audio', grp: '配音', name: `${s.id} 台词 · ${s.speaker || ''}`, path: s.audio });
    if (s.narr_audio) rows.push({ kind: 'audio', grp: '配音', name: `${s.id} 旁白`, path: s.narr_audio });
  });
  (p.quick || []).forEach(q => rows.push({ kind: q.kind, grp: '快速生成', name: q.prompt.slice(0, 20), path: q.path }));
  const o = p.output || {};
  if (o.video) rows.push({ kind: 'video', grp: '成片', name: `成片 ${o.duration}s ${o.resolution || ''}`, path: o.video });
  if (o.srt) rows.push({ kind: 'file', grp: '成片', name: '字幕 SRT', path: o.srt });
  if (!rows.length) return `<div class="empty"><b>还没有素材</b>生成的设定图、首帧、配音、视频和成片都会出现在这里。</div>`;
  const groups = [...new Set(rows.map(r => r.grp))];
  return groups.map(g => { const rs = rows.filter(r => r.grp === g); return `<h4 class="agh">${g} · ${rs.length}</h4><div class="assetgrid">${rs.map(r => `<div class="asset">
    ${r.kind === 'image' ? `<img src="${F(r.path)}" data-zoom="${F(r.path)}" loading="lazy">` : r.kind === 'video' ? `<video src="${F(r.path)}" controls preload="metadata"></video>` : r.kind === 'audio' ? `<audio src="${F(r.path)}" controls preload="none"></audio>` : '<div class="ph">📄</div>'}
    <div class="an"><span>${esc(r.name)}</span><a class="btn sm" href="${F(r.path)}" download>⬇</a></div></div>`).join('')}</div>`; }).join('');
}

// ---- script
function scriptHTML() {
  const sc = S.proj.script;
  if (!sc) return `<div class="empty"><b>还没有剧本</b>在左侧告诉 Agent 你的创意，编剧 Agent 会先写出分场剧本。</div>`;
  const ed = S.scriptEdit;
  return `<div class="script"><div class="toolbar">
      <button class="btn" data-x="scriptEdit">${ed ? '取消编辑' : '✎ 编辑剧本'}</button>
      ${ed ? '<button class="btn pri" data-x="scriptSave">保存</button>' : ''}
      <button class="btn" data-act="design_anchors" ${disabled()}>提取主体锚点</button>
      <button class="btn" data-act="plan_storyboard" ${disabled()}>生成分镜</button>
      <button class="btn pri" data-act="run_production" data-from="anchors" ${disabled()}>▶ 一键成片</button></div>
    ${ed ? `<input id="scTitle" value="${esc(sc.title)}" style="font-size:20px;font-weight:700;width:100%;margin-bottom:6px"><input id="scLog" value="${esc(sc.logline)}" style="width:100%;margin-bottom:14px">`
      : `<h2>${esc(sc.title)}</h2><div class="log">${esc(sc.logline || '')}${sc.genre ? ' · ' + esc(sc.genre) : ''}${sc.tone ? ' · ' + esc(sc.tone) : ''}</div>`}
    ${(sc.scenes || []).map((s, si) => `<div class="scene"><h4>${esc(s.heading || s.location)}</h4>${s.summary ? `<div class="stat" style="margin-bottom:6px">${esc(s.summary)}</div>` : ''}
      ${(s.lines || []).map((l, li) => ed ? `<div class="line"><label class="stat">${l.type === 'dialogue' ? esc(l.speaker) + '（台词）' : l.type === 'narration' ? '旁白' : '动作'}</label>
          <textarea data-sl="${si}.${li}">${esc(l.text)}</textarea></div>`
        : l.type === 'dialogue' ? `<div class="line dialogue"><b>${esc(l.speaker)}</b>${l.emotion ? `<span class="stat">（${esc(l.emotion)}）</span>` : ''}：${esc(l.text)}</div>`
        : l.type === 'narration' ? `<div class="line narration">【${esc(l.speaker || '旁白')}】${esc(l.text)}</div>`
        : `<div class="line action">△ ${esc(l.text)}</div>`).join('')}</div>`).join('')}</div>`;
}

// ---- anchors
const TYPE_NAME = { character: '角色', scene: '场景', prop: '道具' };
function stTag(status, key, errors) {
  const v = (status || {})[key]; const err = (errors || {})[key];
  if (v === 'running') return `<span class="tag run">生成中</span>`;
  if (v === 'failed') return `<span class="tag err" title="${esc(err)}">失败</span>`;
  if (v === 'stale') return `<span class="tag warn">待更新</span>`;
  if (err) return `<span class="tag warn" title="${esc(err)}">已降级</span>`;
  return '';
}
function anchorsHTML() {
  const p = S.proj;
  const tb = `<div class="toolbar"><button class="btn pri" data-act="render_anchors" ${disabled()}>生成全部设定图</button>
    <button class="btn" data-act="design_anchors" ${disabled()}>重新提取</button>
    <button class="btn" data-x="newAnchor">＋ 新建主体</button><button class="btn" data-x="importLib">从资产库导入</button>
    <span class="stat">主体锚点是全片一致性的基准：所有分镜都会以设定图作为参考图生成。可上传真人照/商品图并锁定。</span></div>`;
  if (!p.anchors.length) return tb + `<div class="empty"><b>还没有主体</b>写完剧本后，主体设计师会提取角色、场景、道具。</div>`;
  const voices = S.meta.voices;
  return tb + ['character', 'scene', 'prop'].map(t => {
    const list = p.anchors.filter(a => a.type === t); if (!list.length) return '';
    return `<div class="agrp"><h4>${TYPE_NAME[t]} · ${list.length}</h4><div class="agrid">${list.map(a => `<div class="acard">
      <div class="img" ${a.image ? `style="background-image:url('${F(a.image)}')" data-zoom="${F(a.image)}"` : ''}>${!a.image ? `<div class="ov">${a.status && a.status.image === 'running' ? '生成中…' : '尚未生成设定图'}</div>` : ''}</div>
      <div class="bd"><div class="nm"><input data-af="name" data-aid="${a.id}" value="${esc(a.name)}">${a.locked ? '<span class="tag ok">🔒 锁定</span>' : ''}${stTag(a.status, 'image', a.errors)}</div>
        <textarea data-af="visual_prompt" data-aid="${a.id}" placeholder="外观描述（会用于生成设定图）">${esc(a.visual_prompt || a.description)}</textarea>
        ${t === 'character' ? `<select data-af="voice" data-aid="${a.id}">${voices.map(v => `<option value="${esc(v.id)}" ${a.voice === v.id ? 'selected' : ''}>🎙 ${esc(v.name)}</option>`).join('')}</select>` : ''}
        ${(a.history || []).length > 1 ? `<div class="hist">${a.history.map(h => `<img src="${F(h)}" class="${h === a.image ? 'on' : ''}" data-ahist="${esc(h)}" data-aid="${a.id}">`).join('')}</div>` : ''}
        <div class="ops"><button class="btn sm" data-act="render_anchors" data-ids="${a.id}" data-force="1" ${disabled()}>${a.image ? '重新生成' : '生成'}</button>
          <button class="btn sm" data-x="upAnchor" data-aid="${a.id}">上传参考图</button>
          <button class="btn sm" data-x="lockAnchor" data-aid="${a.id}">${a.locked ? '解锁' : '锁定'}</button>
          <button class="btn sm" data-x="libAnchor" data-aid="${a.id}">存入资产库</button>
          <button class="btn sm ghost danger" data-x="delAnchor" data-aid="${a.id}">删除</button></div></div></div>`).join('')}</div></div>`;
  }).join('');
}

// ---- storyboard
function sel(opts, v, attrs) { const o = opts.includes(v) || !v ? opts : [v, ...opts]; return `<select ${attrs}>${o.map(x => `<option ${x === v ? 'selected' : ''}>${esc(x)}</option>`).join('')}</select>`; }
function boardHTML() {
  const p = S.proj; const sh = p.shots;
  const total = sh.reduce((a, s) => a + (+s.duration || 0), 0);
  const vm = S.meta.settings.video_mode;
  const tb = `<div class="toolbar">
    <button class="btn" data-act="plan_storyboard" ${disabled()}>${sh.length ? '重新规划分镜' : '生成分镜'}</button>
    <button class="btn" data-act="render_keyframes" ${disabled()}>生成全部首帧</button>
    <button class="btn" data-act="synth" ${disabled()}>生成配音</button>
    <button class="btn" data-act="render_videos" ${disabled()}>生成全部视频</button>
    <select id="vmode" title="视频生成方式"><option value="i2v" ${vm === 'i2v' ? 'selected' : ''}>首帧图生视频</option><option value="r2v" ${vm === 'r2v' ? 'selected' : ''}>参考图生视频</option><option value="animatic" ${vm === 'animatic' ? 'selected' : ''}>动态分镜（免费）</option></select>
    <button class="btn pri" data-act="assemble" ${disabled()}>合成成片</button>
    <button class="btn" data-x="cloneV3" title="保留剧本、主体与首帧/配音，克隆为 V3 新项目并关联盲选对比">✦ 克隆为 V3 重制版</button>
    <span class="stat">${sh.length} 个镜头 · 共 ${total}s</span></div>`;
  if (!sh.length) return tb + `<div class="empty"><b>还没有分镜</b>导演 Agent 会把剧本拆成镜头：景别、角度、运镜、时长、台词。</div>`;
  const vert = p.settings.aspect === '9:16';
  const chars = p.anchors.filter(a => a.type === 'character'), scenes = p.anchors.filter(a => a.type === 'scene'), props = p.anchors.filter(a => a.type === 'prop');
  return overviewHTML() + tb + `<div class="sgrid">${sh.map(s => {
    const st = s.status || {};
    const media = s.video ? `<video src="${F(s.video)}" ${s.keyframe ? `poster="${F(s.keyframe)}"` : ''} controls preload="none"></video>`
      : s.keyframe ? `<img src="${F(s.keyframe)}" data-zoom="${F(s.keyframe)}" style="cursor:zoom-in">`
      : `<div class="ph">${st.keyframe === 'running' ? '首帧生成中…' : '尚未生成画面'}</div>`;
    const busy = st.keyframe === 'running' ? '首帧生成中' : st.video === 'running' ? '视频生成中' : '';
    const chip = (a, field, on) => `<button class="achip ${on ? 'on' : ''}" data-chip="${field}" data-sid="${s.id}" data-name="${esc(a.name)}">${esc(a.name)}</button>`;
    return `<div class="scard" id="shot-${s.id}"><div class="media ${vert ? 'v' : ''}">${media}${busy ? `<div class="busy"><span class="st running"></span>${busy}…</div>` : ''}<span class="sid">${s.id}</span>
        <span class="bad">${s.v2_status ? v2tag(s.v2_status) : ''}${stTag(st, 'keyframe', s.errors)}${stTag(st, 'video', s.errors)}${s.video ? (s.video_real ? '<span class="tag ok">AI 视频</span>' : '<span class="tag">动态分镜</span>') : ''}</span></div>
      <div class="bd">
        <div class="r">${sel(SHOT_SIZES, s.shot_size, `data-sf="shot_size" data-sid="${s.id}"`)}${sel(ANGLES, s.angle, `data-sf="angle" data-sid="${s.id}"`)}${sel(MOVES, s.movement, `data-sf="movement" data-sid="${s.id}"`)}
          <input type="number" min="2" max="15" value="${s.duration}" data-sf="duration" data-sid="${s.id}" title="时长(秒)">s</div>
        <label>画面</label><textarea data-sf="action" data-sid="${s.id}">${esc(s.action)}</textarea>
        <div class="r"><select data-sf="speaker" data-sid="${s.id}" style="width:96px"><option value="">无台词</option>${chars.map(c => `<option ${c.name === s.speaker ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select>
          <input data-sf="dialogue" data-sid="${s.id}" value="${esc(s.dialogue)}" placeholder="台词" style="flex:1"></div>
        <input data-sf="narration" data-sid="${s.id}" value="${esc(s.narration)}" placeholder="旁白（画外音）">
        ${s.audio || s.narr_audio ? `<audio controls preload="none" src="${F(s.audio || s.narr_audio)}"></audio>` : ''}
        <div class="achips">${chars.map(a => chip(a, 'characters', (s.characters || []).includes(a.name))).join('')}${scenes.map(a => chip(a, 'scene', s.scene === a.name)).join('')}${props.map(a => chip(a, 'props', (s.props || []).includes(a.name))).join('')}</div>
        <details><summary>提示词 · 转场 ${esc(s.transition || '切')}</summary>
          <label>首帧提示词</label><textarea data-sf="image_prompt" data-sid="${s.id}">${esc(s.image_prompt)}</textarea>
          <label>视频提示词</label><textarea data-sf="video_prompt" data-sid="${s.id}">${esc(s.video_prompt)}</textarea>
          <div class="r"><label>转场</label>${sel(TRANS, s.transition || '切', `data-sf="transition" data-sid="${s.id}"`)}</div></details>
        ${(s.history || []).length > 1 ? `<div class="hist">${s.history.map(h => `<img src="${F(h)}" class="${h === s.keyframe ? 'on' : ''}" data-shist="${esc(h)}" data-sid="${s.id}">`).join('')}</div>` : ''}
        ${s.qa ? `<div class="qa">质检 ${s.qa.total_score != null ? Math.round(s.qa.total_score) + '/100' : s.qa.score + '/10'} ${esc([...(s.qa.l1_failures || []), ...((s.qa.flags || []).map(f => f.message))].join('；') || (s.qa.issues || []).slice(0, 2).join('；'))}</div>` : ''}
        ${candidatesHTML(s)}
        ${s.errors && Object.values(s.errors).length ? `<div class="err-t">${esc(Object.values(s.errors).join(' | '))}</div>` : ''}
      </div>
      <div class="ops"><button class="btn sm" data-act="render_keyframes" data-ids="${s.id}" data-force="1" ${disabled()}>${s.keyframe ? '重绘首帧' : '生成首帧'}</button>
        <button class="btn sm" data-act="render_videos" data-ids="${s.id}" data-force="1" ${disabled()}>${s.video ? '重新生成视频' : '生成视频'}</button>
        <button class="btn sm" data-x="upShotVideo" data-sid="${s.id}" ${disabled()}>上传视频</button>
        <button class="btn sm" data-act="synth" data-ids="${s.id}" data-force="1" ${disabled()} ${s.dialogue || s.narration ? '' : 'hidden'}>配音</button>
        <button class="btn sm ghost" data-x="addShot" data-sid="${s.id}">＋ 插入</button>
        <button class="btn sm ghost danger" data-x="delShot" data-sid="${s.id}">删除</button></div></div>`;
  }).join('')}</div>`;
}


// ---- V2.2 manual review (spec §9.3.1): every Manual Review shot gets a human decision
// spec §5.3 statuses (old names are migrated on the server; mapped here too for safety)
const V2ST = { 'Passed': ['ok', '通过'], 'Approved': ['ok', '人工通过'], 'Needs Review': ['warn', '待人工审核'],
  'Failed': ['err', '未通过'], 'Rejected': ['err', '人工判失败'], 'Script Issue': ['warn', '剧本问题'], 'Checking': ['run', '质检中'],
  'Generating': ['run', '生成中'], 'Pending': ['', '待处理'] };
const OLDST = { 'QA Passed': 'Passed', 'Manual Review': 'Needs Review', 'QA Passed (Human)': 'Approved', 'Script Revision': 'Script Issue', 'QA Running': 'Checking' };
const stOf = x => OLDST[x.v2_status] || x.v2_status;
const v2tag = st => { const [c, t] = V2ST[OLDST[st] || st] || ['', st || '未质检']; return `<span class="tag ${c}">${esc(t)}</span>`; };
const fmtS = v => v == null ? '—' : (+v).toFixed(2) + 's';
function judgeHTML(q) {
  const out = [];
  const c = q.state_confirmation;
  if (c && (c.votes || []).length) out.push(`<div class="jrow"><b>状态复核 · 两个模型</b>${c.votes.map(v => `<p>${esc(v.model)}：${esc(v.verdict)} ${esc(v.evidence || '')}</p>`).join('')}</div>`);
  if (c) out.push(`<div class="jrow"><b>首尾状态 · 复核结论</b> 复核范围：${c.scope === 'persistent' ? '全程（' + (c.frame_times || []).length + ' 帧）' : '结尾 1.5 秒'} · 结论 <span class="tag ${c.verdict === 'contradiction' ? 'err' : c.verdict === 'consistent' ? 'ok' : 'warn'}">${esc(c.verdict)}</span>
    ${c.problem_times && c.problem_times.length ? ` · 问题出现在 ${c.problem_times.map(fmtS).join('、')}` : ''}<p>${esc(c.evidence || '')}</p>
    ${(c.frames || []).length ? `<div class="hist">${c.frames.map((f, i) => `<img src="${F(f)}" data-zoom="${F(f)}" class="${(c.problem_frames || []).includes(i + 1) ? 'on' : ''}" title="${fmtS((c.frame_times || [])[i])}">`).join('')}</div>` : ''}</div>`);
  const lv = (q.audio_check || {}).lip_sync_votes;
  if (lv && lv.length) out.push(`<div class="jrow"><b>口型 · 两位评委</b> 结论 ${esc(q.lip_sync || '')}${lv.map(v => `<p>${esc(v.model)}：${esc(v.error ? '不可用' : v.lip_sync)} ${esc(v.evidence || '')}</p>`).join('')}</div>`);
  const t = q.narration_timing;
  if (t && t.evaluated) out.push(`<div class="jrow"><b>旁白时序</b> 画面状态变化 ${fmtS(t.t_state)} · 旁白说“${esc(t.word)}” ${fmtS(t.t_speech)} · <span class="tag ${t.consistent ? 'ok' : t.consistent === false ? 'err' : 'warn'}">${t.consistent ? '一致' : t.consistent === false ? '旁白过早' : '未测到状态变化'}</span>
    <p>测量方法：${esc(t.method_state)}，${esc(t.method_speech)}${t.fix_plan ? ` · 建议修复：${esc(t.fix_plan.why)}` : ''}</p></div>`);
  if ((q.issues || []).length) out.push(`<div class="jrow"><b>第一评委问题</b><p>${esc(q.issues.join('；'))}</p></div>`);
  return out.join('');
}
function reviewHTML() {
  const p = S.proj; const sh = p.shots;
  const cnt = st => sh.filter(x => stOf(x) === st).length;
  const cost = p.cost || {};
  const head = `<div class="toolbar"><button class="btn" data-act="review_shots" ${disabled()}>按当前 QA 规则全量质检</button>
    <a class="btn" href="/api/projects/${p.id}/export_eval.jsonl" download="${p.id}_eval_export.jsonl" title="单向导出分镜候选、质检标记与人工结论供 Agent Eval Studio 导入">⬇ 导出 Eval Studio JSONL</a>
    <span class="stat">通过 ${cnt('Passed')} · 人工通过 ${cnt('Approved')} · 待人工审核 ${cnt('Needs Review')} · 未通过 ${cnt('Failed')} · 人工判失败 ${cnt('Rejected')} · 剧本问题 ${cnt('Script Issue')} / 共 ${sh.length} 镜</span>
    ${cost.spent_cny != null ? `<span class="stat">已用 ¥${(+cost.spent_cny).toFixed(2)} / 上限 ¥${(+cost.limit_cny || 0).toFixed(0)}</span>` : ''}</div>
    <div class="v2strip">${sh.map(x => `<span title="${esc((x.qa_video || {}).total_score ?? '')}">${x.id} ${v2tag(x.v2_status)}</span>`).join('')}</div>`;
  const items = sh.filter(x => ['Needs Review', 'Script Issue', 'Failed', 'Rejected'].includes(stOf(x)) || (x.review_log || []).length);
  if (!items.length) return head + `<div class="empty"><b>没有需要人工审核的镜头</b>自动检查有提示、评委意见不一致、超预算或未通过的镜头会出现在这里。</div>`;
  const rd = S.revDraft || {};
  return head + items.map(x => {
    const q = x.qa_video || {};
    const atts = (x.attempts_video || []).filter(a => a.path);
    const sel = (S.revSel || {})[x.id] ?? (atts.find(a => a.path === x.video) || {}).attempt;
    const reasons = [...(q.l1_failures || []).map(r => '确定性检查未通过：' + r), ...(q.flags || []).map(f => f.message + ((f.times || []).length ? `（${f.times.map(fmtS).join('、')}）` : ''))];
    if (!reasons.length) reasons.push(...((q.review_reasons || []).length ? q.review_reasons : [q.total_score != null ? `模型评分 ${q.total_score}/100` : '预算停止或无法判断']));
    const pending = ['Needs Review', 'Script Issue', 'Failed'].includes(stOf(x));
    const dx = rd[x.id] || {};
    return `<div class="rcard" data-rcard="${x.id}"><div class="rh"><b>${x.id}</b> <span class="rtag">${v2tag(x.v2_status)}</span> <span class="stat">AI 评分 ${q.total_score ?? '—'}/100 · 规则版本 ${esc(q.qa_version || '旧版')}</span></div>
      ${pending ? `<div class="warnbox">${reasons.map(esc).join('<br>')}</div>` : ''}
      <div class="rbody"><div class="rcands">${atts.map(a => { const aq = a.qa || {}; return `<label class="rcand ${a.attempt === sel ? 'on' : ''}">
          <video src="${F(a.path)}" controls preload="none" ${a.keyframe ? `poster="${F(a.keyframe)}"` : ''}></video>
          <span><input type="radio" name="rc_${x.id}" data-rsel="${x.id}" value="${a.attempt}" ${a.attempt === sel ? 'checked' : ''}> 候选 #${a.attempt} · ${esc(a.source || '')}${a.path === x.video ? ' · 当前使用' : ''}</span>
          <span class="stat">${aq.total_score ?? '—'} 分${aq.hard_fail ? ' · 硬性失败' : ''}${aq.qa_version !== q.qa_version ? ' · 旧规则评分' : ''}</span></label>`; }).join('')}</div>
        <div class="rinfo"><p class="stat">画面：${esc(x.action || '')}</p>${x.narration ? `<p class="stat">旁白：${esc(x.narration)}</p>` : ''}${x.dialogue ? `<p class="stat">台词：${esc(x.speaker || '')} ${esc(x.dialogue)}</p>` : ''}
          ${(q.sampled_frames || []).length ? `<div class="hist">${q.sampled_frames.map(f => `<img src="${F(f)}" data-zoom="${F(f)}">`).join('')}</div>` : ''}
          ${judgeHTML(q)}</div></div>
      ${pending ? `<div class="rform"><input data-rf="reviewer" data-sid="${x.id}" placeholder="审核人" value="${esc(dx.reviewer ?? S.reviewer ?? '')}" style="width:120px">
        <input data-rf="reason" data-sid="${x.id}" placeholder="结论理由（必填）" value="${esc(dx.reason ?? '')}" style="flex:1">
        <input data-rf="fix" data-sid="${x.id}" placeholder="修复要求（判失败时可填）" value="${esc(dx.fix ?? '')}" style="flex:1"></div>
      <div class="ops rops"><button class="btn sm pri" data-x="hrev" data-d="pass" data-sid="${x.id}">人工通过（采用所选候选）</button>
        <button class="btn sm" data-x="hrev" data-d="fail" data-sid="${x.id}">人工判失败</button>
        <button class="btn sm" data-x="hrev" data-d="fail" data-regen="1" data-sid="${x.id}" ${disabled()}>判失败并重新生成</button>
        <button class="btn sm ghost" data-x="hrev" data-d="script_issue" data-sid="${x.id}">标记为剧本问题</button></div>` : ''}
      <div class="rlog" ${(x.review_log || []).length ? '' : 'hidden'}>${(x.review_log || []).map(r => `<div>${new Date(r.ts * 1000).toLocaleString()} · ${esc(r.reviewer)} · ${esc(r.decision)} · ${esc(r.status_before)} → ${esc(r.status_after)} · 候选 #${esc(r.attempt ?? '')} · ${esc(r.reason)}${r.fix_request ? ' · 修复要求：' + esc(r.fix_request) : ''}</div>`).join('')}</div>
    </div>`;
  }).join('');
}

// ---- project overview (spec §8.1): shot strip, counts, cost, current / interrupted runs
const RUNST = { running: '进行中', done: '已完成', failed: '失败', cancelled: '已停止', interrupted: '已中断' };
function overviewHTML() {
  const p = S.proj; const sh = p.shots; const cost = p.cost || {};
  if (!sh.length) return '';
  const cnt = st => sh.filter(x => stOf(x) === st).length;
  const rs = p.runs || [];
  const cur = rs.find(r => r.status === 'running');
  const intr = rs.filter(r => r.status === 'interrupted').slice(0, 2);
  const runLine = r => `${esc(r.label)} · ${RUNST[r.status] || r.status}${r.progress ? ` · ${esc(r.progress.label)} ${r.progress.done}/${r.progress.total}` : ''} · 已用 ¥${(+r.cost_used || 0).toFixed(2)} · ${ago(r.started)}`;
  return `<div class="ovw">
    <div class="ovstrip">${sh.map(x => { const q = x.qa_video || {}; const [c] = V2ST[stOf(x)] || ['']; return `<a class="ovshot" href="#" data-x="goShot" data-sid="${x.id}" title="${esc(x.id)} ${esc((V2ST[stOf(x)] || [, ''])[1])}">
      ${x.keyframe ? `<img src="${F(x.keyframe)}" loading="lazy">` : '<i></i>'}<span class="dot ${c}"></span><b>${x.id}</b><em>${q.total_score != null ? Math.round(q.total_score) : '—'}</em></a>`; }).join('')}</div>
    <div class="ovsum"><span>通过 ${cnt('Passed') + cnt('Approved')}</span><span class="w">待审核 ${cnt('Needs Review')}</span><span class="e">未通过 ${cnt('Failed') + cnt('Rejected')}</span><span>剧本问题 ${cnt('Script Issue')}</span>
      ${cost.spent_cny != null ? `<span>已花费 ¥${(+cost.spent_cny).toFixed(2)} / 上限 ¥${(+cost.limit_cny || 0).toFixed(0)}</span>` : ''}</div>
    ${cur ? `<div class="ovrun"><span class="st running"></span>${runLine(cur)}<button class="btn sm ghost danger" data-x="stopRun">停止</button></div>` : ''}
    ${intr.map(r => `<div class="ovrun warn">${runLine(r)}<button class="btn sm" data-x="resumeRun" data-rid="${r.id}" ${disabled()}>继续</button></div>`).join('')}
  </div>`;
}
function candidatesHTML(s) {
  const atts = (s.attempts_video || []).filter(a => a.path);
  if (!atts.length) return '';
  return `<details class="cands"><summary>查看全部候选（${atts.length} 个）</summary><div class="clist">${atts.map(a => { const q = a.qa || {}; const use = a.path === s.video; return `<div class="citem ${use ? 'on' : ''}">
      <video src="${F(a.path)}" controls preload="none" ${a.keyframe ? `poster="${F(a.keyframe)}"` : ''}></video>
      <span>#${a.attempt} ${esc(a.source || '')} · ${q.total_score != null ? Math.round(q.total_score) + ' 分' : '未评分'}${(q.l1_failures || []).length ? ' · 检查未通过' : (q.flags || []).length ? ' · 有提示' : ''}${a.human === 'approved' ? ' · 人工通过' : a.human === 'rejected' ? ' · 人工判失败' : ''}</span>
      ${use ? '<span class="tag ok">当前使用</span>' : `<button class="btn sm" data-x="useCand" data-sid="${s.id}" data-att="${a.attempt}" ${disabled()}>设为当前</button>`}</div>`; }).join('')}</div></details>`;
}

// ---- blind V1 / V2 comparison (spec §8.3): sides are random per shot and never labelled
function abHTML() {
  setTimeout(loadAB, 0);
  return `<div id="abBody"><div class="stat">加载对比…</div></div>`;
}
async function loadAB() {
  const box = $('#abBody'); if (!box) return;
  let d;
  try { d = await api('GET', `/api/projects/${S.pid}/ab`); } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  const sm = d.summary;
  const drafts = S.abDraft || {};
  box.innerHTML = `<div class="toolbar" id="abToolbar"><span class="stat">与来源项目 ${esc(d.source_project)} 逐镜盲选：左右顺序随机，不显示版本。已完成 ${sm.answered}/${sm.total}</span>
      ${sm.complete ? `<span class="tag ${sm.target_met ? 'ok' : 'warn'}">新版更好 ${sm.v2_better} · 差不多 ${sm.same} · 旧版更好 ${sm.v1_better}</span>` : ''}</div>
    ${d.items.map(it => `<div class="abrow" data-abrow="${it.sid}"><div class="abh"><b>${it.sid}</b><span class="stat">${esc(it.narration || it.action || '')}</span><span class="tag abtag" ${it.choice ? '' : 'hidden'}>${it.choice ? '已选：' + ({ left: '左更好', right: '右更好', same: '差不多' }[it.choice]) : ''}</span></div>
      <div class="abpair"><video src="${esc(it.left)}" controls preload="metadata"></video><video src="${esc(it.right)}" controls preload="metadata"></video></div>
      <div class="ops"><button class="btn sm ${it.choice === 'left' ? 'pri' : ''}" data-x="abPick" data-c="left" data-sid="${it.sid}">左更好</button>
        <button class="btn sm ${it.choice === 'same' ? 'pri' : ''}" data-x="abPick" data-c="same" data-sid="${it.sid}">差不多</button>
        <button class="btn sm ${it.choice === 'right' ? 'pri' : ''}" data-x="abPick" data-c="right" data-sid="${it.sid}">右更好</button>
        <input data-abr="${it.sid}" placeholder="一句理由（可选）" value="${esc(drafts[it.sid] ?? it.reason ?? '')}" style="flex:1"></div></div>`).join('')}`;
  $$('[data-abr]', box).forEach(inp => {
    inp.oninput = () => { S.abDraft = { ...(S.abDraft || {}), [inp.dataset.abr]: inp.value }; };
    inp.onfocus = () => { S.abActive = inp.dataset.abr; };
    inp.onkeydown = e => {
      if (e.key === 'Enter' && !e.isComposing) {
        e.preventDefault();
        const row = inp.closest('[data-abrow]');
        const curBtn = $('.btn.pri[data-x="abPick"]', row);
        if (curBtn) curBtn.click();
        const nextRow = $$('[data-abrow]', box).find(r => r.dataset.abrow > inp.dataset.abr && !$('.btn.pri[data-x="abPick"]', r))
          || $$('[data-abrow]', box).find(r => r.dataset.abrow > inp.dataset.abr);
        if (nextRow) { nextRow.scrollIntoView({ behavior: 'smooth', block: 'center' }); $('[data-abr]', nextRow)?.focus(); }
      }
    };
  });
  $$('[data-abrow]', box).forEach(r => { r.onmouseenter = () => { S.abActive = r.dataset.abrow; }; });
}

// ---- film
function filmHTML() {
  const p = S.proj; const o = p.output || {};
  const quick = (p.quick || []).slice().reverse();
  const real = p.shots.filter(s => s.video_real).length;
  return `<div class="film">
    ${o.video && o.stale ? `<div class="warnbox">分镜或素材有更新，当前成片不是最新版本，建议重新合成。</div>` : ''}
    ${o.bgm_note ? `<div class="warnbox">${esc(o.bgm_note)}</div>` : ''}
    ${o.video ? `<video src="${F(o.video)}" controls ${o.cover ? `poster="${F(o.cover)}"` : ''}></video>
      <div class="info"><span class="stat">时长 ${o.duration}s${o.resolution ? ' · ' + o.resolution : ''}${o.size_mb ? ' · ' + o.size_mb + ' MB' : ''}${o.bgm ? ' · 配乐：' + ({ uploaded: '已上传', ai: 'AI 生成' }[o.bgm] || '程序合成') : ''}${o.loudness && o.loudness.lufs != null ? ` · 响度 ${o.loudness.lufs} LUFS` : ''}</span><span class="stat">${o.shots} 个镜头 · ${o.real_shots} 个为 AI 生成视频${o.real_shots < o.shots ? '，其余为动态分镜' : ''}</span>
      <a class="btn" href="${F(o.video)}" download="${esc(p.title)}.mp4">⬇ 下载 MP4</a><a class="btn" href="${F(o.srt)}" download="${esc(p.title)}.srt">⬇ 字幕 SRT</a><a class="btn" href="/api/projects/${p.id}/bundle.zip" download="${esc(p.title || p.id)}_bundle.zip">📦 导出成片包 (ZIP)</a></div>`
      : `<div class="empty"><b>还没有成片</b>${p.shots.length ? '分镜已就绪，点击下方「合成成片」即可（没有视频的镜头会自动用首帧做动态分镜）。' : '完成分镜后由剪辑 Agent 拼接、混音、加字幕。'}</div>`}
    <div class="toolbar" style="margin-top:14px">
      <button class="btn pri" data-act="assemble" ${disabled()} ${p.shots.length ? '' : 'hidden'}>${o.video ? '重新合成' : '合成成片'}</button>
      <label class="stat"><input type="checkbox" id="subs" ${S.meta.settings.burn_subtitles ? 'checked' : ''}> 烧录字幕</label>
      <span class="stat">配乐：${p.bgm ? '已上传' : ({ ai: 'AI 生成（失败时自动用程序合成）', ambient: '程序合成', none: '无' }[S.meta.settings.bgm_source || 'ai'])}</span><button class="btn sm" data-x="bgm">上传配乐</button>${p.bgm ? `<button class="btn sm ghost danger" data-x="bgmDel">移除配乐</button>` : ''}
      <span class="stat">${real}/${p.shots.length} 镜已有 AI 视频</span></div>
    ${quick.length ? `<h3 class="sec">图片 / 视频模式生成</h3><div class="qgrid">${quick.map(q => q.kind === 'image' ? `<img src="${F(q.path)}" data-zoom="${F(q.path)}" title="${esc(q.prompt)}">` : `<video src="${F(q.path)}" controls title="${esc(q.prompt)}"></video>`).join('')}</div>` : ''}
  </div>`;
}

// ---- project settings
function psettingsHTML() {
  const st = S.proj.settings;
  return `<div class="form">
    <div class="row"><label>画幅</label><select data-ps="aspect">${['16:9','9:16','1:1'].map(a => `<option ${st.aspect === a ? 'selected' : ''}>${a}</option>`).join('')}</select></div>
    <div class="row"><label>目标时长（秒）</label><input type="number" data-ps="target_duration" value="${st.target_duration}" min="10" max="300"></div>
    <div class="row"><label>叙事方式</label><select data-ps="narrative_mode">${[['dialogue','对白演绎'],['narration','旁白解说'],['first_person','第一人称解说']].map(([k, v]) => `<option value="${k}" ${st.narrative_mode === k ? 'selected' : ''}>${v}</option>`).join('')}</select></div>
    <div class="row"><label>旁白音色</label><select data-ps="narrator_voice"><option value="">默认</option>${S.meta.voices.map(v => `<option value="${esc(v.id)}" ${st.narrator_voice === v.id ? 'selected' : ''}>${esc(v.name)}</option>`).join('')}</select></div>
    <div class="row"><label>同场景尾帧衔接</label><input type="checkbox" data-ps="chain_last_frame" ${st.chain_last_frame ? 'checked' : ''} style="justify-self:start"></div>
    <h3>视觉风格 <span class="stat">当前：${esc(st.style_name || '未指定')}</span></h3>
    <div class="stylegrid">${S.meta.styles.map(s => `<div data-style="${s.id}" class="${st.style_id === s.id ? 'on' : ''}">${esc(s.name_zh)}<small>${esc(s.subtitle_zh || '')}</small></div>`).join('')}</div>
    <h3>画风提示词（可自定义）</h3><textarea data-ps="style_prompt" rows="3">${esc(st.style_prompt)}</textarea>
    <h3>负面提示词</h3><textarea data-ps="negative_prompt" rows="2">${esc(st.negative_prompt)}</textarea>
    <p class="stat">修改风格后，可在「主体」「故事板」中点击重新生成，或直接告诉 Agent「按新风格重做画面」。</p></div>`;
}

// ------------------------------------------------------------ panel events (delegated)
function bindPanel() {
  const body = $('#pbody');
  body.addEventListener('click', async e => {
    const t = e.target.closest('[data-act],[data-x],[data-zoom],[data-chip],[data-ahist],[data-shist],[data-style]');
    if (!t) return;
    const pid = S.pid;
    try {
      if (t.dataset.zoom) return lightbox(t.dataset.zoom);
      if (t.dataset.act) {
        const b = { action: t.dataset.act };
        if (t.dataset.ids) b.ids = t.dataset.ids.split(',');
        if (t.dataset.force) b.force = true;
        if (t.dataset.from) b.from_step = t.dataset.from;
        if (t.dataset.act === 'render_videos' && $('#vmode')) b.mode = $('#vmode').value;
        if (t.dataset.act === 'assemble' && $('#subs')) b.subtitles = $('#subs').checked;
        await api('POST', `/api/projects/${pid}/action`, b); S.proj.running = true; renderAll(true); return;
      }
      if (t.dataset.chip) {
        const s = S.proj.shots.find(x => x.id === t.dataset.sid); const f = t.dataset.chip; const n = t.dataset.name;
        let v; if (f === 'scene') v = s.scene === n ? '' : n; else { v = [...(s[f] || [])]; v = v.includes(n) ? v.filter(x => x !== n) : [...v, n]; }
        await api('PATCH', `/api/projects/${pid}/shots/${s.id}`, { [f]: v }); return poll();
      }
      if (t.dataset.ahist) { await api('PATCH', `/api/projects/${pid}/anchors/${t.dataset.aid}`, { image: t.dataset.ahist }); return poll(); }
      if (t.dataset.shist) { await api('PATCH', `/api/projects/${pid}/shots/${t.dataset.sid}`, { keyframe: t.dataset.shist }); return poll(); }
      if (t.dataset.style) { await api('PATCH', `/api/projects/${pid}/settings`, { style_id: t.dataset.style }); return poll(); }
      const x = t.dataset.x;
      if (x === 'scriptEdit') { S.scriptEdit = !S.scriptEdit; return renderPanel(true); }
      if (x === 'scriptSave') {
        const sc = JSON.parse(JSON.stringify(S.proj.script)); sc.title = $('#scTitle').value; sc.logline = $('#scLog').value;
        $$('[data-sl]').forEach(ta => { const [si, li] = ta.dataset.sl.split('.').map(Number); sc.scenes[si].lines[li].text = ta.value; });
        await api('PATCH', `/api/projects/${pid}/script`, sc); S.scriptEdit = false; toast('剧本已保存'); return poll();
      }
      if (x === 'newAnchor') {
        const type = prompt('类型：character（角色）/ scene（场景）/ prop（道具）', 'character'); if (!type) return;
        const name = prompt('名称'); if (!name) return;
        await api('POST', `/api/projects/${pid}/anchors`, { type, name, visual_prompt: '', description: '' }); return poll();
      }
      if (x === 'upAnchor') {
        const [f] = await pickFiles('image/*', false); if (!f) return;
        const fd = new FormData(); fd.append('file', f); await api('POST', `/api/projects/${pid}/anchors/${t.dataset.aid}/image`, fd, true); toast('已设为锁定参考图'); return poll();
      }
      if (x === 'lockAnchor') { const a = S.proj.anchors.find(a => a.id === t.dataset.aid); await api('PATCH', `/api/projects/${pid}/anchors/${a.id}`, { locked: !a.locked }); return poll(); }
      if (x === 'libAnchor') { await api('POST', `/api/projects/${pid}/anchors/${t.dataset.aid}/library`); return toast('已存入资产库'); }
      if (x === 'delAnchor') { if (confirm('删除这个主体？')) { await api('DELETE', `/api/projects/${pid}/anchors/${t.dataset.aid}`); poll(); } return; }
      if (x === 'importLib') return importLibDialog();
      if (x === 'addShot') { await api('POST', `/api/projects/${pid}/shots`, { after: t.dataset.sid, action: '新镜头：描述画面' }); return poll(); }
      if (x === 'upShotVideo') {
        const [f] = await pickFiles('video/*', false); if (!f) return;
        const fd = new FormData(); fd.append('file', f);
        await api('POST', `/api/projects/${pid}/shots/${t.dataset.sid}/video`, fd, true);
        toast(`${t.dataset.sid} 已替换为上传视频`); return poll();
      }
      if (x === 'delShot') { if (confirm(`删除镜头 ${t.dataset.sid}？`)) { await api('DELETE', `/api/projects/${pid}/shots/${t.dataset.sid}`); poll(); } return; }
      if (x === 'bgm') { const [f] = await pickFiles('audio/*', false); if (!f) return; const fd = new FormData(); fd.append('file', f); await api('POST', `/api/projects/${pid}/bgm`, fd, true); toast('配乐已设置，重新合成后生效'); return poll(); }
      if (x === 'bgmDel') { await api('DELETE', `/api/projects/${pid}/bgm`); return poll(); }
      if (x === 'goShot') { e.preventDefault(); const el = document.getElementById('shot-' + t.dataset.sid); if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' }); return; }
      if (x === 'stopRun') { await api('POST', `/api/projects/${pid}/cancel`); return toast('正在停止当前运行'); }
      if (x === 'resumeRun') { await api('POST', `/api/projects/${pid}/runs/${t.dataset.rid}/resume`); S.proj.running = true; toast('已继续，只处理未完成的部分'); return poll(); }
      if (x === 'useCand') { await api('POST', `/api/projects/${pid}/shots/${t.dataset.sid}/use_candidate`, { attempt: +t.dataset.att, reviewer: S.reviewer || '' }); toast(`${t.dataset.sid} 已切换候选，成片需重新合成`); return poll(); }
      if (x === 'abPick') {
        const sid = t.dataset.sid; const reason = (($(`[data-abr="${sid}"]`) || {}).value || '').trim();
        const r = await api('POST', `/api/projects/${pid}/ab/${sid}`, { choice: t.dataset.c, reason, reviewer: S.reviewer || 'Leo' });
        const row = $(`[data-abrow="${sid}"]`);
        if (row) {
          $$('[data-x="abPick"]', row).forEach(b => b.classList.toggle('pri', b.dataset.c === t.dataset.c));
          const tag = $('.abtag', row);
          if (tag) { tag.hidden = false; tag.textContent = '已选：' + ({ left: '左更好', right: '右更好', same: '差不多' }[t.dataset.c]); }
        }
        const tb = $('#abToolbar'); const sm = r.summary;
        if (tb && sm) {
          tb.innerHTML = `<span class="stat">与来源项目 ${esc(S.proj.source_project || S.proj.v1_source_id || '')} 逐镜盲选：左右顺序随机，不显示版本。已完成 ${sm.answered}/${sm.total}</span>
            ${sm.complete ? `<span class="tag ${sm.target_met ? 'ok' : 'warn'}">新版更好 ${sm.v2_better} · 差不多 ${sm.same} · 旧版更好 ${sm.v1_better}</span>` : ''}`;
        }
        return toast(sm.complete ? '全部镜头已对比，结果已导出' : `${sid} 已记录`);
      }
      if (x === 'cloneV3') {
        const res = await api('POST', `/api/projects/${pid}/clone`, { keep_keyframes: true, keep_voices: true });
        toast(`已克隆 V3 项目：${res.title}`);
        location.hash = `#/agent/${res.id}`;
        return;
      }
      if (x === 'hrev') {
        const sid = t.dataset.sid; const v = f => ($(`[data-rf="${f}"][data-sid="${sid}"]`) || {}).value || '';
        const r = $(`input[name="rc_${sid}"]:checked`);
        const body = { decision: t.dataset.d, reason: v('reason').trim(), reviewer: v('reviewer').trim(), fix_request: v('fix').trim(),
          attempt: t.dataset.d === 'pass' && r ? +r.value : null, regenerate: !!t.dataset.regen };
        if (!body.reason) return toast('请填写结论理由');
        S.reviewer = body.reviewer;
        const res = await api('POST', `/api/projects/${pid}/shots/${sid}/review`, body);
        if (S.revDraft) delete S.revDraft[sid];
        toast(res.regenerating ? `${sid} 已判失败，正在重新生成` : `${sid}：${res.record.status_after}`);
        if (res.regenerating) return poll();
        // V3 §5.1: update the reviewed card in-place so unsaved comments on other cards are never wiped
        const card = $(`[data-rcard="${sid}"]`);
        if (card) {
          const rec = res.record;
          const rtag = $('.rtag', card); if (rtag) rtag.innerHTML = v2tag(rec.status_after);
          $('.rform', card)?.remove(); $('.rops', card)?.remove(); $('.warnbox', card)?.remove();
          const log = $('.rlog', card);
          if (log) {
            log.hidden = false;
            log.innerHTML += `<div>${new Date(rec.ts * 1000).toLocaleString()} · ${esc(rec.reviewer)} · ${esc(rec.decision)} · ${esc(rec.status_before)} → ${esc(rec.status_after)} · 候选 #${esc(rec.attempt ?? '')} · ${esc(rec.reason)}${rec.fix_request ? ' · 修复要求：' + esc(rec.fix_request) : ''}</div>`;
          }
        }
        return;
      }
    } catch (err) { toast(err.message); }
  });
  body.addEventListener('input', e => {
    const t = e.target;
    if (t.dataset && t.dataset.rf) {
      const sid = t.dataset.sid;
      S.revDraft = { ...(S.revDraft || {}), [sid]: { ...((S.revDraft || {})[sid] || {}), [t.dataset.rf]: t.value } };
      if (t.dataset.rf === 'reviewer') S.reviewer = t.value;
    }
  });
  body.addEventListener('change', async e => {
    const t = e.target; const pid = S.pid;
    if (t.dataset.rsel) {   // choose a candidate without re-rendering (keeps what the reviewer typed)
      S.revSel = { ...(S.revSel || {}), [t.dataset.rsel]: +t.value };
      $$(`input[name="rc_${t.dataset.rsel}"]`).forEach(r => r.closest('.rcand').classList.toggle('on', r.checked));
      return;
    }
    if (t.dataset.rf) { if (t.dataset.rf === 'reviewer') S.reviewer = t.value; return; }
    if (t.dataset.abr !== undefined) return;
    try {
      if (t.dataset.sf) {
        let v = t.value; if (t.dataset.sf === 'duration') v = +v;
        const patch = { [t.dataset.sf]: v };
        if (t.dataset.sf === 'speaker' && !v) patch.dialogue = '';
        await api('PATCH', `/api/projects/${pid}/shots/${t.dataset.sid}`, patch);
      } else if (t.dataset.af) {
        await api('PATCH', `/api/projects/${pid}/anchors/${t.dataset.aid}`, { [t.dataset.af]: t.value });
      } else if (t.dataset.ps) {
        let v = t.type === 'checkbox' ? t.checked : t.value;
        if (t.dataset.ps === 'target_duration') v = +v;
        await api('PATCH', `/api/projects/${pid}/settings`, { [t.dataset.ps]: v });
      } else if (t.id === 'vmode') {
        S.meta.settings = await api('POST', '/api/settings', { video_mode: t.value });
      } else if (t.id === 'subs') {
        S.meta.settings = await api('POST', '/api/settings', { burn_subtitles: t.checked });
      }
      setTimeout(() => { t.blur && t.blur(); poll(); }, 50);
    } catch (err) { toast(err.message); }
  });
}
async function importLibDialog() {
  const lib = await api('GET', '/api/library');
  const m = document.createElement('div'); m.className = 'modal';
  m.innerHTML = `<div class="box"><h3 style="margin-top:0">从资产库导入主体</h3>${lib.length ? `<div class="agrid">${lib.map(a => `<div class="acard"><div class="img" style="background-image:url('/lib/${encodeURIComponent(a.image)}')"></div>
    <div class="bd"><b>${esc(a.name)}</b> <span class="tag">${TYPE_NAME[a.type] || a.type}</span><div class="ops"><button class="btn sm pri" data-imp="${a.lib_id}">导入</button></div></div></div>`).join('')}</div>` : '<div class="empty">资产库是空的。在「主体」卡片上点「存入资产库」即可沉淀可复用的角色/场景/道具。</div>'}
    <div class="toolbar" style="margin-top:14px"><button class="btn" data-close>关闭</button></div></div>`;
  document.body.appendChild(m);
  m.onclick = async e => {
    if (e.target === m || e.target.dataset.close !== undefined) return m.remove();
    if (e.target.dataset.imp) { await api('POST', `/api/projects/${S.pid}/library_import`, { lib_id: e.target.dataset.imp }); toast('已导入并锁定'); m.remove(); poll(); }
  };
}

// ============================================================ other pages
async function renderProjects() {
  const list = await api('GET', '/api/projects');
  $('#main').innerHTML = `<div class="page"><h2>项目</h2><div class="desc">所有作品都保存在本地 data/projects 文件夹。</div>
    <div class="pgrid">${list.map(projCard).join('') || '<div class="stat">还没有项目</div>'}</div></div>`;
  bindProjCards();
}
async function renderAssets() {
  const lib = await api('GET', '/api/library');
  $('#main').innerHTML = `<div class="page"><h2>资产库</h2><div class="desc">跨项目复用的主体锚点（角色 / 场景 / 道具）。在项目的「主体」页点「存入资产库」沉淀，新项目里「从资产库导入」即可保持同一形象。</div>
    ${lib.length ? `<div class="agrid">${lib.map(a => `<div class="acard"><div class="img" style="background-image:url('/lib/${encodeURIComponent(a.image)}')" data-z="/lib/${encodeURIComponent(a.image)}"></div>
      <div class="bd"><b>${esc(a.name)}</b> <span class="tag">${TYPE_NAME[a.type] || a.type}</span><div class="stat" style="font-size:12px;margin-top:4px">${esc((a.visual_prompt || a.description || '').slice(0, 80))}</div>
      <div class="ops">${S.lastPid ? `<button class="btn sm pri" data-imp="${a.lib_id}">导入到最近项目</button>` : ''}<button class="btn sm ghost danger" data-del="${a.lib_id}">删除</button></div></div></div>`).join('')}</div>`
      : '<div class="empty"><b>资产库是空的</b>生成主体后，在主体卡片上点「存入资产库」。</div>'}</div>`;
  $('#main').onclick = async e => {
    const t = e.target;
    if (t.dataset.z) return lightbox(t.dataset.z);
    if (t.dataset.imp) { await api('POST', `/api/projects/${S.lastPid}/library_import`, { lib_id: t.dataset.imp }); toast('已导入'); }
    if (t.dataset.del) { await api('DELETE', `/api/library/${t.dataset.del}`); renderAssets(); }
  };
}
async function renderSettings() {
  $('#main').onclick = null;
  const s = await api('GET', '/api/settings');
  const row = (k, label, help, type = 'text', opts) => `<div class="row"><label>${label}</label>${opts
    ? `<select data-k="${k}">${opts.map(([v, n]) => `<option value="${v}" ${String(s[k]) === String(v) ? 'selected' : ''}>${n}</option>`).join('')}</select>`
    : type === 'checkbox' ? `<input type="checkbox" data-k="${k}" ${s[k] ? 'checked' : ''} style="justify-self:start">`
    : `<input type="${type}" data-k="${k}" value="${esc(Array.isArray(s[k]) ? s[k].join(',') : s[k])}" ${type === 'password' ? 'autocomplete="off"' : ''}>`}${help ? `<small>${help}</small>` : ''}</div>`;
  $('#main').innerHTML = `<div class="page"><h2>设置</h2><div class="desc">所有配置保存在本地 data/settings.json。Key 只保存在你的电脑上。</div><div class="form">
    <h3>阿里云百炼 · DashScope</h3>
    ${row('dashscope_api_key', 'DashScope API Key', '在 百炼控制台 → API-KEY 获取。填写后图片/视频/配音使用真实模型；不填则为免费的模拟模式。', 'password')}
    ${row('dashscope_region', '地域', '', 'text', [['cn', '中国内地（北京）dashscope.aliyuncs.com'], ['intl', '国际（新加坡）dashscope-intl.aliyuncs.com']])}
    ${row('dashscope_base_url', '自定义 Base URL', '可选，留空按地域自动选择')}
    <h3>大模型（Agent 大脑）</h3>
    ${row('llm_base_url', 'LLM Base URL', '留空 = 百炼 OpenAI 兼容接口。也可以填 DeepSeek / OpenAI / 本地 LM Studio（http://127.0.0.1:1234/v1）等任何 OpenAI 兼容接口。')}
    ${row('llm_api_key', 'LLM API Key', '留空 = 使用上面的 DashScope Key', 'password')}
    ${row('llm_model', 'LLM 模型', '需要支持 function calling。')}
    ${row('llm_fallback_models', '备用模型', '逗号分隔，主模型不可用时依次尝试')}
    ${row('vl_model', '视觉模型', '用于识别上传图片、质检分镜')}
    <h3>生成模型（V3 质量优先）</h3>
    ${row('image_model', '图像模型', 'wan2.7-image-pro / wan2.7-image / qwen-image-2.0-pro（支持多参考图保持一致性）')}
    ${row('video_model', '主视频模型', 'wan3.0-video-prime / wan3.0-video / wan2.7-i2v')}
    ${row('video_fallback_model', '备用视频模型', '当主模型不支持首尾帧或口型参数时自动回退（推荐 wan3.0-video 或 wan2.7-i2v）')}
    ${row('r2v_model', '参考生视频模型', 'wan2.7-r2v / happyhorse-1.0-r2v')}
    ${row('video_resolution', '视频分辨率', '', 'text', [['1080P', '1080P（V3 默认高清）'], ['720P', '720P']])}
    ${row('tts_model', '配音模型', 'qwen3-tts-instruct-flash（带表演情绪指令，自动回退 qwen3-tts-flash）')}
    ${row('narrator_voice', '默认旁白音色', '', 'text', S.meta.voices.map(v => [v.id, v.name]))}
    <h3>行为</h3>
    ${row('media_mode', '生成模式', '', 'text', [['auto', '自动（有 Key 用真实模型）'], ['real', '真实模型'], ['mock', '模拟（不花钱，用于调试流程）']])}
    ${row('video_mode', '镜头视频方式', '', 'text', [['i2v', '首帧图生视频（推荐，一致性最好）'], ['r2v', '参考图生视频'], ['animatic', '动态分镜（免费，Ken Burns）']])}
    ${row('lipsync_strategy', '台词口型策略（V3）', '远景/背影镜头会自动改为后期叠加配音，避免强行张嘴崩脸', 'text', [['auto', '自动择优（先试主模型驱动，回退口型/2.7）'], ['wan3_drive', 'Wan 3.0 音频驱动（不支持时回退）'], ['wan3_native', 'Wan 3.0 原生对白口型'], ['post_lipsync', 'Wan 3.0 画面 + VideoRetalk 口型后处理'], ['tts_drive', '固定 Wan 2.7 音频驱动口型'], ['overlay', '纯画面 + TTS 后期混音']])}
    ${row('chain_last_frame', '同场景尾帧衔接', '同一场景连续镜头把上一镜尾帧作为连续性参考图', 'checkbox')}
    ${row('keyframe_review', '质检 Agent', '用视觉模型检查首帧与主体一致性，不合格自动重画一次（更贵更慢）', 'checkbox')}
    ${row('burn_subtitles', '烧录字幕', '', 'checkbox')}
    ${row('auto_bgm', '自动配乐', '未上传配乐时自动加配乐', 'checkbox')}
    ${row('bgm_source', '配乐来源', '', 'text', [['ai', 'AI 生成（qwen-audio-3.1-tts-next，失败时用程序合成）'], ['ambient', '程序合成'], ['none', '不加配乐']])}
    ${row('run_cap_cny', '单次运行上限（元）', '每次质检或修复运行最多花费', 'number')}
    ${row('render_height', '成片分辨率', '', 'text', [['1080', '1080p（高清）'], ['720', '720p（更快）']])}
    ${row('render_crf', '成片画质 CRF', '越小越清晰，建议 16-20', 'number')}
    ${row('image_workers', '图片并发数', '', 'number')}
    ${row('video_workers', '视频并发数', '注意账号的并发限额', 'number')}
    <div class="toolbar" style="margin-top:20px"><button class="btn pri" id="saveSet">保存</button><button class="btn" id="testSet">测试连接</button><span class="stat" id="testRes"></span></div>
  </div>
  <div class="form" id="v2tools">
    <h3>模型能力探测（V3 质量优先）</h3><div id="probeBox" class="stat">加载中…</div>
    <h3>首页封面</h3><div id="coverBox" class="stat">加载中…</div>
    <h3>服务状态</h3><div id="svcBox" class="stat">加载中…</div>
    <h3>模型盲选对比（Wan 3.0 Prime / Wan 3.0 / Wan 2.7）</h3><div id="mcBox" class="stat">加载中…</div>
    <h3>质检校准</h3><div id="calBox" class="stat">加载中…</div>
  </div></div>`;
  loadProbe(); loadCovers(); loadService(); loadModelCompare(); loadCalibration();
  $('#v2tools').onclick = v2toolsClick;
  $('#saveSet').onclick = async () => {
    const patch = {};
    $$('[data-k]').forEach(i => {
      const k = i.dataset.k; let v = i.type === 'checkbox' ? i.checked : i.value;
      if (k.endsWith('_models')) v = v.split(',').map(x => x.trim()).filter(Boolean);
      if (i.type === 'number' || k === 'render_height') v = +v;
      if (k === 'run_cap_cny') v = +v;
      patch[k] = v;
    });
    await api('POST', '/api/settings', patch); S.meta = await api('GET', '/api/meta'); renderFoot(); toast('已保存');
  };
  $('#testSet').onclick = async () => {
    $('#saveSet').click(); $('#testRes').textContent = '测试中…';
    const r = await api('POST', '/api/test_connection');
    $('#testRes').innerHTML = `大模型：${r.llm.ok ? `✅ ${esc(r.llm.model)}` : `❌ ${esc(r.llm.error)}`}<br>DashScope：${r.dashscope.ok ? '✅ 可用' : `⚠ ${esc(r.dashscope.error || r.dashscope.detail)}`}`;
  };
}

// ---- settings: V2 tools (covers, service, model comparison, calibration)
async function loadCovers() {
  const box = $('#coverBox'); if (!box) return;
  const d = await api('GET', '/api/covers');
  const j = d.job || {};
  box.innerHTML = `<div class="toolbar"><button class="btn" data-v2="genAll" ${j.running ? 'disabled' : ''}>为没有封面的技能各生成 3 张候选</button>
      <span>已花费 ¥${(+d.spent_cny || 0).toFixed(2)}${j.running ? ` · 生成中 ${j.done}/${j.total}（${esc(j.skill)}）` : ''}${j.error ? ` · ${esc(j.error)}` : ''}</span></div>
    ${d.skills.map(k => `<div class="covrow"><div class="covh"><b>${esc(k.name)}</b> ${k.cover ? '<span class="tag ok">已选定</span>' : '<span class="tag warn">未选定</span>'}
        ${k.selected ? `<span>${esc(k.selected.selected_by)} · ${new Date(k.selected.selected_at * 1000).toLocaleString()} · ${Math.round(k.selected.bytes / 1024)} KB</span>` : ''}
        <button class="btn sm" data-v2="gen" data-skill="${k.id}" ${j.running ? 'disabled' : ''}>再生成 3 张</button></div>
      <div class="covcands">${k.cover ? `<figure class="sel"><img src="${esc(k.cover)}"><figcaption>当前封面</figcaption></figure>` : ''}
        ${k.candidates.slice(-6).map(c => `<figure class="${c.selected ? 'on' : ''}"><img src="${esc(c.url)}" loading="lazy" data-zoom="${esc(c.url)}">
          <figcaption>${c.text_check && c.text_check.has_text ? `<span class="tag err">疑似有文字</span> ${esc(c.text_check.note || '')}` : c.text_check && c.text_check.checked ? '<span class="tag ok">未检出文字</span>' : '<span class="tag">未检查</span>'}
          <button class="btn sm ${c.selected ? '' : 'pri'}" data-v2="pick" data-skill="${k.id}" data-file="${esc(c.file)}">${c.selected ? '已选' : '选这张'}</button></figcaption></figure>`).join('')}</div></div>`).join('')}`;
  if (j.running) setTimeout(loadCovers, 4000);
}
async function loadService() {
  const box = $('#svcBox'); if (!box) return;
  const d = await api('GET', '/api/service');
  const up = d.uptime_s; const h = Math.floor(up / 3600), m = Math.floor(up % 3600 / 60);
  box.innerHTML = `<p>运行 ${h} 小时 ${m} 分 · 进程 ${d.pid} · 今日花费约 ¥${d.today_spend_cny} · ${d.media_mode === 'real' ? '真实模型' : '模拟模式'}</p>
    <p>正在进行：${d.active.length ? d.active.map(a => esc((a.run && a.run.label) || a.project)).join('，') : '无'}</p>
    ${(d.startup.model_warnings || []).map(w => `<p class="err-t">${esc(w)}</p>`).join('')}
    ${(d.startup.interrupted_runs || []).length ? `<p>启动时发现 ${d.startup.interrupted_runs.length} 个中断的运行，可在对应项目的故事板继续。</p>` : ''}
    <p>关闭浏览器标签页不会中断后台任务。</p>
    <div class="toolbar"><button class="btn danger" data-v2="stop">停止服务</button><button class="btn" data-v2="stopAfter">等待当前运行结束后停止</button></div>`;
}
async function loadProbe() {
  const box = $('#probeBox'); if (!box) return;
  const d = await api('GET', '/api/model_probe');
  const j = d.job || {}; const rep = d.report;
  const entries = rep ? Object.entries(rep.models || {}) : [];
  box.innerHTML = `<div class="toolbar"><button class="btn pri" data-v2="probeRun" ${j.running ? 'disabled' : ''}>探测当前 Key 可用旗舰模型并自动启用</button>
    <span>${j.running ? `探测中 ${j.done}/${j.total}` : rep ? `最近探测：${new Date(rep.probed_at * 1000).toLocaleString()}` : '尚未执行探测'}${j.error ? ` · ${esc(j.error)}` : ''}</span></div>
    ${entries.length ? `<table class="tbl"><tr><th>模型</th><th>类别</th><th>可用</th><th>耗时</th></tr>${entries.map(([m, v]) => `<tr><td>${esc(m)}</td><td>${esc(v.kind || '')}</td><td>${v.available ? '<span class="tag ok">可用</span>' : '<span class="tag err">不可用</span>'}</td><td>${v.elapsed_s != null ? v.elapsed_s + 's' : '—'}</td></tr>`).join('')}</table>` : ''}`;
  if (j.running) setTimeout(loadProbe, 2500);
}
async function loadModelCompare() {
  const box = $('#mcBox'); if (!box) return;
  clearTimeout(S.mcTimer);
  if ($$('video', box).some(v => !v.paused)) { S.mcTimer = setTimeout(loadModelCompare, 3000); return; }
  const d = await api('GET', '/api/model_compare');
  const r = d.latest; const j = d.job;
  const projs = await api('GET', '/api/projects');
  box.innerHTML = `<div class="toolbar"><select id="mcProj">${projs.map(p => `<option value="${p.id}">${esc(p.title)} (${p.id})</option>`).join('')}</select>
      <select id="mcPair"><option value="wan3.0-video,wan3.0-video-prime">Wan 3.0 vs Wan 3.0 Prime</option><option value="wan2.7-i2v,wan3.0-video">Wan 2.7 vs Wan 3.0</option></select>
      <select id="mcRes"><option value="1080P">1080P</option><option value="720P">720P</option></select>
      <button class="btn" data-v2="mcRun" ${j.running ? 'disabled' : ''}>运行对比（3 类镜头 × 2 模型）</button>
      <span>${j.running ? `进行中 ${j.done}/${j.total}` : ''}${j.error ? ` · ${esc(j.error)}` : ''} · 当前路由：${Object.keys(d.routes).length ? esc(JSON.stringify(d.routes)) : '无（全部用默认模型）'}</span></div>
    ${r ? `<p>最近一次：${esc(r.run_id)}（${esc((r.models || []).join(' vs '))} · ${esc(r.resolution || '720P')}） · 已用约 ¥${r.spent_cny}${r.error ? ' · ' + esc(r.error) : ''}</p>
      ${r.items.map(it => `<div class="abrow" data-mcrow="${it.type}"><div class="abh"><b>${{ portrait: '人物特写', state_change: '状态变化', scenic: '大场景空镜' }[it.type] || it.type}</b> <span>${esc(it.shot)}</span></div>
        <div class="abpair">${it.left ? `<video src="${esc(it.left)}" controls preload="metadata"></video>` : '<div class="ph">生成失败</div>'}${it.right ? `<video src="${esc(it.right)}" controls preload="metadata"></video>` : '<div class="ph">生成失败</div>'}</div>
        <div class="ops">${['left', 'same', 'right'].map(c => `<button class="btn sm ${it.choice === c ? 'pri' : ''}" data-v2="mcPick" data-run="${r.run_id}" data-type="${it.type}" data-c="${c}">${{ left: '左更好', same: '差不多', right: '右更好' }[c]}</button>`).join('')}</div></div>`).join('')}
      ${r.revealed ? `<p>揭晓：${r.revealed.map(x => `${x.type} 左=${esc(x.left_model)}`).join('；')}</p><button class="btn" data-v2="mcApply" data-run="${r.run_id}">按选择设置路由</button>` : ''}` : '<p>还没有对比结果。</p>'}`;
  if (j.running) S.mcTimer = setTimeout(loadModelCompare, 8000);
}
async function loadCalibration() {
  const box = $('#calBox'); if (!box) return;
  const d = await api('GET', '/api/calibration');
  const rows = Object.entries(d.by_check);
  const trend = v => (v.trend || []).length > 1 ? `，趋势 ${v.trend.slice(-8).map(x => Math.round(x * 100) + '%').join(' → ')}` : '';
  box.innerHTML = `<p>人工标注 ${d.labels} 条。某类模型检查在至少 ${d.gate.min_labels} 条上精确率 ≥ ${d.gate.min_precision} 才能单独判失败。</p>
    ${rows.length ? `<table class="tbl"><tr><th>检查</th><th>提示数</th><th>精确率</th><th>召回率</th><th>可自动判失败</th></tr>${rows.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${v.flagged}</td><td>${v.precision ?? '—'}</td><td>${v.recall ?? '—'}</td><td>${v.may_autofail ? '是' : '否'}</td></tr>`).join('')}</table>` : ''}
    ${Object.entries(d.state_models || {}).map(([m, v]) => `<p>状态复核 ${esc(m)} 与人工一致率 ${v.agreement ?? '—'}（${v.n} 条）${trend(v)}</p>`).join('')}
    ${Object.entries(d.lipsync_models || {}).map(([m, v]) => `<p>口型评委 ${esc(m)} 与人工一致率 ${v.agreement ?? '—'}（${v.n} 条）${trend(v)}</p>`).join('')}`;
}
async function v2toolsClick(e) {
  const t = e.target.closest('[data-v2],[data-zoom]'); if (!t) return;
  try {
    if (t.dataset.zoom) return lightbox(t.dataset.zoom);
    const a = t.dataset.v2;
    if (a === 'probeRun') { await api('POST', '/api/model_probe', { apply: true }); toast('开始探测可用旗舰模型…'); return loadProbe(); }
    if (a === 'genAll') { const d = await api('GET', '/api/covers'); const ids = d.skills.filter(k => !k.cover).map(k => k.id); if (!ids.length) return toast('每个技能都已选定封面'); await api('POST', '/api/covers/generate', { skills: ids, n: 3 }); toast('开始生成封面候选'); return loadCovers(); }
    if (a === 'gen') { await api('POST', '/api/covers/generate', { skills: [t.dataset.skill], n: 3 }); toast('开始生成'); return loadCovers(); }
    if (a === 'pick') { const by = S.reviewer || prompt('挑选人', 'Leo') || ''; S.reviewer = by; await api('POST', '/api/covers/select', { skill: t.dataset.skill, file: t.dataset.file, reviewer: by }); S.meta = await api('GET', '/api/meta'); toast('封面已更新'); return loadCovers(); }
    if (a === 'stop') { if (!confirm('确定停止本地服务？停止后需要重新运行 start 才能使用。')) return; await api('POST', '/api/service/stop', {}); return toast('服务即将停止'); }
    if (a === 'stopAfter') { const r = await api('POST', '/api/service/stop', { when: 'after_runs' }); return toast(`将在 ${r.waiting_for} 个运行结束后停止`); }
    if (a === 'mcRun') { await api('POST', '/api/model_compare/run', { project: $('#mcProj').value, models: $('#mcPair').value, resolution: $('#mcRes').value }); toast('对比已开始'); return loadModelCompare(); }
    if (a === 'mcPick') {
      await api('POST', `/api/model_compare/${t.dataset.run}/choose`, { type: t.dataset.type, choice: t.dataset.c });
      const row = $(`[data-mcrow="${t.dataset.type}"]`);
      if (row) $$('[data-v2="mcPick"]', row).forEach(b => b.classList.toggle('pri', b.dataset.c === t.dataset.c));
      if ($$('[data-mcrow]').every(r => $('.btn.pri[data-v2="mcPick"]', r))) return loadModelCompare();
      return toast(`${t.dataset.type} 已记录`);
    }
    if (a === 'mcApply') { const r = await api('POST', `/api/model_compare/${t.dataset.run}/apply`); toast('路由：' + JSON.stringify(r.routes)); return loadModelCompare(); }
  } catch (err) { toast(err.message); }
}

// V3 §5.2: keyboard shortcuts in QA review (Space = play/pause, 1/2/3 = pick candidate, Enter = next shot).
// Enter keeps the typed draft and moves on; it never records a verdict.
document.addEventListener('focusin', e => { const c = e.target.closest?.('[data-rcard]'); if (c) S.revActive = c.dataset.rcard; });
document.addEventListener('pointerdown', e => { const c = e.target.closest?.('[data-rcard]'); if (c) S.revActive = c.dataset.rcard; });
document.addEventListener('keydown', e => {
  if (!S.pid || S.tab !== 'review' || e.isComposing || e.ctrlKey || e.metaKey || e.altKey) return;
  const el = document.activeElement || {};
  const typing = (el.tagName === 'INPUT' && el.type !== 'radio') || ['TEXTAREA', 'SELECT'].includes(el.tagName);
  const cards = $$('[data-rcard]');
  const card = cards.find(c => c.dataset.rcard === S.revActive) || cards[0];
  if (!card) return;
  if (e.key === 'Enter' && (el.dataset?.rf || !['BUTTON', 'A', 'INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))) {
    e.preventDefault();
    const next = cards.slice(cards.indexOf(card) + 1).find(c => $('.rform', c)) || cards[cards.indexOf(card) + 1];
    if (!next) return;
    S.revActive = next.dataset.rcard;
    next.scrollIntoView({ behavior: 'smooth', block: 'start' });
    $('[data-rf="reason"]', next)?.focus({ preventScroll: true });
  } else if (!typing && e.key === ' ') {
    e.preventDefault();
    const v = $('.rcand.on video', card) || $('video', card);
    if (v) v.paused ? v.play().catch(() => {}) : v.pause();
  } else if (!typing && ['1', '2', '3'].includes(e.key)) {
    const radio = $$('input[data-rsel]', card)[+e.key - 1];
    if (radio) { e.preventDefault(); radio.click(); $$('.rcand', card).forEach(x => x.classList.toggle('on', x.contains(radio))); }
  }
});

// V3 §5.2: keyboard shortcuts for Blind A/B (1/2/3 = Left/Same/Right, Space = play/pause pair)
document.addEventListener('keydown', e => {
  if (!S.pid || S.tab !== 'ab') return;
  const tag = (document.activeElement || {}).tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  const rows = $$('[data-abrow]');
  if (!rows.length) return;
  const row = rows.find(r => r.dataset.abrow === S.abActive)
    || rows.find(r => !$('.btn.pri[data-x="abPick"]', r))
    || rows[0];
  if (e.key === ' ') {
    e.preventDefault();
    const vids = $$('video', row);
    const anyPlaying = vids.some(v => !v.paused);
    vids.forEach(v => { if (anyPlaying) v.pause(); else v.play().catch(() => {}); });
  } else if (e.key === '1' || e.key === '2' || e.key === '3') {
    e.preventDefault();
    const c = { '1': 'left', '2': 'same', '3': 'right' }[e.key];
    $(`[data-x="abPick"][data-c="${c}"]`, row)?.click();
  }
});

boot();
