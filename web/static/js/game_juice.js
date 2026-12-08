/* Dragon Realm — AAA Game Juice Engine (60fps Canvas VFX + Procedural Web Audio RPG SFX) */
(function () {
  'use strict';

  const REDUCED_MOTION = () =>
    window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ==================== 1. PROCEDURAL WEB AUDIO RPG SOUND ENGINE ====================
  const SOUND_PREF_KEY = 'dr_sfx_enabled';
  let audioCtx = null;
  let sfxEnabled = (() => {
    try { return localStorage.getItem(SOUND_PREF_KEY) !== '0'; } catch (_) { return true; }
  })();

  function getAudioCtx() {
    if (!sfxEnabled) return null;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      if (!audioCtx) audioCtx = new AC();
      if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
      return audioCtx;
    } catch (_) {
      return null;
    }
  }

  function tone(ctx, freq, dur, type, vol, delay = 0, slideTo = null) {
    const t0 = ctx.currentTime + delay;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = type || 'sine';
    osc.frequency.setValueAtTime(freq, t0);
    if (slideTo) osc.frequency.exponentialRampToValueAtTime(slideTo, t0 + dur);
    gain.gain.setValueAtTime(0.0001, t0);
    gain.gain.linearRampToValueAtTime(vol, t0 + Math.min(0.018, dur * 0.25));
    gain.gain.exponentialRampToValueAtTime(0.0001, t0 + dur);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(t0);
    osc.stop(t0 + dur + 0.02);
  }

  let bgmTimer = null;
  let bgmEnabled = false;
  const BGM_NOTES = [261.63, 293.66, 329.63, 392.00, 440.00, 523.25, 587.33, 659.25]; // C major pentatonic fantasy harp

  function playBgmPluck() {
    if (!bgmEnabled || document.hidden) return;
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      if (!audioCtx) audioCtx = new AC();
      if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
      const ctx = audioCtx;
      const now = ctx.currentTime;
      const freq = BGM_NOTES[Math.floor(Math.random() * BGM_NOTES.length)];
      const osc = ctx.createOscillator();
      const filt = ctx.createBiquadFilter();
      const gain = ctx.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(freq, now);
      filt.type = 'lowpass';
      filt.frequency.setValueAtTime(920, now);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.linearRampToValueAtTime(0.026, now + 0.08);
      gain.gain.exponentialRampToValueAtTime(0.0001, now + 2.2);
      osc.connect(filt);
      filt.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 2.3);
      // Occasional warm deep drone fifth
      if (Math.random() < 0.35) {
        const pad = ctx.createOscillator();
        const pg = ctx.createGain();
        pad.type = 'sine';
        pad.frequency.setValueAtTime(freq * 0.5, now);
        pg.gain.setValueAtTime(0.0001, now);
        pg.gain.linearRampToValueAtTime(0.018, now + 0.5);
        pg.gain.exponentialRampToValueAtTime(0.0001, now + 3.4);
        pad.connect(pg);
        pg.connect(ctx.destination);
        pad.start(now);
        pad.stop(now + 3.5);
      }
    } catch (_) {}
  }

  const DragonAudio = {
    isEnabled: () => sfxEnabled,
    isBgmEnabled: () => bgmEnabled,
    toggleBgm() {
      bgmEnabled = !bgmEnabled;
      if (bgmTimer) { clearInterval(bgmTimer); bgmTimer = null; }
      if (bgmEnabled) {
        playBgmPluck();
        bgmTimer = setInterval(playBgmPluck, 1350);
      }
      document.querySelectorAll('[data-bgm-toggle]').forEach(btn => {
        btn.classList.toggle('muted', !bgmEnabled);
        btn.classList.toggle('active', bgmEnabled);
        btn.title = bgmEnabled ? 'Nhạc nền Fantasy: BẬT (bấm để tắt)' : 'Nhạc nền Fantasy: TẮT (bấm để bật)';
        btn.innerHTML = bgmEnabled
          ? `<span>🎵</span><span>BGM: BẬT</span>`
          : `<span>🎵</span><span>BGM</span>`;
      });
      return bgmEnabled;
    },
    toggle() {
      sfxEnabled = !sfxEnabled;
      try { localStorage.setItem(SOUND_PREF_KEY, sfxEnabled ? '1' : '0'); } catch (_) {}
      if (sfxEnabled) this.play('click');
      document.querySelectorAll('[data-sfx-toggle]').forEach(btn => {
        btn.classList.toggle('muted', !sfxEnabled);
        btn.title = sfxEnabled ? 'Âm thanh Game: BẬT (bấm để tắt)' : 'Âm thanh Game: TẮT (bấm để bật)';
        btn.innerHTML = sfxEnabled
          ? `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg><span>SFX</span>`
          : `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg><span>Tắt</span>`;
      });
      return sfxEnabled;
    },
    play(name) {
      const ctx = getAudioCtx();
      if (!ctx) return;
      switch (name) {
        case 'click':
          tone(ctx, 540, 0.055, 'triangle', 0.06, 0, 720);
          break;
        case 'tab':
          tone(ctx, 360, 0.08, 'sine', 0.055, 0, 580);
          tone(ctx, 720, 0.09, 'triangle', 0.04, 0.035, 920);
          break;
        case 'shrine':
          tone(ctx, 440, 0.16, 'sine', 0.06, 0, 660);
          tone(ctx, 880, 0.22, 'triangle', 0.045, 0.04, 1320);
          break;
        case 'coin':
          tone(ctx, 1175, 0.10, 'sine', 0.075, 0, 1568);
          tone(ctx, 1568, 0.16, 'sine', 0.065, 0.055, 2093);
          tone(ctx, 2093, 0.20, 'triangle', 0.04, 0.11, 2349);
          break;
        case 'plant':
          tone(ctx, 320, 0.09, 'sine', 0.07, 0, 520);
          tone(ctx, 640, 0.12, 'triangle', 0.05, 0.05, 860);
          break;
        case 'harvest':
          [523.25, 659.25, 783.99, 1046.5].forEach((f, i) =>
            tone(ctx, f, 0.18, 'triangle', 0.06, i * 0.055)
          );
          break;
        case 'upgrade':
          [392, 523.25, 659.25, 783.99, 1046.5].forEach((f, i) =>
            tone(ctx, f, 0.24, i % 2 === 0 ? 'triangle' : 'sine', 0.065, i * 0.055)
          );
          break;
        case 'ascend':
          [261.63, 329.63, 392, 523.25, 659.25, 783.99, 1046.5].forEach((f, i) =>
            tone(ctx, f, 0.36, 'triangle', 0.075, i * 0.06)
          );
          break;
        case 'hit':
          tone(ctx, 185, 0.09, 'sawtooth', 0.075, 0, 72);
          tone(ctx, 320, 0.06, 'triangle', 0.05, 0.015, 110);
          break;
        case 'crit':
          tone(ctx, 220, 0.14, 'sawtooth', 0.09, 0, 68);
          tone(ctx, 880, 0.16, 'triangle', 0.075, 0.02, 1320);
          tone(ctx, 1320, 0.22, 'sine', 0.06, 0.06, 1760);
          break;
        case 'ritual':
          [261.63, 329.63, 392, 493.88, 587.33, 783.99].forEach((f, i) =>
            tone(ctx, f, 0.22, 'sine', 0.045 + i * 0.006, i * 0.12, f * 1.06)
          );
          break;
        case 'error':
          tone(ctx, 210, 0.14, 'sawtooth', 0.045, 0, 145);
          break;
        case 'card_deal':
          tone(ctx, 320, 0.06, 'triangle', 0.045, 0, 680);
          tone(ctx, 920, 0.04, 'sine', 0.03, 0.015, 520);
          break;
        case 'card_hover':
          tone(ctx, 760, 0.032, 'sine', 0.025, 0, 940);
          break;
        case 'card_play':
          tone(ctx, 190, 0.085, 'triangle', 0.08, 0, 110);
          tone(ctx, 520, 0.11, 'sine', 0.055, 0.02, 880);
          break;
        case 'shield_break':
          tone(ctx, 1480, 0.09, 'sawtooth', 0.06, 0, 620);
          tone(ctx, 2240, 0.14, 'triangle', 0.055, 0.025, 980);
          tone(ctx, 320, 0.16, 'sine', 0.07, 0.04, 120);
          break;
        case 'dodge':
          tone(ctx, 480, 0.12, 'sine', 0.05, 0, 1120);
          tone(ctx, 960, 0.09, 'triangle', 0.035, 0.04, 1480);
          break;
        case 'heal':
          [523.25, 659.25, 783.99, 1046.5].forEach((f, i) =>
            tone(ctx, f, 0.19, 'sine', 0.05, i * 0.045)
          );
          break;
        case 'ko_shatter':
          tone(ctx, 130, 0.28, 'sawtooth', 0.095, 0, 42);
          tone(ctx, 420, 0.18, 'triangle', 0.065, 0.03, 95);
          tone(ctx, 1260, 0.14, 'sine', 0.045, 0.06, 340);
          break;
        case 'victory':
          [392, 523.25, 659.25, 783.99, 1046.5].forEach((f, i) =>
            tone(ctx, f, 0.32, i % 2 === 0 ? 'triangle' : 'sine', 0.075, i * 0.075)
          );
          break;
        case 'defeat':
          [392, 349.23, 311.13, 261.63].forEach((f, i) =>
            tone(ctx, f, 0.34, 'triangle', 0.06, i * 0.11, f * 0.94)
          );
          break;
      }
    },
  };

  // ==================== 2. GLOBAL SCREEN-SPACE VFX OVERLAY (BURSTS, COINS, TEXT) ====================
  let fxLayer = null;
  function ensureFxLayer() {
    if (fxLayer && document.body.contains(fxLayer)) return fxLayer;
    fxLayer = document.createElement('div');
    fxLayer.id = 'dragon-fx-overlay';
    fxLayer.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:9999;overflow:hidden;';
    document.body.appendChild(fxLayer);
    return fxLayer;
  }

  function hexToRgba(hex, alpha) {
    if (!hex || typeof hex !== 'string') return `rgba(251,191,36,${alpha})`;
    const clean = hex.replace('#', '').trim();
    if (clean.length === 3) {
      const r = parseInt(clean[0] + clean[0], 16);
      const g = parseInt(clean[1] + clean[1], 16);
      const b = parseInt(clean[2] + clean[2], 16);
      return `rgba(${r},${g},${b},${alpha})`;
    }
    if (clean.length === 6) {
      const r = parseInt(clean.slice(0, 2), 16);
      const g = parseInt(clean.slice(2, 4), 16);
      const b = parseInt(clean.slice(4, 6), 16);
      return `rgba(${r},${g},${b},${alpha})`;
    }
    return `rgba(251,191,36,${alpha})`;
  }

  function centerOf(target) {
    if (!target) return { x: window.innerWidth * 0.5, y: window.innerHeight * 0.45 };
    if (typeof target === 'object' && typeof target.x === 'number') return target;
    if (target instanceof Element) {
      const r = target.getBoundingClientRect();
      return { x: r.left + r.width * 0.5, y: r.top + r.height * 0.5 };
    }
    return { x: window.innerWidth * 0.5, y: window.innerHeight * 0.45 };
  }

  const DragonFX = {
    burst(target, color = '#fbbf24', count = 24) {
      if (REDUCED_MOTION()) return;
      const layer = ensureFxLayer();
      const { x, y } = centerOf(target);

      // Expanding arcane shockwave ring
      const ring = document.createElement('div');
      ring.className = 'dfx-shockwave';
      ring.style.left = `${x}px`;
      ring.style.top = `${y}px`;
      ring.style.borderColor = color;
      ring.style.boxShadow = `0 0 24px ${color}, inset 0 0 14px ${color}`;
      layer.appendChild(ring);
      setTimeout(() => ring.remove(), 680);

      // Radial sparkling particle shower
      const n = Math.min(36, Math.max(8, count));
      for (let i = 0; i < n; i++) {
        const p = document.createElement('div');
        const angle = (Math.PI * 2 * i) / n + (Math.random() - 0.5) * 0.4;
        const dist = 42 + Math.random() * 96;
        const dx = Math.cos(angle) * dist;
        const dy = Math.sin(angle) * dist - 14;
        const sz = 4 + Math.random() * 5.5;
        p.className = 'dfx-spark';
        p.style.cssText = `left:${x}px;top:${y}px;width:${sz}px;height:${sz}px;background:${i % 3 === 0 ? '#fff7d6' : color};box-shadow:0 0 10px ${color};--dx:${dx.toFixed(1)}px;--dy:${dy.toFixed(1)}px;animation-duration:${(0.52 + Math.random() * 0.34).toFixed(2)}s;`;
        layer.appendChild(p);
        setTimeout(() => p.remove(), 920);
      }
    },

    floatText(target, text, color = '#fde047') {
      const layer = ensureFxLayer();
      const { x, y } = centerOf(target);
      const el = document.createElement('div');
      el.className = 'dfx-float-text';
      el.textContent = text;
      el.style.left = `${x}px`;
      el.style.top = `${y - 12}px`;
      el.style.color = color;
      el.style.textShadow = `0 2px 10px rgba(0,0,0,0.9), 0 0 18px ${hexToRgba(color, 0.75)}`;
      layer.appendChild(el);
      setTimeout(() => el.remove(), 1150);
    },

    flyResource(fromTarget, destSelector, color = '#fbbf24', count = 8) {
      if (REDUCED_MOTION()) return;
      const destEl = document.querySelector(destSelector);
      if (!destEl) return;
      const layer = ensureFxLayer();
      const start = centerOf(fromTarget);
      const end = centerOf(destEl);
      for (let i = 0; i < count; i++) {
        const orb = document.createElement('div');
        orb.className = 'dfx-fly-orb';
        const sx = start.x + (Math.random() - 0.5) * 44;
        const sy = start.y + (Math.random() - 0.5) * 28;
        orb.style.cssText = `left:${sx}px;top:${sy}px;background:radial-gradient(circle at 35% 35%,#fff,${color});box-shadow:0 0 12px ${color};`;
        layer.appendChild(orb);
        const delay = i * 42;
        setTimeout(() => {
          orb.style.transition = 'transform 0.58s cubic-bezier(0.22, 0.85, 0.32, 1), opacity 0.58s ease';
          orb.style.transform = `translate(${(end.x - sx).toFixed(1)}px, ${(end.y - sy).toFixed(1)}px) scale(0.55)`;
          orb.style.opacity = '0.15';
        }, 25 + delay);
        setTimeout(() => {
          orb.remove();
          if (i === count - 1) {
            destEl.classList.remove('hud-pulse-gain');
            void destEl.offsetWidth;
            destEl.classList.add('hud-pulse-gain');
          }
        }, 650 + delay);
      }
    },

    shake(el) {
      if (REDUCED_MOTION() || !el) return;
      el.classList.remove('dfx-micro-shake');
      void el.offsetWidth;
      el.classList.add('dfx-micro-shake');
      setTimeout(() => el.classList.remove('dfx-micro-shake'), 320);
    },

    // ==================== 2B. CINEMATIC RITUAL OVERLAY (GACHA / HATCH / ASCEND / LIMIT BREAK) ====================
    playRitual(opts = {}) {
      const existing = document.getElementById('dragon-ritual-overlay');
      if (existing) existing.remove();
      const color = opts.color || '#f59e0b';
      const rarity = String(opts.rarity || 'L').toUpperCase();
      const isMythic = rarity === 'H' || rarity === 'M' || Boolean(opts.isMythic);
      const ov = document.createElement('div');
      ov.id = 'dragon-ritual-overlay';
      ov.className = `ritual-overlay ${isMythic ? 'is-mythic' : ''}`;
      ov.style.setProperty('--rit-col', color);

      const safeTitle = String(opts.title || 'THỨC TỈNH SỨC MẠNH').replace(/</g, '&lt;');
      const safeSub = String(opts.subtitle || '').replace(/</g, '&lt;');
      const safeBadge = String(opts.badgeText || '').replace(/</g, '&lt;');
      const safeFooter = String(opts.footerText || '').replace(/</g, '&lt;');
      const safeSprite = opts.spriteUrl ? String(opts.spriteUrl).replace(/"/g, '&quot;') : '';
      const orbIcon = opts.iconHtml || '✨';

      ov.innerHTML = `
        <div class="ritual-beam"></div>
        <div class="ritual-flash"></div>
        <div class="ritual-stage">
          <div class="ritual-phase-charge">
            <div class="ritual-charge-ring"></div>
            <div class="ritual-charge-orb">${orbIcon}</div>
            <div class="ritual-charge-label">Đang triệu hồi năng lượng cổ đại...</div>
          </div>
          <div class="ritual-phase-reveal" style="display:none;">
            <div class="ritual-aura-halo"></div>
            ${safeBadge ? `<div class="ritual-badge">${safeBadge}</div>` : ''}
            <div class="ritual-title">${safeTitle}</div>
            ${safeSprite ? `<img class="ritual-sprite" src="${safeSprite}" alt="">` : `<div class="ritual-big-icon">${orbIcon}</div>`}
            ${safeSub ? `<div class="ritual-sub">${safeSub}</div>` : ''}
            ${safeFooter ? `<div class="ritual-footer">${safeFooter}</div>` : ''}
            <button type="button" class="wg-cta-collect ritual-close-btn">✨ Tuyệt Vời! Tiếp Tục</button>
          </div>
        </div>`;

      const closeRitual = () => {
        ov.classList.add('closing');
        setTimeout(() => ov.remove(), 220);
      };
      ov.addEventListener('click', e => {
        if (e.target === ov || e.target.closest('.ritual-close-btn')) closeRitual();
      });
      document.body.appendChild(ov);
      DragonAudio.play('ritual');

      const delayMs = REDUCED_MOTION() ? 60 : (opts.chargeMs || 920);
      setTimeout(() => {
        if (!document.body.contains(ov)) return;
        ov.classList.add('revealed');
        const ch = ov.querySelector('.ritual-phase-charge');
        const rev = ov.querySelector('.ritual-phase-reveal');
        if (ch) ch.style.display = 'none';
        if (rev) rev.style.display = 'flex';
        DragonAudio.play('ascend');
        DragonFX.burst({ x: window.innerWidth * 0.5, y: window.innerHeight * 0.48 }, color, isMythic ? 36 : 26);
      }, delayMs);
    },

    // ==================== 2C. 3D HOLOGRAPHIC FOIL TILT FOR DRAGON CARDS ====================
    initCardTilt() {
      if (REDUCED_MOTION() || this._tiltBound) return;
      this._tiltBound = true;
      let activeCard = null;
      document.addEventListener('mousemove', e => {
        const card = e.target && e.target.closest ? e.target.closest('.my-d-card, .d-card') : null;
        if (activeCard && activeCard !== card) {
          activeCard.style.removeProperty('--rx');
          activeCard.style.removeProperty('--ry');
          activeCard.style.removeProperty('--mx');
          activeCard.style.removeProperty('--my');
          activeCard.classList.remove('is-tilting');
          activeCard = null;
        }
        if (!card) return;
        activeCard = card;
        const r = card.getBoundingClientRect();
        if (!r.width || !r.height) return;
        const px = Math.max(0, Math.min(1, (e.clientX - r.left) / r.width));
        const py = Math.max(0, Math.min(1, (e.clientY - r.top) / r.height));
        const ry = ((px - 0.5) * 11).toFixed(2);
        const rx = ((0.5 - py) * 9).toFixed(2);
        card.style.setProperty('--rx', `${rx}deg`);
        card.style.setProperty('--ry', `${ry}deg`);
        card.style.setProperty('--mx', `${(px * 100).toFixed(1)}%`);
        card.style.setProperty('--my', `${(py * 100).toFixed(1)}%`);
        card.classList.add('is-tilting');
      }, { passive: true });
    },

    // ==================== 3. LIVING 60FPS CELESTIAL SHRINE CANVAS ENGINE ====================
    _shrineLoop: null,
    mountShrineCanvas(canvas, cfg) {
      if (this._shrineLoop) {
        cancelAnimationFrame(this._shrineLoop.raf);
        this._shrineLoop = null;
      }
      if (!canvas || REDUCED_MOTION()) return;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;

      const dpr = Math.min(window.devicePixelRatio || 1, 1.75);
      const resize = () => {
        const rect = canvas.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        canvas.width = Math.round(rect.width * dpr);
        canvas.height = Math.round(rect.height * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      };
      resize();

      const elKey = (cfg && cfg.selectedKey) || 'fire';
      const elCol = (cfg && cfg.selectedColor) || '#f97316';
      const nodes = (cfg && cfg.nodes) || [];
      const corePct = (cfg && cfg.core) || { x: 0.34, y: 0.53 };

      // Element-reactive particle pool (Object Pooled — zero GC churn!)
      const PARTICLE_COUNT = 54;
      const particles = Array.from({ length: PARTICLE_COUNT }, () => spawnShrineParticle(canvas.clientWidth || 900, canvas.clientHeight || 560, elKey, true));

      const state = { raf: 0, burstRings: [], t: 0, elKey, elCol, nodes, corePct };
      this._shrineLoop = state;

      function spawnShrineParticle(w, h, key, randomY) {
        const isSnow = key === 'ice';
        const isBubble = key === 'sea';
        const isDark = key === 'dark' || key === 'chaos' || key === 'time';
        return {
          x: Math.random() * w * 0.72,
          y: randomY ? Math.random() * h : (isSnow ? -10 : h + 10),
          vx: (Math.random() - 0.5) * (isDark ? 0.9 : 0.45),
          vy: isSnow ? (0.45 + Math.random() * 0.95) : -(0.35 + Math.random() * (isBubble ? 0.75 : 1.15)),
          r: isBubble ? (2.2 + Math.random() * 3.8) : (1.4 + Math.random() * 2.8),
          alpha: 0.25 + Math.random() * 0.65,
          phase: Math.random() * Math.PI * 2,
          hollow: isBubble,
        };
      }

      const tick = () => {
        if (!document.body.contains(canvas)) {
          this._shrineLoop = null;
          return;
        }
        state.raf = requestAnimationFrame(tick);
        if (document.hidden) return;

        const w = canvas.clientWidth;
        const h = canvas.clientHeight;
        if (!w || !h) return;
        if (Math.abs(canvas.width - Math.round(w * dpr)) > 2) resize();

        state.t += 0.016;
        ctx.clearRect(0, 0, w, h);

        const cx = w * state.corePct.x;
        const cy = h * state.corePct.y;

        // A. Draw animated Ley-Line Energy Beams from every unlocked pedestal -> Central Astrolabe!
        ctx.save();
        ctx.globalCompositeOperation = 'lighter';
        for (let i = 0; i < state.nodes.length; i++) {
          const nd = state.nodes[i];
          const nx = w * nd.x;
          const ny = h * nd.y;
          const isSel = nd.key === state.elKey;
          if (!isSel && nd.level <= 0) continue;

          const col = nd.color || '#fbbf24';
          const grad = ctx.createLinearGradient(nx, ny, cx, cy);
          grad.addColorStop(0, hexToRgba(col, isSel ? 0.72 : 0.34));
          grad.addColorStop(0.5, hexToRgba(col, isSel ? 0.42 : 0.16));
          grad.addColorStop(1, hexToRgba('#fef08a', isSel ? 0.78 : 0.28));

          ctx.beginPath();
          ctx.moveTo(nx, ny);
          const mx = (nx + cx) * 0.5 + Math.sin(state.t * 2 + i) * (isSel ? 12 : 5);
          const my = (ny + cy) * 0.5 + Math.cos(state.t * 1.7 + i) * (isSel ? 10 : 4);
          ctx.quadraticCurveTo(mx, my, cx, cy);
          ctx.strokeStyle = grad;
          ctx.lineWidth = isSel ? 2.6 : 1.3;
          ctx.stroke();

          // Travelling glowing energy pulse orb along the beam!
          const prog = (state.t * (isSel ? 0.72 : 0.38) + i * 0.21) % 1;
          const omt = 1 - prog;
          const px = omt * omt * nx + 2 * omt * prog * mx + prog * prog * cx;
          const py = omt * omt * ny + 2 * omt * prog * my + prog * prog * cy;
          const orbR = isSel ? 4.4 : 2.5;
          const orbGrad = ctx.createRadialGradient(px, py, 0, px, py, orbR * 3);
          orbGrad.addColorStop(0, '#ffffff');
          orbGrad.addColorStop(0.35, hexToRgba(col, 0.9));
          orbGrad.addColorStop(1, hexToRgba(col, 0));
          ctx.fillStyle = orbGrad;
          ctx.beginPath();
          ctx.arc(px, py, orbR * 3, 0, Math.PI * 2);
          ctx.fill();
        }

        // B. Crackling electric arcs when Electric / Chaos / Time is selected
        if (state.elKey === 'electric' || state.elKey === 'chaos' || state.elKey === 'time') {
          if (Math.sin(state.t * 11) > 0.35) {
            const ang = (state.t * 1.3) % (Math.PI * 2);
            const r1 = 58, r2 = 135;
            ctx.beginPath();
            ctx.moveTo(cx + Math.cos(ang) * r1, cy + Math.sin(ang) * r1);
            for (let s = 1; s <= 4; s++) {
              const rr = r1 + ((r2 - r1) * s) / 4;
              const jitter = (Math.random() - 0.5) * 0.16;
              ctx.lineTo(cx + Math.cos(ang + jitter) * rr, cy + Math.sin(ang + jitter) * rr);
            }
            ctx.strokeStyle = hexToRgba(state.elCol, 0.65);
            ctx.lineWidth = 1.6;
            ctx.stroke();
          }
        }

        // C. Element-reactive Ambient Particles (Embers / Snow / Bubbles / Starlight)
        for (let i = 0; i < particles.length; i++) {
          const p = particles[i];
          p.phase += 0.04;
          p.x += p.vx + Math.sin(p.phase) * 0.32;
          p.y += p.vy;
          if (p.y < -14 || p.y > h + 14 || p.x < -20 || p.x > w * 0.78) {
            particles[i] = spawnShrineParticle(w, h, state.elKey, false);
            continue;
          }
          const twinkle = 0.65 + 0.35 * Math.sin(p.phase * 1.5);
          if (p.hollow) {
            ctx.strokeStyle = hexToRgba(state.elCol, p.alpha * twinkle);
            ctx.lineWidth = 1.2;
            ctx.beginPath();
            ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
            ctx.stroke();
          } else {
            const pg = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, p.r * 2.6);
            pg.addColorStop(0, '#ffffff');
            pg.addColorStop(0.4, hexToRgba(state.elCol, p.alpha * twinkle));
            pg.addColorStop(1, hexToRgba(state.elCol, 0));
            ctx.fillStyle = pg;
            ctx.beginPath();
            ctx.arc(p.x, p.y, p.r * 2.6, 0, Math.PI * 2);
            ctx.fill();
          }
        }

        // D. Expanding concentric pulse rings inside the Astrolabe Core
        const pulsePhase = (state.t * 0.45) % 1;
        ctx.beginPath();
        ctx.arc(cx, cy, 48 + pulsePhase * 120, 0, Math.PI * 2);
        ctx.strokeStyle = hexToRgba(state.elCol, (1 - pulsePhase) * 0.34);
        ctx.lineWidth = 1.8;
        ctx.stroke();

        ctx.restore();
      };
      state.raf = requestAnimationFrame(tick);
    },

    // ==================== 4. LIVING 60FPS SKY ISLAND & FARM WEATHER CANVAS ====================
    _worldLoop: null,
    mountWorldCanvas(canvas, theme) {
      if (this._worldLoop) {
        cancelAnimationFrame(this._worldLoop.raf);
        this._worldLoop = null;
      }
      if (!canvas || REDUCED_MOTION()) return;
      const ctx = canvas.getContext('2d');
      if (!ctx) return;

      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      const resize = () => {
        const rect = canvas.getBoundingClientRect();
        if (!rect.width || !rect.height) return;
        canvas.width = Math.round(rect.width * dpr);
        canvas.height = Math.round(rect.height * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      };
      resize();

      const palette = {
        meadow: { col: '#fde68a', dir: -0.32, count: 28 },
        volcanic: { col: '#fb923c', dir: -0.85, count: 38 },
        frost: { col: '#e0f2fe', dir: 0.72, count: 42 },
        eclipse: { col: '#c084fc', dir: -0.42, count: 34 },
        crystal_vip: { col: '#7dd3fc', dir: -0.48, count: 44 },
        farm: { col: '#fef08a', dir: -0.26, count: 26 },
        farm_vip: { col: '#38bdf8', dir: -0.45, count: 42 },
      }[theme || 'meadow'] || { col: '#fde68a', dir: -0.32, count: 28 };

      const makeP = (w, h, randY) => ({
        x: Math.random() * w,
        y: randY ? Math.random() * h : (palette.dir > 0 ? -8 : h + 8),
        vx: (Math.random() - 0.5) * 0.45,
        vy: palette.dir * (0.55 + Math.random() * 0.85),
        r: 1.4 + Math.random() * 2.5,
        alpha: 0.22 + Math.random() * 0.55,
        ph: Math.random() * Math.PI * 2,
      });

      const particles = Array.from({ length: palette.count }, () =>
        makeP(canvas.clientWidth || 1000, canvas.clientHeight || 560, true)
      );

      const state = { raf: 0 };
      this._worldLoop = state;

      const tick = () => {
        if (!document.body.contains(canvas)) {
          this._worldLoop = null;
          return;
        }
        state.raf = requestAnimationFrame(tick);
        if (document.hidden) return;
        const w = canvas.clientWidth;
        const h = canvas.clientHeight;
        if (!w || !h) return;
        if (Math.abs(canvas.width - Math.round(w * dpr)) > 2) resize();

        ctx.clearRect(0, 0, w, h);
        ctx.save();
        ctx.globalCompositeOperation = 'lighter';
        for (let i = 0; i < particles.length; i++) {
          const p = particles[i];
          p.ph += 0.032;
          p.x += p.vx + Math.sin(p.ph) * 0.35;
          p.y += p.vy;
          if (p.y < -12 || p.y > h + 12 || p.x < -12 || p.x > w + 12) {
            particles[i] = makeP(w, h, false);
            continue;
          }
          const tw = 0.6 + 0.4 * Math.sin(p.ph * 1.8);
          const g = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, p.r * 2.8);
          g.addColorStop(0, '#ffffff');
          g.addColorStop(0.45, hexToRgba(palette.col, p.alpha * tw));
          g.addColorStop(1, hexToRgba(palette.col, 0));
          ctx.fillStyle = g;
          ctx.beginPath();
          ctx.arc(p.x, p.y, p.r * 2.8, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      };
      state.raf = requestAnimationFrame(tick);
    },

    // ==================== 5. CINEMATIC LIVING DRAGON-SKY BACKDROP (60FPS) ====================
    initAmbientBackdrop() {
      if (REDUCED_MOTION()) return;
      if (document.getElementById('global-game-canvas')) return;

      // A. Layered Painted Sky + 2 Colossal Ethereal Flanking Mythic Dragon Guardians
      const stage = document.createElement('div');
      stage.id = 'dragon-sky-stage';
      stage.innerHTML = `
        <div class="sky-backdrop-img"></div>
        <div class="sky-guardian left" aria-hidden="true">
          <img src="/assets/dragons/073_vulcan_overlord_dragon/lord.webp" alt="">
        </div>
        <div class="sky-guardian right" aria-hidden="true">
          <img src="/assets/dragons/044_dawn_seraph_dragon/lord.webp" alt="">
        </div>
        <div class="sky-aurora-veil"></div>`;
      document.body.prepend(stage);

      const canvas = document.createElement('canvas');
      canvas.id = 'global-game-canvas';
      canvas.style.cssText = 'position:fixed;inset:0;width:100vw;height:100vh;pointer-events:none;z-index:0;';
      stage.appendChild(canvas);
      const ctx = canvas.getContext('2d');
      if (!ctx) return;

      const leftGuard = stage.querySelector('.sky-guardian.left');
      const rightGuard = stage.querySelector('.sky-guardian.right');

      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      let W = window.innerWidth;
      let H = window.innerHeight;
      const resize = () => {
        W = window.innerWidth;
        H = window.innerHeight;
        canvas.width = Math.round(W * dpr);
        canvas.height = Math.round(H * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      };
      resize();
      window.addEventListener('resize', resize, { passive: true });

      // Smooth mouse parallax (-1..1)
      let targetMx = 0, targetMy = 0, mx = 0, my = 0;
      window.addEventListener('mousemove', e => {
        targetMx = (e.clientX / Math.max(1, W) - 0.5) * 2;
        targetMy = (e.clientY / Math.max(1, H) - 0.5) * 2;
      }, { passive: true });

      // Twinkling deep-space stars
      const bgStars = Array.from({ length: 90 }, () => ({
        x: Math.random(),
        y: Math.random() * 0.78,
        r: 0.6 + Math.random() * 1.5,
        ph: Math.random() * Math.PI * 2,
        sp: 0.012 + Math.random() * 0.028,
        col: Math.random() > 0.35 ? '#fef3c7' : '#bae6fd',
      }));

      // Rising mystical embers & starlight motes
      const embers = Array.from({ length: 46 }, () => ({
        x: Math.random() * W,
        y: Math.random() * H,
        r: 1.0 + Math.random() * 2.1,
        vy: -(0.14 + Math.random() * 0.34),
        vx: (Math.random() - 0.5) * 0.25,
        ph: Math.random() * Math.PI * 2,
        col: Math.random() > 0.4 ? '#f59e0b' : (Math.random() > 0.5 ? '#38bdf8' : '#c084fc'),
      }));

      // Drifting volumetric storm/nebula cloud puffs
      const clouds = Array.from({ length: 12 }, (_, i) => ({
        x: (i / 12) * W * 1.3 - W * 0.15,
        y: H * (0.14 + (i % 4) * 0.20 + Math.random() * 0.06),
        rx: 230 + Math.random() * 240,
        ry: 66 + Math.random() * 68,
        vx: (0.09 + (i % 3) * 0.06) * (i % 2 === 0 ? 1 : 0.7),
        layer: i % 2,
        col: i % 3 === 0 ? '#3b1d6a' : (i % 3 === 1 ? '#1e2b5e' : '#4a2346'),
        alpha: 0.16 + Math.random() * 0.10,
      }));

      // 5 Soaring Solid-Silhouette Mythic Dragons across 3 depth planes
      const dragonSpecs = [
        // Far horizon distant drakes gliding in silhouette
        { depth: 0, scale: 0.54, speed: 0.44, dir: 1,  yNorm: 0.19, xNorm: 0.15, glow: '#7dd3fc', body: '#0d1228', alpha: 0.55, flapSp: 2.2, phase: 0.4 },
        { depth: 0, scale: 0.46, speed: 0.38, dir: -1, yNorm: 0.28, xNorm: 0.80, glow: '#c084fc', body: '#110d24', alpha: 0.48, flapSp: 2.4, phase: 3.1 },
        // Mid-sky wide-winged guardians flanking left & right celestial margins
        { depth: 1, scale: 0.96, speed: 0.65, dir: 1,  yNorm: 0.24, xNorm: 0.86, glow: '#f59e0b', body: '#090714', alpha: 0.78, flapSp: 1.75, phase: 1.2 },
        { depth: 1, scale: 0.84, speed: 0.56, dir: -1, yNorm: 0.70, xNorm: 0.11, glow: '#38bdf8', body: '#080b1c', alpha: 0.70, flapSp: 1.9, phase: 4.8 },
        // Colossal Ancient Elder Wyrm soaring grandly across the moonlit clouds!
        { depth: 2, scale: 1.44, speed: 0.46, dir: -1, yNorm: 0.17, xNorm: 0.91, glow: '#fbbf24', body: '#06040f', alpha: 0.86, flapSp: 1.32, phase: 2.0 },
      ];

      const dragons = dragonSpecs.map(sp => ({
        ...sp,
        x: sp.xNorm * W,
        y: sp.yNorm * H,
        baseY: sp.yNorm,
        wakeTimer: 0,
      }));

      const wakePool = [];
      const MAX_WAKE = 95;
      let comet = null;
      let cometCooldown = 2.2;

      function spawnWake(x, y, col, r) {
        if (wakePool.length >= MAX_WAKE) wakePool.shift();
        wakePool.push({
          x, y,
          vx: (Math.random() - 0.5) * 0.35,
          vy: (Math.random() - 0.5) * 0.3 - 0.14,
          r: r || (1.5 + Math.random() * 1.8),
          life: 1.0,
          decay: 0.014 + Math.random() * 0.012,
          col,
        });
      }

      // Draw a lush SOLID-SILHOUETTE wide-wingspan fantasy wyvern/dragon (Skyrim / House of the Dragon silhouette style — no wireframe look!)
      function drawMythicDragon(d, t, pxOff, pyOff) {
        const cycle = (t * d.flapSp + d.phase) % 9.5;
        let wingLift = 0.22;
        if (cycle < 5.6) {
          const raw = Math.sin(cycle * 2.15);
          wingLift = raw > 0 ? Math.pow(raw, 0.78) : -Math.pow(-raw, 1.12) * 0.82;
        } else {
          wingLift = 0.28 + Math.sin(t * 1.35 + d.phase) * 0.08;
        }

        const bob = Math.sin(t * d.flapSp * 1.1 + d.phase) * (5.5 * d.scale);
        const cx = d.x + pxOff;
        const cy = d.y + bob + pyOff;
        const s = d.scale;

        ctx.save();
        ctx.translate(cx, cy);
        ctx.scale(d.dir * s, s);
        ctx.globalAlpha = d.alpha;

        // Soft moonlit atmospheric backlight halo behind the dragon silhouette
        const aura = ctx.createRadialGradient(2, -8, 6, 2, -8, 86);
        aura.addColorStop(0, hexToRgba(d.glow, 0.22));
        aura.addColorStop(0.5, hexToRgba(d.glow, 0.07));
        aura.addColorStop(1, hexToRgba(d.glow, 0));
        ctx.fillStyle = aura;
        ctx.beginPath();
        ctx.arc(2, -8, 86, 0, Math.PI * 2);
        ctx.fill();

        // 1. FAR SWEEPING DRAGON WING (Deep dark shadow silhouette behind torso)
        const fw = wingLift * 0.84 + 0.22;
        const fwWristX = 2, fwWristY = -14 - fw * 32;
        const fwTipX = -46, fwTipY = -20 - fw * 50;
        const fwF1X = -32, fwF1Y = -2 - fw * 24;
        const fwF2X = -18, fwF2Y = 4 - fw * 14;
        ctx.beginPath();
        ctx.moveTo(10, -5);
        ctx.quadraticCurveTo(10, fwWristY - 2, fwWristX, fwWristY);
        ctx.quadraticCurveTo(-22, fwTipY - 8, fwTipX, fwTipY);
        ctx.quadraticCurveTo(-34, (fwTipY + fwF1Y) * 0.5 + 9, fwF1X, fwF1Y);
        ctx.quadraticCurveTo(-22, (fwF1Y + fwF2Y) * 0.5 + 8, fwF2X, fwF2Y);
        ctx.quadraticCurveTo(-6, fwF2Y + 6, -12, 4);
        ctx.closePath();
        ctx.fillStyle = '#05030c';
        ctx.fill();

        // 2. MUSCULAR SINUOUS TAIL (Thick taper + dorsal spikes + broad spade fin)
        const tailPts = [];
        for (let i = 0; i <= 9; i++) {
          const frac = i / 9;
          const tx = -14 - frac * 70;
          const ty = 2 + Math.sin(t * 3.5 + d.phase - i * 0.62) * (4.0 + frac * 8.5) + frac * 5;
          tailPts.push({ x: tx, y: ty, w: (1 - frac) * 6.8 + 1.1 });
        }
        ctx.beginPath();
        ctx.moveTo(tailPts[0].x, tailPts[0].y - tailPts[0].w);
        for (let i = 1; i < tailPts.length; i++) ctx.lineTo(tailPts[i].x, tailPts[i].y - tailPts[i].w * 0.65);
        const lastT = tailPts[tailPts.length - 1];
        ctx.lineTo(lastT.x - 11, lastT.y - 6.5);
        ctx.lineTo(lastT.x - 19, lastT.y + 0.5);
        ctx.lineTo(lastT.x - 10, lastT.y + 7);
        for (let i = tailPts.length - 1; i >= 0; i--) ctx.lineTo(tailPts[i].x, tailPts[i].y + tailPts[i].w * 0.65);
        ctx.closePath();
        ctx.fillStyle = d.body;
        ctx.fill();

        // 3. POWERFUL TORSO, TUCKED HIND TALONS, ARCHED NECK & HORNED DRAGON SKULL
        const nw = Math.sin(t * 2.3 + d.phase) * 2.4;
        ctx.beginPath();
        ctx.moveTo(-18, -1);
        ctx.quadraticCurveTo(-2, -13, 17, -9); // broad muscular chest/shoulders
        ctx.quadraticCurveTo(30, -14 + nw, 42, -18 + nw); // sinuous arched neck
        ctx.lineTo(35, -27 + nw); // grand swept-back primary horn
        ctx.lineTo(44, -20 + nw);
        ctx.lineTo(40, -25 + nw); // secondary crown spike
        ctx.lineTo(48, -18 + nw);
        ctx.lineTo(59, -14 + nw); // fierce hooked dragon snout
        ctx.lineTo(55, -10 + nw); // upper fang curve
        ctx.lineTo(48, -8 + nw);  // lower jaw
        ctx.lineTo(45, -11 + nw); // chin spike
        ctx.quadraticCurveTo(34, -4 + nw, 22, 6); // powerful throat/chest
        ctx.lineTo(18, 12); // tucked front talon
        ctx.lineTo(13, 8);
        ctx.quadraticCurveTo(2, 12, -8, 9); // belly
        ctx.lineTo(-16, 14); // tucked hind leg & claw
        ctx.lineTo(-20, 7);
        ctx.closePath();
        ctx.fillStyle = d.body;
        ctx.fill();

        // Subtle sunlit rim sheen on top of crown & neck (soft, painterly — never harsh wireframe!)
        ctx.strokeStyle = hexToRgba(d.glow, 0.34);
        ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(12, -9);
        ctx.quadraticCurveTo(28, -14 + nw, 42, -18 + nw);
        ctx.lineTo(58, -14 + nw);
        ctx.stroke();

        // Pinpoint glowing dragon eye
        ctx.fillStyle = d.glow;
        ctx.shadowColor = d.glow;
        ctx.shadowBlur = 7;
        ctx.beginPath();
        ctx.arc(49, -14.5 + nw, 1.6, 0, Math.PI * 2);
        ctx.fill();
        ctx.shadowBlur = 0;

        // 4. COLOSSAL FOREGROUND BAT-WING (Thick muscular leading arm + thumb claw + 4 dramatic scalloped webs!)
        const nwWristX = 6, nwWristY = -12 - wingLift * 36;
        const nwTipX = -56, nwTipY = -8 - wingLift * 62;
        const f1x = -46, f1y = 6 - wingLift * 36;
        const f2x = -32, f2y = 14 - wingLift * 20;
        const f3x = -17, f3y = 14 - wingLift * 8;

        ctx.beginPath();
        ctx.moveTo(14, -5);
        ctx.quadraticCurveTo(13, nwWristY - 3, nwWristX, nwWristY);
        ctx.lineTo(nwWristX + 4, nwWristY - 7); // iconic wing-wrist thumb claw!
        ctx.lineTo(nwWristX - 2, nwWristY - 2);
        ctx.quadraticCurveTo(-24, nwTipY - 12, nwTipX, nwTipY);
        // 4 dramatic concave dragon-wing membrane scallops
        ctx.quadraticCurveTo(-48, (nwTipY + f1y) * 0.5 + 8, f1x, f1y);
        ctx.quadraticCurveTo(-36, (f1y + f2y) * 0.5 + 10, f2x, f2y);
        ctx.quadraticCurveTo(-22, (f2y + f3y) * 0.5 + 9, f3x, f3y);
        ctx.quadraticCurveTo(-6, f3y + 4, -12, 5);
        ctx.closePath();

        const wingGrad = ctx.createLinearGradient(nwTipX, nwTipY, 14, 12);
        wingGrad.addColorStop(0, hexToRgba(d.glow, 0.24));
        wingGrad.addColorStop(0.22, d.body);
        wingGrad.addColorStop(1, '#04020a');
        ctx.fillStyle = wingGrad;
        ctx.fill();

        // Subtle backlit golden/cyan highlight ONLY on the leading wing-arm edge (moonlit rim!)
        ctx.strokeStyle = hexToRgba(d.glow, 0.42);
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.moveTo(14, -5);
        ctx.quadraticCurveTo(13, nwWristY - 3, nwWristX, nwWristY);
        ctx.quadraticCurveTo(-24, nwTipY - 12, nwTipX, nwTipY);
        ctx.stroke();

        ctx.restore();

        // Silky elemental ember trail from wingtip & tail tip
        d.wakeTimer += 1;
        if (d.wakeTimer % (d.depth === 2 ? 3 : 5) === 0) {
          spawnWake(cx + d.dir * nwTipX * s, cy + nwTipY * s, d.glow, 1.4 * s);
          if (d.depth >= 1) {
            spawnWake(cx + d.dir * lastT.x * s, cy + lastT.y * s, d.glow, 1.15 * s);
          }
        }
      }

      function drawCloudBank(c, pxOff, pyOff) {
        const g = ctx.createRadialGradient(c.x + pxOff, c.y + pyOff, c.ry * 0.15, c.x + pxOff, c.y + pyOff, c.rx);
        g.addColorStop(0, hexToRgba(c.col, c.alpha));
        g.addColorStop(0.55, hexToRgba(c.col, c.alpha * 0.42));
        g.addColorStop(1, hexToRgba(c.col, 0));
        ctx.save();
        ctx.translate(c.x + pxOff, c.y + pyOff);
        ctx.scale(1, c.ry / c.rx);
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(0, 0, c.rx, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      function drawHorizonSilhouettes(pxOff) {
        ctx.save();
        ctx.fillStyle = 'rgba(9, 6, 20, 0.78)';
        ctx.beginPath();
        ctx.moveTo(-40, H);
        ctx.lineTo(-40, H - 56);
        ctx.lineTo(W * 0.08 + pxOff, H - 122);
        ctx.lineTo(W * 0.15 + pxOff, H - 70);
        ctx.lineTo(W * 0.24 + pxOff, H - 96);
        ctx.lineTo(W * 0.36 + pxOff, H - 48);
        ctx.lineTo(W * 0.64 + pxOff, H - 44);
        ctx.lineTo(W * 0.78 + pxOff, H - 102);
        ctx.lineTo(W * 0.87 + pxOff, H - 72);
        ctx.lineTo(W * 0.94 + pxOff, H - 134);
        ctx.lineTo(W + 40, H - 62);
        ctx.lineTo(W + 40, H);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
      }

      let t = 0;
      const tick = () => {
        requestAnimationFrame(tick);
        if (document.hidden) return;
        t += 0.016;
        mx += (targetMx - mx) * 0.04;
        my += (targetMy - my) * 0.04;

        // Smooth mouse parallax on the 2 colossal ethereal flanking Dragon Guardians!
        if (leftGuard) {
          leftGuard.style.transform = `translate3d(${(-mx * 16).toFixed(1)}px, ${(Math.sin(t * 0.8) * 10 - my * 10).toFixed(1)}px, 0)`;
        }
        if (rightGuard) {
          rightGuard.style.transform = `translate3d(${(-mx * 18).toFixed(1)}px, ${(Math.cos(t * 0.72) * 11 - my * 10).toFixed(1)}px, 0)`;
        }

        ctx.clearRect(0, 0, W, H);

        // 1. CELESTIAL ECLIPSE MOON + GOLDEN-VIOLET RIFT (Upper-right sky)
        const moonX = W * 0.88 - mx * 10;
        const moonY = H * 0.15 - my * 8;
        const moonGlow = ctx.createRadialGradient(moonX, moonY, 18, moonX, moonY, 260);
        moonGlow.addColorStop(0, 'rgba(254, 240, 199, 0.28)');
        moonGlow.addColorStop(0.24, 'rgba(245, 158, 11, 0.15)');
        moonGlow.addColorStop(0.55, 'rgba(124, 58, 237, 0.10)');
        moonGlow.addColorStop(1, 'rgba(12, 8, 24, 0)');
        ctx.fillStyle = moonGlow;
        ctx.beginPath();
        ctx.arc(moonX, moonY, 260, 0, Math.PI * 2);
        ctx.fill();

        ctx.save();
        ctx.beginPath();
        ctx.arc(moonX, moonY, 42, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(254, 243, 199, 0.24)';
        ctx.fill();
        ctx.strokeStyle = 'rgba(253, 224, 71, 0.44)';
        ctx.lineWidth = 1.6;
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(moonX - 10, moonY - 4, 36, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(10, 7, 22, 0.82)';
        ctx.fill();
        ctx.restore();

        // Diagonal volumetric moonlit god-rays
        ctx.save();
        ctx.globalCompositeOperation = 'lighter';
        for (let r = 0; r < 3; r++) {
          const rayA = 0.026 + 0.014 * Math.sin(t * 0.6 + r * 1.9);
          const gx = moonX - 40 - r * 70;
          const rayGrad = ctx.createLinearGradient(moonX, moonY, gx - 260, H * 0.88);
          rayGrad.addColorStop(0, `rgba(254, 240, 199, ${rayA})`);
          rayGrad.addColorStop(1, 'rgba(254, 240, 199, 0)');
          ctx.fillStyle = rayGrad;
          ctx.beginPath();
          ctx.moveTo(moonX - 18, moonY);
          ctx.lineTo(moonX + 26, moonY + 14);
          ctx.lineTo(gx - 180, H * 0.92);
          ctx.lineTo(gx - 320, H * 0.86);
          ctx.closePath();
          ctx.fill();
        }
        ctx.restore();

        // 2. TWINKLING DEEP-SPACE STARS & SHOOTING COMET
        for (let i = 0; i < bgStars.length; i++) {
          const s = bgStars[i];
          s.ph += s.sp;
          const a = 0.14 + 0.42 * (0.5 + 0.5 * Math.sin(s.ph));
          ctx.fillStyle = hexToRgba(s.col, a);
          ctx.beginPath();
          ctx.arc(s.x * W - mx * 4, s.y * H - my * 3, s.r, 0, Math.PI * 2);
          ctx.fill();
        }

        cometCooldown -= 0.016;
        if (!comet && cometCooldown <= 0) {
          comet = {
            x: W * (0.3 + Math.random() * 0.65),
            y: H * (0.04 + Math.random() * 0.22),
            vx: -(6.5 + Math.random() * 4),
            vy: 2.2 + Math.random() * 1.8,
            life: 1.0,
          };
          cometCooldown = 7 + Math.random() * 7;
        }
        if (comet) {
          comet.x += comet.vx;
          comet.y += comet.vy;
          comet.life -= 0.022;
          if (comet.life <= 0) {
            comet = null;
          } else {
            ctx.save();
            ctx.globalCompositeOperation = 'lighter';
            const cg = ctx.createLinearGradient(comet.x, comet.y, comet.x - comet.vx * 14, comet.y - comet.vy * 14);
            cg.addColorStop(0, `rgba(255, 250, 220, ${comet.life * 0.85})`);
            cg.addColorStop(1, 'rgba(125, 211, 252, 0)');
            ctx.strokeStyle = cg;
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.moveTo(comet.x, comet.y);
            ctx.lineTo(comet.x - comet.vx * 14, comet.y - comet.vy * 14);
            ctx.stroke();
            ctx.restore();
          }
        }

        // 3. FAR CLOUDS + FAR HORIZON DRAGONS
        for (let i = 0; i < clouds.length; i++) {
          const c = clouds[i];
          c.x += c.vx;
          if (c.x - c.rx > W + 80) c.x = -c.rx - 80;
          if (c.layer === 0) drawCloudBank(c, -mx * 7, -my * 5);
        }
        for (let i = 0; i < dragons.length; i++) {
          const d = dragons[i];
          d.x += d.dir * d.speed;
          d.y = d.baseY * H + Math.sin(t * 0.35 + d.phase) * 24;
          if (d.dir > 0 && d.x > W + 180) d.x = -180;
          if (d.dir < 0 && d.x < -180) d.x = W + 180;
          if (d.depth === 0) drawMythicDragon(d, t, -mx * 9, -my * 6);
        }

        // 4. MID MIST CLOUDS + MID-SKY GUARDIAN DRAGONS
        for (let i = 0; i < clouds.length; i++) {
          if (clouds[i].layer === 1) drawCloudBank(clouds[i], -mx * 13, -my * 9);
        }
        for (let i = 0; i < dragons.length; i++) {
          if (dragons[i].depth === 1) drawMythicDragon(dragons[i], t, -mx * 15, -my * 10);
        }

        // 5. COLOSSAL ANCIENT ELDER WYRM + ELEMENTAL WINGTIP WAKE
        for (let i = 0; i < dragons.length; i++) {
          if (dragons[i].depth === 2) drawMythicDragon(dragons[i], t, -mx * 20, -my * 14);
        }

        ctx.save();
        ctx.globalCompositeOperation = 'lighter';
        for (let i = wakePool.length - 1; i >= 0; i--) {
          const p = wakePool[i];
          p.x += p.vx;
          p.y += p.vy;
          p.life -= p.decay;
          if (p.life <= 0) { wakePool.splice(i, 1); continue; }
          const wg = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, p.r * 2.5);
          wg.addColorStop(0, hexToRgba('#ffffff', p.life * 0.7));
          wg.addColorStop(0.45, hexToRgba(p.col, p.life * 0.55));
          wg.addColorStop(1, hexToRgba(p.col, 0));
          ctx.fillStyle = wg;
          ctx.beginPath();
          ctx.arc(p.x, p.y, p.r * 2.5, 0, Math.PI * 2);
          ctx.fill();
        }

        // 6. RISING MYSTICAL EMBERS & ARCANE MOTES
        for (let i = 0; i < embers.length; i++) {
          const e = embers[i];
          e.ph += 0.025;
          e.x += e.vx + Math.sin(e.ph) * 0.25;
          e.y += e.vy;
          if (e.y < -10) { e.y = H + 10; e.x = Math.random() * W; }
          const a = 0.20 + 0.36 * (0.5 + 0.5 * Math.sin(e.ph * 1.4));
          const eg = ctx.createRadialGradient(e.x, e.y, 0, e.x, e.y, e.r * 2.6);
          eg.addColorStop(0, hexToRgba('#fff7d6', a));
          eg.addColorStop(0.5, hexToRgba(e.col, a * 0.8));
          eg.addColorStop(1, hexToRgba(e.col, 0));
          ctx.fillStyle = eg;
          ctx.beginPath();
          ctx.arc(e.x, e.y, e.r * 2.6, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();

        // 7. DISTANT HORIZON CITADEL & MOUNTAIN SPIRES
        drawHorizonSilhouettes(-mx * 10);
      };
      requestAnimationFrame(tick);
    },
  };

  window.DragonAudio = DragonAudio;
  window.DragonFX = DragonFX;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => {
      DragonFX.initAmbientBackdrop();
      DragonFX.initCardTilt();
    });
  } else {
    DragonFX.initAmbientBackdrop();
    DragonFX.initCardTilt();
  }
})();
