/* Main Story Campaign (Chính Tuyến 12 Chương × 40 Tiết Điểm) */
(function () {
  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson } = window.DRFX;

  let CAMP_DATA = null;
  let ACTIVE_MAP_ID = null;
  let ACTIVE_NODE_NO = null;

  window.loadCampaignSubtab = async function loadCampaignSubtab(mapIdOverride) {
    const box = document.getElementById('campaign-subtab-root');
    if (!box) return;
    const reqMap = mapIdOverride != null ? mapIdOverride : ACTIVE_MAP_ID;
    const url = reqMap != null ? `/api/portal/me/campaign?map_id=${encodeURIComponent(reqMap)}` : '/api/portal/me/campaign';
    const res = await apiJson(url);
    if (!res || !res.ok) {
      box.innerHTML = `<div class="live-card"><p style="color:#fca5a5;">${esc((res && res.error) || 'Không thể tải Chính Tuyến.')}</p></div>`;
      return;
    }
    CAMP_DATA = res;
    ACTIVE_MAP_ID = Number(res.active_map.map_id);
    const target = Number(res.progress.current_target_node || 1);
    if (ACTIVE_NODE_NO == null || !res.nodes.some(n => n.node_no === ACTIVE_NODE_NO && n.unlocked)) {
      ACTIVE_NODE_NO = res.nodes.some(n => n.node_no === target && n.unlocked) ? target : 1;
    }
    renderCampaignUI();
  };

  function renderCampaignUI() {
    const box = document.getElementById('campaign-subtab-root');
    if (!box || !CAMP_DATA) return;
    const d = CAMP_DATA;
    const en = d.energy;
    const am = d.active_map;
    const pr = d.progress;
    const sqNeeded = Number(am.squad_count || 1);
    const curNode = d.nodes.find(n => n.node_no === ACTIVE_NODE_NO) || d.nodes[0];

    const regenStr = en.energy < en.max_energy
      ? `Hồi +1 sau <b data-combat-cd="${en.next_regen_in_sec}">${fmtCountdown(en.next_regen_in_sec)}</b> (30p/lượt)`
      : 'Đã đầy (10/10)';

    const headerHtml = `
      <div class="live-card camp-banner">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;">
          <div>
            <div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:0.08em;color:#fde047;">🗺️ Chiến Dịch Chính Tuyến · ${pr.total_clears}/${pr.total_nodes} Tiết Điểm</div>
            <h2 style="font-family:var(--font-display);font-size:21px;color:#fef0c7;margin:4px 0 2px;">${esc(am.emoji)} ${esc(am.name_vi)}</h2>
            <div style="font-size:12.5px;color:#cbd5e1;">Độ khó: <b style="color:#6ee7b7;">${sqNeeded} Đội Hình Khắc Chế</b> • Bắt buộc thắng <b>${sqNeeded}/${sqNeeded}</b> đội • Thua <b>0 mất thể lực</b></div>
          </div>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <div class="hub-chip">⚡ Thể Lực: <b>${en.energy}/${en.max_energy}</b> • <span style="font-size:11.5px;color:#cbd5e1;">${regenStr}</span></div>
            <button type="button" class="btn-sm" onclick="refillCampaignEnergy(this)" ${en.energy >= en.max_energy ? 'disabled' : ''}>💎 Hồi Đầy (${en.refill_gems} Gems)</button>
            <span class="hub-chip">${d.quick_clear_unlocked ? '🔓 VIP ' + d.vip_level + ' · Đánh Nhanh OK' : '🔒 VIP ' + d.vip_level + ' · Đánh Nhanh từ VIP ' + d.quick_clear_min_vip}</span>
          </div>
        </div>
      </div>`;

    const chaptersHtml = `
      <div class="camp-chapters-strip">
        ${d.maps.map(m => {
          const isAct = m.map_id === am.map_id;
          const lockedCls = m.unlocked ? '' : 'locked';
          return `
            <button type="button" class="camp-chapter-pill ${isAct ? 'active' : ''} ${lockedCls}" onclick="selectCampaignMap(${m.map_id}, ${m.unlocked ? 'true' : 'false'})">
              <div style="display:flex;align-items:center;gap:8px;">
                <img src="${esc(m.node40_dragon.sprite)}" alt="" style="width:32px;height:32px;border-radius:8px;object-fit:contain;background:rgba(15,23,42,0.85);">
                <div style="text-align:left;">
                  <div style="font-size:12.5px;font-weight:900;color:#fef0c7;">${m.unlocked ? esc(m.emoji) : '🔒'} C${m.map_id}: ${esc(m.short_name)}</div>
                  <div style="font-size:10.5px;color:#94a3b8;">${m.cleared_count}/${m.nodes_per_map} • ${m.squad_count} Đội • L ${esc(m.node40_dragon.name_vi)}</div>
                </div>
              </div>
            </button>`;
        }).join('')}
      </div>`;

    const countersHtml = (am.recommended_counters || []).map(c => `<span class="hub-chip">${esc(c.emoji)} ${esc(c.name_vi)}</span>`).join('');
    const terrainHtml = `
      <div style="margin-top:10px;padding:10px 14px;background:rgba(15,23,42,0.65);border:1px solid rgba(251,191,36,0.28);border-radius:12px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
        <div>
          <div style="font-size:12px;font-weight:800;color:#fbbf24;">⛰️ Địa Hình: ${esc(am.terrain_name_vi)}</div>
          <div style="font-size:12px;color:#e2e8f0;margin-top:2px;">${esc(am.terrain_desc_vi)}</div>
        </div>
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <span style="font-size:11.5px;color:#94a3b8;font-weight:700;">Gợi ý hệ:</span>
          ${countersHtml}
        </div>
      </div>`;

    const nodesGridHtml = `
      <div class="live-card" style="margin-top:12px;">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;flex-wrap:wrap;gap:8px;">
          <h3 style="font-family:var(--font-display);font-size:16.5px;color:#fef0c7;margin:0;">📍 Bản Đồ 40 Tiết Điểm — Chương ${am.map_id}</h3>
          <div style="font-size:11.5px;color:#cbd5e1;">⭐ Tiết 20: Mảnh Rồng L • 👑 Tiết 40: Rồng L Cố Định (Khóa Trade)</div>
        </div>
        <div class="camp-nodes-grid">
          ${d.nodes.map(n => {
            const cls = [
              'camp-node-btn',
              n.node_no === curNode.node_no ? 'selected' : '',
              n.cleared ? 'cleared' : '',
              n.is_current ? 'current' : '',
              n.unlocked ? '' : 'locked',
              n.is_boss ? 'boss' : (n.is_milestone ? 'milestone' : ''),
            ].filter(Boolean).join(' ');
            const badge = n.cleared ? '✓' : (!n.unlocked ? '🔒' : (n.is_boss ? '👑' : (n.is_milestone ? '⭐' : '')));
            return `
              <button type="button" class="${cls}" onclick="selectCampaignNode(${n.node_no}, ${n.unlocked ? 'true' : 'false'})" title="Tiết điểm ${am.map_id}-${n.node_no} • Khuyến nghị ${fmtNum(n.total_enemy_cp)} CP">
                <div class="camp-node-num">${n.node_no} ${badge}</div>
                <div class="camp-node-cp">${fmtNum(n.total_enemy_cp)}</div>
              </button>`;
          }).join('')}
        </div>
      </div>`;

    const mySquads = (d.squads_out || []).slice(0, sqNeeded);
    const enemyLanesHtml = curNode.lanes.map((ln, idx) => {
      const mySq = mySquads[idx] || { total_power: 0, count: 0 };
      const myCp = Number(mySq.total_power || 0);
      const cpOk = myCp >= ln.target_cp * 0.85;
      const elemTags = ln.elements.map(e => `${esc(e.emoji)} ${esc(e.name_vi)}`).join(' · ');
      return `
        <div class="camp-lane-card">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
            <span style="font-weight:800;font-size:13px;color:#fca5a5;">Làn ${ln.lane_index}: ${elemTags}</span>
            <span style="font-size:12px;font-weight:800;color:${cpOk ? '#6ee7b7' : '#fbbf24'};">Bạn: ${fmtNum(myCp)} / Địch: ${fmtNum(ln.target_cp)} CP</span>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            ${ln.dragons.map(dr => `
              <div style="display:flex;align-items:center;gap:6px;padding:4px 8px;background:rgba(15,23,42,0.8);border-radius:8px;border:1px solid rgba(148,163,184,0.2);">
                <img src="${esc(dr.sprite)}" alt="" style="width:28px;height:28px;object-fit:contain;">
                <div style="font-size:11px;line-height:1.25;">
                  <div style="font-weight:700;color:#f8fafc;">${esc(dr.name_vi)}</div>
                  <div style="color:#94a3b8;">Lv.${dr.level}${dr.stars ? ' ' + dr.stars + '★' : ''} • ${dr.elements.map(e => e.emoji).join('')}</div>
                </div>
              </div>`).join('')}
          </div>
        </div>`;
    }).join('');

    const rw = curNode.rewards;
    const rewardsTags = [
      `<span class="hub-chip">🪙 ${fmtNum(rw.gold)} Vàng</span>`,
      `<span class="hub-chip">🍖 ${fmtNum(rw.food)} Food</span>`,
      rw.orb_species ? `<span class="hub-chip" style="border-color:#fde047;color:#fef08a;">🔮 +${rw.orb_amount} Mảnh ${esc(rw.orb_species_name)}</span>` : '',
      rw.dragon_species ? `<span class="hub-chip" style="border-color:#f43f5e;color:#fda4af;">🐉 Rồng L: ${esc(rw.dragon_species_name)} (Khóa Trade)</span>` : '',
    ].filter(Boolean).join('');

    const nodeDetailHtml = `
      <div class="live-card" style="margin-top:12px;border-color:rgba(250,204,21,0.35);">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;">
          <div>
            <h3 style="font-family:var(--font-display);font-size:18px;color:#fef0c7;margin:0;">⚔️ Tiết Điểm ${am.map_id}-${curNode.node_no} ${curNode.cleared ? '(Đã Vượt)' : '(Mục Tiêu)'}</h3>
            <div style="font-size:12px;color:#cbd5e1;margin-top:3px;">Lực chiến khuyến nghị tổng: <b style="color:#fde047;">${fmtNum(curNode.total_enemy_cp)} CP</b> • Cần thắng toàn bộ <b>${sqNeeded}/${sqNeeded}</b> đội</div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
            <button type="button" class="btn-rpg empower" onclick="fightCampaignNode(${am.map_id}, ${curNode.node_no}, false, this)">⚔️ Chiến Đấu (${curNode.cleared ? 'Tập dượt' : '-1 TL khi thắng'})</button>
            <button type="button" class="btn-sm ${d.quick_clear_unlocked ? '' : 'sec'}" onclick="fightCampaignNode(${am.map_id}, ${curNode.node_no}, true, this)">${d.quick_clear_unlocked ? '⚡ Đánh Nhanh (VIP 3+)' : '🔒 Đánh Nhanh (Cần VIP ' + d.quick_clear_min_vip + ')'}</button>
          </div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;">${rewardsTags}</div>
        <div class="camp-lanes-wrap">${enemyLanesHtml}</div>
      </div>`;

    const allDragons = Array.isArray(d.squad_dragons) ? d.squad_dragons : [];
    const slotOpts = (selUid) => `<option value="">-- Trống --</option>` + allDragons.map(dr => {
      const st = dr.stars ? ` ${dr.stars}★` : '';
      const els = dr.elements.map(e => e.emoji).join('');
      return `<option value="${esc(dr.dragon_uid)}" ${dr.dragon_uid === selUid ? 'selected' : ''}>${els} #${dr.species_id} ${esc(dr.name_vi)} (Lv.${dr.level}${st} • ${fmtNum(dr.cp)} CP)</option>`;
    }).join('');

    const squadsBuilderHtml = `
      <div class="live-card" style="margin-top:12px;">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:10px;">
          <div>
            <h3 style="font-family:var(--font-display);font-size:17px;color:#fef0c7;margin:0;">🛡️ Đội Hình Chính Tuyến (${sqNeeded} Đội Khác Nhau)</h3>
            <div style="font-size:12px;color:#94a3b8;">Tách biệt với Đấu Trường Bo3 • Mỗi con rồng chỉ đứng tối đa 1 vị trí.</div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" class="btn-sm sec" onclick="campaignSquadAction('copy_arena', this)">📋 Chép Từ Đấu Trường</button>
            <button type="button" class="btn-sm" onclick="campaignSquadAction('auto_fill', this)">⚡ Auto Xếp Mạnh Nhất</button>
            <button type="button" class="btn-rpg empower" onclick="saveCampaignSquads(this)">💾 Lưu Đội Hình</button>
          </div>
        </div>
        <div class="bo3-squads-grid">
          ${[1, 2, 3].slice(0, sqNeeded).map(sqIdx => {
            const sq = (d.squads_out || []).find(s => s.squad_index === sqIdx) || { squad_index: sqIdx, total_power: 0, slots: [null, null, null] };
            return `
              <div class="bo3-squad-card">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                  <strong style="color:#fef0c7;font-size:13.5px;">Đội ${sqIdx} (Đấu Làn ${sqIdx})</strong>
                  <span style="font-size:11.5px;color:#f6d58e;font-weight:800;">⚡ ${fmtNum(sq.total_power || 0)} CP</span>
                </div>
                ${[1, 2, 3].map(slIdx => {
                  const cur = sq.slots && sq.slots[slIdx - 1];
                  return `
                    <div class="bo3-slot-row">
                      <span class="bo3-slot-idx">#${slIdx}</span>
                      <select class="camp-slot-select" data-squad="${sqIdx}" data-slot="${slIdx}" onchange="onCampaignSlotChange(this)">
                        ${slotOpts(cur ? cur.dragon_uid : '')}
                      </select>
                    </div>`;
                }).join('')}
              </div>`;
          }).join('')}
        </div>
      </div>`;

    box.innerHTML = `${headerHtml}${chaptersHtml}${terrainHtml}${nodeDetailHtml}${nodesGridHtml}${squadsBuilderHtml}`;
  }

  window.selectCampaignMap = function (mapId, unlocked) {
    if (!unlocked) { toast('🔒 Hãy vượt hết Tiết điểm 40 của chương trước để mở khóa chương này!', false); return; }
    ACTIVE_MAP_ID = mapId;
    ACTIVE_NODE_NO = null;
    loadCampaignSubtab(mapId);
  };

  window.selectCampaignNode = function (nodeNo, unlocked) {
    if (!unlocked) { toast('🔒 Tiết điểm này chưa mở khóa!', false); return; }
    ACTIVE_NODE_NO = nodeNo;
    renderCampaignUI();
  };

  window.onCampaignSlotChange = function (sel) {
    const val = sel.value;
    if (!val) return;
    document.querySelectorAll('.camp-slot-select').forEach(other => {
      if (other !== sel && other.value === val) other.value = '';
    });
  };

  window.campaignSquadAction = async function (action, btn) {
    const res = await apiJson('/api/portal/me/campaign/squads', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action }),
    });
    if (!res.ok) { toast(res.error || 'Không thể cập nhật đội hình Chính Tuyến!', false); return; }
    burst(btn, '🛡️', 10);
    toast(res.message, true);
    await loadCampaignSubtab(ACTIVE_MAP_ID);
  };

  window.saveCampaignSquads = async function (btn) {
    const payload = { 1: {}, 2: {}, 3: {} };
    document.querySelectorAll('.camp-slot-select').forEach(sel => {
      const sq = sel.getAttribute('data-squad');
      const sl = sel.getAttribute('data-slot');
      if (sq && sl && payload[sq]) payload[sq][sl] = sel.value || '';
    });
    const res = await apiJson('/api/portal/me/campaign/squads', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'save', squads: payload }),
    });
    if (!res.ok) { toast(res.error || 'Không thể lưu đội hình!', false); return; }
    burst(btn, '💾', 10);
    toast(res.message, true);
    await loadCampaignSubtab(ACTIVE_MAP_ID);
  };

  window.refillCampaignEnergy = async function (btn) {
    const res = await apiJson('/api/portal/me/campaign/refill', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể hồi Thể lực!', false); return; }
    burst(btn, '💎', 12);
    toast(res.message, true);
    await Promise.all([loadCampaignSubtab(ACTIVE_MAP_ID), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.fightCampaignNode = async function (mapId, nodeNo, quickClear, btn) {
    if (quickClear && CAMP_DATA && !CAMP_DATA.quick_clear_unlocked) {
      toast(`🔒 Đánh Nhanh Chính Tuyến mở khóa từ VIP ${CAMP_DATA.quick_clear_min_vip}! Hãy bấm Chiến Đấu nhé.`, false);
      return;
    }
    const res = await apiJson('/api/portal/me/campaign/fight', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ map_id: mapId, node_no: nodeNo, quick_clear: Boolean(quickClear) }),
    });
    if (!res.ok) { toast(res.error || 'Chưa thể khiêu chiến!', false); return; }
    burst(btn, res.won ? '🏆' : '⚔️', 12);
    toast(res.message, res.won);
    if (!quickClear && res.replay && typeof openBattleReplayModal === 'function') {
      openBattleReplayModal(res.replay, `Chính Tuyến ${mapId}-${nodeNo}`, res.message);
    } else if (quickClear && res.rewards_granted) {
      const rg = res.rewards_granted;
      const extras = [rg.orb_amount ? `+${rg.orb_amount} Mảnh` : '', rg.dragon_species_name ? `🐉 +Rồng L ${rg.dragon_species_name}` : ''].filter(Boolean).join(' • ');
      toast(`⚡ Đánh nhanh thắng ${mapId}-${nodeNo}: +${fmtNum(rg.gold)} 🪙 • +${fmtNum(rg.food)} 🍖${extras ? ' • ' + extras : ''}`, true);
    }
    if (res.won && nodeNo === 40 && res.map_completed && mapId < 12) {
      ACTIVE_MAP_ID = mapId + 1;
      ACTIVE_NODE_NO = 1;
    }
    await Promise.all([loadCampaignSubtab(ACTIVE_MAP_ID), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };
})();
