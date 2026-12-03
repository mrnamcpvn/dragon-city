/* Dragon Realm Webgame — Live2D-style Real-Time Dragon Wing-Flap, Breathing & Elemental VFX Engine
 * Webgame-only (0 MB extra assets, Discord bot untouched).
 * Uses non-destructive Canvas 2D mesh-strip deformation + elemental particles over transparent RGBA dragon sprites.
 */
(function () {
  const REDUCE_MOTION = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
  const STORAGE_KEY = 'dr_live_dragon_anim';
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
    '.hub-champion-spotlight img',
    '.d-img-wrap img',
  ].join(', ');

  const ELEMENT_VFX = {
    fire:     { colors: ['#fb923c', '#facc15', '#ef4444'], mode: 'rise',   speed: 1.05, glow: 'rgba(249,115,22,0.45)' },
    flame:    { colors: ['#fb923c', '#facc15', '#ef4444'], mode: 'rise',   speed: 1.05, glow: 'rgba(249,115,22,0.45)' },
    sea:      { colors: ['#38bdf8', '#7dd3fc', '#e0f2fe'], mode: 'bubble', speed: 0.85, glow: 'rgba(56,189,248,0.42)' },
    water:    { colors: ['#38bdf8', '#7dd3fc', '#e0f2fe'], mode: 'bubble', speed: 0.85, glow: 'rgba(56,189,248,0.42)' },
    nature:   { colors: ['#4ade80', '#bef264', '#fef08a'], mode: 'orbit',  speed: 0.78, glow: 'rgba(74,222,128,0.40)' },
    terra:    { colors: ['#fbbf24', '#d97706', '#fde68a'], mode: 'orbit',  speed: 0.72, glow: 'rgba(217,119,6,0.38)' },
    earth:    { colors: ['#fbbf24', '#d97706', '#fde68a'], mode: 'orbit',  speed: 0.72, glow: 'rgba(217,119,6,0.38)' },
    electric: { colors: ['#fef08a', '#facc15', '#38bdf8'], mode: 'spark',  speed: 1.25, glow: 'rgba(250,204,21,0.48)' },
    ice:      { colors: ['#bae6fd', '#e0f2fe', '#67e8f9'], mode: 'fall',   speed: 0.75, glow: 'rgba(103,232,249,0.45)' },
    metal:    { colors: ['#e2e8f0', '#94a3b8', '#fef08a'], mode: 'spark',  speed: 0.90, glow: 'rgba(226,232,240,0.40)' },
    dark:     { colors: ['#a855f7', '#c084fc', '#6366f1'], mode: 'rise',   speed: 0.92, glow: 'rgba(168,85,247,0.48)' },
    light:    { colors: ['#fef08a', '#ffffff', '#fbbf24'], mode: 'orbit',  speed: 0.88, glow: 'rgba(254,240,138,0.50)' },
    pure:     { colors: ['#f9a8d4', '#fef08a', '#7dd3fc'], mode: 'orbit',  speed: 0.92, glow: 'rgba(244,114,182,0.45)' },
    primal:   { colors: ['#fb7185', '#f97316', '#fde047'], mode: 'rise',   speed: 1.08, glow: 'rgba(244,63,94,0.45)' },
    time:     { colors: ['#38bdf8', '#c084fc', '#fef08a'], mode: 'orbit',  speed: 1.00, glow: 'rgba(125,211,252,0.48)' },
    chaos:    { colors: ['#f43f5e', '#a855f7', '#fbbf24'], mode: 'spark',  speed: 1.15, glow: 'rgba(192,132,252,0.50)' },
    default:  { colors: ['#f6d58e', '#fef0c7', '#c084fc'], mode: 'orbit',  speed: 0.85, glow: 'rgba(229,184,92,0.38)' },
  };

  const instances = new Map(); // img -> state
  const visibleSet = new Set();
  const imgCache = new Map(); // url -> HTMLImageElement
  let rafId = 0;

  function resolveElementKey(src) {
    const m = String(src || '').match(/\/assets\/dragons\/(\d{3})_/);
    if (!m) return 'default';
    const sid = m[1];
    const list = window.ALL_DRAGONS || [];
    const found = list.find(d => String(d.id) === sid);
    if (found && Array.isArray(found.elements) && found.elements.length) {
      const code = String(found.elements[0].code || found.elements[0]).toLowerCase();
      if (ELEMENT_VFX[code]) return code;
    }
    return 'default';
  }

  function loadSprite(url, cb) {
    let cached = imgCache.get(url);
    if (!cached) {
      cached = new Image();
      cached.crossOrigin = 'anonymous';
      cached.decoding = 'async';
      cached.src = url;
      imgCache.set(url, cached);
    }
    if (cached.complete && cached.naturalWidth > 0) cb(cached);
    else cached.addEventListener('load', () => cb(cached), { once: true });
  }

  function makeParticles(count, vfx) {
    return Array.from({ length: count }, () => ({
      x: 0.16 + Math.random() * 0.68,
      y: 0.18 + Math.random() * 0.68,
      r: 1.3 + Math.random() * 2.2,
      vx: (Math.random() - 0.5) * 0.004,
      vy: (Math.random() * 0.006 + 0.003),
      phase: Math.random() * Math.PI * 2,
      col: vfx.colors[Math.floor(Math.random() * vfx.colors.length)],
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
      }, { rootMargin: '80px' })
    : null;

  function getHostSize(img) {
    if (img.classList.contains('m-sprite')) return [270, 270];
    if (img.classList.contains('reveal-img')) return [240, 240];
    if (img.closest('.boss-pedestal-stage')) return [215, 215];
    if (img.closest('.auc-spotlight-stage')) return [146, 146];
    if (img.closest('.dc-art-wrap')) return [150, 148];
    if (img.closest('.d-img-wrap')) return [146, 146];
    if (img.closest('.arena-unit-pedestal')) {
      const idx = Array.from(img.closest('.arena-formation-pedestals')?.children || []).indexOf(img.closest('.arena-unit-pedestal'));
      return idx === 1 ? [108, 108] : [96, 96];
    }
    if (img.closest('.my-team-slot-stage')) return [78, 78];
    if (img.closest('.hub-champion-spotlight')) return [58, 58];
    if (img.classList.contains('wg-hab-dragon-sprite')) {
      const sibs = Array.from(img.parentElement?.children || []);
      const idx = sibs.indexOf(img);
      if (idx === 1) return [78, 78];
      if (idx >= 2) return [70, 70];
      return [86, 86];
    }
    const cs = window.getComputedStyle(img);
    const w = Math.max(54, Math.round(img.clientWidth || parseFloat(cs.width) || 120));
    const h = Math.max(54, Math.round(img.clientHeight || parseFloat(cs.height) || 120));
    return [w, h];
  }

  function mountDragon(img) {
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
    host.className = 'dr-live-host';
    host.style.width = `${w}px`;
    host.style.height = `${h}px`;
    if (img.classList.contains('wg-hab-dragon-sprite')) {
      host.style.margin = '0 -10px';
    } else if (img.classList.contains('m-sprite')) {
      host.style.margin = '0 auto';
    }

    const canvas = document.createElement('canvas');
    canvas.className = 'dr-live-canvas';
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    // Give extra breathing/particle headroom around sprite
    const padRatio = 1.24;
    canvas.width = Math.round(w * padRatio * dpr);
    canvas.height = Math.round(h * padRatio * dpr);

    parent.insertBefore(host, img);
    host.appendChild(img);
    host.appendChild(canvas);
    img.classList.add('dr-live-img-hidden');

    const elKey = resolveElementKey(src);
    const vfx = ELEMENT_VFX[elKey] || ELEMENT_VFX.default;
    const isHeroSize = w >= 120;

    const st = {
      img,
      host,
      canvas,
      ctx: canvas.getContext('2d'),
      src,
      sprite: null,
      vfx,
      isShiny: img.classList.contains('shiny') || img.classList.contains('shiny-img'),
      isFlipped,
      isHeroSize,
      phase: Math.random() * Math.PI * 2,
      speed: (0.9 + Math.random() * 0.25) * vfx.speed,
      boost: 0,
      particles: makeParticles(isHeroSize ? 10 : 5, vfx),
      attrObs: null,
    };

    loadSprite(src, (sp) => { st.sprite = sp; });

    // Watch src / shiny class changes (e.g., Dragon Detail modal Baby/Warrior/Lord/Shiny buttons)
    const attrObs = new MutationObserver(() => {
      const nextSrc = img.getAttribute('src') || '';
      st.isShiny = img.classList.contains('shiny') || img.classList.contains('shiny-img');
      if (nextSrc && nextSrc !== st.src) {
        st.src = nextSrc;
        st.vfx = ELEMENT_VFX[resolveElementKey(nextSrc)] || ELEMENT_VFX.default;
        st.particles = makeParticles(st.isHeroSize ? 10 : 5, st.vfx);
        st.boost = 1.0;
        loadSprite(nextSrc, (sp) => { st.sprite = sp; });
      }
    });
    attrObs.observe(img, { attributes: true, attributeFilter: ['src', 'class'] });
    st.attrObs = attrObs;

    // Tactile hover/click roar boost
    host.addEventListener('pointerenter', () => { st.boost = Math.min(1.0, st.boost + 0.65); });
    host.addEventListener('click', () => { st.boost = 1.0; });

    instances.set(img, st);
    if (io) io.observe(img);
    else visibleSet.add(st);
    ensureLoop();
  }

  function unmountAll() {
    for (const [img, st] of instances.entries()) {
      if (st.attrObs) st.attrObs.disconnect();
      if (io) io.unobserve(img);
      img.classList.remove('dr-live-img-hidden');
      if (st.host && st.host.parentElement) {
        st.host.parentElement.insertBefore(img, st.host);
        st.host.remove();
      }
    }
    instances.clear();
    visibleSet.clear();
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
  }

  function drawDragonFrame(st, tSec) {
    const { ctx, canvas, sprite, vfx, isShiny, isFlipped } = st;
    if (!ctx || !sprite || !sprite.naturalWidth) return;

    const cw = canvas.width;
    const ch = canvas.height;
    ctx.clearRect(0, 0, cw, ch);

    // Decay interactive boost smoothly
    if (st.boost > 0.005) st.boost *= 0.94;
    else st.boost = 0;

    const boostMul = 1 + st.boost * 1.15;
    const t = tSec * 2.55 * st.speed + st.phase;
    const flap = Math.sin(t);                       // Wingbeat cycle
    const breath = Math.sin(t * 0.72 + 0.8);        // Slow organic breathing
    const sway = Math.sin(t * 0.48) * 0.022;        // Subtle body tilt

    const marginX = cw * 0.10;
    const marginY = ch * 0.11;
    const drawW = cw - marginX * 2;
    const drawH = ch - marginY * 2;

    // Aerodynamic lift: wings push down -> body rises smoothly
    const bodyLift = -flap * (ch * 0.026) * boostMul;

    // Soft ground shadow beneath floating dragon
    ctx.save();
    const shadowScale = 1 - flap * 0.08;
    const sg = ctx.createRadialGradient(cw * 0.5, ch * 0.91, 2, cw * 0.5, ch * 0.91, drawW * 0.34 * shadowScale);
    sg.addColorStop(0, 'rgba(0, 0, 0, 0.42)');
    sg.addColorStop(1, 'rgba(0, 0, 0, 0)');
    ctx.fillStyle = sg;
    ctx.beginPath();
    ctx.ellipse(cw * 0.5, ch * 0.91, drawW * 0.34 * shadowScale, ch * 0.055, 0, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();

    // Draw 18-strip Live2D mesh deformation (wings flap & bend outward, torso breathes!)
    const STRIPS = 18;
    const sw = sprite.naturalWidth;
    const sh = sprite.naturalHeight;
    const srcStripW = sw / STRIPS;
    const dstStripW = drawW / STRIPS;

    ctx.save();
    ctx.translate(cw * 0.5, ch * 0.5 + bodyLift);
    if (isFlipped) ctx.scale(-1, 1);
    ctx.rotate(sway);

    if (isShiny) {
      ctx.filter = 'hue-rotate(24deg) saturate(1.26) drop-shadow(0 0 8px rgba(56,189,248,0.6))';
    } else if (st.boost > 0.1) {
      ctx.filter = `brightness(${(1 + st.boost * 0.22).toFixed(2)}) drop-shadow(0 0 10px ${vfx.glow})`;
    }

    const halfW = drawW * 0.5;
    const halfH = drawH * 0.5;

    for (let i = 0; i < STRIPS; i++) {
      // Normalized horizontal coordinate: -1 (left wingtip) -> 0 (torso) -> +1 (right wingtip)
      const nx = ((i + 0.5) / STRIPS) * 2 - 1;
      const absX = Math.abs(nx);

      // Wing zone starts past |nx| > 0.22 with non-linear tip whip
      const wingFactor = absX > 0.22 ? Math.pow((absX - 0.22) / 0.78, 1.48) : 0;
      const tipLag = Math.sin(t - absX * 0.65);

      // Wing strips lift & drop organically; torso gently breathes
      const stripDy = wingFactor * tipLag * (drawH * 0.072) * boostMul;
      const torsoBreath = (1 - wingFactor) * breath * (drawH * 0.016);
      const stripScaleY = 1 + (1 - wingFactor) * breath * 0.028 - wingFactor * flap * 0.045 * boostMul;

      // Slight 3D foreshortening on wing tips during downstroke
      const squeezeX = 1 - wingFactor * Math.max(0, flap) * 0.065;
      const dx = -halfW + i * dstStripW * squeezeX + (halfW * (1 - squeezeX) * (nx > 0 ? 0.12 : -0.12));
      const dw = dstStripW * squeezeX + 1.1; // +1.1px overlap eliminates subpixel seams
      const dh = drawH * stripScaleY;
      const dy = -dh * 0.5 + stripDy - torsoBreath;

      ctx.drawImage(
        sprite,
        i * srcStripW, 0, srcStripW, sh,
        dx, dy, dw, dh
      );
    }
    ctx.restore();

    // Draw Live Elemental VFX Particles (Embers, Bubbles, Snowflakes, Sparks, Shiny Stars)
    ctx.save();
    for (const p of st.particles) {
      if (vfx.mode === 'rise') {
        p.y -= p.vy * (0.7 + st.boost * 0.9);
        p.x += Math.sin(tSec * 2.2 + p.phase) * 0.0022;
        if (p.y < 0.08) { p.y = 0.86; p.x = 0.2 + Math.random() * 0.6; }
      } else if (vfx.mode === 'fall') {
        p.y += p.vy * 0.75;
        p.x += Math.sin(tSec * 1.6 + p.phase) * 0.002;
        if (p.y > 0.90) { p.y = 0.10; p.x = 0.18 + Math.random() * 0.64; }
      } else if (vfx.mode === 'bubble') {
        p.y -= p.vy * 0.65;
        p.x += Math.sin(tSec * 1.8 + p.phase) * 0.0028;
        if (p.y < 0.12) { p.y = 0.84; p.x = 0.2 + Math.random() * 0.6; }
      } else if (vfx.mode === 'spark') {
        p.phase += 0.08;
        p.x = 0.5 + Math.cos(tSec * 2.6 + p.phase) * (0.28 + 0.10 * Math.sin(p.phase * 2));
        p.y = 0.48 + Math.sin(tSec * 3.1 + p.phase * 1.3) * 0.28;
      } else {
        // Gentle orbital fireflies / arcane motes
        p.x = 0.5 + Math.cos(tSec * 0.95 + p.phase) * (0.30 + 0.08 * Math.sin(tSec + p.phase));
        p.y = 0.48 + Math.sin(tSec * 1.25 + p.phase * 1.4) * 0.30;
      }

      const alpha = 0.42 + 0.45 * Math.abs(Math.sin(tSec * 2.4 + p.phase));
      const px = p.x * cw;
      const py = p.y * ch;
      const pr = p.r * (cw / 160);

      ctx.globalAlpha = alpha;
      if (vfx.mode === 'bubble') {
        ctx.strokeStyle = p.col;
        ctx.lineWidth = Math.max(1, pr * 0.45);
        ctx.beginPath();
        ctx.arc(px, py, Math.max(1.5, pr * 1.2), 0, Math.PI * 2);
        ctx.stroke();
      } else {
        ctx.fillStyle = isShiny && Math.sin(p.phase) > 0 ? '#7dd3fc' : p.col;
        ctx.beginPath();
        ctx.arc(px, py, Math.max(1.2, pr), 0, Math.PI * 2);
        ctx.fill();
      }
    }
    ctx.restore();
  }

  function isElementVisibleInTab(el) {
    if (!el || !el.isConnected) return false;
    const panel = el.closest('.panel');
    if (panel && !panel.classList.contains('active')) return false;
    const modal = el.closest('.modal-bg');
    if (modal && !modal.classList.contains('open')) return false;
    return true;
  }

  function tick(nowMs) {
    if (!ENABLED || document.hidden) {
      rafId = 0;
      return;
    }
    const tSec = nowMs * 0.001;
    let activeCount = 0;

    for (const st of visibleSet) {
      if (!st.img.isConnected) {
        visibleSet.delete(st);
        instances.delete(st.img);
        if (st.attrObs) st.attrObs.disconnect();
        continue;
      }
      if (!isElementVisibleInTab(st.host)) continue;
      drawDragonFrame(st, tSec);
      activeCount++;
    }

    if (visibleSet.size > 0) {
      rafId = requestAnimationFrame(tick);
    } else {
      rafId = 0;
    }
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
      document.querySelectorAll(TARGET_SELECTOR).forEach(mountDragon);
      ensureLoop();
    }, 60);
  }

  function updateToggleBtn() {
    const btn = document.getElementById('live-anim-toggle');
    if (!btn) return;
    btn.classList.toggle('active', ENABLED);
    btn.innerHTML = ENABLED
      ? `<span style="color:#34d399;">●</span> Rồng Động 60fps: <b>BẬT</b>`
      : `<span style="color:#94a3b8;">○</span> Rồng Động 60fps: <b>TẮT</b>`;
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
