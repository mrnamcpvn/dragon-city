/* Dragon Realm Webgame — Distinct 12-Element VFX Aura Engine (Zero Image Distortion)
 * Keeps every dragon sprite 100% sharp & undistorted while rendering distinct per-element VFX
 * (flames, water bubbles, zigzag lightning, 6-point snowflakes, leaves, stone shards, star flares, shadow wisps).
 */
(function () {
  const REDUCE_MOTION = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const STORAGE_KEY = 'dr_elem_vfx_enabled';
  let ENABLED = !REDUCE_MOTION && (localStorage.getItem(STORAGE_KEY) !== '0');

  const TARGET_SELECTOR = [
    '.wg-hab-dragon-sprite',
    '.arena-unit-pedestal img',
    '.boss-pedestal-stage img',
    '.auc-spotlight-stage img',
    '.m-sprite',
    '#chest-box .reveal-img',
    '#hatch-rev-img',
    '.my-team-slot-stage img',
    '.dc-art-wrap img',
  ].join(', ');

  // Exact 2-letter catalog codes from data/elements
  const ELEMENT_PRESETS = {
    FL: { kind: 'flame',     colors: ['#fef08a', '#fb923c', '#ef4444'], count: 7 },
    SE: { kind: 'bubble',    colors: ['#e0f2fe', '#38bdf8', '#0284c7'], count: 8 },
    NA: { kind: 'leaf',      colors: ['#4ade80', '#22c55e', '#a3e635'], count: 6 },
    TE: { kind: 'shard',     colors: ['#fbbf24', '#d97706', '#b45309'], count: 6 },
    EL: { kind: 'lightning', colors: ['#fef08a', '#facc15', '#38bdf8'], count: 3 },
    IC: { kind: 'snowflake', colors: ['#e0f2fe', '#67e8f9', '#bae6fd'], count: 7 },
    LI: { kind: 'star',      colors: ['#ffffff', '#fef08a', '#fbbf24'], count: 6 },
    DA: { kind: 'smoke',     colors: ['#7c3aed', '#a855f7', '#4c1d95'], count: 6 },
    CH: { kind: 'slash',     colors: ['#f43f5e', '#ec4899', '#a855f7'], count: 5 },
    TI: { kind: 'rune',      colors: ['#2dd4bf', '#5eead4', '#fde047'], count: 5 },
    PU: { kind: 'halo',      colors: ['#7dd3fc', '#f0f9ff', '#e0f2fe'], count: 6 },
    PR: { kind: 'ember',     colors: ['#f87171', '#ef4444', '#fb923c'], count: 8 },
  };

  const instances = new Map(); // img -> state
  const visibleSet = new Set();
  let rafId = 0;

  function resolveElementCode(src) {
    const m = String(src || '').match(/\/assets\/dragons\/(\d{3})_/);
    if (!m) return null;
    const sid = m[1];
    const list = window.ALL_DRAGONS || [];
    const found = list.find(d => String(d.id) === sid);
    if (found && Array.isArray(found.elements) && found.elements.length) {
      const code = String(found.elements[0].code || found.elements[0]).toUpperCase();
      if (ELEMENT_PRESETS[code]) return code;
    }
    return null;
  }

  function makeParticles(preset, isHero) {
    const n = isHero ? preset.count + 3 : Math.max(3, Math.ceil(preset.count * 0.6));
    return Array.from({ length: n }, (_, i) => ({
      x: 0.14 + Math.random() * 0.72,
      y: 0.14 + Math.random() * 0.72,
      s: 0.7 + Math.random() * 0.75,
      vy: 0.003 + Math.random() * 0.0055,
      vx: (Math.random() - 0.5) * 0.003,
      phase: Math.random() * Math.PI * 2 + i * 0.9,
      rot: Math.random() * Math.PI * 2,
      col: preset.colors[i % preset.colors.length],
    }));
  }

  const io = ('IntersectionObserver' in window)
    ? new IntersectionObserver((entries) => {
        for (const e of entries) {
          const st = instances.get(e.target);
          if (!st) continue;
          if (e.isIntersecting) visibleSet.add(st);
          else visibleSet.delete(st);
        }
        ensureLoop();
      }, { rootMargin: '60px' })
    : null;

  function getHostSize(img) {
    if (img.classList.contains('m-sprite')) return [270, 270];
    if (img.classList.contains('reveal-img')) return [240, 240];
    if (img.closest('.boss-pedestal-stage')) return [215, 215];
    if (img.closest('.auc-spotlight-stage')) return [146, 146];
    if (img.closest('.dc-art-wrap')) return [150, 148];
    if (img.closest('.arena-unit-pedestal')) {
      const idx = Array.from(img.closest('.arena-formation-pedestals')?.children || []).indexOf(img.closest('.arena-unit-pedestal'));
      return idx === 1 ? [108, 108] : [96, 96];
    }
    if (img.closest('.my-team-slot-stage')) return [78, 78];
    if (img.classList.contains('wg-hab-dragon-sprite')) {
      const sibs = Array.from(img.parentElement?.children || []);
      const idx = sibs.indexOf(img);
      if (idx === 1) return [78, 78];
      if (idx >= 2) return [70, 70];
      return [86, 86];
    }
    return [120, 120];
  }

  function isElementVisibleInTab(el) {
    if (!el || !el.isConnected) return false;
    const panel = el.closest('.panel');
    if (panel && !panel.classList.contains('active')) return false;
    const modal = el.closest('.modal-bg');
    if (modal && !modal.classList.contains('open')) return false;
    return true;
  }

  function mountVfx(img) {
    if (!ENABLED || !img || instances.has(img)) return;
    if (!isElementVisibleInTab(img)) return;
    const src = img.getAttribute('src') || '';
    if (!src.includes('/assets/dragons/') || src.includes('/egg.webp')) return;

    const parent = img.parentElement;
    if (!parent || parent.classList.contains('dr-live-host')) return;

    const sibs = Array.from(parent.children);
    const isFlipped = img.classList.contains('wg-hab-dragon-sprite') && sibs.indexOf(img) === 1;
    const [w, h] = getHostSize(img);
    const host = document.createElement('span');
    host.className = 'dr-live-host' + (isFlipped ? ' is-flipped' : '');
    host.style.width = `${w}px`;
    host.style.height = `${h}px`;
    host.style.setProperty('--idle-delay', `${(-Math.random() * 3.2).toFixed(2)}s`);
    if (img.classList.contains('wg-hab-dragon-sprite')) host.style.margin = '0 -10px';
    else if (img.classList.contains('m-sprite')) host.style.margin = '0 auto';

    const canvas = document.createElement('canvas');
    canvas.className = 'dr-live-canvas';
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(w * 1.24 * dpr);
    canvas.height = Math.round(h * 1.24 * dpr);

    // Keep original crisp <img> 100% VISIBLE — ZERO distortion!
    parent.insertBefore(host, img);
    host.appendChild(img);
    host.appendChild(canvas);

    const code = resolveElementCode(src);
    const preset = (code && ELEMENT_PRESETS[code]) || ELEMENT_PRESETS.LI;
    const isHero = w >= 120;

    const st = {
      img,
      host,
      canvas,
      ctx: canvas.getContext('2d'),
      src,
      code,
      preset,
      isHero,
      particles: makeParticles(preset, isHero),
      attrObs: null,
    };

    const attrObs = new MutationObserver(() => {
      const nextSrc = img.getAttribute('src') || '';
      if (nextSrc && nextSrc !== st.src) {
        st.src = nextSrc;
        const nc = resolveElementCode(nextSrc);
        st.code = nc;
        st.preset = (nc && ELEMENT_PRESETS[nc]) || ELEMENT_PRESETS.LI;
        st.particles = makeParticles(st.preset, st.isHero);
      }
    });
    attrObs.observe(img, { attributes: true, attributeFilter: ['src'] });
    st.attrObs = attrObs;

    instances.set(img, st);
    if (io) io.observe(img);
    else visibleSet.add(st);
    ensureLoop();
  }

  function syncResolvedElements() {
    if (!window.ALL_DRAGONS || !window.ALL_DRAGONS.length) return;
    for (const st of instances.values()) {
      if (!st.code) {
        const nc = resolveElementCode(st.src);
        if (nc && ELEMENT_PRESETS[nc]) {
          st.code = nc;
          st.preset = ELEMENT_PRESETS[nc];
          st.particles = makeParticles(st.preset, st.isHero);
        }
      }
    }
  }

  function unmountAll() {
    for (const [img, st] of instances.entries()) {
      if (st.attrObs) st.attrObs.disconnect();
      if (io) io.unobserve(img);
      if (st.host && st.host.parentElement) {
        st.host.parentElement.insertBefore(img, st.host);
        st.host.remove();
      }
    }
    instances.clear();
    visibleSet.clear();
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
  }

  function drawSnowflake(ctx, x, y, r, rot, col) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(rot);
    ctx.strokeStyle = col;
    ctx.lineWidth = Math.max(1, r * 0.22);
    ctx.lineCap = 'round';
    for (let k = 0; k < 3; k++) {
      ctx.rotate(Math.PI / 3);
      ctx.beginPath();
      ctx.moveTo(-r, 0);
      ctx.lineTo(r, 0);
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawStarFlare(ctx, x, y, r, col) {
    ctx.save();
    ctx.translate(x, y);
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.moveTo(0, -r * 1.4);
    ctx.quadraticCurveTo(0, 0, r * 1.4, 0);
    ctx.quadraticCurveTo(0, 0, 0, r * 1.4);
    ctx.quadraticCurveTo(0, 0, -r * 1.4, 0);
    ctx.quadraticCurveTo(0, 0, 0, -r * 1.4);
    ctx.fill();
    ctx.restore();
  }

  function drawFlame(ctx, x, y, r, col) {
    ctx.save();
    ctx.translate(x, y);
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.moveTo(0, -r * 1.6);
    ctx.bezierCurveTo(r * 1.1, -r * 0.2, r * 0.9, r * 1.0, 0, r * 1.1);
    ctx.bezierCurveTo(-r * 0.9, r * 1.0, -r * 1.1, -r * 0.2, 0, -r * 1.6);
    ctx.fill();
    ctx.fillStyle = '#fef9c3';
    ctx.beginPath();
    ctx.arc(0, r * 0.3, r * 0.35, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function drawLeaf(ctx, x, y, r, rot, col) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(rot);
    ctx.fillStyle = col;
    ctx.beginPath();
    ctx.ellipse(0, 0, r * 1.35, r * 0.62, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  function drawLightningBolt(ctx, x, y, len, angle, col) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle);
    ctx.strokeStyle = col;
    ctx.lineWidth = Math.max(1.4, len * 0.08);
    ctx.lineJoin = 'miter';
    ctx.shadowColor = col;
    ctx.shadowBlur = 8;
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(len * 0.34, -len * 0.22);
    ctx.lineTo(len * 0.56, len * 0.14);
    ctx.lineTo(len, -len * 0.08);
    ctx.stroke();
    ctx.restore();
  }

  function drawVfxFrame(st, tSec) {
    const { ctx, canvas, preset } = st;
    if (!ctx) return;
    const cw = canvas.width;
    const ch = canvas.height;
    const unit = cw / 150;
    ctx.clearRect(0, 0, cw, ch);

    const kind = preset.kind;
    for (const p of st.particles) {
      let alpha = 0.5 + 0.42 * Math.abs(Math.sin(tSec * 2.2 + p.phase));

      if (kind === 'flame' || kind === 'ember') {
        p.y -= p.vy * 1.15;
        p.x += Math.sin(tSec * 3.1 + p.phase) * 0.0025;
        if (p.y < 0.08) { p.y = 0.88; p.x = 0.20 + Math.random() * 0.60; }
        ctx.globalAlpha = alpha * Math.min(1, p.y * 1.3);
        drawFlame(ctx, p.x * cw, p.y * ch, (kind === 'flame' ? 3.8 : 2.8) * p.s * unit, p.col);
      } else if (kind === 'bubble') {
        p.y -= p.vy * 0.85;
        p.x += Math.sin(tSec * 2.0 + p.phase) * 0.003;
        if (p.y < 0.10) { p.y = 0.86; p.x = 0.18 + Math.random() * 0.64; }
        const r = 4.2 * p.s * unit;
        const bx = p.x * cw, by = p.y * ch;
        ctx.globalAlpha = 0.65;
        ctx.strokeStyle = p.col;
        ctx.lineWidth = Math.max(1.2, unit);
        ctx.beginPath();
        ctx.arc(bx, by, r, 0, Math.PI * 2);
        ctx.stroke();
        ctx.fillStyle = '#ffffff';
        ctx.beginPath();
        ctx.arc(bx - r * 0.34, by - r * 0.34, r * 0.22, 0, Math.PI * 2);
        ctx.fill();
      } else if (kind === 'snowflake') {
        p.y += p.vy * 0.72;
        p.x += Math.sin(tSec * 1.4 + p.phase) * 0.0022;
        p.rot += 0.018;
        if (p.y > 0.90) { p.y = 0.08; p.x = 0.16 + Math.random() * 0.68; }
        ctx.globalAlpha = 0.78;
        drawSnowflake(ctx, p.x * cw, p.y * ch, 4.6 * p.s * unit, p.rot, p.col);
      } else if (kind === 'lightning') {
        const flash = Math.sin(tSec * 7.5 + p.phase * 3.1);
        if (flash > 0.62) {
          ctx.globalAlpha = (flash - 0.62) * 2.6;
          const bx = (0.20 + (Math.sin(p.phase + Math.floor(tSec * 4)) * 0.5 + 0.5) * 0.58) * cw;
          const by = (0.20 + (Math.cos(p.phase + Math.floor(tSec * 4)) * 0.5 + 0.5) * 0.55) * ch;
          drawLightningBolt(ctx, bx, by, 22 * p.s * unit, p.rot + Math.floor(tSec * 4), p.col);
        }
      } else if (kind === 'leaf') {
        p.y += p.vy * 0.55;
        p.x += Math.sin(tSec * 1.8 + p.phase) * 0.0035;
        p.rot += 0.03;
        if (p.y > 0.88) { p.y = 0.10; p.x = 0.15 + Math.random() * 0.70; }
        ctx.globalAlpha = 0.76;
        drawLeaf(ctx, p.x * cw, p.y * ch, 3.6 * p.s * unit, p.rot, p.col);
      } else if (kind === 'smoke') {
        p.y -= p.vy * 0.65;
        p.x += Math.sin(tSec * 1.3 + p.phase) * 0.0025;
        if (p.y < 0.10) { p.y = 0.86; p.x = 0.22 + Math.random() * 0.56; }
        const r = 10 * p.s * unit;
        const gx = p.x * cw, gy = p.y * ch;
        const g = ctx.createRadialGradient(gx, gy, 1, gx, gy, r);
        g.addColorStop(0, p.col);
        g.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.globalAlpha = 0.36 * p.y;
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(gx, gy, r, 0, Math.PI * 2);
        ctx.fill();
      } else if (kind === 'shard') {
        const ang = tSec * 0.85 + p.phase;
        const sx = (0.5 + Math.cos(ang) * 0.36) * cw;
        const sy = (0.55 + Math.sin(ang) * 0.24) * ch;
        const r = 4.2 * p.s * unit;
        ctx.save();
        ctx.translate(sx, sy);
        ctx.rotate(ang * 1.5);
        ctx.globalAlpha = 0.78;
        ctx.fillStyle = p.col;
        ctx.beginPath();
        ctx.moveTo(0, -r); ctx.lineTo(r * 0.7, 0); ctx.lineTo(0, r); ctx.lineTo(-r * 0.7, 0); ctx.closePath();
        ctx.fill();
        ctx.restore();
      } else if (kind === 'rune' || kind === 'halo') {
        const ang = tSec * 0.9 + p.phase;
        const rx = (0.5 + Math.cos(ang) * 0.36) * cw;
        const ry = (0.5 + Math.sin(ang * 1.2) * 0.32) * ch;
        const r = 4.5 * p.s * unit;
        ctx.globalAlpha = alpha * 0.85;
        ctx.strokeStyle = p.col;
        ctx.lineWidth = Math.max(1.2, unit);
        ctx.beginPath();
        ctx.arc(rx, ry, r, 0, Math.PI * 2);
        ctx.stroke();
      } else {
        // Light star flares / Chaos slashes
        const sx = (0.5 + Math.cos(tSec * 0.8 + p.phase) * 0.35) * cw;
        const sy = (0.48 + Math.sin(tSec * 1.1 + p.phase * 1.3) * 0.32) * ch;
        ctx.globalAlpha = alpha;
        drawStarFlare(ctx, sx, sy, 4.4 * p.s * unit, p.col);
      }
    }
    ctx.globalAlpha = 1;
  }

  function tick(nowMs) {
    if (!ENABLED || document.hidden) { rafId = 0; return; }
    syncResolvedElements();
    const tSec = nowMs * 0.001;
    for (const st of visibleSet) {
      if (!st.img.isConnected) {
        visibleSet.delete(st);
        instances.delete(st.img);
        if (st.attrObs) st.attrObs.disconnect();
        continue;
      }
      if (!isElementVisibleInTab(st.host)) continue;
      drawVfxFrame(st, tSec);
    }
    if (visibleSet.size > 0) rafId = requestAnimationFrame(tick);
    else rafId = 0;
  }

  function ensureLoop() {
    if (ENABLED && !document.hidden && !rafId && visibleSet.size > 0) {
      rafId = requestAnimationFrame(tick);
    }
  }

  let scanTimer = 0;
  function scanDragons() {
    if (!ENABLED) return;
    if (scanTimer) return;
    scanTimer = setTimeout(() => {
      scanTimer = 0;
      syncResolvedElements();
      document.querySelectorAll(TARGET_SELECTOR).forEach(mountVfx);
      ensureLoop();
    }, 60);
  }

  function updateToggleBtn() {
    const btn = document.getElementById('live-anim-toggle');
    if (!btn) return;
    btn.classList.toggle('active', ENABLED);
    btn.innerHTML = ENABLED
      ? `<span style="color:#34d399;">●</span> Hiệu Ứng Hệ: <b>BẬT</b>`
      : `<span style="color:#94a3b8;">○</span> Hiệu Ứng Hệ: <b>TẮT</b>`;
  }

  window.toggleLiveDragonAnim = function () {
    ENABLED = !ENABLED;
    localStorage.setItem(STORAGE_KEY, ENABLED ? '1' : '0');
    updateToggleBtn();
    if (ENABLED) scanDragons();
    else unmountAll();
  };

  window.refreshLiveDragons = scanDragons;

  function boot() {
    updateToggleBtn();
    const domObs = new MutationObserver(() => scanDragons());
    domObs.observe(document.body, { childList: true, subtree: true });
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) ensureLoop();
    });
    scanDragons();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
