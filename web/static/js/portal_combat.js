/* Chặng 3: Arena 3v3, World Boss, Dungeons, Roguelike Tower & Visual Battle Replay */
(function () {
  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson } = window.DRFX;

  let COMBAT_DATA = null;
  let COMBAT_SUBTAB = 'arena';
  let REPLAY_TIMER = null;
  let COMBAT_TICK_ID = null;

  window.stopBattleReplayTimer = function () {
    if (REPLAY_TIMER) { clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
  };

  function renderAuthGate() {
    const root = document.getElementById('combat-hub-root');
    if (!root) return;
    root.innerHTML = `
      <div class="world-gate-card">
        <h2>⚔️ Đấu Trường 3v3, Boss Thế Giới, Phó Bản &amp; Tháp Mê Cung</h2>
        <p style="color:#cbd5e1;font-size:13.5px;margin-bottom:16px;">Gõ lệnh <code>/web</code> trong Discord rồi đăng nhập để chiến đấu 3v3 kèm <b>Battle Replay trực quan từng hiệp</b>, đánh Boss Co-op, vượt Phó Bản &amp; leo Tháp Mê Cung!</p>
        <div class="auth-bar" style="justify-content:center;">
          <input id="otp-in-combat" class="otp-in" maxlength="6" placeholder="Nhập mã /web">
          <button class="btn-sm" onclick="submitOtpLogin('otp-in-combat')">🔑 Đăng Nhập Ngay</button>
        </div>
      </div>`;
  }

  window.loadPortalCombat = async function loadPortalCombat() {
    const root = document.getElementById('combat-hub-root');
    if (!root) return;
    const data = await apiJson('/api/portal/me/combat');
    if (data.status === 401 || !data.ok) {
      renderAuthGate();
      return;
    }
    COMBAT_DATA = data;
    renderCombatHub();
    ensureCombatTimer();
  };

  function ensureCombatTimer() {
    if (COMBAT_TICK_ID) clearInterval(COMBAT_TICK_ID);
    COMBAT_TICK_ID = setInterval(() => {
      document.querySelectorAll('[data-combat-cd]').forEach(el => {
        const cur = Number(el.getAttribute('data-combat-cd') || 0);
        if (cur <= 0) { el.textContent = 'Sẵn sàng'; return; }
        const nxt = cur - 1;
        el.setAttribute('data-combat-cd', String(nxt));
        el.textContent = fmtCountdown(nxt);
      });
    }, 1000);
  }

  window.setCombatSubtab = function (sub) {
    COMBAT_SUBTAB = sub;
    renderCombatHub();
  };

  // ==================== VISUAL BATTLE REPLAY MODAL ====================

  window.openBattleReplayModal = function openBattleReplayModal(replay, headline, summaryMsg) {
    if (REPLAY_TIMER) { clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';

    const frames = replay.frames || [];
    let frameIdx = 0;

    function renderFrame(idx) {
      const f = frames[idx] || null;
      const isFinal = !f || idx >= frames.length - 1;
      const p1Active = f ? f.p1_active : 0;
      const p2Active = f ? f.p2_active : 0;

      const renderSide = (units, snapArr, activeIdx) => units.map((u, i) => {
        const snap = snapArr ? snapArr[i] : { hp: u.hp, max_hp: u.max_hp, alive: u.hp > 0, titan_shield: u.titan_shield };
        const hp = Math.max(0, Number(snap.hp));
        const maxHp = Math.max(1, Number(snap.max_hp || u.max_hp));
        const pct = Math.min(100, Math.round((hp / maxHp) * 100));
        const barCls = pct <= 25 ? 'low' : (pct <= 55 ? 'mid' : '');
        const actCls = (snap.alive && i === activeIdx) ? 'active-fighter' : (!snap.alive ? 'ko' : '');
        return `
          <div class="fighter-card ${actCls}">
            <img src="${esc(u.sprite)}" alt="${esc(u.name_vi)}" class="${u.is_shiny ? 'shiny-img' : ''}">
            <div style="flex:1;min-width:0;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;">
                <span style="font-weight:900;font-size:12.5px;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(u.name_vi)}</span>
                <span style="font-size:11px;color:#fde047;">${snap.titan_shield ? '🛡️ ' : ''}Lv.${u.level}</span>
              </div>
              <div class="hp-track"><div class="hp-fill ${barCls}" style="width:${pct}%"></div></div>
              <div style="font-size:10.5px;color:#94a3b8;margin-top:2px;">❤️ ${fmtNum(hp)} / ${fmtNum(maxHp)} (${pct}%)</div>
            </div>
          </div>`;
      }).join('');

      const p1Html = renderSide(replay.p1_team, f ? f.p1 : null, p1Active);
      const p2Html = renderSide(replay.p2_team, f ? f.p2 : null, p2Active);

      const shownLogs = [];
      for (let k = 0; k <= idx && k < frames.length; k++) {
        (frames[k].logs || []).forEach(l => shownLogs.push(l));
      }
      const logsText = shownLogs.length ? shownLogs : (replay.logs || []);
      const wonBanner = isFinal
        ? `<div style="margin-top:10px;padding:12px 14px;border-radius:14px;text-align:center;background:${replay.winner_side === 1 ? 'rgba(16,185,129,0.2)' : 'rgba(239,68,68,0.2)'};border:1px solid ${replay.winner_side === 1 ? '#34d399' : '#f87171'};">
             <div style="font-size:17px;font-weight:900;color:${replay.winner_side === 1 ? '#34d399' : '#f87171'};">
               ${replay.winner_side === 1 ? '🏆 CHIẾN THẮNG!' : '💀 THẤT BẠI!'} (${replay.turns} lượt)
             </div>
             <div style="font-size:13px;color:#f8fafc;margin-top:3px;">${esc(summaryMsg)}</div>
           </div>`
        : '';

      body.innerHTML = `
        <button class="close-btn" onclick="closeReplayModal()">✕</button>
        <div>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding-right:40px;">
            <h2 style="color:#fde047;margin:0;font-size:18px;">⚔️ ${esc(headline)}</h2>
            <span class="hub-chip">Hiệp ${Math.min(idx + 1, Math.max(1, frames.length))} / ${Math.max(1, frames.length)}</span>
          </div>
          <div class="replay-vs-grid">
            <div>
              <div style="font-size:12px;font-weight:900;color:#34d399;margin-bottom:6px;">🛡️ ${esc(replay.p1_name)}</div>
              <div class="replay-side">${p1Html}</div>
            </div>
            <div style="display:flex;align-items:center;justify-content:center;font-weight:900;color:#f59e0b;font-size:18px;">VS</div>
            <div>
              <div style="font-size:12px;font-weight:900;color:#f87171;margin-bottom:6px;">⚔️ ${esc(replay.p2_name)}</div>
              <div class="replay-side">${p2Html}</div>
            </div>
          </div>
          <div class="replay-log-box" id="replay-log-scroll">${logsText.map(l => `<div>${esc(l)}</div>`).join('')}</div>
          ${wonBanner}
          <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:10px;">
            ${!isFinal ? `<button class="btn-rpg empower" onclick="jumpFinalReplay()">⏩ Xem Nhanh Kết Quả</button>` : ''}
            <button class="btn-sm" onclick="closeReplayModal()">Đóng</button>
          </div>
        </div>`;
      const logBox = document.getElementById('replay-log-scroll');
      if (logBox) logBox.scrollTop = logBox.scrollHeight;
    }

    window.jumpFinalReplay = function () {
      if (REPLAY_TIMER) { clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
      frameIdx = Math.max(0, frames.length - 1);
      renderFrame(frameIdx);
    };

    window.closeReplayModal = function () {
      if (REPLAY_TIMER) { clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
      closeModal();
    };

    renderFrame(0);
    bg.classList.add('open');

    if (frames.length > 1) {
      REPLAY_TIMER = setInterval(() => {
        frameIdx += 1;
        if (frameIdx >= frames.length - 1) {
          clearInterval(REPLAY_TIMER);
          REPLAY_TIMER = null;
          frameIdx = frames.length - 1;
        }
        renderFrame(frameIdx);
      }, 520);
    }
  };

  function renderCombatHub() {
    const root = document.getElementById('combat-hub-root');
    if (!root || !COMBAT_DATA) return;
    const p = COMBAT_DATA.player;
    const ar = COMBAT_DATA.arena;
    const wb = COMBAT_DATA.world_boss;
    const dg = COMBAT_DATA.dungeons;
    const rog = COMBAT_DATA.roguelike;

    const topHtml = `
      <div class="hub-hero" style="margin-bottom:14px;">
        <div>
          <h2 style="font-size:21px;color:#fde047;margin:0;">⚔️ ĐẤU TRƯỜNG 3v3, BOSS THẾ GIỚI, PHÓ BẢN &amp; THÁP MÊ CUNG</h2>
          <div class="hub-stats-row">
            <span class="hub-chip">🏆 ELO: <b>${fmtNum(p.arena_elo)}</b></span>
            <span class="hub-chip">⚡ Thể Lực Arena: <b>${ar.energy.energy}/${ar.energy.max_energy}</b></span>
            <span class="hub-chip">🐉 Boss Hôm Nay: <b>${wb.hp_pct}% HP</b> (${wb.attacks_left}/${wb.attacks_max} lượt)</span>
            <span class="hub-chip">🪙 <b>${fmtNum(p.gold)}</b> • 💎 <b>${fmtNum(p.gems)}</b></span>
          </div>
        </div>
        <button class="btn-sm" onclick="loadPortalCombat()">🔄 Làm Mới</button>
      </div>
      <div class="sanctuary-subtabs">
        <button class="island-pill ${COMBAT_SUBTAB === 'arena' ? 'active' : ''}" onclick="setCombatSubtab('arena')">⚔️ Đấu Trường 3v3</button>
        <button class="island-pill ${COMBAT_SUBTAB === 'boss' ? 'active' : ''}" onclick="setCombatSubtab('boss')">🐉 Boss Thế Giới</button>
        <button class="island-pill ${COMBAT_SUBTAB === 'dungeon' ? 'active' : ''}" onclick="setCombatSubtab('dungeon')">🏰 Phó Bản Tuần</button>
        <button class="island-pill ${COMBAT_SUBTAB === 'roguelike' ? 'active' : ''}" onclick="setCombatSubtab('roguelike')">🌀 Tháp Mê Cung</button>
      </div>`;

    if (COMBAT_SUBTAB === 'arena') {
      const enRegen = ar.energy.energy < ar.energy.max_energy
        ? `<span data-combat-cd="${ar.energy.next_regen_in_sec}">${fmtCountdown(ar.energy.next_regen_in_sec)}</span>`
        : 'Đầy';
      const teamStatus = ar.team_ok
        ? `<div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:8px;">
             ${ar.team_preview.map(d => `
               <div class="hab-mini-dragon">
                 <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}">
                 <div><b style="color:#fff;">${esc(d.name_vi)}</b><div style="font-size:10.5px;color:#fde047;">Lv.${d.level} ${d.stars ? d.stars + '★' : ''}</div></div>
               </div>`).join('')}
           </div>`
        : `<div style="color:#fbbf24;margin-top:8px;font-size:13px;">⚠️ ${esc(ar.team_error)} <button class="btn-rpg empower" style="margin-left:8px;" onclick="autoFixArenaTeam(this)">🛡️ Auto Xếp Hợp Luật</button></div>`;

      const oppCards = ar.opponents.map(o => `
        <div class="bag-tile" style="display:flex;justify-content:space-between;align-items:center;gap:10px;">
          <div>
            <div style="font-weight:900;color:#fff;font-size:13.5px;">${esc(o.username)}</div>
            <div style="font-size:12px;color:#fde047;">🏆 ${fmtNum(o.arena_elo)} ELO</div>
          </div>
          <button class="btn-rpg empower" onclick="fightArenaPortal(${o.user_id}, this)">⚔️ Thách Đấu</button>
        </div>`).join('');

      root.innerHTML = `
        ${topHtml}
        <div class="live-card" style="margin-bottom:16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;">
            <div>
              <h3 style="color:#fde047;margin:0;">📜 Luật Tuần ${esc(ar.week_id)}: ${esc(ar.rule_name)}</h3>
              <p style="font-size:12.5px;color:#cbd5e1;margin-top:4px;">${esc(ar.rule_desc)} • Hồi lượt: <b>${enRegen}</b></p>
              ${teamStatus}
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button class="btn-hub-master" onclick="fightArenaPortal(null, this)">🤖 Đánh Nhanh Bot Arena</button>
              ${ar.energy.energy < ar.energy.max_energy ? `<button class="btn-rpg hab" onclick="refillArenaPortal(this)">⚡ Nạp Đầy (${ar.refill_gems} 💎)</button>` : ''}
            </div>
          </div>
        </div>
        <h3 style="color:#38bdf8;margin-bottom:10px;">🎯 Khiêu Chiến Đội Hình Người Chơi (30p/lần cùng 1 người)</h3>
        <div class="bag-grid">${oppCards || '<div class="live-card">Chưa có đối thủ PvP khác.</div>'}</div>`;
      return;
    }

    if (COMBAT_SUBTAB === 'boss') {
      const lbRows = wb.leaderboard.map((r, i) => `
        <tr><td>#${i + 1}</td><td><b>${esc(r.username)}</b></td><td style="color:#fde047;font-weight:800;">${fmtNum(r.total_damage)}</td><td>${r.attacks_used} lượt</td></tr>`).join('');
      root.innerHTML = `
        ${topHtml}
        <div class="live-card" style="margin-bottom:16px;display:grid;grid-template-columns:220px 1fr;gap:20px;align-items:center;">
          <div style="text-align:center;">
            <img src="${esc(wb.sprite)}" alt="${esc(wb.boss_name)}" style="width:185px;height:185px;object-fit:contain;filter:drop-shadow(0 0 24px ${esc(wb.rarity_color)}88);">
          </div>
          <div>
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
              <h3 style="font-size:20px;color:#fff;margin:0;">🐉 ${esc(wb.boss_name)}</h3>
              <span class="rar-pill" style="background:${wb.status === 'DEFEATED' ? '#34d399' : '#ef4444'};">${esc(wb.status)}</span>
            </div>
            <div style="font-size:12.5px;color:#cbd5e1;margin:6px 0;">
              Điểm yếu khắc chế x2.0: ${wb.weak_elements.map(e => `<span class="el-mini" style="background:${esc(e.color)};">${esc(e.emoji)} ${esc(e.name_vi)}</span>`).join(' ') || 'Không'}
            </div>
            <div style="display:flex;justify-content:space-between;font-size:12.5px;margin-top:8px;">
              <span>HP Boss: <b style="color:#f87171;">${fmtNum(wb.current_hp)} / ${fmtNum(wb.max_hp)}</b></span>
              <b>${wb.hp_pct}%</b>
            </div>
            <div class="hp-track" style="height:12px;margin:6px 0 12px;"><div class="hp-fill ${wb.hp_pct <= 25 ? 'low' : 'mid'}" style="width:${wb.hp_pct}%"></div></div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
              <span class="hub-chip">⚔️ Sát thương của bạn: <b>${fmtNum(wb.my_damage)}</b></span>
              <span class="hub-chip">🔥 Lượt hôm nay: <b>${wb.attacks_left}/${wb.attacks_max}</b></span>
              ${wb.cooldown_left > 0 ? `<span class="hub-chip">⏳ Chờ: <b data-combat-cd="${wb.cooldown_left}">${fmtCountdown(wb.cooldown_left)}</b></span>` : ''}
            </div>
            <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:12px;">
              ${wb.status === 'ACTIVE' ? `<button class="btn-hub-master" ${wb.attacks_left <= 0 ? 'disabled' : ''} onclick="attackBossPortal(this)">⚔️ Tấn Công Boss!</button>` : ''}
              ${wb.can_claim_clear ? `<button class="btn-rpg feed" onclick="claimBossClearPortal(this)">🎁 Nhận Quà Hạ Boss!</button>` : ''}
              ${wb.already_claimed ? `<span class="hub-chip" style="color:#34d399;">✅ Đã nhận quà hạ Boss hôm nay</span>` : ''}
            </div>
          </div>
        </div>
        <div class="live-card">
          <h3 style="color:#fde047;margin-bottom:8px;">🏆 Top Sát Thương Boss Hôm Nay</h3>
          ${lbRows ? `<table><thead><tr><th>#</th><th>Người Chơi</th><th>Tổng Sát Thương</th><th>Số Lượt</th></tr></thead><tbody>${lbRows}</tbody></table>` : '<p style="color:#94a3b8;font-size:13px;">Chưa có ai tấn công Boss hôm nay.</p>'}
        </div>`;
      return;
    }

    if (COMBAT_SUBTAB === 'dungeon') {
      const wingCards = dg.wings.map(w => {
        const nxt = w.next_stage;
        return `
          <div class="coll-card ${w.completed ? 'claimed' : ''}">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <h3 style="font-size:16px;color:#fff;margin:0;">${esc(w.emoji)} ${esc(w.name_vi)}</h3>
              <span style="font-weight:900;color:#fde047;">${w.cleared_stage}/${w.total_stages}</span>
            </div>
            <p style="font-size:12px;color:#94a3b8;">${esc(w.description_vi)}</p>
            <div class="cap-bar"><div class="cap-fill" style="width:${Math.round((w.cleared_stage / w.total_stages) * 100)}%"></div></div>
            ${nxt ? `
              <div style="background:rgba(9,13,28,0.78);border-radius:12px;padding:10px;">
                <div style="font-weight:800;color:#7dd3fc;font-size:13px;margin-bottom:6px;">Ải Kế Tiếp: ${esc(nxt.title_vi)}</div>
                <div class="coll-portraits">${nxt.enemies.map(e => `
                  <div class="coll-mini" title="${esc(e.name_vi)} Lv.${e.level}">
                    <img src="${esc(e.sprite)}" alt="${esc(e.name_vi)}">
                    <span>Lv.${e.level}</span>
                  </div>`).join('')}
                </div>
                <div style="font-size:11.5px;color:#fde047;margin-top:6px;">🎁 +${fmtNum(nxt.gold_reward)} 🪙 • +${fmtNum(nxt.food_reward)} 🍖${nxt.orb_amount > 0 ? ` • +${nxt.orb_amount} Mảnh ${esc(nxt.orb_species_name)}` : ''}${nxt.gems_reward > 0 ? ` • +${nxt.gems_reward} 💎` : ''}</div>
              </div>
              <button class="btn-rpg empower" onclick="fightDungeonPortal('${esc(w.dungeon_id)}', this)">⚔️ Khiêu Chiến Ải!</button>
            ` : `<button class="btn-rpg" disabled>✅ Đã Chinh Phục 6/6 Tuần Này</button>`}
          </div>`;
      }).join('');
      root.innerHTML = `${topHtml}<div class="prog-grid">${wingCards}</div>`;
      return;
    }

    // Roguelike Tower
    const lbHtml = rog.leaderboard.map((r, i) => `
      <tr><td>#${i + 1}</td><td><b>${esc(r.username)}</b></td><td style="color:#fde047;font-weight:800;">Tầng ${r.best_floor}</td></tr>`).join('');

    const runBox = !rog.has_run
      ? `<div class="live-card" style="text-align:center;padding:24px;">
           <h3 style="color:#fde047;">🌀 Tháp Mê Cung Tuần ${esc(rog.week_id)}</h3>
           <p style="color:#cbd5e1;font-size:13px;margin:8px 0 14px;">Leo từng tầng giữ nguyên HP, chọn 1/3 Thẻ Cổ Vật buff mạnh toàn đội! Kỷ lục tuần của bạn: <b>Tầng ${rog.best_floor_this_week}</b></p>
           <button class="btn-hub-master" onclick="startRoguelikePortal(this)">🌀 Bắt Đầu Leo Từ Tầng 1</button>
         </div>`
      : `<div class="live-card" style="margin-bottom:16px;">
           <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
             <div>
               <h3 style="color:#fde047;margin:0;">🌀 Đang ở Tầng ${rog.current_floor} • Trạng thái: ${esc(rog.status)}</h3>
               <div style="font-size:12px;color:#cbd5e1;margin-top:4px;">Đã kiếm trong lượt: +${fmtNum(rog.total_gold_earned)} 🪙 • +${fmtNum(rog.total_food_earned)} 🍖 • Kỷ lục tuần: <b>Tầng ${rog.best_floor_this_week}</b></div>
             </div>
             <div style="display:flex;gap:8px;flex-wrap:wrap;">
               ${rog.status === 'ACTIVE' || rog.status === 'READY' ? `<button class="btn-hub-master" onclick="fightRoguelikePortal(this)">⚔️ Đánh Tầng ${rog.current_floor}</button>` : ''}
               ${rog.status === 'DEFEATED' ? `<button class="btn-rpg empower" onclick="startRoguelikePortal(this)">🔄 Leo Lại Từ Tầng 1</button>` : ''}
             </div>
           </div>
           <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-top:12px;">
             ${rog.team.map(u => {
               const pct = Math.min(100, Math.round((u.hp / Math.max(1, u.max_hp)) * 100));
               return `
                 <div class="fighter-card ${u.hp <= 0 ? 'ko' : ''}">
                   <img src="${esc(u.sprite)}" alt="${esc(u.name_vi)}">
                   <div style="flex:1;min-width:0;">
                     <div style="font-weight:800;font-size:12.5px;color:#fff;">${esc(u.name_vi)}</div>
                     <div class="hp-track"><div class="hp-fill ${pct <= 25 ? 'low' : 'mid'}" style="width:${pct}%"></div></div>
                     <div style="font-size:10.5px;color:#94a3b8;margin-top:2px;">${fmtNum(u.hp)} / ${fmtNum(u.max_hp)}</div>
                   </div>
                 </div>`;
             }).join('')}
           </div>
           ${rog.relics.length ? `<div style="margin-top:10px;display:flex;gap:6px;flex-wrap:wrap;">${rog.relics.map(r => `<span class="hub-chip">${esc(r.emoji)} ${esc(r.name_vi)}</span>`).join('')}</div>` : ''}
           ${rog.status === 'PICK_RELIC' && rog.pending_relics.length ? `
             <h4 style="color:#c084fc;margin-top:14px;">🃏 Chọn 1 Trong 3 Thẻ Cổ Vật Để Tiến Lên Tầng ${rog.current_floor + 1}:</h4>
             <div class="relic-pick-grid">
               ${rog.pending_relics.map(r => `
                 <div class="relic-card" onclick="pickRoguelikeRelicPortal('${esc(r.relic_id)}', this)">
                   <div style="font-size:28px;margin-bottom:4px;">${esc(r.emoji)}</div>
                   <div style="font-weight:900;color:#fde047;font-size:14px;">${esc(r.name_vi)}</div>
                   <div style="font-size:12px;color:#cbd5e1;margin-top:4px;">${esc(r.description_vi)}</div>
                 </div>`).join('')}
             </div>` : ''}
         </div>`;

    root.innerHTML = `
      ${topHtml}
      ${runBox}
      <div class="live-card" style="margin-top:16px;">
        <h3 style="color:#fde047;margin-bottom:8px;">🏆 BXH Tháp Mê Cung Tuần</h3>
        ${lbHtml ? `<table><thead><tr><th>#</th><th>Người Chơi</th><th>Kỷ Lục</th></tr></thead><tbody>${lbHtml}</tbody></table>` : '<p style="color:#94a3b8;font-size:13px;">Chưa có ai ghi kỷ lục tuần này.</p>'}
      </div>`;
  }

  window.fightArenaPortal = async function (targetUid, btn) {
    const res = await apiJson('/api/portal/me/arena/fight', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_user_id: targetUid }),
    });
    if (!res.ok) { toast(res.error || 'Chưa thể xuất trận!', false); return; }
    burst(btn, '⚔️', 10);
    toast(res.message, res.won);
    openBattleReplayModal(res.replay, 'Đấu Trường 3v3', res.message);
    await Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.refillArenaPortal = async function (btn) {
    const res = await apiJson('/api/portal/me/arena/refill', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Nạp thể lực thất bại!', false); return; }
    burst(btn, '⚡', 10);
    toast(res.message, true);
    await Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.autoFixArenaTeam = async function (btn) {
    const res = await apiJson('/api/portal/me/arena/auto_fix_team', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể xếp tự động!', false); return; }
    burst(btn, '🛡️', 10);
    toast(res.message, true);
    await Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.fightDungeonPortal = async function (dungeonId, btn) {
    const res = await apiJson('/api/portal/me/dungeon/fight', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dungeon_id: dungeonId }),
    });
    if (!res.ok) { toast(res.error || 'Không thể khiêu chiến!', false); return; }
    burst(btn, '🏰', 10);
    toast(res.message, res.won);
    openBattleReplayModal(res.replay, 'Phó Bản Tuần', res.message);
    await Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.startRoguelikePortal = async function (btn) {
    const res = await apiJson('/api/portal/me/roguelike/start', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể bắt đầu!', false); return; }
    burst(btn, '🌀', 10);
    toast(res.message, true);
    await loadPortalCombat();
  };

  window.fightRoguelikePortal = async function (btn) {
    const res = await apiJson('/api/portal/me/roguelike/fight', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Lỗi chiến đấu!', false); return; }
    burst(btn, '🌀', 10);
    toast(res.message, res.won);
    openBattleReplayModal(res.replay, `Tháp Mê Cung Tầng ${res.floor_attempted}`, res.message);
    await Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.pickRoguelikeRelicPortal = async function (relicId, btn) {
    const res = await apiJson('/api/portal/me/roguelike/pick_relic', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ relic_id: relicId }),
    });
    if (!res.ok) { toast(res.error || 'Không thể chọn Cổ Vật!', false); return; }
    burst(btn, '🃏', 10);
    toast(res.message, true);
    await loadPortalCombat();
  };

  window.attackBossPortal = async function (btn) {
    const res = await apiJson('/api/portal/me/boss/attack', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể đánh Boss!', false); return; }
    burst(btn, '🔥', 12);
    toast(res.message, true);
    openBattleReplayModal(res.replay, 'Boss Thế Giới Co-op', res.message);
    await Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.claimBossClearPortal = async function (btn) {
    const res = await apiJson('/api/portal/me/boss/claim_clear', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Chưa thể nhận quà!', false); return; }
    burst(btn, '🎁', 14);
    toast(res.message, true);
    await Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };
})();
