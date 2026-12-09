/* Guild Expansion Hub: Treasury & Donations, 6 Guild Skills, 3 Contested Mines, Tiered Guild Guardian Boss, Guild Shop & Logs */
(function () {
  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson } = window.DRFX;

  let GUILD_DATA = null;
  let GUILD_TAB = 'treasury'; // treasury | mines | boss | skills | shop

  window.setGuildExpTab = function (tab) {
    GUILD_TAB = tab;
    renderGuildExpansion();
  };

  window.loadGuildExpansionHub = async function loadGuildExpansionHub() {
    const root = document.getElementById('guild-expansion-root');
    if (!root) return;
    const res = await apiJson('/api/portal/me/guild_expansion');
    if (!res.ok) {
      root.innerHTML = `<div class="live-card" style="color:#fca5a5;">⚠️ ${esc(res.error || 'Không thể tải dữ liệu Bang Hội Mở Rộng.')}</div>`;
      return;
    }
    GUILD_DATA = res;
    renderGuildExpansion();
  };

  function fmtTimeShort(ts) {
    if (!ts) return '';
    const d = new Date(Number(ts) * 1000);
    return d.toLocaleString('vi-VN', { hour: '2-digit', minute: '2-digit', day: '2-digit', month: '2-digit' });
  }

  function renderGuildExpansion() {
    const root = document.getElementById('guild-expansion-root');
    if (!root || !GUILD_DATA) return;
    const tech = GUILD_DATA.tech;
    const mines = GUILD_DATA.mines;
    const boss = GUILD_DATA.boss;

    if (!tech.alliance_id) {
      root.innerHTML = `
        <div class="live-card" style="margin-top:14px;border-color:rgba(250,204,21,0.35);">
          <h3 style="color:#fde047;margin:0 0 6px;">🛡️ Gia Nhập Bang Hội Để Mở Khóa 5 Trụ Cột Bang Hội Mới!</h3>
          <p style="font-size:13px;color:#cbd5e1;margin:0;">
            Sau khi gia nhập <b>🔥 Hỏa Diệm Hội</b> hoặc <b>❄️ Băng Nguyệt Hội</b>, bạn sẽ mở khóa:
            <b>🏛️ Cống Hiến &amp; Quỹ Bang</b>, <b>⛏️ 3 Mỏ Khoáng Tranh Chấp</b>, <b>🐉 Thần Thú Bang Hội (Tier 1–20)</b>,
            <b>⚡ 6 Kỹ Năng Bang (ATK/HP/DEF/SPD)</b> và <b>🛒 Tiệm Bang Hội</b>!
          </p>
        </div>`;
      return;
    }

    const roleLabels = { leader: '👑 Bang Chủ', co_leader: '⚔️ Bang Phó', elder: '🛡️ Trưởng Lão', member: '🐉 Thành Viên' };
    const roleTag = roleLabels[tech.role] || '🐉 Thành Viên';
    const ownedCount = (mines.mines || []).filter(m => m.is_owned_by_my_guild).length;
    const xpPct = tech.next_level_xp
      ? Math.min(100, Math.round((tech.guild_xp / Math.max(1, tech.next_level_xp)) * 100))
      : 100;

    const headerBar = `
      <div class="live-card" style="margin-top:14px;margin-bottom:14px;border-color:rgba(250,204,21,0.38);background:linear-gradient(145deg,rgba(24,30,60,0.92),rgba(13,18,38,0.95));">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
          <div>
            <div style="font-size:11px;font-weight:800;letter-spacing:0.1em;text-transform:uppercase;color:#f6d58e;">
              Đại Bản Doanh Bang Hội • ${esc(roleTag)}
            </div>
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:4px;">
              <span style="font-size:20px;font-weight:900;color:#fef0c7;">⭐ Bang Cấp ${tech.guild_level}/10</span>
              <span class="hub-chip">🏛️ Quỹ Bang: <b style="color:#fde047;">${fmtNum(tech.guild_fund)}</b></span>
              <span class="hub-chip">🏅 Xu Bang: <b style="color:#38bdf8;">${fmtNum(tech.my_guild_coins)}</b></span>
              <span class="hub-chip">⚡ NL Thần Thú: <b style="color:#f97316;">${fmtNum(tech.boss_energy)}/${boss.energy_required || 500}</b></span>
              ${tech.boss_aura_active ? `<span class="hub-chip" style="border-color:#34d399;color:#6ee7b7;">✨ Hào Quang +10% Mỏ (<b data-social-cd="${tech.boss_aura_remaining_sec}">${fmtCountdown(tech.boss_aura_remaining_sec)}</b>)</span>` : ''}
            </div>
          </div>
          <button class="btn-sm sec" onclick="loadGuildExpansionHub()">🔄 Làm Mới Bang</button>
        </div>
        <div style="margin-top:10px;">
          <div style="display:flex;justify-content:space-between;font-size:11.5px;color:#94a3b8;margin-bottom:4px;">
            <span>Kinh nghiệm Bang (Mở trần Kỹ Năng Bang Lv.${tech.guild_level})</span>
            <b>${fmtNum(tech.guild_xp)}${tech.next_level_xp ? ` / ${fmtNum(tech.next_level_xp)} XP` : ' XP (MAX LV.10)'}</b>
          </div>
          <div class="cap-bar"><div class="cap-fill" style="width:${xpPct}%;background:linear-gradient(90deg,#f59e0b,#fde047);"></div></div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:12px;">
          <button class="island-pill ${GUILD_TAB === 'treasury' ? 'active' : ''}" onclick="setGuildExpTab('treasury')">🏛️ Cống Hiến (${tech.donations_left}/${tech.donations_limit})</button>
          <button class="island-pill ${GUILD_TAB === 'mines' ? 'active' : ''}" onclick="setGuildExpTab('mines')">⛏️ Mỏ Khoáng (${ownedCount}/3${mines.can_claim_any ? ' • 🎁' : ''})</button>
          <button class="island-pill ${GUILD_TAB === 'boss' ? 'active' : ''}" onclick="setGuildExpTab('boss')">🐉 Thần Thú Bang (Tầng ${boss.tier || 1}${boss.status === 'ACTIVE' ? ' • 🔥' : (boss.can_claim ? ' • 🎁' : '')})</button>
          <button class="island-pill ${GUILD_TAB === 'skills' ? 'active' : ''}" onclick="setGuildExpTab('skills')">⚡ Kỹ Năng Bang (6)</button>
          <button class="island-pill ${GUILD_TAB === 'shop' ? 'active' : ''}" onclick="setGuildExpTab('shop')">🛒 Tiệm Bang &amp; Chiến Báo</button>
        </div>
      </div>`;

    let bodyHtml = '';

    if (GUILD_TAB === 'treasury') {
      const donCards = (tech.donation_options || []).map(opt => `
        <div class="live-card" style="border-color:rgba(250,204,21,0.22);">
          <h3 style="margin:0 0 6px;color:#fef0c7;">${esc(opt.emoji)} ${esc(opt.name_vi)}</h3>
          <div style="font-size:13px;color:#cbd5e1;margin-bottom:8px;">
            Chi phí: <b style="color:#fde047;">${fmtNum(opt.cost)} ${opt.currency === 'gold' ? '🪙 Vàng' : '🍖 Trái Cây'}</b>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;font-size:12px;margin-bottom:12px;">
            <span class="hub-chip">+${opt.fund_gain} Quỹ Bang</span>
            <span class="hub-chip">+${opt.coins_gain} Xu Bang</span>
            <span class="hub-chip">+${opt.xp_gain} XP Bang</span>
            <span class="hub-chip">+${opt.boss_energy_gain} NL Thần Thú</span>
          </div>
          <button class="btn-rpg ${opt.currency === 'gold' ? 'empower' : 'feed'}" style="width:100%;"
                  ${opt.can_afford ? '' : 'disabled'}
                  onclick="donateGuildPortal('${esc(opt.currency)}', this)">
            ${tech.donations_left <= 0 ? '✅ Hết lượt hôm nay' : `${esc(opt.emoji)} Cống Hiến Ngay (${tech.donations_left}/${tech.donations_limit})`}
          </button>
        </div>`).join('');

      const b = tech.bonuses || {};
      const activeBuffsHtml = `
        <div class="live-card" style="margin-bottom:14px;">
          <h3 style="margin:0 0 8px;color:#7dd3fc;">✨ Buff Kỹ Năng Bang Đang Kích Hoạt Cho Toàn Thành Viên</h3>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <span class="hub-chip">⚔️ ATK: <b>+${(Number(b.atk_pct || 0) * 100).toFixed(1)}%</b></span>
            <span class="hub-chip">❤️ HP: <b>+${(Number(b.hp_pct || 0) * 100).toFixed(1)}%</b></span>
            <span class="hub-chip">🛡️ DEF Giảm ST: <b>-${(Number(b.def_pct || 0) * 100).toFixed(1)}%</b></span>
            <span class="hub-chip">⚡ SPD: <b>+${b.spd_flat || 0}</b></span>
            <span class="hub-chip">🎯 CRIT / Boss: <b>+${(Number(b.crit_add || 0) * 100).toFixed(1)}% / +${(Number(b.boss_dmg_pct || 0) * 100).toFixed(1)}%</b></span>
            <span class="hub-chip">💰 Mỏ / Đảo: <b>+${(Number(b.mine_bonus_pct || 0) * 100).toFixed(0)}% / +${(Number(b.harvest_bonus_pct || 0) * 100).toFixed(1)}%</b></span>
          </div>
        </div>`;

      const donorsRows = (tech.today_donors || []).length
        ? tech.today_donors.map((d, idx) => `
            <div style="display:flex;justify-content:space-between;padding:5px 0;border-bottom:1px solid rgba(255,255,255,0.06);font-size:13px;">
              <span>#${idx + 1} <b>${esc(d.username)}</b> (${d.cnt} lượt)</span>
              <b style="color:#fde047;">+${fmtNum(d.total_fund)} Quỹ Bang</b>
            </div>`).join('')
        : '<div style="font-size:12.5px;color:#94a3b8;">Hôm nay chưa có thành viên nào cống hiến — hãy mở hàng nhé!</div>';

      bodyHtml = `
        ${activeBuffsHtml}
        <div class="live-grid" style="margin-bottom:14px;">${donCards}</div>
        <div class="live-card">
          <h3 style="margin:0 0 8px;color:#fde047;">📊 Bảng Vàng Cống Hiến Hôm Nay (${esc(tech.day_key)})</h3>
          ${donorsRows}
        </div>`;
    } else if (GUILD_TAB === 'mines') {
      const claimBanner = `
        <div class="live-card" style="margin-bottom:14px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;border-color:${mines.can_claim_any ? '#fde047' : 'rgba(255,255,255,0.12)'};">
          <div>
            <h3 style="margin:0;color:#fef0c7;">⛏️ Bản Đồ 3 Mỏ Khoáng Tranh Chấp • Lượt Công Mỏ: <span style="color:#38bdf8;">${mines.attacks_left}/${mines.attacks_max}</span></h3>
            <div style="font-size:12.5px;color:#cbd5e1;margin-top:4px;">
              Chờ thu hoạch: <b style="color:#fde047;">+${fmtNum(mines.total_pending_gold)} 🪙</b> •
              <b style="color:#34d399;">+${fmtNum(mines.total_pending_food)} 🍖</b> •
              <b style="color:#c084fc;">+${fmtNum(mines.total_pending_fund)} Quỹ Bang</b>
              ${mines.econ_mine_bonus_pct > 0 ? ` • 💰 Kỹ năng Mỏ +${mines.econ_mine_bonus_pct}%` : ''}
              ${mines.aura_active ? ` • ✨ Hào Quang Thần Thú +${mines.aura_bonus_pct}%` : ''}
            </div>
            <div style="font-size:11.5px;color:#94a3b8;margin-top:3px;">
              Thể thức <b>Bo3 (3 Đội /doihinh)</b> • <b>Phối hợp 2 người đánh chiếm:</b> 1 người phá tối đa 1 chốt/mỏ (cần đồng đội hạ chốt còn lại!) • Chọn đích danh <b>Ô #1 / Ô #2</b> để <b>Đánh Tay TCG</b> hoặc <b>Đánh Nhanh</b> • Nếu Công thua, tướng thủ hồi full máu giữ chốt • Khiên <b>45 phút</b> sau khi chiếm.
            </div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            ${mines.my_garrison_mine_id ? `<button class="btn-sm sec" onclick="withdrawGuildMinePortal(this)">🚶 Rút Quân Thủ Mỏ</button>` : ''}
            <button class="btn-hub-master" ${mines.can_claim_any ? '' : 'disabled'} onclick="claimGuildMinesPortal(this)">
              🎁 Thu Hoạch Tất Cả Mỏ
            </button>
          </div>
        </div>`;

      const mineCards = (mines.mines || []).map(m => {
        const rateParts = [];
        if (m.gold_per_hour > 0) rateParts.push(`${fmtNum(m.gold_per_hour)} 🪙/giờ`);
        if (m.food_per_hour > 0) rateParts.push(`${fmtNum(m.food_per_hour)} 🍖/giờ`);
        if (m.fund_per_hour > 0) rateParts.push(`${fmtNum(m.fund_per_hour)} Quỹ/giờ`);

        const garHtml = (m.garrisons || []).length
          ? m.garrisons.map(g => `
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;padding:7px 9px;border-radius:10px;background:rgba(9,13,28,0.72);margin-top:6px;font-size:12px;">
                <div>
                  <span>🛡️ Ô #${g.slot_index}: <b>${esc(g.username)}</b> ${g.is_me ? '<span style="color:#34d399;">(Bạn)</span>' : ''}</span>
                  <span style="color:#fde047;font-weight:800;margin-left:6px;">⚔️ ${fmtNum(g.top3_cp)} LC</span>
                </div>
                ${!m.is_owned_by_my_guild && m.can_attack
                  ? `<div style="display:flex;gap:5px;flex-wrap:wrap;">
                       <button class="btn-sm" style="padding:4px 8px;font-size:11px;background:linear-gradient(90deg,#f59e0b,#eab308);color:#090d1a;" onclick="startGuildMineCardBattlePortal('${esc(m.mine_id)}', ${g.slot_index}, this)">🃏 Đánh Tay Ô #${g.slot_index}</button>
                       <button class="btn-sm sec" style="padding:4px 8px;font-size:11px;" onclick="attackGuildMinePortal('${esc(m.mine_id)}', ${g.slot_index}, this)">⚡ Nhanh</button>
                     </div>`
                  : ''}
              </div>`).join('')
          : `<div style="font-size:12px;color:#94a3b8;margin-top:6px;"><i>${m.owner_alliance_id ? '⚠️ Chưa có tướng thủ mỏ (dễ bị bang địch đánh úp!)' : '🏔️ Đang được Hộ Vệ Hoang Dã Bo3 canh giữ'}</i></div>`;

        let actionBtn = '';
        if (m.is_owned_by_my_guild) {
          actionBtn = m.is_me_defending
            ? `<button class="btn-sm sec" style="width:100%;" onclick="withdrawGuildMinePortal(this)">🛡️ Đang Thủ Mỏ (+20% sản lượng) • Bấm để Rút Quân</button>`
            : `<button class="btn-rpg feed" style="width:100%;" ${m.can_deploy ? '' : 'disabled'} onclick="deployGuildMinePortal('${esc(m.mine_id)}', this)">
                 ${mines.my_garrison_mine_id ? '⚖️ Bạn đã thủ mỏ khác (tối đa 1 mỏ)' : (m.garrisons.length >= m.max_garrison_slots ? '✅ Đã đủ 2/2 tướng thủ' : '🛡️ Đóng Quân Thủ Mỏ (+20% sản lượng)')}
               </button>`;
        } else if (m.shield_remaining_sec > 0) {
          actionBtn = `<button class="btn-rpg" style="width:100%;" disabled>🛡️ Đang có Khiên (<span data-social-cd="${m.shield_remaining_sec}">${fmtCountdown(m.shield_remaining_sec)}</span>)</button>`;
        } else if (m.blocked_by_coop) {
          actionBtn = `<div style="font-size:11.5px;color:#fdba74;text-align:center;padding:7px 9px;border-radius:10px;background:rgba(249,115,22,0.12);border:1px solid rgba(249,115,22,0.4);">🤝 Bạn vừa phá 1 chốt tại mỏ này — hãy gọi <b>1 đồng đội trong Bang</b> hạ chốt còn lại để chiếm mỏ!</div>`;
        } else if (mines.attacks_left <= 0) {
          actionBtn = `<button class="btn-rpg" style="width:100%;" disabled>⚔️ Hết lượt công mỏ hôm nay (${mines.attacks_max}/${mines.attacks_max})</button>`;
        } else if ((m.garrisons || []).length > 0) {
          actionBtn = `<div style="font-size:11.5px;color:#fde047;text-align:center;padding:6px 8px;border-radius:10px;background:rgba(250,204,21,0.08);border:1px dashed rgba(250,204,21,0.3);">👆 Chọn đích danh <b>🃏 Đánh Tay</b> hoặc <b>⚡ Nhanh Bo3</b> ở Ô Thủ Mỏ phía trên!</div>`;
        } else {
          actionBtn = `
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn-hub-master" style="flex:1;min-width:140px;" onclick="startGuildMineCardBattlePortal('${esc(m.mine_id)}', null, this)">🃏 Đánh Tay Bo3</button>
              <button class="btn-rpg empower" style="flex:1;min-width:130px;" onclick="attackGuildMinePortal('${esc(m.mine_id)}', null, this)">⚡ Đánh Nhanh Bo3</button>
            </div>`;
        }

        return `
          <div class="live-card" style="border-color:${m.is_owned_by_my_guild ? '#34d399' : (m.owner_alliance_id ? '#f87171' : 'rgba(255,255,255,0.16)')};">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <h3 style="margin:0;color:${esc(m.theme_color)};">${esc(m.emoji)} ${esc(m.name_vi)}</h3>
              <span class="rar-pill" style="background:${m.is_owned_by_my_guild ? '#34d399' : (m.owner_alliance_id ? '#f87171' : '#94a3b8')};font-size:10.5px;">
                ${esc(m.owner_emoji)} ${esc(m.owner_name_vi)}
              </span>
            </div>
            <p style="font-size:12px;color:#94a3b8;margin:6px 0;">${esc(m.desc_vi)}</p>
            <div style="font-size:12.5px;font-weight:800;color:#fef0c7;">Sản lượng: ${esc(rateParts.join(' • '))}</div>
            ${m.is_owned_by_my_guild ? `<div style="font-size:12px;color:#6ee7b7;margin-top:4px;">Đang tích trữ: ${fmtNum(m.pending_gold)} 🪙 • ${fmtNum(m.pending_food)} 🍖${m.pending_fund ? ` • +${fmtNum(m.pending_fund)} Quỹ` : ''} (x${m.yield_mult})</div>` : ''}
            <div style="margin:10px 0;">
              <div style="font-size:11.5px;color:#cbd5e1;font-weight:800;">Đội Hình Thủ Mỏ (${m.garrisons.length}/${m.max_garrison_slots}):</div>
              ${garHtml}
            </div>
            ${actionBtn}
          </div>`;
      }).join('');

      bodyHtml = `${claimBanner}<div class="live-grid">${mineCards}</div>`;
    } else if (GUILD_TAB === 'boss') {
      const g = boss.guardian || {};
      const weakPills = (g.weak_elements || []).map(e => `<span class="hub-chip" style="padding:2px 7px;font-size:11px;">${esc(e.emoji)} ${esc(e.name_vi)}</span>`).join('');
      const raceHtml = (boss.race || []).map(r => `
        <div style="flex:1;min-width:220px;padding:10px 12px;border-radius:12px;background:rgba(9,13,28,0.75);border:1px solid ${r.is_mine ? '#fde047' : 'rgba(255,255,255,0.1)'};">
          <div style="font-weight:900;color:#fff;">${esc(r.emoji)} ${esc(r.name_vi)} — ${esc(r.guardian_name)}</div>
          <div style="font-size:12.5px;color:#fde047;margin-top:4px;">🏆 Tầng Cao Nhất Đã Hạ: <b>Tầng ${r.max_tier_cleared}</b> • Đang ở: <b>Tầng ${r.current_tier}</b> (${r.clear_count} lần hạ)</div>
        </div>`).join('');

      const lbRows = (boss.leaderboard || []).length
        ? boss.leaderboard.map((r, i) => `
            <div style="display:flex;justify-content:space-between;padding:5px 0;border-bottom:1px solid rgba(255,255,255,0.06);font-size:13px;">
              <span>#${i + 1} <b>${esc(r.username)}</b> (${r.attacks_used}/${boss.attacks_max} lượt)</span>
              <b style="color:#fca5a5;">${fmtNum(r.total_damage)} DMG</b>
            </div>`).join('')
        : '<div style="font-size:12.5px;color:#94a3b8;">Chưa có thành viên nào ra đòn trong đợt này.</div>';

      bodyHtml = `
        <div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px;">${raceHtml}</div>
        <div class="live-card" style="margin-bottom:14px;border-color:rgba(249,115,22,0.45);background:linear-gradient(145deg,rgba(45,18,22,0.88),rgba(13,18,38,0.95));">
          <div style="display:flex;gap:20px;align-items:center;flex-wrap:wrap;">
            <img src="${esc(g.sprite || '')}" alt="${esc(boss.boss_name || '')}" style="width:142px;height:142px;object-fit:contain;filter:drop-shadow(0 12px 22px rgba(0,0,0,0.8));">
            <div style="flex:1;min-width:250px;">
              <div style="font-size:11px;font-weight:800;letter-spacing:0.1em;text-transform:uppercase;color:#fdba74;">
                ${esc(g.title_vi || 'Thần Thú Bang Hội')} • Tầng ${boss.tier}/20 • Lv.${boss.boss_level}
              </div>
              <h2 style="font-family:var(--font-display);font-size:24px;color:#fef0c7;margin:2px 0 6px;">${esc(g.emoji || '🐉')} ${esc(boss.boss_name || g.name_vi)}</h2>
              <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-bottom:8px;">
                <span style="font-size:12px;color:#cbd5e1;">Hệ khắc chế (-2 Giáp Phá):</span> ${weakPills}
                ${boss.boss_bonus_pct > 0 ? `<span class="hub-chip" style="border-color:#fde047;color:#fde047;">🔥 Buff Sát Thương Boss +${boss.boss_bonus_pct}%</span>` : ''}
              </div>
              ${boss.status === 'ACTIVE'
                ? `<div style="margin-bottom:8px;">
                     <div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:4px;">
                       <span>❤️ Máu Thần Thú: <b style="color:#fca5a5;">${fmtNum(boss.current_hp)} / ${fmtNum(boss.max_hp)}</b> (${boss.hp_pct}%)</span>
                       <span>⏳ Còn: <b data-social-cd="${boss.remaining_sec}">${fmtCountdown(boss.remaining_sec)}</b></span>
                     </div>
                     <div class="cap-bar" style="height:14px;"><div class="cap-fill" style="width:${boss.hp_pct}%;background:linear-gradient(90deg,#ef4444,#f97316);"></div></div>
                   </div>`
                : `<div style="margin-bottom:8px;">
                     <div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:4px;">
                       <span>⚡ Năng Lượng Triệu Hồi Tầng ${boss.tier}: <b style="color:#fde047;">${fmtNum(boss.energy)} / ${fmtNum(boss.energy_required)}</b> (${boss.energy_pct}%)</span>
                       <span>${boss.status === 'DEFEATED' ? '🏆 ĐÃ TIÊU DIỆT ĐỢT TRƯỚC!' : '💤 Đang ngủ say'}</span>
                     </div>
                     <div class="cap-bar" style="height:12px;"><div class="cap-fill" style="width:${boss.energy_pct}%;background:linear-gradient(90deg,#f59e0b,#fde047);"></div></div>
                   </div>`}
              <div style="font-size:12px;color:#7dd3fc;margin-bottom:10px;">
                🎁 Thưởng Hạ Thần Thú (0 Gems): <b>${esc(boss.reward_summary || '')}</b> + <b>Hào Quang +10% Mỏ 24h</b>
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                ${boss.status === 'ACTIVE'
                  ? `<button class="btn-hub-master" ${boss.can_attack ? '' : 'disabled'} onclick="startGuildBossTcgPortal(this)">
                       🃏 Khiêu Chiến TCG 8 Hiệp (${boss.attacks_left}/${boss.attacks_max})
                     </button>
                     <button class="btn-rpg empower" ${boss.can_attack ? '' : 'disabled'} onclick="autoAttackGuildBossPortal(this)">
                       ⚡ Đánh Nhanh (${boss.attacks_left}/${boss.attacks_max})
                     </button>`
                  : `<button class="btn-hub-master" ${boss.can_summon ? '' : 'disabled'} onclick="summonGuildBossPortal(this)">
                       🔥 Triệu Hồi Thần Thú Tầng ${boss.tier} (${boss.energy}/${boss.energy_required} NL)
                     </button>`}
                ${boss.can_claim
                  ? `<button class="btn-rpg feed" onclick="claimGuildBossPortal(this)">🎁 Nhận Rương Hạ Thần Thú!</button>`
                  : ''}
              </div>
              ${boss.cooldown_left_sec > 0 ? `<div style="font-size:11.5px;color:#fca5a5;margin-top:6px;">⏳ Hồi sức: còn ${boss.cooldown_left_sec} giây</div>` : ''}
            </div>
          </div>
        </div>
        <div class="live-card">
          <h3 style="margin:0 0 8px;color:#fde047;">⚔️ Bảng Sát Thương Đợt Hiện Tại (Của bạn: ${fmtNum(boss.my_damage)} DMG)</h3>
          ${lbRows}
        </div>`;
    } else if (GUILD_TAB === 'skills') {
      const skillCards = (tech.skills || []).map(sk => {
        const pct = Math.round((sk.level / Math.max(1, sk.max_level)) * 100);
        let btnLabel = `⚡ Nâng Lv.${sk.next_level} (${fmtNum(sk.upgrade_cost)} Quỹ)`;
        if (sk.is_max) btnLabel = '👑 ĐÃ ĐẠT TỐI ĐA LV.10';
        else if (sk.locked_by_guild_level) btnLabel = `🔒 Cần Bang Cấp ${sk.req_guild_level}`;
        else if (!tech.can_upgrade_skills) btnLabel = `👑 Chỉ Bang Chủ / Bang Phó nâng (${fmtNum(sk.upgrade_cost)} Quỹ)`;
        else if (tech.guild_fund < sk.upgrade_cost) btnLabel = `🏛️ Thiếu Quỹ (${fmtNum(tech.guild_fund)}/${fmtNum(sk.upgrade_cost)})`;

        return `
          <div class="live-card" style="border-color:${sk.can_upgrade ? '#fde047' : 'rgba(255,255,255,0.12)'};">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <h3 style="margin:0;color:${esc(sk.color)};">${esc(sk.emoji)} ${esc(sk.name_vi)}</h3>
              <span class="hub-chip"><b>Lv.${sk.level}/${sk.max_level}</b></span>
            </div>
            <div style="font-size:12px;color:#fef0c7;font-weight:700;margin-top:5px;">${esc(sk.per_level_label)}</div>
            <p style="font-size:12px;color:#94a3b8;margin:4px 0 8px;">${esc(sk.desc_vi)}</p>
            <div class="cap-bar" style="margin-bottom:10px;"><div class="cap-fill" style="width:${pct}%;background:${esc(sk.color)};"></div></div>
            <button class="btn-rpg ${sk.can_upgrade ? 'empower' : ''}" style="width:100%;"
                    ${sk.can_upgrade ? '' : 'disabled'}
                    onclick="upgradeGuildSkillPortal('${esc(sk.skill_id)}', this)">
              ${esc(btnLabel)}
            </button>
          </div>`;
      }).join('');

      bodyHtml = `
        <div class="live-card" style="margin-bottom:14px;">
          <div style="font-size:13px;color:#cbd5e1;">
            ⚡ <b>Học Viện Kỹ Năng Bang Hội:</b> Nâng chung bằng <b>Quỹ Bang</b> — toàn bộ thành viên nhận buff vĩnh viễn ngay lập tức!
            Trần cấp mỗi kỹ năng mở theo <b>Cấp Bang (Lv.1 → Lv.10)</b>; chỉ <b>👑 Bang Chủ</b> hoặc <b>⚔️ Bang Phó</b> có quyền nâng cấp.
          </div>
        </div>
        <div class="live-grid">${skillCards}</div>`;
    } else if (GUILD_TAB === 'shop') {
      const shopCards = (tech.shop || []).map(it => `
        <div class="bag-tile" style="border-color:${it.can_buy ? 'rgba(56,189,248,0.45)' : 'rgba(255,255,255,0.08)'};">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <b style="color:#fff;font-size:13px;">${esc(it.emoji)} ${esc(it.name_vi)}</b>
            <span style="font-size:11px;color:#94a3b8;">Tuần: ${it.bought_this_week}/${it.weekly_limit}</span>
          </div>
          <p style="font-size:11.5px;color:#94a3b8;margin:4px 0 8px;">${esc(it.desc_vi)}</p>
          <button class="btn-sm" style="width:100%;" ${it.can_buy ? '' : 'disabled'}
                  onclick="buyGuildShopPortal('${esc(it.item_id)}', this)">
            ${it.remaining <= 0 ? '✅ Hết lượt tuần này' : `🏅 Đổi (${fmtNum(it.cost_coins)} Xu Bang)`}
          </button>
        </div>`).join('');

      const logRows = (tech.logs || []).length
        ? tech.logs.map(lg => `
            <div style="display:flex;justify-content:space-between;gap:10px;padding:6px 0;border-bottom:1px solid rgba(255,255,255,0.05);font-size:12.5px;">
              <span style="color:#e2e8f0;">${esc(lg.message_vi)}</span>
              <span style="color:#64748b;white-space:nowrap;font-size:11px;">${esc(fmtTimeShort(lg.created_at))}</span>
            </div>`).join('')
        : '<div style="font-size:12.5px;color:#94a3b8;">Chưa có chiến báo nào.</div>';

      bodyHtml = `
        <div class="live-card" style="margin-bottom:14px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;flex-wrap:wrap;gap:8px;">
            <h3 style="margin:0;color:#38bdf8;">🛒 Tiệm Bang Hội (Tuần ${esc(tech.week_id)} • 0 Gems)</h3>
            <span class="hub-chip">🏅 Xu Bang của bạn: <b style="color:#38bdf8;">${fmtNum(tech.my_guild_coins)}</b></span>
          </div>
          <div class="bag-grid">${shopCards}</div>
        </div>
        <div class="live-card">
          <h3 style="margin:0 0 8px;color:#fde047;">📜 Chiến Báo Bang Hội Gần Đây</h3>
          ${logRows}
        </div>`;
    }

    root.innerHTML = `${headerBar}${bodyHtml}`;
  }

  async function refreshAllGuildViews() {
    await Promise.all([
      window.loadGuildExpansionHub(),
      typeof window.loadMe === 'function' ? window.loadMe() : Promise.resolve(),
    ]);
  }

  window.donateGuildPortal = async function (currency, btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/donate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ currency }),
    });
    if (!res.ok) {
      toast(res.error || 'Cống hiến thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    burst(btn, '🏛️', 12);
    toast(res.message, true);
    await refreshAllGuildViews();
  };

  window.upgradeGuildSkillPortal = async function (skillId, btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/skills/upgrade', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ skill_id: skillId }),
    });
    if (!res.ok) {
      toast(res.error || 'Nâng kỹ năng thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    burst(btn, '⚡', 16);
    toast(res.message, true);
    await refreshAllGuildViews();
  };

  window.buyGuildShopPortal = async function (itemId, btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/shop/buy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ item_id: itemId }),
    });
    if (!res.ok) {
      toast(res.error || 'Đổi vật phẩm thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    burst(btn, '🛒', 12);
    toast(res.message, true);
    await refreshAllGuildViews();
  };

  window.deployGuildMinePortal = async function (mineId, btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/mines/deploy', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mine_id: mineId }),
    });
    if (!res.ok) {
      toast(res.error || 'Đóng quân thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    burst(btn, '🛡️', 12);
    toast(res.message, true);
    await refreshAllGuildViews();
  };

  window.withdrawGuildMinePortal = async function (btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/mines/withdraw', { method: 'POST' });
    if (!res.ok) {
      toast(res.error || 'Rút quân thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    toast(res.message, true);
    await refreshAllGuildViews();
  };

  window.attackGuildMinePortal = async function (mineId, targetSlot, btn) {
    if (btn) btn.disabled = true;
    const payload = { mine_id: mineId };
    if (targetSlot != null) payload.target_slot = Number(targetSlot);
    const res = await apiJson('/api/portal/me/guild/mines/attack', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      toast(res.error || 'Công mỏ thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    burst(btn, res.captured ? '🚩' : (res.won ? '⚔️' : '💀'), 16);
    toast(res.message, res.won);
    if (res.replay && typeof openBattleReplayModal === 'function') {
      openBattleReplayModal(res.replay, '⚔️ Trận Chiến Bo3 Tranh Đoạt Mỏ Khoáng', res.message);
    }
    await refreshAllGuildViews();
  };

  window.startGuildMineCardBattlePortal = async function (mineId, targetSlot, btn) {
    if (btn) btn.disabled = true;
    const payload = { mine_id: mineId };
    if (targetSlot != null) payload.target_slot = Number(targetSlot);
    const res = await apiJson('/api/portal/me/guild/mines/card_battle/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (btn) btn.disabled = false;
    if (!res.ok) {
      toast(res.error || 'Không thể mở trận Công Mỏ Đánh Tay Bo3', false);
      return;
    }
    if (window.DragonCardBattle && typeof window.DragonCardBattle.openInteractivePvP === 'function') {
      window.DragonCardBattle.openInteractivePvP({
        prestartedRes: res,
        onClose: () => {
          refreshAllGuildViews();
        },
      });
    } else {
      toast('Bàn đấu TCG chưa sẵn sàng — hãy dùng Đánh Nhanh Bo3!', false);
    }
  };

  window.claimGuildMinesPortal = async function (btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/mines/claim', { method: 'POST' });
    if (!res.ok) {
      toast(res.error || 'Thu hoạch thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    burst(btn, '⛏️', 16);
    toast(res.message, true);
    await refreshAllGuildViews();
  };

  window.summonGuildBossPortal = async function (btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/boss/summon', { method: 'POST' });
    if (!res.ok) {
      toast(res.error || 'Triệu hồi thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    burst(btn, '🐉', 18);
    toast(res.message, true);
    await refreshAllGuildViews();
  };

  window.autoAttackGuildBossPortal = async function (btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/boss/auto', { method: 'POST' });
    if (!res.ok) {
      toast(res.error || 'Đánh Thần Thú thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    burst(btn, '🔥', 16);
    toast(res.message, true);
    await refreshAllGuildViews();
  };

  window.startGuildBossTcgPortal = async function (btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/boss/card_battle/start', { method: 'POST' });
    if (btn) btn.disabled = false;
    if (!res.ok) {
      toast(res.error || 'Không thể mở trận Thần Thú TCG', false);
      return;
    }
    if (typeof window.openPveCardModal === 'function') {
      window.openPveCardModal(
        res.board,
        `Thần Thú Bang Hội — ${res.board.p2_name}`,
        '/api/portal/me/guild/boss/card_battle/act',
        refreshAllGuildViews
      );
    } else {
      toast('Chế độ TCG chưa sẵn sàng, hãy thử Đánh Nhanh!', false);
    }
  };

  window.claimGuildBossPortal = async function (btn) {
    if (btn) btn.disabled = true;
    const res = await apiJson('/api/portal/me/guild/boss/claim', { method: 'POST' });
    if (!res.ok) {
      toast(res.error || 'Nhận thưởng thất bại', false);
      if (btn) btn.disabled = false;
      return;
    }
    burst(btn, '🏆', 18);
    toast(res.message, true);
    await refreshAllGuildViews();
  };
})();
