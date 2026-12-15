(() => {
  'use strict';
  const root = document.getElementById('cv-agent');
  if (!root) return;
  const el = id => document.getElementById('cv-agent-' + id);
  const panel = el('panel'), launch = el('launch'), log = el('log'), input = el('input');
  let conversation = '', busy = false, controller = null, generation = 0;
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('cbds-assistant-clear') : null;
  const status = text => { el('status').textContent = text; };
  const permissions = ['adult', 'consent', 'personal'];
  async function api(path, data, signal) {
    const response = await fetch('/api/agent/' + path, {
      method: data ? 'POST' : 'GET', credentials: 'same-origin', cache: 'no-store', signal,
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': root.dataset.csrf },
      ...(data ? { body: JSON.stringify(data) } : {})
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || 'Assistant unavailable. Refresh the page and try again.');
    return payload;
  }
  function toggle(open) {
    panel.hidden = !open;
    launch.setAttribute('aria-expanded', String(open));
    launch.setAttribute('aria-label', open ? 'Close color vision assistant' : 'Open color vision assistant');
    if (open) {
      el('close').focus();
      api('status').then(s => {
        if (s.binding !== root.dataset.binding) { resetVisible(); status('Your sign-in session changed. Refresh this page to continue.'); return; }
        el('end').hidden = el('end-note').hidden = !s.paused;
        status(s.paused ? 'Assistant paused while a screening is unfinished.' : s.mode === 'fallback' ? 'Offline local fallback active (no external AI).' : s.available ? '' : 'Assistant is not configured for this deployment.');
      }).catch(e => status(e.message));
    } else launch.focus();
  }
  launch.addEventListener('click', () => toggle(panel.hidden));
  el('close').addEventListener('click', () => toggle(false));
  root.addEventListener('keydown', e => { if (e.key === 'Escape' && !panel.hidden) { e.preventDefault(); toggle(false); } });
  // Nonmodal dialog: Tab remains free to reach the page; Escape returns focus.
  function paragraph(parent, text) { const p = document.createElement('p'); p.textContent = text; parent.append(p); }
  function turn(who, text) {
    const box = document.createElement('div'); box.className = 'cv-agent-turn' + (who === 'You' ? ' cv-agent-user' : '');
    const label = document.createElement('strong'); label.textContent = who; box.append(label); paragraph(box, text); log.append(box); return box;
  }
  function render(result) {
    const box = turn('Assistant', result.message);
    if (result.engine_label) {
      const badge = document.createElement('span');
      badge.className = 'cv-agent-mode' + (result.source_mode === 'fallback' ? ' is-fallback' : '');
      badge.textContent = result.engine_label;
      box.insertBefore(badge, box.querySelector('p'));
    }
    for (const card of result.cards || []) {
      const section = document.createElement('div'); section.className = 'cv-agent-card';
      const heading = document.createElement('strong'); heading.textContent = card.title; section.append(heading); paragraph(section, card.text);
      for (const source of card.sources || []) {
        const u = new URL(source.url, location.origin);
        const allowedHosts = ['www.nei.nih.gov', 'www.nhs.uk', 'www.w3.org', 'pubmed.ncbi.nlm.nih.gov'];
        const allowedPaths = ['/about', '/test', '/d15', '/mosaic', '/reports', '/unified-report', '/simulation', '/login'];
        if (!(u.origin === location.origin && allowedPaths.includes(u.pathname)) && !(u.protocol === 'https:' && allowedHosts.includes(u.hostname) && !u.username && !u.password)) continue;
        const a = document.createElement('a'); a.href = u.href; a.textContent = source.title;
        if (u.origin !== location.origin) { a.target = '_blank'; a.rel = 'noopener noreferrer'; }
        section.append(a);
      }
      box.append(section);
    }
    paragraph(box, result.disclaimer);
    box.scrollIntoView({ block: 'nearest' });
  }
  function setBusy(value) { busy = value; el('send').disabled = value; input.disabled = value; el('form').setAttribute('aria-busy', String(value)); }
  el('form').addEventListener('submit', async e => {
    e.preventDefault();
    if (busy || !input.value.trim()) return;
    if (!el('adult').checked || !el('consent').checked) { el('privacy').open = true; status('Please review privacy and confirm both required permissions.'); el('adult').focus(); return; }
    const text = input.value.trim(), epoch = generation;
    controller = new AbortController(); const active = controller;
    const timeout = setTimeout(() => active.abort(), 40000);
    setBusy(true); status('Finding verified information…'); turn('You', text); input.value = ''; el('privacy').open = false;
    try {
      const result = await api('chat', { message: text, conversation, adult: true, consent: true, personal: el('personal').checked }, active.signal);
      if (epoch !== generation) return;
      conversation = result.conversation; render(result); status('');
    } catch (err) {
      if (epoch === generation) status(err.name === 'AbortError' ? 'The reply took too long. Please try again later.' : err.message);
    } finally { clearTimeout(timeout); if (epoch === generation) { setBusy(false); input.focus(); } }
  });
  root.querySelectorAll('[data-question]').forEach(button => button.addEventListener('click', () => { input.value = button.dataset.question; input.focus(); }));
  function resetVisible() {
    generation++; controller?.abort(); conversation = ''; log.replaceChildren(); input.value = ''; setBusy(false);
    permissions.forEach(id => { el(id).checked = false; }); el('privacy').open = true;
  }
  async function clear() {
    resetVisible(); channel?.postMessage('clear');
    try { await api('clear', {}); status('Chat and permissions cleared.'); }
    catch (_) { status('Visible chat cleared. Server deletion could not be confirmed; it expires after inactivity.'); }
  }
  if (channel) channel.onmessage = () => { resetVisible(); status('Chat cleared in another tab.'); };
  document.querySelectorAll('form[action="/logout"], form[action="/account/delete"]').forEach(form => form.addEventListener('submit', () => { resetVisible(); channel?.postMessage('clear'); }));
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !panel.hidden) api('status').then(s => {
      if (s.binding !== root.dataset.binding) { resetVisible(); status('Your sign-in session changed. Refresh this page to continue.'); }
    }).catch(() => { resetVisible(); status('Could not verify your session. Refresh this page.'); });
  });
  el('clear').addEventListener('click', clear);
  permissions.forEach(id => el(id).addEventListener('change', () => { if (!el(id).checked) clear(); }));
  el('end').addEventListener('click', async () => {
    try { await api('end-screening', { end_screening: true }); el('end').hidden = el('end-note').hidden = true; status('Screening session ended. Reload a screening page to start again.'); }
    catch (e) { status(e.message); }
  });
  // Clear visible personal data when a page is restored from the browser back cache.
  window.addEventListener('pageshow', e => { if (e.persisted) clear(); });
})();
