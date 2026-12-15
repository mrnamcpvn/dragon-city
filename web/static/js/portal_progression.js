/* Chặng 2: Dragon Armory (Perks & Skills), Collections, Bag, Gem Shop, VIP & Dragon Lookup */
(function () {
  const { esc, fmtNum, fmtCompact, fmtCountdown, toast, burst, apiJson, showCelebModal } = window.DRFX;

  let PROG_DATA = null;
  let PROG_SUBTAB = 'collections';
  let INSPECT_CACHE = null;
  let ARMORY_TAB = 'overview';

  // ==================== 1. 3-TAB DRAGON POWER STUDIO (RANK 55, TEMPERING, LIMIT BREAK, PERKS & SKILLS) ====================

  window.setArmoryModalTab = function setArmoryModalTab(tab) {
    ARMORY_TAB = tab;
    renderDragonArmoryModal();
  };

  window.openDragonArmoryModal = async function openDragonArmoryModal(dragonUid, initialTab, prevCp = 0) {
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    if (initialTab) ARMORY_TAB = initialTab;
    body.classList.add('power-studio-modal');
    body.style.gridTemplateColumns = '1fr';
    if (!INSPECT_CACHE || INSPECT_CACHE.dragon?.dragon_uid !== dragonUid) {
      body.innerHTML = `<button class="close-btn" onclick="closeModal()">✕</button><div class="dr-skeleton-grid" style="margin-top:24px;"><div class="dr-skeleton-card"></div><div class="dr-skeleton-card"></div></div>`;
    }
    bg.classList.add('open');

    const data = await apiJson(`/api/portal/me/dragons/${dragonUid}/inspect`);
    if (!data.ok) {
      toast(data.error || 'Không thể mở Trung Tâm Sức Mạnh rồng!', false);
      closeModal();
      return;
    }
    INSPECT_CACHE = data;
    renderDragonArmoryModal(prevCp);
  };

  function renderDragonArmoryModal(prevCp = 0) {
    const body = document.getElementById('d-modal-body');
    if (!body || !INSPECT_CACHE) return;
    const d = INSPECT_CACHE.dragon;
    window.__DR_LAST_CP = d.power || 0;
    const pl = INSPECT_CACHE.player || { gold: 0, food: 0, gems: 0 };
    const tr = INSPECT_CACHE.active_training;
    const rp = d.rank_progress || {};
    const lb = INSPECT_CACHE.level_break || {};
    const rankBadgeHtml = window.DRCrest
      ? window.DRCrest.renderBadge(d.rank, { showBonus: true, size: 19 })
      : `<span class="hub-chip">${esc(d.rank?.name_vi || 'Tân Binh')}</span>`;

    const elsHtml = (d.elements || []).map(e =>
      `<span class="el-mini" style="background:${esc(e.color)}cc;">${esc(e.emoji)} ${esc(e.name_vi)}</span>`
    ).join('');

    const heroHtml = `
      <div class="armory-hero-banner" style="--rar-col:${esc(d.rarity_color)};">
        <div class="armory-sprite-pedestal">
          <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}" class="${d.is_shiny ? 'shiny-img' : ''}">
        </div>
        <div style="flex:1;min-width:220px;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span style="font-family:var(--font-display);font-size:21px;font-weight:700;color:#fef0c7;">#${esc(d.species_id)} ${esc(d.name_vi)}</span>
            <span class="rar-pill" style="background:${esc(d.rarity_color)};font-size:11px;">${esc(d.rarity)} • Lv.${d.level}/${d.level_cap || 40} • ${d.stars}★</span>
            ${d.is_resonant ? `<span class="hub-chip" style="padding:2px 8px;font-size:11px;border-color:rgba(56,189,248,0.6);color:#38bdf8;font-weight:800;">✨ Cộng Hưởng (gốc Lv.${d.own_level})</span>` : ''}
            ${d.shiny_awakened
              ? `<span class="hub-chip" style="padding:2px 8px;font-size:11px;border-color:rgba(250,204,21,0.7);color:#fde047;font-weight:900;">✨ SHINY THỨC TỈNH (+${d.shiny_awaken_bonus_pct || 5}% HP/ATK)</span>`
              : `<button type="button" class="btn-sm" style="padding:3px 10px;font-size:11px;" onclick="awakenPortalDragonShiny('${esc(d.dragon_uid)}', ${d.shiny_awaken_cost_gems || 150}, this)">✨ Thức Tỉnh Shiny (${d.shiny_awaken_cost_gems || 150} 💎)</button>`}
          </div>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:6px;">
            ${rankBadgeHtml}
            ${elsHtml}
            ${d.shrine_bonus_pct > 0 ? `<span class="hub-chip" style="padding:2px 8px;font-size:11px;border-color:rgba(56,189,248,0.45);color:#7dd3fc;">🏛️ Điện Thờ +${d.shrine_bonus_pct}%</span>` : ''}
          </div>
          <div class="armory-stat-chips">
            <span class="armory-stat-chip">❤️ HP <b>${fmtNum(d.effective_stats.hp)}</b></span>
            <span class="armory-stat-chip">⚔️ ATK <b>${fmtNum(d.effective_stats.atk)}</b></span>
            <span class="armory-stat-chip">⚡ SPD <b>${fmtNum(d.effective_stats.spd)}</b></span>
            <span class="armory-stat-chip" style="color:#fde047;">🎯 CRIT <b>${d.crit_pct || 0}%</b></span>
          </div>
          ${d.passive ? `<div style="font-size:11.5px;color:#7dd3fc;margin-top:6px;">✨ Nội tại <b>${esc(d.passive.name_vi)}</b>: ${esc(d.passive.description_vi)}</div>` : ''}
        </div>
        <div class="armory-cp-box">
          <div class="armory-cp-lbl">Tổng Lực Chiến</div>
          <div id="armory-cp-num" class="armory-cp-val" data-cp="${d.power || 0}">${fmtNum(d.power || 0)}</div>
          <div style="font-size:11px;color:#b6aec4;margin-top:2px;">🪙 Vàng: <b style="color:#fde047;">${fmtNum(pl.gold)}</b></div>
        </div>
      </div>`;

    const tabsHtml = `
      <div class="armory-tabs" role="tablist">
        <button class="armory-tab-btn ${ARMORY_TAB === 'overview' ? 'active' : ''}" onclick="setArmoryModalTab('overview')">
          👑 Bậc Chiến Đấu &amp; Đột Phá ${rp.ascension_ready ? '<span class="rank-ascend-ping" style="padding:1px 6px;font-size:9.5px;">ĐỘT PHÁ!</span>' : ''}
        </button>
        <button class="armory-tab-btn ${ARMORY_TAB === 'tempering' ? 'active' : ''}" onclick="setArmoryModalTab('tempering')">
          🔥 Lò Rèn Huyết Mạch (Vàng)
        </button>
        <button class="armory-tab-btn ${ARMORY_TAB === 'armory' ? 'active' : ''}" onclick="setArmoryModalTab('armory')">
          💎 Ngọc Rồng &amp; Kỹ Năng
        </button>
        <button class="armory-tab-btn ${ARMORY_TAB === 'equipment' ? 'active' : ''}" onclick="setArmoryModalTab('equipment')">
          ⚔️ Trang Bị (${(d.equipment || []).length}/4)
        </button>
      </div>`;

    let tabBodyHtml = '';

    if (ARMORY_TAB === 'overview') {
      const c1 = d.rank?.color_primary || '#fbbf24';
      const c2 = d.rank?.color_secondary || '#b45309';
      let rankActionHtml = '';
      if (rp.is_max_rank) {
        rankActionHtml = `<span class="hub-chip" style="border-color:#22d3ee;color:#67e8f9;font-weight:900;">⚡ ĐỈNH CAO TỐI THƯỢNG — SỬ THI V (+135% HP/ATK)</span>`;
      } else if (rp.ascension_ready && rp.ascension_target) {
        const canAffordAsc = pl.gold >= (rp.ascension_gold_cost || 0);
        rankActionHtml = `
          <button class="btn-forge batch" style="min-width:250px;padding:10px 18px;" ${canAffordAsc ? '' : 'disabled'} onclick="ascendPortalDragonRank('${esc(d.dragon_uid)}', this)">
            <span>⚡ ĐỘT PHÁ LÊN ${esc(rp.ascension_target.name_vi.toUpperCase())} (+${Math.round(rp.ascension_target.stat_bonus_pct * 100)}%)</span>
            <small>Tốn ${fmtNum(rp.ascension_gold_cost)} Vàng${canAffordAsc ? ' • Bấm để thăng bậc ngay!' : ' (Chưa đủ Vàng)'}</small>
          </button>`;
      } else if (rp.next_rank) {
        rankActionHtml = `<div style="font-size:12px;color:#cbd5e1;">Hạ gục thêm <b style="color:#fde047;">${fmtNum(rp.kills_to_next)}</b> địch để đạt <b>${esc(rp.next_rank.name_vi)}</b> (+${Math.round(rp.next_rank.stat_bonus_pct * 100)}% HP/ATK)</div>`;
      }

      const roadmapHtml = (INSPECT_CACHE.rank_roadmap || []).map(m => {
        const cls = m.is_current ? 'current' : (m.unlocked ? 'unlocked' : 'locked');
        const svg = window.DRCrest ? window.DRCrest.renderSvg(m.major_key, 'V', 26) : m.emoji;
        return `
          <div class="rank-node ${cls}" style="--rk-c1:${esc(m.color_primary)};">
            <div>${svg}</div>
            <div class="rank-node-name">${esc(m.name_vi)}</div>
            <div class="rank-node-meta">+${m.min_bonus_pct}% → +${m.max_bonus_pct}%</div>
            <div class="rank-node-meta">${fmtNum(m.min_kills)} hạ gục</div>
            ${m.ascension_gold_cost > 0 ? `<div class="rank-node-meta" style="color:${m.unlocked ? '#34d399' : '#f6d58e'};">${m.unlocked ? '✓ Đã mở' : fmtNum(m.ascension_gold_cost) + ' 🪙'}</div>` : `<div class="rank-node-meta" style="color:#34d399;">Mặc định</div>`}
          </div>`;
      }).join('');

      let lbCardHtml = '';
      if (lb.eligible_rarity === false) {
        lbCardHtml = `
          <div class="limit-break-card" style="opacity:0.86;">
            <div>
              <div style="font-weight:900;font-size:15px;color:#cbd5e1;">🔒 Trần Cấp Theo Độ Hiếm — Tối Đa Lv.${lb.level_cap || 20}</div>
              <div style="font-size:12px;color:#94a3b8;margin-top:3px;">${esc(lb.block_reason || 'Đột Phá Cực Hạn chỉ áp dụng cho rồng bậc L trở lên.')}</div>
            </div>
            <span class="hub-chip" style="border-color:#64748b;color:#cbd5e1;">MAX LV.${lb.level_cap || 20}</span>
          </div>`;
      } else if (lb.is_max_cap) {
        const maxLv = lb.max_possible_level || 50;
        lbCardHtml = `
          <div class="limit-break-card">
            <div>
              <div style="font-weight:900;font-size:15px;color:#e9d5ff;">⚡ Đột Phá Cực Hạn Cấp Độ — ĐÃ ĐẠT TỐI ĐA LV.${maxLv}</div>
              <div style="font-size:12px;color:#cbd5e1;margin-top:3px;">Rồng đã mở khóa toàn bộ giới hạn cấp tối thượng Lv.${maxLv}!</div>
            </div>
            <span class="hub-chip" style="border-color:#c084fc;color:#e9d5ff;">👑 MAX CAP LV.${maxLv}</span>
          </div>`;
      } else if (lb.next_stage) {
        const stg = lb.next_stage;
        const affordLb = lb.can_break && pl.gold >= stg.cost_gold && (pl.food || 0) >= stg.cost_food;
        lbCardHtml = `
          <div class="limit-break-card">
            <div style="flex:1;min-width:240px;">
              <div style="font-weight:900;font-size:15px;color:#e9d5ff;">⚡ ${esc(stg.title_vi)} (Trần hiện tại: Lv.${lb.level_cap})</div>
              <div style="font-size:12px;color:#cbd5e1;margin-top:3px;">
                Yêu cầu: Rồng đạt <b>Lv.${stg.min_level}</b> &amp; <b>≥ ${stg.min_stars}★</b> • Chi phí: <b style="color:#fde047;">${fmtNum(stg.cost_gold)} Vàng</b> + <b style="color:#34d399;">${fmtNum(stg.cost_food)} Trái Cây</b>
              </div>
              ${!lb.can_break ? `<div style="font-size:11.5px;color:#fbbf24;margin-top:4px;">🔒 ${esc(lb.block_reason)}</div>` : ''}
            </div>
            <button class="btn-forge batch" style="min-width:210px;" ${affordLb ? '' : 'disabled'} onclick="limitBreakPortalDragon('${esc(d.dragon_uid)}', this)">
              <span>⚡ Mở Trần Lv.${stg.to_cap}</span>
              <small>${fmtNum(stg.cost_gold)} 🪙 + ${fmtNum(stg.cost_food)} 🍖</small>
            </button>
          </div>`;
      }

      tabBodyHtml = `
        <div class="rank-ascend-panel" style="--rk-c1:${esc(c1)};--rk-c2:${esc(c2)};">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
            <div>
              <div style="font-size:15px;font-weight:900;color:#fef0c7;">Bậc Chiến Đấu Hiện Tại (55 Bậc • 11 Đại Cảnh Giới)</div>
              <div style="font-size:12.5px;color:#cbd5e1;margin-top:2px;">Tổng chiến tích: <b style="color:#fde047;">${fmtNum(d.kills)}</b> hạ gục • Điểm dư luôn được giữ nguyên khi chờ Đột Phá!</div>
            </div>
            ${rankActionHtml}
          </div>
          <div class="rank-progress-track"><div class="rank-progress-fill" style="width:${rp.progress_pct || 0}%;"></div></div>
          <div style="display:flex;justify-content:space-between;font-size:11px;color:#94a3b8;">
            <span>${esc(d.rank?.name_vi || 'Tân Binh')} (+${Math.round((d.rank?.stat_bonus_pct || 0) * 100)}%)</span>
            <span>${rp.progress_pct || 0}%</span>
            <span>${rp.next_rank ? esc(rp.next_rank.name_vi) + ' (+' + Math.round(rp.next_rank.stat_bonus_pct * 100) + '%)' : 'MAX SỬ THI V'}</span>
          </div>
          <div class="rank-roadmap-strip">${roadmapHtml}</div>
        </div>
        ${lbCardHtml}`;
    } else if (ARMORY_TAB === 'tempering') {
      const tCards = (INSPECT_CACHE.tempering || []).map(t => {
        const pct = Math.min(100, Math.round((t.level / Math.max(1, t.max_level)) * 100));
        const can1 = !t.is_max && pl.gold >= t.cost_1_gold;
        const can5 = !t.is_max && t.steps_5 > 1 && pl.gold >= t.cost_5_gold;
        let statDeltaTxt = '';
        if (t.delta_hp > 0) statDeltaTxt = `+${fmtNum(t.delta_hp)} HP`;
        else if (t.delta_atk > 0) statDeltaTxt = `+${fmtNum(t.delta_atk)} ATK`;
        else if (t.delta_spd > 0) statDeltaTxt = `+${t.delta_spd} SPD`;
        else if (t.delta_crit_pct > 0) statDeltaTxt = `+${t.delta_crit_pct}% CRIT`;
        return `
          <div class="temper-card" style="--tm-col:${esc(t.color)};">
            <div class="temper-top">
              <div>
                <div class="temper-title">${esc(t.name_vi)}</div>
                <div style="font-size:11.5px;color:#94a3b8;">${esc(t.desc_vi)}</div>
              </div>
              <span class="temper-lv-pill">Lv.${t.level}/${t.max_level}</span>
            </div>
            <div class="temper-meter"><div class="temper-meter-fill" style="width:${pct}%;"></div></div>
            <div class="temper-preview">
              <span>Hiệu ứng: <b style="color:#fff;">+${t.current_bonus}${esc(t.unit)}</b>${t.is_max ? '' : ` → <b style="color:${esc(t.color)};">+${t.next_bonus}${esc(t.unit)}</b>`}</span>
              ${t.is_max ? '<span class="temper-delta-tag">👑 MAX</span>' : `<span class="temper-delta-tag">${statDeltaTxt} • +${fmtNum(t.delta_cp)} LC</span>`}
            </div>
            <div class="temper-actions">
              <button class="btn-forge" ${can1 ? '' : 'disabled'} onclick="temperPortalDragon('${esc(d.dragon_uid)}', '${esc(t.key)}', 1, this)">
                <span>${t.is_max ? 'MAX' : '🔥 Rèn +1 Bậc'}</span>
                <small>${t.is_max ? 'Tối đa' : fmtNum(t.cost_1_gold) + ' Vàng'}</small>
              </button>
              <button class="btn-forge batch" ${can5 ? '' : 'disabled'} onclick="temperPortalDragon('${esc(d.dragon_uid)}', '${esc(t.key)}', ${t.steps_5 || 1}, this)">
                <span>${t.is_max ? 'MAX' : `⚡ Rèn +${t.steps_5} Bậc`}</span>
                <small>${t.is_max ? 'Tối đa' : fmtNum(t.cost_5_gold) + ' Vàng'}</small>
              </button>
            </div>
          </div>`;
      }).join('');
      tabBodyHtml = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px;padding:10px 14px;border-radius:12px;background:rgba(229,184,92,0.08);border:1px solid rgba(229,184,92,0.22);">
          <div style="font-size:12.5px;color:#e2e8f0;">🔥 Rèn Huyết Mạch bằng <b>Vàng</b> để cộng thẳng chỉ số thật (HP, ATK, SPD, Tỉ Lệ Chí Mạng x1.5) vào mọi trận chiến!</div>
          <span class="hub-chip" style="border-color:rgba(246,213,142,0.5);">🪙 Vàng: <b style="color:#fde047;">${fmtNum(pl.gold)}</b></span>
        </div>
        <div class="temper-grid">${tCards}</div>`;
    } else if (ARMORY_TAB === 'armory') {
      const eqSlotsHtml = [1, 2].map(slotIdx => {
        const pk = INSPECT_CACHE.perks_equipped.find(x => x.slot_index === slotIdx);
        if (!pk) {
          return `<div class="perk-socket-row"><span style="color:#64748b;font-size:12.5px;">💎 Ô Ngọc #${slotIdx}: Trống</span><span style="font-size:11px;color:#94a3b8;">Chọn Ngọc bên dưới để khảm</span></div>`;
        }
        return `
          <div class="perk-socket-row">
            <div>
              <div style="font-weight:900;color:#fde047;font-size:13px;">${esc(pk.emoji)} ${esc(pk.name_vi)} • Lv.${pk.perk_level}/3</div>
              <div style="font-size:11.5px;color:#34d399;">${esc(pk.value_label)} ${pk.current_pct}%</div>
            </div>
            <button class="btn-rpg recall" onclick="unequipPortalPerk('${esc(d.dragon_uid)}', ${slotIdx}, this)">Tháo (-${fmtCompact(pk.unequip_gold_cost || 50000)}🪙 • +1 viên)</button>
          </div>`;
      }).join('');

      const perkBagHtml = INSPECT_CACHE.perk_catalog.map(pk => `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:7px 9px;border-radius:10px;background:rgba(15,23,42,0.75);margin-bottom:6px;">
          <div>
            <div style="font-weight:800;font-size:12.5px;color:#f8fafc;">${esc(pk.emoji)} ${esc(pk.name_vi)} <span style="color:#7dd3fc;">(Túi: ${pk.bag_amount})</span></div>
            <div style="font-size:11px;color:#94a3b8;">${pk.equipped_level ? `Đang gắn Lv.${pk.equipped_level}` : 'Chưa khảm'} • Cần ${pk.next_cost || '-'} viên${pk.gold_cost ? ` • ${fmtCompact(pk.gold_cost)}🪙` : ''}</div>
          </div>
          <button class="btn-rpg empower" ${pk.can_act ? '' : 'disabled'} onclick="equipPortalPerk('${esc(d.dragon_uid)}', '${esc(pk.perk_type)}', this)">${esc(pk.action_label)}${pk.gold_cost ? ` (${fmtCompact(pk.gold_cost)}🪙)` : ''}</button>
        </div>`).join('');

      const activeList = Array.isArray(INSPECT_CACHE.active_trainings)
        ? INSPECT_CACHE.active_trainings
        : (tr ? [tr] : []);
      const maxTrainSlots = INSPECT_CACHE.training_slots_max || 1;
      const limitTrainSlots = INSPECT_CACHE.training_slots_limit || 2;
      const secondCostGems = INSPECT_CACHE.training_second_slot_cost_gems || 250;
      const thisDragonBusy = activeList.some(x => x.dragon_uid === d.dragon_uid);
      const slotsFull = activeList.length >= maxTrainSlots;

      const slotHeaderHtml = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;">
          <span class="hub-chip" style="font-size:11.5px;">🏋️ Ô Rèn: <b>${activeList.length}/${maxTrainSlots}</b></span>
          ${maxTrainSlots < limitTrainSlots
            ? `<button type="button" class="btn-sm" style="font-size:11px;padding:4px 10px;" onclick="unlockSecondTrainingSlotPortal(${secondCostGems}, this)">🔓 Mở Ô Rèn #2 (${secondCostGems} 💎)</button>`
            : `<span class="hub-chip" style="font-size:11px;color:#34d399;border-color:rgba(52,211,153,0.45);">✅ Đã mở 2/2 Ô Rèn</span>`}
        </div>`;

      const trainingBanner = activeList.map((item, idx) => `
        <div style="background:rgba(14,116,144,0.28);border:1px solid #38bdf8;border-radius:12px;padding:10px 12px;margin-bottom:8px;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
          <div>
            <div style="font-weight:900;color:#7dd3fc;font-size:12.5px;">🏋️ Ô #${idx + 1}: ${esc(item.dragon_name)} — ${esc(item.skill_name)} (Lv.${item.from_level} → Lv.${item.target_level})</div>
            <div style="font-size:11.5px;color:#fde047;" data-world-cd="${item.remaining_sec}">${item.ready ? '✅ Hoàn tất!' : '⏳ ' + fmtCountdown(item.remaining_sec)}</div>
          </div>
          ${item.ready
            ? `<button class="btn-rpg feed" onclick="claimPortalSkillTraining(${item.training_id}, this)">🎓 Nhận Kết Quả!</button>`
            : `<button class="btn-rpg empower" onclick="speedupPortalSkillTraining(${item.speedup_gems}, ${item.training_id}, this)">⚡ Tăng Tốc (${item.speedup_gems} 💎)</button>`}
        </div>`).join('');

      const skillsHtml = INSPECT_CACHE.skills.map(sk => {
        const pips = Array.from({ length: sk.max_skill_level }, (_, i) => `<span class="sk-pip ${i < sk.skill_level ? 'on' : ''}"></span>`).join('');
        const swapOpts = (sk.swap_options || []).map(o => `<option value="${esc(o.skill_id)}">${esc(o.element_emoji)} ${esc(o.name_vi)} (Uy lực ${o.power} • CD ${o.cooldown})${o.is_default ? ' [Gốc]' : ''}</option>`).join('');
        const trainBtn = !sk.unlocked
          ? `<span style="font-size:11px;color:#fbbf24;">🔒 Mở ở Lv.${sk.unlock_lv}</span>`
          : sk.skill_level >= sk.max_skill_level
            ? `<span style="font-size:11px;color:#34d399;font-weight:800;">👑 MAX Lv.5</span>`
            : `<button class="btn-rpg empower" ${(slotsFull || thisDragonBusy) ? 'disabled' : ''} onclick="trainPortalDragonSkill('${esc(d.dragon_uid)}', ${sk.slot_index}, this)">
                 🏋️ Rèn Lv.${sk.skill_level + 1} (${fmtNum(sk.next_cost_gold)} 🪙)
               </button>`;
        return `
          <div class="skill-armory-card" style="--sk-col:${esc(sk.element_color)};">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
              <div>
                <span style="font-weight:900;color:#fff;font-size:13.5px;">${esc(sk.element_emoji)} ${esc(sk.name_vi)}</span>
                ${sk.is_signature ? '<span class="rar-pill" style="background:#f59e0b;font-size:10px;margin-left:4px;">TRẤN PHÁI</span>' : ''}
              </div>
              <div style="display:flex;align-items:center;gap:8px;">
                <div class="sk-pips">${pips}</div>
                <span style="font-size:11.5px;color:#fde047;font-weight:800;">Lv.${sk.skill_level}/${sk.max_skill_level}</span>
              </div>
            </div>
            <div style="font-size:11.5px;color:#cbd5e1;margin:4px 0;">
              ⚡ Uy lực: <b>${sk.effective_power}</b> (gốc ${sk.base_power}) • ⏱️ Hồi chiêu: <b>${sk.cooldown} lượt</b> — ${esc(sk.description_vi)}
            </div>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px;">
              ${trainBtn}
              ${sk.unlocked && swapOpts ? `
                <select id="sk-swap-${sk.slot_index}" style="flex:1;min-width:160px;padding:6px 8px;border-radius:8px;background:#090d1c;border:1px solid #334155;color:#e2e8f0;font-size:11.5px;">
                  ${swapOpts}
                </select>
                <button class="btn-rpg hab" onclick="swapPortalDragonSkill('${esc(d.dragon_uid)}', ${sk.slot_index}, this)">🔄 Đổi (${fmtNum(INSPECT_CACHE.skill_swap_cost_gold)} 🪙)</button>
              ` : ''}
            </div>
          </div>`;
      }).join('');

      tabBodyHtml = `
        <div class="armory-grid">
          <div class="armory-box">
            <h3 style="color:#fde047;font-size:15px;margin-bottom:8px;">💎 Khảm Ngọc Rồng (${INSPECT_CACHE.perks_equipped.length}/${INSPECT_CACHE.max_perk_slots})</h3>
            ${eqSlotsHtml}
            <h4 style="color:#cbd5e1;font-size:12.5px;margin:10px 0 6px;">Ngọc trong túi của bạn:</h4>
            ${perkBagHtml}
          </div>
          <div class="armory-box">
            <h3 style="color:#38bdf8;font-size:15px;margin-bottom:8px;">⚔️ Bộ Kỹ Năng &amp; Trung Tâm Rèn Luyện</h3>
            ${slotHeaderHtml}
            ${trainingBanner}
            ${skillsHtml}
          </div>
        </div>`;
    } else if (ARMORY_TAB === 'equipment') {
      if (typeof window.renderDragonEquipmentTab === 'function') {
        tabBodyHtml = window.renderDragonEquipmentTab(d, window.__EQUIP_CACHE);
      } else {
        tabBodyHtml = `<div class="armory-box"><div style="color:#94a3b8;">Đang tải mô-đun Trang Bị...</div></div>`;
      }
      if (!window.__EQUIP_CACHE && !window.__EQUIP_FETCH_FAILED && typeof window.loadPortalEquipment === 'function') {
        window.loadPortalEquipment().then((eqData) => {
          if (eqData && ARMORY_TAB === 'equipment') renderDragonArmoryModal();
        });
      }
    }

    body.innerHTML = `<button class="close-btn" onclick="closeModal()">✕</button>${heroHtml}${tabsHtml}${tabBodyHtml}`;

    if (prevCp > 0 && d.power > prevCp && window.DRFX.animateNumber) {
      const cpEl = document.getElementById('armory-cp-num');
      window.DRFX.animateNumber(cpEl, prevCp, d.power, 480);
      if (window.DRFX.floatDelta) {
        window.DRFX.floatDelta(cpEl, `+${fmtNum(d.power - prevCp)} Lực Chiến!`, '#34d399');
      }
    }
  }

  window.equipPortalPerk = async function (duid, perkType, btn) {
    const res = await apiJson(`/api/portal/me/dragons/${duid}/perk/equip`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ perk_type: perkType }),
    });
    if (!res.ok) { toast(res.error || 'Không thể khảm ngọc!', false); return; }
    burst(btn, '💎', 10);
    toast(res.message, true);
    await openDragonArmoryModal(duid);
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
  };

  window.unequipPortalPerk = async function (duid, slotIndex, btn) {
    const res = await apiJson(`/api/portal/me/dragons/${duid}/perk/unequip`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot_index: slotIndex }),
    });
    if (!res.ok) { toast(res.error || 'Không thể tháo ngọc!', false); return; }
    burst(btn, '♻️', 8);
    toast(res.message, true);
    await openDragonArmoryModal(duid);
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
  };

  window.swapPortalDragonSkill = async function (duid, slotIndex, btn) {
    const sel = document.getElementById(`sk-swap-${slotIndex}`);
    const newSkillId = sel ? sel.value : '';
    if (!newSkillId) return;
    const res = await apiJson(`/api/portal/me/dragons/${duid}/skill/swap`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot_index: slotIndex, new_skill_id: newSkillId }),
    });
    if (!res.ok) { toast(res.error || 'Không thể đổi kỹ năng!', false); return; }
    burst(btn, '⚔️', 8);
    toast(res.message, true);
    await openDragonArmoryModal(duid);
  };

  window.trainPortalDragonSkill = async function (duid, slotIndex, btn) {
    const res = await apiJson(`/api/portal/me/dragons/${duid}/skill/train`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot_index: slotIndex }),
    });
    if (!res.ok) { toast(res.error || 'Không thể bắt đầu rèn!', false); return; }
    burst(btn, '🏋️', 10);
    toast(res.message, true);
    await openDragonArmoryModal(duid);
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
  };

  window.awakenPortalDragonShiny = async function (duid, gemCost, btn) {
    if (!confirm(`Dùng ${gemCost} 💎 để Thức Tỉnh Shiny cho con rồng này (+5% HP & ATK vĩnh viễn)?`)) return;
    const prevCp = INSPECT_CACHE?.dragon?.power || 0;
    const res = await apiJson(`/api/portal/me/dragons/${duid}/awaken_shiny`, { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Chưa đủ Gems hoặc không thể Thức Tỉnh!', false); return; }
    burst(btn, '✨', 18);
    toast(res.message, true);
    await openDragonArmoryModal(duid, null, prevCp);
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
    if (typeof loadMe === 'function') loadMe();
  };

  window.unlockSecondTrainingSlotPortal = async function (gemCost, btn) {
    if (!confirm(`Mở khóa vĩnh viễn Ô Rèn Luyện Kỹ Năng thứ 2 với ${gemCost} 💎 Gems?`)) return;
    const res = await apiJson('/api/portal/me/training/unlock_slot', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Chưa đủ Gems!', false); return; }
    burst(btn, '🔓', 16);
    toast(res.message, true);
    if (INSPECT_CACHE?.dragon?.dragon_uid && document.getElementById('d-modal')?.classList.contains('open')) {
      await openDragonArmoryModal(INSPECT_CACHE.dragon.dragon_uid);
    }
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
    if (typeof loadMe === 'function') loadMe();
  };

  window.speedupPortalSkillTraining = async function (gemsCost, trainingId, btn) {
    if (trainingId && typeof trainingId === 'object') { btn = trainingId; trainingId = null; }
    if (!confirm(`Dùng ${gemsCost} 💎 để hoàn tất ngay phiên Rèn Kỹ Năng?`)) return;
    const res = await apiJson('/api/portal/me/training/speedup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(trainingId ? { training_id: trainingId } : {}),
    });
    if (!res.ok) { toast(res.error || 'Tăng tốc thất bại!', false); return; }
    burst(btn, '⚡', 10);
    toast(res.message, true);
    if (INSPECT_CACHE?.dragon?.dragon_uid && document.getElementById('d-modal')?.classList.contains('open')) {
      await openDragonArmoryModal(INSPECT_CACHE.dragon.dragon_uid);
    }
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
  };

  window.claimPortalSkillTraining = async function (trainingId, btn) {
    if (trainingId && typeof trainingId === 'object') { btn = trainingId; trainingId = null; }
    const res = await apiJson('/api/portal/me/training/claim', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(trainingId ? { training_id: trainingId } : {}),
    });
    if (!res.ok) { toast(res.error || 'Chưa thể nhận kết quả!', false); return; }
    burst(btn, '🎓', 12);
    toast(res.message, true);
    if (INSPECT_CACHE?.dragon?.dragon_uid && document.getElementById('d-modal')?.classList.contains('open')) {
      await openDragonArmoryModal(INSPECT_CACHE.dragon.dragon_uid);
    }
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
  };

  // ==================== 2. COLLECTION BOOK, BAG, GEM SHOP & VIP ====================

  window.loadPortalProgression = async function loadPortalProgression() {
    const root = document.getElementById('progression-hub-root');
    if (!root) return;
    const data = await apiJson('/api/portal/me/progression');
    if (data.status === 401 || !data.ok) {
      root.innerHTML = `
        <div class="world-gate-card">
          <h2>💎 Bộ Sưu Tập, Túi Đồ, Shop Gems &amp; VIP</h2>
          <p style="color:#cbd5e1;font-size:13.5px;margin-bottom:16px;">Gõ lệnh <code>/web</code> trong Discord rồi đăng nhập để nhận thưởng Bộ Sưu Tập, xem Kho Mảnh &amp; Ngọc, mua vật phẩm Shop Gems và kiểm tra đặc quyền VIP!</p>
          <div class="auth-bar" style="justify-content:center;">
            <input id="otp-in-prog" class="otp-in" maxlength="6" placeholder="Nhập mã /web">
            <button class="btn-sm" onclick="submitOtpLogin('otp-in-prog')">🔑 Đăng Nhập Ngay</button>
          </div>
        </div>`;
      return;
    }
    PROG_DATA = data;
    renderProgressionHub();
  };

  window.setProgSubtab = function (sub) {
    PROG_SUBTAB = sub;
    renderProgressionHub();
  };

  window.renderProgressionHub = function renderProgressionHub() {
    const root = document.getElementById('progression-hub-root');
    if (!root || !PROG_DATA) return;
    const p = PROG_DATA.player;
    const col = PROG_DATA.collections;
    const vip = PROG_DATA.vip;

    const topHtml = `
      <div class="hub-hero" style="margin-bottom:14px;">
        <div>
          <h2 style="font-size:21px;color:#fde047;margin:0;">💎 BỘ SƯU TẬP, TÚI ĐỒ, CỬA HÀNG GEMS &amp; VIP</h2>
          <div class="hub-stats-row">
            <span class="hub-chip">🪙 <b>${fmtNum(p.gold)}</b></span>
            <span class="hub-chip">🍖 <b>${fmtNum(p.food)}</b></span>
            <span class="hub-chip">💎 <b>${fmtNum(p.gems)}</b></span>
            <span class="hub-chip">🕸️ Lưới Vàng: <b>${p.golden_nets}</b></span>
            <span class="hub-chip">🪨 Đá Lai: <b>${p.breed_stones}</b></span>
            <span class="hub-chip">📦 Kho Rồng: <b>${p.storage_used ?? 0}/${p.max_storage_slots ?? 50}</b></span>
            <span class="hub-chip">${vip.badge ? esc(vip.badge) : '▫️ Thành Viên'}</span>
          </div>
        </div>
        <button class="btn-sm" onclick="loadPortalProgression()">🔄 Làm Mới</button>
      </div>
      <div class="sanctuary-subtabs">
        <button class="island-pill ${PROG_SUBTAB === 'collections' ? 'active' : ''}" onclick="setProgSubtab('collections')">📚 Bộ Sưu Tập (${col.completed_count}/${col.items.length}${col.claimable_count ? ' • 🎁 ' + col.claimable_count : ''})</button>
        <button class="island-pill ${PROG_SUBTAB === 'bag' ? 'active' : ''}" onclick="setProgSubtab('bag')">🎒 Túi Đồ &amp; Mảnh</button>
        <button class="island-pill ${PROG_SUBTAB === 'equipment' ? 'active' : ''}" onclick="setProgSubtab('equipment')">⚔️ Trang Bị &amp; Lò Đúc</button>
        <button class="island-pill ${PROG_SUBTAB === 'shop' ? 'active' : ''}" onclick="setProgSubtab('shop')">🛒 Shop Gems (Pity ${p.pity_gacha}/10)</button>
        <button class="island-pill ${PROG_SUBTAB === 'vip' ? 'active' : ''}" onclick="setProgSubtab('vip')">👑 Đặc Quyền VIP</button>
      </div>`;

    if (PROG_SUBTAB === 'collections') {
      const cards = col.items.map(c => {
        const cls = c.can_claim ? 'claimable' : (c.claimed ? 'claimed' : '');
        const pct = Math.min(100, Math.round((c.progress / Math.max(1, c.total)) * 100));
        const portraits = c.required_list.length
          ? `<div class="coll-portraits">${c.required_list.map(r => `
               <div class="coll-mini ${r.owned ? '' : 'missing'}" title="#${esc(r.species_id)} ${esc(r.name_vi)} (${esc(r.rarity)})">
                 <img src="${esc(r.sprite)}" alt="${esc(r.name_vi)}">
                 <span>#${esc(r.species_id)}</span>
               </div>`).join('')}</div>`
          : `<div style="font-size:12px;color:#7dd3fc;">✨ Yêu cầu ${c.required_shiny_count} loài Rồng Shiny khác nhau (Hiện có: <b>${col.owned_shiny_count}</b>)</div>`;
        const btn = c.claimed
          ? `<button class="btn-rpg" disabled>✅ Đã Nhận Thưởng</button>`
          : c.can_claim
            ? `<button class="btn-hub-master" style="padding:10px;" onclick="claimPortalCollection('${esc(c.collection_id)}', this)">🎁 Nhận Thưởng Ngay!</button>`
            : `<button class="btn-rpg" disabled>Tiến độ ${c.progress}/${c.total}</button>`;
        return `
          <div class="coll-card ${cls}">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <h3 style="font-size:15.5px;color:#fff;margin:0;">${esc(c.emoji)} ${esc(c.name_vi)}</h3>
              <span style="font-size:12px;font-weight:900;color:${c.completed ? '#34d399' : '#fde047'};">${c.progress}/${c.total}</span>
            </div>
            <div style="font-size:12px;color:#94a3b8;">${esc(c.description_vi)}</div>
            ${portraits}
            <div class="cap-bar"><div class="cap-fill" style="width:${pct}%"></div></div>
            <div style="font-size:12px;color:#fde047;font-weight:700;">🎁 Quà: ${esc(c.reward_summary)}</div>
            ${btn}
          </div>`;
      }).join('');
      root.innerHTML = `${topHtml}<div class="prog-grid">${cards}</div>`;
      return;
    }

    if (PROG_SUBTAB === 'equipment') {
      root.innerHTML = `${topHtml}<div id="equip-workshop-root"><div class="dr-skeleton-grid"><div class="dr-skeleton-card"></div><div class="dr-skeleton-card"></div></div></div>`;
      if (typeof window.renderEquipmentWorkshop === 'function') {
        window.renderEquipmentWorkshop('equip-workshop-root');
      }
      return;
    }

    if (PROG_SUBTAB === 'bag') {
      const inv = PROG_DATA.inventory;
      const orbSearch = (document.getElementById('bag-orb-q')?.value || '').trim().toLowerCase();
      const filteredOrbs = inv.species_orbs.filter(o => !orbSearch || o.name_vi.toLowerCase().includes(orbSearch) || o.species_id.includes(orbSearch.replace('#', '')));

      root.innerHTML = `
        ${topHtml}
        <h3 style="color:#fde047;margin:6px 0 10px;">💎 Ngọc Rồng (Dùng khảm tại Chuồng Rồng)</h3>
        <div class="bag-grid" style="margin-bottom:18px;">
          ${inv.perks.map(pk => `
            <div class="bag-tile">
              <div style="font-weight:900;color:#fff;font-size:14px;">${esc(pk.emoji)} ${esc(pk.name_vi)}</div>
              <div style="font-size:22px;font-weight:900;color:#fde047;margin:4px 0;">${pk.amount} viên</div>
              <div style="font-size:11.5px;color:#94a3b8;">${esc(pk.description_vi)}</div>
            </div>`).join('')}
        </div>

        <h3 style="color:#38bdf8;margin:6px 0 10px;">🃏 Kho Mảnh Vạn Năng (Joker Orbs)</h3>
        <div class="bag-grid" style="margin-bottom:18px;">
          ${inv.joker_orbs.map(j => `
            <div class="bag-tile" style="border-color:${esc(j.rarity_color)}55;">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <span class="rar-pill" style="background:${esc(j.rarity_color)};font-size:11px;">${esc(j.rarity)}</span>
                <span style="font-size:18px;font-weight:900;color:#fff;">${j.amount}</span>
              </div>
              <div style="font-size:12px;color:#cbd5e1;margin-top:6px;">${esc(j.rarity_name)}</div>
            </div>`).join('')}
        </div>

        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin:6px 0 10px;">
          <h3 style="color:#34d399;margin:0;">🔮 Kho Mảnh Rồng Riêng (${inv.species_orbs.length} loài)</h3>
          <input id="bag-orb-q" type="text" value="${esc(orbSearch)}" placeholder="🔍 Lọc mảnh theo tên/mã..." oninput="renderProgressionHub()" style="padding:7px 12px;border-radius:10px;background:#090d1c;border:1px solid #334155;color:#fff;">
        </div>
        <div class="bag-grid">
          ${filteredOrbs.length ? filteredOrbs.map(o => `
            <div class="bag-tile" style="display:flex;align-items:center;gap:10px;border-color:${esc(o.rarity_color)}55;">
              <img src="${esc(o.sprite)}" alt="${esc(o.name_vi)}" style="width:52px;height:52px;object-fit:contain;">
              <div style="min-width:0;flex:1;">
                <div style="font-weight:900;font-size:13px;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">#${esc(o.species_id)} ${esc(o.name_vi)}</div>
                <div style="font-size:12px;color:#fde047;font-weight:800;">${o.amount} mảnh <span style="color:#94a3b8;font-weight:400;">(Triệu hồi: ${o.summon_cost})</span></div>
              </div>
            </div>`).join('') : '<div class="live-card">Chưa có Mảnh Rồng phù hợp.</div>'}
        </div>`;
      return;
    }

    if (PROG_SUBTAB === 'shop') {
      const shopCards = PROG_DATA.shop.map(s => {
        const disabled = s.owned || !!s.locked_reason || p.gems < s.cost_gems;
        const btnLabel = s.owned
          ? '✅ Đã Sở Hữu'
          : s.locked_reason
            ? `🔒 ${s.locked_reason}`
            : `💎 Mua (${s.cost_gems} Gems)`;
        return `
          <div class="shop-card">
            <div>
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
                <h3 style="font-size:15px;color:#fff;margin:0;">${esc(s.name_vi)}</h3>
                <span class="rar-pill" style="background:#38bdf8;font-size:11.5px;font-weight:900;">${s.cost_gems} 💎</span>
              </div>
              <p style="font-size:12.5px;color:#cbd5e1;">${esc(s.desc)}</p>
            </div>
            <button class="btn-rpg ${!disabled ? 'empower' : ''}" style="width:100%;" ${disabled ? 'disabled' : ''} onclick="buyPortalShopItem('${esc(s.item_id)}', ${s.cost_gems}, this)">
              ${esc(btnLabel)}
            </button>
          </div>`;
      }).join('');
      root.innerHTML = `${topHtml}<div class="prog-grid">${shopCards}</div>`;
      return;
    }

    // VIP Subtab
    const tiersHtml = vip.tiers.map(t => `
      <div class="vip-tier-row ${t.level === vip.vip_level ? 'active-tier' : ''}">
        <div style="font-weight:900;color:${t.level === vip.vip_level ? '#fde047' : '#fff'};">${esc(t.emoji)} VIP ${t.level} — ${esc(t.title_vi)}</div>
        <div style="color:#7dd3fc;">⏩ -${Math.round(t.time_reduction * 100)}% Thời gian</div>
        <div style="color:#34d399;">💰 +${Math.round(t.resource_bonus * 100)}% Vàng/Food</div>
        <div style="color:#cbd5e1;font-size:12px;">${t.min_donated_gems ? `Mốc ${fmtNum(t.min_donated_gems)} 💎` : 'Miễn phí'} • ${esc(t.perk_summary_vi)}</div>
      </div>`).join('');

    root.innerHTML = `
      ${topHtml}
      <div class="live-card" style="margin-bottom:16px;">
        <h3 style="color:#fde047;margin-bottom:6px;">${esc(vip.spec.emoji)} Cấp Độ Hiện Tại: VIP ${vip.vip_level} (${esc(vip.spec.title_vi)})</h3>
        <div style="font-size:13px;color:#cbd5e1;margin-bottom:8px;">
          Tích lũy Donate: <b style="color:#38bdf8;">${fmtNum(vip.donated_gems)} 💎</b>
          ${vip.next_spec ? `• Còn <b>${fmtNum(vip.gems_to_next)} 💎</b> lên <b>${esc(vip.next_spec.emoji)} ${esc(vip.next_spec.title_vi)}</b>` : '• 👑 ĐÃ ĐẠT VIP TỐI THƯỢNG!'}
        </div>
        <div class="cap-bar"><div class="cap-fill" style="width:${vip.progress_pct}%"></div></div>
      </div>
      ${tiersHtml}`;
  };

  window.claimPortalCollection = async function (collectionId, btn) {
    const res = await apiJson(`/api/portal/me/collections/${collectionId}/claim`, { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Chưa thể nhận thưởng!', false); return; }
    burst(btn, '🎁', 14);
    toast(res.message, true);
    await Promise.all([loadPortalProgression(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.buyPortalShopItem = async function (itemId, costGems, btn) {
    if (!confirm(`Xác nhận mua vật phẩm này với giá ${costGems} 💎?`)) return;
    const res = await apiJson('/api/portal/me/shop/buy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ item_id: itemId }),
    });
    if (!res.ok) { toast(res.error || 'Mua vật phẩm thất bại!', false); return; }
    burst(btn, '💎', 14);
    toast(res.message, true);
    if (res.sprite && res.species_name) {
      showCelebModal({
        badge: `🌟 ${res.gacha_tier || 'SHOP MYTHIC'} 🌟`,
        title: res.species_name,
        subtitle: res.message,
        sprite: res.sprite,
        isShiny: false,
        statsText: `Gems còn lại: ${fmtNum(res.new_gems_balance)} 💎`,
      });
    }
    await Promise.all([loadPortalProgression(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  // ==================== 3. ENHANCED DRAGON BOOK LOOKUP (/tracuu) ====================

  window.enhanceDragonBookModal = async function enhanceDragonBookModal(speciesId) {
    const box = document.getElementById('d-lookup-extra');
    if (!box) return;
    box.innerHTML = `<div style="font-size:12px;color:#94a3b8;">⏳ Đang tra cứu công thức lai &amp; nơi săn Mảnh...</div>`;
    const data = await apiJson(`/api/portal/lookup/${speciesId}`);
    if (!data.ok || !document.getElementById('d-lookup-extra')) return;

    const sigHtml = data.signature_recipes.length
      ? data.signature_recipes.map(sr => `
          <span class="recipe-pair-chip" onclick="openDragon('${esc(sr.p1_id)}')" title="Click xem ${esc(sr.p1_name)}">
            <img src="${esc(sr.p1_sprite)}" alt="${esc(sr.p1_name)}"> #${esc(sr.p1_id)} ${esc(sr.p1_name)}
          </span>
          <span style="color:#f472b6;font-weight:900;">❤️</span>
          <span class="recipe-pair-chip" onclick="openDragon('${esc(sr.p2_id)}')" title="Click xem ${esc(sr.p2_name)}">
            <img src="${esc(sr.p2_sprite)}" alt="${esc(sr.p2_name)}"> #${esc(sr.p2_id)} ${esc(sr.p2_name)}
          </span>
          <b style="color:#fde047;">(${sr.pct}%)</b><br>`).join('')
      : (data.free_pairs.length
          ? data.free_pairs.map(fp => `<div style="color:#cbd5e1;">• ${fp.replace(/\*\*/g, '').replace(/`/g, '')}</div>`).join('')
          : `<span style="color:#94a3b8;">Loài này không lai trực tiếp (mở từ Gacha / Sự kiện / Triệu hồi ${data.summon_orbs} Mảnh).</span>`);

    const strongHtml = data.strong_against.map(e => `<span class="el-mini" style="background:${esc(e.color)};">${esc(e.emoji)} ${esc(e.name_vi)}</span>`).join(' ') || 'Không';
    const weakHtml = data.weak_against.map(e => `<span class="el-mini" style="background:${esc(e.color)};">${esc(e.emoji)} ${esc(e.name_vi)}</span>`).join(' ') || 'Không';

    box.innerHTML = `
      <div class="lookup-box">
        <div style="display:flex;gap:14px;flex-wrap:wrap;margin-bottom:8px;">
          <div><b>⚔️ Khắc chế x2.0:</b> ${strongHtml}</div>
          <div><b>🛡️ Sợ hệ x0.5:</b> ${weakHtml}</div>
        </div>
        <div style="margin-bottom:8px;">
          <b style="color:#fde047;">🧬 Công thức Lai &amp; Sở hữu:</b>
          <div style="margin-top:4px;">${sigHtml}</div>
        </div>
        ${data.drop_sources.length ? `<div style="margin-bottom:6px;"><b style="color:#38bdf8;">🗺️ Nơi Rớt Mảnh:</b> ${data.drop_sources.map(s => esc(s.replace(/\*\*/g, '').replace(/`/g, ''))).join(' • ')}</div>` : ''}
        <div style="color:#94a3b8;font-size:11.5px;">Lv.1 (${fmtNum(data.stats_lv1.hp)} HP / ${fmtNum(data.stats_lv1.atk)} ATK) → Lv.40 5★ (${fmtNum(data.stats_lv40_5s.hp)} HP / ${fmtNum(data.stats_lv40_5s.atk)} ATK) • Triệu hồi: ${data.summon_orbs} Mảnh</div>
      </div>`;
  };
})();
