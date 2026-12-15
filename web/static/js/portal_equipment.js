/* Wave 2: Dragon Equipment System (4 Slots x 6 Rarities, +0..+15 Enhance, Merge 3->1 with Trade-Lock Inheritance, Substats Reroll, Forge & Shop) */
(function () {
  'use strict';

  const { esc, fmtNum, toast, burst, apiJson } = window.DRFX;

  let EQUIP_DATA = null;
  let EQUIP_LOADING_PROMISE = null;
  let EQUIP_SLOT_FILTER = 'ALL';
  let MERGE_PICKED = [];

  window.loadPortalEquipment = async function loadPortalEquipment() {
    if (EQUIP_LOADING_PROMISE) return EQUIP_LOADING_PROMISE;
    EQUIP_LOADING_PROMISE = (async () => {
      try {
        const res = await apiJson('/api/portal/me/equipment');
        if (res && res.ok) {
          EQUIP_DATA = res;
          window.__EQUIP_CACHE = res;
          window.__EQUIP_FETCH_FAILED = false;
          return EQUIP_DATA;
        }
        window.__EQUIP_FETCH_FAILED = true;
        return null;
      } finally {
        EQUIP_LOADING_PROMISE = null;
      }
    })();
    return EQUIP_LOADING_PROMISE;
  };

  window.setEquipSlotFilter = function (slot) {
    EQUIP_SLOT_FILTER = slot;
    renderEquipmentWorkshop();
  };

  window.toggleMergeEquipPick = function (equipUid) {
    if (!EQUIP_DATA) return;
    const item = (EQUIP_DATA.items || []).find(x => x.equip_uid === equipUid);
    if (!item || item.equipped_dragon_uid || item.is_listed || !item.next_rarity) return;

    const idx = MERGE_PICKED.indexOf(equipUid);
    if (idx >= 0) {
      MERGE_PICKED.splice(idx, 1);
    } else {
      if (MERGE_PICKED.length > 0) {
        const first = (EQUIP_DATA.items || []).find(x => x.equip_uid === MERGE_PICKED[0]);
        if (first && (first.slot_type !== item.slot_type || first.rarity !== item.rarity)) {
          MERGE_PICKED = [equipUid];
        } else if (MERGE_PICKED.length >= 3) {
          toast('Chỉ cần chọn đúng 3 món để ghép!', false);
          return;
        } else {
          MERGE_PICKED.push(equipUid);
        }
      } else {
        MERGE_PICKED.push(equipUid);
      }
    }
    renderEquipmentWorkshop();
  };

  function renderMainStatsShort(eq) {
    const s = eq.stats || {};
    const parts = [];
    if (s.atk_flat > 0) parts.push(`+${fmtNum(s.atk_flat)} ATK`);
    if (s.hp_flat > 0) parts.push(`+${fmtNum(s.hp_flat)} HP`);
    if (s.spd_flat > 0) parts.push(`+${fmtNum(s.spd_flat)} SPD`);
    if (s.atk_pct > 0) parts.push(`+${(s.atk_pct * 100).toFixed(1)}% ATK`);
    if (s.hp_pct > 0) parts.push(`+${(s.hp_pct * 100).toFixed(1)}% HP`);
    if (s.crit_pct > 0) parts.push(`+${(s.crit_pct * 100).toFixed(1)}% Crit`);
    if (s.dmg_red_pct > 0) parts.push(`+${(s.dmg_red_pct * 100).toFixed(1)}% Giảm ST`);
    if (s.armor_pen_pct > 0) parts.push(`+${(s.armor_pen_pct * 100).toFixed(1)}% Xuyên Giáp`);
    return parts.join(' • ');
  }

  window.renderEquipmentWorkshop = function renderEquipmentWorkshop(hostEl) {
    const host = (typeof hostEl === 'string' ? document.getElementById(hostEl) : hostEl) || document.getElementById('equip-workshop-root');
    if (!host) return;
    if (!EQUIP_DATA) {
      host.innerHTML = `<div class="live-card">⏳ Đang tải Kho Trang Bị &amp; Lò Đúc...</div>`;
      loadPortalEquipment().then(() => renderEquipmentWorkshop(host));
      return;
    }

    const mats = EQUIP_DATA.materials || {};
    const fg = EQUIP_DATA.forge || {};
    const items = EQUIP_DATA.items || [];
    const shop = EQUIP_DATA.shop || [];

    // Prune stale merge picks
    MERGE_PICKED = MERGE_PICKED.filter(uid => {
      const it = items.find(x => x.equip_uid === uid);
      return it && !it.equipped_dragon_uid && !it.is_listed && it.next_rarity;
    });
    const pickedObjs = MERGE_PICKED.map(uid => items.find(x => x.equip_uid === uid)).filter(Boolean);
    const anyLockedMerge = pickedObjs.some(x => x.trade_locked);
    const mergeReady = pickedObjs.length === 3;
    const mergeNextRar = mergeReady ? (EQUIP_DATA.rarities?.[pickedObjs[0].next_rarity] || null) : null;

    const filteredItems = items.filter(it => EQUIP_SLOT_FILTER === 'ALL' || it.slot_type === EQUIP_SLOT_FILTER);

    const cardsHtml = filteredItems.length
      ? filteredItems.map(eq => {
          const isPicked = MERGE_PICKED.includes(eq.equip_uid);
          const lockBadge = eq.trade_locked
            ? `<span class="hub-chip" style="padding:1px 7px;font-size:10.5px;border-color:#f87171;color:#fca5a5;">🔒 Khóa Trade</span>`
            : `<span class="hub-chip" style="padding:1px 7px;font-size:10.5px;border-color:#34d399;color:#6ee7b7;">🔓 Trade 1 lần</span>`;
          const statusTag = eq.equipped_dragon_uid
            ? `<span class="hub-chip" style="padding:1px 7px;font-size:10.5px;border-color:#38bdf8;color:#7dd3fc;">🐉 Đang lắp</span>`
            : (eq.is_listed ? `<span class="hub-chip" style="padding:1px 7px;font-size:10.5px;border-color:#fbbf24;color:#fde047;">🏪 Đang treo Chợ</span>` : '');
          const subsHtml = (eq.substats_text || []).length
            ? `<div style="font-size:11px;color:#cbd5e1;margin-top:4px;">${eq.substats_text.map(t => `<span class="hub-chip" style="padding:1px 6px;font-size:10.5px;margin:1px;">${esc(t)}</span>`).join('')}</div>`
            : `<div style="font-size:11px;color:#64748b;margin-top:4px;">Chưa có dòng phụ (mở từ 🔵 Xanh Dương)</div>`;

          const canPickMerge = !eq.equipped_dragon_uid && !eq.is_listed && eq.next_rarity;
          return `
            <div class="coll-card ${isPicked ? 'claimable' : ''}" style="border-color:${esc(eq.rarity_color)}55;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;flex-wrap:wrap;">
                <span style="font-weight:900;color:${esc(eq.rarity_color)};font-size:13.5px;">${esc(eq.title_vi)}</span>
                <div style="display:flex;gap:4px;flex-wrap:wrap;">${lockBadge}${statusTag}</div>
              </div>
              <div style="font-size:11.5px;color:#fde047;font-weight:700;margin-top:4px;">${esc(renderMainStatsShort(eq))}</div>
              ${subsHtml}
              <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">
                <button type="button" class="btn-sm" ${eq.enhance_level >= 15 || eq.is_listed ? 'disabled' : ''} onclick="openEquipEnhanceModal('${esc(eq.equip_uid)}')">
                  ${eq.enhance_level >= 15 ? '👑 MAX +15' : `🔨 Cường Hóa (+${eq.enhance_level})`}
                </button>
                ${(eq.substats || []).length > 0 && !eq.is_listed
                  ? `<button type="button" class="btn-sm sec" onclick="openEquipRerollModal('${esc(eq.equip_uid)}')">🎲 Tẩy Dòng</button>`
                  : ''}
                ${canPickMerge
                  ? `<button type="button" class="btn-sm ${isPicked ? '' : 'sec'}" onclick="toggleMergeEquipPick('${esc(eq.equip_uid)}')">${isPicked ? '✅ Đã Chọn Ghép' : '🔮 Chọn Ghép'}</button>`
                  : ''}
                ${eq.equipped_dragon_uid
                  ? `<button type="button" class="btn-sm sec" onclick="unequipPortalItem('${esc(eq.equip_uid)}', this)">🎒 Tháo</button>`
                  : (!eq.is_listed ? `<button type="button" class="btn-sm sec" style="color:#fca5a5;" onclick="dismantlePortalItem('${esc(eq.equip_uid)}', this)">♻️ Phân Giải</button>` : '')}
              </div>
            </div>`;
        }).join('')
      : `<div class="live-card" style="grid-column:1/-1;color:#94a3b8;">Chưa có trang bị nào. Hãy quay Lò Đúc miễn phí hoặc săn Boss Thế Giới / Vực Thẳm / Phó Bản!</div>`;

    host.innerHTML = `
      <div class="live-card" style="margin-bottom:14px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
          <div>
            <h3 style="color:#fde047;margin:0 0 4px;">⚒️ Lò Đúc Trang Bị Rồng (4 Ô × 6 Phẩm Chất)</h3>
            <div style="font-size:12px;color:#cbd5e1;">
              Pity 10 (🟣 Tím+): <b>${fg.pity_10 || 0}/10</b> • Pity 40 (🟠 Cam / 🟡 Vàng): <b>${fg.pity_40 || 0}/40</b>
            </div>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            ${fg.free_available ? `<button type="button" class="btn-rpg feed" onclick="forgePortalEquipment(1, true, this)">🎁 Đúc Miễn Phí (1/ngày)</button>` : ''}
            <button type="button" class="btn-rpg empower" onclick="forgePortalEquipment(1, false, this)">⚒️ Đúc 1 Lượt (${fg.cost_1_gems || 10} 💎)</button>
            <button type="button" class="btn-hub-master" onclick="forgePortalEquipment(10, false, this)">🌟 Đúc 10 Lượt (${fg.cost_10_gems || 95} 💎)</button>
          </div>
        </div>
        <div class="hub-stats-row" style="margin-top:10px;">
          <span class="hub-chip">🪨 Đá Cường Hóa: <b>${fmtNum(mats.enhance_stones || 0)}</b></span>
          <span class="hub-chip">🛡️ Đá Bảo Hộ: <b>${fmtNum(mats.protect_stones || 0)}</b></span>
          <span class="hub-chip">🔒 Đá Khóa Dòng: <b>${fmtNum(mats.lock_stones || 0)}</b></span>
          <span class="hub-chip">🌈 Hồn Thạch 7 Màu: <b>${fmtNum(mats.prismatic_cores || 0)}</b></span>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;">
          ${shop.map(s => `
            <button type="button" class="btn-sm sec" onclick="buyEquipMaterialPortal('${esc(s.mat_id)}', this)" title="${esc(s.desc_vi)}">
              ${esc(s.emoji)} Mua ${esc(s.name_vi)} (${s.cost_gems} 💎)
            </button>`).join('')}
        </div>
      </div>

      <div class="live-card" style="margin-bottom:14px;">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
          <div>
            <h3 style="color:#c084fc;margin:0 0 4px;">🔮 Ghép 3 Trang Bị → Lên 1 Bậc (${pickedObjs.length}/3 đã chọn)</h3>
            <div style="font-size:12px;color:#cbd5e1;">
              Chọn 3 món cùng ô &amp; cùng bậc trong túi để nâng bậc (giữ cấp cường hóa cao nhất • lên 🌈 7 Màu cần +1 Hồn Thạch).
              ${anyLockedMerge ? `<br><b style="color:#fca5a5;">⚠️ Cảnh báo: Có nguyên liệu đã Khóa Trade — trang bị mới tạo thành cũng sẽ bị KHÓA TRADE!</b>` : ''}
            </div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            ${pickedObjs.length > 0 ? `<button type="button" class="btn-sm sec" onclick="clearMergeEquipPick()">Bỏ Chọn</button>` : ''}
            <button type="button" class="btn-rpg empower" ${mergeReady ? '' : 'disabled'} onclick="mergePortalEquipment(this)">
              ${mergeReady && mergeNextRar ? `🔮 Ghép Lên ${mergeNextRar.emoji} ${mergeNextRar.name_vi}` : '🔮 Chọn Đủ 3 Món'}
            </button>
          </div>
        </div>
      </div>

      <div class="sanctuary-subtabs" style="margin-bottom:10px;">
        <button class="island-pill ${EQUIP_SLOT_FILTER === 'ALL' ? 'active' : ''}" onclick="setEquipSlotFilter('ALL')">🌐 Tất Cả (${items.length})</button>
        <button class="island-pill ${EQUIP_SLOT_FILTER === 'CLAW' ? 'active' : ''}" onclick="setEquipSlotFilter('CLAW')">⚔️ Long Trảo</button>
        <button class="island-pill ${EQUIP_SLOT_FILTER === 'ARMOR' ? 'active' : ''}" onclick="setEquipSlotFilter('ARMOR')">🛡️ Long Giáp</button>
        <button class="island-pill ${EQUIP_SLOT_FILTER === 'WING' ? 'active' : ''}" onclick="setEquipSlotFilter('WING')">🪽 Long Dực</button>
        <button class="island-pill ${EQUIP_SLOT_FILTER === 'SEAL' ? 'active' : ''}" onclick="setEquipSlotFilter('SEAL')">💍 Long Ấn</button>
      </div>
      <div class="prog-grid">${cardsHtml}</div>`;
  };

  window.clearMergeEquipPick = function () {
    MERGE_PICKED = [];
    renderEquipmentWorkshop();
  };

  window.forgePortalEquipment = async function (count, useFree, btn) {
    const res = await apiJson('/api/portal/me/equipment/forge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ count, use_free: Boolean(useFree) }),
    });
    if (!res.ok) { toast(res.error || 'Đúc trang bị thất bại!', false); return; }
    burst(btn, '⚒️', 14);
    toast(res.message, true);
    await Promise.all([loadPortalEquipment(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
    renderEquipmentWorkshop();
  };

  window.buyEquipMaterialPortal = async function (matId, btn) {
    const res = await apiJson('/api/portal/me/equipment/buy_material', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mat_id: matId, qty: 1 }),
    });
    if (!res.ok) { toast(res.error || 'Mua thất bại!', false); return; }
    burst(btn, '💎', 10);
    toast(res.message, true);
    await Promise.all([loadPortalEquipment(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
    renderEquipmentWorkshop();
  };

  window.mergePortalEquipment = async function (btn) {
    if (MERGE_PICKED.length !== 3) return;
    const res = await apiJson('/api/portal/me/equipment/merge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ equip_uids: MERGE_PICKED }),
    });
    if (!res.ok) { toast(res.error || 'Ghép thất bại!', false); return; }
    MERGE_PICKED = [];
    burst(btn, '🔮', 18);
    toast(res.message, true);
    await Promise.all([loadPortalEquipment(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
    renderEquipmentWorkshop();
  };

  window.unequipPortalItem = async function (equipUid, btn) {
    const res = await apiJson(`/api/portal/me/equipment/${equipUid}/unequip`, { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể tháo!', false); return; }
    toast(res.message, true);
    await loadPortalEquipment();
    renderEquipmentWorkshop();
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
  };

  window.dismantlePortalItem = async function (equipUid, btn) {
    if (!confirm('Phân giải món trang bị này thành Đá Cường Hóa?')) return;
    const res = await apiJson(`/api/portal/me/equipment/${equipUid}/dismantle`, { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể phân giải!', false); return; }
    burst(btn, '♻️', 10);
    toast(res.message, true);
    await loadPortalEquipment();
    renderEquipmentWorkshop();
  };

  window.openEquipEnhanceModal = async function (equipUid, returnDragonUid) {
    await loadPortalEquipment();
    const eq = (EQUIP_DATA?.items || []).find(x => x.equip_uid === equipUid);
    if (!eq) return;
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    const nextLv = eq.enhance_level + 1;
    const cfg = EQUIP_DATA.enhance_table?.[nextLv];
    const mats = EQUIP_DATA.materials || {};
    const ratePct = cfg ? Math.round(cfg.rate * 100) : 100;
    const retArg = returnDragonUid ? `'${esc(returnDragonUid)}'` : 'null';
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div class="live-card" style="margin:0;">
        ${returnDragonUid ? `<div style="margin-bottom:10px;"><button type="button" class="btn-sm sec" onclick="openDragonArmoryModal('${esc(returnDragonUid)}', 'equipment')">← Quay Lại Rồng</button></div>` : ''}
        <h2 style="color:${esc(eq.rarity_color)};margin:0 0 8px;">🔨 Cường Hóa ${esc(eq.title_vi)}</h2>
        <div style="font-size:13px;color:#fde047;margin-bottom:10px;">${esc(renderMainStatsShort(eq))}</div>
        ${cfg ? `
          <div style="font-size:12.5px;color:#cbd5e1;line-height:1.6;">
            • Mục tiêu: <b>+${eq.enhance_level} → +${nextLv}</b><br>
            • Tỉ lệ thành công gốc: <b style="color:${ratePct === 100 ? '#34d399' : '#fbbf24'};">${ratePct}%</b>${nextLv >= 10 ? ' (dùng Đá Bảo Hộ: +15% &amp; chống tụt cấp!)' : ''}<br>
            • Chi phí: <b>${fmtNum(cfg.gold)} 🪙</b> + <b>${cfg.stones} Đá Cường Hóa</b> (Bạn có: ${mats.enhance_stones || 0} Đá Cường Hóa, ${mats.protect_stones || 0} Đá Bảo Hộ)
          </div>
          ${nextLv >= 10 ? `
            <label style="display:flex;align-items:center;gap:8px;margin-top:10px;font-size:12.5px;color:#7dd3fc;cursor:pointer;">
              <input type="checkbox" id="eq-use-protect" ${(mats.protect_stones || 0) > 0 ? 'checked' : 'disabled'}>
              🛡️ Dùng 1 Đá Bảo Hộ (Chống tụt cấp &amp; +15% tỉ lệ)
            </label>` : ''}
          <div style="margin-top:14px;display:flex;gap:8px;">
            <button type="button" class="btn-rpg empower" onclick="runEquipEnhance('${esc(eq.equip_uid)}', this, ${retArg})">🔨 Cường Hóa Ngay!</button>
          </div>
        ` : `<div style="color:#34d399;font-weight:900;">👑 Đã đạt cấp cường hóa tối đa +15!</div>`}
      </div>`;
    bg.classList.add('open');
  };

  window.runEquipEnhance = async function (equipUid, btn, returnDragonUid) {
    const useProtect = Boolean(document.getElementById('eq-use-protect')?.checked);
    const res = await apiJson(`/api/portal/me/equipment/${equipUid}/enhance`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ use_protect: useProtect }),
    });
    if (!res.ok) { toast(res.error || 'Cường hóa thất bại!', false); return; }
    burst(btn, res.result?.success ? '✨' : '💥', 14);
    toast(res.message, Boolean(res.result?.success));
    await Promise.all([loadPortalEquipment(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
    renderEquipmentWorkshop();
    if (returnDragonUid && typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
    openEquipEnhanceModal(equipUid, returnDragonUid || null);
  };

  window.openEquipRerollModal = async function (equipUid, returnDragonUid) {
    await loadPortalEquipment();
    const eq = (EQUIP_DATA?.items || []).find(x => x.equip_uid === equipUid);
    if (!eq) return;
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    const rmeta = EQUIP_DATA.rarities?.[eq.rarity] || {};
    const mats = EQUIP_DATA.materials || {};
    const retArg = returnDragonUid ? `'${esc(returnDragonUid)}'` : 'null';
    const subsHtml = (eq.substats_text || []).map((txt, idx) => `
      <label style="display:flex;align-items:center;gap:8px;padding:7px 10px;border-radius:8px;background:rgba(15,23,42,0.7);margin-bottom:6px;cursor:pointer;">
        <input type="checkbox" class="eq-lock-chk" value="${idx}">
        <span style="font-size:13px;color:#f8fafc;font-weight:700;">${esc(txt)}</span>
        <span style="margin-left:auto;font-size:11px;color:#94a3b8;">🔒 Khóa (1 Đá)</span>
      </label>`).join('');

    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div class="live-card" style="margin:0;">
        ${returnDragonUid ? `<div style="margin-bottom:10px;"><button type="button" class="btn-sm sec" onclick="openDragonArmoryModal('${esc(returnDragonUid)}', 'equipment')">← Quay Lại Rồng</button></div>` : ''}
        <h2 style="color:${esc(eq.rarity_color)};margin:0 0 8px;">🎲 Tẩy &amp; Khóa Dòng Phụ — ${esc(eq.title_vi)}</h2>
        <div style="font-size:12px;color:#cbd5e1;margin-bottom:10px;">
          Chi phí tẩy: <b>${fmtNum(rmeta.reroll_gold || 0)} 🪙</b> • Bạn có <b>${mats.lock_stones || 0} Đá Khóa Dòng</b> (tích chọn dòng muốn giữ lại).
        </div>
        ${subsHtml}
        <button type="button" class="btn-rpg empower" style="margin-top:8px;" onclick="runEquipReroll('${esc(eq.equip_uid)}', this, ${retArg})">🎲 Tẩy Dòng Ngay!</button>
      </div>`;
    bg.classList.add('open');
  };

  window.runEquipReroll = async function (equipUid, btn, returnDragonUid) {
    const locked = Array.from(document.querySelectorAll('.eq-lock-chk:checked')).map(el => Number(el.value));
    const res = await apiJson(`/api/portal/me/equipment/${equipUid}/reroll`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ locked_indices: locked }),
    });
    if (!res.ok) { toast(res.error || 'Tẩy dòng thất bại!', false); return; }
    burst(btn, '🎲', 12);
    toast(res.message, true);
    await loadPortalEquipment();
    renderEquipmentWorkshop();
    if (returnDragonUid && typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
    openEquipRerollModal(equipUid, returnDragonUid || null);
  };

  window.renderDragonEquipmentTab = function renderDragonEquipmentTab(dragon, invData) {
    const eqList = dragon.equipment || [];
    const bySlot = {};
    eqList.forEach(x => { bySlot[x.slot_type] = x; });
    const allBag = (invData?.items || []).filter(x => !x.is_listed && x.equipped_dragon_uid !== dragon.dragon_uid);
    const slotDefs = [
      { code: 'CLAW', name: '⚔️ Long Trảo' },
      { code: 'ARMOR', name: '🛡️ Long Giáp' },
      { code: 'WING', name: '🪽 Long Dực' },
      { code: 'SEAL', name: '💍 Long Ấn' },
    ];
    return `
      <div class="armory-grid">
        ${slotDefs.map(sl => {
          const cur = bySlot[sl.code];
          const choices = allBag.filter(x => x.slot_type === sl.code && !x.equipped_dragon_uid);
          return `
            <div class="armory-box">
              <div style="font-weight:900;color:#fde047;font-size:14px;margin-bottom:6px;">${sl.name}</div>
              ${cur ? `
                <div style="padding:8px;border-radius:10px;background:rgba(15,23,42,0.75);border:1px solid ${esc(cur.rarity_color)}66;margin-bottom:8px;">
                  <div style="font-weight:900;color:${esc(cur.rarity_color)};font-size:13px;">${esc(cur.title_vi)}${cur.trade_locked ? ' <span style="font-size:10.5px;color:#fbbf24;">🔒 Khóa</span>' : ''}</div>
                  <div style="font-size:11.5px;color:#fde047;margin-top:2px;">${esc(renderMainStatsShort(cur))}</div>
                  ${(cur.substats_text || []).length ? `<div style="font-size:11px;color:#cbd5e1;margin-top:2px;">${cur.substats_text.map(esc).join(' • ')}</div>` : ''}
                  <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">
                    ${cur.enhance_level < 15 ? `<button type="button" class="btn-sm" onclick="openEquipEnhanceModal('${esc(cur.equip_uid)}', '${esc(dragon.dragon_uid)}')">⬆️ Cường Hóa</button>` : ''}
                    ${(cur.substats_text || []).length ? `<button type="button" class="btn-sm sec" onclick="openEquipRerollModal('${esc(cur.equip_uid)}', '${esc(dragon.dragon_uid)}')">🎲 Tẩy / 🔒 Khóa Dòng</button>` : ''}
                    <button type="button" class="btn-sm sec" style="color:#fca5a5;" onclick="unequipDragonArmoryItem('${esc(dragon.dragon_uid)}', '${esc(cur.equip_uid)}', this)">🎒 Tháo</button>
                  </div>
                </div>
              ` : `<div style="font-size:12px;color:#64748b;margin-bottom:8px;">⬜ Ô trống</div>`}
              ${choices.length ? `
                <div style="display:flex;gap:6px;align-items:center;">
                  <select id="eq-pick-${sl.code}" style="flex:1;padding:6px;border-radius:8px;background:#090d1c;border:1px solid #334155;color:#e2e8f0;font-size:11.5px;">
                    ${choices.map(c => `<option value="${esc(c.equip_uid)}">${esc(c.title_vi)} (${esc(renderMainStatsShort(c))})${c.trade_locked ? ' 🔒' : ''}</option>`).join('')}
                  </select>
                  <button type="button" class="btn-sm" onclick="equipDragonArmoryItem('${esc(dragon.dragon_uid)}', '${sl.code}', this)">${cur ? '🔄 Đổi' : '⚔️ Lắp'}</button>
                </div>
              ` : `<div style="font-size:11px;color:#94a3b8;">Không có ${sl.name} rảnh trong túi</div>`}
            </div>`;
        }).join('')}
      </div>`;
  };

  window.equipDragonArmoryItem = async function (dragonUid, slotType, btn) {
    const sel = document.getElementById(`eq-pick-${slotType}`);
    const eqUid = sel ? sel.value : '';
    if (!eqUid) return;
    const prevCp = window.__DR_LAST_CP || 0;
    const res = await apiJson(`/api/portal/me/equipment/${eqUid}/equip`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dragon_uid: dragonUid }),
    });
    if (!res.ok) { toast(res.error || 'Không thể lắp trang bị!', false); return; }
    burst(btn, '⚔️', 10);
    toast(res.message, true);
    await loadPortalEquipment();
    if (typeof openDragonArmoryModal === 'function') await openDragonArmoryModal(dragonUid, 'equipment', prevCp);
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
  };

  window.unequipDragonArmoryItem = async function (dragonUid, equipUid, btn) {
    const res = await apiJson(`/api/portal/me/equipment/${equipUid}/unequip`, { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể tháo!', false); return; }
    toast(res.message, true);
    await loadPortalEquipment();
    if (typeof openDragonArmoryModal === 'function') await openDragonArmoryModal(dragonUid, 'equipment');
    if (typeof loadPortalDragonsFull === 'function') loadPortalDragonsFull();
  };
})();
