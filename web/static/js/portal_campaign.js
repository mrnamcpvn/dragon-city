/* Main Story Campaign — Interactive Adventure Map Webgame */
(function () {
  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson } = window.DRFX;

  let CAMP_DATA = null;
  let ACTIVE_MAP_ID = null;
  let ACTIVE_NODE_NO = null;
  let FORCE_KEEP_SELECTED = false;

  const THEME_ART = {
    meadow: { img: '/static/img/world/island_meadow.webp', tint: 'rgba(16, 185, 129, 0.20)', road: '#34d399' },
    volcanic: { img: '/static/img/world/island_volcanic.webp', tint: 'rgba(239, 68, 68, 0.24)', road: '#fb923c' },
    storm: { img: '/static/img/world/portal_sky_backdrop.webp', tint: 'rgba(99, 102, 241, 0.28)', road: '#60a5fa' },
    frost: { img: '/static/img/world/island_frost.webp', tint: 'rgba(56, 189, 248, 0.22)', road: '#38bdf8' },
    eclipse: { img: '/static/img/world/island_eclipse.webp', tint: 'rgba(168, 85, 247, 0.26)', road: '#c084fc' },
    crystal_vip: { img: '/static/img/world/island_crystal_vip.webp', tint: 'rgba(250, 204, 21, 0.20)', road: '#fde047' },
  };

  function getTrailPoint(idx, total) {
    const x = 110 + (idx / Math.max(1, total - 1)) * 2340;
    const y = 232 + Math.sin(idx * 0.56) * 86 + Math.cos(idx * 0.27) * 28;
    return { x: Math.round(x), y: Math.round(y) };
  }

  window.loadCampaignSubtab = async function loadCampaignSubtab(mapIdOverride, focusNodeNo) {
    const box = document.getElementById('campaign-subtab-root');
    if (!box) return;
    if (focusNodeNo != null) {
      ACTIVE_NODE_NO = Number(focusNodeNo);
      FORCE_KEEP_SELECTED = true;
    }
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
    if (!FORCE_KEEP_SELECTED || ACTIVE_NODE_NO == null || !res.nodes.some(n => n.node_no === ACTIVE_NODE_NO && n.unlocked)) {
      ACTIVE_NODE_NO = res.nodes.some(n => n.node_no === target && n.unlocked) ? target : 1;
    }
    FORCE_KEEP_SELECTED = false;
    renderCampaignUI();
  };

  function centerTrailOnNode(nodeNo, instant) {
    const vp = document.getElementById('camp-trail-viewport');
    if (!vp) return;
    const pt = getTrailPoint(Math.max(0, Number(nodeNo || 1) - 1), 40);
    const targetLeft = Math.max(0, pt.x - vp.clientWidth / 2);
    vp.scrollTo({ left: targetLeft, behavior: instant ? 'auto' : 'smooth' });
  }

  function installTrailDragPan() {
    const vp = document.getElementById('camp-trail-viewport');
    if (!vp || vp.dataset.dragInit) return;
    vp.dataset.dragInit = '1';
    let down = false, startX = 0, startScroll = 0, moved = false;
    vp.addEventListener('pointerdown', (e) => {
      if (e.target.closest('button')) return;
      down = true; moved = false; startX = e.clientX; startScroll = vp.scrollLeft;
      vp.classList.add('is-dragging');
    });
    window.addEventListener('pointermove', (e) => {
      if (!down) return;
      const dx = e.clientX - startX;
      if (Math.abs(dx) > 4) moved = true;
      vp.scrollLeft = startScroll - dx;
    });
    window.addEventListener('pointerup', () => {
      down = false;
      vp.classList.remove('is-dragging');
      if (moved) setTimeout(() => { moved = false; }, 30);
    });
  }

  function renderCampaignUI() {
    const box = document.getElementById('campaign-subtab-root');
    if (!box || !CAMP_DATA) return;
    const d = CAMP_DATA;
    const en = d.energy;
    const am = d.active_map;
    const pr = d.progress;
    const sqNeeded = Number(am.squad_count || 1);
    const curNode = d.nodes.find(n => n.node_no === ACTIVE_NODE_NO) || d.nodes[0];
    const activeMapMeta = d.maps.find(m => m.map_id === am.map_id) || d.maps[0];
    const themeKey = (activeMapMeta && activeMapMeta.theme) || 'meadow';
    const art = THEME_ART[themeKey] || THEME_ART.meadow;

    const regenStr = en.energy < en.max_energy
      ? `<b data-combat-cd="${en.next_regen_in_sec}">${fmtCountdown(en.next_regen_in_sec)}</b>`
      : 'Đầy';

    // Chapters World Strip
    const chaptersHtml = `
      <div class="camp-chapters-strip">
        ${d.maps.map(m => {
          const isAct = m.map_id === am.map_id;
          return `
            <button type="button" class="camp-chapter-pill ${isAct ? 'active' : ''} ${m.unlocked ? '' : 'locked'}" onclick="selectCampaignMap(${m.map_id}, ${m.unlocked ? 'true' : 'false'})">
              <img src="${esc(m.node40_dragon.sprite)}" alt="" class="camp-ch-thumb">
              <div style="text-align:left;min-width:0;">
                <div class="camp-ch-title">${m.unlocked ? esc(m.emoji) : '🔒'} C${m.map_id} · ${esc(m.short_name)}</div>
                <div class="camp-ch-sub">${m.cleared_count}/${m.nodes_per_map} • ${m.squad_count} Đội • 👑 ${esc(m.node40_dragon.name_vi)}</div>
              </div>
            </button>`;
        }).join('')}
      </div>`;

    // Build 40-node winding trail coordinates & SVG path
    const pts = d.nodes.map((_, i) => getTrailPoint(i, d.nodes.length));
    const pathAll = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');
    const highestClearedIdx = d.nodes.reduce((acc, n, idx) => (n.cleared ? idx : acc), -1);
    const curFrontierIdx = d.nodes.findIndex(n => n.is_current);
    const litEnd = Math.max(0, highestClearedIdx, curFrontierIdx);
    const pathLit = pts.slice(0, litEnd + 1).map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');

    const mySquads = (d.squads_out || []).slice(0, sqNeeded);
    const leadDragon = (mySquads[0] && mySquads[0].slots && mySquads[0].slots.find(Boolean)) || (d.squad_dragons && d.squad_dragons[0]);
    const myTotalCp = mySquads.reduce((s, sq) => s + Number(sq.total_power || 0), 0);
    const selectedPt = pts[Math.max(0, curNode.node_no - 1)] || pts[0];

    const waypointsHtml = d.nodes.map((n, idx) => {
      const p = pts[idx];
      const cls = [
        'camp-waypoint',
        n.node_no === curNode.node_no ? 'selected' : '',
        n.cleared ? 'cleared' : '',
        n.is_current ? 'current' : '',
        n.unlocked ? '' : 'locked',
        n.is_boss ? 'boss' : (n.is_milestone ? 'milestone' : ''),
      ].filter(Boolean).join(' ');
      const bossSprite = n.is_boss && activeMapMeta ? activeMapMeta.node40_dragon.sprite : '';
      const midSprite = n.is_milestone && !n.is_boss && n.lanes[0] && n.lanes[0].dragons[0] ? n.lanes[0].dragons[0].sprite : '';
      const iconHtml = n.is_boss && bossSprite
        ? `<img src="${esc(bossSprite)}" alt="Boss" class="camp-wp-boss-img">`
        : (midSprite && !n.cleared
            ? `<img src="${esc(midSprite)}" alt="MiniBoss" class="camp-wp-mid-img">`
            : `<span>${n.cleared ? '✓' : (!n.unlocked ? '🔒' : n.node_no)}</span>`);

      return `
        <button type="button" class="${cls}" style="left:${p.x}px;top:${p.y}px;" onclick="selectCampaignNode(${n.node_no}, ${n.unlocked ? 'true' : 'false'})" title="Ải ${am.map_id}-${n.node_no} • Khuyến nghị ${fmtNum(n.total_enemy_cp)} CP">
          <div class="camp-wp-ring">${iconHtml}</div>
          <div class="camp-wp-label">${n.is_boss ? '👑 40' : (n.is_milestone ? '⭐ ' + n.node_no : am.map_id + '-' + n.node_no)}</div>
        </button>`;
    }).join('');

    const heroMarkerHtml = leadDragon
      ? `<div class="camp-hero-token" style="left:${selectedPt.x}px;top:${Math.max(54, selectedPt.y - 54)}px;">
           <img src="${esc(leadDragon.sprite)}" alt="" class="camp-hero-img">
           <div class="camp-hero-tag">⚔️ ${am.map_id}-${curNode.node_no}</div>
         </div>`
      : '';

    const countersBadges = (am.recommended_counters || []).map(c => `<span class="camp-elem-pill">${esc(c.emoji)} ${esc(c.name_vi)}</span>`).join('');
    const rw = curNode.rewards;
    const rewardPills = [
      `<span class="camp-rw-chip">🪙 ${fmtNum(rw.gold)}</span>`,
      `<span class="camp-rw-chip">🍖 ${fmtNum(rw.food)}</span>`,
      rw.orb_species ? `<span class="camp-rw-chip star">🔮 +${rw.orb_amount} Mảnh</span>` : '',
      rw.dragon_species ? `<span class="camp-rw-chip boss">🐉 Rồng L (Khóa Trade)</span>` : '',
    ].filter(Boolean).join('');

    const enemyMiniHtml = curNode.lanes.map(ln => {
      const elIcons = ln.elements.map(e => e.emoji).join('');
      return `
        <div class="camp-lane-pill">
          <span class="camp-lane-tag">Làn ${ln.lane_index} ${elIcons}</span>
          <div class="camp-lane-avatars">
            ${ln.dragons.map(dr => `<img src="${esc(dr.sprite)}" alt="${esc(dr.name_vi)}" title="${esc(dr.name_vi)} Lv.${dr.level}" class="camp-mini-avatar">`).join('')}
          </div>
          <span class="camp-lane-cp">${fmtNum(ln.target_cp)}</span>
        </div>`;
    }).join('');

    const playerAvatarsHtml = mySquads.slice(0, sqNeeded).map(sq => {
      const filled = (sq.slots || []).filter(Boolean);
      return filled.length
        ? filled.map(dr => `<img src="${esc(dr.sprite)}" alt="${esc(dr.name_vi)}" title="${esc(dr.name_vi)} (${fmtNum(dr.cp)} CP)" class="camp-mini-avatar ally">`).join('')
        : `<span style="font-size:11px;color:#fca5a5;">Đội ${sq.squad_index} trống</span>`;
    }).join('');

    box.innerHTML = `
      <div class="camp-game-shell" style="--camp-tint:${art.tint};--camp-road:${art.road};">
        ${chaptersHtml}

        <!-- Interactive Fantasy World Map Stage -->
        <div class="camp-stage-frame">
          <div class="camp-stage-bg" style="background-image:url('${esc(art.img)}');"></div>
          <div class="camp-stage-atmos"></div>

          <!-- Top HUD Overlay -->
          <div class="camp-hud-top">
            <div class="camp-hud-left">
              <div class="camp-hud-title">${esc(am.emoji)} ${esc(am.name_vi)} <span class="camp-prog-badge">${pr.total_clears}/${pr.total_nodes}</span></div>
              <div class="camp-hud-terrain" title="${esc(am.terrain_desc_vi)}">⛰️ ${esc(am.terrain_name_vi)} • Khắc chế: ${countersBadges}</div>
            </div>
            <div class="camp-hud-right">
              <div class="camp-stamina-crystal">⚡ <b>${en.energy}/${en.max_energy}</b> <small>(${regenStr})</small></div>
              <button type="button" class="camp-hud-btn gem" onclick="refillCampaignEnergy(this)" ${en.energy >= en.max_energy ? 'disabled' : ''}>💎 +Đầy (${en.refill_gems})</button>
              <div class="camp-vip-chip ${d.quick_clear_unlocked ? 'on' : ''}" title="Đánh Nhanh Chính Tuyến mở khóa từ VIP ${d.quick_clear_min_vip}+ (Bạn: VIP ${d.vip_level})">${d.quick_clear_unlocked ? '⚡ VIP ' + d.quick_clear_min_vip + '+ Nhanh' : '🔒 VIP ' + d.quick_clear_min_vip + '+ Nhanh'}</div>
            </div>
          </div>

          <!-- Pan Controls -->
          <button type="button" class="camp-pan-arrow left" onclick="panCampaignTrail(-420)" title="Kéo trái">◀</button>
          <button type="button" class="camp-pan-arrow right" onclick="panCampaignTrail(420)" title="Kéo phải">▶</button>

          <!-- Scrollable Winding 40-Node Map Canvas -->
          <div class="camp-trail-viewport" id="camp-trail-viewport">
            <div class="camp-trail-world">
              <img src="${esc(art.img)}" alt="" class="camp-biome-island" style="left:160px;top:62px;">
              <img src="${esc(art.img)}" alt="" class="camp-biome-island" style="left:1020px;top:40px;transform:scaleX(-1);">
              <img src="${esc(art.img)}" alt="" class="camp-biome-island" style="left:1860px;top:48px;">
              <svg class="camp-trail-svg" viewBox="0 0 2560 450" preserveAspectRatio="none">
                <path d="${pathAll}" class="camp-road-base"/>
                <path d="${pathLit}" class="camp-road-lit"/>
              </svg>
              ${waypointsHtml}
              ${heroMarkerHtml}
            </div>
          </div>

          <!-- Bottom Encounter & Command HUD -->
          <div class="camp-encounter-dock">
            <div class="camp-enc-side ally">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <span class="camp-side-badge">🛡️ Phe Bạn (${sqNeeded} Đội)</span>
                <span style="font-size:12px;font-weight:800;color:${myTotalCp >= curNode.total_enemy_cp * 0.85 ? '#6ee7b7' : '#fbbf24'};">${fmtNum(myTotalCp)} CP</span>
              </div>
              <div style="display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin-top:5px;">
                ${playerAvatarsHtml}
                <button type="button" class="camp-hud-btn" onclick="openCampaignSquadModal()">⚙️ Bố Trí Đội</button>
              </div>
            </div>

            <div class="camp-enc-center">
              <div style="display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap;">
                <strong style="color:#fef0c7;font-size:14px;">⚔️ Tiết Điểm ${am.map_id}-${curNode.node_no}</strong>
                <span style="font-size:11.5px;color:#fca5a5;font-weight:800;">Địch ${fmtNum(curNode.total_enemy_cp)} CP</span>
                ${rewardPills}
              </div>
              <div class="camp-lanes-strip">${enemyMiniHtml}</div>
            </div>

            <div class="camp-enc-actions">
              <button type="button" class="btn-rpg empower" onclick="fightCampaignNode(${am.map_id}, ${curNode.node_no}, false, this)">⚔️ Khiêu Chiến ${am.map_id}-${curNode.node_no}</button>
              <button type="button" class="btn-sm ${d.quick_clear_unlocked ? '' : 'sec'}" onclick="fightCampaignNode(${am.map_id}, ${curNode.node_no}, true, this)">${d.quick_clear_unlocked ? '⚡ Đánh Nhanh' : '🔒 VIP ' + d.quick_clear_min_vip}</button>
            </div>
          </div>
        </div>
      </div>`;

    installTrailDragPan();
    centerTrailOnNode(curNode.node_no, true);
  }

  window.panCampaignTrail = function (delta) {
    const vp = document.getElementById('camp-trail-viewport');
    if (vp) vp.scrollBy({ left: delta, behavior: 'smooth' });
  };

  window.openCampaignSquadModal = function openCampaignSquadModal() {
    if (!CAMP_DATA) return;
    const d = CAMP_DATA;
    const sqNeeded = Number(d.active_map.squad_count || 1);
    const allDragons = Array.isArray(d.squad_dragons) ? d.squad_dragons : [];
    const slotOpts = (selUid) => `<option value="">-- Trống --</option>` + allDragons.map(dr => {
      const st = dr.stars ? ` ${dr.stars}★` : '';
      const els = dr.elements.map(e => e.emoji).join('');
      return `<option value="${esc(dr.dragon_uid)}" ${dr.dragon_uid === selUid ? 'selected' : ''}>${els} #${dr.species_id} ${esc(dr.name_vi)} (Lv.${dr.level}${st} • ${fmtNum(dr.cp)} CP)</option>`;
    }).join('');

    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;padding-right:38px;">
          <div>
            <h2 style="font-family:var(--font-display);color:#fef0c7;margin:0;font-size:19px;">🛡️ Bố Trí Đội Hình Chính Tuyến (${sqNeeded} Đội)</h2>
            <div style="font-size:12px;color:#cbd5e1;">Thắng toàn bộ ${sqNeeded}/${sqNeeded} đội để vượt ải • Rồng tách biệt khỏi Đấu Trường Bo3.</div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" class="btn-sm sec" onclick="campaignSquadAction('copy_arena', this)">📋 Chép Đấu Trường</button>
            <button type="button" class="btn-sm" onclick="campaignSquadAction('auto_fill', this)">⚡ Auto Xếp Mạnh Nhất</button>
          </div>
        </div>
        <div class="bo3-squads-grid" style="margin-top:14px;">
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
        <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:14px;">
          <button type="button" class="btn-rpg empower" onclick="saveCampaignSquads(this)">💾 Lưu Đội Hình</button>
          <button type="button" class="btn-sm sec" onclick="closeModal()">Đóng</button>
        </div>
      </div>`;
    bg.classList.add('open');
  };

  window.selectCampaignMap = function (mapId, unlocked) {
    if (!unlocked) { toast('🔒 Hãy vượt hết Tiết điểm 40 của chương trước để mở khóa chương này!', false); return; }
    ACTIVE_MAP_ID = mapId;
    ACTIVE_NODE_NO = null;
    FORCE_KEEP_SELECTED = false;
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
    if (!res.ok) { toast(res.error || 'Không thể cập nhật đội hình!', false); return; }
    burst(btn, '🛡️', 10);
    toast(res.message, true);
    await loadCampaignSubtab(ACTIVE_MAP_ID, ACTIVE_NODE_NO);
    if (document.getElementById('d-modal')?.classList.contains('open')) openCampaignSquadModal();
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
    closeModal();
    await loadCampaignSubtab(ACTIVE_MAP_ID, ACTIVE_NODE_NO);
  };

  window.refillCampaignEnergy = async function (btn) {
    const res = await apiJson('/api/portal/me/campaign/refill', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể hồi Thể lực!', false); return; }
    burst(btn, '💎', 12);
    toast(res.message, true);
    await Promise.all([loadCampaignSubtab(ACTIVE_MAP_ID, ACTIVE_NODE_NO), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.continueNextCampaign = function (nextMap, nextNode, quickClear) {
    if (typeof closeReplayModal === 'function') closeReplayModal();
    ACTIVE_MAP_ID = nextMap;
    ACTIVE_NODE_NO = nextNode;
    FORCE_KEEP_SELECTED = true;
    fightCampaignNode(nextMap, nextNode, quickClear, document.body);
  };

  window.fightCampaignNode = async function (mapId, nodeNo, quickClear, btn) {
    if (quickClear && CAMP_DATA && !CAMP_DATA.quick_clear_unlocked) {
      toast(`🔒 Đánh Nhanh Chính Tuyến mở khóa từ VIP ${CAMP_DATA.quick_clear_min_vip}! Hãy bấm Khiêu Chiến nhé.`, false);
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

    // Automatically advance map & node to the newly unlocked stage on victory!
    let targetMap = mapId;
    let targetNode = nodeNo;
    if (res.won && res.next_node_no) {
      targetMap = Number(res.next_map_id || mapId);
      targetNode = Number(res.next_node_no);
    }

    if (!quickClear && res.replay && typeof openBattleReplayModal === 'function') {
      openBattleReplayModal(res.replay, `Chính Tuyến ${mapId}-${nodeNo}`, res.message);
    } else if (quickClear && res.rewards_granted) {
      const rg = res.rewards_granted;
      const extras = [rg.orb_amount ? `+${rg.orb_amount} Mảnh` : '', rg.dragon_species_name ? `🐉 +Rồng L ${rg.dragon_species_name}` : ''].filter(Boolean).join(' • ');
      toast(`⚡ Đánh nhanh ${mapId}-${nodeNo} → Mở ải ${targetMap}-${targetNode}: +${fmtNum(rg.gold)} 🪙 • +${fmtNum(rg.food)} 🍖${extras ? ' • ' + extras : ''}`, true);
    }

    await Promise.all([loadCampaignSubtab(targetMap, targetNode), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };
})();
