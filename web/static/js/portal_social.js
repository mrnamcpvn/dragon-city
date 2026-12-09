/* Chặng 3: Alliance Tug-of-War, Heroic Race, Quests & Pass, Expeditions & Farm Raid Radar */
(function () {
  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson } = window.DRFX;

  let SOCIAL_DATA = null;
  let SOCIAL_SUBTAB = 'alliance';
  let SOCIAL_TICK_ID = null;

  function renderSocialGate() {
    const root = document.getElementById('social-hub-root');
    if (!root) return;
    root.innerHTML = `
      <div class="world-gate-card">
        <h2>🛡️ Bang Hội, Đua Rồng, Nhiệm Vụ, Thám Hiểm &amp; Trộm Vườn</h2>
        <p style="color:#cbd5e1;font-size:13.5px;margin-bottom:16px;">Gõ lệnh <code>/web</code> trong Discord rồi đăng nhập để tham gia Chiến Tuyến 2 Bang, theo dõi Đua Rồng Heroic, Điểm Danh 7 Ngày, Thám Hiểm &amp; Radar Trộm Vườn!</p>
        <div class="auth-bar" style="justify-content:center;">
          <input id="otp-in-social" class="otp-in" maxlength="6" placeholder="Nhập mã /web">
          <button class="btn-sm" onclick="submitOtpLogin('otp-in-social')">🔑 Đăng Nhập Ngay</button>
        </div>
      </div>`;
  }

  window.loadPortalSocial = async function loadPortalSocial() {
    const root = document.getElementById('social-hub-root');
    if (!root) return;
    const data = await apiJson('/api/portal/me/social');
    if (data.status === 401 || !data.ok) {
      renderSocialGate();
      return;
    }
    SOCIAL_DATA = data;
    renderSocialHub();
    ensureSocialTimer();
  };

  function ensureSocialTimer() {
    if (SOCIAL_TICK_ID) clearInterval(SOCIAL_TICK_ID);
    SOCIAL_TICK_ID = setInterval(() => {
      document.querySelectorAll('[data-social-cd]').forEach(el => {
        const cur = Number(el.getAttribute('data-social-cd') || 0);
        if (cur <= 0) { el.textContent = '00:00:00'; return; }
        const nxt = cur - 1;
        el.setAttribute('data-social-cd', String(nxt));
        el.textContent = fmtCountdown(nxt);
      });
    }, 1000);
  }

  window.setSocialSubtab = function (sub) {
    SOCIAL_SUBTAB = sub;
    renderSocialHub();
  };

  function renderSocialHub() {
    const root = document.getElementById('social-hub-root');
    if (!root || !SOCIAL_DATA) return;
    const p = SOCIAL_DATA.player;
    const al = SOCIAL_DATA.alliance;
    const rc = SOCIAL_DATA.race;
    const q = SOCIAL_DATA.quests;
    const ex = SOCIAL_DATA.expeditions;
    const rd = SOCIAL_DATA.raid;

    const topHtml = `
      <div class="sanctuary-subtabs" style="align-items:center;justify-content:space-between;">
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="island-pill ${SOCIAL_SUBTAB === 'alliance' ? 'active' : ''}" onclick="setSocialSubtab('alliance')">Bang Hội</button>
          <button class="island-pill ${SOCIAL_SUBTAB === 'race' ? 'active' : ''}" onclick="setSocialSubtab('race')">Đua Rồng</button>
          <button class="island-pill ${SOCIAL_SUBTAB === 'quests' ? 'active' : ''}" onclick="setSocialSubtab('quests')">Nhiệm Vụ (${q.total_claimable})</button>
          <button class="island-pill ${SOCIAL_SUBTAB === 'tavern' ? 'active' : ''}" onclick="setSocialSubtab('tavern')">🍺 Quán Rượu Ủy Thác</button>
          <button class="island-pill ${SOCIAL_SUBTAB === 'expeditions' ? 'active' : ''}" onclick="setSocialSubtab('expeditions')">Thám Hiểm (${ex.missions.length}/${ex.max_missions})</button>
          <button class="island-pill ${SOCIAL_SUBTAB === 'raid' ? 'active' : ''}" onclick="setSocialSubtab('raid')">Trộm Vườn (${rd.attacks_left})</button>
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
          <span class="hub-chip">Điểm danh: <b>${q.current_streak}/7</b></span>
          <span class="hub-chip">Trộm vườn: <b>${rd.attacks_left}/${rd.attacks_max}</b></span>
          <button class="btn-sm sec" onclick="loadPortalSocial()">Làm Mới</button>
        </div>
      </div>`;

    if (SOCIAL_SUBTAB === 'tavern') {
      root.innerHTML = `${topHtml}<div id="tavern-subtab-root"><div class="live-card">⏳ Đang tải Quán Rượu Ủy Thác...</div></div>`;
      if (typeof window.loadTavernSubtab === 'function') window.loadTavernSubtab();
      return;
    }

    if (SOCIAL_SUBTAB === 'alliance') {
      const fFire = al.factions.find(f => f.alliance_id === 'solar_vanguard') || al.factions[0];
      const fFrost = al.factions.find(f => f.alliance_id === 'frost_legion') || al.factions[1];
      const sumPts = Math.max(1, fFire.total_points + fFrost.total_points);
      const firePct = (fFire.total_points + fFrost.total_points) === 0 ? 50 : Math.max(12, Math.min(88, Math.round((fFire.total_points / sumPts) * 100)));

      const claimCard = al.claimable_cycle
        ? `<div class="coll-card claimable" style="margin-bottom:14px;">
             <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
               <div>
                 <h3 style="color:#fde047;margin:0;">🎁 Rương Bang Hội Chu Kỳ ${esc(al.claimable_cycle.cycle_id)} Đã Sẵn Sàng!</h3>
                 <div style="font-size:12.5px;color:#cbd5e1;margin-top:4px;">Điểm cá nhân: <b>${fmtNum(al.claimable_cycle.personal_points)}</b> • ${esc(al.claimable_cycle.tier_summary)}</div>
               </div>
               <button class="btn-hub-master" onclick="claimAllianceChestPortal('${esc(al.claimable_cycle.cycle_id)}', this)">🏆 Mở Rương Bang Ngay!</button>
             </div>
           </div>`
        : '';

      const facCards = al.factions.map(f => `
        <div class="live-card" style="border-color:${f.is_mine ? '#fde047' : 'rgba(255,255,255,0.12)'};">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <h3 style="margin:0;color:#fff;">${esc(f.emoji)} ${esc(f.name_vi)} ${f.is_mine ? '<span class="rar-pill" style="background:#34d399;font-size:10.5px;">BANG CỦA BẠN</span>' : ''}</h3>
            <span style="font-size:12px;color:#fde047;font-weight:800;">🏆 ${f.wins} thắng • ${f.member_count} TV</span>
          </div>
          <p style="font-size:12px;color:#94a3b8;margin:4px 0 8px;">${esc(f.motto_vi)}</p>
          <div style="font-size:14px;font-weight:900;color:#fde047;">Điểm chu kỳ: ${fmtNum(f.total_points)}</div>
          <div style="font-size:12px;color:#7dd3fc;margin-bottom:8px;">Mốc rương hiện tại: ${esc(f.current_tier_summary)}</div>
          ${!f.is_mine ? `<button class="btn-rpg empower" style="margin-bottom:10px;" onclick="joinAlliancePortal('${esc(f.alliance_id)}', this)">🛡️ Gia Nhập ${esc(f.name_vi)}</button>` : ''}
          <div style="font-size:12px;color:#cbd5e1;">
            ${f.members.slice(0, 8).map((m, idx) => `<div style="display:flex;justify-content:space-between;padding:3px 0;border-bottom:1px solid rgba(255,255,255,0.05);"><span>#${idx + 1} ${esc(m.username)}</span><b>${fmtNum(m.pts)} điểm</b></div>`).join('')}
          </div>
        </div>`).join('');

      root.innerHTML = `
        ${topHtml}
        ${claimCard}
        <div class="alliance-clash-stage">
          <div class="alliance-split-bg"><div class="side-fire"></div><div class="side-frost"></div></div>
          <div class="wg-stage-scrim"></div>
          <div class="wg-stage-inner">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
              <div>
                <div style="font-size:11px;font-weight:700;letter-spacing:0.12em;text-transform:uppercase;color:#f6d58e;">Chiến Tuyến Bang Hội • Chu Kỳ ${esc(al.cycle_id)}</div>
                <h2 style="font-family:var(--font-display);font-size:26px;color:#fef0c7;margin:2px 0 0;">${esc(al.theme_emoji)} ${esc(al.theme_name)}</h2>
              </div>
              <span class="hub-chip">Còn lại: <b data-social-cd="${al.remaining_sec}">${fmtCountdown(al.remaining_sec)}</b></span>
            </div>
            <p style="font-size:12.5px;color:#d6d0e3;margin-top:6px;">${esc(al.theme_desc)} (Đóng góp tối thiểu <b style="color:#f6d58e;">${al.min_personal_points}</b> điểm để mở Rương cuối chu kỳ)</p>
            <div style="display:flex;justify-content:space-between;align-items:center;margin-top:12px;font-family:var(--font-display);font-size:17px;font-weight:700;">
              <span style="color:#fdba74;">${esc(fFire.emoji)} ${esc(fFire.name_vi)}</span>
              <span style="color:#7dd3fc;">${esc(fFrost.name_vi)} ${esc(fFrost.emoji)}</span>
            </div>
            <div class="tug-bar-wrap" style="height:36px;margin-top:8px;">
              <div class="tug-fire" style="width:${firePct}%">${fmtNum(fFire.total_points)} điểm</div>
              <div class="tug-frost" style="width:${100 - firePct}%">${fmtNum(fFrost.total_points)} điểm</div>
            </div>
          </div>
        </div>
        <div class="live-grid">${facCards}</div>
        <div id="guild-expansion-root"><div class="live-card" style="margin-top:14px;">⏳ Đang tải Quỹ Bang, Mỏ Khoáng, Thần Thú &amp; Kỹ Năng Bang...</div></div>`;
      if (typeof window.loadGuildExpansionHub === 'function') window.loadGuildExpansionHub();
      return;
    }

    if (SOCIAL_SUBTAB === 'race') {
      if (!rc) {
        root.innerHTML = `${topHtml}<div class="live-card">Hiện chưa có mùa Heroic Race nào đang diễn ra.</div>`;
        return;
      }
      const mp = rc.my_progress;
      const myBox = mp
        ? `<div style="margin-top:10px;background:rgba(9,13,28,0.78);border-radius:14px;padding:12px 14px;">
             <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
               <div>
                 <div style="font-weight:900;color:#fde047;font-size:14.5px;">
                   ${mp.finished ? `🏆 ĐÃ VỀ ĐÍCH VÒNG ${rc.max_lap}!` : `📍 Vòng ${mp.lap}/${rc.max_lap} • Chặng ${mp.node}/${rc.nodes_per_lap}`}
                 </div>
                 ${!mp.finished ? `<div style="font-size:13px;color:#fff;margin-top:3px;">Nhiệm vụ: <b>${esc(mp.task_title)}</b> (${mp.current_count}/${mp.target_count}) • Pool: ${mp.pool_avail}/${mp.pool_cap}</div>` : ''}
               </div>
               ${!mp.finished ? `<button class="btn-rpg empower" onclick="skipRaceNodePortal(${mp.skip_gems}, this)">⚡ Nhảy Chặng (${mp.skip_gems} 💎)</button>` : ''}
             </div>
           </div>`
        : '';
      const lbRows = rc.leaderboard.map((r, i) => `
        <tr><td>#${i + 1}</td><td><b>${esc(r.username)}</b></td><td style="color:#f6d58e;font-weight:800;">Vòng ${r.lap} • Chặng ${r.node}</td><td>${r.finished_at ? '🏁 Về Đích' : `${Number(r.progress_count ?? r.current_count ?? 0)}/${Number(r.target_count ?? 1)}`}</td></tr>`).join('');

      const trackNodes = mp ? Array.from({ length: Number(rc.nodes_per_lap || 5) }, (_, idx) => {
        const n = idx + 1;
        const cls = mp.finished || n < mp.node ? 'done' : (n === mp.node ? 'curr' : '');
        return `<div class="race-node-pill ${cls}">Chặng ${n}${n === mp.node && !mp.finished ? ' • Đang đua' : (cls === 'done' ? ' ✓' : '')}</div>`;
      }).join('') : '';

      root.innerHTML = `
        ${topHtml}
        <div class="wg-stage-scene">
          <div class="wg-stage-bg" style="background-image:url('/static/img/world/island_meadow.webp');"></div>
          <div class="wg-stage-scrim"></div>
          <div class="wg-stage-inner">
            <div style="display:flex;gap:22px;align-items:center;flex-wrap:wrap;">
              <div style="position:relative;width:154px;height:154px;display:flex;align-items:center;justify-content:center;flex-shrink:0;">
                <svg class="dc-rune-ring" style="width:154px;height:154px;color:#f6d58e;opacity:0.35;" viewBox="0 0 160 160" fill="none" stroke="currentColor"><circle cx="80" cy="80" r="72" stroke-width="1.2" stroke-dasharray="5 6"/><circle cx="80" cy="80" r="54" stroke-width="1"/></svg>
                <img src="${esc(rc.heroic_sprite)}" alt="${esc(rc.heroic_name)}" style="width:136px;height:136px;object-fit:contain;position:relative;z-index:2;animation:wgDragonIdle 3s ease-in-out infinite;filter:drop-shadow(0 12px 20px rgba(0,0,0,0.8));">
              </div>
              <div style="flex:1;min-width:260px;">
                <div style="font-size:11px;font-weight:700;letter-spacing:0.12em;text-transform:uppercase;color:#f6d58e;">Giải Thưởng Quán Quân Heroic • ${rc.max_lap} Vòng (Mốc Vòng ${rc.qualify_lap || 1})</div>
                <h2 style="font-family:var(--font-display);font-size:25px;color:#fef0c7;margin:2px 0 4px;">Heroic Race Mùa ${rc.season_no} — #${esc(rc.heroic_id)} ${esc(rc.heroic_name)}</h2>
                <div style="font-size:12.5px;color:#d6d0e3;">Thời gian còn lại: <b style="color:#f6d58e;" data-social-cd="${rc.remaining_sec}">${fmtCountdown(rc.remaining_sec)}</b></div>
                ${trackNodes ? `<div class="race-track-nodes">${trackNodes}</div>` : ''}
                ${myBox}
              </div>
            </div>
          </div>
        </div>
        <div class="live-card">
          <h2>🏁 Bản Đồ Đường Đua &amp; Bảng Xếp Hạng</h2>
          ${window.DragonLivePro ? window.DragonLivePro.renderRaceVisualTrackHtml(rc) : `<table><thead><tr><th>#</th><th>Người Chơi</th><th>Tiến Độ</th><th>Trạng Thái</th></tr></thead><tbody>${lbRows}</tbody></table>`}
        </div>`;
      return;
    }

    if (SOCIAL_SUBTAB === 'quests') {
      const renderQ = (list) => list.map(it => `
        <div class="bag-tile" style="border-color:${it.claimable ? '#fde047' : 'rgba(255,255,255,0.1)'};">
          <div style="display:flex;justify-content:space-between;font-weight:900;color:#fff;font-size:13px;">
            <span>${esc(it.title_vi)}</span>
            <span style="color:${it.completed ? '#34d399' : '#fde047'};">${it.progress}/${it.target}</span>
          </div>
          <div class="cap-bar" style="margin:6px 0;"><div class="cap-fill" style="width:${Math.round((it.progress / Math.max(1, it.target)) * 100)}%"></div></div>
          <div style="font-size:11.5px;color:#cbd5e1;">${it.claimed ? '✅ Đã nhận' : esc(it.reward_text)}</div>
        </div>`).join('');

      root.innerHTML = `
        ${topHtml}
        <div class="live-card" style="margin-bottom:16px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;">
          <div>
            <h3 style="color:#fde047;margin:0;">📅 Điểm Danh 7 Ngày (Chuỗi: ${q.current_streak}/7) &amp; Dragon Pass (${q.pass_points}/${q.pass_max_points} XP)</h3>
            <div class="cap-bar" style="width:280px;max-width:100%;margin-top:8px;"><div class="cap-fill" style="width:${Math.min(100, Math.round((q.pass_points / Math.max(1, q.pass_max_points)) * 100))}%"></div></div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button class="btn-rpg ${q.checked_in_today ? '' : 'feed'}" ${q.checked_in_today ? 'disabled' : ''} onclick="checkinPortalQuests(this)">
              ${q.checked_in_today ? '✅ Đã Điểm Danh Hôm Nay' : `📅 Điểm Danh Ngày ${q.next_streak_day}`}
            </button>
            <button class="btn-hub-master" ${q.total_claimable > 0 ? '' : 'disabled'} onclick="claimAllPortalQuests(this)">
              🎁 Nhận Tất Cả (${q.total_claimable})
            </button>
          </div>
        </div>
        <h3 style="color:#38bdf8;margin-bottom:8px;">☀️ Nhiệm Vụ Hằng Ngày</h3>
        <div class="bag-grid" style="margin-bottom:16px;">${renderQ(q.daily)}</div>
        <h3 style="color:#c084fc;margin-bottom:8px;">📆 Nhiệm Vụ Tuần</h3>
        <div class="bag-grid" style="margin-bottom:16px;">${renderQ(q.weekly)}</div>
        <h3 style="color:#fde047;margin-bottom:8px;">🎖️ Dragon Pass Tháng (${q.pass_tiers.length} Mốc)</h3>
        <div class="bag-grid">
          ${q.pass_tiers.map(t => `
            <div class="bag-tile" style="border-color:${t.claimable ? '#fde047' : (t.claimed ? '#34d39955' : 'rgba(255,255,255,0.08)')};">
              <div style="font-weight:900;color:#fff;font-size:13px;">Mốc #${t.tier} (${t.points_required} XP)</div>
              <div style="font-size:11.5px;color:#fde047;margin-top:4px;">${esc(t.reward_text)}</div>
              <div style="font-size:11px;color:#94a3b8;margin-top:4px;">${t.claimed ? '✅ Đã nhận' : (t.claimable ? '🎁 Chờ nhận!' : '🔒 Chưa mở')}</div>
            </div>`).join('')}
        </div>`;
      return;
    }

    if (SOCIAL_SUBTAB === 'expeditions') {
      const activeHtml = ex.missions.length
        ? `<div class="prog-grid" style="margin-bottom:16px;">
             ${ex.missions.map(m => `
               <div class="coll-card ${m.ready ? 'claimable' : ''}">
                 <div style="display:flex;justify-content:space-between;align-items:center;">
                   <h4 style="margin:0;color:#fff;">${esc(m.zone_emoji)} ${esc(m.zone_name)} (${m.duration_h}h)</h4>
                   <span style="font-size:12px;color:#fde047;font-weight:800;" ${!m.ready ? `data-social-cd="${m.remaining_sec}"` : ''}>${m.ready ? '✅ Đã về!' : fmtCountdown(m.remaining_sec)}</span>
                 </div>
                 <div style="font-size:12px;color:#cbd5e1;">🐉 ${esc(m.dragon_names.join(', '))} • Bonus +${m.bonus_pct}%</div>
                 ${m.ready ? `<button class="btn-hub-master" onclick="claimExpeditionPortal(${m.mission_id}, this)">🎒 Thu Hoạch Chuyến Này!</button>` : ''}
               </div>`).join('')}
           </div>`
        : '';

      const zoneCards = ex.zones.map(z => `
        <div class="shop-card">
          <div>
            <h3 style="color:#fde047;margin:0 0 6px;">${esc(z.emoji)} ${esc(z.name_vi)}</h3>
            <p style="font-size:12px;color:#cbd5e1;margin-bottom:6px;">${esc(z.description_vi)}</p>
            <div style="font-size:11.5px;color:#7dd3fc;">Hệ ưu tiên: ${z.favored_elements.map(e => `${esc(e.emoji)} ${esc(e.name_vi)}`).join(' • ')}</div>
          </div>
          <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:6px;">
            ${[4, 8, 12].map(h => `<button class="btn-rpg empower" ${ex.missions.length >= ex.max_missions || ex.idle_available === 0 ? 'disabled' : ''} onclick="startExpeditionPortal('${esc(z.zone_id)}', ${h}, this)">🚀 ${h} giờ</button>`).join('')}
          </div>
        </div>`).join('');

      root.innerHTML = `
        ${topHtml}
        <div class="live-card" style="margin-bottom:14px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
          <span>🧭 Chuyến đang chạy: <b>${ex.missions.length}/${ex.max_missions}</b> • Rồng rảnh sẵn sàng: <b>${ex.idle_available}</b></span>
          ${ex.ready_count > 0 ? `<button class="btn-hub-master" onclick="claimExpeditionPortal(null, this)">🎒 Thu Hoạch Toàn Bộ (${ex.ready_count})</button>` : ''}
        </div>
        ${activeHtml}
        <div class="prog-grid">${zoneCards}</div>`;
      return;
    }

    // Phase 5: Neighbor Island Raid Radar Subtab
    const targetsHtml = rd.targets.map(t => {
      const tid = esc(t.user_id_str || String(t.user_id));
      const cardCls = t.is_revenge ? 'revenge' : (t.can_raid ? 'raidable' : '');
      const pillCls = t.is_revenge ? 'revenge' : (t.can_raid ? 'ok' : 'shielded');
      return `
        <div class="raid-island-card ${cardCls}">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <button type="button" class="player-link-btn" style="color:#fff;font-size:15px;" onclick="openPlayerProfile('${tid}')">
              ${t.is_revenge ? '🔥 ' : '🏝️ '}${esc(t.username)}
            </button>
            <span class="raid-status-pill ${pillCls}">${t.is_revenge ? '⚔️ Báo Thù' : (t.can_raid ? '🟢 Mở Cửa' : '🛡️ Đang Bảo Vệ')}</span>
          </div>
          <div style="font-size:12px;color:${t.can_raid ? '#6ee7b7' : '#94a3b8'};">${esc(t.status_note)}</div>
          <div style="display:grid;grid-template-columns:1fr auto;gap:8px;margin-top:auto;">
            <button class="${t.can_raid ? (t.is_revenge ? 'btn-rpg recall' : 'btn-tcg-duel') : 'btn-sm sec'}" style="width:100%;" ${t.can_raid && rd.attacks_left > 0 ? '' : 'disabled'} onclick="attackRaidPortal('${tid}', this)">
              ${t.is_revenge ? '⚔️ Lẻn Báo Thù Ngay' : '🥷 Lẻn Trộm Trái Cây'}
            </button>
            <button type="button" class="btn-sm sec" onclick="openPlayerProfile('${tid}')" title="Soi hồ sơ láng giềng">👤</button>
          </div>
        </div>`;
    }).join('');

    root.innerHTML = `
      ${topHtml}
      <div class="raid-radar-hero">
        <div>
          <div style="font-size:11px;font-weight:900;letter-spacing:0.1em;text-transform:uppercase;color:#34d399;">📡 Radar Đảo Láng Giềng</div>
          <h3 style="font-family:var(--font-display);font-size:21px;color:#fef0c7;margin:2px 0 6px;">Trộm Vườn &amp; Phòng Thủ Nông Trại</h3>
          <div style="display:flex;gap:8px;flex-wrap:wrap;font-size:12.5px;color:#cbd5e1;">
            <span class="hub-chip">🐉 Rồng gác vườn: <b>${esc(rd.guard_dragon.name_vi)} (Lv.${rd.guard_dragon.level})</b></span>
            <span class="hub-chip">🛡️ Khiên: ${rd.shield_remaining_sec > 0 ? `<b style="color:#34d399;" data-social-cd="${rd.shield_remaining_sec}">${fmtCountdown(rd.shield_remaining_sec)}</b>` : '<b style="color:#fbbf24;">Chưa bật Khiên</b>'}</span>
            <span class="hub-chip">🥷 Lượt trộm: <b>${rd.attacks_left}/${rd.attacks_max}</b></span>
          </div>
        </div>
        <button class="btn-rpg hab" ${rd.purchased_shield_remaining_sec > 0 ? 'disabled' : ''} onclick="buyRaidShieldPortal(this)">
          ${rd.purchased_shield_remaining_sec > 0 ? '🛡️ Đang có Khiên' : '🛡️ Mua Khiên 8h (5 💎)'}
        </button>
      </div>
      <div class="raid-radar-grid">${targetsHtml || '<div class="live-card">Chưa có nhà hàng xóm nào để do thám.</div>'}</div>`;
  }

  window.joinAlliancePortal = async function (alliance_id, btn) {
    if (!confirm('Xác nhận gia nhập bang hội này (lưu ý đổi bang có cooldown 7 ngày)?')) return;
    const res = await apiJson('/api/portal/me/alliance/join', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ alliance_id }),
    });
    if (!res.ok) { toast(res.error || 'Không thể gia nhập bang!', false); return; }
    burst(btn, '🛡️', 12);
    toast(res.message, true);
    await loadPortalSocial();
  };

  window.claimAllianceChestPortal = async function (cycle_id, btn) {
    const res = await apiJson('/api/portal/me/alliance/claim', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ cycle_id }),
    });
    if (!res.ok) { toast(res.error || 'Chưa thể mở rương!', false); return; }
    burst(btn, '🏆', 14);
    toast(res.message, true);
    await Promise.all([loadPortalSocial(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.skipRaceNodePortal = async function (costGems, btn) {
    if (!confirm(`Dùng ${costGems} 💎 để nhảy qua chặng Đua Rồng hiện tại?`)) return;
    const res = await apiJson('/api/portal/me/race/skip', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Nhảy chặng thất bại!', false); return; }
    burst(btn, '⚡', 12);
    toast(res.message, true);
    await Promise.all([loadPortalSocial(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.checkinPortalQuests = async function (btn) {
    const res = await apiJson('/api/portal/me/quests/checkin', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Điểm danh thất bại!', false); return; }
    burst(btn, '📅', 12);
    toast(res.message, true);
    await Promise.all([loadPortalSocial(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.claimAllPortalQuests = async function (btn) {
    const res = await apiJson('/api/portal/me/quests/claim_all', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Chưa có nhiệm vụ để nhận!', false); return; }
    burst(btn, '🎁', 14);
    toast(res.message, true);
    await Promise.all([loadPortalSocial(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.startExpeditionPortal = async function (zone_id, duration_h, btn) {
    const res = await apiJson('/api/portal/me/expeditions/start', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ zone_id, duration_h }),
    });
    if (!res.ok) { toast(res.error || 'Không thể cử đội đi!', false); return; }
    burst(btn, '🧭', 10);
    toast(res.message, true);
    await loadPortalSocial();
  };

  window.claimExpeditionPortal = async function (mission_id, btn) {
    const res = await apiJson('/api/portal/me/expeditions/claim', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mission_id }),
    });
    if (!res.ok) { toast(res.error || 'Chưa thể thu hoạch!', false); return; }
    burst(btn, '🎒', 12);
    toast(res.message, true);
    await Promise.all([loadPortalSocial(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.attackRaidPortal = async function (target_id, btn) {
    const res = await apiJson('/api/portal/me/raid/attack', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ target_id: String(target_id || '') }),
    });
    if (!res.ok) { toast(res.error || 'Không thể lẻn vào vườn!', false); return; }
    burst(btn, res.outcome === 'SUCCESS' ? '🍖' : '🚨', 12);
    toast(res.message, res.outcome === 'SUCCESS');
    await Promise.all([loadPortalSocial(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.buyRaidShieldPortal = async function (btn) {
    if (!confirm('Dùng 5 💎 để mua Khiên Bảo Vệ Vườn trong 8 giờ?')) return;
    const res = await apiJson('/api/portal/me/raid/shield', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Mua khiên thất bại!', false); return; }
    burst(btn, '🛡️', 10);
    toast(res.message, true);
    await Promise.all([loadPortalSocial(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };
})();
