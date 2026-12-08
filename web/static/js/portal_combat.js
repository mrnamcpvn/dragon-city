/* Chặng 3: Arena 3v3, World Boss, Dungeons, Roguelike Tower & Visual Battle Replay */
(function () {
  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson } = window.DRFX;

  let COMBAT_DATA = null;
  let COMBAT_SUBTAB = 'arena';
  let REPLAY_TIMER = null;
  let COMBAT_TICK_ID = null;
  let MATCH_SQUAD_ORDER = [1, 2, 3];

  const SQUAD_SHORT = { 1: 'Trước', 2: 'Giữa', 3: 'Sau' };

  window.stopBattleReplayTimer = function () {
    if (REPLAY_TIMER) { clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
    if (window.DragonCardBattle && typeof window.DragonCardBattle.close === 'function') {
      window.DragonCardBattle.close(false);
    }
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

  // ==================== CINEMATIC ANIMATED Bo3 / 3v3 BATTLE REPLAY MODAL ====================

  window.openBattleReplayModal = function openBattleReplayModal(replay, headline, summaryMsg) {
    if (window.DragonCardBattle && typeof window.DragonCardBattle.openReplay === 'function') {
      if (REPLAY_TIMER) { clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
      window.DragonCardBattle.openReplay(replay, headline, summaryMsg);
      return;
    }
    if (REPLAY_TIMER) { clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';

    const isBo3 = Boolean(replay && replay.bo3 && Array.isArray(replay.rounds) && replay.rounds.length > 0);
    const rounds = isBo3
      ? replay.rounds
      : [{ round_no: 1, label: headline, winner_side: replay.winner_side, forfeit: false, turns: replay.turns, note: summaryMsg, replay }];

    let activeRoundIdx = 0;
    let frameIdx = 0;
    let speedMult = 1; // 1x or 2x

    function curRound() { return rounds[activeRoundIdx] || rounds[0]; }
    function curReplay() { return curRound().replay || replay; }
    function curFrames() { return (curReplay() && curReplay().frames) || []; }

    function scheduleNext() {
      if (REPLAY_TIMER) { clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
      const frames = curFrames();
      if (frames.length <= 1 || frameIdx >= frames.length - 1) {
        if (isBo3 && activeRoundIdx < rounds.length - 1) {
          REPLAY_TIMER = setTimeout(() => {
            REPLAY_TIMER = null;
            activeRoundIdx += 1;
            frameIdx = 0;
            renderFrame(0);
            scheduleNext();
          }, speedMult === 2 ? 700 : 1200);
        }
        return;
      }
      REPLAY_TIMER = setInterval(() => {
        frameIdx += 1;
        const fr = curFrames();
        if (frameIdx >= fr.length - 1) {
          clearInterval(REPLAY_TIMER);
          REPLAY_TIMER = null;
          frameIdx = Math.max(0, fr.length - 1);
          renderFrame(frameIdx);
          if (isBo3 && activeRoundIdx < rounds.length - 1) {
            REPLAY_TIMER = setTimeout(() => {
              REPLAY_TIMER = null;
              activeRoundIdx += 1;
              frameIdx = 0;
              renderFrame(0);
              scheduleNext();
            }, speedMult === 2 ? 700 : 1200);
          }
          return;
        }
        renderFrame(frameIdx);
      }, speedMult === 2 ? 360 : 680);
    }

    const bo3HeaderHtml = isBo3
      ? `<div class="bo3-round-bar" id="bo3-round-bar">
           <div style="font-size:13.5px;font-weight:900;color:#fef0c7;">
             ${replay.campaign ? '🗺️ Kết quả Chính Tuyến:' : '🏆 Tỉ số Bo3:'} <span style="color:#6ee7b7;">${esc(replay.p1_name)} ${replay.p1_wins}</span> — <span style="color:#fca5a5;">${replay.p2_wins} ${esc(replay.p2_name)}</span>
             ${!replay.campaign && replay.is_sweep && replay.winner_side === 1 ? '<span style="margin-left:8px;font-size:11px;padding:2px 8px;border-radius:999px;background:rgba(250,204,21,0.2);color:#fde047;">🔥 Quét sạch +20% Vàng</span>' : ''}
           </div>
           <div style="display:flex;gap:6px;flex-wrap:wrap;" id="bo3-round-pills"></div>
         </div>`
      : '';

    body.innerHTML = `
      <button class="close-btn" onclick="closeReplayModal()">✕</button>
      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;padding-right:40px;">
          <h2 style="font-family:var(--font-display);color:#fef0c7;margin:0;font-size:20px;">⚔️ ${esc(headline)}</h2>
          <div style="display:flex;align-items:center;gap:8px;">
            <button type="button" id="replay-speed-btn" class="hud-mini-btn" onclick="toggleReplaySpeed()">⚡ Tốc độ 1x</button>
            <span id="replay-turn-chip" class="hub-chip">Hiệp 1 / ${Math.max(1, curFrames().length)}</span>
          </div>
        </div>
        ${bo3HeaderHtml}
        <div id="replay-stage-dynamic"></div>
        <div style="display:flex;gap:10px;justify-content:flex-end;margin-top:10px;flex-wrap:wrap;">
          <button id="replay-skip-btn" class="btn-rpg empower" style="${replay && replay.lock_skip ? 'display:none;' : ''}" onclick="jumpFinalReplay()">⏩ Bỏ Qua Đến Kết Quả</button>
          ${replay && replay.campaign && replay.winner_side === 1 && replay.has_next_node
            ? `<button id="replay-next-campaign-btn" class="btn-rpg empower" style="display:none;" onclick="continueNextCampaign(${replay.next_map_id}, ${replay.next_node_no}, false)">➡️ Đánh Tiếp Ải ${replay.next_map_id}-${replay.next_node_no}</button>
               ${replay.quick_clear_unlocked ? `<button id="replay-quicknext-campaign-btn" class="btn-sm" style="display:none;" onclick="continueNextCampaign(${replay.next_map_id}, ${replay.next_node_no}, true)">⚡ Nhanh Ải ${replay.next_map_id}-${replay.next_node_no}</button>` : ''}`
            : ''}
          <button class="btn-sm" onclick="closeReplayModal()">Đóng</button>
        </div>
      </div>`;

    function renderRoundPills() {
      const box = document.getElementById('bo3-round-pills');
      if (!box) return;
      box.innerHTML = rounds.map((r, rIdx) => {
        const resCls = r.winner_side === 1 ? 'won' : (r.winner_side === 2 ? 'lost' : '');
        const actCls = rIdx === activeRoundIdx ? 'active' : '';
        const badge = r.winner_side === 1 ? '✓' : (r.winner_side === 2 ? '✗' : '—');
        return `<button type="button" class="bo3-round-pill ${actCls} ${resCls}" onclick="switchBo3Round(${rIdx})">Ván ${r.round_no}: ${esc(r.label.replace('Đội ', ''))} (${badge})</button>`;
      }).join('');
    }

    function renderFrame(idx) {
      renderRoundPills();
      const rnd = curRound();
      const dyn = document.getElementById('replay-stage-dynamic');
      const turnChip = document.getElementById('replay-turn-chip');
      const skipBtn = document.getElementById('replay-skip-btn');
      const spdBtn = document.getElementById('replay-speed-btn');
      if (spdBtn) {
        spdBtn.textContent = `⚡ Tốc độ ${speedMult}x`;
        spdBtn.classList.toggle('active', speedMult === 2);
      }

      if (rnd.forfeit || !rnd.replay) {
        if (turnChip) turnChip.textContent = `Ván ${rnd.round_no}`;
        if (skipBtn) skipBtn.style.display = (!replay.lock_skip && isBo3 && activeRoundIdx < rounds.length - 1) ? '' : 'none';
        const showBanner = !isBo3 || activeRoundIdx === rounds.length - 1;
        const wonBanner = showBanner
          ? `<div class="combat-victory-banner ${replay.winner_side === 1 ? 'won' : 'lost'}">
               <div class="cvb-title">${replay.winner_side === 1 ? '🏆 CHIẾN THẮNG HUY HOÀNG!' : '💀 THẤT BẠI TRONG DANH DỰ'}</div>
               <div class="cvb-sub">${esc(summaryMsg)}</div>
             </div>`
          : '';
        if (dyn) {
          dyn.innerHTML = `<div class="replay-arena-backdrop" style="padding:28px;text-align:center;">
            <div style="font-size:15px;font-weight:800;color:#fde047;">${esc(rnd.note || 'Ván đấu kết thúc tự động')}</div>
          </div>${wonBanner}`;
        }
        return;
      }

      const rplay = rnd.replay;
      const frames = rplay.frames || [];
      const f = frames[idx] || null;
      const prevF = idx > 0 ? frames[idx - 1] : null;
      const isFinalRoundFrame = !f || idx >= frames.length - 1;
      if (skipBtn) skipBtn.style.display = replay.lock_skip ? 'none' : '';
      const isOverallFinal = isFinalRoundFrame && (!isBo3 || activeRoundIdx === rounds.length - 1);
      const p1Active = f ? f.p1_active : 0;
      const p2Active = f ? f.p2_active : 0;

      const calcDeltas = (units, snapArr, prevArr) => units.map((u, i) => {
        const curHp = snapArr ? Math.max(0, Number(snapArr[i].hp)) : Math.max(0, Number(u.hp));
        const oldHp = prevArr ? Math.max(0, Number(prevArr[i].hp)) : Math.max(0, Number(u.max_hp || u.hp));
        return idx > 0 ? Math.max(0, oldHp - curHp) : 0;
      });

      const p1Deltas = calcDeltas(rplay.p1_team, f ? f.p1 : null, prevF ? prevF.p1 : null);
      const p2Deltas = calcDeltas(rplay.p2_team, f ? f.p2 : null, prevF ? prevF.p2 : null);
      const p1TookDmg = p1Deltas.some(d => d > 0);
      const p2TookDmg = p2Deltas.some(d => d > 0);
      const stageShakeCls = (p1TookDmg || p2TookDmg) ? 'is-shaking' : '';

      const turnLogs = (f && f.logs) ? f.logs.join(' ') : '';
      const isCritTurn = /CHÍ MẠNG|CRIT|x1\.5|x2\.0/i.test(turnLogs);
      let beamHtml = '';
      if (idx > 0 && (p2TookDmg || p1TookDmg)) {
        const dirCls = p2TookDmg ? 'beam-l2r' : 'beam-r2l';
        const beamCol = isCritTurn ? '#fde047' : (p2TookDmg ? '#38bdf8' : '#f97316');
        beamHtml = `<div class="combat-energy-beam ${dirCls} ${isCritTurn ? 'is-crit' : ''}" style="--beam-col:${beamCol};"></div>`;
        if (window.DragonAudio) DragonAudio.play(isCritTurn ? 'crit' : 'hit');
      }

      const renderSide = (units, snapArr, prevArr, activeIdx, deltas, didAttack, sideDir) => units.map((u, i) => {
        const snap = snapArr ? snapArr[i] : { hp: u.hp, max_hp: u.max_hp, alive: u.hp > 0, titan_shield: u.titan_shield };
        const prevSnap = prevArr ? prevArr[i] : snap;
        const hp = Math.max(0, Number(snap.hp));
        const prevHp = Math.max(hp, Number(prevSnap.hp));
        const maxHp = Math.max(1, Number(snap.max_hp || u.max_hp));
        const pct = Math.min(100, Math.round((hp / maxHp) * 100));
        const trailPct = Math.min(100, Math.round((prevHp / maxHp) * 100));
        const barCls = pct <= 25 ? 'low' : (pct <= 55 ? 'mid' : '');
        const actCls = (snap.alive && i === activeIdx) ? 'active-fighter' : (!snap.alive ? 'ko' : '');
        const dmg = deltas[i] || 0;
        const hitCls = dmg > 0 ? 'is-hit' : '';
        const atkCls = (didAttack && snap.alive && i === activeIdx) ? (sideDir === 'right' ? 'is-attacking-right' : 'is-attacking-left') : '';
        const isBig = dmg >= maxHp * 0.22 || (dmg > 0 && isCritTurn);
        const dmgBadge = dmg > 0
          ? `<span class="combat-dmg-pop ${isBig ? 'crit' : ''}">${isBig ? '⚡ CRIT! ' : ''}-${fmtNum(dmg)}</span>`
          : '';
        return `
          <div class="fighter-card ${actCls} ${hitCls} ${atkCls}">
            ${dmgBadge}
            <img src="${esc(u.sprite)}" alt="${esc(u.name_vi)}" class="${u.is_shiny ? 'shiny-img' : ''}">
            <div style="flex:1;min-width:0;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:4px;">
                <span style="font-weight:900;font-size:12.5px;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(u.name_vi)}</span>
                <span style="font-size:11px;color:#fde047;">${snap.titan_shield ? '🛡️ ' : ''}Lv.${u.level} • ⚡${u.spd || 0}</span>
              </div>
              <div class="hp-track">
                <div class="hp-trail" style="width:${trailPct}%"></div>
                <div class="hp-fill ${barCls}" style="width:${pct}%"></div>
              </div>
              <div style="font-size:10.5px;color:#94a3b8;margin-top:2px;">❤️ ${fmtNum(hp)} / ${fmtNum(maxHp)} (${pct}%)</div>
            </div>
          </div>`;
      }).join('');

      const p1Html = renderSide(rplay.p1_team, f ? f.p1 : null, prevF ? prevF.p1 : null, p1Active, p1Deltas, p2TookDmg, 'right');
      const p2Html = renderSide(rplay.p2_team, f ? f.p2 : null, prevF ? prevF.p2 : null, p2Active, p2Deltas, p1TookDmg, 'left');

      const shownLogs = [];
      for (let k = 0; k <= idx && k < frames.length; k++) {
        (frames[k].logs || []).forEach(l => shownLogs.push(l));
      }
      const logsText = shownLogs.length ? shownLogs : (rplay.logs || []);
      const wonBanner = isOverallFinal
        ? `<div class="combat-victory-banner ${replay.winner_side === 1 ? 'won' : 'lost'}">
             <div class="cvb-title">
               ${replay.winner_side === 1 ? '🏆 CHIẾN THẮNG HUY HOÀNG!' : '💀 THẤT BẠI TRONG DANH DỰ'}
             </div>
             <div class="cvb-sub">${esc(summaryMsg)}${isBo3 ? '' : ` • Tổng ${rplay.turns} hiệp giao tranh`}</div>
           </div>`
        : (isFinalRoundFrame && isBo3
            ? `<div class="combat-victory-banner ${rnd.winner_side === 1 ? 'won' : 'lost'}" style="padding:8px 12px;">
                 <div class="cvb-sub">${esc(rnd.note)}</div>
               </div>`
            : '');

      if (turnChip) turnChip.textContent = `${isBo3 ? `Ván ${rnd.round_no} • ` : ''}Hiệp ${Math.min(idx + 1, Math.max(1, frames.length))} / ${Math.max(1, frames.length)}`;
      if (skipBtn) skipBtn.style.display = (replay.lock_skip || isOverallFinal) ? 'none' : '';
      const nextCampBtn = document.getElementById('replay-next-campaign-btn');
      const quickNextBtn = document.getElementById('replay-quicknext-campaign-btn');
      if (nextCampBtn) nextCampBtn.style.display = isOverallFinal ? '' : 'none';
      if (quickNextBtn) quickNextBtn.style.display = isOverallFinal ? '' : 'none';

      if (dyn) {
        dyn.innerHTML = `
          <div class="replay-arena-backdrop ${stageShakeCls}">
            ${beamHtml}
            <div class="replay-vs-grid" style="margin:0;position:relative;z-index:2;">
              <div>
                <div style="font-size:12px;font-weight:800;color:#6ee7b7;margin-bottom:6px;">🛡️ ${esc(rplay.p1_name)}</div>
                <div class="replay-side">${p1Html}</div>
              </div>
              <div style="display:flex;align-items:center;justify-content:center;">
                <div class="arena-vs-badge" style="width:54px;height:54px;font-size:20px;">VS</div>
              </div>
              <div>
                <div style="font-size:12px;font-weight:800;color:#fca5a5;margin-bottom:6px;">⚔️ ${esc(rplay.p2_name)}</div>
                <div class="replay-side">${p2Html}</div>
              </div>
            </div>
          </div>
          <div class="replay-log-box" id="replay-log-scroll">${logsText.map(l => `<div>${esc(l)}</div>`).join('')}</div>
          ${wonBanner}`;
      }

      const logBox = document.getElementById('replay-log-scroll');
      if (logBox) logBox.scrollTop = logBox.scrollHeight;

      if (isOverallFinal && replay.winner_side === 1) {
        if (window.DragonAudio) DragonAudio.play('ascend');
        if (window.DragonFX) DragonFX.burst(body.querySelector('.combat-victory-banner') || body, '#fde047', 30);
      }
    }

    window.switchBo3Round = function (rIdx) {
      if (REPLAY_TIMER) { clearTimeout(REPLAY_TIMER); clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
      activeRoundIdx = Math.max(0, Math.min(rounds.length - 1, Number(rIdx) || 0));
      frameIdx = 0;
      renderFrame(0);
      scheduleNext();
    };

    window.toggleReplaySpeed = function () {
      speedMult = speedMult === 1 ? 2 : 1;
      if (window.DragonAudio) DragonAudio.play('click');
      renderFrame(frameIdx);
      scheduleNext();
    };

    window.jumpFinalReplay = function () {
      if (REPLAY_TIMER) { clearTimeout(REPLAY_TIMER); clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
      activeRoundIdx = Math.max(0, rounds.length - 1);
      frameIdx = Math.max(0, curFrames().length - 1);
      renderFrame(frameIdx);
    };

    window.closeReplayModal = function () {
      if (REPLAY_TIMER) { clearTimeout(REPLAY_TIMER); clearInterval(REPLAY_TIMER); REPLAY_TIMER = null; }
      closeModal();
    };

    renderFrame(0);
    bg.classList.add('open');
    scheduleNext();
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
      <div class="sanctuary-subtabs" style="align-items:center;justify-content:space-between;">
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="island-pill ${COMBAT_SUBTAB === 'arena' ? 'active' : ''}" onclick="setCombatSubtab('arena')">Đấu Trường Bo3</button>
          <button class="island-pill ${COMBAT_SUBTAB === 'campaign' ? 'active' : ''}" onclick="setCombatSubtab('campaign')">🗺️ Chính Tuyến</button>
          <button class="island-pill ${COMBAT_SUBTAB === 'boss' ? 'active' : ''}" onclick="setCombatSubtab('boss')">Boss Thế Giới (${wb.hp_pct}%)</button>
          <button class="island-pill ${COMBAT_SUBTAB === 'dungeon' ? 'active' : ''}" onclick="setCombatSubtab('dungeon')">Phó Bản Tuần</button>
          <button class="island-pill ${COMBAT_SUBTAB === 'roguelike' ? 'active' : ''}" onclick="${rog && rog.enabled === false ? "DRFX.toast('🔒 Tính năng Tháp Mê Cung đang được tạm khóa để bảo trì & nâng cấp.', false)" : "setCombatSubtab('roguelike')"}" ${rog && rog.enabled === false ? 'style="opacity:0.55;" title="Tính năng đang tạm khóa"' : ''}>${rog && rog.enabled === false ? '🔒 Tháp Mê Cung' : 'Tháp Mê Cung'}</button>
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
          <span class="hub-chip">ELO: <b>${fmtNum(p.arena_elo)}</b></span>
          <span class="hub-chip">Thể Lực: <b>${ar.energy.energy}/${ar.energy.max_energy}</b></span>
          <button class="btn-sm sec" onclick="loadPortalCombat()">Làm Mới</button>
        </div>
      </div>`;

    if (COMBAT_SUBTAB === 'campaign') {
      root.innerHTML = `${topHtml}<div id="campaign-subtab-root" style="margin-top:12px;"><div class="live-card">⏳ Đang tải Chiến Dịch Chính Tuyến...</div></div>`;
      if (typeof window.loadCampaignSubtab === 'function') window.loadCampaignSubtab();
      return;
    }

    if (COMBAT_SUBTAB === 'arena') {
      const enRegen = ar.energy.energy < ar.energy.max_energy
        ? `<span data-combat-cd="${ar.energy.next_regen_in_sec}">${fmtCountdown(ar.energy.next_regen_in_sec)}</span>`
        : 'Đầy';

      const squads = Array.isArray(ar.squads) ? ar.squads : [];
      const squadDragons = Array.isArray(ar.squad_dragons) ? ar.squad_dragons : [];
      const orderStr = MATCH_SQUAD_ORDER.map((sqId, pos) => `Ván ${pos + 1}: <b>${SQUAD_SHORT[sqId]}</b>`).join(' → ');
      const leadSq = squads.find(s => s.squad_index === MATCH_SQUAD_ORDER[0]);
      const leadPreview = (leadSq && leadSq.slots) ? leadSq.slots.filter(Boolean) : (ar.team_preview || []);

      const teamPedestals = ar.team_ok
        ? `<div class="lobby-tcg-hand">
             ${leadPreview.map(d => {
               const els = (d.elements || []).slice(0, 3).map(e => `<span class="tcg-el-gem" style="width:16px;height:16px;font-size:9px;background:${esc(e.color || '#475569')};">${esc(e.emoji || '✨')}</span>`).join('');
               return `
               <div class="lobby-tcg-card" style="--card-col:${esc(d.rarity_color || '#f6d58e')};">
                 <div style="display:flex;justify-content:space-between;align-items:center;gap:3px;">
                   <div style="display:flex;gap:2px;">${els}</div>
                   <span style="font-size:9.5px;font-weight:900;color:#fde047;">Lv.${d.level}${d.stars ? ' ' + d.stars + '★' : ''}</span>
                 </div>
                 <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}" class="${d.is_shiny ? 'shiny-img' : ''}">
                 <div class="arena-unit-tag" style="max-width:116px;" title="${esc(d.name_vi)}">${esc(d.name_vi)}</div>
                 <div class="lobby-tcg-stats">
                   <span style="color:#fbbf24;">⚔️${fmtNum(d.atk || 0)}</span>
                   <span style="color:#38bdf8;">⚡${d.spd || 0}</span>
                 </div>
               </div>`;
             }).join('')}
           </div>`
        : `<div style="text-align:center;padding:18px;background:rgba(11,9,20,0.72);border-radius:14px;border:1px solid rgba(251,191,36,0.35);">
             <div style="color:#fbbf24;font-size:13px;margin-bottom:10px;">${esc(ar.team_error)}</div>
             <button class="btn-rpg empower" onclick="autoFixArenaTeam(this)">Auto Xếp Hợp Luật</button>
           </div>`;

      const resumeBannerHtml = ar.active_card_session
        ? `<div class="tcg-resume-banner">
             <div>
               <div style="font-weight:900;color:#fef08a;font-size:14px;">🃏 Bạn có trận Đấu Thẻ Bài đang dở với ${esc(ar.active_card_session.p2_name)}!</div>
               <div style="font-size:12px;color:#e2e8f0;margin-top:2px;">Tỉ số hiện tại: <b>${ar.active_card_session.p1_wins} - ${ar.active_card_session.p2_wins}</b> • Ván ${ar.active_card_session.round_no}/3</div>
             </div>
             <button class="btn-tcg-duel" onclick="resumeCardDuelPortal()">🃏 Tiếp Tục Trận Ngay</button>
           </div>`
        : '';

      const oppCards = ar.opponents.map(o => {
        const oid = esc(o.user_id_str || String(o.user_id));
        return `
        <div class="opp-card">
          <div>
            <div style="font-family:var(--font-display);font-weight:700;color:#fff;font-size:16px;">${esc(o.username)}</div>
            <div style="font-size:12px;color:#f6d58e;font-weight:700;">🏆 ${fmtNum(o.arena_elo)} ELO</div>
          </div>
          <div class="opp-card-actions">
            <button class="btn-tcg-duel" onclick="startCardDuelPortal('${oid}', this)" title="Cầm 4 thẻ kỹ năng &amp; đổi rồng chiến thuật từng lượt">🃏 Đấu Thẻ Bài</button>
            <button class="btn-sm sec" onclick="fightArenaPortal('${oid}', this)" title="Đánh tự động nhanh trên bàn đấu thẻ bài">⚡ Nhanh</button>
          </div>
        </div>`;
      }).join('');

      const slotSelectOpts = (selectedUid) => {
        const emptyOpt = `<option value="">-- Trống --</option>`;
        return emptyOpt + squadDragons.map(d => {
          const banMark = d.banned ? '🚫 ' : '';
          const starTxt = d.stars ? ` ${d.stars}★` : '';
          return `<option value="${esc(d.dragon_uid)}" ${d.dragon_uid === selectedUid ? 'selected' : ''}>${banMark}#${d.species_id} ${esc(d.name_vi)} (Lv.${d.level}${starTxt} • ⚡${d.spd} • ${fmtNum(d.cp)} CP)</option>`;
        }).join('');
      };

      const squadsBuilderHtml = `
        <div style="margin-top:16px;padding:16px;background:rgba(15,23,42,0.78);border:1px solid rgba(229,184,92,0.28);border-radius:16px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
            <div>
              <h3 style="font-family:var(--font-display);font-size:17.5px;color:#fef0c7;margin:0;">🛡️ Bố Trí 3 Đội Bo3 (Trước / Giữa / Sau • Tối Đa 9 Rồng)</h3>
              <div style="font-size:12px;color:#cbd5e1;margin-top:2px;">Thắng 2/3 ván sẽ thắng trận • Quét sạch 2-0 nhận <b style="color:#fde047;">+20% Vàng</b> • Thứ tự trận này: <span style="color:#6ee7b7;">${orderStr}</span></div>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button type="button" class="btn-sm sec" onclick="swapMatchOrder(0, 1)" title="Đảo vị trí Ván 1 và Ván 2 trước khi đánh">⇄ Đảo Trước↔Giữa</button>
              <button type="button" class="btn-sm sec" onclick="swapMatchOrder(1, 2)" title="Đảo vị trí Ván 2 và Ván 3 trước khi đánh">⇄ Đảo Giữa↔Sau</button>
              <button type="button" class="btn-sm sec" onclick="swapMatchOrder(0, 2)" title="Đảo vị trí Ván 1 và Ván 3 trước khi đánh">⇄ Đảo Trước↔Sau</button>
              <button type="button" class="btn-sm" onclick="autoFillBo3Squads(this)">⚡ Auto Xếp 9 Rồng</button>
              <button type="button" class="btn-rpg empower" onclick="saveBo3Squads(this)">💾 Lưu 3 Đội</button>
            </div>
          </div>
          <div class="bo3-squads-grid">
            ${[0, 1, 2].map(roundPos => {
              const sqIdx = MATCH_SQUAD_ORDER[roundPos];
              const sq = squads.find(s => s.squad_index === sqIdx) || { squad_index: sqIdx, name_vi: 'Đội ' + SQUAD_SHORT[sqIdx], total_power: 0, valid: true, error: '', slots: [null, null, null] };
              const roundTitles = ['Ván 1 · Tiên Phong', 'Ván 2 · Trung Quân', 'Ván 3 · Hậu Vệ'];
              return `
                <div class="bo3-squad-card ${sq.valid ? '' : 'invalid'}" data-sq-card="${sq.squad_index}">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
                    <div>
                      <div style="font-size:11px;font-weight:800;color:#e5b85c;text-transform:uppercase;">${roundTitles[roundPos]}</div>
                      <div style="font-family:var(--font-display);font-size:15px;color:#fff;font-weight:700;">${esc(sq.name_vi)}</div>
                    </div>
                    <span class="hub-chip">${fmtNum(sq.total_power)} CP</span>
                  </div>
                  ${[1, 2, 3].map(slIdx => {
                    const sl = (sq.slots && sq.slots[slIdx - 1]) || null;
                    return `
                      <div class="bo3-slot-row">
                        ${sl ? `<img src="${esc(sl.sprite)}" alt="${esc(sl.name_vi)}">` : '<span style="width:38px;text-align:center;color:#64748b;font-size:11px;">S' + slIdx + '</span>'}
                        <select class="bo3-slot-select" data-squad="${sq.squad_index}" data-slot="${slIdx}" onchange="onBo3SlotChange(this)">
                          ${slotSelectOpts(sl ? sl.dragon_uid : '')}
                        </select>
                      </div>`;
                  }).join('')}
                  ${sq.error ? `<div style="font-size:11px;color:#f87171;">⚠️ ${esc(sq.error)}</div>` : ''}
                </div>`;
            }).join('')}
          </div>
        </div>`;

      root.innerHTML = `
        ${topHtml}
        ${resumeBannerHtml}
        <div class="wg-stage-scene">
          <div class="wg-stage-bg" style="background-image:url('/static/img/world/island_volcanic.webp');"></div>
          <div class="wg-stage-scrim"></div>
          <div class="wg-stage-inner">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:8px;">
              <div>
                <h2 style="font-family:var(--font-display);font-size:23px;color:#fef0c7;margin:0;">🃏 Đấu Trường Thẻ Bài Bo3 — Luật Tuần ${esc(ar.week_id)}: ${esc(ar.rule_name)}</h2>
                <div style="font-size:12.5px;color:#d6d0e3;margin-top:3px;">${esc(ar.rule_desc)} • Đánh Thẻ Kỹ Năng theo lượt SPD • Hồi lượt: <b style="color:#f6d58e;">${enRegen}</b></div>
              </div>
              ${ar.energy.energy < ar.energy.max_energy ? `<button class="wg-cta-glass" onclick="refillArenaPortal(this)">Nạp Đầy Thể Lực (${ar.refill_gems} Gems)</button>` : ''}
            </div>

            <div class="arena-versus-stage">
              <div>
                <div style="text-align:center;font-size:11px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;color:#6ee7b7;margin-bottom:6px;">Bộ Bài Tiên Phong (Ván 1: ${SQUAD_SHORT[MATCH_SQUAD_ORDER[0]]})</div>
                ${teamPedestals}
              </div>

              <div class="arena-vs-emblem">
                <div class="arena-vs-badge">Bo3</div>
              </div>

              <div class="arena-bot-silhouette">
                <div style="font-size:11px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;color:#fca5a5;">Đấu Tập Bo3 Tức Thì</div>
                <div style="font-family:var(--font-display);font-size:18px;color:#fef0c7;">Vệ Binh Đấu Trường</div>
                <div class="arena-pad-ring enemy" style="margin:2px auto;"></div>
                <div style="font-size:12px;color:#b6aec4;text-align:center;">Thắng 2/3 ván trước Bot ngang cấp • Không tính ELO &amp; Đua Rồng (chỉ PvP mới tính)</div>
                <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:4px;">
                  <button class="btn-tcg-duel" onclick="startCardDuelPortal(null, this)">🃏 Đấu Thẻ Bài Bot</button>
                  <button class="btn-sm sec" onclick="fightArenaPortal(null, this)">⚡ Đánh Nhanh</button>
                </div>
              </div>
            </div>
            ${squadsBuilderHtml}
          </div>
        </div>

        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
          <h3 style="font-family:var(--font-display);font-size:18px;color:#fef0c7;margin:0;">Khiêu Chiến Bo3 Người Chơi</h3>
          <span style="font-size:12px;color:#94a3b8;">Hồi chiêu 30 phút/lần cùng 1 đối thủ</span>
        </div>
        <div class="bag-grid">${oppCards || '<div class="live-card">Chưa có đối thủ PvP khác.</div>'}</div>`;
      return;
    }

    if (COMBAT_SUBTAB === 'boss') {
      const lbRows = wb.leaderboard.map((r, i) => `
        <tr><td>#${i + 1}</td><td><b>${esc(r.username)}</b></td><td style="color:#f6d58e;font-weight:800;">${fmtNum(r.total_damage)}</td><td>${r.attacks_used} lượt</td></tr>`).join('');
      root.innerHTML = `
        ${topHtml}
        <div class="wg-stage-scene">
          <div class="wg-stage-bg" style="background-image:url('/static/img/world/island_eclipse.webp');"></div>
          <div class="wg-stage-scrim"></div>
          <div class="wg-stage-inner">
            <div class="boss-raid-grid">
              <div class="boss-pedestal-stage">
                <svg class="dc-rune-ring" style="width:220px;height:220px;color:${esc(wb.rarity_color)};opacity:0.32;" viewBox="0 0 160 160" fill="none" stroke="currentColor"><circle cx="80" cy="80" r="72" stroke-width="1.2" stroke-dasharray="5 6"/><circle cx="80" cy="80" r="54" stroke-width="1"/><polygon points="80,14 137,113 23,113" stroke-width="0.9"/><polygon points="80,146 23,47 137,47" stroke-width="0.9"/></svg>
                <img src="${esc(wb.sprite)}" alt="${esc(wb.boss_name)}" style="filter:drop-shadow(0 16px 26px rgba(0,0,0,0.85)) drop-shadow(0 0 28px ${esc(wb.rarity_color)}99);">
              </div>
              <div>
                <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
                  <div>
                    <div style="font-size:11px;font-weight:700;letter-spacing:0.1em;text-transform:uppercase;color:#f87171;">Boss Thế Giới Co-op Hôm Nay</div>
                    <h2 style="font-family:var(--font-display);font-size:28px;color:#fef0c7;margin:2px 0 0;">${esc(wb.boss_name)}</h2>
                  </div>
                  <span class="rar-pill" style="background:${wb.status === 'DEFEATED' ? '#34d399' : '#ef4444'};color:#0b0912;font-weight:800;">${esc(wb.status)}</span>
                </div>
                <div style="font-size:12.5px;color:#d6d0e3;margin:8px 0;">
                  Khắc chế x2.0 sát thương: ${wb.weak_elements.map(e => `<span class="el-mini" style="background:${esc(e.color)};">${esc(e.emoji)} ${esc(e.name_vi)}</span>`).join(' ') || 'Không'}
                </div>
                <div style="display:flex;justify-content:space-between;font-size:13px;margin-top:10px;font-variant-numeric:tabular-nums;">
                  <span>Sinh Lực Boss: <b style="color:#fca5a5;">${fmtNum(wb.current_hp)} / ${fmtNum(wb.max_hp)}</b></span>
                  <b style="color:#fef08a;">${wb.hp_pct}%</b>
                </div>
                <div class="boss-hp-shell"><div class="boss-hp-bar" style="width:${wb.hp_pct}%"></div></div>
                <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
                  <span class="hub-chip">Sát thương của bạn: <b>${fmtNum(wb.my_damage)}</b></span>
                  <span class="hub-chip">Lượt hôm nay: <b>${wb.attacks_left}/${wb.attacks_max}</b></span>
                  ${wb.cooldown_left > 0 ? `<span class="hub-chip">Hồi lượt: <b data-combat-cd="${wb.cooldown_left}">${fmtCountdown(wb.cooldown_left)}</b></span>` : ''}
                </div>
                <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:14px;">
                  ${wb.status === 'ACTIVE' ? `<button class="wg-cta-collect" ${wb.attacks_left <= 0 ? 'disabled' : ''} onclick="attackBossPortal(this)">Tấn Công Boss!</button>` : ''}
                  ${wb.can_claim_clear ? `<button class="btn-rpg feed" onclick="claimBossClearPortal(this)">Nhận Quà Hạ Boss</button>` : ''}
                  ${wb.already_claimed ? `<span class="hub-chip" style="color:#34d399;">Đã nhận quà hạ Boss hôm nay</span>` : ''}
                </div>
              </div>
            </div>
          </div>
        </div>
        <div class="live-card">
          <h2>Top Sát Thương Boss Hôm Nay</h2>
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
    if (rog && rog.enabled === false) {
      root.innerHTML = `
        ${topHtml}
        <div class="live-card" style="margin-top:16px;text-align:center;padding:32px 20px;">
          <h3 style="color:#fde047;margin:0 0 8px;">🔒 Tháp Mê Cung Đang Tạm Khóa</h3>
          <p style="color:#cbd5e1;font-size:13.5px;margin:0;">${esc(rog.locked_message || 'Tính năng Tháp Mê Cung đang được tạm khóa để bảo trì & nâng cấp. Hẹn gặp lại bạn sau!')}</p>
        </div>`;
      return;
    }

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

  window.onBo3SlotChange = function (sel) {
    const val = sel.value;
    if (!val) return;
    document.querySelectorAll('.bo3-slot-select').forEach(other => {
      if (other !== sel && other.value === val) {
        other.value = '';
      }
    });
  };

  window.swapMatchOrder = function (posA, posB) {
    const tmp = MATCH_SQUAD_ORDER[posA];
    MATCH_SQUAD_ORDER[posA] = MATCH_SQUAD_ORDER[posB];
    MATCH_SQUAD_ORDER[posB] = tmp;
    toast(`⇄ Thứ tự trận này: ${MATCH_SQUAD_ORDER.map(i => SQUAD_SHORT[i]).join(' → ')}`, true);
    renderCombatHub();
  };

  window.saveBo3Squads = async function (btn) {
    const payload = { 1: {}, 2: {}, 3: {} };
    document.querySelectorAll('.bo3-slot-select').forEach(sel => {
      const sq = sel.getAttribute('data-squad');
      const sl = sel.getAttribute('data-slot');
      if (sq && sl && payload[sq]) payload[sq][sl] = sel.value || '';
    });
    const res = await apiJson('/api/portal/me/arena/squads', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'save', squads: payload }),
    });
    if (!res.ok) { toast(res.error || 'Không thể lưu 3 đội hình!', false); return; }
    burst(btn, '🛡️', 10);
    toast(res.message, true);
    await Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.autoFillBo3Squads = async function (btn) {
    const res = await apiJson('/api/portal/me/arena/squads', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'auto_fill' }),
    });
    if (!res.ok) { toast(res.error || 'Không thể tự xếp 3 đội!', false); return; }
    burst(btn, '⚡', 10);
    toast(res.message, true);
    await Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.startCardDuelPortal = async function (targetUid, btn) {
    if (!window.DragonCardBattle || typeof window.DragonCardBattle.openInteractivePvP !== 'function') {
      return window.fightArenaPortal(targetUid, btn);
    }
    if (btn) burst(btn, '🃏', 10);
    await window.DragonCardBattle.openInteractivePvP({
      targetUid: targetUid ? String(targetUid) : null,
      squadOrder: MATCH_SQUAD_ORDER,
      onClose: () => {
        Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
      },
    });
  };

  window.resumeCardDuelPortal = async function () {
    const res = await apiJson('/api/portal/me/arena/card_battle/active');
    if (!res.ok || !res.active || !res.board) {
      toast('Không tìm thấy trận đấu đang dở.', false);
      await loadPortalCombat();
      return;
    }
    await window.DragonCardBattle.openInteractivePvP({
      existingBoard: res.board,
      onClose: () => {
        Promise.all([loadPortalCombat(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
      },
    });
  };

  window.fightArenaPortal = async function (targetUid, btn) {
    const res = await apiJson('/api/portal/me/arena/fight', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        target_user_id: targetUid ? String(targetUid) : null,
        squad_order: MATCH_SQUAD_ORDER,
      }),
    });
    if (!res.ok) { toast(res.error || 'Chưa thể xuất trận!', false); return; }
    burst(btn, '⚔️', 10);
    toast(res.message, res.won);
    openBattleReplayModal(res.replay, 'Đấu Trường Bo3 (Trước / Giữa / Sau)', res.message);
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
