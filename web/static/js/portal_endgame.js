/* Dragon Realm Phase 2 — 11-Tier SVG Rank Crests, Odometer FX, Arcane Shrines & Imperial Gold Vault */
(function () {
  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson, showCelebModal } = window.DRFX;

  // ==================== 1. CUSTOM SVG RANK CRESTS (11 MAJOR TIERS x 5 DIVISIONS) ====================

  const TIER_PALETTE = {
    unranked:    { c1: '#64748b', c2: '#334155', high: false, mythic: false, shape: 'hex' },
    bronze:      { c1: '#cd7f32', c2: '#7c3f14', high: false, mythic: false, shape: 'shield' },
    silver:      { c1: '#e2e8f0', c2: '#64748b', high: false, mythic: false, shape: 'shield' },
    gold:        { c1: '#fbbf24', c2: '#b45309', high: false, mythic: false, shape: 'shield' },
    platinum:    { c1: '#38bdf8', c2: '#0369a1', high: true,  mythic: false, shape: 'gem' },
    diamond:     { c1: '#60a5fa', c2: '#3730a3', high: true,  mythic: false, shape: 'gem' },
    master:      { c1: '#c084fc', c2: '#7e22ce', high: true,  mythic: false, shape: 'wing' },
    grandmaster: { c1: '#fb7185', c2: '#9f1239', high: true,  mythic: false, shape: 'wing' },
    challenger:  { c1: '#f97316', c2: '#c2410c', high: true,  mythic: true,  shape: 'crown' },
    legend:      { c1: '#fde047', c2: '#a16207', high: true,  mythic: true,  shape: 'crown' },
    mythic:      { c1: '#f472b6', c2: '#701a75', high: true,  mythic: true,  shape: 'star' },
    eternal:     { c1: '#22d3ee', c2: '#f59e0b', high: true,  mythic: true,  shape: 'eternal' },
  };

  let svgGradSeq = 0;

  function renderRankSvg(majorKey, divisionRoman, size = 18) {
    const key = String(majorKey || 'unranked').toLowerCase();
    const pal = TIER_PALETTE[key] || TIER_PALETTE.unranked;
    const gid = `rkg${++svgGradSeq}`;
    let pathHtml = '';

    if (pal.shape === 'shield') {
      pathHtml = `<path d="M12 2L20 5.5V12C20 16.8 16.5 20.5 12 22C7.5 20.5 4 16.8 4 12V5.5L12 2Z" fill="url(#${gid})" stroke="#fff" stroke-opacity="0.45" stroke-width="1.1"/>`;
    } else if (pal.shape === 'gem') {
      pathHtml = `<polygon points="12,1.5 21,8.5 17.5,21 6.5,21 3,8.5" fill="url(#${gid})" stroke="#e0f2fe" stroke-opacity="0.65" stroke-width="1.1"/><polygon points="12,4.5 17.5,9.5 12,18 6.5,9.5" fill="#fff" fill-opacity="0.22"/>`;
    } else if (pal.shape === 'wing') {
      pathHtml = `<path d="M12 1.5L15 6L22 5L18.5 12L21 17L12 22.5L3 17L5.5 12L2 5L9 6Z" fill="url(#${gid})" stroke="#fff" stroke-opacity="0.55" stroke-width="1.1"/>`;
    } else if (pal.shape === 'crown') {
      pathHtml = `<path d="M3 17L1.5 7L7.5 11L12 2.5L16.5 11L22.5 7L21 17L12 22Z" fill="url(#${gid})" stroke="#fef08a" stroke-opacity="0.8" stroke-width="1.1"/>`;
    } else if (pal.shape === 'star') {
      pathHtml = `<polygon points="12,1 14.9,8.2 22.6,8.8 16.7,13.9 18.6,21.5 12,17.4 5.4,21.5 7.3,13.9 1.4,8.8 9.1,8.2" fill="url(#${gid})" stroke="#fbcfe8" stroke-width="1.1"/>`;
    } else if (pal.shape === 'eternal') {
      pathHtml = `<circle cx="12" cy="12" r="10.2" fill="none" stroke="url(#${gid})" stroke-width="1.4" stroke-dasharray="3 2"/><polygon points="12,1.5 15.2,8.5 22.5,12 15.2,15.5 12,22.5 8.8,15.5 1.5,12 8.8,8.5" fill="url(#${gid})" stroke="#fff" stroke-width="1"/>`;
    } else {
      pathHtml = `<polygon points="12,3 20,7.5 20,16.5 12,21 4,16.5 4,7.5" fill="url(#${gid})" stroke="#94a3b8" stroke-width="1"/>`;
    }

    const rom = divisionRoman
      ? `<text x="12" y="15.2" text-anchor="middle" font-size="7.6" font-weight="900" fill="#09070f" stroke="#fff" stroke-width="0.35" paint-order="stroke">${esc(divisionRoman)}</text>`
      : '';

    return `<svg class="rank-crest-svg" width="${size}" height="${size}" viewBox="0 0 24 24" aria-hidden="true">
      <defs><linearGradient id="${gid}" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="${pal.c1}"/><stop offset="100%" stop-color="${pal.c2}"/>
      </linearGradient></defs>
      ${pathHtml}${rom}
    </svg>`;
  }

  function renderRankBadge(rankObj, opts = {}) {
    if (!rankObj || rankObj.code === 'UNRANKED') {
      if (opts.hideUnranked) return '';
      return `<span class="rank-crest-pill" style="--rk-c1:#64748b;">${renderRankSvg('unranked', '', opts.size || 16)}<span>Tân Binh</span></span>`;
    }
    const key = String(rankObj.major_key || 'bronze').toLowerCase();
    const pal = TIER_PALETTE[key] || TIER_PALETTE.bronze;
    const c1 = rankObj.color_primary || pal.c1;
    const cls = `rank-crest-pill${pal.high ? ' tier-high' : ''}${pal.mythic ? ' tier-mythic' : ''}`;
    const label = opts.short ? (rankObj.short_label || rankObj.name_vi) : (rankObj.name_vi || rankObj.short_label);
    const bonusHtml = opts.showBonus && rankObj.stat_bonus_pct
      ? ` <span style="color:#fde047;">+${Math.round(rankObj.stat_bonus_pct * 100)}%</span>`
      : '';
    return `<span class="${cls}" style="--rk-c1:${esc(c1)};" title="${esc(rankObj.name_vi || '')} (+${Math.round((rankObj.stat_bonus_pct || 0) * 100)}% HP/ATK)">
      ${renderRankSvg(key, rankObj.division_roman || '', opts.size || 17)}
      <span>${esc(label)}${bonusHtml}</span>
    </span>`;
  }

  window.DRCrest = { renderSvg: renderRankSvg, renderBadge: renderRankBadge, palette: TIER_PALETTE };

  // ==================== 2. DESIGN SPELLS: ODOMETER & FLOATING DELTA FX ====================

  window.DRFX.animateNumber = function animateNumber(el, fromVal, toVal, durationMs = 460) {
    if (!el) return;
    const start = Number(fromVal) || 0;
    const end = Number(toVal) || 0;
    if (start === end || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      el.textContent = fmtNum(end);
      return;
    }
    const t0 = performance.now();
    function tick(now) {
      const p = Math.min(1, (now - t0) / durationMs);
      const eased = 1 - Math.pow(1 - p, 3);
      el.textContent = fmtNum(Math.round(start + (end - start) * eased));
      if (p < 1) requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);
  };

  window.DRFX.floatDelta = function floatDelta(anchorEl, text, color = '#34d399') {
    const pop = document.createElement('div');
    pop.className = 'dr-float-delta';
    pop.style.color = color;
    pop.textContent = text;
    if (anchorEl && anchorEl.getBoundingClientRect) {
      const r = anchorEl.getBoundingClientRect();
      pop.style.left = `${r.left + r.width / 2}px`;
      pop.style.top = `${Math.max(40, r.top - 6)}px`;
    } else {
      pop.style.left = '50%';
      pop.style.top = '36%';
    }
    document.body.appendChild(pop);
    setTimeout(() => pop.remove(), 1200);
  };

  // ==================== 3. 2.5D CELESTIAL SHRINE TEMPLE & IMPERIAL TREASURY STAGE ====================

  let SHRINE_DATA = null;
  let SHRINE_SUBTAB = 'shrines';
  let SELECTED_SHRINE_EL = 'FL';

  const VAULT_RELIC_SVG = {
    orb_mystery_box: `<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#fde047" stroke-width="1.8"><circle cx="12" cy="12" r="9" fill="rgba(251,191,36,0.22)"/><path d="M12 5l2.2 4.8L19 12l-4.8 2.2L12 19l-2.2-4.8L5 12l4.8-2.2L12 5z" fill="#fef08a"/></svg>`,
    joker_gold_pouch: `<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#c084fc" stroke-width="1.8"><rect x="4" y="3" width="16" height="18" rx="3" fill="rgba(192,132,252,0.2)"/><polygon points="12,7 15,12 12,17 9,12" fill="#e9d5ff"/></svg>`,
    perk_gold_forge: `<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#f472b6" stroke-width="1.8"><polygon points="12,2 20,9 16,21 8,21 4,9" fill="rgba(244,114,182,0.24)"/><polygon points="12,6 16,10 12,17 8,10" fill="#fbcfe8"/></svg>`,
    food_caravan: `<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#34d399" stroke-width="1.8"><path d="M12 21c4.5 0 7-3.2 7-7.5 0-4-3.5-7.5-7-10.5-3.5 3-7 6.5-7 10.5 0 4.3 2.5 7.5 7 7.5z" fill="rgba(52,211,153,0.24)"/><path d="M12 21V11"/></svg>`,
    blessing_war: `<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#fb7185" stroke-width="1.8"><polyline points="14.5 17.5 3 6 3 3 6 3 17.5 14.5"/><line x1="13" y1="19" x2="19" y2="13"/><line x1="16" y1="16" x2="20" y2="20"/></svg>`,
    blessing_prosperity: `<svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#38bdf8" stroke-width="1.8"><path d="M6 9H4.5a2.5 2.5 0 0 1 0-5H6M18 9h1.5a2.5 2.5 0 0 0 0-5H18M4 22h16M18 2H6v7a6 6 0 0 0 12 0V2Z" fill="rgba(56,189,248,0.18)"/></svg>`,
  };

  function skeletonHtml() {
    return `<div class="dr-skeleton-grid">${Array.from({ length: 6 }, () => '<div class="dr-skeleton-card"></div>').join('')}</div>`;
  }

  window.loadPortalShrinesVault = async function loadPortalShrinesVault() {
    const root = document.getElementById('shrines-vault-root');
    if (!root) return;
    if (!SHRINE_DATA) root.innerHTML = skeletonHtml();
    const data = await apiJson('/api/portal/me/shrines_vault');
    if (data.status === 401 || !data.ok) {
      root.innerHTML = `
        <div class="world-gate-card">
          <h2>🏛️ Thánh Điện 12 Nguyên Tố &amp; Kho Báu Hoàng Kim</h2>
          <p style="color:#cbd5e1;font-size:13.5px;margin-bottom:16px;">Đăng nhập bằng mã <code>/web</code> để bước vào Thánh Điện cường hóa toàn đàn rồng và trao đổi Kho Báu Hoàng Kim mỗi ngày!</p>
          <div class="auth-bar" style="justify-content:center;">
            <input id="otp-in-shrines" class="otp-in" maxlength="6" placeholder="Nhập mã /web">
            <button class="btn-sm" onclick="submitOtpLogin('otp-in-shrines')">🔑 Đăng Nhập Ngay</button>
          </div>
        </div>`;
      return;
    }
    SHRINE_DATA = data;
    renderShrinesVault();
  };

  window.setShrineSubtab = function (sub) {
    if (window.DragonAudio) DragonAudio.play('tab');
    SHRINE_SUBTAB = sub;
    renderShrinesVault();
  };

  window.selectShrineElement = function (elCode, evEl) {
    if (window.DragonAudio) DragonAudio.play('shrine');
    SELECTED_SHRINE_EL = elCode;
    renderShrinesVault();
    const core = document.querySelector('.shrine-altar-core');
    const sel = (SHRINE_DATA?.shrines || []).find(s => s.element === elCode);
    if (window.DragonFX && core && sel) {
      DragonFX.burst(core, sel.color || '#fbbf24', 18);
    }
  };

  window.renderShrinesVault = function renderShrinesVault() {
    const root = document.getElementById('shrines-vault-root');
    if (!root || !SHRINE_DATA) return;
    const p = SHRINE_DATA.player;
    const shrines = SHRINE_DATA.shrines || [];
    const vault = SHRINE_DATA.vault || { items: [], active_buffs: {} };
    const activeBuffList = Object.values(vault.active_buffs || {});

    const selected = shrines.find(s => s.element === SELECTED_SHRINE_EL) || shrines[0];
    if (selected) SELECTED_SHRINE_EL = selected.element;
    const stageColor = SHRINE_SUBTAB === 'shrines' ? (selected?.color || '#f59e0b') : '#f59e0b';
    const bgUrl = SHRINE_SUBTAB === 'shrines'
      ? '/static/img/world/shrine_sanctuary_bg.webp?v=1'
      : '/static/img/world/gold_vault_bg.webp?v=1';

    const topHudHtml = `
      <div class="wg-hud-top">
        <div class="wg-hud-left">
          <div class="wg-camera-switch">
            <button class="wg-cam-btn ${SHRINE_SUBTAB === 'shrines' ? 'active' : ''}" onclick="setShrineSubtab('shrines')">
              🏛️ Thánh Điện 12 Nguyên Tố (${SHRINE_DATA.total_shrine_levels}/${SHRINE_DATA.max_total_shrine_levels})
            </button>
            <button class="wg-cam-btn ${SHRINE_SUBTAB === 'vault' ? 'active' : ''}" onclick="setShrineSubtab('vault')">
              👑 Kho Báu Hoàng Kim
            </button>
          </div>
        </div>
        <div class="wg-hud-actions">
          <span class="wg-status-pill" style="padding:7px 14px;">
            🪙 Vàng: <b id="shrine-gold-val" style="color:#fde047;">${fmtNum(p.gold)}</b>
          </span>
          ${activeBuffList.map(b => {
            const nm = b.buff_id === 'blessing_war' ? '⚔️ Chiến Thần +10%' : '🌾 Phú Quý +15% • 🪙 +10%';
            return `<span class="wg-status-pill" style="border-color:rgba(52,211,153,0.55);color:#6ee7b7;padding:7px 12px;">${nm} (${fmtCountdown(b.remaining_sec)})</span>`;
          }).join('')}
        </div>
      </div>`;

    if (SHRINE_SUBTAB === 'shrines' && selected) {
      // Arrange 12 Elemental Pedestals cleanly in a ceremonial elliptical ring centered on the painted golden astrolabe
      const cx = 53;
      const cy = 52;
      const rx = 38;
      const ry = 37;
      const pedestalsHtml = shrines.map((s, idx) => {
        const deg = -90 + idx * 30;
        const rad = (deg * Math.PI) / 180;
        const px = (cx + rx * Math.cos(rad)).toFixed(1);
        const py = (cy + ry * Math.sin(rad)).toFixed(1);
        const isSel = s.element === selected.element;
        const canAfford = !s.is_max && p.gold >= s.next_cost_gold;
        const bobDelay = (idx * -0.28).toFixed(2);
        return `
          <button type="button"
            class="shrine-node-pedestal ${s.level > 0 ? 'lit' : ''} ${isSel ? 'selected' : ''}"
            style="left:${px}%;top:${py}%;--el-col:${esc(s.color)};--bob-delay:${bobDelay}s;"
            title="Điện Thờ ${esc(s.name_vi)} • Lv.${s.level}/${s.max_level} (+${s.stat_bonus_pct}% HP/ATK)"
            onclick="selectShrineElement('${esc(s.element)}', this)">
            ${canAfford ? '<span class="shrine-node-dot" title="Đủ Vàng nâng cấp"></span>' : ''}
            <span class="shrine-node-em">${esc(s.emoji)}</span>
            <span class="shrine-node-lv">Lv.${s.level}</span>
          </button>`;
      }).join('');

      const magicCircleSvg = `
        <svg class="shrine-magic-circle-svg" viewBox="0 0 320 320" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <g class="mc-ring-outer">
            <circle cx="160" cy="160" r="146" fill="none" stroke="currentColor" stroke-width="1.3" stroke-dasharray="14 8 3 8" opacity="0.58"/>
            <circle cx="160" cy="160" r="134" fill="none" stroke="currentColor" stroke-width="0.9" opacity="0.34"/>
            <polygon points="160,18 283,89 283,231 160,302 37,231 37,89" fill="none" stroke="currentColor" stroke-width="1" opacity="0.32"/>
          </g>
          <g class="mc-ring-mid">
            <circle cx="160" cy="160" r="108" fill="none" stroke="currentColor" stroke-width="1.5" stroke-dasharray="6 6" opacity="0.65"/>
            <polygon points="160,54 252,213 68,213" fill="none" stroke="currentColor" stroke-width="1.15" opacity="0.46"/>
            <polygon points="160,266 68,107 252,107" fill="none" stroke="currentColor" stroke-width="1.15" opacity="0.46"/>
          </g>
          <g class="mc-ring-inner">
            <circle cx="160" cy="160" r="76" fill="none" stroke="#fef08a" stroke-width="1.4" stroke-dasharray="22 10" opacity="0.72"/>
          </g>
        </svg>`;

      const circ = 2 * Math.PI * 27;
      const pct = Math.min(1, selected.level / Math.max(1, selected.max_level));
      const dashOffset = (circ * (1 - pct)).toFixed(1);
      const canUp = !selected.is_max && p.gold >= selected.next_cost_gold;
      const sealsHtml = [5, 10, 15, 20, 25].map(m =>
        `<div class="shrine-seal ${selected.level >= m ? 'lit' : ''}">Lv.${m}<br>+2% 🪙</div>`
      ).join('');

      const quickStripHtml = shrines.map(s => `
        <button type="button" class="shrine-mini-chip ${s.element === selected.element ? 'active' : ''}" style="--el-col:${esc(s.color)};" onclick="selectShrineElement('${esc(s.element)}')">
          <span>${esc(s.emoji)} ${esc(s.name_vi)}</span>
          <b style="color:${s.level > 0 ? '#fde047' : '#94a3b8'};">Lv.${s.level}</b>
        </button>`).join('');

      root.innerHTML = `
        <div class="shrine-stage-viewport" style="--sel-col:${esc(stageColor)};">
          <div class="shrine-stage-bg" style="background-image:url('${bgUrl}');"></div>
          <div class="shrine-stage-scrim"></div>
          <canvas id="shrine-vfx-canvas" class="shrine-vfx-canvas"></canvas>
          ${topHudHtml}

          <div class="shrine-altar-arena">
            ${magicCircleSvg}
            <div class="shrine-altar-core">
              <span class="shrine-core-emoji">${esc(selected.emoji)}</span>
              <span class="shrine-core-title">${esc(selected.name_vi)}</span>
              <span class="shrine-core-lv">LV.${selected.level} / ${selected.max_level}</span>
            </div>
            ${pedestalsHtml}
          </div>

          <aside class="shrine-inspector-hud">
            <span class="rpg-corner tl"></span><span class="rpg-corner tr"></span>
            <span class="rpg-corner bl"></span><span class="rpg-corner br"></span>
            <div class="shrine-insp-head">
              <div class="shrine-ring-wrap">
                <svg class="shrine-ring-svg" viewBox="0 0 64 64">
                  <circle cx="32" cy="32" r="27" fill="none" stroke="rgba(255,255,255,0.12)" stroke-width="4.5"/>
                  <circle cx="32" cy="32" r="27" fill="none" stroke="${esc(selected.color)}" stroke-width="4.5" stroke-linecap="round"
                    stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${dashOffset}"/>
                </svg>
                <span class="shrine-ring-icon">${esc(selected.emoji)}</span>
              </div>
              <div style="min-width:0;flex:1;">
                <div style="font-size:10.5px;text-transform:uppercase;letter-spacing:0.1em;color:${esc(selected.accent || selected.color)};font-weight:800;">Thánh Điện Nguyên Tố</div>
                <div style="font-family:var(--font-display);font-size:21px;font-weight:700;color:#fef0c7;line-height:1.15;">Điện Thờ ${esc(selected.name_vi)}</div>
                <div style="font-size:12px;color:#b6aec4;margin-top:2px;">Đang cường hóa <b style="color:#7dd3fc;">${selected.affected_dragons}</b> rồng trong đàn</div>
              </div>
            </div>

            <div class="shrine-stat-grid">
              <div class="shrine-stat-tile">
                <span>Buff Toàn Hệ</span>
                <strong style="color:#34d399;">+${selected.stat_bonus_pct}% HP/ATK</strong>
              </div>
              <div class="shrine-stat-tile">
                <span>Sản Lượng Vàng</span>
                <strong style="color:#fde047;">+${selected.gold_bonus_pct}% /Phút</strong>
              </div>
            </div>

            <div>
              <div style="font-size:11px;font-weight:800;color:#b6aec4;margin-bottom:6px;display:flex;justify-content:space-between;">
                <span>5 Ấn Ký Cổ Tự (Mốc Vàng)</span>
                <span style="color:#fde047;">Tối đa +10% Vàng</span>
              </div>
              <div class="shrine-seal-row">${sealsHtml}</div>
            </div>

            <div style="font-size:11.5px;color:#94a3b8;line-height:1.45;background:rgba(8,6,16,0.58);padding:9px 11px;border-radius:10px;border:1px solid rgba(255,255,255,0.06);">
              Rồng mang hệ chính <b style="color:#fef0c7;">${esc(selected.name_vi)}</b> nhận <b>100%</b> buff Điện Thờ; hệ phụ nhận <b>35%</b> cộng dồn trực tiếp vào Lực Chiến &amp; mọi trận đánh!
            </div>

            <button class="wg-cta-collect shrine-upgrade-btn" style="width:100%;justify-content:center;padding:13px 16px;margin-top:auto;font-size:13.5px;${canUp ? '' : 'opacity:0.45;filter:grayscale(0.5);cursor:not-allowed;'}"
              ${canUp ? '' : 'disabled'} onclick="upgradePortalShrine('${esc(selected.element)}', this)">
              ${selected.is_max
                ? '👑 ĐÃ ĐẠT CẤP TỐI THƯỢNG LV.25'
                : `⚡ Nâng Lên Lv.${selected.level + 1} (+1% HP/ATK) • ${fmtNum(selected.next_cost_gold)} 🪙`}
            </button>
          </aside>
        </div>
        <div class="shrine-quick-strip">${quickStripHtml}</div>`;

      // Mount live 60fps Canvas VFX (Elemental weather + animated Ley-Line beams!)
      requestAnimationFrame(() => {
        const cvs = document.getElementById('shrine-vfx-canvas');
        const vp = root.querySelector('.shrine-stage-viewport');
        if (!cvs || !vp || !window.DragonFX) return;
        const vpRect = vp.getBoundingClientRect();
        const coreEl = root.querySelector('.shrine-altar-core');
        const coreRect = coreEl ? coreEl.getBoundingClientRect() : null;
        const coreNorm = coreRect && vpRect.width
          ? {
              x: (coreRect.left + coreRect.width * 0.5 - vpRect.left) / vpRect.width,
              y: (coreRect.top + coreRect.height * 0.5 - vpRect.top) / vpRect.height,
            }
          : { x: 0.34, y: 0.54 };
        const nodeList = Array.from(root.querySelectorAll('.shrine-node-pedestal')).map((el, idx) => {
          const r = el.getBoundingClientRect();
          const sh = shrines[idx] || {};
          return {
            key: sh.element,
            color: sh.color,
            level: sh.level || 0,
            x: vpRect.width ? (r.left + r.width * 0.5 - vpRect.left) / vpRect.width : 0.34,
            y: vpRect.height ? (r.top + r.height * 0.5 - vpRect.top) / vpRect.height : 0.54,
          };
        });
        DragonFX.mountShrineCanvas(cvs, {
          selectedKey: selected.element,
          selectedColor: selected.color,
          core: coreNorm,
          nodes: nodeList,
        });
      });
      return;
    }

    // Imperial Dragon Treasury Stage (Gold Vault inside 16:9 Treasury Hall!)
    const vaultCards = (vault.items || []).map(it => {
      const soldOut = it.remaining_today <= 0;
      const canBuy = !soldOut && p.gold >= it.current_price_gold;
      const quotaPips = Array.from({ length: it.daily_limit }, (_, idx) =>
        `<span class="vault-q-pip ${idx < it.remaining_today ? 'avail' : ''}"></span>`
      ).join('');
      const iconSvg = VAULT_RELIC_SVG[it.item_id] || VAULT_RELIC_SVG.orb_mystery_box;
      const buffNote = it.active_buff_remaining_sec > 0
        ? `<div style="font-size:11px;color:#34d399;font-weight:800;">✅ Đang hiệu lực: còn ${fmtCountdown(it.active_buff_remaining_sec)}</div>`
        : '';
      return `
        <div class="vault-relic-stall" style="--vt-col:${esc(it.accent || '#fbbf24')};">
          <div class="vault-relic-top">
            <div class="vault-relic-icon">${iconSvg}</div>
            <div style="flex:1;min-width:0;">
              <div style="font-family:var(--font-display);font-weight:700;font-size:15px;color:#fef0c7;line-height:1.2;">${esc(it.name_vi)}</div>
              <div style="display:flex;align-items:center;gap:8px;margin-top:4px;">
                <span style="font-size:10.5px;font-weight:800;color:${soldOut ? '#f87171' : '#fde047'};">Lượt hôm nay: ${it.remaining_today}/${it.daily_limit}</span>
                <div class="vault-quota-pips">${quotaPips}</div>
              </div>
            </div>
          </div>
          <div style="font-size:12px;color:#cbd5e1;line-height:1.42;">${esc(it.desc_vi)}</div>
          ${buffNote}
          <button class="btn-forge" style="width:100%;margin-top:auto;" ${!canBuy ? 'disabled' : ''} onclick="buyPortalGoldVault('${esc(it.item_id)}', this)">
            ${soldOut
              ? '<span>Đã Hết Lượt Hôm Nay</span><small>Làm mới lúc 00:00 (VN)</small>'
              : `<span>🪙 Đổi Ngay</span><small>${fmtNum(it.current_price_gold)} Vàng${canBuy ? '' : ' (Chưa đủ)'}</small>`}
          </button>
        </div>`;
    }).join('');

    root.innerHTML = `
      <div class="shrine-stage-viewport" style="--sel-col:#f59e0b;">
        <div class="shrine-stage-bg" style="background-image:url('${bgUrl}');"></div>
        <div class="shrine-stage-scrim"></div>
        <canvas id="vault-vfx-canvas" class="shrine-vfx-canvas"></canvas>
        ${topHudHtml}
        <div class="vault-stage-grid">${vaultCards}</div>
      </div>`;
    requestAnimationFrame(() => {
      const cvs = document.getElementById('vault-vfx-canvas');
      if (cvs && window.DragonFX) DragonFX.mountWorldCanvas(cvs, 'farm');
    });
  };

  window.upgradePortalShrine = async function (elCode, btn) {
    if (btn) btn.disabled = true;
    const oldGold = SHRINE_DATA?.player?.gold || 0;
    const res = await apiJson(`/api/portal/me/shrines/${elCode}/upgrade`, { method: 'POST' });
    if (!res.ok) {
      if (window.DragonAudio) DragonAudio.play('error');
      toast(res.error || 'Nâng Điện Thờ thất bại!', false);
      if (btn) btn.disabled = false;
      return;
    }
    if (window.DragonAudio) DragonAudio.play('upgrade');
    const col = res.element_color || '#fbbf24';
    const core = document.querySelector('.shrine-altar-core');
    if (window.DragonFX) {
      DragonFX.burst(core || btn, col, 32);
      DragonFX.floatText(core || btn, `⚡ Lv.${res.new_level || ''} • +1% HP/ATK!`, col);
      DragonFX.shake(document.querySelector('.shrine-stage-viewport'));
    }
    burst(btn, '✨', 12);
    toast(res.message, true);
    await loadPortalShrinesVault();
    const gEl = document.getElementById('shrine-gold-val');
    if (gEl) window.DRFX.animateNumber(gEl, oldGold, res.new_gold_balance, 420);
    if (typeof loadMe === 'function') loadMe();
  };

  window.buyPortalGoldVault = async function (itemId, btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/gold_vault/buy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ item_id: itemId }),
    });
    if (!res.ok) {
      if (window.DragonAudio) DragonAudio.play('error');
      toast(res.error || 'Giao dịch Kho Báu thất bại!', false);
      if (btn) btn.disabled = false;
      return;
    }
    if (window.DragonAudio) DragonAudio.play('coin');
    if (window.DragonFX) {
      DragonFX.burst(btn, '#fde047', 26);
      DragonFX.floatText(btn, res.reward_summary || '👑 Đổi thành công!', '#fde047');
    }
    toast(res.message, true);
    await loadPortalShrinesVault();
    if (typeof loadMe === 'function') loadMe();
  };

  // ==================== 4. DRAGON ASCENSION, BLOODLINE TEMPERING & LIMIT BREAK ACTIONS ====================

  window.ascendPortalDragonRank = async function (dragonUid, btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson(`/api/portal/me/dragons/${dragonUid}/rank/ascend`, { method: 'POST' });
    if (!res.ok) {
      if (window.DragonAudio) DragonAudio.play('error');
      toast(res.error || 'Đột Phá Đại Cảnh Giới thất bại!', false);
      if (btn) btn.disabled = false;
      return;
    }
    if (window.DragonFX && DragonFX.playRitual) {
      DragonFX.playRitual({
        title: `⚡ ĐỘT PHÁ ${res.new_rank.name_vi.toUpperCase()}!`,
        subtitle: `Tăng sức mạnh chiến đấu toàn diện (+${res.new_rank.bonus_pct || 0}% Chỉ Số Rank)`,
        rarity: 'H',
        color: res.new_rank.color_primary || '#fde047',
        iconHtml: '👑',
        badgeText: 'THĂNG ĐẠI CẢNH GIỚI',
        footerText: res.message || '',
      });
    } else if (window.DragonAudio) {
      DragonAudio.play('ascend');
    }
    toast(res.message, true);
    if (typeof window.openDragonArmoryModal === 'function') {
      await window.openDragonArmoryModal(dragonUid, 'overview');
    }
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
    if (typeof loadMe === 'function') loadMe();
  };

  window.temperPortalDragon = async function (dragonUid, statKey, steps, btn) {
    if (btn) btn.disabled = true;
    const prevCp = Number(document.getElementById('armory-cp-num')?.dataset?.cp || 0);
    const res = await apiJson(`/api/portal/me/dragons/${dragonUid}/temper`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ stat_key: statKey, steps }),
    });
    if (!res.ok) {
      if (window.DragonAudio) DragonAudio.play('error');
      toast(res.error || 'Rèn Huyết Mạch thất bại!', false);
      if (btn) btn.disabled = false;
      return;
    }
    if (window.DragonAudio) DragonAudio.play('upgrade');
    if (window.DragonFX) {
      DragonFX.burst(btn, '#f97316', 24);
      DragonFX.floatText(btn, `🔥 Rèn +${steps}!`, '#fdba74');
    }
    toast(res.message, true);
    if (typeof window.openDragonArmoryModal === 'function') {
      await window.openDragonArmoryModal(dragonUid, 'tempering', prevCp);
    }
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
    if (typeof loadMe === 'function') loadMe();
  };

  window.limitBreakPortalDragon = async function (dragonUid, btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson(`/api/portal/me/dragons/${dragonUid}/limit_break`, { method: 'POST' });
    if (!res.ok) {
      if (window.DragonAudio) DragonAudio.play('error');
      toast(res.error || 'Đột Phá Cực Hạn thất bại!', false);
      if (btn) btn.disabled = false;
      return;
    }
    if (window.DragonFX && DragonFX.playRitual) {
      DragonFX.playRitual({
        title: `⚡ ĐỘT PHÁ CỰC HẠN LV.${res.new_level_cap}!`,
        subtitle: 'Phá vỡ giới hạn huyết mạch — sẵn sàng vươn tới đỉnh cao tối thượng!',
        rarity: 'M',
        color: '#c084fc',
        iconHtml: '⚡',
        badgeText: 'PHÁ VỠ GIỚI HẠN CẤP ĐỘ',
        footerText: res.message || '',
      });
    } else if (window.DragonAudio) {
      DragonAudio.play('ascend');
    }
    toast(res.message, true);
    if (typeof window.openDragonArmoryModal === 'function') {
      await window.openDragonArmoryModal(dragonUid, 'overview');
    }
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
    if (typeof loadMe === 'function') loadMe();
  };
})();
