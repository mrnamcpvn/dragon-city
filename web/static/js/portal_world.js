/* Island, Farm Garden & Full Dragon Sanctuary Controller for Dragon Realm Portal V2 */
(function () {
  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson, showCelebModal } = window.DRFX;

  let WORLD_DATA = null;
  let ACTIVE_ISLAND_SLOT = 1;
  let DRAGONS_FULL = null;
  let DRAGON_SUBTAB = 'roster';
  let WORLD_TICK_ID = null;

  function renderAuthRequiredBox(targetId, heading, desc) {
    const el = document.getElementById(targetId);
    if (!el) return;
    el.innerHTML = `
      <div class="world-gate-card">
        <h2>${esc(heading)}</h2>
        <p style="color:#cbd5e1;font-size:13.5px;margin-bottom:16px;">${desc}</p>
        <div class="auth-bar" style="justify-content:center;">
          <input id="otp-in-${esc(targetId)}" class="otp-in" maxlength="6" placeholder="Nhập mã /web">
          <button class="btn-sm" onclick="submitOtpLogin('otp-in-${esc(targetId)}')">🔑 Đăng Nhập Ngay</button>
        </div>
      </div>`;
  }

  // ==================== 1. ISLAND, HABITATS, FARMS & 1-CLICK HUB ====================

  window.loadPortalWorld = async function loadPortalWorld() {
    const root = document.getElementById('island-world-root');
    if (!root) return;
    const data = await apiJson('/api/portal/me/world');
    if (data.status === 401 || !data.ok) {
      renderAuthRequiredBox(
        'island-world-root',
        '🏝️ Đảo Bay & Nông Trại Rồng',
        'Gõ lệnh <code>/web</code> trong Discord rồi đăng nhập để Thu Vàng 1-Click, xây/nâng cấp Chuồng Rồng và gieo hạt Thu Hoạch Trái Cây!'
      );
      return;
    }
    WORLD_DATA = data;
    if (!WORLD_DATA.islands.some(i => i.slot === ACTIVE_ISLAND_SLOT)) {
      ACTIVE_ISLAND_SLOT = 1;
    }
    renderWorldView();
    ensureWorldTimer();
  };

  function ensureWorldTimer() {
    if (WORLD_TICK_ID) clearInterval(WORLD_TICK_ID);
    WORLD_TICK_ID = setInterval(() => {
      document.querySelectorAll('[data-world-cd]').forEach(el => {
        const cur = Number(el.getAttribute('data-world-cd') || 0);
        if (cur <= 0) {
          el.textContent = 'Sẵn sàng thu hoạch!';
          return;
        }
        const next = cur - 1;
        el.setAttribute('data-world-cd', String(next));
        el.textContent = `⏳ ${fmtCountdown(next)}`;
      });
    }, 1000);
  }

  function renderWorldView() {
    const root = document.getElementById('island-world-root');
    if (!root || !WORLD_DATA) return;
    const p = WORLD_DATA.player;
    const fs = WORLD_DATA.farms_summary;
    const isl = WORLD_DATA.islands.find(i => i.slot === ACTIVE_ISLAND_SLOT) || WORLD_DATA.islands[0];

    // Island pills
    const islPills = WORLD_DATA.islands.map(i => `
      <button class="island-pill ${i.slot === isl.slot ? 'active' : ''}" onclick="selectPortalIsland(${i.slot})">
        🏝️ ${esc(i.name_vi)} <span style="opacity:0.8;">(${fmtNum(i.total_collectable)} 🪙)</span>
      </button>`).join('');

    const unlockIslBtn = WORLD_DATA.next_island
      ? `<button class="island-pill" style="border-color:#fde047;color:#fde047;" onclick="unlockPortalIsland(this)">
          🔓 Mở ${esc(WORLD_DATA.next_island.name_vi)} (${fmtNum(WORLD_DATA.next_island.cost)} ${WORLD_DATA.next_island.currency === 'gems' ? '💎' : '🪙'})
        </button>`
      : '';

    // Grid slots 1..6 on selected island
    const habByGrid = {};
    (isl.habitats || []).forEach(h => { habByGrid[Number(h.grid_slot)] = h; });
    const habCards = Array.from({ length: 6 }, (_, idx) => {
      const gslot = idx + 1;
      const h = habByGrid[gslot];
      if (!h) {
        return `
          <div class="hab-card empty-slot">
            <div style="font-size:32px;opacity:0.8;">🏗️</div>
            <div style="font-weight:800;color:#cbd5e1;font-size:13.5px;">Ô Đất Trống #${gslot}</div>
            <button class="btn-rpg feed" style="margin-top:4px;" onclick="openBuildHabitatModal(${isl.slot}, ${gslot})">➕ Xây Chuồng Mới</button>
          </div>`;
      }
      const pct = h.capacity_gold > 0 ? Math.min(100, Math.round((h.stored_gold / h.capacity_gold) * 100)) : 0;
      const dStrips = h.dragons.length
        ? h.dragons.map(d => `
            <div class="hab-mini-dragon" title="${esc(d.name_vi)} Lv.${d.level} (+${d.gold_per_min} 🪙/p)" onclick="switchTab('dragons')">
              <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}">
              <div>
                <div style="font-weight:800;color:#fff;">${esc(d.name_vi)}</div>
                <div style="font-size:10.5px;color:#fde047;">Lv.${d.level} ${d.stars ? d.stars + '★' : ''} • +${d.gold_per_min}/p</div>
              </div>
            </div>`).join('')
        : `<span style="font-size:12px;color:#64748b;">Chưa có rồng nào trong chuồng — hãy sang tab Rồng để xếp lên!</span>`;

      const upgBtn = h.upgrade_cost
        ? `<button class="btn-rpg empower" onclick="upgradePortalHabitat(${h.habitat_id}, this)">⬆️ Nâng Lv.${h.level + 1} (${fmtNum(h.upgrade_cost)} 🪙)</button>`
        : `<span class="hub-chip" style="color:#34d399;border-color:rgba(52,211,153,0.4);">✨ Chuồng Tối Đa Lv.3</span>`;

      return `
        <div class="hab-card" style="--hab-col:${esc(h.element_color)};">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <span style="font-weight:900;font-size:14px;color:${esc(h.element_color)};">
              ${esc(h.element_emoji)} Chuồng ${esc(h.element_name)} • Lv.${h.level}
            </span>
            <span style="font-size:11.5px;color:#94a3b8;font-weight:700;">🐉 ${h.dragons.length}/${h.max_dragons} • +${fmtNum(h.gold_per_min)}/p</span>
          </div>
          <div class="hab-dragons-strip">${dStrips}</div>
          <div>
            <div style="display:flex;justify-content:space-between;font-size:12px;margin-bottom:4px;">
              <span style="color:#fde047;font-weight:800;">🪙 ${fmtNum(h.stored_gold)} / ${fmtNum(h.capacity_gold)}</span>
              <span style="color:#94a3b8;">${pct}%</span>
            </div>
            <div class="cap-bar"><div class="cap-fill" style="width:${pct}%"></div></div>
          </div>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-top:2px;">
            <span style="font-size:11px;color:#64748b;">Ô đất #${h.grid_slot}</span>
            ${upgBtn}
          </div>
        </div>`;
    }).join('');

    // Farm cards
    const farmBySlot = {};
    (WORLD_DATA.farms || []).forEach(f => { farmBySlot[Number(f.slot_index)] = f; });
    const farmCards = Array.from({ length: 6 }, (_, idx) => {
      const sno = idx + 1;
      const f = farmBySlot[sno];
      if (!f) {
        const nf = WORLD_DATA.next_farm;
        const canUnlock = nf && nf.slot_index === sno;
        return `
          <div class="farm-card locked">
            <div style="font-weight:800;color:#94a3b8;">🔒 Ô Nông Trại #${sno}</div>
            <div style="font-size:12px;color:#64748b;">Mở khóa để tăng sản lượng Trái Cây nuôi rồng!</div>
            ${canUnlock ? `
              <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;">
                <button class="btn-rpg empower" onclick="unlockPortalFarm('gold', this)">🔓 ${fmtNum(nf.cost_gold)} 🪙</button>
                <button class="btn-rpg hab" onclick="unlockPortalFarm('gems', this)">💎 ${nf.cost_gems}</button>
              </div>` : `<span style="font-size:11.5px;color:#64748b;">Mở tuần tự từ Ô #${nf ? nf.slot_index : 6}</span>`}
          </div>`;
      }
      if (f.state === 'READY') {
        return `
          <div class="farm-card ready">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <span style="font-weight:900;color:#fde047;">🌾 Ô Trại #${sno} • CHÍN!</span>
              <span style="font-size:12px;font-weight:800;color:#34d399;">+${fmtNum(f.yield_food)} 🍖</span>
            </div>
            <div style="font-size:13px;font-weight:700;color:#fff;">${esc(f.crop_name)}</div>
            <button class="btn-rpg feed" onclick="harvestPortalFarms(this)">🧺 Thu Hoạch Ngay!</button>
          </div>`;
      }
      if (f.state === 'GROWING') {
        return `
          <div class="farm-card">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <span style="font-weight:800;color:#38bdf8;">🌱 Ô Trại #${sno}</span>
              <span style="font-size:12px;color:#34d399;font-weight:800;">+${fmtNum(f.yield_food)} 🍖</span>
            </div>
            <div style="font-size:13px;font-weight:700;color:#e2e8f0;">${esc(f.crop_name)}</div>
            <div style="font-size:12.5px;color:#fde047;font-weight:800;" data-world-cd="${f.remaining_sec}">⏳ ${fmtCountdown(f.remaining_sec)}</div>
          </div>`;
      }
      return `
        <div class="farm-card">
          <div style="font-weight:800;color:#cbd5e1;">🪴 Ô Trại #${sno} Đang Trống</div>
          <div style="font-size:12px;color:#94a3b8;">Chọn giống cây để gieo vào ô này:</div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-top:4px;">
            ${WORLD_DATA.crops.map(c => `
              <button class="btn-rpg" onclick="plantPortalCrop('${esc(c.key)}', ${sno}, this)">
                ${esc(c.name_vi.split(' (')[0])} (${fmtNum(c.cost_gold)}🪙)
              </button>`).join('')}
          </div>
        </div>`;
    }).join('');

    const plantAllBtns = fs.empty > 0
      ? `<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px;">
          <span style="font-size:12.5px;color:#94a3b8;font-weight:700;">⚡ Gieo nhanh toàn bộ ${fs.empty} ô trống:</span>
          ${WORLD_DATA.crops.map(c => `
            <button class="btn-rpg feed" onclick="plantPortalCrop('${esc(c.key)}', null, this)">
              🌱 ${esc(c.name_vi)} (${fmtNum(c.cost_gold * fs.empty)} 🪙)
            </button>`).join('')}
        </div>`
      : '';

    root.innerHTML = `
      <div class="hub-hero">
        <div>
          <h2 style="font-size:21px;color:#fde047;margin:0;">🏝️ TRUNG TÂM ĐẢO BAY &amp; NÔNG TRẠI</h2>
          <div class="hub-stats-row">
            <span class="hub-chip">🪙 Ví: <b>${fmtNum(p.gold)}</b></span>
            <span class="hub-chip">🍖 Trái Cây: <b>${fmtNum(p.food)}</b></span>
            <span class="hub-chip">💎 Gems: <b>${fmtNum(p.gems)}</b></span>
            <span class="hub-chip">🪙 Chờ thu trên đảo: <b>${fmtNum(WORLD_DATA.total_collectable_gold)}</b></span>
            <span class="hub-chip">🌾 Ô chín / trống: <b>${fs.ready}</b> / <b>${fs.empty}</b></span>
          </div>
        </div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
          <button class="btn-hub-master" onclick="collectAllPortalHub(this)">✨ THU HOẠCH TẤT CẢ (ĐẢO + VƯỜN)</button>
        </div>
      </div>

      <div class="island-tabs-bar">
        ${islPills}
        ${unlockIslBtn}
        <button class="btn-sm" style="margin-left:auto;" onclick="collectPortalGoldOnly(this)">🪙 Thu Toàn Bộ Vàng (${fmtNum(WORLD_DATA.total_collectable_gold)})</button>
      </div>

      <div class="island-stage theme-${esc(isl.theme)}">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
          <div>
            <h3 style="font-size:18px;color:#fff;margin:0;">${esc(isl.name_vi)} (6 Ô Chuồng)</h3>
            <span style="font-size:12px;color:#cbd5e1;">Đảo này đang tích lũy: <b style="color:#fde047;">${fmtNum(isl.total_collectable)} 🪙</b> • Rồng trong kho chưa xếp chuồng: <b style="color:#38bdf8;">${WORLD_DATA.storage_dragons}</b></span>
          </div>
          <button class="btn-rpg hab" onclick="autoPlacePortalDragons(this)">✨ Tự Động Xếp Rồng Từ Kho Lên Chuồng</button>
        </div>
        <div class="habitat-grid">${habCards}</div>
      </div>

      <div class="farm-section">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
          <div>
            <h3 style="font-size:18px;color:#34d399;margin:0;">🌾 NÔNG TRẠI TRÁI CÂY (FOOD)</h3>
            <span style="font-size:12px;color:#cbd5e1;">Chín: <b>${fs.ready}</b> • Đang trồng: <b>${fs.growing}</b> • Trống: <b>${fs.empty}</b></span>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            ${fs.ready > 0 ? `<button class="btn-rpg feed" onclick="harvestPortalFarms(this)">🧺 Thu Hoạch ${fs.ready} Ô Chín</button>` : ''}
            ${fs.growing > 0 ? `<button class="btn-rpg empower" onclick="speedupPortalFarms(this)">⚡ Chín Tức Thì (${fs.total_speedup_gems} 💎)</button>` : ''}
          </div>
        </div>
        ${plantAllBtns}
        <div class="farm-grid">${farmCards}</div>
      </div>`;
  }

  window.selectPortalIsland = function (slot) {
    ACTIVE_ISLAND_SLOT = Number(slot);
    renderWorldView();
  };

  window.collectAllPortalHub = async function (btn) {
    const res = await apiJson('/api/portal/me/hub/collect', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Thu hoạch thất bại', false); return; }
    burst(btn, '🪙', 12);
    toast(res.message, true);
    await Promise.all([loadPortalWorld(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.collectPortalGoldOnly = async function (btn) {
    const res = await apiJson('/api/portal/me/island/collect_gold', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Lỗi thu vàng', false); return; }
    burst(btn, '🪙', 10);
    toast(res.message, true);
    await Promise.all([loadPortalWorld(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.unlockPortalIsland = async function (btn) {
    if (!confirm('Xác nhận mở khóa Hòn Đảo Bay tiếp theo?')) return;
    const res = await apiJson('/api/portal/me/island/unlock', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Chưa đủ tài nguyên', false); return; }
    burst(btn, '🏝️', 12);
    toast(res.message, true);
    ACTIVE_ISLAND_SLOT = res.island_slot;
    await Promise.all([loadPortalWorld(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.openBuildHabitatModal = function (islandSlot, gridSlot) {
    if (!WORLD_DATA) return;
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <h2 style="color:#fde047;margin-bottom:6px;">🏗️ Xây Chuồng Mới — Đảo #${islandSlot} (Ô #${gridSlot})</h2>
        <p style="color:#94a3b8;font-size:13px;margin-bottom:14px;">Chọn Nguyên Tố chuồng muốn xây (Số dư hiện tại: <b style="color:#fde047;">${fmtNum(WORLD_DATA.player.gold)} 🪙</b>)</p>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(175px,1fr));gap:10px;">
          ${WORLD_DATA.habitat_choices.map(el => `
            <button class="btn-rpg" style="padding:12px;text-align:left;border-color:${esc(el.color)}66;" onclick="confirmBuildHabitat(${islandSlot}, ${gridSlot}, '${esc(el.code)}', this)">
              <div style="font-size:15px;color:${esc(el.color)};margin-bottom:4px;">${esc(el.emoji)} ${esc(el.name_vi)}</div>
              <div style="font-size:11.5px;color:#cbd5e1;">Giá: <b style="color:#fde047;">${fmtNum(el.cost_gold)} 🪙</b></div>
              <div style="font-size:11px;color:#94a3b8;">Sức chứa ${fmtNum(el.base_capacity_gold)} • ${el.max_dragons_lv1} Rồng</div>
            </button>`).join('')}
        </div>
      </div>`;
    bg.classList.add('open');
  };

  window.confirmBuildHabitat = async function (island_slot, grid_slot, element, btn) {
    const res = await apiJson('/api/portal/me/habitat/build', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ island_slot, grid_slot, element }),
    });
    if (!res.ok) { toast(res.error || 'Xây chuồng thất bại', false); return; }
    burst(btn, '✨', 10);
    closeModal();
    toast(res.message, true);
    await loadPortalWorld();
  };

  window.upgradePortalHabitat = async function (habId, btn) {
    const res = await apiJson(`/api/portal/me/habitat/${habId}/upgrade`, { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Nâng cấp chuồng thất bại', false); return; }
    burst(btn, '⬆️', 10);
    toast(res.message, true);
    await loadPortalWorld();
  };

  window.plantPortalCrop = async function (crop_type, slot_index, btn) {
    const res = await apiJson('/api/portal/me/farm/plant', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ crop_type, slot_index }),
    });
    if (!res.ok) { toast(res.error || 'Gieo hạt thất bại', false); return; }
    burst(btn, '🌱', 8);
    toast(res.message, true);
    await loadPortalWorld();
  };

  window.harvestPortalFarms = async function (btn) {
    const res = await apiJson('/api/portal/me/farm/harvest', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Thu hoạch thất bại', false); return; }
    burst(btn, '🍖', 12);
    toast(res.message, true);
    await Promise.all([loadPortalWorld(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.speedupPortalFarms = async function (btn) {
    const res = await apiJson('/api/portal/me/farm/speedup', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Tăng tốc thất bại', false); return; }
    burst(btn, '⚡', 10);
    toast(res.message, true);
    await loadPortalWorld();
  };

  window.unlockPortalFarm = async function (currency, btn) {
    const res = await apiJson('/api/portal/me/farm/unlock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ currency }),
    });
    if (!res.ok) { toast(res.error || 'Mở ô thất bại', false); return; }
    burst(btn, '🌾', 10);
    toast(res.message, true);
    await loadPortalWorld();
  };

  window.autoPlacePortalDragons = async function (btn) {
    const res = await apiJson('/api/portal/me/dragons/auto_place', { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể xếp tự động', false); return; }
    burst(btn, '🐉', 10);
    toast(res.message, true);
    await Promise.all([loadPortalWorld(), DRAGONS_FULL ? loadPortalDragonsFull() : Promise.resolve()]);
  };

  // ==================== 2. DRAGONS: FEED, EMPOWER, RECALL, SUMMON & SHOP ====================

  window.loadPortalDragonsFull = async function loadPortalDragonsFull() {
    const root = document.getElementById('dragons-studio-root');
    if (!root) return;
    const data = await apiJson('/api/portal/me/dragons_full');
    if (data.status === 401 || !data.ok) {
      renderAuthRequiredBox(
        'dragons-studio-root',
        '🐉 Thánh Điện Nuôi Rồng & Tăng Sao',
        'Đăng nhập bằng mã <code>/web</code> để Cho Ăn nâng cấp (mở khóa Tiến Hóa), Tăng Sao 0★ → 5★, Phân Rã Mảnh, Triệu Hồi & Xếp Chuồng!'
      );
      return;
    }
    DRAGONS_FULL = data;
    renderDragonsStudio();
    ensureWorldTimer();
  };

  window.setDragonStudioSubtab = function (sub) {
    DRAGON_SUBTAB = sub;
    renderDragonsStudio();
  };

  window.renderDragonsStudio = function renderDragonsStudio() {
    const root = document.getElementById('dragons-studio-root');
    if (!root || !DRAGONS_FULL) return;
    const p = DRAGONS_FULL.player;

    const searchQ = (document.getElementById('ds-search')?.value || '').trim().toLowerCase();
    const rarFilter = document.getElementById('ds-rarity')?.value || 'ALL';
    const elFilter = document.getElementById('ds-el')?.value || 'ALL';
    const locFilter = document.getElementById('ds-loc')?.value || 'ALL';

    const tr = DRAGONS_FULL.active_training;
    const trainingBannerHtml = tr
      ? `<div style="background:rgba(14,116,144,0.28);border:1px solid #38bdf8;border-radius:14px;padding:12px 16px;margin-bottom:14px;display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;">
           <div>
             <div style="font-weight:900;color:#7dd3fc;font-size:13.5px;">🏋️ Trung Tâm Rèn Luyện: ${esc(tr.dragon_name)} — ${esc(tr.element_emoji)} ${esc(tr.skill_name)} (Lv.${tr.from_level} → Lv.${tr.target_level})</div>
             <div style="font-size:12px;color:#fde047;margin-top:2px;" data-world-cd="${tr.remaining_sec}">${tr.ready ? '✅ Hoàn tất!' : '⏳ ' + fmtCountdown(tr.remaining_sec)}</div>
           </div>
           ${tr.ready
             ? `<button class="btn-rpg feed" onclick="claimPortalSkillTraining(this)">🎓 Nhận Kết Quả Rèn!</button>`
             : `<button class="btn-rpg empower" onclick="speedupPortalSkillTraining(${tr.speedup_gems}, this)">⚡ Tăng Tốc (${tr.speedup_gems} 💎)</button>`}
         </div>`
      : '';

    const headerHtml = `
      <div class="hub-hero" style="margin-bottom:14px;">
        <div>
          <h2 style="font-size:21px;color:#fde047;margin:0;">🐉 THÁNH ĐIỆN NUÔI RỒNG, TĂNG SAO &amp; TRIỆU HỒI</h2>
          <div class="hub-stats-row">
            <span class="hub-chip">🍖 Trái Cây: <b>${fmtNum(p.food)}</b></span>
            <span class="hub-chip">🪙 Vàng: <b>${fmtNum(p.gold)}</b></span>
            <span class="hub-chip">🐉 Tổng Rồng: <b>${DRAGONS_FULL.dragons.length}</b></span>
            <span class="hub-chip">${DRAGONS_FULL.happy_hour ? '🔥 <b style="color:#34d399;">HAPPY HOUR CUỐI TUẦN (Dùng tới 99 Mảnh Vạn Năng!)</b>' : '🃏 Mảnh Vạn Năng: tối đa 20% (Cuối tuần 99!)'}</span>
          </div>
        </div>
        <button class="btn-rpg hab" onclick="autoPlacePortalDragons(this)">✨ Tự Động Xếp Kho Lên Chuồng</button>
      </div>
      ${trainingBannerHtml}
      <div class="sanctuary-subtabs">
        <button class="island-pill ${DRAGON_SUBTAB === 'roster' ? 'active' : ''}" onclick="setDragonStudioSubtab('roster')">🐉 Đàn Rồng (${DRAGONS_FULL.dragons.length})</button>
        <button class="island-pill ${DRAGON_SUBTAB === 'summon' ? 'active' : ''}" onclick="setDragonStudioSubtab('summon')">🔮 Triệu Hồi Mảnh (${DRAGONS_FULL.summon_list.length})</button>
        <button class="island-pill ${DRAGON_SUBTAB === 'shop' ? 'active' : ''}" onclick="setDragonStudioSubtab('shop')">🥚 Mua Rồng Vàng (${DRAGONS_FULL.gold_shop.length})</button>
      </div>`;

    if (DRAGON_SUBTAB === 'summon') {
      const sCards = DRAGONS_FULL.summon_list.length
        ? DRAGONS_FULL.summon_list.map(s => `
            <div class="my-d-card" style="--rar-col:${esc(s.rarity_color)};">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <span class="rar-pill" style="background:${esc(s.rarity_color)};">${esc(s.rarity)}</span>
                <span style="font-size:12px;color:#94a3b8;">#${esc(s.species_id)}</span>
              </div>
              <div class="my-d-hero"><img src="${esc(s.sprite)}" alt="${esc(s.name_vi)}"></div>
              <div style="font-weight:900;font-size:15px;color:#fff;margin-bottom:6px;">${esc(s.name_vi)}</div>
              <div style="font-size:12px;color:#cbd5e1;margin-bottom:8px;">
                Mảnh: <b style="color:#fde047;">${s.own_orbs}</b> ${s.usable_joker ? `+ <b style="color:#38bdf8;">${s.usable_joker} 🃏</b>` : ''} / <b>${s.cost_orbs}</b>
              </div>
              <button class="btn-rpg ${s.can_summon ? 'empower' : ''}" style="width:100%;" ${s.can_summon ? '' : 'disabled'} onclick="summonPortalDragon('${esc(s.species_id)}', this)">
                ${s.can_summon ? '🔮 Triệu Hồi Vào Nhà Ấp!' : `Còn thiếu ${Math.max(0, s.cost_orbs - s.own_orbs - s.usable_joker)} Mảnh`}
              </button>
            </div>`).join('')
        : `<div class="live-card">Hiện bạn chưa có Mảnh Rồng riêng nào trong túi. Hãy Phân Rã rồng trùng hoặc đi Đấu Giá / Phó Bản để kiếm Mảnh!</div>`;
      root.innerHTML = `${headerHtml}<div class="my-dragon-grid">${sCards}</div>`;
      return;
    }

    if (DRAGON_SUBTAB === 'shop') {
      const gCards = DRAGONS_FULL.gold_shop.map(g => `
        <div class="my-d-card" style="--rar-col:#38bdf8;">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <span class="hub-chip">${esc(g.element_emoji)} ${esc(g.element_name)}</span>
            <span style="font-size:12px;color:#94a3b8;">#${esc(g.species_id)}</span>
          </div>
          <div class="my-d-hero"><img src="${esc(g.sprite)}" alt="${esc(g.name_vi)}"></div>
          <div style="font-weight:900;font-size:15px;color:#fff;margin-bottom:4px;">${esc(g.name_vi)}</div>
          <div style="font-size:12px;color:#94a3b8;margin-bottom:8px;">Yêu cầu: Mở Đảo #${g.min_islands}</div>
          <button class="btn-rpg ${g.unlocked ? 'feed' : ''}" style="width:100%;" ${g.unlocked ? '' : 'disabled'} onclick="buyGoldPortalDragon('${esc(g.species_id)}', this)">
            ${g.unlocked ? `🥚 Mua Trứng (${fmtNum(g.cost_gold)} 🪙)` : `🔒 Cần Đảo #${g.min_islands}`}
          </button>
        </div>`).join('');
      root.innerHTML = `${headerHtml}<div class="my-dragon-grid">${gCards}</div>`;
      return;
    }

    // Roster subtab
    const allEls = [];
    const seenEl = new Set();
    DRAGONS_FULL.dragons.forEach(d => d.elements_detail.forEach(e => {
      if (!seenEl.has(e.code)) { seenEl.add(e.code); allEls.push(e); }
    }));

    const filtered = DRAGONS_FULL.dragons.filter(d => {
      if (rarFilter !== 'ALL' && d.rarity !== rarFilter) return false;
      if (elFilter !== 'ALL' && !d.elements.includes(elFilter)) return false;
      if (locFilter === 'ISLAND' && !d.habitat_info) return false;
      if (locFilter === 'STORAGE' && d.habitat_info) return false;
      if (searchQ && !d.name_display.toLowerCase().includes(searchQ) && !d.species_id.includes(searchQ.replace('#', ''))) return false;
      return true;
    });

    const filterBar = `
      <div class="filters" style="margin-bottom:14px;">
        <input id="ds-search" type="text" value="${esc(searchQ)}" placeholder="🔍 Tìm tên hoặc mã #056..." oninput="renderDragonsStudio()">
        <select id="ds-rarity" onchange="renderDragonsStudio()">
          <option value="ALL">Mọi Độ Hiếm</option>
          ${['H', 'M', 'L', 'E', 'VR', 'R', 'C'].map(r => `<option value="${r}" ${rarFilter === r ? 'selected' : ''}>Bậc ${r}</option>`).join('')}
        </select>
        <select id="ds-el" onchange="renderDragonsStudio()">
          <option value="ALL">Mọi Nguyên Tố</option>
          ${allEls.map(e => `<option value="${esc(e.code)}" ${elFilter === e.code ? 'selected' : ''}>${esc(e.emoji)} ${esc(e.name_vi)}</option>`).join('')}
        </select>
        <select id="ds-loc" onchange="renderDragonsStudio()">
          <option value="ALL" ${locFilter === 'ALL' ? 'selected' : ''}>Tất cả vị trí</option>
          <option value="ISLAND" ${locFilter === 'ISLAND' ? 'selected' : ''}>🏝️ Đang ở trên Đảo</option>
          <option value="STORAGE" ${locFilter === 'STORAGE' ? 'selected' : ''}>📦 Đang trong Kho</option>
        </select>
      </div>`;

    const cardsHtml = filtered.map(d => {
      const starsStr = d.stars > 0 ? '★'.repeat(d.stars) + '☆'.repeat(5 - d.stars) : '☆☆☆☆☆';
      const habBadge = d.habitat_info
        ? `🏝️ Đảo #${d.habitat_info.island_slot} • ${esc(d.habitat_info.element_emoji)} Ô #${d.habitat_info.grid_slot}`
        : `📦 Trong Kho (Chưa xếp chuồng)`;
      const emp = d.empower_info;
      const empLabel = emp.next_star === null
        ? '👑 MAX 5★'
        : `⭐ Lên ${emp.next_star}★ (${emp.own_orbs}${emp.usable_joker ? '+' + emp.usable_joker + '🃏' : ''}/${emp.orb_cost})`;

      const fc = d.feed_costs;
      const isMaxLv = d.level >= DRAGONS_FULL.max_level;
      const rankPill = d.rank && d.rank.code !== 'UNRANKED'
        ? `<span class="hub-chip" style="padding:2px 7px;font-size:10.5px;">${esc(d.rank.emoji)} ${esc(d.rank.short_label)}</span>`
        : '';
      const perkPills = (d.perks || []).map(pk => {
        const iconMap = { phoenix: '🔥', damage: '⚔️', health: '❤️', breeding: '🥚' };
        return `<span class="hub-chip" style="padding:2px 7px;font-size:10.5px;border-color:#fde04766;">${iconMap[pk.perk_type] || '💎'} Lv.${pk.perk_level}</span>`;
      }).join('');
      return `
        <div class="my-d-card" style="--rar-col:${esc(d.rarity_color)};">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <span class="rar-pill" style="background:${esc(d.rarity_color)};font-size:11px;font-weight:900;">${esc(d.rarity)} • Lv.${d.level}</span>
            <span class="star-ribbon">${starsStr}</span>
          </div>
          <div class="my-d-hero">
            <img src="${esc(d.sprite)}" alt="${esc(d.name_display)}" class="${d.is_shiny ? 'shiny-img' : ''}">
            <span style="position:absolute;bottom:6px;left:8px;font-size:11px;font-weight:800;color:#cbd5e1;">#${esc(d.species_id)} ${d.is_shiny ? '✨ SHINY' : ''}</span>
            <span style="position:absolute;bottom:6px;right:8px;font-size:11px;font-weight:800;color:#fde047;">⚔️ ${fmtNum(d.power)}</span>
          </div>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
            <div style="font-weight:900;font-size:15px;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(d.name_display)}</div>
            <button title="Đổi biệt danh rồng" style="background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.14);color:#cbd5e1;border-radius:7px;padding:2px 6px;font-size:11px;cursor:pointer;flex-shrink:0;" onclick="openRenameDragonModal('${esc(d.dragon_uid)}')">✏️</button>
          </div>
          <div style="display:flex;gap:4px;flex-wrap:wrap;margin:5px 0;">
            ${d.elements_detail.map(e => `<span class="el-mini" style="background:${esc(e.color)}cc;">${esc(e.emoji)} ${esc(e.name_vi)}</span>`).join('')}
            ${rankPill}${perkPills}
          </div>
          <div class="stat-mini-row">
            <div class="stat-mini-box">❤️ HP<b>${fmtNum(d.stats.hp)}</b></div>
            <div class="stat-mini-box">⚔️ ATK<b>${fmtNum(d.stats.atk)}</b></div>
            <div class="stat-mini-box">🪙/phút<b>+${fmtNum(d.gold_per_min)}</b></div>
          </div>
          <div style="font-size:11.5px;color:${d.habitat_info ? '#7dd3fc' : '#fbbf24'};margin-bottom:6px;font-weight:700;">${habBadge}</div>
          <div class="action-btn-row">
            <button class="btn-rpg feed" ${isMaxLv ? 'disabled' : ''} onclick="feedPortalDragon('${esc(d.dragon_uid)}', 1, this)">
              ${isMaxLv ? 'MAX Lv' : `🍖 +1 Lv (${fmtNum(fc.plus_1)})`}
            </button>
            <button class="btn-rpg feed" ${isMaxLv ? 'disabled' : ''} onclick="feedPortalDragon('${esc(d.dragon_uid)}', ${fc.plus_5_levels || 1}, this)">
              ${isMaxLv ? 'Lv.40' : `🍖 +${fc.plus_5_levels} Lv (${fmtNum(fc.plus_5)})`}
            </button>
            <button class="btn-rpg empower" ${emp.can_empower ? '' : 'disabled'} onclick="empowerPortalDragon('${esc(d.dragon_uid)}', this)">
              ${empLabel}
            </button>
          </div>
          <div class="action-btn-row" style="margin-top:6px;">
            <button class="btn-rpg" style="background:linear-gradient(135deg,#4f46e5,#7c3aed);border-color:transparent;" onclick="openDragonArmoryModal('${esc(d.dragon_uid)}')">
              🔮 Ngọc &amp; Skill
            </button>
            <button class="btn-rpg hab" onclick="openDragonHabitatModal('${esc(d.dragon_uid)}')">
              🏡 Chuồng
            </button>
            <button class="btn-rpg recall" onclick="recallPortalDragon('${esc(d.dragon_uid)}', this)">
              ♻️ Phân Rã
            </button>
          </div>
        </div>`;
    }).join('');

    root.innerHTML = `${headerHtml}${filterBar}<div class="my-dragon-grid">${cardsHtml || '<div class="live-card">Không tìm thấy rồng phù hợp bộ lọc.</div>'}</div>`;
  };

  window.feedPortalDragon = async function (dragonUid, levels, btn) {
    const res = await apiJson(`/api/portal/me/dragons/${dragonUid}/feed`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ levels }),
    });
    if (!res.ok) { toast(res.error || 'Cho ăn thất bại', false); return; }
    burst(btn, '🍖', 9);
    toast(res.message, true);
    if (res.evolved) {
      showCelebModal({
        badge: '✨ TIẾN HÓA THÀNH CÔNG ✨',
        title: `${res.name_vi} (Lv.${res.new_level})`,
        subtitle: `Hình thái mới: ${res.new_stage.toUpperCase()} • Lực chiến ${fmtNum(res.power)}`,
        sprite: res.sprite,
        isShiny: res.is_shiny,
        statsText: `❤️ HP ${fmtNum(res.new_stats.hp)} • ⚔️ ATK ${fmtNum(res.new_stats.atk)} • ⚡ SPD ${fmtNum(res.new_stats.spd)}`,
      });
    }
    await Promise.all([loadPortalDragonsFull(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.empowerPortalDragon = async function (dragonUid, btn) {
    const res = await apiJson(`/api/portal/me/dragons/${dragonUid}/empower`, { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Tăng sao thất bại', false); return; }
    burst(btn, '⭐', 14);
    toast(res.message, true);
    showCelebModal({
      badge: '⭐ THĂNG HOA TINH TÚ (EMPOWER) ⭐',
      title: `${res.name_vi} đạt ${res.new_stars}★!`,
      subtitle: `Tiêu hao ${res.real_orbs_spent} Mảnh${res.joker_orbs_used ? ` + ${res.joker_orbs_used} Mảnh Vạn Năng` : ''}`,
      sprite: res.sprite,
      isShiny: false,
      statsText: `Tăng mạnh HP, ATK & Sản lượng Vàng mỗi phút!`,
    });
    await Promise.all([loadPortalDragonsFull(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.recallPortalDragon = async function (dragonUid, btn) {
    const dObj = DRAGONS_FULL?.dragons?.find(x => x.dragon_uid === dragonUid);
    const dName = dObj ? dObj.name_display : 'con rồng này';
    const orbs = dObj ? dObj.recall_orbs : 40;
    if (!confirm(`⚠️ Xác nhận PHÂN RÃ ${dName} để nhận +${orbs} Mảnh Rồng?\nCon rồng này sẽ biến mất vĩnh viễn!`)) return;
    const res = await apiJson(`/api/portal/me/dragons/${dragonUid}/recall`, { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Phân rã thất bại', false); return; }
    burst(btn, '🔮', 12);
    toast(res.message, true);
    await Promise.all([loadPortalDragonsFull(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.summonPortalDragon = async function (species_id, btn) {
    const res = await apiJson('/api/portal/me/dragons/summon', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ species_id }),
    });
    if (!res.ok) { toast(res.error || 'Triệu hồi thất bại', false); return; }
    burst(btn, '🔮', 12);
    toast(res.message, true);
    await Promise.all([loadPortalDragonsFull(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.buyGoldPortalDragon = async function (species_id, btn) {
    const res = await apiJson('/api/portal/me/dragons/buy_gold', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ species_id }),
    });
    if (!res.ok) { toast(res.error || 'Mua rồng thất bại', false); return; }
    burst(btn, '🥚', 10);
    toast(res.message, true);
    await Promise.all([loadPortalDragonsFull(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.openDragonHabitatModal = async function (dragonUid) {
    const dObj = DRAGONS_FULL?.dragons?.find(x => x.dragon_uid === dragonUid);
    const name = dObj ? dObj.name_display : 'Rồng';
    const currentHabId = dObj && dObj.habitat_id ? Number(dObj.habitat_id) : 0;
    const data = await apiJson(`/api/portal/me/dragons/${dragonUid}/compatible_habitats`);
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    const habBtns = (data.habitats || []).map(h => `
      <button class="btn-rpg hab" style="padding:11px;text-align:left;" onclick="movePortalDragonHabitat('${esc(dragonUid)}', ${h.habitat_id}, this)">
        <div style="font-size:14px;">${esc(h.emoji)} Đảo #${h.island_slot} • Chuồng #${h.grid_slot} (${esc(h.element_name)} Lv.${h.level})</div>
        <div style="font-size:11.5px;color:#cbd5e1;">Đang chứa: ${h.occupied}/${h.capacity} rồng</div>
      </button>`).join('');
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <h2 style="color:#fde047;margin-bottom:6px;">🏡 Xếp Chuồng Cho ${esc(name)}</h2>
        <p style="color:#94a3b8;font-size:13px;margin-bottom:14px;">Chọn chuồng hợp hệ còn chỗ trống hoặc đưa rồng về Kho:</p>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;">
          ${habBtns || '<div style="color:#fbbf24;font-size:13px;">Chưa có chuồng trống hợp hệ nào! Hãy sang Đảo Bay xây thêm hoặc nâng cấp chuồng.</div>'}
          ${currentHabId ? `<button class="btn-rpg recall" style="padding:11px;" onclick="movePortalDragonHabitat('${esc(dragonUid)}', null, this)">📦 Cất Rồng Về Kho Lưu Trữ</button>` : ''}
        </div>
      </div>`;
    bg.classList.add('open');
  };

  window.movePortalDragonHabitat = async function (dragonUid, habitat_id, btn) {
    const res = await apiJson(`/api/portal/me/dragons/${dragonUid}/habitat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ habitat_id }),
    });
    if (!res.ok) { toast(res.error || 'Không thể chuyển chuồng', false); return; }
    burst(btn, '🏡', 10);
    closeModal();
    toast(res.message, true);
    await Promise.all([loadPortalDragonsFull(), WORLD_DATA ? loadPortalWorld() : Promise.resolve()]);
  };

  window.openRenameDragonModal = function (dragonUid) {
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    const d = DRAGONS_FULL && (DRAGONS_FULL.dragons || []).find(x => x.dragon_uid === dragonUid);
    const currentName = d ? (d.nickname || d.name_display || '') : '';
    body.style.gridTemplateColumns = '1fr';
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <h2 style="color:#fde047;margin-bottom:6px;">✏️ Đổi Biệt Danh Rồng</h2>
        <p style="color:#94a3b8;font-size:13px;margin-bottom:12px;">Biệt danh tối đa 24 ký tự — đồng bộ tức thì với Discord <code>/rong</code> &amp; <code>/bxh</code>.</p>
        <input id="dr-nick-input" type="text" maxlength="24" value="${esc(currentName)}" placeholder="Nhập biệt danh mới..." style="width:100%;padding:10px 12px;border-radius:10px;background:#090d1c;border:1px solid #475569;color:#fff;font-size:14px;margin-bottom:12px;">
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn-hub-master" onclick="saveDragonNickname('${esc(dragonUid)}', false, this)">💾 Lưu Biệt Danh</button>
          <button class="btn-rpg" onclick="saveDragonNickname('${esc(dragonUid)}', true, this)">♻️ Khôi Phục Tên Gốc</button>
        </div>
      </div>`;
    bg.classList.add('open');
  };

  window.saveDragonNickname = async function (dragonUid, clearName, btn) {
    const inp = document.getElementById('dr-nick-input');
    const nickname = clearName ? '' : (inp ? inp.value.trim() : '');
    const res = await apiJson(`/api/portal/me/dragons/${dragonUid}/rename`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ nickname }),
    });
    if (!res.ok) { toast(res.error || 'Đổi tên thất bại', false); return; }
    burst(btn, '✏️', 8);
    closeModal();
    toast(res.message.replace(/\*\*/g, ''), true);
    await Promise.all([loadPortalDragonsFull(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };
})();
