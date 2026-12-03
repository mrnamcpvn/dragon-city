/* Shared FX, Toast, Countdown & Safe API Helper for Dragon Realm Portal V2 */
(function () {
  function getCsrfToken() {
    const m = document.cookie.match(/(?:^|;\s*)dr_csrf=([^;]+)/);
    if (m && m[1]) return decodeURIComponent(m[1]);
    return window.__DR_CSRF_TOKEN__ || '';
  }

  // Global fetch wrapper: auto-inject session-bound X-CSRF-Token on all same-origin mutations
  if (!window.__DR_CSRF_FETCH_INSTALLED__ && typeof window.fetch === 'function') {
    window.__DR_CSRF_FETCH_INSTALLED__ = true;
    const origFetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
      const opts = init ? Object.assign({}, init) : {};
      const method = String(opts.method || (input && input.method) || 'GET').toUpperCase();
      const urlStr = typeof input === 'string' ? input : (input && input.url ? input.url : '');
      const isSameOriginApi = urlStr.startsWith('/api/portal/') || urlStr.startsWith('/admin/') || urlStr.startsWith(window.location.origin + '/api/portal/');
      if (isSameOriginApi && !['GET', 'HEAD', 'OPTIONS'].includes(method)) {
        const token = getCsrfToken();
        if (token) {
          const headers = new Headers(opts.headers || (input && input.headers) || {});
          if (!headers.has('X-CSRF-Token')) headers.set('X-CSRF-Token', token);
          opts.headers = headers;
        }
      }
      return origFetch(input, opts);
    };
  }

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

  function fmtCompact(n) {
    const v = Number(n || 0);
    if (v >= 1_000_000) return (v / 1_000_000).toFixed(v >= 10_000_000 ? 1 : 2).replace(/\.0+$/, '') + 'M';
    if (v >= 10_000) return (v / 1_000).toFixed(v >= 100_000 ? 0 : 1).replace(/\.0$/, '') + 'K';
    return v.toLocaleString('en-US');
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

  function openHarvestCaptchaModal(captchaInfo) {
    const bg = document.getElementById('hatch-modal');
    const body = document.getElementById('hatch-modal-body');
    if (!bg || !body || !captchaInfo) return;
    body.className = 'celeb-card';
    body.innerHTML = `
      <button class="close-btn" onclick="closeHatchModal()">✕</button>
      <div style="font-size:12px;font-weight:800;color:#fbbf24;letter-spacing:1px;margin-bottom:6px;">🛡️ XÁC MINH NGƯỜI THẬT (ANTI-BOT)</div>
      <h2 style="font-size:19px;color:#fff;margin-bottom:6px;">${esc(captchaInfo.prompt || 'Nhập chính xác mã trong ảnh')}</h2>
      <p style="font-size:12.5px;color:#cbd5e1;margin-bottom:10px;">Nhập đáp án bên dưới để tiếp tục thu hoạch &amp; trồng trọt.</p>
      <div style="background:rgba(9,13,28,0.86);border:1px solid rgba(229,184,92,0.35);border-radius:12px;padding:10px;margin-bottom:12px;">
        <img src="${esc(captchaInfo.image_uri || '')}" alt="CAPTCHA" style="max-width:100%;height:auto;border-radius:8px;display:block;margin:0 auto;">
      </div>
      <form id="dr-harvest-captcha-form" style="display:flex;gap:8px;justify-content:center;align-items:center;">
        <input id="dr-harvest-captcha-in" type="text" maxlength="16" autocomplete="off" placeholder="Nhập đáp án..." style="padding:10px 12px;border-radius:10px;border:1px solid rgba(255,255,255,0.22);background:#0f172a;color:#fff;font-size:15px;font-weight:800;width:165px;text-align:center;">
        <button type="submit" class="btn-hub-master" style="padding:10px 16px;">Xác Nhận</button>
      </form>
      <div id="dr-harvest-captcha-err" style="color:#f87171;font-size:12.5px;font-weight:700;margin-top:8px;"></div>
    `;
    bg.classList.add('open');
    const inp = document.getElementById('dr-harvest-captcha-in');
    if (inp) setTimeout(() => inp.focus(), 60);
    const form = document.getElementById('dr-harvest-captcha-form');
    if (form) {
      form.onsubmit = async (ev) => {
        ev.preventDefault();
        const ans = (inp ? inp.value : '').trim();
        const errEl = document.getElementById('dr-harvest-captcha-err');
        if (!ans) { if (errEl) errEl.textContent = 'Vui lòng nhập đáp án!'; return; }
        const vr = await apiJson('/api/portal/me/harvest_guard/verify', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ answer: ans }),
        });
        if (!vr.ok) {
          if (errEl) errEl.textContent = vr.error || 'Đáp án chưa đúng!';
          return;
        }
        toast(vr.message || 'Xác minh thành công!', true);
        if (typeof closeHatchModal === 'function') closeHatchModal();
      };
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
    if (!data.ok && data.code === 'NEED_CAPTCHA' && data.captcha) {
      openHarvestCaptchaModal(data.captcha);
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

  function initCardFoilSpells() {
    const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduceMotion) return;
    let activeCard = null;

    document.addEventListener('pointermove', (e) => {
      if (e.pointerType === 'touch') return;
      const card = e.target && e.target.closest ? e.target.closest('.my-d-card, .d-card') : null;
      if (activeCard && activeCard !== card) {
        activeCard.style.transform = '';
        activeCard.style.setProperty('--px', '0');
        activeCard.style.setProperty('--py', '0');
      }
      activeCard = card;
      if (!card) return;
      const r = card.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const px = (e.clientX - r.left) / r.width;
      const py = (e.clientY - r.top) / r.height;
      card.style.setProperty('--mx', `${(px * 100).toFixed(1)}%`);
      card.style.setProperty('--my', `${(py * 100).toFixed(1)}%`);
      card.style.setProperty('--px', ((px - 0.5) * 2).toFixed(3));
      card.style.setProperty('--py', ((py - 0.5) * 2).toFixed(3));
      const rx = (0.5 - py) * 5.5;
      const ry = (px - 0.5) * 6.5;
      card.style.transform = `perspective(950px) rotateX(${rx.toFixed(2)}deg) rotateY(${ry.toFixed(2)}deg) translateY(-4px)`;
    }, { passive: true });

    document.addEventListener('pointerout', (e) => {
      if (!activeCard) return;
      if (!e.relatedTarget || !activeCard.contains(e.relatedTarget)) {
        activeCard.style.transform = '';
        activeCard.style.setProperty('--px', '0');
        activeCard.style.setProperty('--py', '0');
        activeCard = null;
      }
    });
  }

  function initAmbientEmbers() {
    const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (reduceMotion || document.getElementById('dr-ember-canvas')) return;
    const canvas = document.createElement('canvas');
    canvas.id = 'dr-ember-canvas';
    document.body.prepend(canvas);
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    let w = 0, h = 0;
    const resize = () => {
      w = canvas.width = window.innerWidth;
      h = canvas.height = window.innerHeight;
    };
    resize();
    window.addEventListener('resize', resize, { passive: true });

    const embers = Array.from({ length: 22 }, () => ({
      x: Math.random() * w,
      y: Math.random() * h,
      r: 0.9 + Math.random() * 1.9,
      vy: 0.14 + Math.random() * 0.34,
      vx: (Math.random() - 0.5) * 0.18,
      alpha: 0.18 + Math.random() * 0.45,
      hue: Math.random() > 0.25 ? '229, 184, 92' : '167, 139, 250',
      phase: Math.random() * Math.PI * 2,
    }));

    let rafId = 0;
    const tick = (t) => {
      ctx.clearRect(0, 0, w, h);
      for (const em of embers) {
        em.y -= em.vy;
        em.x += em.vx + Math.sin(t * 0.0008 + em.phase) * 0.14;
        if (em.y < -10) { em.y = h + 10; em.x = Math.random() * w; }
        if (em.x < -10) em.x = w + 10;
        if (em.x > w + 10) em.x = -10;
        const glow = em.alpha * (0.65 + 0.35 * Math.sin(t * 0.002 + em.phase));
        ctx.beginPath();
        ctx.fillStyle = `rgba(${em.hue}, ${glow.toFixed(3)})`;
        ctx.arc(em.x, em.y, em.r, 0, Math.PI * 2);
        ctx.fill();
      }
      rafId = requestAnimationFrame(tick);
    };

    const start = () => { if (!rafId) rafId = requestAnimationFrame(tick); };
    const stop = () => { if (rafId) { cancelAnimationFrame(rafId); rafId = 0; } };
    document.addEventListener('visibilitychange', () => (document.hidden ? stop() : start()));
    start();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { initCardFoilSpells(); initAmbientEmbers(); });
  } else {
    initCardFoilSpells();
    initAmbientEmbers();
  }

  window.DRFX = { esc, fmtNum, fmtCompact, fmtCountdown, toast, burst, apiJson, showCelebModal };
})();
