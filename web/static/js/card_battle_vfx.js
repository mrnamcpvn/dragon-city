/* Dragon Realm — 60fps HTML5 Canvas TCG Battle VFX & Targeting Arrow Engine */
(function () {
  'use strict';

  const REDUCED_MOTION = () =>
    window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  const ELEMENT_VFX = {
    FL: { primary: '#f97316', secondary: '#fef08a', style: 'fire' },
    SE: { primary: '#38bdf8', secondary: '#e0f2fe', style: 'water' },
    NA: { primary: '#22c55e', secondary: '#bbf7d0', style: 'leaf' },
    TE: { primary: '#d97706', secondary: '#fde68a', style: 'quake' },
    EL: { primary: '#facc15', secondary: '#ffffff', style: 'lightning' },
    IC: { primary: '#7dd3fc', secondary: '#ffffff', style: 'frost' },
    LI: { primary: '#fef08a', secondary: '#ffffff', style: 'solar' },
    DA: { primary: '#a855f7', secondary: '#e9d5ff', style: 'void' },
    CH: { primary: '#ec4899', secondary: '#fde047', style: 'chaos' },
    TI: { primary: '#eab308', secondary: '#67e8f9', style: 'chrono' },
    PU: { primary: '#e2e8f0', secondary: '#ffffff', style: 'pure' },
    PR: { primary: '#ef4444', secondary: '#fb923c', style: 'primal' },
  };

  function hexToRgba(hex, a) {
    if (!hex || typeof hex !== 'string') return `rgba(251,191,36,${a})`;
    const c = hex.replace('#', '').trim();
    if (c.length === 3) {
      return `rgba(${parseInt(c[0] + c[0], 16)},${parseInt(c[1] + c[1], 16)},${parseInt(c[2] + c[2], 16)},${a})`;
    }
    if (c.length === 6) {
      return `rgba(${parseInt(c.slice(0, 2), 16)},${parseInt(c.slice(2, 4), 16)},${parseInt(c.slice(4, 6), 16)},${a})`;
    }
    return `rgba(251,191,36,${a})`;
  }

  class CardVfxEngine {
    constructor(canvas) {
      this.canvas = canvas;
      this.ctx = canvas ? canvas.getContext('2d') : null;
      this.dpr = Math.min(window.devicePixelRatio || 1, 1.75);
      this.raf = 0;
      this.t = 0;
      this.hitstopFrames = 0;

      this.particles = [];
      this.rings = [];
      this.beams = [];
      this.slashes = [];
      this.arrow = null;

      this.resize();
      this._onResize = () => this.resize();
      window.addEventListener('resize', this._onResize, { passive: true });
      this._loop = this._loop.bind(this);
      this.raf = requestAnimationFrame(this._loop);
    }

    resize() {
      if (!this.canvas || !this.ctx) return;
      const r = this.canvas.getBoundingClientRect();
      if (!r.width || !r.height) return;
      this.w = r.width;
      this.h = r.height;
      this.canvas.width = Math.round(r.width * this.dpr);
      this.canvas.height = Math.round(r.height * this.dpr);
      this.ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    }

    destroy() {
      if (this.raf) cancelAnimationFrame(this.raf);
      this.raf = 0;
      window.removeEventListener('resize', this._onResize);
      this.particles.length = 0;
      this.rings.length = 0;
      this.beams.length = 0;
      this.slashes.length = 0;
      this.arrow = null;
    }

    localPoint(el) {
      if (!this.canvas || !el) return { x: (this.w || 600) * 0.5, y: (this.h || 400) * 0.5 };
      const cr = this.canvas.getBoundingClientRect();
      const er = el.getBoundingClientRect();
      return {
        x: er.left - cr.left + er.width * 0.5,
        y: er.top - cr.top + er.height * 0.5,
      };
    }

    triggerHitstop(frames = 3) {
      if (REDUCED_MOTION()) return;
      this.hitstopFrames = Math.max(this.hitstopFrames, frames);
    }

    setTargetingArrow(fromX, fromY, toX, toY, color = '#fde047', locked = false) {
      this.arrow = { fromX, fromY, toX, toY, color, locked };
    }

    clearTargetingArrow() {
      this.arrow = null;
    }

    spawnBurst(x, y, color, secondary = '#ffffff', count = 26, speedMult = 1.0, shape = 'circle') {
      if (REDUCED_MOTION()) return;
      const n = Math.min(48, count);
      for (let i = 0; i < n; i++) {
        const ang = (Math.PI * 2 * i) / n + (Math.random() - 0.5) * 0.45;
        const spd = (2.4 + Math.random() * 6.8) * speedMult;
        this.particles.push({
          x,
          y,
          vx: Math.cos(ang) * spd,
          vy: Math.sin(ang) * spd,
          r: 2.2 + Math.random() * 4.5,
          life: 1.0,
          decay: 0.022 + Math.random() * 0.024,
          color: i % 3 === 0 ? secondary : color,
          drag: 0.94,
          gravity: shape === 'shard' ? 0.18 : 0.03,
          shape,
          rot: Math.random() * Math.PI * 2,
          vrot: (Math.random() - 0.5) * 0.25,
        });
      }
    }

    spawnRing(x, y, color, maxR = 92, lineWidth = 4) {
      if (REDUCED_MOTION()) return;
      this.rings.push({ x, y, color, r: 10, maxR, life: 1.0, decay: 0.048, lineWidth });
    }

    playElementalStrike(fromEl, toEl, elementCode = 'FL', isCrit = false) {
      if (REDUCED_MOTION()) return;
      const p1 = this.localPoint(fromEl);
      const p2 = this.localPoint(toEl);
      const spec = ELEMENT_VFX[elementCode] || ELEMENT_VFX.FL;

      // 1. Travel projectile / lightning / beam from attacker to defender
      this.beams.push({
        x1: p1.x,
        y1: p1.y,
        x2: p2.x,
        y2: p2.y,
        color: spec.primary,
        secondary: spec.secondary,
        style: spec.style,
        life: 1.0,
        decay: isCrit ? 0.036 : 0.048,
        width: isCrit ? 9 : 5.5,
      });

      // 2. Impact explosion + slash arc + shockwave
      this.slashes.push({
        x: p2.x,
        y: p2.y,
        color: spec.primary,
        secondary: spec.secondary,
        angle: -0.65 + (Math.random() - 0.5) * 0.6,
        radius: isCrit ? 76 : 54,
        life: 1.0,
        decay: 0.055,
      });

      const shape = spec.style === 'frost' || spec.style === 'quake' ? 'shard' : 'circle';
      this.spawnBurst(p2.x, p2.y, spec.primary, spec.secondary, isCrit ? 40 : 24, isCrit ? 1.35 : 1.0, shape);
      this.spawnRing(p2.x, p2.y, spec.primary, isCrit ? 128 : 88, isCrit ? 5.5 : 3.5);
      if (isCrit) {
        this.spawnRing(p2.x, p2.y, '#ffffff', 96, 3);
        this.triggerHitstop(4);
      } else {
        this.triggerHitstop(2);
      }
    }

    playShieldShatter(targetEl) {
      if (REDUCED_MOTION()) return;
      const p = this.localPoint(targetEl);
      this.spawnBurst(p.x, p.y, '#38bdf8', '#e0f2fe', 30, 1.15, 'shard');
      this.spawnRing(p.x, p.y, '#7dd3fc', 108, 5);
    }

    playHealAura(targetEl) {
      if (REDUCED_MOTION()) return;
      const p = this.localPoint(targetEl);
      for (let i = 0; i < 20; i++) {
        this.particles.push({
          x: p.x + (Math.random() - 0.5) * 90,
          y: p.y + 30 + (Math.random() - 0.5) * 35,
          vx: (Math.random() - 0.5) * 0.8,
          vy: -(1.6 + Math.random() * 2.4),
          r: 2.5 + Math.random() * 3.5,
          life: 1.0,
          decay: 0.022,
          color: i % 2 === 0 ? '#4ade80' : '#fef08a',
          drag: 0.98,
          gravity: -0.02,
          shape: 'circle',
          rot: 0,
          vrot: 0,
        });
      }
      this.spawnRing(p.x, p.y, '#34d399', 94, 3);
    }

    playKoShatter(targetEl, color = '#f87171') {
      if (REDUCED_MOTION()) return;
      const p = this.localPoint(targetEl);
      this.spawnBurst(p.x, p.y, color, '#fef08a', 42, 1.4, 'shard');
      this.spawnRing(p.x, p.y, color, 140, 6);
      this.triggerHitstop(5);
    }

    playVictoryConfetti() {
      if (REDUCED_MOTION() || !this.w) return;
      const cols = ['#fde047', '#f59e0b', '#38bdf8', '#34d399', '#f472b6', '#ffffff'];
      for (let i = 0; i < 55; i++) {
        this.particles.push({
          x: this.w * (0.2 + Math.random() * 0.6),
          y: this.h * 0.28 + (Math.random() - 0.5) * 50,
          vx: (Math.random() - 0.5) * 9,
          vy: -(3.5 + Math.random() * 6.5),
          r: 3 + Math.random() * 4.5,
          life: 1.0,
          decay: 0.011 + Math.random() * 0.008,
          color: cols[i % cols.length],
          drag: 0.985,
          gravity: 0.14,
          shape: 'shard',
          rot: Math.random() * Math.PI * 2,
          vrot: (Math.random() - 0.5) * 0.28,
        });
      }
    }

    _drawTargetingArrow(ctx) {
      const a = this.arrow;
      if (!a) return;
      const mx = (a.fromX + a.toX) * 0.5;
      const my = Math.min(a.fromY, a.toY) - 70;
      const col = a.locked ? '#4ade80' : a.color;

      ctx.save();
      ctx.globalCompositeOperation = 'lighter';

      // Soft outer glow spline
      ctx.beginPath();
      ctx.moveTo(a.fromX, a.fromY);
      ctx.quadraticCurveTo(mx, my, a.toX, a.toY);
      ctx.strokeStyle = hexToRgba(col, 0.35);
      ctx.lineWidth = 14;
      ctx.lineCap = 'round';
      ctx.stroke();

      // Core dashed animated energy stream
      ctx.beginPath();
      ctx.moveTo(a.fromX, a.fromY);
      ctx.quadraticCurveTo(mx, my, a.toX, a.toY);
      ctx.strokeStyle = col;
      ctx.lineWidth = 4.5;
      ctx.setLineDash([12, 10]);
      ctx.lineDashOffset = -this.t * 140;
      ctx.stroke();
      ctx.setLineDash([]);

      // Target Reticle at cursor/target
      const pulse = 1 + 0.14 * Math.sin(this.t * 10);
      const r = (a.locked ? 26 : 18) * pulse;
      ctx.beginPath();
      ctx.arc(a.toX, a.toY, r, 0, Math.PI * 2);
      ctx.strokeStyle = col;
      ctx.lineWidth = 3;
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(a.toX, a.toY, 6, 0, Math.PI * 2);
      ctx.fillStyle = '#ffffff';
      ctx.fill();

      ctx.restore();
    }

    _loop() {
      this.raf = requestAnimationFrame(this._loop);
      if (!this.ctx || !this.canvas || document.hidden) return;
      if (!this.w || !this.h) this.resize();
      const ctx = this.ctx;

      if (this.hitstopFrames > 0) {
        this.hitstopFrames--;
        return;
      }

      this.t += 0.016;
      ctx.clearRect(0, 0, this.w, this.h);
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';

      // 1. Beams / Elemental Projectiles
      for (let i = this.beams.length - 1; i >= 0; i--) {
        const b = this.beams[i];
        b.life -= b.decay;
        if (b.life <= 0) { this.beams.splice(i, 1); continue; }
        ctx.save();
        ctx.globalAlpha = Math.min(1, b.life * 1.4);
        if (b.style === 'lightning' || b.style === 'chaos') {
          ctx.beginPath();
          ctx.moveTo(b.x1, b.y1);
          const steps = 6;
          for (let s = 1; s < steps; s++) {
            const p = s / steps;
            const jx = (Math.random() - 0.5) * 34;
            const jy = (Math.random() - 0.5) * 24;
            ctx.lineTo(b.x1 + (b.x2 - b.x1) * p + jx, b.y1 + (b.y2 - b.y1) * p + jy);
          }
          ctx.lineTo(b.x2, b.y2);
          ctx.strokeStyle = b.color;
          ctx.lineWidth = b.width * 1.8;
          ctx.stroke();
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = Math.max(2, b.width * 0.55);
          ctx.stroke();
        } else {
          const grad = ctx.createLinearGradient(b.x1, b.y1, b.x2, b.y2);
          grad.addColorStop(0, hexToRgba(b.color, 0.1));
          grad.addColorStop(0.55, b.color);
          grad.addColorStop(1, b.secondary);
          ctx.beginPath();
          ctx.moveTo(b.x1, b.y1);
          ctx.lineTo(b.x2, b.y2);
          ctx.strokeStyle = grad;
          ctx.lineWidth = b.width * (0.6 + b.life * 0.8);
          ctx.lineCap = 'round';
          ctx.stroke();
        }
        ctx.restore();
      }

      // 2. Impact Slash Arcs
      for (let i = this.slashes.length - 1; i >= 0; i--) {
        const s = this.slashes[i];
        s.life -= s.decay;
        if (s.life <= 0) { this.slashes.splice(i, 1); continue; }
        ctx.save();
        ctx.translate(s.x, s.y);
        ctx.rotate(s.angle);
        ctx.globalAlpha = s.life;
        ctx.beginPath();
        ctx.arc(0, 0, s.radius * (1.15 - s.life * 0.25), -0.85, 0.85);
        ctx.strokeStyle = s.color;
        ctx.lineWidth = 10 * s.life;
        ctx.lineCap = 'round';
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(0, 0, s.radius * (1.15 - s.life * 0.25), -0.65, 0.65);
        ctx.strokeStyle = s.secondary;
        ctx.lineWidth = 4 * s.life;
        ctx.stroke();
        ctx.restore();
      }

      // 3. Shockwave Rings
      for (let i = this.rings.length - 1; i >= 0; i--) {
        const rg = this.rings[i];
        rg.life -= rg.decay;
        if (rg.life <= 0) { this.rings.splice(i, 1); continue; }
        const curR = rg.r + (rg.maxR - rg.r) * (1 - rg.life);
        ctx.save();
        ctx.globalAlpha = rg.life * 0.85;
        ctx.beginPath();
        ctx.arc(rg.x, rg.y, curR, 0, Math.PI * 2);
        ctx.strokeStyle = rg.color;
        ctx.lineWidth = rg.lineWidth * rg.life;
        ctx.stroke();
        ctx.restore();
      }

      // 4. Particles
      for (let i = this.particles.length - 1; i >= 0; i--) {
        const p = this.particles[i];
        p.x += p.vx;
        p.y += p.vy;
        p.vx *= p.drag;
        p.vy = p.vy * p.drag + p.gravity;
        p.rot += p.vrot;
        p.life -= p.decay;
        if (p.life <= 0) { this.particles.splice(i, 1); continue; }
        ctx.save();
        ctx.globalAlpha = p.life;
        ctx.translate(p.x, p.y);
        if (p.shape === 'shard') {
          ctx.rotate(p.rot);
          ctx.fillStyle = p.color;
          ctx.beginPath();
          ctx.moveTo(0, -p.r * 1.4);
          ctx.lineTo(p.r, 0);
          ctx.lineTo(0, p.r * 1.4);
          ctx.lineTo(-p.r * 0.7, 0);
          ctx.closePath();
          ctx.fill();
        } else {
          const g = ctx.createRadialGradient(0, 0, 0, 0, 0, p.r * 2.2);
          g.addColorStop(0, '#ffffff');
          g.addColorStop(0.42, p.color);
          g.addColorStop(1, hexToRgba(p.color, 0));
          ctx.fillStyle = g;
          ctx.beginPath();
          ctx.arc(0, 0, p.r * 2.2, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
      }

      ctx.restore();

      // 5. Interactive Targeting Arrow (drawn cleanly on top)
      this._drawTargetingArrow(ctx);
    }
  }

  window.DragonCardVFX = {
    create(canvas) {
      return new CardVfxEngine(canvas);
    },
    ELEMENT_VFX,
  };
})();
