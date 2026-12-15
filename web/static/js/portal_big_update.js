/* Dragon Realm — Big Gameplay Update UI (Synergy, ELO War & Shop, Resonance Crystal 9-Anchor, Multi-Bar Boss TCG, Tavern 3★–7★, Eternal Abyss) */
(function () {
  'use strict';

  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson } = window.DRFX;

  // ==================== 1. CLIENT-SIDE TEAM SYNERGY MIRROR (LIVE DECK BUILDER) ====================

  function evaluateSquadSynergiesClient(members) {
    const list = (members || []).filter(Boolean).slice(0, 3);
    if (list.length < 3) return [];
    const unitEls = list.map(m => new Set((m.elements || []).map(e => String(e.code || e))));
    const allEls = new Set();
    unitEls.forEach(s => s.forEach(c => allEls.add(c)));
    const rarities = list.map(m => String(m.rarity || 'C'));
    const out = [];

    const fireCnt = unitEls.filter(s => s.has('FL')).length;
    if (fireCnt >= 3) out.push({ emoji: '🔥', name_vi: 'Hỏa Ngục Cực Đại', color: '#f97316', summary_vi: '+28% ATK & Thiêu Đốt địch lượt 1' });
    else if (fireCnt >= 2) out.push({ emoji: '🔥', name_vi: 'Hỏa Ngục', color: '#fb923c', summary_vi: '+18% ATK toàn đội' });

    if (allEls.has('SE') && allEls.has('IC') && list.length >= 2) {
      out.push({ emoji: '❄️', name_vi: 'Hàn Thủy Hộ Thể', color: '#38bdf8', summary_vi: 'Khiên 18% HP & -12% ST nhận' });
    }
    if (allEls.has('NA') && allEls.has('TE') && list.length >= 2) {
      out.push({ emoji: '🌿', name_vi: 'Đại Địa Sinh Trường', color: '#22c55e', summary_vi: '+15% HP & Hồi 5% HP/lượt' });
    }
    if (allEls.has('EL') && allEls.has('LI') && list.length >= 2) {
      out.push({ emoji: '⚡', name_vi: 'Lôi Quang Tốc Chiến', color: '#facc15', summary_vi: '+18% SPD & +12% Chí Mạng' });
    }
    if (allEls.has('DA') && allEls.has('CH') && list.length >= 2) {
      out.push({ emoji: '🌑', name_vi: 'Huyết Ma Hỗn Mang', color: '#a855f7', summary_vi: '+12% ATK & Hút Máu 15%' });
    }
    const celCnt = unitEls.filter(s => s.has('TI') || s.has('PU') || s.has('PR')).length;
    if (celCnt >= 2) {
      out.push({ emoji: '⏳', name_vi: 'Thời Không Thuần Khiết', color: '#e2e8f0', summary_vi: '+15% ST Kỹ năng & +10% SPD' });
    }
    if (list.length >= 3 && allEls.size >= 5) {
      out.push({ emoji: '🌈', name_vi: 'Tứ Linh Hòa Hợp', color: '#ec4899', summary_vi: '+12% HP/ATK/SPD & +15% Khắc Hệ' });
    }
    if (list.length >= 3 && rarities.every(r => ['C', 'R', 'VR', 'E'].includes(r))) {
      out.push({ emoji: '🛡️', name_vi: 'Nghịch Thiên Quân', color: '#14b8a6', summary_vi: '+20% HP & +30% ST Khắc Hệ' });
    }
    return out.slice(0, 3);
  }

  function renderSynergyPillsHtml(synergies, compact = false) {
    if (!Array.isArray(synergies) || !synergies.length) {
      return compact ? '' : `<span class="syn-empty-hint">Chưa kích Cộng Hưởng (ghép 2+ hệ tương hợp)</span>`;
    }
    return synergies.map(s => `
      <span class="syn-pill" style="--syn-col:${esc(s.color || '#facc15')};" title="${esc(s.summary_vi || '')}">
        ${esc(s.emoji || '✨')} <b>${esc(s.name_vi)}</b>${compact ? '' : ` <small>${esc(s.summary_vi || '')}</small>`}
      </span>`).join('');
  }

  // ==================== 2. ELO WAR BANNER & ARENA GLORY SHOP ====================

  function renderEloWarBannerHtml(ew) {
    if (!ew || !ew.guild_war) return '';
    const gw = ew.guild_war;
    const gFire = (gw.guilds || [])[0] || { name_vi: 'Hỏa Diệm Hội', emoji: '🔥', total_elo: 0, members: 0 };
    const gFrost = (gw.guilds || [])[1] || { name_vi: 'Băng Nguyệt Hội', emoji: '❄️', total_elo: 0, members: 0 };
    const sumElo = Math.max(1, gFire.total_elo + gFrost.total_elo);
    const firePct = (gFire.total_elo + gFrost.total_elo) === 0 ? 50 : Math.max(18, Math.min(82, Math.round((gFire.total_elo / sumElo) * 100)));
    const trib = ew.tribute || {};
    const tier = ew.tier || { emoji: '🥉', name_vi: 'Đồng', color: '#d97706' };

    return `
      <div class="elo-war-hub">
        <div class="elo-war-card guild">
          <div class="elo-war-head">
            <div>
              <div class="elo-war-kicker">⚔️ CHIẾN TRANH TỔNG ELO BANG HỘI</div>
              <div class="elo-war-title">
                Đang dẫn đầu: <span style="color:#fde047;">${esc(gw.leader_emoji)} ${esc(gw.leader_name_vi)}</span>
                ${gw.lead_margin > 0 ? `<small>(+${fmtNum(gw.lead_margin)} ELO)</small>` : ''}
              </div>
            </div>
            ${ew.has_dominance_buff
              ? `<span class="elo-buff-pill active">👑 ĐANG HƯỞNG BUFF BÁ CHỦ: +${gw.buffs.gold_pct}% 🪙 • +${gw.buffs.food_pct}% 🍖 • +${gw.buffs.boss_dmg_pct}% ST Boss</span>`
              : `<span class="elo-buff-pill">Bang dẫn đầu nhận +${gw.buffs.gold_pct}% Vàng/Trái Cây &amp; +${gw.buffs.boss_dmg_pct}% ST Boss</span>`}
          </div>
          <div class="elo-tug-labels">
            <span style="color:#fdba74;">${esc(gFire.emoji)} ${esc(gFire.name_vi)} (${gFire.members} TV) • <b>${fmtNum(gFire.total_elo)} ELO</b></span>
            <span style="color:#7dd3fc;"><b>${fmtNum(gFrost.total_elo)} ELO</b> • (${gFrost.members} TV) ${esc(gFrost.name_vi)} ${esc(gFrost.emoji)}</span>
          </div>
          <div class="tug-bar-wrap" style="height:22px;margin-top:6px;">
            <div class="tug-fire" style="width:${firePct}%;font-size:11px;">${firePct}%</div>
            <div class="tug-frost" style="width:${100 - firePct}%;font-size:11px;">${100 - firePct}%</div>
          </div>
          <div style="font-size:11.5px;color:#cbd5e1;margin-top:7px;">
            🎯 Hạ thành viên <b>Bang đối thủ</b> hơn ≥150 ELO: <b style="color:#fde047;">+15 🏅 Xu Vinh Quang</b> • Thủ thắng PvP: <b style="color:#6ee7b7;">+12 ELO &amp; +10 🏅 Xu (5 lần/ngày)</b> • Trả thù 24h: <b style="color:#6ee7b7;">+10 🏅 Xu</b>
          </div>
          ${ew.production_mod && ew.production_mod.pct_int !== 0
            ? `<div style="margin-top:6px;"><span class="hub-chip" style="font-size:11px;border-color:${ew.production_mod.pct_int > 0 ? '#34d399' : '#f87171'};color:${ew.production_mod.pct_int > 0 ? '#6ee7b7' : '#fca5a5'};">${esc(ew.production_mod.label_vi)}</span></div>`
            : `<div style="font-size:11px;color:#94a3b8;margin-top:5px;">📈 Mốc sản lượng: ELO ≥2000 (+5% 🪙🍖) • ≥3000 (+10% 🪙🍖) • &lt;500 (-5%) • &lt;300 (-10%)</div>`}
        </div>

        <div class="elo-war-card tribute">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
            <div>
              <div class="elo-war-kicker">🏅 VINH QUANG ĐẤU TRƯỜNG</div>
              <div style="display:flex;align-items:center;gap:8px;margin-top:2px;">
                <span class="elo-tier-badge" style="--tier-col:${esc(tier.color)};">${esc(tier.emoji)} ${esc(tier.name_vi)}</span>
                <span style="font-size:12.5px;color:#e2e8f0;">Hạng <b>#${ew.elo_rank}</b> • <b style="color:#fde047;">${fmtNum(ew.arena_coins)} 🏅 Xu</b></span>
              </div>
            </div>
            <button type="button" class="btn-rpg empower" onclick="openArenaShopModal()">🛒 Cửa Hàng Vinh Quang</button>
          </div>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-top:10px;padding-top:10px;border-top:1px solid rgba(255,255,255,0.08);">
            <div style="font-size:12px;color:#cbd5e1;">
              Cống Phẩm hằng ngày: <b style="color:#fde047;">+${fmtNum(trib.total_coins)} 🏅 Xu</b> &amp; <b style="color:#fbbf24;">+${fmtNum(trib.total_gold)} 🪙</b>
              ${trib.rank_bonus_coins > 0 ? `<span style="color:#6ee7b7;"> (Gồm thưởng Top #${ew.elo_rank}!)</span>` : ''}
            </div>
            ${trib.claimed_today
              ? `<span class="hub-chip" style="color:#34d399;">✅ Đã nhận hôm nay</span>`
              : `<button type="button" class="btn-rpg feed" onclick="claimEloTributePortal(this)">🎁 Nhận Cống Phẩm</button>`}
          </div>
        </div>
      </div>`;
  }

  window.claimEloTributePortal = async function (btn) {
    const res = await apiJson('/api/portal/me/elo_war/claim_tribute', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Chưa thể nhận Cống Phẩm', false); return; }
    burst(btn, '🏅', 16);
    toast(res.message, true);
    await Promise.all([
      typeof loadPortalCombat === 'function' ? loadPortalCombat() : Promise.resolve(),
      typeof loadMe === 'function' ? loadMe() : Promise.resolve(),
    ]);
  };

  window.openArenaShopModal = async function () {
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    body.innerHTML = `<button class="close-btn" onclick="closeModal()">✕</button><div style="padding:28px;text-align:center;">⏳ Đang tải Cửa Hàng Vinh Quang...</div>`;
    bg.classList.add('open');

    const data = await apiJson('/api/portal/me/elo_war');
    if (!data.ok) { toast(data.error || 'Lỗi tải cửa hàng', false); closeModal(); return; }
    const ew = data.elo_war;

    const cardsHtml = (ew.shop || []).map(it => `
      <div class="arena-shop-item ${it.remaining <= 0 ? 'sold-out' : ''}">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">
          <div style="font-size:26px;">${esc(it.emoji)}</div>
          <span class="hub-chip" style="font-size:11px;padding:2px 8px;">Tuần này: ${it.bought_this_week}/${it.weekly_limit}</span>
        </div>
        <div style="font-weight:900;color:#fef0c7;font-size:14px;margin-top:6px;">${esc(it.name_vi)}</div>
        <div style="font-size:11.5px;color:#94a3b8;flex:1;margin:4px 0 10px;">${esc(it.desc_vi)}</div>
        <button type="button" class="btn-rpg ${it.can_buy ? 'feed' : ''}" style="width:100%;" ${it.can_buy ? '' : 'disabled'}
                onclick="buyArenaShopItemPortal('${esc(it.item_id)}', this)">
          ${it.remaining <= 0 ? '✅ Hết lượt tuần' : `🏅 Đổi (${fmtNum(it.cost_coins)} Xu)`}
        </button>
      </div>`).join('');

    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;padding-right:40px;margin-bottom:14px;">
          <div>
            <h2 style="font-family:var(--font-display);color:#fef0c7;margin:0;">🛒 Cửa Hàng Vinh Quang Đấu Trường</h2>
            <div style="font-size:12.5px;color:#94a3b8;margin-top:3px;">Làm mới giới hạn mua mỗi Thứ Hai (${esc(ew.week_id)}) • Kiếm Xu từ Cống Phẩm ELO, Đánh Bang Địch &amp; Vực Thẳm!</div>
          </div>
          <span class="hub-chip" style="font-size:14px;color:#fde047;">🏅 <b>${fmtNum(ew.arena_coins)} Xu Vinh Quang</b></span>
        </div>
        <div class="arena-shop-grid">${cardsHtml}</div>
      </div>`;
  };

  window.buyArenaShopItemPortal = async function (itemId, btn) {
    const res = await apiJson('/api/portal/me/elo_war/shop/buy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ item_id: itemId }),
    });
    if (!res.ok) { toast(res.error || 'Đổi vật phẩm thất bại', false); return; }
    burst(btn, '✨', 14);
    toast(res.message, true);
    await Promise.all([
      openArenaShopModal(),
      typeof loadPortalCombat === 'function' ? loadPortalCombat() : Promise.resolve(),
      typeof loadMe === 'function' ? loadMe() : Promise.resolve(),
    ]);
  };

  // ==================== 3. WORLD BOSS MILESTONES & BREAK-GAUGE TCG ====================

  function renderBossMilestonesHtml(wb) {
    const pMs = Array.isArray(wb.personal_milestones) ? wb.personal_milestones : [];
    const sMs = Array.isArray(wb.server_milestones) ? wb.server_milestones : [];
    if (!pMs.length && !sMs.length) return '';

    const pCards = pMs.map(m => `
      <div class="boss-ms-card ${m.claimed ? 'claimed' : (m.can_claim ? 'ready' : '')}">
        <div class="boss-ms-title">${esc(m.label)}</div>
        <div class="boss-ms-req">ST ≥ ${fmtNum(m.target)}</div>
        <div class="boss-ms-loot">+${fmtNum(m.gold)}🪙 +${fmtNum(m.food)}🍖 +${m.arena_coins}🏅 +${m.boss_orbs}🔮</div>
        <button type="button" class="btn-sm ${m.can_claim ? '' : 'sec'}" style="width:100%;margin-top:6px;" ${m.can_claim ? '' : 'disabled'}
                onclick="claimBossMilestonePortal('${esc(m.key)}', this)">
          ${m.claimed ? '✅ Đã Nhận' : (m.can_claim ? '🎁 Nhận Ngay' : '🔒 Chưa Đạt')}
        </button>
      </div>`).join('');

    const sCards = sMs.map(m => `
      <div class="boss-ms-card server ${m.claimed ? 'claimed' : (m.can_claim ? 'ready' : '')}">
        <div class="boss-ms-title">🌐 ${esc(m.label)}</div>
        <div class="boss-ms-req">Toàn Server: ${m.current_bars}/${m.target_bars} thanh</div>
        <div class="boss-ms-loot">+${fmtNum(m.gold)}🪙 +${m.arena_coins}🏅 +${m.joker_qty}🃏(${esc(m.joker_rarity)})</div>
        <button type="button" class="btn-sm ${m.can_claim ? '' : 'sec'}" style="width:100%;margin-top:6px;" ${m.can_claim ? '' : 'disabled'}
                onclick="claimBossMilestonePortal('${esc(m.key)}', this)">
          ${m.claimed ? '✅ Đã Nhận' : (m.can_claim ? '🎁 Mở Rương Server' : '🔒 Đang Phá')}
        </button>
      </div>`).join('');

    return `
      <div class="live-card" style="margin-bottom:14px;">
        <h3 style="color:#fde047;margin:0 0 10px;font-size:15.5px;">🎯 Mốc Sát Thương Cá Nhân Hôm Nay</h3>
        <div class="boss-ms-grid">${pCards}</div>
        <h3 style="color:#7dd3fc;margin:16px 0 10px;font-size:15.5px;">🌐 Rương Phá Thanh Máu Toàn Server (Ai đánh ≥ 1 lượt đều được nhận!)</h3>
        <div class="boss-ms-grid">${sCards}</div>
      </div>`;
  }

  window.claimBossMilestonePortal = async function (key, btn) {
    const res = await apiJson('/api/portal/me/boss/claim_milestone', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ milestone_key: key }),
    });
    if (!res.ok) { toast(res.error || 'Chưa thể nhận mốc này', false); return; }
    burst(btn, '🎁', 16);
    toast(res.message, true);
    await Promise.all([
      typeof loadPortalCombat === 'function' ? loadPortalCombat() : Promise.resolve(),
      typeof loadMe === 'function' ? loadMe() : Promise.resolve(),
    ]);
  };

  // Interactive TCG Tabletop for Boss (with Break Gauge & Ultimate) and Abyss!
  let LIVE_PVE_SESSION = null;

  function renderPveCardModal(board, modeLabel, actUrl, onFinishRefresh) {
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    bg.classList.add('open');

    const isBoss = board.mode === 'world_boss' || board.mode === 'guild_boss';
    const p1Active = board.p1_team[board.p1_active] || board.p1_team[0];
    const p2Active = board.p2_team[board.p2_active] || board.p2_team[0];

    const breakBarHtml = isBoss
      ? `<div class="boss-break-panel ${board.stagger_turns > 0 ? 'staggered' : (board.next_turn_ultimate ? 'ult-warn' : '')}">
           <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
             <span style="font-weight:900;font-size:13px;">
               ${board.stagger_turns > 0
                 ? `💥 PHÁ GIÁP THÀNH CÔNG! Boss Choáng &amp; nhận x2.2 Sát Thương (còn ${board.stagger_turns} hiệp)`
                 : `🛡️ Giáp Phá Boss: ${board.break_gauge}/${board.break_max} (Đánh Khắc Hệ -2 điểm!)`}
             </span>
             <span style="font-weight:900;color:#fde047;font-size:13px;">
               ⚔️ Tổng ST: ${fmtNum(board.total_damage_dealt)} • Hiệp ${Math.min(board.turn, board.max_turns)}/${board.max_turns}
             </span>
           </div>
           <div class="break-pips">
             ${Array.from({ length: board.break_max }, (_, i) => `<span class="break-pip ${i < board.break_gauge ? 'filled' : 'broken'}"></span>`).join('')}
           </div>
           ${board.next_turn_ultimate ? `<div style="font-size:11.5px;color:#fca5a5;font-weight:800;margin-top:4px;">🌋 CẢNH BÁO: Boss sắp tung Tuyệt Chiêu 165% sát thương ở hiệp này — hãy Phá Giáp ngay!</div>` : ''}
         </div>`
      : `<div class="boss-break-panel">
           <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
             <span style="font-weight:900;color:#fef0c7;">${esc(board.title_vi || modeLabel)}</span>
             <span style="font-weight:800;color:#7dd3fc;">Hiệp ${board.turn}</span>
           </div>
         </div>`;

    const renderUnitRow = (team, activeIdx, isEnemy) => team.map((u, idx) => {
      const pct = Math.max(0, Math.min(100, Math.round((u.hp / Math.max(1, u.max_hp)) * 100)));
      const els = (u.elements || []).slice(0, 3).map(e => `<span class="el-mini" style="background:${esc(e.color)};padding:1px 5px;font-size:10px;">${esc(e.emoji)}</span>`).join('');
      return `
        <div class="pve-tcg-unit ${idx === activeIdx ? 'active' : ''} ${!u.alive ? 'ko' : ''} ${isEnemy ? 'enemy' : 'ally'}">
          <img src="${esc(u.sprite)}" alt="${esc(u.name_vi)}">
          <div style="flex:1;min-width:0;">
            <div style="display:flex;justify-content:space-between;gap:6px;align-items:center;">
              <b style="font-size:12.5px;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(u.name_vi)}</b>
              <span style="font-size:10.5px;color:#fde047;">Lv.${u.level}</span>
            </div>
            <div style="display:flex;gap:3px;margin:2px 0;">${els}</div>
            <div class="hp-track"><div class="hp-fill ${pct <= 25 ? 'low' : 'mid'}" style="width:${pct}%"></div></div>
            <div style="font-size:10.5px;color:#94a3b8;margin-top:2px;">
              ${isBoss && isEnemy ? `🛡️ Boss Raid • ATK ${fmtNum(u.atk)}` : `❤️ ${fmtNum(u.hp)} / ${fmtNum(u.max_hp)}${u.shield > 0 ? ` (+🛡️${fmtNum(u.shield)})` : ''}`}
            </div>
          </div>
        </div>`;
    }).join('');

    const handHtml = !board.finished
      ? `<div class="pve-tcg-hand">
           ${(board.hand_skills || []).map(sk => {
             const multTag = sk.elem_mult >= 2.0
               ? `<span style="color:#fde047;font-weight:900;">🔥 KHẮC x${sk.elem_mult}</span>`
               : (sk.elem_mult <= 0.5 ? `<span style="color:#94a3b8;">🛡️ x${sk.elem_mult}</span>` : '');
             return `
               <button type="button" class="pve-skill-card ${sk.available ? '' : 'disabled'}" style="--sk-col:${esc(sk.element_color)};"
                       ${sk.available ? '' : 'disabled'}
                       onclick="actPveCardBattle('${esc(actUrl)}', { type:'skill', skill_id:'${esc(sk.id)}' })">
                 <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;">
                   <span style="font-size:15px;">${esc(sk.element_emoji)}</span>
                   <span style="font-size:10.5px;font-weight:800;color:#e2e8f0;">PWR ${sk.power}</span>
                 </div>
                 <div style="font-weight:900;font-size:12.5px;color:#fff;margin:4px 0 2px;text-align:left;">${esc(sk.name_vi)}</div>
                 <div style="font-size:10.5px;color:#cbd5e1;text-align:left;">${multTag || esc((sk.effect_tags || []).join(' • ') || sk.element_name)}</div>
                 ${sk.cd_left > 0 ? `<div style="font-size:10px;color:#f87171;margin-top:3px;">⏳ Hồi ${sk.cd_left} lượt</div>` : ''}
               </button>`;
           }).join('')}
         </div>
         <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:space-between;align-items:center;margin-top:10px;">
           <div style="display:flex;gap:6px;flex-wrap:wrap;">
             ${(board.swap_targets || []).map(sw => `
               <button type="button" class="btn-sm sec" onclick="actPveCardBattle('${esc(actUrl)}', { type:'swap', slot_index:${sw.slot_index} })">
                 🔄 Đổi sang ${esc(sw.name_vi)}
               </button>`).join('')}
           </div>
           <button type="button" class="btn-rpg empower" onclick="actPveCardBattle('${esc(actUrl)}', { type:'auto_finish' })">⚡ Tự Động Đánh Hết Trận</button>
         </div>`
      : `<div class="combat-victory-banner ${(!isBoss && board.winner_side === 2) ? 'lost' : 'won'}" style="margin-top:10px;">
           <div class="cvb-title">${isBoss ? `🐉 KẾT THÚC 8 HIỆP — TỔNG ${fmtNum(board.total_damage_dealt)} SÁT THƯƠNG!` : (board.winner_side === 1 ? '🏆 CHINH PHỤC THÀNH CÔNG!' : '💀 THẤT BẠI!')}</div>
           <div class="cvb-sub">${esc(LIVE_PVE_SESSION?.finalMessage || 'Trận đấu đã hoàn tất!')}</div>
         </div>
         <div style="display:flex;justify-content:flex-end;margin-top:10px;">
           <button type="button" class="btn-rpg feed" onclick="closePveCardModal()">✅ Đóng &amp; Cập Nhật</button>
         </div>`;

    const intent = board.enemy_intent;
    const intentHtml = intent && !board.finished
      ? `<div style="font-size:11.5px;padding:6px 10px;border-radius:10px;background:rgba(239,68,68,0.14);border:1px solid rgba(239,68,68,0.35);color:#fecaca;margin:8px 0;">
           👁️ Dự báo đòn Boss/Địch: <b>${esc(intent.element_emoji || '')} ${esc(intent.skill_name || intent.label || '')}</b>
         </div>`
      : '';

    body.innerHTML = `
      <button class="close-btn" onclick="closePveCardModal()">✕</button>
      <div>
        <h2 style="font-family:var(--font-display);color:#fef0c7;margin:0 0 8px;padding-right:36px;">🃏 ${esc(modeLabel)}</h2>
        ${breakBarHtml}
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin:6px 0;">${renderSynergyPillsHtml(board.p1_synergies, false)}</div>
        <div class="pve-tcg-grid">
          <div>
            <div style="font-size:11.5px;font-weight:800;color:#6ee7b7;margin-bottom:5px;">🛡️ ${esc(board.p1_name)}</div>
            ${renderUnitRow(board.p1_team || [], board.p1_active, false)}
          </div>
          <div>
            <div style="font-size:11.5px;font-weight:800;color:#fca5a5;margin-bottom:5px;">⚔️ ${esc(board.p2_name)}</div>
            ${renderUnitRow(board.p2_team || [], board.p2_active, true)}
          </div>
        </div>
        ${intentHtml}
        ${handHtml}
        <div class="replay-log-box" style="max-height:110px;margin-top:10px;">
          ${(board.logs || []).map(l => `<div>${esc(l)}</div>`).join('')}
        </div>
      </div>`;

    LIVE_PVE_SESSION = {
      sessionId: board.session_id,
      modeLabel,
      actUrl,
      onFinishRefresh,
      finalMessage: LIVE_PVE_SESSION?.finalMessage || '',
      finished: Boolean(board.finished),
    };
  }
  window.openPveCardModal = renderPveCardModal;

  window.closePveCardModal = function () {
    const cb = LIVE_PVE_SESSION && LIVE_PVE_SESSION.onFinishRefresh;
    LIVE_PVE_SESSION = null;
    closeModal();
    if (typeof cb === 'function') cb();
  };

  window.actPveCardBattle = async function (actUrl, payload) {
    if (!LIVE_PVE_SESSION) return;
    const res = await apiJson(actUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: LIVE_PVE_SESSION.sessionId, ...payload }),
    });
    if (!res.ok) { toast(res.error || 'Hành động thất bại', false); return; }
    if (res.message) {
      LIVE_PVE_SESSION.finalMessage = res.message;
      toast(res.message, true);
    }
    renderPveCardModal(res.board, LIVE_PVE_SESSION.modeLabel, actUrl, LIVE_PVE_SESSION.onFinishRefresh);
  };

  window.startBossCardBattlePortal = async function () {
    const res = await apiJson('/api/portal/me/boss/card_battle/start', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể mở bàn đấu Boss!', false); return; }
    LIVE_PVE_SESSION = { finalMessage: '' };
    renderPveCardModal(res.board, 'Đấu Thẻ Bài Boss Thế Giới (Phá Giáp x2.2)', '/api/portal/me/boss/card_battle/act', async () => {
      if (typeof loadPortalCombat === 'function') await loadPortalCombat();
      if (typeof loadMe === 'function') await loadMe();
    });
  };

  // ==================== 4. RESONANCE CRYSTAL (9 ANCHORS, 3 FREE, 20 GEM/SLOT) ====================

  let RESONANCE_CACHE = null;

  window.loadResonanceCrystalSubtab = async function () {
    const host = document.getElementById('resonance-crystal-root');
    if (!host) return;
    const data = await apiJson('/api/portal/me/resonance');
    if (!data.ok) {
      host.innerHTML = `<div class="live-card">⚠️ ${esc(data.error || 'Không thể tải Đài Cộng Hưởng')}</div>`;
      return;
    }
    RESONANCE_CACHE = data.resonance;
    renderResonanceCrystal(host, data.resonance);
  };

  function renderResonanceCrystal(host, rc) {
    const anchorsHtml = (rc.anchors || []).map((d, i) => `
      <div class="res-anchor-card" style="--rc-col:${esc(d.rarity_color)};">
        <span class="res-anchor-idx">#${i + 1}</span>
        <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}" class="${d.is_shiny ? 'shiny-img' : ''}">
        <div class="res-anchor-name" title="${esc(d.name_vi)}">${esc(d.name_vi)}</div>
        <div class="res-anchor-lv">Lv.${d.own_level}${d.stars ? ` • ${d.stars}★` : ''}</div>
      </div>`).join('');

    const slotsHtml = (rc.slots || []).map(sl => {
      if (sl.dragon) {
        const d = sl.dragon;
        return `
          <div class="res-slot-card filled" style="--rc-col:${esc(d.rarity_color)};">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <span class="hub-chip" style="font-size:10.5px;padding:1px 7px;">Ô #${sl.slot_index}${sl.is_free_slot ? ' (Free)' : ''}</span>
              <span style="font-size:11px;font-weight:900;color:#38bdf8;">✨ Lv.${d.own_level} → Lv.${d.effective_level}</span>
            </div>
            <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}">
            <div style="font-weight:900;font-size:13px;color:#fff;text-align:center;">${esc(d.name_vi)}</div>
            <button type="button" class="btn-sm sec" style="width:100%;margin-top:6px;" onclick="removeResonanceSlotPortal(${sl.slot_index}, this)">🔄 Gỡ (CD ${rc.cooldown_hours}h)</button>
          </div>`;
      }
      if (sl.cooldown_left_sec > 0) {
        const clearCost = rc.clear_cd_gem_cost || 20;
        return `
          <div class="res-slot-card cooldown">
            <div class="hub-chip" style="font-size:10.5px;padding:1px 7px;">Ô #${sl.slot_index}</div>
            <div style="font-size:28px;margin:10px 0 4px;">⏳</div>
            <div style="font-size:12px;color:#fbbf24;font-weight:800;" data-world-cd="${sl.cooldown_left_sec}">${fmtCountdown(sl.cooldown_left_sec)}</div>
            <div style="font-size:11px;color:#94a3b8;margin-top:2px;">Đang hồi năng lượng</div>
            <button type="button" class="btn-sm" style="margin-top:8px;width:100%;font-size:11px;" onclick="clearResonanceCooldownPortal(${sl.slot_index}, ${clearCost}, this)">⚡ Xóa Hồi (${clearCost} 💎)</button>
          </div>`;
      }
      return `
        <div class="res-slot-card empty" onclick="openResonancePickerModal(${sl.slot_index})">
          <div class="hub-chip" style="font-size:10.5px;padding:1px 7px;">Ô #${sl.slot_index}${sl.is_free_slot ? ' (Free)' : ''}</div>
          <div style="font-size:32px;color:#38bdf8;margin:12px 0 4px;">＋</div>
          <div style="font-size:12px;font-weight:800;color:#bae6fd;">Gắn Rồng Lên Lv.${rc.crystal_level}</div>
          <div style="font-size:10.5px;color:#94a3b8;margin-top:2px;">Miễn phí 100% Trái Cây</div>
        </div>`;
    }).join('');

    const unlockCard = rc.can_unlock_more
      ? `<div class="res-slot-card locked" onclick="unlockResonanceSlotPortal(this)">
           <div class="hub-chip" style="font-size:10.5px;padding:1px 7px;">Ô #${rc.unlocked_slots + 1}/${rc.max_slots}</div>
           <div style="font-size:28px;margin:12px 0 4px;">🔓</div>
           <div style="font-size:12.5px;font-weight:900;color:#fde047;">Mở Thêm Ô</div>
           <div style="font-size:11.5px;color:#7dd3fc;margin-top:3px;">${rc.next_slot_gem_cost} 💎 Gems</div>
         </div>`
      : '';

    host.innerHTML = `
      <div class="resonance-hero">
        <div class="resonance-orb">
          <div style="font-size:11px;letter-spacing:0.08em;color:#bae6fd;font-weight:800;">CẤP ĐÀI CỘNG HƯỞNG</div>
          <div style="font-family:var(--font-display);font-size:36px;font-weight:900;color:#fef08a;">Lv.${rc.crystal_level}</div>
          <div style="font-size:11px;color:#cbd5e1;">Theo con thấp nhất trong Top ${rc.anchor_count}</div>
        </div>
        <div style="flex:1;min-width:240px;">
          <h3 style="font-family:var(--font-display);color:#fef0c7;margin:0 0 6px;font-size:20px;">🔮 Đài Cộng Hưởng Cấp Độ (Chuẩn 3 Đội 9 Rồng)</h3>
          <p style="font-size:12.5px;color:#cbd5e1;line-height:1.5;margin:0;">
            Hệ thống tự động chọn <b>Top ${rc.anchor_count} Rồng Cấp Cao Nhất</b> làm Trụ Cột. Đặt <b>bất kỳ rồng nào (kể cả bậc C/R/VR/E)</b> vào Ô Cộng Hưởng sẽ <b>phá vỡ giới hạn cấp độ hiếm</b> và nhận thẳng <b>Lv.${rc.crystal_level}</b> trong mọi trận chiến (PvP Bo3, Boss, Vực Thẳm, Chính Tuyến)!
            <br><span style="color:#7dd3fc;">• Mặc định ${rc.free_slots} ô miễn phí • Mở thêm ô: <b>${rc.next_slot_gem_cost} 💎</b> • Trần nuôi thường: <b>C(20) • R(25) • VR(30) • E(35) • L(40→50) • M(45→55) • H(50→60)</b> (nuôi 9 Trụ Cột bậc cao để kéo cả đàn lên Lv.60!).</span>
          </p>
        </div>
      </div>

      <div class="live-card" style="margin-bottom:14px;">
        <h3 style="color:#fde047;margin:0 0 10px;font-size:15px;">🏛️ Top ${rc.anchor_count} Rồng Trụ Cột (Quyết định cấp Đài Lv.${rc.crystal_level})</h3>
        <div class="res-anchor-grid">${anchorsHtml || '<div style="color:#94a3b8;">Chưa có rồng nào.</div>'}</div>
      </div>

      <div class="live-card">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
          <h3 style="color:#7dd3fc;margin:0;font-size:15px;">✨ Ô Cộng Hưởng (${rc.unlocked_slots}/${rc.max_slots} ô đã mở)</h3>
          <span style="font-size:11.5px;color:#94a3b8;">Gỡ rồng khỏi ô có thời gian hồi ${rc.cooldown_hours} giờ</span>
        </div>
        <div class="res-slots-grid">${slotsHtml}${unlockCard}</div>
      </div>`;
  }

  window.openResonancePickerModal = function (slotIndex) {
    if (!RESONANCE_CACHE) return;
    const cands = RESONANCE_CACHE.candidates || [];
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    const items = cands.length
      ? cands.map(d => `
          <button type="button" class="res-pick-card" style="--rc-col:${esc(d.rarity_color)};"
                  onclick="assignResonanceSlotPortal(${slotIndex}, '${esc(d.dragon_uid)}', this)">
            <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}">
            <div style="font-weight:900;font-size:12.5px;color:#fff;">${esc(d.name_vi)}</div>
            <div style="font-size:11px;color:#38bdf8;">Lv.${d.own_level} → <b>Lv.${RESONANCE_CACHE.crystal_level}</b> ${RESONANCE_CACHE.crystal_level > (d.level_cap || 40) ? '<span style="color:#fde047;">⚡Vượt trần!</span>' : ''}</div>
          </button>`).join('')
      : `<div style="color:#94a3b8;padding:18px;text-align:center;">Tất cả rồng khác của bạn đều đã đạt ≥ Lv.${RESONANCE_CACHE.crystal_level} hoặc đã thuộc Top 9 Trụ Cột!</div>`;
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <h2 style="font-family:var(--font-display);color:#fef0c7;margin:0 0 10px;">🔮 Chọn Rồng Đặt Vào Ô Cộng Hưởng #${slotIndex}</h2>
        <div class="res-pick-grid">${items}</div>
      </div>`;
    bg.classList.add('open');
  };

  window.assignResonanceSlotPortal = async function (slotIndex, dragonUid, btn) {
    const res = await apiJson('/api/portal/me/resonance/assign', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot_index: slotIndex, dragon_uid: dragonUid }),
    });
    if (!res.ok) { toast(res.error || 'Không thể gắn rồng', false); return; }
    burst(btn, '✨', 14);
    toast(res.message, true);
    closeModal();
    await loadResonanceCrystalSubtab();
  };

  window.removeResonanceSlotPortal = async function (slotIndex, btn) {
    if (!confirm(`Gỡ rồng khỏi Ô #${slotIndex}? Ô này sẽ cần 6 giờ hồi năng lượng trước khi gắn rồng mới!`)) return;
    const res = await apiJson('/api/portal/me/resonance/remove', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot_index: slotIndex }),
    });
    if (!res.ok) { toast(res.error || 'Không thể gỡ rồng', false); return; }
    toast(res.message, true);
    await loadResonanceCrystalSubtab();
  };

  window.unlockResonanceSlotPortal = async function (btn) {
    const cost = RESONANCE_CACHE?.next_slot_gem_cost || 50;
    if (!confirm(`Mở khóa thêm 1 Ô Đài Cộng Hưởng với ${cost} 💎 Gems?`)) return;
    const res = await apiJson('/api/portal/me/resonance/unlock', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Chưa đủ Gems!', false); return; }
    burst(btn, '🔮', 18);
    toast(res.message, true);
    await Promise.all([loadResonanceCrystalSubtab(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.clearResonanceCooldownPortal = async function (slotIndex, gemCost, btn) {
    if (!confirm(`Dùng ${gemCost} 💎 để xóa ngay hồi chiêu 6 giờ của Ô Cộng Hưởng #${slotIndex}?`)) return;
    const res = await apiJson('/api/portal/me/resonance/clear_cooldown', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ slot_index: slotIndex }),
    });
    if (!res.ok) { toast(res.error || 'Không thể xóa hồi chiêu!', false); return; }
    burst(btn, '⚡', 14);
    toast(res.message, true);
    await Promise.all([loadResonanceCrystalSubtab(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  // ==================== 5. TAVERN BOUNTY QUESTS (3★–7★) ====================

  let TAVERN_CACHE = null;
  let TAVERN_PICK_SELECTED = [];

  window.loadTavernSubtab = async function () {
    const host = document.getElementById('tavern-subtab-root');
    if (!host) return;
    const data = await apiJson('/api/portal/me/tavern');
    if (!data.ok) {
      host.innerHTML = `<div class="live-card">⚠️ ${esc(data.error || 'Không thể tải Quán Rượu')}</div>`;
      return;
    }
    TAVERN_CACHE = data.tavern;
    renderTavernView(host, data.tavern);
  };

  function renderTavernView(host, tv) {
    const cardsHtml = (tv.bounties || []).map(b => {
      const rw = b.reward || {};
      const starTxt = '★'.repeat(b.stars);
      const starCol = b.stars >= 7 ? '#ef4444' : (b.stars >= 6 ? '#c084fc' : (b.stars >= 5 ? '#f59e0b' : (b.stars >= 4 ? '#38bdf8' : '#34d399')));
      const lootParts = [`+${fmtNum(rw.gold)}🪙`, `+${fmtNum(rw.food)}🍖`];
      if (rw.arena_coins > 0) lootParts.push(`+${rw.arena_coins}🏅`);
      if (rw.gems > 0) lootParts.push(`+${rw.gems}💎`);
      if (rw.joker_qty > 0) lootParts.push(`+${rw.joker_qty}🃏(${rw.joker_rarity})`);

      let actionHtml = '';
      if (b.status === 'OPEN') {
        actionHtml = `<button type="button" class="btn-rpg empower" style="width:100%;" onclick="openTavernDispatchModal('${esc(b.bounty_id)}')">📜 Cử ${b.req_count} Rồng (${b.duration_hours}h)</button>`;
      } else if (b.status === 'RUNNING') {
        actionHtml = b.ready_to_claim
          ? `<button type="button" class="btn-rpg feed" style="width:100%;" onclick="claimTavernBountyPortal('${esc(b.bounty_id)}', this)">🎁 Nhận Thưởng Ngay!</button>`
          : `<div class="tavern-running-pill">⏳ Đang làm nhiệm vụ: <b data-social-cd="${b.remaining_sec}">${fmtCountdown(b.remaining_sec)}</b></div>`;
      } else {
        actionHtml = `<div class="tavern-claimed-pill">✅ Đã Hoàn Thành</div>`;
      }

      return `
        <div class="tavern-card status-${esc(b.status.toLowerCase())}" style="--tav-col:${starCol};">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <span style="color:${starCol};font-weight:900;letter-spacing:1px;font-size:14px;">${starTxt}</span>
            <span class="hub-chip" style="font-size:10.5px;padding:1px 7px;">⏱️ ${b.duration_hours} giờ</span>
          </div>
          <div style="font-family:var(--font-display);font-size:16px;color:#fef0c7;font-weight:700;margin:6px 0 4px;">${esc(b.title_vi)}</div>
          <div style="display:flex;gap:5px;flex-wrap:wrap;margin-bottom:8px;">
            <span class="hub-chip" style="font-size:11px;padding:2px 7px;">🐉 Cần ${b.req_count} rồng ≥ ${esc(b.req_min_rarity)}</span>
            ${b.req_element ? `<span class="el-mini" style="background:${esc(b.req_element.color)};">${esc(b.req_element.emoji)} Có hệ ${esc(b.req_element.name_vi)}</span>` : ''}
          </div>
          <div style="font-size:12px;color:#fde047;font-weight:800;margin-bottom:10px;padding:7px 9px;border-radius:10px;background:rgba(9,13,28,0.72);">
            🎁 ${lootParts.join(' • ')}
          </div>
          ${actionHtml}
        </div>`;
    }).join('');

    const refreshLabel = tv.refreshes_left <= 0
      ? `Hết lượt làm mới (${tv.refreshes_used}/${tv.max_refreshes})`
      : (tv.next_refresh_cost_gems === 0 ? `🎲 Làm Mới Miễn Phí (${tv.refreshes_left}/${tv.max_refreshes})` : `🎲 Làm Mới (${tv.next_refresh_cost_gems} 💎 • còn ${tv.refreshes_left})`);

    host.innerHTML = `
      <div class="live-card" style="margin-bottom:14px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
          <div>
            <h2 style="font-family:var(--font-display);color:#fef0c7;margin:0;">🍺 Quán Rượu Ủy Thác Hằng Ngày (3★ – 7★)</h2>
            <div style="font-size:12.5px;color:#cbd5e1;margin-top:4px;">Tận dụng đàn rồng rảnh đi nhận hợp đồng kiếm Vàng, Trái Cây &amp; Mảnh Joker! Rồng đang ủy thác được khóa an toàn cho đến khi hoàn thành.</div>
          </div>
          <button type="button" class="btn-rpg ${tv.refreshes_left > 0 ? 'empower' : ''}" ${tv.refreshes_left <= 0 ? 'disabled' : ''} onclick="refreshTavernPortal(this)">${refreshLabel}</button>
        </div>
      </div>
      <div class="tavern-grid">${cardsHtml}</div>`;
  }

  window.refreshTavernPortal = async function (btn) {
    const res = await apiJson('/api/portal/me/tavern/refresh', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Làm mới thất bại', false); return; }
    burst(btn, '🎲', 14);
    toast(res.message, true);
    await Promise.all([loadTavernSubtab(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.openTavernDispatchModal = function (bountyId) {
    if (!TAVERN_CACHE) return;
    const b = (TAVERN_CACHE.bounties || []).find(x => x.bounty_id === bountyId);
    if (!b) return;
    const rarOrd = { C: 1, R: 2, VR: 3, E: 4, L: 5, M: 6, H: 7 };
    const minOrd = rarOrd[b.req_min_rarity] || 1;
    const eligible = (TAVERN_CACHE.idle_dragons || []).filter(d => (d.rarity_order || 1) >= minOrd);
    TAVERN_PICK_SELECTED = [];

    // Auto-preselect valid dragons so 1-click dispatch is super smooth!
    if (b.req_element) {
      const elMatch = eligible.find(d => (d.elements || []).includes(b.req_element.code));
      if (elMatch) TAVERN_PICK_SELECTED.push(elMatch.dragon_uid);
    }
    for (const d of eligible) {
      if (TAVERN_PICK_SELECTED.length >= b.req_count) break;
      if (!TAVERN_PICK_SELECTED.includes(d.dragon_uid)) TAVERN_PICK_SELECTED.push(d.dragon_uid);
    }

    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';

    window._renderTavernPicker = function () {
      const chips = eligible.length
        ? eligible.map(d => {
            const sel = TAVERN_PICK_SELECTED.includes(d.dragon_uid);
            const hasReqEl = b.req_element && (d.elements || []).includes(b.req_element.code);
            return `
              <button type="button" class="tav-pick-chip ${sel ? 'selected' : ''}" style="--rc-col:${esc(d.rarity_color)};"
                      onclick="toggleTavernDragonPick('${esc(d.dragon_uid)}', ${b.req_count})">
                <div style="font-weight:900;font-size:12px;color:#fff;">${sel ? '✅ ' : ''}${esc(d.name_vi)}</div>
                <div style="font-size:10.5px;color:#cbd5e1;">${esc(d.rarity)} • Lv.${d.level}${hasReqEl ? ` • ${esc(b.req_element.emoji)}` : ''}</div>
              </button>`;
          }).join('')
        : `<div style="color:#f87171;padding:14px;">Bạn không có rồng rảnh (IDLE) nào đạt bậc ≥ ${esc(b.req_min_rarity)}!</div>`;

      body.innerHTML = `
        <button class="close-btn" onclick="closeModal()">✕</button>
        <div>
          <h2 style="font-family:var(--font-display);color:#fef0c7;margin:0 0 6px;">📜 Cử Rồng: ${'★'.repeat(b.stars)} ${esc(b.title_vi)}</h2>
          <div style="font-size:12.5px;color:#cbd5e1;margin-bottom:12px;">
            Chọn đúng <b>${b.req_count} rồng</b> bậc ≥ <b>${esc(b.req_min_rarity)}</b>${b.req_element ? ` (có ít nhất 1 rồng hệ <b>${esc(b.req_element.emoji)} ${esc(b.req_element.name_vi)}</b>)` : ''} • Đang chọn: <b style="color:#fde047;">${TAVERN_PICK_SELECTED.length}/${b.req_count}</b>
          </div>
          <div class="tav-pick-grid">${chips}</div>
          <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:14px;">
            <button type="button" class="btn-sm sec" onclick="closeModal()">Hủy</button>
            <button type="button" class="btn-rpg feed" ${TAVERN_PICK_SELECTED.length === b.req_count ? '' : 'disabled'}
                    onclick="confirmStartTavernBounty('${esc(b.bounty_id)}', this)">🚀 Xuất Phát Ngay!</button>
          </div>
        </div>`;
    };
    window._renderTavernPicker();
    bg.classList.add('open');
  };

  window.toggleTavernDragonPick = function (uid, maxCount) {
    const idx = TAVERN_PICK_SELECTED.indexOf(uid);
    if (idx !== -1) TAVERN_PICK_SELECTED.splice(idx, 1);
    else if (TAVERN_PICK_SELECTED.length < maxCount) TAVERN_PICK_SELECTED.push(uid);
    if (typeof window._renderTavernPicker === 'function') window._renderTavernPicker();
  };

  window.confirmStartTavernBounty = async function (bountyId, btn) {
    const res = await apiJson('/api/portal/me/tavern/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bounty_id: bountyId, dragon_uids: TAVERN_PICK_SELECTED }),
    });
    if (!res.ok) { toast(res.error || 'Không thể bắt đầu ủy thác', false); return; }
    burst(btn, '📜', 14);
    toast(res.message, true);
    closeModal();
    await loadTavernSubtab();
  };

  window.claimTavernBountyPortal = async function (bountyId, btn) {
    const res = await apiJson('/api/portal/me/tavern/claim', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bounty_id: bountyId }),
    });
    if (!res.ok) { toast(res.error || 'Chưa thể nhận thưởng', false); return; }
    burst(btn, '🎁', 18);
    toast(res.message, true);
    await Promise.all([loadTavernSubtab(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  // ==================== 6. ETERNAL ABYSS TOWER (VỰC THẲM VÔ TẬN) ====================

  window.loadAbyssSubtab = async function () {
    const host = document.getElementById('abyss-subtab-root');
    if (!host) return;
    const data = await apiJson('/api/portal/me/abyss');
    if (!data.ok) {
      host.innerHTML = `<div class="live-card">⚠️ ${esc(data.error || 'Không thể tải Vực Thẳm Vô Tận')}</div>`;
      return;
    }
    renderAbyssView(host, data.abyss);
  };

  function renderAbyssView(host, ab) {
    const spec = ab.next_floor_spec;
    const rw = spec ? spec.first_clear_reward : null;
    const wk = ab.weekly_reward || {};
    const lbRows = (ab.leaderboard || []).map(r => `
      <tr><td><b>#${r.rank}</b></td><td><button type="button" class="player-link-btn" onclick="openPlayerProfile('${r.user_id}')">${esc(r.username)}</button></td><td style="color:#fde047;font-weight:900;">Tầng #${r.highest_floor}</td></tr>`).join('');

    const enemyHtml = spec
      ? (spec.enemies || []).map(e => `
          <div class="abyss-enemy-card" style="--ab-col:${esc(e.rarity_color)};">
            <img src="${esc(e.sprite)}" alt="${esc(e.name_vi)}">
            <div style="font-weight:900;font-size:12.5px;color:#fff;text-align:center;">${esc(e.name_vi)}</div>
            <div style="font-size:11px;color:#fde047;">Lv.${e.level}${e.stars ? ` • ${e.stars}★` : ''}</div>
            <div style="font-size:10.5px;color:#94a3b8;">❤️ ${fmtNum(e.hp_preview)} • ⚔️ ${fmtNum(e.atk_preview)}</div>
          </div>`).join('')
      : '';

    const fcParts = rw ? [`+${fmtNum(rw.gold)}🪙`, `+${fmtNum(rw.food)}🍖`, `+${rw.arena_coins}🏅`] : [];
    if (rw && rw.gems > 0) fcParts.push(`+${rw.gems}💎`);
    if (rw && rw.joker_qty > 0) fcParts.push(`+${rw.joker_qty}🃏(${rw.joker_rarity})`);

    host.innerHTML = `
      <div class="wg-stage-scene" style="margin-bottom:16px;">
        <div class="wg-stage-bg" style="background-image:url('/static/img/world/island_eclipse.webp');"></div>
        <div class="wg-stage-scrim"></div>
        <div class="wg-stage-inner">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
            <div>
              <div style="font-size:11px;font-weight:800;letter-spacing:0.1em;color:#c084fc;text-transform:uppercase;">LEO THÁP TUYẾN TÍNH • CHỐNG FARM LẠI TẦNG CŨ</div>
              <h2 style="font-family:var(--font-display);font-size:26px;color:#fef0c7;margin:2px 0 0;">🗼 Vực Thẳm Vô Tận — Kỷ Lục: Tầng #${ab.highest_floor}</h2>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
              <span class="hub-chip" title="${esc(ab.reset_info_vi || 'Tự hồi đầy lúc 00:00 hằng ngày')}">⚡ Lượt hôm nay: <b>${ab.attempts_left}/${ab.attempts_max}</b></span>
              ${ab.can_refill ? `<button type="button" class="wg-cta-glass" style="padding:5px 12px;font-size:12px;" onclick="refillAbyssPortal(this)">💎 Hồi Đầy ${ab.attempts_max}/${ab.attempts_max} (${ab.refill_gems || 25} 💎)</button>` : ''}
              <span class="hub-chip" style="color:#fde047;">🎯 Đích kế tiếp: <b>Tầng #${ab.next_floor}</b></span>
            </div>
          </div>
          <div style="font-size:11.5px;color:#94a3b8;margin-top:4px;">🕛 ${esc(ab.reset_info_vi || 'Tự hồi đầy 5/5 lượt vào 00:00 hằng ngày (UTC+7)')} • Có thể dùng ${ab.refill_gems || 25} 💎 để hồi đầy thể lực ngay.</div>

          ${spec ? `
            <div class="abyss-floor-box ${spec.is_boss ? 'boss-floor' : ''}">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;">
                <div style="font-weight:900;font-size:16px;color:${spec.is_boss ? '#fca5a5' : '#fef0c7'};">${esc(spec.title_vi)}</div>
                <div style="font-size:12px;color:#fde047;font-weight:800;">🎁 Quà Vượt Lần Đầu: ${fcParts.join(' • ')}</div>
              </div>
              <div class="abyss-enemy-grid">${enemyHtml}</div>
              <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:14px;justify-content:center;">
                <button type="button" class="btn-tcg-duel" ${ab.can_climb ? '' : 'disabled'} onclick="startAbyssCardBattlePortal(${spec.floor_no})">🃏 Đấu Thẻ Bài Tầng #${spec.floor_no}</button>
                <button type="button" class="btn-rpg empower" ${ab.can_climb ? '' : 'disabled'} onclick="fightAbyssAutoPortal(${spec.floor_no}, this)">⚡ Đánh Nhanh Tầng #${spec.floor_no}</button>
              </div>
            </div>
          ` : `<div class="live-card" style="margin-top:12px;text-align:center;">🏆 Bạn đã chinh phục tối đa Tầng #${ab.max_floor}!</div>`}
        </div>
      </div>

      <div class="live-grid">
        <div class="live-card">
          <h3 style="color:#fde047;margin:0 0 8px;">🎁 Rương Tổng Kết Tuần (${esc(ab.week_id)})</h3>
          <p style="font-size:12.5px;color:#cbd5e1;margin:0 0 10px;">Thưởng tính theo Tầng cao nhất hiện tại (<b>Tầng #${ab.highest_floor}</b>) • Nhận 1 lần/tuần:</p>
          <div style="font-size:13px;color:#7dd3fc;font-weight:800;margin-bottom:12px;">
            ${ab.highest_floor > 0 ? `+${fmtNum(wk.gold)}🪙 • +${fmtNum(wk.food)}🍖 • +${wk.arena_coins}🏅${wk.joker_qty > 0 ? ` • +${wk.joker_qty}🃏(${wk.joker_rarity})` : ''}` : 'Hãy vượt Tầng #1 để mở khóa rương tuần!'}
          </div>
          ${ab.weekly_claimed
            ? `<span class="hub-chip" style="color:#34d399;">✅ Đã nhận rương tuần này</span>`
            : `<button type="button" class="btn-rpg feed" ${ab.can_claim_weekly ? '' : 'disabled'} onclick="claimAbyssWeeklyPortal(this)">🎁 Nhận Rương Tuần</button>`}
        </div>
        <div class="live-card">
          <h3 style="color:#c084fc;margin:0 0 8px;">🏆 Bảng Xếp Hạng Vực Thẳm Vô Tận</h3>
          ${lbRows ? `<table><thead><tr><th>#</th><th>Người Chơi</th><th>Tầng Cao Nhất</th></tr></thead><tbody>${lbRows}</tbody></table>` : '<p style="color:#94a3b8;font-size:13px;">Chưa có người chơi nào vượt Tầng #1.</p>'}
        </div>
      </div>`;
  }

  window.fightAbyssAutoPortal = async function (floorNo, btn) {
    const res = await apiJson('/api/portal/me/abyss/fight', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ floor_no: floorNo }),
    });
    if (!res.ok) { toast(res.error || 'Leo tầng thất bại', false); return; }
    burst(btn, res.won ? '🏆' : '💀', 16);
    toast(res.message, res.won);
    if (res.replay && typeof openBattleReplayModal === 'function') {
      openBattleReplayModal(res.replay, `Vực Thẳm Tầng #${floorNo}`, res.message);
    }
    await Promise.all([loadAbyssSubtab(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.startAbyssCardBattlePortal = async function (floorNo) {
    const res = await apiJson('/api/portal/me/abyss/card_battle/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ floor_no: floorNo }),
    });
    if (!res.ok) { toast(res.error || 'Không thể mở bàn đấu Vực Thẳm!', false); return; }
    LIVE_PVE_SESSION = { finalMessage: '' };
    renderPveCardModal(res.board, `Vực Thẳm Vô Tận — Tầng #${floorNo}`, '/api/portal/me/abyss/card_battle/act', async () => {
      await loadAbyssSubtab();
      if (typeof loadMe === 'function') await loadMe();
    });
  };

  window.refillAbyssPortal = async function (btn) {
    const res = await apiJson('/api/portal/me/abyss/refill', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể hồi thể lực Vực Thẳm', false); return; }
    burst(btn, '⚡', 16);
    toast(res.message, true);
    await Promise.all([loadAbyssSubtab(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.claimAbyssWeeklyPortal = async function (btn) {
    const res = await apiJson('/api/portal/me/abyss/claim_weekly', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Chưa thể nhận rương tuần', false); return; }
    burst(btn, '🎁', 18);
    toast(res.message, true);
    await Promise.all([loadAbyssSubtab(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.DragonBigUpdate = {
    evaluateSquadSynergiesClient,
    renderSynergyPillsHtml,
    renderEloWarBannerHtml,
    renderBossMilestonesHtml,
  };
})();
