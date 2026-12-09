/* Dragon Realm — AAA TCG Card Battle Tabletop Controller (Interactive PvP + Cinematic Replay) */
(function () {
  'use strict';

  const { esc, fmtNum, toast, apiJson } = window.DRFX;

  let OVERLAY_EL = null;
  let VFX = null;
  let RUN_TOKEN = 0;
  let ACTIVE_SESSION = null;

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, Math.max(16, ms)));
  const sfx = (name) => { if (window.DragonAudio) window.DragonAudio.play(name); };

  function ensureOverlay() {
    if (OVERLAY_EL && document.body.contains(OVERLAY_EL)) return OVERLAY_EL;
    OVERLAY_EL = document.createElement('div');
    OVERLAY_EL.id = 'tcg-battle-overlay';
    OVERLAY_EL.className = 'tcg-overlay';
    document.body.appendChild(OVERLAY_EL);
    return OVERLAY_EL;
  }

  function closeCardBattle(refreshAfter = false) {
    RUN_TOKEN += 1;
    if (VFX) { VFX.destroy(); VFX = null; }
    if (ACTIVE_SESSION && ACTIVE_SESSION._cleanup) ACTIVE_SESSION._cleanup();
    const onDone = ACTIVE_SESSION && ACTIVE_SESSION.onClose;
    ACTIVE_SESSION = null;
    if (OVERLAY_EL) { OVERLAY_EL.remove(); OVERLAY_EL = null; }
    if (refreshAfter && typeof onDone === 'function') onDone();
  }

  function getCardEl(side, idx) {
    if (!OVERLAY_EL) return null;
    return OVERLAY_EL.querySelector(`.tcg-card[data-side="${side}"][data-idx="${idx}"]`);
  }

  function spawnFloatPop(cardEl, text, variant = '') {
    if (!cardEl) return;
    const pop = document.createElement('div');
    pop.className = `tcg-float-pop ${variant}`;
    pop.textContent = text;
    cardEl.appendChild(pop);
    setTimeout(() => pop.remove(), 960);
  }

  function shakeShell(heavy = false) {
    const shell = OVERLAY_EL && OVERLAY_EL.querySelector('.tcg-shell');
    if (!shell) return;
    shell.classList.remove('shake-light', 'shake-heavy');
    void shell.offsetWidth;
    shell.classList.add(heavy ? 'shake-heavy' : 'shake-light');
    if (heavy) {
      shell.classList.remove('tcg-vignette-pulse');
      void shell.offsetWidth;
      shell.classList.add('tcg-vignette-pulse');
    }
    setTimeout(() => shell.classList.remove('shake-light', 'shake-heavy'), 400);
  }

  function showSkillCutIn(actorName, skillName, emoji, color, speedMult = 1) {
    const board = OVERLAY_EL && OVERLAY_EL.querySelector('.tcg-board');
    if (!board) return;
    const old = board.querySelector('.tcg-skill-cutin');
    if (old) old.remove();
    const el = document.createElement('div');
    el.className = 'tcg-skill-cutin';
    el.style.setProperty('--cut-col', color || '#f59e0b');
    el.innerHTML = `
      <div class="tcg-cutin-gem">${esc(emoji || '⚔️')}</div>
      <div>
        <div class="tcg-cutin-actor">${esc(actorName)}</div>
        <div class="tcg-cutin-skill">${esc(skillName)}</div>
      </div>`;
    board.appendChild(el);
    setTimeout(() => el.remove(), Math.round(740 / speedMult));
  }

  function showRoundBanner(title, subtitle, durationMs = 1150) {
    const shell = OVERLAY_EL && OVERLAY_EL.querySelector('.tcg-shell');
    if (!shell) return;
    const old = shell.querySelector('.tcg-round-banner');
    if (old) old.remove();
    const el = document.createElement('div');
    el.className = 'tcg-round-banner';
    el.innerHTML = `<h3>${esc(title)}</h3><p>${esc(subtitle)}</p>`;
    shell.appendChild(el);
    setTimeout(() => el.remove(), durationMs);
  }

  function setTicker(text) {
    const el = OVERLAY_EL && OVERLAY_EL.querySelector('#tcg-ticker-text');
    if (el && text) el.textContent = text;
  }

  function appendLogs(lines) {
    const list = OVERLAY_EL && OVERLAY_EL.querySelector('#tcg-log-list');
    if (!list || !Array.isArray(lines)) return;
    lines.forEach((ln) => {
      const div = document.createElement('div');
      div.textContent = ln;
      list.appendChild(div);
    });
    list.scrollTop = list.scrollHeight;
  }

  function updateCardHpDom(side, idx, hp, maxHp, shield = 0, titan = null) {
    const card = getCardEl(side, idx);
    if (!card) return;
    const safeMax = Math.max(1, Number(maxHp || 1));
    const safeHp = Math.max(0, Number(hp || 0));
    const pct = Math.min(100, Math.round((safeHp / safeMax) * 100));
    const fill = card.querySelector('.tcg-hp-fill');
    const trail = card.querySelector('.tcg-hp-trail');
    const txt = card.querySelector('.tcg-hp-num');
    const pctEl = card.querySelector('.tcg-hp-pct');
    const shBar = card.querySelector('.tcg-shield-overlay');
    if (fill) {
      fill.style.width = `${pct}%`;
      fill.classList.toggle('low', pct <= 25);
      fill.classList.toggle('mid', pct > 25 && pct <= 55);
    }
    if (trail) {
      setTimeout(() => { trail.style.width = `${pct}%`; }, 180);
    }
    if (txt) {
      txt.textContent = `${fmtNum(safeHp)}/${fmtNum(safeMax)}${shield > 0 ? ` (+${fmtNum(shield)}🛡️)` : ''}`;
    }
    if (pctEl) {
      pctEl.textContent = `${pct}%`;
    }
    if (shBar) {
      const shPct = Math.min(100, Math.round((Math.max(0, shield) / safeMax) * 100));
      shBar.style.width = `${shPct}%`;
    }
    if (titan !== null) {
      card.classList.toggle('has-titan', Boolean(titan));
    }
    if (safeHp <= 0) {
      card.classList.add('is-ko');
    } else {
      card.classList.remove('is-ko');
    }
  }

  function renderDragonCardHtml(u, side, idx, isActive, canSwap = false, dealAnim = false) {
    const hp = Math.max(0, Number(u.hp || 0));
    const maxHp = Math.max(1, Number(u.max_hp || 1));
    const pct = Math.min(100, Math.round((hp / maxHp) * 100));
    const sh = Math.max(0, Number(u.shield || 0));
    const shPct = Math.min(100, Math.round((sh / maxHp) * 100));
    const barCls = pct <= 25 ? 'low' : (pct <= 55 ? 'mid' : '');
    const rar = u.rarity || 'C';
    const hasFoil = rar === 'H' || rar === 'M' || u.is_shiny;
    const isKo = hp <= 0;

    const statusPills = [];
    if (u.titan_shield) statusPills.push('<span class="tcg-st-pill special">🛡️ Titan</span>');
    if (u.karma_charged) statusPills.push('<span class="tcg-st-pill special">☯️ Nghiệp x2</span>');
    (u.statuses || []).slice(0, 3).forEach((s) => {
      const short = (s.label || s.key).split(' ')[0];
      statusPills.push(`<span class="tcg-st-pill ${s.is_buff ? 'buff' : ''}" title="${esc(s.label)} (${s.turns} lượt)">${esc(short)} ${s.turns}</span>`);
    });

    const elHtml = (u.elements || []).slice(0, 4).map((e) =>
      `<span class="tcg-el-gem" style="background:${esc(e.color || '#475569')};" title="${esc(e.name_vi || '')}">${esc(e.emoji || '✨')}</span>`
    ).join('');

    const starsTxt = u.stars ? ` ${u.stars}★` : '';
    const classes = [
      'tcg-card',
      `rar-${rar}`,
      isActive ? 'is-active' : 'is-bench',
      hasFoil ? 'has-foil' : '',
      u.titan_shield ? 'has-titan' : '',
      u.karma_charged ? 'has-karma' : '',
      isKo ? 'is-ko' : '',
      (!isActive && canSwap && !isKo) ? 'swappable' : '',
      dealAnim ? 'anim-deal' : '',
    ].filter(Boolean).join(' ');

    return `
      <div class="${classes}"
           data-side="${side}" data-idx="${idx}"
           style="--card-col:${esc(u.rarity_color || '#f6d58e')};--card-border:${esc(u.rarity_border || u.rarity_color || '#f6d58e')};${dealAnim ? `animation-delay:${idx * 75}ms;` : ''}">
        <div class="tcg-card-head">
          <div class="tcg-el-gems">${elHtml}</div>
          <span class="tcg-lv-tag">Lv.${u.level || 1}${starsTxt}</span>
        </div>
        <div class="tcg-art-frame">
          <button type="button" class="tcg-inspect-btn" data-inspect-side="${side}" data-inspect-idx="${idx}" title="Soi thẻ bài">🔍</button>
          <img src="${esc(u.sprite)}" alt="${esc(u.name_vi)}" class="${u.is_shiny ? 'shiny-img' : ''}">
          ${isKo ? '<div class="tcg-ko-stamp">K.O</div>' : ''}
        </div>
        <div class="tcg-card-name" title="${esc(u.name_vi)}">${esc(u.name_vi)}</div>
        <div class="tcg-hp-wrap">
          <div class="tcg-hp-bar">
            <div class="tcg-hp-trail" style="width:${pct}%"></div>
            <div class="tcg-hp-fill ${barCls}" style="width:${pct}%"></div>
            <div class="tcg-shield-overlay" style="width:${shPct}%"></div>
          </div>
          <div class="tcg-hp-text">
            <span class="tcg-hp-num">${fmtNum(hp)}/${fmtNum(maxHp)}${sh > 0 ? ` (+${fmtNum(sh)}🛡️)` : ''}</span>
            <span class="tcg-hp-pct">${pct}%</span>
          </div>
        </div>
        ${isActive ? `
          <div class="tcg-stat-orbs">
            <span class="tcg-orb atk" title="Công kích">⚔️ ${fmtNum(u.atk || 0)}</span>
            <span class="tcg-orb rar">${esc(rar)}</span>
            <span class="tcg-orb spd" title="Tốc độ">⚡ ${u.spd || 0}</span>
          </div>
          <div class="tcg-status-row">${statusPills.join('')}</div>
        ` : `
          <div class="tcg-status-row">${(!isKo && canSwap) ? '<span class="tcg-swap-hint">🔄 Bấm để đổi</span>' : statusPills.slice(0, 2).join('')}</div>
        `}
      </div>`;
  }

  function renderLaneHtml(team, activeIdx, side, canSwapBench = false, enemyIntent = null, dealAnim = false) {
    if (!Array.isArray(team) || !team.length) return '<div style="color:#64748b;font-size:12px;">Không có rồng</div>';
    const benchIndices = [];
    for (let i = 0; i < team.length; i++) {
      if (i !== activeIdx) benchIndices.push(i);
    }
    const leftIdx = benchIndices[0];
    const rightIdx = benchIndices[1];

    const intentHtml = (side === 2 && enemyIntent)
      ? `<div class="tcg-intent-badge" style="--intent-col:${esc(enemyIntent.element_color || '#f97316')};">
           <div class="tcg-intent-kicker">⚠️ Ý định đối thủ</div>
           <div class="tcg-intent-name">${esc(enemyIntent.element_emoji || '⚔️')} ${esc(enemyIntent.skill_name)}</div>
           <div class="tcg-intent-meta">${enemyIntent.type === 'cc' ? esc(enemyIntent.label) : `Lực ${enemyIntent.power}${enemyIntent.elem_mult >= 2 ? ' • 🔥 KHẮC x2' : (enemyIntent.elem_mult <= 0.5 ? ' • 🛡️ x0.5' : '')}`}</div>
         </div>`
      : '';

    return `
      <div class="tcg-bench-slot">
        ${leftIdx !== undefined ? renderDragonCardHtml(team[leftIdx], side, leftIdx, false, canSwapBench, dealAnim) : ''}
      </div>
      <div class="tcg-active-slot" data-active-slot="${side}">
        ${renderDragonCardHtml(team[activeIdx] || team[0], side, activeIdx, true, false, dealAnim)}
      </div>
      <div class="tcg-bench-slot">
        ${rightIdx !== undefined ? renderDragonCardHtml(team[rightIdx], side, rightIdx, false, canSwapBench, dealAnim) : ''}
      </div>
      ${intentHtml}`;
  }

  function renderBo3PipsHtml(roundsSummary, currentRoundNo, isBo3) {
    if (!isBo3) return '';
    return [1, 2, 3].map((rno) => {
      const done = (roundsSummary || []).find((r) => r.round_no === rno);
      let cls = '';
      if (done && done.winner_side === 1) cls = 'win-p1';
      else if (done && done.winner_side === 2) cls = 'win-p2';
      else if (rno === currentRoundNo) cls = 'current';
      return `<span class="tcg-pip ${cls}" title="Ván ${rno}"></span>`;
    }).join('');
  }

  function openInspectModal(unit) {
    if (!unit || !OVERLAY_EL) return;
    const shell = OVERLAY_EL.querySelector('.tcg-shell');
    if (!shell) return;
    const old = shell.querySelector('.tcg-inspect-backdrop');
    if (old) old.remove();

    const backdrop = document.createElement('div');
    backdrop.className = 'tcg-inspect-backdrop';
    const elsHtml = (unit.elements || []).map((e) =>
      `<span class="el-mini" style="background:${esc(e.color || '#475569')};">${esc(e.emoji)} ${esc(e.name_vi)}</span>`
    ).join(' ');
    const skHtml = (unit.skills || []).map((sk) => `
      <div class="tcg-inspect-sk" style="--sk-col:${esc(sk.element_color || '#fde047')};${sk.unlocked ? '' : 'opacity:0.48;'}">
        <div style="display:flex;justify-content:space-between;font-weight:900;color:#fff;">
          <span>${esc(sk.element_emoji)} ${esc(sk.name_vi)}</span>
          <span style="color:#fde047;">${sk.power}</span>
        </div>
        <div style="color:#94a3b8;font-size:10.5px;margin-top:2px;">${sk.unlocked ? (sk.cooldown ? `Hồi chiêu: ${sk.cooldown} lượt` : 'Không hồi chiêu') : `Mở ở Lv.${sk.unlock_lv}`}</div>
        <div style="color:#cbd5e1;font-size:11px;margin-top:3px;">${esc(sk.description_vi || '')}</div>
      </div>`).join('');

    backdrop.innerHTML = `
      <div class="tcg-inspect-panel" style="--card-border:${esc(unit.rarity_border || unit.rarity_color || '#fde047')};">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <div style="font-family:var(--font-display,serif);font-size:20px;font-weight:900;color:#fef0c7;">
            ${esc(unit.name_vi)} <span style="font-size:12px;color:${esc(unit.rarity_color)};">(${esc(unit.rarity_name || unit.rarity)})</span>
          </div>
          <button type="button" class="tcg-ctrl-btn" data-close-inspect>✕ Đóng</button>
        </div>
        <div class="tcg-inspect-grid">
          <div style="text-align:center;background:rgba(8,10,22,0.72);border-radius:14px;padding:10px;">
            <img src="${esc(unit.sprite)}" alt="${esc(unit.name_vi)}" style="width:128px;height:128px;object-fit:contain;">
            <div style="margin-top:6px;display:flex;justify-content:center;gap:4px;flex-wrap:wrap;">${elsHtml}</div>
          </div>
          <div style="font-size:12.5px;display:flex;flex-direction:column;gap:6px;">
            <div><b>Cấp độ:</b> Lv.${unit.level || 1}${unit.stars ? ` • ${unit.stars}★` : ''}${unit.rank_label ? ` • ${esc(unit.rank_label)}` : ''}</div>
            <div><b>❤️ HP:</b> ${fmtNum(unit.hp)} / ${fmtNum(unit.max_hp)}${unit.shield ? ` (+${fmtNum(unit.shield)} Khiên)` : ''}</div>
            <div><b>⚔️ Công (ATK):</b> ${fmtNum(unit.atk)} &nbsp;|&nbsp; <b>⚡ Tốc độ (SPD):</b> ${unit.spd}</div>
            ${unit.crit_chance ? `<div><b>⚡ Tỉ lệ Chí Mạng:</b> ${unit.crit_chance}%</div>` : ''}
            ${unit.passive_name ? `
              <div style="padding:7px 9px;border-radius:10px;background:rgba(168,85,247,0.14);border:1px solid rgba(192,132,252,0.4);">
                <div style="font-weight:900;color:#e9d5ff;font-size:11.5px;">✨ Nội tại: ${esc(unit.passive_name)}</div>
                <div style="color:#cbd5e1;font-size:11px;margin-top:2px;">${esc(unit.passive_desc || '')}</div>
              </div>` : ''}
          </div>
        </div>
        ${skHtml ? `<div class="tcg-inspect-skills">${skHtml}</div>` : ''}
      </div>`;

    backdrop.addEventListener('click', (e) => {
      if (e.target === backdrop || e.target.closest('[data-close-inspect]')) backdrop.remove();
    });
    shell.appendChild(backdrop);
    sfx('click');
  }

  // ==================== CHAIN-OF-EVENTS CHOREOGRAPHY QUEUE ====================
  async function playEventSequence(events, speedMult, token) {
    if (!Array.isArray(events) || !events.length) return;
    const ms = (v) => Math.round(v / (speedMult || 1));

    for (const ev of events) {
      if (token !== RUN_TOKEN) return;

      if (ev.kind === 'attack') {
        const atkEl = getCardEl(ev.atk_side, ev.atk_idx);
        const defEl = getCardEl(ev.def_side, ev.def_idx);
        const isSuper = (ev.elem_mult || 1) >= 2.0;
        const isResist = (ev.elem_mult || 1) <= 0.5;
        const isCrit = Boolean(ev.bloodline_crit || ev.karma_fired || isSuper || ev.executed);

        setTicker(`${ev.element_emoji || '⚔️'} ${ev.attacker_name} tung [${ev.skill_name}] vào ${ev.defender_name}!`);
        showSkillCutIn(ev.attacker_name, ev.skill_name, ev.element_emoji, ev.element_color, speedMult);
        sfx('card_play');

        // 1. Anticipation Wind-up
        if (atkEl) {
          atkEl.classList.add(ev.atk_side === 1 ? 'anim-windup-up' : 'anim-windup-down');
        }
        await sleep(ms(210));
        if (token !== RUN_TOKEN) return;

        // 2. Physical Card Lunge + Canvas Elemental Projectile Strike
        if (atkEl) {
          atkEl.classList.remove('anim-windup-up', 'anim-windup-down');
          atkEl.classList.add(ev.atk_side === 1 ? 'anim-lunge-up' : 'anim-lunge-down');
        }
        if (VFX && atkEl && defEl) {
          VFX.playElementalStrike(atkEl, defEl, ev.element || 'FL', isCrit);
        }
        await sleep(ms(140));
        if (token !== RUN_TOKEN) return;

        // 3. Impact Resolution (Hitstop + Screen Shake + Damage Pop + HP Bar update)
        if (ev.blocked_by_titan) {
          sfx('shield_break');
          if (VFX && defEl) VFX.playShieldShatter(defEl);
          shakeShell(false);
          spawnFloatPop(defEl, '🛡️ CHẶN TITAN!', 'shield');
          updateCardHpDom(ev.def_side, ev.def_idx, ev.def_hp_after, ev.def_max_hp, ev.def_shield_after, false);
          if (ev.reflect_dmg > 0) {
            spawnFloatPop(atkEl, `💥 PHẢN -${fmtNum(ev.reflect_dmg)}`, 'crit');
            updateCardHpDom(ev.atk_side, ev.atk_idx, ev.atk_hp_after, ev.atk_max_hp, ev.atk_shield_after, null);
          }
        } else {
          sfx(isCrit ? 'crit' : 'hit');
          shakeShell(isCrit);
          if (defEl) {
            defEl.classList.remove('anim-hit');
            void defEl.offsetWidth;
            defEl.classList.add('anim-hit');
          }
          let prefix = '';
          let popCls = '';
          if (ev.executed) { prefix = '💀 HÀNH QUYẾT! '; popCls = 'crit'; }
          else if (ev.karma_fired) { prefix = '☯️ NGHIỆP x2! '; popCls = 'crit'; }
          else if (ev.bloodline_crit && isSuper) { prefix = '🔥⚡ SIÊU CRIT! '; popCls = 'crit'; }
          else if (isSuper) { prefix = '🔥 KHẮC x2! '; popCls = 'crit'; }
          else if (ev.bloodline_crit) { prefix = '⚡ CHÍ MẠNG! '; popCls = 'crit'; }
          else if (isResist) { prefix = '🛡️ KHÁNG '; popCls = 'resist'; }
          spawnFloatPop(defEl, `${prefix}-${fmtNum(ev.damage)}`, popCls);
          updateCardHpDom(ev.def_side, ev.def_idx, ev.def_hp_after, ev.def_max_hp, ev.def_shield_after, ev.def_titan_after);
        }

        if (ev.healed > 0) {
          sfx('heal');
          if (VFX && atkEl) VFX.playHealAura(atkEl);
          spawnFloatPop(atkEl, `💚 +${fmtNum(ev.healed)}`, 'heal');
          updateCardHpDom(ev.atk_side, ev.atk_idx, ev.atk_hp_after, ev.atk_max_hp, ev.atk_shield_after, null);
        }
        if (ev.shield_gained > 0) {
          spawnFloatPop(atkEl, `🛡️ +${fmtNum(ev.shield_gained)}`, 'shield');
          updateCardHpDom(ev.atk_side, ev.atk_idx, ev.atk_hp_after, ev.atk_max_hp, ev.atk_shield_after, null);
        }

        await sleep(ms(260));
        if (atkEl) atkEl.classList.remove('anim-lunge-up', 'anim-lunge-down');
        if (defEl) defEl.classList.remove('anim-hit');

        if (ev.def_ko) {
          sfx('ko_shatter');
          if (VFX && defEl) VFX.playKoShatter(defEl, ev.element_color || '#f87171');
          if (defEl) defEl.classList.add('anim-ko-shatter');
          setTicker(`💀 ${ev.defender_name} đã bị hạ gục!`);
          await sleep(ms(340));
        }
      } else if (ev.kind === 'dodge') {
        const defEl = getCardEl(ev.def_side, ev.def_idx);
        sfx('dodge');
        if (defEl) {
          defEl.classList.add('anim-dodge');
          spawnFloatPop(defEl, ev.karma_charged ? '☯️ NÉ + NGHIỆP x2!' : '💨 NÉ ĐÒN!', 'dodge');
        }
        setTicker(`☯️ ${ev.defender_name} né hoàn toàn [${ev.skill_name}]!`);
        await sleep(ms(380));
        if (defEl) defEl.classList.remove('anim-dodge');
      } else if (ev.kind === 'miss') {
        const atkEl = getCardEl(ev.atk_side, ev.atk_idx);
        sfx('dodge');
        spawnFloatPop(atkEl, '☀️ CHÓI LÒA — HỤT!', 'resist');
        await sleep(ms(320));
      } else if (ev.kind === 'cc_skip') {
        const uEl = getCardEl(ev.side, ev.unit_idx);
        shakeShell(false);
        spawnFloatPop(uEl, `${ev.label}!`, 'resist');
        setTicker(`${ev.label}: ${ev.unit_name} mất lượt!`);
        await sleep(ms(320));
      } else if (ev.kind === 'passive_trigger') {
        const uEl = getCardEl(ev.side, ev.unit_idx);
        sfx(ev.effect === 'phoenix_revive' || ev.effect === 'redemption_revive' ? 'ascend' : 'heal');
        if (VFX && uEl) VFX.playHealAura(uEl);
        const lbl = ev.effect === 'phoenix_revive'
          ? `🔥 HỒI SINH +${fmtNum(ev.amount)}`
          : (ev.effect === 'rewind' ? `⏳ TUA NGƯỢC +${fmtNum(ev.amount)}` : `✨ ${ev.passive_name}`);
        spawnFloatPop(uEl, lbl, ev.effect === 'ally_shield' ? 'shield' : 'heal');
        if (ev.hp_after !== undefined) updateCardHpDom(ev.side, ev.unit_idx, ev.hp_after, ev.max_hp, 0, null);
        setTicker(`✨ [${ev.passive_name}] kích hoạt cho ${ev.unit_name}!`);
        await sleep(ms(360));
      } else if (ev.kind === 'dot_tick') {
        const uEl = getCardEl(ev.side, ev.unit_idx);
        sfx('hit');
        spawnFloatPop(uEl, `${ev.status === 'burn' ? '🔥' : '☠️'} -${fmtNum(ev.damage)}`, '');
        updateCardHpDom(ev.side, ev.unit_idx, ev.hp_after, ev.max_hp, 0, null);
        await sleep(ms(240));
      } else if (ev.kind === 'regen_tick') {
        const uEl = getCardEl(ev.side, ev.unit_idx);
        sfx('heal');
        if (VFX && uEl) VFX.playHealAura(uEl);
        spawnFloatPop(uEl, `🌿 +${fmtNum(ev.amount)}`, 'heal');
        updateCardHpDom(ev.side, ev.unit_idx, ev.hp_after, ev.max_hp, 0, null);
        await sleep(ms(240));
      } else if (ev.kind === 'swap' || ev.kind === 'ko_swap') {
        sfx('card_deal');
        setTicker(`🔄 ${ev.unit_name} xung trận!`);
        await sleep(ms(240));
      }
    }
  }

  // ==================== SHARED SHELL BUILDER ====================
  function mountShell({ modeLabel, isReplay, headline, p1Name, p2Name, isBo3, showAutoBtn, showSkipBtn }) {
    const ov = ensureOverlay();
    if (VFX) { VFX.destroy(); VFX = null; }
    ov.innerHTML = `
      <div class="tcg-shell">
        <canvas class="tcg-vfx-canvas" id="tcg-vfx-canvas"></canvas>
        <div class="tcg-topbar">
          <div class="tcg-title-group">
            <span class="tcg-mode-pill ${isReplay ? 'replay' : ''}">${esc(modeLabel)}</span>
            <div class="tcg-headline" id="tcg-headline">${esc(headline)}</div>
          </div>
          <div class="tcg-bo3-scoreboard" id="tcg-scoreboard" style="${isBo3 ? '' : 'display:none;'}">
            <span class="tcg-score-side p1">🛡️ ${esc(p1Name)} <span class="tcg-score-num" id="tcg-p1-wins">0</span></span>
            <div class="tcg-pips" id="tcg-bo3-pips"></div>
            <span class="tcg-score-side p2"><span class="tcg-score-num" id="tcg-p2-wins">0</span> ${esc(p2Name)} ⚔️</span>
          </div>
          <div class="tcg-controls">
            <span class="tcg-turn-chip" id="tcg-turn-chip">Hiệp 1</span>
            <button type="button" class="tcg-ctrl-btn" id="tcg-speed-btn" title="Đổi tốc độ hoạt ảnh (Space)">⚡ 1x</button>
            ${showAutoBtn ? '<button type="button" class="tcg-ctrl-btn" id="tcg-auto-btn" title="Tự động ra thẻ từng lượt">🤖 Tự Động</button>' : ''}
            ${showSkipBtn ? '<button type="button" class="tcg-ctrl-btn" id="tcg-skip-btn">⏩ Kết Thúc Nhanh</button>' : ''}
            <button type="button" class="tcg-ctrl-btn" id="tcg-log-btn" title="Xem nhật ký chiến đấu">📜 Nhật Ký</button>
            <button type="button" class="tcg-ctrl-btn danger" id="tcg-close-btn">✕ Đóng</button>
          </div>
        </div>
        <div class="tcg-board" id="tcg-board">
          <div class="tcg-lane enemy-lane" id="tcg-enemy-lane"></div>
          <div class="tcg-center-rift">
            <div class="tcg-clash-ticker" id="tcg-ticker-text">⚔️ Chuẩn bị khai chiến...</div>
          </div>
          <div class="tcg-lane player-lane" id="tcg-player-lane"></div>
        </div>
        <div class="tcg-hand-dock" id="tcg-hand-dock"></div>
        <div class="tcg-log-drawer" id="tcg-log-drawer">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <b style="color:#fde047;font-size:13px;">📜 Nhật Ký Chiến Đấu</b>
            <button type="button" class="tcg-ctrl-btn" id="tcg-log-close">✕</button>
          </div>
          <div class="tcg-log-list" id="tcg-log-list"></div>
        </div>
      </div>`;

    const canvas = ov.querySelector('#tcg-vfx-canvas');
    if (canvas && window.DragonCardVFX) {
      VFX = window.DragonCardVFX.create(canvas);
    }

    const logDrawer = ov.querySelector('#tcg-log-drawer');
    ov.querySelector('#tcg-log-btn').onclick = () => { sfx('click'); logDrawer.classList.toggle('open'); };
    ov.querySelector('#tcg-log-close').onclick = () => { sfx('click'); logDrawer.classList.remove('open'); };
    return ov;
  }

  function showVictoryOverlay({ won, title, subtitle, roundsSummary, extraButtonsHtml, onClose }) {
    const shell = OVERLAY_EL && OVERLAY_EL.querySelector('.tcg-shell');
    if (!shell) return;
    const old = shell.querySelector('.tcg-result-overlay');
    if (old) old.remove();

    sfx(won ? 'victory' : 'defeat');
    if (won && VFX) VFX.playVictoryConfetti();

    const rPills = (roundsSummary || []).map((r) => `
      <span class="bo3-round-pill ${r.winner_side === 1 ? 'won' : (r.winner_side === 2 ? 'lost' : '')}">
        Ván ${r.round_no}: ${esc((r.label || '').replace('Đội ', ''))} (${r.winner_side === 1 ? '✓' : (r.winner_side === 2 ? '✗' : '—')})
      </span>`).join('');

    const box = document.createElement('div');
    box.className = 'tcg-result-overlay';
    box.innerHTML = `
      <div class="tcg-result-card ${won ? 'won' : 'lost'}">
        <div class="tcg-result-crest">${won ? '🏆' : '💀'}</div>
        <div class="tcg-result-title">${esc(title || (won ? 'CHIẾN THẮNG HUY HOÀNG!' : 'THẤT BẠI TRONG DANH DỰ'))}</div>
        <div class="tcg-result-sub">${esc(subtitle || '')}</div>
        ${rPills ? `<div class="tcg-result-rounds">${rPills}</div>` : ''}
        <div class="tcg-result-actions">
          ${extraButtonsHtml || ''}
          <button type="button" class="btn-tcg-duel" id="tcg-result-close">✨ Hoàn Tất &amp; Đóng</button>
        </div>
      </div>`;
    box.querySelector('#tcg-result-close').onclick = () => closeCardBattle(true);
    shell.appendChild(box);
    if (typeof onClose === 'function') {
      // keep onClose hooked on closeCardBattle
    }
  }

  // ==================== 1. INTERACTIVE TACTICAL CARD BATTLE (Bo3 PvP) ====================
  async function openInteractivePvP({ targetUid = null, squadOrder = [1, 2, 3], onClose = null, existingBoard = null, prestartedRes = null } = {}) {
    let startRes = null;
    if (prestartedRes) {
      startRes = prestartedRes;
    } else if (existingBoard) {
      startRes = { ok: true, resumed: true, finished: existingBoard.finished, board: existingBoard, forfeits: [] };
    } else {
      startRes = await apiJson('/api/portal/me/arena/card_battle/start', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          target_user_id: targetUid ? String(targetUid) : null,
          squad_order: squadOrder,
        }),
      });
    }
    if (!startRes || !startRes.ok) {
      toast((startRes && startRes.error) || 'Không thể bắt đầu trận Đấu Thẻ Bài!', false);
      return;
    }

    RUN_TOKEN += 1;
    const myToken = RUN_TOKEN;
    let board = startRes.board;
    let speedMult = 1;
    let autoPlay = false;
    let busy = false;

    const ov = mountShell({
      modeLabel: '🃏 Đấu Thẻ Bài Bo3',
      isReplay: false,
      headline: (startRes && startRes.headline) || `${board.rule_name || 'Đấu Trường'} — ${board.p1_name} vs ${board.p2_name}`,
      p1Name: board.p1_name,
      p2Name: board.p2_name,
      isBo3: true,
      showAutoBtn: true,
      showSkipBtn: true,
    });

    const onKeyDown = (e) => {
      if (myToken !== RUN_TOKEN) return;
      if (e.key === 'Escape') {
        const insp = ov.querySelector('.tcg-inspect-backdrop');
        if (insp) insp.remove();
        else closeCardBattle(true);
      } else if (e.code === 'Space') {
        e.preventDefault();
        toggleSpeed();
      } else if (!busy && !board.finished && ['1', '2', '3', '4'].includes(e.key)) {
        const sk = (board.hand_skills || [])[Number(e.key) - 1];
        if (sk && sk.unlocked && sk.available) playAction({ type: 'skill', skill_id: sk.id });
      }
    };
    window.addEventListener('keydown', onKeyDown);

    ACTIVE_SESSION = {
      onClose,
      _cleanup: () => window.removeEventListener('keydown', onKeyDown),
    };

    ov.querySelector('#tcg-close-btn').onclick = () => closeCardBattle(true);

    function toggleSpeed() {
      speedMult = speedMult === 1 ? 2 : 1;
      sfx('click');
      const btn = ov.querySelector('#tcg-speed-btn');
      if (btn) { btn.textContent = `⚡ ${speedMult}x`; btn.classList.toggle('active', speedMult === 2); }
    }
    ov.querySelector('#tcg-speed-btn').onclick = toggleSpeed;

    ov.querySelector('#tcg-auto-btn').onclick = () => {
      autoPlay = !autoPlay;
      sfx('click');
      const btn = ov.querySelector('#tcg-auto-btn');
      if (btn) {
        btn.classList.toggle('active', autoPlay);
        btn.textContent = autoPlay ? '🤖 Đang Tự Động' : '🤖 Tự Động';
      }
      if (autoPlay && !busy && !board.finished) playAction({ type: 'auto_turn' });
    };

    ov.querySelector('#tcg-skip-btn').onclick = () => {
      if (busy || board.finished) return;
      playAction({ type: 'auto_match' });
    };

    function renderBoardState(dealAnim = false) {
      ov.querySelector('#tcg-p1-wins').textContent = String(board.p1_wins || 0);
      ov.querySelector('#tcg-p2-wins').textContent = String(board.p2_wins || 0);
      ov.querySelector('#tcg-bo3-pips').innerHTML = renderBo3PipsHtml(board.rounds_summary, board.round_no, true);
      ov.querySelector('#tcg-turn-chip').textContent = `Ván ${board.round_no} (${(board.round_label || '').replace('Đội ', '')}) • Hiệp ${board.turn || 1}`;

      const enemyLane = ov.querySelector('#tcg-enemy-lane');
      const playerLane = ov.querySelector('#tcg-player-lane');
      enemyLane.innerHTML = renderLaneHtml(board.p2_team, board.p2_active, 2, false, board.enemy_intent, dealAnim);
      playerLane.innerHTML = renderLaneHtml(board.p1_team, board.p1_active, 1, !busy && !board.finished, null, dealAnim);

      // Bind Inspect & Bench Swap clicks
      ov.querySelectorAll('.tcg-inspect-btn').forEach((btn) => {
        btn.onclick = (e) => {
          e.stopPropagation();
          const s = Number(btn.getAttribute('data-inspect-side'));
          const i = Number(btn.getAttribute('data-inspect-idx'));
          const team = s === 1 ? board.p1_team : board.p2_team;
          if (team && team[i]) openInspectModal(team[i]);
        };
      });

      ov.querySelectorAll('.tcg-card.is-bench.swappable').forEach((card) => {
        card.onclick = () => {
          if (busy || board.finished) return;
          const slotIdx = Number(card.getAttribute('data-idx'));
          playAction({ type: 'swap', slot_index: slotIdx });
        };
      });

      renderHandDock();
    }

    function renderHandDock() {
      const dock = ov.querySelector('#tcg-hand-dock');
      if (!dock) return;
      const skills = board.hand_skills || [];
      const activeDragon = (board.p1_team || [])[board.p1_active] || null;
      const rots = [-4.5, -1.5, 1.5, 4.5];
      const ys = [8, 0, 0, 8];

      const synHtml = (window.DragonBigUpdate && Array.isArray(board.p1_synergies) && board.p1_synergies.length)
        ? `<div class="syn-row" style="margin:0 0 6px;">${window.DragonBigUpdate.renderSynergyPillsHtml(board.p1_synergies, true)}</div>`
        : '';

      dock.innerHTML = `
        ${synHtml}
        <div class="tcg-hand-header">
          <span>🃏 <b>Tay Thẻ Kỹ Năng</b>${activeDragon ? ` của <b style="color:#fde047;">${esc(activeDragon.name_vi)}</b>` : ''} — Bấm thẻ hoặc <b>kéo thả lên đối thủ</b> để tung chiêu (phím 1-4)</span>
          <span style="color:#6ee7b7;">${busy ? '⏳ Đang diễn chiêu...' : '✨ Lượt của bạn!'}</span>
        </div>
        <div class="tcg-hand-fan">
          ${skills.map((sk, idx) => {
            const disabled = busy || board.finished || !sk.unlocked || !sk.available;
            const strong = sk.elem_mult >= 2.0;
            const weak = sk.elem_mult <= 0.5;
            const multHtml = strong
              ? '<span class="tcg-mult-badge strong">🔥 KHẮC x2.0</span>'
              : (weak ? '<span class="tcg-mult-badge weak">🛡️ KHÁNG x0.5</span>' : '<span class="tcg-mult-badge neutral">⚔️ x1.0</span>');
            const cdHtml = !sk.unlocked
              ? `<span class="tcg-cd-badge wait">🔒 Lv.${sk.unlock_lv}</span>`
              : (sk.cd_left > 0 ? `<span class="tcg-cd-badge wait">⏳ Hồi ${sk.cd_left} lượt</span>` : '<span class="tcg-cd-badge">✓ Sẵn sàng</span>');
            const tagsHtml = (sk.effect_tags || []).map((t) => `<span class="tcg-sk-tag">${esc(t)}</span>`).join('');
            return `
              <div class="tcg-skill-card ${disabled ? 'is-disabled' : ''} ${strong && !disabled ? 'is-counter-strong' : ''}"
                   data-skill-id="${esc(sk.id)}"
                   data-skill-col="${esc(sk.element_color || '#fde047')}"
                   style="--sk-col:${esc(sk.element_color || '#64748b')};--fan-rot:${rots[idx] || 0}deg;--fan-y:${ys[idx] || 0}px;"
                   title="${esc(sk.description_vi || sk.name_vi)}">
                <div>
                  <div class="tcg-sk-top">
                    <span class="tcg-sk-el">${esc(sk.element_emoji)} ${esc(sk.element_name)}</span>
                    <span class="tcg-sk-pow">⚡${sk.power}${sk.karma_boost ? ' ☯️x2' : ''}</span>
                  </div>
                  <div class="tcg-sk-name">${esc(sk.name_vi)}</div>
                  ${tagsHtml ? `<div class="tcg-sk-tags">${tagsHtml}</div>` : ''}
                </div>
                <div class="tcg-sk-foot">
                  ${multHtml}
                  ${cdHtml}
                </div>
              </div>`;
          }).join('')}
        </div>`;

      // Bind Drag-and-Drop Bézier Targeting Arrow + Click-to-Cast!
      dock.querySelectorAll('.tcg-skill-card:not(.is-disabled)').forEach((cardEl) => {
        cardEl.addEventListener('pointerenter', () => sfx('card_hover'));
        cardEl.addEventListener('pointerdown', (ev) => {
          if (ev.button !== 0 || busy || board.finished) return;
          const skId = cardEl.getAttribute('data-skill-id');
          const skCol = cardEl.getAttribute('data-skill-col') || '#fde047';
          const startX = ev.clientX;
          const startY = ev.clientY;
          let dragged = false;
          const canvasRect = ov.querySelector('#tcg-vfx-canvas').getBoundingClientRect();
          const enemySlot = ov.querySelector('[data-active-slot="2"]');
          const originPt = VFX ? VFX.localPoint(cardEl) : { x: startX - canvasRect.left, y: startY - canvasRect.top };

          const onMove = (mv) => {
            const dist = Math.hypot(mv.clientX - startX, mv.clientY - startY);
            if (!dragged && dist > 14) {
              dragged = true;
              cardEl.classList.add('is-dragging');
              if (enemySlot) enemySlot.classList.add('drop-armed');
            }
            if (!dragged || !VFX) return;
            const cx = mv.clientX - canvasRect.left;
            const cy = mv.clientY - canvasRect.top;
            const inCastZone = cy < canvasRect.height * 0.68;
            if (enemySlot) enemySlot.classList.toggle('drop-locked', inCastZone);
            const snapTarget = inCastZone && enemySlot ? VFX.localPoint(enemySlot) : { x: cx, y: cy };
            VFX.setTargetingArrow(originPt.x, originPt.y, snapTarget.x, snapTarget.y, skCol, inCastZone);
          };

          const onUp = (up) => {
            window.removeEventListener('pointermove', onMove);
            window.removeEventListener('pointerup', onUp);
            cardEl.classList.remove('is-dragging');
            if (enemySlot) enemySlot.classList.remove('drop-armed', 'drop-locked');
            if (VFX) VFX.clearTargetingArrow();

            if (!dragged) {
              // Crisp click-to-cast!
              playAction({ type: 'skill', skill_id: skId });
            } else {
              const cy = up.clientY - canvasRect.top;
              if (cy < canvasRect.height * 0.68) {
                playAction({ type: 'skill', skill_id: skId });
              } else {
                // Fail-safe cancel back to hand!
                sfx('card_deal');
              }
            }
          };

          window.addEventListener('pointermove', onMove);
          window.addEventListener('pointerup', onUp);
        });
      });
    }

    async function playAction(action) {
      if (busy || board.finished || myToken !== RUN_TOKEN) return;
      busy = true;
      renderHandDock();

      const actEndpoint = (startRes && startRes.act_url) || '/api/portal/me/arena/card_battle/act';
      const res = await apiJson(actEndpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: board.session_id, action }),
      });

      if (myToken !== RUN_TOKEN) return;
      if (!res || !res.ok) {
        busy = false;
        autoPlay = false;
        toast((res && res.error) || 'Không thể thực hiện nước đi!', false);
        renderHandDock();
        return;
      }

      if (Array.isArray(res.turn_logs) && res.turn_logs.length) {
        appendLogs(res.turn_logs);
      }

      // Play structured turn choreography!
      if (Array.isArray(res.turn_events) && res.turn_events.length) {
        await playEventSequence(res.turn_events, speedMult, myToken);
        if (myToken !== RUN_TOKEN) return;
      }

      const prevRound = board.round_no;
      board = res.board;

      if (res.round_ended && !res.finished) {
        showRoundBanner(
          `VÁN ${board.round_no} — ${(board.round_label || '').toUpperCase()}`,
          res.round_ended.note || 'Đội tiếp theo xung trận!',
          Math.round(1200 / speedMult)
        );
        sfx('card_deal');
        await sleep(Math.round(700 / speedMult));
        if (myToken !== RUN_TOKEN) return;
      }

      busy = false;
      renderBoardState(board.round_no !== prevRound);

      if (res.finished) {
        toast(res.message || 'Trận đấu đã kết thúc!', Boolean(res.won));
        showVictoryOverlay({
          won: Boolean(res.won),
          subtitle: res.message,
          roundsSummary: board.rounds_summary,
        });
        return;
      }

      if (autoPlay && myToken === RUN_TOKEN) {
        await sleep(Math.round(280 / speedMult));
        if (autoPlay && myToken === RUN_TOKEN && !board.finished) {
          playAction({ type: 'auto_turn' });
        }
      }
    }

    // Initial Card Deal Intro!
    appendLogs(board.logs || []);
    sfx('card_deal');
    renderBoardState(true);
    if (!startRes.resumed) {
      showRoundBanner(
        `VÁN ${board.round_no} — ${(board.round_label || 'KHAI CHIẾN').toUpperCase()}`,
        `${board.p1_name} vs ${board.p2_name}`,
        1050
      );
    } else {
      setTicker('🃏 Đã khôi phục ván Đấu Thẻ Bài đang dở — Lượt của bạn!');
    }

    if (startRes.finished) {
      showVictoryOverlay({
        won: Boolean(startRes.won),
        subtitle: startRes.message,
        roundsSummary: board.rounds_summary,
      });
    }
  }

  // ==================== 2. CINEMATIC TCG REPLAY MODE (Bo3 Auto, Campaign, Dungeon, Boss) ====================
  function openReplay(replay, headline, summaryMsg, onClose = null) {
    RUN_TOKEN += 1;
    const myToken = RUN_TOKEN;
    const isBo3 = Boolean(replay && replay.bo3 && Array.isArray(replay.rounds) && replay.rounds.length > 0);
    const rounds = isBo3
      ? replay.rounds
      : [{ round_no: 1, label: headline, winner_side: replay.winner_side, forfeit: false, turns: replay.turns, note: summaryMsg, replay }];

    let activeRoundIdx = 0;
    let speedMult = 1;
    let currentP1 = [];
    let currentP2 = [];
    let p1Active = 0;
    let p2Active = 0;

    const ov = mountShell({
      modeLabel: isBo3 ? '⚔️ Sân Đấu Thẻ Bài Bo3' : '⚔️ Sân Đấu Thẻ Bài',
      isReplay: true,
      headline: headline || 'Chiến Đấu Thẻ Bài',
      p1Name: replay.p1_name || 'Bạn',
      p2Name: replay.p2_name || 'Đối Thủ',
      isBo3,
      showAutoBtn: false,
      showSkipBtn: !(replay && replay.lock_skip),
    });

    const onKeyDown = (e) => {
      if (myToken !== RUN_TOKEN) return;
      if (e.key === 'Escape') {
        const insp = ov.querySelector('.tcg-inspect-backdrop');
        if (insp) insp.remove();
        else closeCardBattle(false);
      } else if (e.code === 'Space') {
        e.preventDefault();
        toggleSpeed();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    ACTIVE_SESSION = {
      onClose,
      _cleanup: () => window.removeEventListener('keydown', onKeyDown),
    };

    ov.querySelector('#tcg-close-btn').onclick = () => closeCardBattle(false);

    function toggleSpeed() {
      speedMult = speedMult === 1 ? 2 : 1;
      sfx('click');
      const btn = ov.querySelector('#tcg-speed-btn');
      if (btn) { btn.textContent = `⚡ ${speedMult}x`; btn.classList.toggle('active', speedMult === 2); }
    }
    ov.querySelector('#tcg-speed-btn').onclick = toggleSpeed;

    const skipBtn = ov.querySelector('#tcg-skip-btn');
    if (skipBtn) {
      skipBtn.onclick = () => jumpToFinal();
    }

    function applySnapshotToTeams(units, snapArr) {
      return units.map((u, i) => {
        const s = snapArr && snapArr[i];
        if (!s) return Object.assign({}, u);
        return Object.assign({}, u, {
          hp: s.hp,
          max_hp: s.max_hp || u.max_hp,
          alive: s.alive,
          shield: s.shield || 0,
          titan_shield: Boolean(s.titan_shield),
          karma_charged: Boolean(s.karma_charged),
          statuses: s.statuses || [],
        });
      });
    }

    function renderReplayBoard(dealAnim = false) {
      if (isBo3) {
        ov.querySelector('#tcg-p1-wins').textContent = String(replay.p1_wins || 0);
        ov.querySelector('#tcg-p2-wins').textContent = String(replay.p2_wins || 0);
        ov.querySelector('#tcg-bo3-pips').innerHTML = renderBo3PipsHtml(rounds.slice(0, activeRoundIdx), activeRoundIdx + 1, true);
      }
      ov.querySelector('#tcg-enemy-lane').innerHTML = renderLaneHtml(currentP2, p2Active, 2, false, null, dealAnim);
      ov.querySelector('#tcg-player-lane').innerHTML = renderLaneHtml(currentP1, p1Active, 1, false, null, dealAnim);

      ov.querySelectorAll('.tcg-inspect-btn').forEach((btn) => {
        btn.onclick = (e) => {
          e.stopPropagation();
          const s = Number(btn.getAttribute('data-inspect-side'));
          const i = Number(btn.getAttribute('data-inspect-idx'));
          const team = s === 1 ? currentP1 : currentP2;
          if (team && team[i]) openInspectModal(team[i]);
        };
      });
    }

    function renderReplayFooter() {
      const dock = ov.querySelector('#tcg-hand-dock');
      if (!dock) return;
      const pills = isBo3
        ? rounds.map((r, rIdx) => {
            const resCls = r.winner_side === 1 ? 'won' : (r.winner_side === 2 ? 'lost' : '');
            const actCls = rIdx === activeRoundIdx ? 'active' : '';
            const badge = r.winner_side === 1 ? '✓' : (r.winner_side === 2 ? '✗' : '—');
            return `<button type="button" class="bo3-round-pill ${actCls} ${resCls}" data-switch-round="${rIdx}">Ván ${r.round_no}: ${esc((r.label || '').replace('Đội ', ''))} (${badge})</button>`;
          }).join('')
        : `<span style="font-size:12px;color:#cbd5e1;">🃏 Đang phát trình diễn chiến đấu thẻ bài tự động</span>`;

      dock.innerHTML = `
        <div class="tcg-replay-footer">
          <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">${pills}</div>
          <div style="font-size:11.5px;color:#94a3b8;">Bấm 🔍 trên bất kỳ thẻ bài nào để soi chi tiết kỹ năng &amp; nội tại</div>
        </div>`;

      dock.querySelectorAll('[data-switch-round]').forEach((b) => {
        b.onclick = () => {
          const idx = Number(b.getAttribute('data-switch-round'));
          playFromRound(idx);
        };
      });
    }

    function buildCampaignExtraButtons() {
      if (!(replay && replay.campaign && replay.winner_side === 1 && replay.has_next_node)) return '';
      const quickBtn = replay.quick_clear_unlocked
        ? `<button type="button" class="tcg-ctrl-btn" onclick="DragonCardBattle.close();continueNextCampaign(${replay.next_map_id}, ${replay.next_node_no}, true)">⚡ Nhanh Ải ${replay.next_map_id}-${replay.next_node_no}</button>`
        : '';
      return `
        <button type="button" class="btn-rpg empower" onclick="DragonCardBattle.close();continueNextCampaign(${replay.next_map_id}, ${replay.next_node_no}, false)">➡️ Đánh Tiếp Ải ${replay.next_map_id}-${replay.next_node_no}</button>
        ${quickBtn}`;
    }

    function showReplayEnd() {
      if (isBo3) {
        ov.querySelector('#tcg-bo3-pips').innerHTML = renderBo3PipsHtml(rounds, 4, true);
      }
      showVictoryOverlay({
        won: replay.winner_side === 1,
        subtitle: summaryMsg,
        roundsSummary: isBo3 ? rounds : [],
        extraButtonsHtml: buildCampaignExtraButtons(),
      });
    }

    function jumpToFinal() {
      RUN_TOKEN += 1;
      activeRoundIdx = rounds.length - 1;
      const lastRnd = rounds[activeRoundIdx];
      if (lastRnd && lastRnd.replay) {
        const rp = lastRnd.replay;
        const lastFr = (rp.frames || [])[Math.max(0, (rp.frames || []).length - 1)];
        currentP1 = applySnapshotToTeams(rp.p1_team || [], lastFr ? lastFr.p1 : null);
        currentP2 = applySnapshotToTeams(rp.p2_team || [], lastFr ? lastFr.p2 : null);
        p1Active = lastFr ? lastFr.p1_active : 0;
        p2Active = lastFr ? lastFr.p2_active : 0;
        renderReplayBoard(false);
        renderReplayFooter();
      }
      showReplayEnd();
    }

    async function playFromRound(startIdx) {
      RUN_TOKEN += 1;
      const tok = RUN_TOKEN;
      const existingResult = ov.querySelector('.tcg-result-overlay');
      if (existingResult) existingResult.remove();

      for (let rIdx = startIdx; rIdx < rounds.length; rIdx++) {
        if (tok !== RUN_TOKEN) return;
        activeRoundIdx = rIdx;
        const rnd = rounds[rIdx];
        renderReplayFooter();

        if (rnd.forfeit || !rnd.replay) {
          showRoundBanner(`VÁN ${rnd.round_no}`, rnd.note || 'Thắng tự động', Math.round(950 / speedMult));
          appendLogs([rnd.note || `Ván ${rnd.round_no}: kết thúc tự động`]);
          await sleep(Math.round(950 / speedMult));
          continue;
        }

        const rp = rnd.replay;
        currentP1 = (rp.p1_team || []).map((u) => Object.assign({}, u));
        currentP2 = (rp.p2_team || []).map((u) => Object.assign({}, u));
        p1Active = 0;
        p2Active = 0;
        sfx('card_deal');
        renderReplayBoard(true);
        if (isBo3) {
          showRoundBanner(`VÁN ${rnd.round_no} — ${(rnd.label || '').toUpperCase()}`, `${rp.p1_name} vs ${rp.p2_name}`, Math.round(950 / speedMult));
          await sleep(Math.round(700 / speedMult));
          if (tok !== RUN_TOKEN) return;
        }

        const frames = rp.frames || [];
        for (let fIdx = 0; fIdx < frames.length; fIdx++) {
          if (tok !== RUN_TOKEN) return;
          const fr = frames[fIdx];
          ov.querySelector('#tcg-turn-chip').textContent = `${isBo3 ? `Ván ${rnd.round_no} • ` : ''}Hiệp ${fIdx + 1}/${frames.length}`;
          if (Array.isArray(fr.logs) && fr.logs.length) appendLogs(fr.logs);

          if (Array.isArray(fr.events) && fr.events.length) {
            await playEventSequence(fr.events, speedMult, tok);
            if (tok !== RUN_TOKEN) return;
          } else {
            // Fallback for single-frame existing replays (e.g. World Boss)
            setTicker((fr.logs && fr.logs[fr.logs.length - 1]) || '⚔️ Giao tranh dữ dội!');
            const atkEl = getCardEl(1, p1Active);
            const defEl = getCardEl(2, p2Active);
            if (VFX && atkEl && defEl) VFX.playElementalStrike(atkEl, defEl, 'FL', true);
            sfx('crit');
            shakeShell(true);
            await sleep(Math.round(520 / speedMult));
          }

          currentP1 = applySnapshotToTeams(rp.p1_team || [], fr.p1);
          currentP2 = applySnapshotToTeams(rp.p2_team || [], fr.p2);
          p1Active = fr.p1_active;
          p2Active = fr.p2_active;
          renderReplayBoard(false);
          await sleep(Math.round(180 / speedMult));
        }
      }

      if (tok === RUN_TOKEN) showReplayEnd();
    }

    playFromRound(0);
  }

  window.DragonCardBattle = {
    openInteractivePvP,
    openReplay,
    close: closeCardBattle,
  };
})();
