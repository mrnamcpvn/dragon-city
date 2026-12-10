/* Phase 3 & 5: 3D Top-3 Podium Leaderboards, Interactive Heroic Race Track & Player Profile Modal */
(function () {
  'use strict';

  const { esc, fmtNum, toast, apiJson } = window.DRFX;

  function renderPodium(items, { getName, getUid, getMetric, getSub, getAvatar }) {
    if (!items || !items.length) return '';
    // Architectural podium order: #2 (left), #1 (elevated center), #3 (right)
    const slots = [
      { rank: 2, item: items[1], crown: '🥈' },
      { rank: 1, item: items[0], crown: '👑' },
      { rank: 3, item: items[2], crown: '🥉' },
    ].filter(s => s.item);

    return `
      <div class="bxh-podium">
        ${slots.map(s => {
          const it = s.item;
          const uid = getUid ? getUid(it) : '';
          const name = getName(it);
          const av = getAvatar ? getAvatar(it) : '';
          const nameHtml = uid
            ? `<button type="button" class="player-link-btn podium-name" style="margin:0 auto;" onclick="openPlayerProfile('${esc(uid)}')">${esc(name)}</button>`
            : `<div class="podium-name">${esc(name)}</div>`;
          return `
            <div class="podium-slot rank-${s.rank}">
              <div class="podium-crown">${s.crown}</div>
              ${av ? `<img class="podium-avatar" src="${esc(av)}" alt="${esc(name)}">` : ''}
              ${nameHtml}
              <div class="podium-metric">${getMetric(it)}</div>
              <div class="podium-sub">${getSub ? getSub(it) : ''}</div>
            </div>`;
        }).join('')}
      </div>`;
  }

  function renderRaceVisualTrackHtml(race) {
    if (!race) return '<p style="color:#94a3b8;font-size:13px;">Hiện chưa có mùa Heroic Race nào đang diễn ra.</p>';
    const maxLap = Math.max(1, Number(race.max_lap || 5));
    const nodesPerLap = Math.max(1, Number(race.nodes_per_lap || 5));
    const totalSteps = maxLap * nodesPerLap;
    const lb = race.leaderboard || [];

    const lanesHtml = lb.slice(0, 8).map((r, idx) => {
      const doneSteps = r.finished_at
        ? totalSteps
        : Math.max(1, (Number(r.lap || 1) - 1) * nodesPerLap + (Number(r.node || 1) - 1) + (Number(r.progress_count || 0) / Math.max(1, Number(r.target_count || 1))));
      const pct = Math.min(100, Math.max(4, Math.round((doneSteps / totalSteps) * 100)));
      const uid = r.user_id_str || (r.user_id != null ? String(r.user_id) : '');
      const medal = idx === 0 ? '👑' : (idx === 1 ? '🥈' : (idx === 2 ? '🥉' : `#${idx + 1}`));
      return `
        <div class="race-racer-row">
          <div style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
            <span style="margin-right:4px;">${medal}</span>
            ${uid ? `<button type="button" class="player-link-btn" style="color:#fff;font-size:12px;" onclick="openPlayerProfile('${esc(uid)}')">${esc(r.username)}</button>` : `<b>${esc(r.username)}</b>`}
          </div>
          <div class="race-lane-bar" title="Vòng ${r.lap}/${maxLap} • Chặng ${r.node} (${pct}%)">
            <div class="race-lane-prog" style="width:${pct}%"></div>
            <div class="race-lane-dot" style="left:${pct}%;">${idx === 0 ? '🐉' : '⚡'}</div>
          </div>
          <div style="text-align:right;font-size:11px;font-weight:800;color:#fde047;white-space:nowrap;">
            ${r.finished_at ? '🏁 Đích' : `V${r.lap}·C${r.node}`}
          </div>
        </div>`;
    }).join('');

    return `
      <div class="race-visual-track">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:12px;">
            <img src="${esc(race.heroic_sprite)}" style="width:68px;height:68px;object-fit:contain;filter:drop-shadow(0 8px 14px rgba(0,0,0,0.75));">
            <div>
              <div style="font-size:10.5px;font-weight:900;color:#fde047;letter-spacing:0.08em;text-transform:uppercase;">Heroic Race Mùa #${race.season_no}</div>
              <div style="font-family:var(--font-display);font-size:17px;font-weight:700;color:#fff;">🏆 ${esc(race.heroic_name)}</div>
              <div style="font-size:11.5px;color:#7dd3fc;">${maxLap} Vòng (Mốc đủ điều kiện: Vòng ${race.qualify_lap || 1}) • ${lb.length} tay đua</div>
            </div>
          </div>
          <span class="hub-chip">🏁 Đích Vòng ${maxLap}</span>
        </div>
        <div class="race-racer-lanes">${lanesHtml || '<div style="color:#94a3b8;font-size:12px;">Chưa có tay đua nào.</div>'}</div>
      </div>`;
  }

  function renderLivePro(data) {
    // 0. Monthly Donate Leaderboard (3D Podium + End-of-Month Rewards + Prev Month Honors)
    const donateBox = document.getElementById('monthly-donate-box');
    const md = data.monthly_donate;
    if (donateBox && md) {
      const rows = md.leaderboard || [];
      const endsSec = Math.max(0, Number(md.ends_in_sec || 0));
      const dLeft = Math.floor(endsSec / 86400);
      const hLeft = Math.floor((endsSec % 86400) / 3600);
      const endsLabel = dLeft > 0 ? `Còn ${dLeft} ngày ${hLeft} giờ` : `Còn ${hLeft} giờ`;
      const metaBar = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:10px;font-size:12px;">
          <span class="hub-chip" style="color:#fde047;">📅 Tháng <b>${esc(md.month_label || md.month_key || '')}</b> • ⏳ ${esc(endsLabel)}</span>
          <span class="hub-chip" style="color:#7dd3fc;">💎 Tổng nạp tháng: <b>${fmtNum(md.total_gems || 0)}</b></span>
        </div>`;

      const rewardsHtml = Array.isArray(md.rewards_preview) && md.rewards_preview.length
        ? `<div style="margin-top:10px;padding:10px 12px;border-radius:12px;background:rgba(245,158,11,0.09);border:1px solid rgba(251,191,36,0.28);font-size:11.5px;line-height:1.55;color:#e2e8f0;">
             <div style="font-weight:900;color:#fde047;margin-bottom:4px;">🎁 Quà Vinh Danh Cuối Tháng (Reset 00:00 Ngày 1)</div>
             ${md.rewards_preview.map(rw => `<div>${esc(rw.medal)} <b style="color:#fef08a;">Top ${rw.rank} (${esc(rw.title_vi)}):</b> ${esc(rw.summary_vi)}</div>`).join('')}
           </div>`
        : '';

      const prev = md.prev_month;
      const prevHtml = prev && Array.isArray(prev.top3) && prev.top3.length
        ? `<div style="margin-top:8px;font-size:11.5px;color:#94a3b8;">
             🏆 <b>Tháng trước (${esc(prev.month_label)}):</b>
             ${prev.top3.map(p => `${p.rank === 1 ? '👑' : (p.rank === 2 ? '🥈' : '🥉')} <b style="color:#e2e8f0;">${esc(p.username)}</b> (${fmtNum(p.donated_gems)}💎)`).join(' • ')}
           </div>`
        : '';

      if (!rows.length) {
        donateBox.innerHTML = `${metaBar}<p style="color:#94a3b8;font-size:13px;margin:8px 0;">Chưa có lượt donate nào trong tháng ${esc(md.month_label || '')} — hãy là người mở hàng!</p>${rewardsHtml}${prevHtml}`;
      } else {
        const podium = renderPodium(rows, {
          getName: r => r.username || `Player ${r.user_id}`,
          getUid: r => r.user_id_str || String(r.user_id),
          getMetric: r => `💎 ${fmtNum(r.donated_gems)}`,
          getSub: r => r.vip_badge || `VIP ${r.vip_level || 0}`,
        });
        const maxG = Math.max(1, Number((rows[0] && rows[0].donated_gems) || 1));
        const rest = rows.slice(3).map((r, idx) => {
          const uid = esc(r.user_id_str || String(r.user_id));
          const pct = Math.min(100, Math.round((Number(r.donated_gems || 0) / maxG) * 100));
          return `
            <div class="bxh-rank-row" style="flex-direction:column;align-items:stretch;gap:4px;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                <div style="display:flex;align-items:center;gap:8px;min-width:0;">
                  <span class="bxh-rank-num">#${idx + 4}</span>
                  <button type="button" class="player-link-btn" style="color:#fff;font-size:13px;" onclick="openPlayerProfile('${uid}')">${esc(r.username || r.user_id)}</button>
                  ${r.vip_badge ? `<span style="font-size:11px;color:#fde047;">${esc(r.vip_badge)}</span>` : ''}
                </div>
                <span style="font-weight:900;color:#38bdf8;font-size:13px;font-variant-numeric:tabular-nums;">💎 ${fmtNum(r.donated_gems)}</span>
              </div>
              <div class="cap-bar" style="height:4px;margin:0;"><div class="cap-fill" style="width:${pct}%;background:linear-gradient(90deg,#38bdf8,#facc15);"></div></div>
            </div>`;
        }).join('');
        donateBox.innerHTML = `${metaBar}${podium}${rest ? `<div class="bxh-rank-list">${rest}</div>` : ''}${rewardsHtml}${prevHtml}`;
      }
    }

    // 1. ELO Podium & Ranked Cards
    const eloBox = document.getElementById('elo-box');
    const players = data.players || [];
    if (eloBox) {
      if (!players.length) {
        eloBox.innerHTML = '<p style="color:#94a3b8;">Chưa có người chơi nào khởi tạo đảo.</p>';
      } else {
        const podium = renderPodium(players, {
          getName: p => p.username || `Player ${p.user_id}`,
          getUid: p => p.user_id_str || String(p.user_id),
          getMetric: p => `🏆 ${fmtNum(p.arena_elo)} ELO`,
          getSub: p => `🐉 ${p.dragon_count} rồng${p.alliance_id === 'solar_vanguard' ? ' • 🔥' : (p.alliance_id === 'frost_legion' ? ' • ❄️' : '')}`,
          getAvatar: p => (p.custom_team && p.custom_team[0] && p.custom_team[0].sprite) || '',
        });
        const rest = players.slice(3).map((p, idx) => {
          const uid = esc(p.user_id_str || String(p.user_id));
          const teamImgs = (p.custom_team || []).slice(0, 3).map(t =>
            t.sprite ? `<img src="${esc(t.sprite)}" title="${esc(t.name_vi)} Lv.${t.level}" alt="">` : ''
          ).join('');
          return `
            <div class="bxh-rank-row">
              <div style="display:flex;align-items:center;gap:8px;min-width:0;">
                <span class="bxh-rank-num">#${idx + 4}</span>
                <button type="button" class="player-link-btn" style="color:#fff;font-size:13px;" onclick="openPlayerProfile('${uid}')">${esc(p.username || p.user_id)}</button>
                <span style="font-size:11px;color:#94a3b8;">🐉${p.dragon_count}</span>
              </div>
              <div style="display:flex;align-items:center;gap:10px;">
                <div class="bxh-mini-sprites">${teamImgs}</div>
                <span style="font-weight:900;color:#fde047;font-size:13px;font-variant-numeric:tabular-nums;">${fmtNum(p.arena_elo)}</span>
              </div>
            </div>`;
        }).join('');
        eloBox.innerHTML = `${podium}<div class="bxh-rank-list">${rest}</div>`;
      }
    }

    // 2. Heroic Race Live Visual Track
    const raceBox = document.getElementById('race-box');
    if (raceBox) {
      raceBox.innerHTML = renderRaceVisualTrackHtml(data.race);
    }

    // 3. Top Dragons Podium & Cards
    const tdBox = document.getElementById('top-dragons-box');
    const topDragons = data.top_dragons || [];
    if (tdBox) {
      if (!topDragons.length) {
        tdBox.innerHTML = '<p style="color:#94a3b8;">Chưa có dữ liệu rồng.</p>';
      } else {
        const podium = renderPodium(topDragons, {
          getName: d => `${d.name_vi}${d.is_shiny ? ' ✨' : ''}`,
          getUid: d => d.owner_id_str || '',
          getMetric: d => `💥 ${fmtNum(d.power)}`,
          getSub: d => `Lv.${d.level}${d.stars ? ` ${d.stars}★` : ''} • ${d.owner_name}`,
          getAvatar: d => d.sprite || '',
        });
        const rest = topDragons.slice(3, 12).map((d, idx) => {
          const rkBadge = d.rank_code && d.rank_code !== 'UNRANKED' && window.DRCrest
            ? window.DRCrest.renderBadge({ code: d.rank_code, major_key: d.rank_major_key, name_vi: d.rank_name_vi, short_label: d.rank_short, division_roman: d.rank_division_roman, color_primary: d.rank_color }, { short: true, size: 14 })
            : '';
          return `
            <div class="bxh-rank-row">
              <div style="display:flex;align-items:center;gap:8px;min-width:0;">
                <span class="bxh-rank-num">#${idx + 4}</span>
                <img src="${esc(d.sprite)}" style="width:32px;height:32px;object-fit:contain;flex-shrink:0;" alt="">
                <div style="min-width:0;">
                  <div style="font-weight:800;font-size:12.5px;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">
                    ${esc(d.name_vi)} <span style="color:${esc(d.rarity_color)};">(${esc(d.rarity)})</span> ${rkBadge}
                  </div>
                  <div style="font-size:11px;color:#94a3b8;">Lv.${d.level}${d.stars ? ` • ${d.stars}★` : ''} • ${d.owner_id_str ? `<button type="button" class="player-link-btn" style="font-size:11px;color:#7dd3fc;" onclick="openPlayerProfile('${esc(d.owner_id_str)}')">${esc(d.owner_name)}</button>` : esc(d.owner_name)}</div>
                </div>
              </div>
              <span style="font-weight:900;color:#fde047;font-size:13px;font-variant-numeric:tabular-nums;">${fmtNum(d.power)}</span>
            </div>`;
        }).join('');
        tdBox.innerHTML = `${podium}<div class="bxh-rank-list">${rest}</div>`;
      }
    }

    // 4. Collectors Podium & Cards
    const colBox = document.getElementById('collectors-box');
    const collectors = data.top_collectors || [];
    if (colBox) {
      if (!collectors.length) {
        colBox.innerHTML = '<p style="color:#94a3b8;">Chưa có dữ liệu sưu tập.</p>';
      } else {
        const podium = renderPodium(collectors, {
          getName: c => c.username,
          getUid: c => c.user_id_str || '',
          getMetric: c => `📚 ${c.unique_species} Loài`,
          getSub: c => `🐉 ${c.total_dragons} rồng${c.shiny_count ? ` • ✨${c.shiny_count}` : ''}`,
        });
        const rest = collectors.slice(3, 13).map((c, idx) => `
          <div class="bxh-rank-row">
            <div style="display:flex;align-items:center;gap:8px;">
              <span class="bxh-rank-num">#${idx + 4}</span>
              ${c.user_id_str
                ? `<button type="button" class="player-link-btn" style="color:#fff;font-size:13px;" onclick="openPlayerProfile('${esc(c.user_id_str)}')">${esc(c.username)}</button>`
                : `<b>${esc(c.username)}</b>`}
              ${c.shiny_count ? `<span style="font-size:11px;color:#fde047;">✨${c.shiny_count}</span>` : ''}
            </div>
            <div style="display:flex;gap:10px;font-size:12px;">
              <span style="color:#7dd3fc;font-weight:800;">📚 ${c.unique_species} loài</span>
              <span style="color:#fbbf24;font-weight:800;">⚔️ ${fmtNum(c.top3_power)}</span>
            </div>
          </div>`).join('');
        colBox.innerHTML = `${podium}<div class="bxh-rank-list">${rest}</div>`;
      }
    }

    // 5. Top Teams Ranked Cards
    const ttBox = document.getElementById('top-teams-box');
    const topTeams = data.top_teams || [];
    if (ttBox) {
      const maxP = Math.max(1, Number((topTeams[0] && topTeams[0].top3_power) || 1));
      ttBox.innerHTML = topTeams.length
        ? `<div class="bxh-rank-list">${topTeams.slice(0, 10).map((t, idx) => {
            const pct = Math.min(100, Math.round((Number(t.top3_power || 0) / maxP) * 100));
            const medal = idx === 0 ? '🥇' : (idx === 1 ? '🥈' : (idx === 2 ? '🥉' : `#${idx + 1}`));
            return `
              <div class="bxh-rank-row" style="flex-direction:column;align-items:stretch;gap:5px;">
                <div style="display:flex;justify-content:space-between;align-items:center;">
                  <div style="display:flex;align-items:center;gap:8px;">
                    <span class="bxh-rank-num">${medal}</span>
                    ${t.user_id_str
                      ? `<button type="button" class="player-link-btn" style="color:#fff;font-size:13px;" onclick="openPlayerProfile('${esc(t.user_id_str)}')">${esc(t.username)}</button>`
                      : `<b>${esc(t.username)}</b>`}
                    <span style="font-size:11px;color:#94a3b8;">${t.best_dragon_name ? `• ${esc(t.best_dragon_name)} Lv.${t.best_dragon_level}` : ''}</span>
                  </div>
                  <span style="font-weight:900;color:#fde047;font-size:13px;">${fmtNum(t.top3_power)}</span>
                </div>
                <div class="cap-bar" style="height:5px;margin:0;"><div class="cap-fill" style="width:${pct}%"></div></div>
              </div>`;
          }).join('')}</div>`
        : '<p style="color:#94a3b8;">Chưa có dữ liệu đội hình.</p>';
    }

    // 6. Alliance Live Tug-of-War
    const allBox = document.getElementById('alliance-live-box');
    const al = data.alliance;
    if (allBox) {
      if (!al || !al.factions || al.factions.length < 2) {
        allBox.innerHTML = '<p style="color:#94a3b8;">Chưa có dữ liệu Bang Hội.</p>';
      } else {
        const f1 = al.factions.find(f => f.alliance_id === 'solar_vanguard') || al.factions[0];
        const f2 = al.factions.find(f => f.alliance_id === 'frost_legion') || al.factions[1];
        const tot = Math.max(1, f1.total_points + f2.total_points);
        const f1Pct = (f1.total_points + f2.total_points) === 0 ? 50 : Math.max(15, Math.min(85, Math.round((f1.total_points / tot) * 100)));
        allBox.innerHTML = `
          <div style="font-size:12.5px;color:#cbd5e1;margin-bottom:8px;">
            ${esc(al.theme_emoji)} Chu kỳ <strong>${esc(al.cycle_id)}</strong>: <strong style="color:#fde047;">${esc(al.theme_name)}</strong>
          </div>
          <div class="tug-bar-wrap" style="height:26px;margin:8px 0 12px;">
            <div class="tug-fire" style="width:${f1Pct}%;font-size:11.5px;font-weight:900;display:flex;align-items:center;justify-content:center;">${esc(f1.emoji)} ${fmtNum(f1.total_points)}</div>
            <div class="tug-frost" style="width:${100 - f1Pct}%;font-size:11.5px;font-weight:900;display:flex;align-items:center;justify-content:center;">${fmtNum(f2.total_points)} ${esc(f2.emoji)}</div>
          </div>
          <div class="bxh-alliance-grid">
            ${al.factions.map(f => `
              <div style="background:rgba(9,13,28,0.84);border:1.5px solid ${f.alliance_id === 'solar_vanguard' ? 'rgba(249,115,22,0.5)' : 'rgba(56,189,248,0.5)'};border-radius:12px;padding:12px;">
                <div style="font-weight:900;font-size:14.5px;">${esc(f.emoji)} ${esc(f.name_vi)}</div>
                <div style="font-size:12px;color:#94a3b8;margin:4px 0;">🏆 ${f.wins} thắng • 👥 ${f.member_count} TV • Rương Bậc ${f.tier}</div>
                <div style="font-size:16px;font-weight:900;color:#fde047;">${fmtNum(f.total_points)} điểm</div>
              </div>`).join('')}
          </div>`;
      }
    }

    // 7. Open Orb Trades as TCG Cards
    const tradeBox = document.getElementById('trade-box');
    if (tradeBox) {
      const trades = data.trades || [];
      tradeBox.innerHTML = trades.length
        ? `<div class="mkt-card-grid">${trades.map(t => `
            <div class="mkt-card" style="--mkt-col:#38bdf8;padding:10px 12px;">
              <div class="mkt-card-top">
                <span style="font-weight:900;color:#7dd3fc;">🔮 Đổi Mảnh #${t.trade_id}</span>
                <span style="color:#94a3b8;">${esc(t.proposer_name)}</span>
              </div>
              <div style="font-size:13px;font-weight:800;color:#fff;">
                <span style="color:#fde047;">${t.amount}× ${esc(t.give_name)}</span> ⇄ <span style="color:#6ee7b7;">${t.amount}× ${esc(t.want_name)}</span>
              </div>
              <button type="button" class="btn-sm sec" onclick="switchTab('trade')">⚖️ Vào Chợ Khớp Lệnh</button>
            </div>`).join('')}</div>`
        : '<p style="color:#94a3b8;">Chưa có lệnh trao đổi mảnh nào đang mở.</p>';
    }
  }

  // ==================== PHASE 5: PLAYER PROFILE MODAL ====================
  window.openPlayerProfile = async function openPlayerProfile(userIdStr) {
    const uid = String(userIdStr || '').trim();
    if (!uid) return;
    if (window.DragonAudio) window.DragonAudio.play('click');

    const old = document.getElementById('dr-player-profile-modal');
    if (old) old.remove();

    const bg = document.createElement('div');
    bg.id = 'dr-player-profile-modal';
    bg.className = 'profile-modal-bg';
    bg.innerHTML = `<div class="profile-modal-card"><div style="text-align:center;padding:24px;color:#fde047;">⏳ Đang tải Hồ Sơ Người Chơi...</div></div>`;
    bg.addEventListener('click', e => { if (e.target === bg) bg.remove(); });
    document.body.appendChild(bg);

    const res = await apiJson(`/api/portal/player/${encodeURIComponent(uid)}/profile`);
    if (!res.ok || !res.profile) {
      toast(res.error || 'Không thể tải hồ sơ người chơi.', false);
      bg.remove();
      return;
    }
    const p = res.profile;
    const me = window.ME_DATA;
    const myUid = (me && me.logged_in) ? String(me.player.user_id_str || me.player.user_id || '') : '';
    const isMe = myUid && myUid === p.user_id_str;

    const alBadge = p.alliance
      ? `<span class="hub-chip" style="border-color:${esc(p.alliance.color)};color:${esc(p.alliance.color)};">${esc(p.alliance.emoji)} ${esc(p.alliance.name_vi)}</span>`
      : '<span class="hub-chip" style="color:#94a3b8;">Chưa vào Bang</span>';

    const dragonsHtml = (p.top_dragons || []).map(d => {
      const els = (d.elements || []).slice(0, 3).map(e => esc(e.emoji)).join('');
      return `
        <div class="profile-dragon-card" style="--pd-col:${esc(d.rarity_color || '#64748b')};">
          <div style="display:flex;justify-content:space-between;font-size:10px;font-weight:900;">
            <span>${els}</span>
            <span style="color:#fde047;">Lv.${d.level}${d.stars ? ` ${d.stars}★` : ''}</span>
          </div>
          <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}" class="${d.is_shiny ? 'shiny-img' : ''}">
          <div style="font-size:11.5px;font-weight:900;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(d.name_vi)}</div>
          <div style="font-size:10.5px;color:#fde047;font-weight:800;margin-top:2px;">💥 ${fmtNum(d.power)}</div>
        </div>`;
    }).join('');

    const duelBtn = (!isMe && myUid)
      ? `<button type="button" class="btn-tcg-duel" onclick="document.getElementById('dr-player-profile-modal')?.remove(); if(typeof startCardDuelPortal==='function'){startCardDuelPortal('${esc(p.user_id_str)}');}else{switchTab('combat');}">🃏 Thách Đấu Thẻ Bài Ngay!</button>`
      : '';

    bg.innerHTML = `
      <div class="profile-modal-card">
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;">
          <div>
            <div style="font-size:11px;font-weight:900;letter-spacing:0.1em;text-transform:uppercase;color:#f6d58e;">Hồ Sơ Huấn Luyện Rồng</div>
            <h2 style="font-family:var(--font-display);font-size:24px;color:#fff;margin:2px 0 6px;">${esc(p.username)}</h2>
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
              ${alBadge}
              <span class="hub-chip">🏆 <b>${fmtNum(p.arena_elo)}</b> ELO</span>
              <span class="hub-chip">⚔️ Thắng PvP: <b>${p.pvp_wins}/${p.pvp_total} (${p.pvp_winrate}%)</b></span>
            </div>
          </div>
          <button type="button" class="tcg-ctrl-btn" onclick="document.getElementById('dr-player-profile-modal')?.remove()">✕ Đóng</button>
        </div>

        <div class="profile-stats-grid">
          <div class="profile-stat-tile">
            <div class="profile-stat-val">${fmtNum(p.top3_power)}</div>
            <div class="profile-stat-lbl">💥 Top 3 Lực Chiến</div>
          </div>
          <div class="profile-stat-tile">
            <div class="profile-stat-val">${p.unique_species}/${p.total_species}</div>
            <div class="profile-stat-lbl">📚 Bộ Sưu Tập</div>
          </div>
          <div class="profile-stat-tile">
            <div class="profile-stat-val">${p.dragon_count}</div>
            <div class="profile-stat-lbl">🐉 Tổng Đàn Rồng</div>
          </div>
          <div class="profile-stat-tile">
            <div class="profile-stat-val">✨ ${p.shiny_count}</div>
            <div class="profile-stat-lbl">Rồng Shiny</div>
          </div>
        </div>

        <h3 style="font-family:var(--font-display);font-size:15.5px;color:#fef0c7;margin:4px 0 10px;">🔥 Top 6 Rồng Chủ Lực</h3>
        <div class="profile-dragons-grid">${dragonsHtml || '<div style="color:#94a3b8;font-size:12px;">Chưa có rồng.</div>'}</div>

        <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:16px;flex-wrap:wrap;">
          ${duelBtn}
          <button type="button" class="btn-sm sec" onclick="document.getElementById('dr-player-profile-modal')?.remove()">Đóng</button>
        </div>
      </div>`;
  };

  window.DragonLivePro = {
    renderLivePro,
    renderRaceVisualTrackHtml,
  };
})();
