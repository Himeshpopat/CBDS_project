(() => {
  'use strict';
  const root = document.getElementById('cv-agent');
  if (!root) return;
  const el = id => document.getElementById('cv-agent-' + id);
  const panel = el('panel'), launch = el('launch'), log = el('log'), input = el('input');
  const empty = el('empty'), pauseBox = el('pause-box'), privacy = el('privacy'), form = el('form');
  const sub = el('subtitle'), welcome = el('welcome'), storeKey = 'cbds_w';
  let conversation = '', busy = false, consented = false, controller = null, generation = 0, thinkingEl = null, welcomeTimer = null;
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('cbds-assistant-clear') : null;
  const permissions = ['adult', 'consent', 'personal'];

  function hideWelcome(persist) {
    clearTimeout(welcomeTimer); welcomeTimer = null;
    if (welcome) welcome.hidden = true;
    if (persist) try { sessionStorage.setItem(storeKey, '1'); } catch (_) {}
  }

  if (welcome && root.dataset.screening !== 'true') {
    let seen = false;
    try { seen = sessionStorage.getItem(storeKey) === '1'; } catch (_) {}
    if (!seen) welcomeTimer = setTimeout(() => { if (panel.hidden && !launch.disabled) welcome.hidden = false; }, 2500);
    el('welcome-open')?.addEventListener('click', () => { hideWelcome(false); toggle(true); });
    el('welcome-close')?.addEventListener('click', () => hideWelcome(true));
  }

  function status(text, kind) {
    const node = el('status');
    node.className = kind === 'error' ? 'is-error' : '';
    node.textContent = text;
  }

  function syncView() {
    if (privacy) privacy.hidden = consented;
    if (form) form.hidden = !consented;
    if (log) log.hidden = !consented;
    if (empty) empty.hidden = !consented || log.children.length > 0;
  }

  async function api(path, data, signal) {
    const response = await fetch('/api/agent/' + path, {
      method: data ? 'POST' : 'GET', credentials: 'same-origin', cache: 'no-store', signal,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': root.dataset.csrf },
      ...(data ? { body: JSON.stringify(data) } : {})
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || 'Assistant unavailable. Refresh and retry.');
    return payload;
  }

  function setPaused(p) {
    [input, el('send'), el('accept')].forEach(n => { if (n) n.disabled = p; });
  }

  function toggle(open) {
    if (open) hideWelcome(true);
    panel.hidden = !open;
    launch.setAttribute('aria-expanded', String(open));
    launch.setAttribute('aria-label', open ? 'Close color vision assistant' : 'Open color vision assistant');
    if (open) {
      syncView();
      el('close').focus();
      api('status').then(s => {
        if (s.binding !== root.dataset.binding) { resetVisible(); status('Session changed. Refresh to continue.', 'error'); return; }
        pauseBox.hidden = el('end').hidden = el('end-note').hidden = !s.paused;
        setPaused(!!s.paused);
        if (sub) sub.textContent = s.paused ? 'Paused during screening' : s.mode === 'fallback' ? 'Offline fallback active' : s.available ? 'Verified screening guidance' : 'Not configured';
        status(s.paused ? 'Assistant paused during screening.' : s.mode === 'fallback' ? 'Offline fallback active.' : s.available ? '' : 'Assistant not configured.');
      }).catch(e => status(e.message, 'error'));
    } else launch.focus();
  }

  launch.addEventListener('click', () => toggle(panel.hidden));
  el('close').addEventListener('click', () => toggle(false));
  root.addEventListener('keydown', e => { if (e.key === 'Escape' && !panel.hidden) { e.preventDefault(); toggle(false); } });

  el('accept')?.addEventListener('click', () => {
    if (!el('adult').checked || !el('consent').checked) {
      status('Confirm both required permissions above.', 'error');
      el('adult').focus();
      return;
    }
    consented = true; status(''); syncView(); input.focus();
  });

  function paragraph(parent, text, cls) { const p = document.createElement('p'); if (cls) p.className = cls; p.textContent = text; parent.append(p); }

  function turn(who, text, extraClass) {
    const box = document.createElement('div');
    box.className = 'cv-agent-turn ' + (who === 'You' ? 'cv-agent-user' : 'cv-agent-assistant') + (extraClass ? ' ' + extraClass : '');
    const label = document.createElement('span'); label.className = 'cv-agent-who'; label.textContent = who;
    box.append(label);
    if (text) paragraph(box, text);
    log.append(box); syncView(); return box;
  }

  function showThinking() {
    clearThinking();
    const box = turn('Assistant', ''), row = document.createElement('div');
    row.className = 'cv-agent-thinking-row';
    row.innerHTML = '<span class="cv-agent-dots" aria-hidden="true"><i></i><i></i><i></i></span><span>Thinking…</span>';
    box.append(row); thinkingEl = box; box.scrollIntoView({ block: 'nearest' });
  }

  function clearThinking() {
    if (thinkingEl) { thinkingEl.remove(); thinkingEl = null; syncView(); }
  }

  function render(result) {
    clearThinking();
    const isFb = result.source_mode === 'fallback';
    const box = turn('Assistant', result.message, isFb ? 'is-fallback' : '');
    if (result.engine_label) box.dataset.engine = result.engine_label;
    for (const card of result.cards || []) {
      const section = document.createElement('div'); section.className = 'cv-agent-card';
      const heading = document.createElement('strong'); heading.textContent = card.title;
      section.append(heading);
      paragraph(section, card.text);
      const links = document.createElement('div'); links.className = 'cv-agent-sources';
      for (const source of card.sources || []) {
        const u = new URL(source.url, location.origin);
        const allowedHosts = ['www.nei.nih.gov', 'www.nhs.uk', 'www.w3.org', 'pubmed.ncbi.nlm.nih.gov'];
        const allowedPaths = ['/about', '/test', '/d15', '/mosaic', '/reports', '/unified-report', '/simulation', '/login'];
        if (!(u.origin === location.origin && allowedPaths.includes(u.pathname)) && !(u.protocol === 'https:' && allowedHosts.includes(u.hostname) && !u.username && !u.password)) continue;
        const a = document.createElement('a'); a.href = u.href;
        a.textContent = source.title + (u.origin === location.origin ? ' →' : ' ↗');
        if (u.origin !== location.origin) { a.target = '_blank'; a.rel = 'noopener noreferrer'; }
        links.append(a);
      }
      if (links.children.length) section.append(links);
      box.append(section);
    }
    paragraph(box, isFb ? result.disclaimer + ' (Offline fallback)' : result.disclaimer, 'cv-agent-disclaimer');
    box.scrollIntoView({ block: 'nearest' });
  }

  function setBusy(v) { busy = v; el('send').disabled = v; input.disabled = v; form.setAttribute('aria-busy', String(v)); }

  input.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
  });

  form.addEventListener('submit', async e => {
    e.preventDefault();
    if (busy || !input.value.trim()) return;
    if (!el('adult').checked || !el('consent').checked) {
      consented = false; syncView();
      status('Confirm both required permissions above.', 'error');
      el('adult').focus();
      return;
    }
    const text = input.value.trim(), epoch = generation;
    controller = new AbortController(); const active = controller;
    const timeout = setTimeout(() => active.abort(), 40000);
    setBusy(true); status('');
    turn('You', text); showThinking(); input.value = '';
    try {
      const result = await api('chat', { message: text, conversation, adult: true, consent: true, personal: el('personal').checked, page: location.pathname }, active.signal);
      if (epoch !== generation) return;
      conversation = result.conversation; render(result); status('');
    } catch (err) {
      if (epoch === generation) clearThinking();
      if (epoch === generation) status(err.name === 'AbortError' ? 'Reply timed out. Please try again.' : err.message, 'error');
    } finally { clearTimeout(timeout); if (epoch === generation) { setBusy(false); input.focus(); } }
  });

  root.querySelectorAll('[data-question]').forEach(button => button.addEventListener('click', () => { input.value = button.dataset.question; input.focus(); }));

  function resetVisible() {
    generation++; controller?.abort(); clearThinking(); conversation = ''; consented = false; log.replaceChildren(); input.value = ''; setBusy(false);
    permissions.forEach(id => { el(id).checked = false; });
    syncView();
  }

  async function clear() {
    resetVisible(); channel?.postMessage('clear');
    try { await api('clear', {}); status('Chat and permissions cleared.'); }
    catch (_) { status('Visible chat cleared; server state expires after inactivity.'); }
  }

  el('clear').addEventListener('click', () => { clear(); el('adult').focus(); });
  if (channel) channel.onmessage = () => { resetVisible(); status('Cleared in another tab.'); };
  document.querySelectorAll('form[action="/logout"], form[action="/account/delete"]').forEach(f => f.addEventListener('submit', () => { resetVisible(); channel?.postMessage('clear'); }));
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !panel.hidden) api('status').then(s => {
      if (s.binding !== root.dataset.binding) { resetVisible(); status('Session changed. Refresh to continue.', 'error'); }
    }).catch(() => { resetVisible(); status('Session check failed. Refresh.', 'error'); });
  });
  permissions.forEach(id => el(id).addEventListener('change', () => { if (!el(id).checked && consented) clear(); }));
  el('end').addEventListener('click', async () => {
    try {
      await api('end-screening', { end_screening: true });
      pauseBox.hidden = el('end').hidden = el('end-note').hidden = true;
      setPaused(false);
      if (sub) sub.textContent = 'Verified screening guidance';
      status('Screening ended. Reload page.');
    }
    catch (e) { status(e.message, 'error'); }
  });
  window.addEventListener('pageshow', e => { if (e.persisted) clear(); });
})();
