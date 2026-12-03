/* Dragon Realm Webgame — AAA 2.5D Presentation Engine (Zero Image Distortion)
 * Features:
 * 1. Grounded contact shadow (inverse-synced with gentle hover/float) + elemental under-glow
 * 2. Alpha-clipped Silhouette Specular Foil & Rarity Rim-Light (C/R/VR/E/L/H/Shiny)
 * 3. Distinct 12-element Canvas VFX particles + burst on interaction
 * 4. 3-Layer 2.5D Parallax tracking (Modal Hero Showcase + Cards)
 * 5. Dragon City style Tap/Poke reaction (spring bounce, shockwave ring, elemental emote)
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
    FL: { kind: 'flame',     glow: '#fb923c', colors: ['#fef08a', '#fb923c', '#ef4444'], count: 7, emotes: ['🔥 Rực Cháy!', '🔥 Uy Dũng!'] },
    SE: { kind: 'bubble',    glow: '#38bdf8', colors: ['#e0f2fe', '#38bdf8', '#0284c7'], count: 8, emotes: ['💧 Dậy Sóng!', '🌊 Thuần Khiết!'] },
    NA: { kind: 'leaf',      glow: '#4ade80', colors: ['#4ade80', '#22c55e', '#a3e635'], count: 6, emotes: ['🌿 Sinh Khí!', '🍃 Khoan Khoái!'] },
    TE: { kind: 'shard',     glow: '#d97706', colors: ['#fbbf24', '#d97706', '#b45309'], count: 6, emotes: ['🪨 Vững Chãi!', '⛰️ Bất Khuất!'] },
    EL: { kind: 'lightning', glow: '#facc15', colors: ['#fef08a', '#facc15', '#38bdf8'], count: 3, emotes: ['⚡ Tích Điện!', '⚡ Sấm Rền!'] },
    IC: { kind: 'snowflake', glow: '#67e8f9', colors: ['#e0f2fe', '#67e8f9', '#bae6fd'], count: 7, emotes: ['❄️ Hàn Băng!', '❄️ Băng Giá!'] },
    LI: { kind: 'star',      glow: '#fde047', colors: ['#ffffff', '#fef08a', '#fbbf24'], count: 6, emotes: ['✨ Hào Quang!', '☀️ Thánh Khiết!'] },
    DA: { kind: 'smoke',     glow: '#a855f7', colors: ['#7c3aed', '#a855f7', '#4c1d95'], count: 6, emotes: ['🌑 Bóng Tối!', '🔮 Huyền Bí!'] },
    CH: { kind: 'slash',     glow: '#ec4899', colors: ['#f43f5e', '#ec4899', '#a855f7'], count: 5, emotes: ['🌀 Hỗn Mang!', '💥 Bùng Nổ!'] },
    TI: { kind: 'rune',      glow: '#2dd4bf', colors: ['#2dd4bf', '#5eead4', '#fde047'], count: 5, emotes: ['⏳ Thời Không!', '✨ Vượt Thời Gian!'] },
    PU: { kind: 'halo',      glow: '#7dd3fc', colors: ['#7dd3fc', '#f0f9ff', '#e0f2fe'], count: 6, emotes: ['💎 Tinh Khiết!', '✨ Thần Thánh!'] },
    PR: { kind: 'ember',     glow: '#f87171', colors: ['#f87171', '#ef4444', '#fb923c'], count: 8, emotes: ['🌋 Nguyên Thủy!', '🔥 Cổ Đại!'] },
  };

  const instances = new Map(); // img -> state
  const hostToState = new WeakMap();
  const visibleSet = new Set();
  let rafId = 0;

  function resolveDragonMeta(src, img) {
    const m = String(src || '').match(/\/assets\/dragons\/(\d{3})_/);
    const isShiny = !!(img && (img.classList.contains('shiny') || img.classList.contains('shiny-img')));
    if (!m) return { code: null, rarity: 'C', isShiny };
    const sid = m[1];
    const list = window.ALL_DRAGONS || [];
    const found = list.find(d => String(d.id) === sid);
    if (!found) return { code: null, rarity: 'C', isShiny };
    let code = null;
    if (Array.isArray(found.elements) && found.elements.length) {
      const c = String(found.elements[0].code || found.elements[0]).toUpperCase();
      if (ELEMENT_PRESETS[c]) code = c;
    }
    return { code, rarity: String(found.rarity || 'C').toUpperCase(), isShiny };
  }

  function applyHostMeta(st) {
    const meta = resolveDragonMeta(st.src, st.img);
    st.code = meta.code;
    st.rarity = meta.rarity;
    st.isShiny = meta.isShiny;
    st.preset = (meta.code && ELEMENT_PRESETS[meta.code]) || ELEMENT_PRESETS.LI;
    st.host.setAttribute('data-rarity', st.rarity);
    st.host.setAttribute('data-shiny', st.isShiny ? '1' : '0');
    st.host.style.setProperty('--el-col', st.preset.glow);
    const safeUrl = String(st.src || '').replace(/"/g, '\\"');
    st.host.style.setProperty('--dr-mask', `url("${safeUrl}")`);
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
    if (img.classList.contains('m-sprite')) return [252, 252];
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

  function triggerDragonPoke(host) {
    if (!host || REDUCE_MOTION) return;
    const st = hostToState.get(host);
    host.classList.remove('is-poked');
    void host.offsetWidth;
    host.classList.add('is-poked');
    setTimeout(() => host.classList.remove('is-poked'), 560);

    // Expanding elemental shockwave ring
    const ring = document.createElement('span');
    ring.className = 'dr-poke-ring';
    host.appendChild(ring);
    setTimeout(() => ring.remove(), 620);

    // Floating elemental reaction emote (avoid clutter on tiny island pads)
    const rect = host.getBoundingClientRect();
    if (rect.width >= 90) {
      const emotes = (st && st.preset && st.preset.emotes) || ['✨ Uy Nghi!'];
      const msg = emotes[Math.floor(Math.random() * emotes.length)];
      const tag = document.createElement('span');
      tag.className = 'dr-poke-emote';
      tag.textContent = msg;
      host.appendChild(tag);
      setTimeout(() => tag.remove(), 1100);
    }

    // Burst energy speed on VFX canvas briefly
    if (st) st.burstUntil = performance.now() + 900;
  }

  window.triggerDragonPoke = triggerDragonPoke;

  function mountVfx(img) {
    if (!ENABLED || !img || instances.has(img)) return;
    if (!isElementVisibleInTab(img)) return;
    const src = img.getAttribute('src') || '';
    if (!src.includes('/assets/dragons/') || src.includes('/egg.webp')) return;

    const parent = img.parentElement;
    if (!parent || parent.classList.contains('dr-sprite-stage') || parent.classList.contains('dr-live-host')) return;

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

    const shadow = document.createElement('span');
    shadow.className = 'dr-ground-shadow';

    const underGlow = document.createElement('span');
    underGlow.className = 'dr-under-glow';

    const stage = document.createElement('span');
    stage.className = 'dr-sprite-stage';

    const foil = document.createElement('span');
    foil.className = 'dr-foil-mask';

    const canvas = document.createElement('canvas');
    canvas.className = 'dr-live-canvas';
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(w * 1.24 * dpr);
    canvas.height = Math.round(h * 1.24 * dpr);

    // Keep original crisp <img> 100% VISIBLE & undistorted
    parent.insertBefore(host, img);
    stage.appendChild(img);
    stage.appendChild(foil);
    host.appendChild(shadow);
    host.appendChild(underGlow);
    host.appendChild(stage);
    host.appendChild(canvas);

    const isHero = w >= 120;
    const st = {
      img,
      host,
      stage,
      canvas,
      ctx: canvas.getContext('2d'),
      src,
      code: null,
      rarity: 'C',
      isShiny: false,
      preset: ELEMENT_PRESETS.LI,
      isHero,
      burstUntil: 0,
      particles: [],
      attrObs: null,
    };

    applyHostMeta(st);
    st.particles = makeParticles(st.preset, isHero);

    const attrObs = new MutationObserver(() => {
      const nextSrc = img.getAttribute('src') || '';
      const nextShiny = img.classList.contains('shiny') || img.classList.contains('shiny-img');
      if ((nextSrc && nextSrc !== st.src) || nextShiny !== st.isShiny) {
        st.src = nextSrc || st.src;
        applyHostMeta(st);
        st.particles = makeParticles(st.preset, st.isHero);
      }
    });
    attrObs.observe(img, { attributes: true, attributeFilter: ['src', 'class'] });
    st.attrObs = attrObs;

    // Interactive poke reaction (does not block parent habitat clicks)
    if (!img.classList.contains('wg-hab-dragon-sprite')) {
      host.addEventListener('click', (ev) => {
        if (host.closest('.dr-hero-showcase')) return; // handled by showcase click
        ev.stopPropagation();
        triggerDragonPoke(host);
      });
    } else {
      host.addEventListener('pointerdown', () => triggerDragonPoke(host), { passive: true });
    }

    instances.set(img, st);
    hostToState.set(host, st);
    if (io) io.observe(img);
    else visibleSet.add(st);
    ensureLoop();
  }

  function syncResolvedElements() {
    if (!window.ALL_DRAGONS || !window.ALL_DRAGONS.length) return;
    for (const st of instances.values()) {
      if (!st.code) {
        applyHostMeta(st);
        if (st.code) st.particles = makeParticles(st.preset, st.isHero);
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

  function drawVfxFrame(st, tSec, nowMs) {
    const { ctx, canvas, preset } = st;
    if (!ctx) return;
    const cw = canvas.width;
    const ch = canvas.height;
    const unit = cw / 150;
    const boost = nowMs < st.burstUntil ? 2.15 : 1;
    ctx.clearRect(0, 0, cw, ch);

    const kind = preset.kind;
    for (const p of st.particles) {
      let alpha = Math.min(1, (0.5 + 0.42 * Math.abs(Math.sin(tSec * 2.2 + p.phase))) * (boost > 1 ? 1.35 : 1));

      if (kind === 'flame' || kind === 'ember') {
        p.y -= p.vy * 1.15 * boost;
        p.x += Math.sin(tSec * 3.1 + p.phase) * 0.0025;
        if (p.y < 0.08) { p.y = 0.88; p.x = 0.20 + Math.random() * 0.60; }
        ctx.globalAlpha = alpha * Math.min(1, p.y * 1.3);
        drawFlame(ctx, p.x * cw, p.y * ch, (kind === 'flame' ? 3.8 : 2.8) * p.s * unit * (boost > 1 ? 1.2 : 1), p.col);
      } else if (kind === 'bubble') {
        p.y -= p.vy * 0.85 * boost;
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
        p.y += p.vy * 0.72 * boost;
        p.x += Math.sin(tSec * 1.4 + p.phase) * 0.0022;
        p.rot += 0.018 * boost;
        if (p.y > 0.90) { p.y = 0.08; p.x = 0.16 + Math.random() * 0.68; }
        ctx.globalAlpha = 0.78;
        drawSnowflake(ctx, p.x * cw, p.y * ch, 4.6 * p.s * unit, p.rot, p.col);
      } else if (kind === 'lightning') {
        const flash = Math.sin(tSec * 7.5 + p.phase * 3.1);
        if (flash > (boost > 1 ? 0.1 : 0.62)) {
          ctx.globalAlpha = Math.min(1, (flash - 0.1) * 2.1);
          const bx = (0.20 + (Math.sin(p.phase + Math.floor(tSec * 4)) * 0.5 + 0.5) * 0.58) * cw;
          const by = (0.20 + (Math.cos(p.phase + Math.floor(tSec * 4)) * 0.5 + 0.5) * 0.55) * ch;
          drawLightningBolt(ctx, bx, by, 22 * p.s * unit, p.rot + Math.floor(tSec * 4), p.col);
        }
      } else if (kind === 'leaf') {
        p.y += p.vy * 0.55 * boost;
        p.x += Math.sin(tSec * 1.8 + p.phase) * 0.0035;
        p.rot += 0.03 * boost;
        if (p.y > 0.88) { p.y = 0.10; p.x = 0.15 + Math.random() * 0.70; }
        ctx.globalAlpha = 0.76;
        drawLeaf(ctx, p.x * cw, p.y * ch, 3.6 * p.s * unit, p.rot, p.col);
      } else if (kind === 'smoke') {
        p.y -= p.vy * 0.65 * boost;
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
        const ang = tSec * 0.85 * (boost > 1 ? 1.8 : 1) + p.phase;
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
        const ang = tSec * 0.9 * (boost > 1 ? 1.8 : 1) + p.phase;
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
        const sx = (0.5 + Math.cos(tSec * 0.8 + p.phase) * 0.35) * cw;
        const sy = (0.48 + Math.sin(tSec * 1.1 + p.phase * 1.3) * 0.32) * ch;
        ctx.globalAlpha = alpha;
        drawStarFlare(ctx, sx, sy, 4.4 * p.s * unit * (boost > 1 ? 1.25 : 1), p.col);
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
      drawVfxFrame(st, tSec, nowMs);
    }
    if (visibleSet.size > 0) rafId = requestAnimationFrame(tick);
    else rafId = 0;
  }

  function ensureLoop() {
    if (ENABLED && !document.hidden && !rafId && visibleSet.size > 0) {
      rafId = requestAnimationFrame(tick);
    }
  }

  function initShowcaseInteractions() {
    if (REDUCE_MOTION) return;
    document.addEventListener('pointermove', (e) => {
      if (e.pointerType === 'touch') return;
      const sc = e.target && e.target.closest ? e.target.closest('.dr-hero-showcase') : null;
      if (!sc) return;
      const r = sc.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const px = ((e.clientX - r.left) / r.width - 0.5) * 2;
      const py = ((e.clientY - r.top) / r.height - 0.5) * 2;
      sc.style.setProperty('--px', px.toFixed(3));
      sc.style.setProperty('--py', py.toFixed(3));
      const host = sc.querySelector('.dr-live-host');
      if (host) {
        host.style.setProperty('--px', px.toFixed(3));
        host.style.setProperty('--py', py.toFixed(3));
      }
    }, { passive: true });

    document.addEventListener('pointerout', (e) => {
      const sc = e.target && e.target.closest ? e.target.closest('.dr-hero-showcase') : null;
      if (!sc) return;
      if (!e.relatedTarget || !sc.contains(e.relatedTarget)) {
        sc.style.setProperty('--px', '0');
        sc.style.setProperty('--py', '0');
        const host = sc.querySelector('.dr-live-host');
        if (host) {
          host.style.setProperty('--px', '0');
          host.style.setProperty('--py', '0');
        }
      }
    });

    document.addEventListener('click', (e) => {
      const sc = e.target && e.target.closest ? e.target.closest('.dr-hero-showcase') : null;
      if (!sc) return;
      const host = sc.querySelector('.dr-live-host');
      if (host) triggerDragonPoke(host);
    });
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
    initShowcaseInteractions();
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
