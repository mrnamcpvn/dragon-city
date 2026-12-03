/* Shared FX, Toast, Countdown & Safe API Helper for Dragon Realm Portal V2 */
(function () {
  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmtNum(n) {
    return Number(n || 0).toLocaleString('en-US');
  }

  function fmtCountdown(sec) {
    const s = Math.max(0, Math.floor(Number(sec || 0)));
    if (s <= 0) return '00:00:00';
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    const hms = `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`;
    return d > 0 ? `${d}d ${hms}` : hms;
  }

  function getToastStack() {
    let stack = document.getElementById('dr-toast-stack');
    if (!stack) {
      stack = document.createElement('div');
      stack.id = 'dr-toast-stack';
      stack.className = 'dr-toast-stack';
      document.body.appendChild(stack);
    }
    return stack;
  }

  function toast(message, ok = true) {
    const stack = getToastStack();
    const el = document.createElement('div');
    el.className = `dr-toast ${ok ? '' : 'err'}`;
    el.textContent = message;
    stack.appendChild(el);
    setTimeout(() => {
      el.style.transition = 'opacity 0.25s, transform 0.25s';
      el.style.opacity = '0';
      el.style.transform = 'translateX(20px)';
      setTimeout(() => el.remove(), 260);
    }, 3400);
  }

  function burst(anchorEl, symbol = '🪙', count = 10) {
    let cx = window.innerWidth / 2;
    let cy = window.innerHeight / 2;
    if (anchorEl && anchorEl.getBoundingClientRect) {
      const r = anchorEl.getBoundingClientRect();
      cx = r.left + r.width / 2;
      cy = r.top + r.height / 2;
    }
    for (let i = 0; i < count; i++) {
      const p = document.createElement('span');
      p.className = 'dr-particle';
      p.textContent = symbol;
      const angle = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.4;
      const dist = 45 + Math.random() * 75;
      p.style.left = `${cx - 10}px`;
      p.style.top = `${cy - 10}px`;
      p.style.setProperty('--tx', `${Math.round(Math.cos(angle) * dist)}px`);
      p.style.setProperty('--ty', `${Math.round(Math.sin(angle) * dist - 28)}px`);
      p.style.setProperty('--rot', `${Math.round((Math.random() - 0.5) * 60)}deg`);
      document.body.appendChild(p);
      setTimeout(() => p.remove(), 950);
    }
  }

  async function apiJson(url, opts = {}) {
    const res = await fetch(url, opts);
    let data = {};
    try {
      data = await res.json();
    } catch (_) {
      data = { ok: false, error: `Lỗi kết nối (${res.status})` };
    }
    return { status: res.status, ...data };
  }

  function showCelebModal({ badge, title, subtitle, sprite, isShiny, statsText }) {
    const bg = document.getElementById('hatch-modal');
    const body = document.getElementById('hatch-modal-body');
    if (!bg || !body) return;
    body.className = 'celeb-card';
    body.innerHTML = `
      <button class="close-btn" onclick="closeHatchModal()">✕</button>
      <div style="font-size:12px;font-weight:900;color:#fde047;letter-spacing:1.2px;margin-bottom:4px;">${esc(badge)}</div>
      <h2 style="font-size:22px;color:#fff;margin-bottom:4px;">${esc(title)}</h2>
      <p style="font-size:13px;color:#cbd5e1;">${esc(subtitle)}</p>
      <img src="${esc(sprite)}" alt="${esc(title)}" class="${isShiny ? 'shiny-img' : ''}">
      ${statsText ? `<div style="background:rgba(9,13,28,0.8);border-radius:12px;padding:10px;font-size:12.5px;color:#e2e8f0;margin:8px 0;">${esc(statsText)}</div>` : ''}
      <button class="btn-hub-master" style="margin-top:8px;" onclick="closeHatchModal()">✨ Tuyệt Vời!</button>
    `;
    bg.classList.add('open');
  }

  window.DRFX = { esc, fmtNum, fmtCountdown, toast, burst, apiJson, showCelebModal };
})();
