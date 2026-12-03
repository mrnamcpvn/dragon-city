/* Island, Farm Garden & Full Dragon Sanctuary Controller for Dragon Realm Portal V2 */
(function () {
  const { esc, fmtNum, fmtCompact, fmtCountdown, toast, burst, apiJson, showCelebModal } = window.DRFX;

  const SVG = {
    pencil: `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>`,
    sword: `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="14.5 17.5 3 6 3 3 6 3 17.5 14.5"/><line x1="13" y1="19" x2="19" y2="13"/><line x1="16" y1="16" x2="20" y2="20"/></svg>`,
    heart: `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="#f87171" stroke-width="2.2"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>`,
    coin: `<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="#e5b85c" stroke-width="2.2"><circle cx="12" cy="12" r="9"/><path d="M12 7v10"/></svg>`,
    spark: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l2.4 7.2L22 12l-7.6 2.8L12 22l-2.4-7.2L2 12l7.6-2.8z"/></svg>`,
    home: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/></svg>`,
    recall: `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="1 4 1 10 7 10"/><path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10"/></svg>`,
    runeRing: `<svg class="dc-rune-ring" viewBox="0 0 160 160" fill="none" stroke="currentColor"><circle cx="80" cy="80" r="72" stroke-width="1" stroke-dasharray="4 6"/><circle cx="80" cy="80" r="56" stroke-width="0.9" stroke-opacity="0.7"/><polygon points="80,14 137,113 23,113" stroke-width="0.8" stroke-opacity="0.5"/><polygon points="80,146 23,47 137,47" stroke-width="0.8" stroke-opacity="0.5"/></svg>`,
  };

  let WORLD_DATA = null;
  let ACTIVE_ISLAND_SLOT = 1;
  let WORLD_CAMERA = 'island';
  let DRAGONS_FULL = null;
  let DRAGON_SUBTAB = 'roster';
  let WORLD_TICK_ID = null;

  const WORLD_ART = {
    meadow: '/static/img/world/island_meadow.webp',
    volcanic: '/static/img/world/island_volcanic.webp',
    frost: '/static/img/world/island_frost.webp',
    eclipse: '/static/img/world/island_eclipse.webp',
    crystal_vip: '/static/img/world/island_crystal_vip.webp',
    farm: '/static/img/world/island_farm.webp',
  };

  const CROP_SVG = {
    sprout: `<svg class="wg-crop-visual" viewBox="0 0 64 64" fill="none"><path d="M32 54V28" stroke="#22c55e" stroke-width="4" stroke-linecap="round"/><path d="M32 36C22 36 15 28 16 18C25 18 32 25 32 36Z" fill="#4ade80" stroke="#14532d" stroke-width="2"/><path d="M32 30C42 30 49 22 48 12C39 12 32 19 32 30Z" fill="#22c55e" stroke="#14532d" stroke-width="2"/><circle cx="32" cy="14" r="3" fill="#fef08a"/></svg>`,
    ripe: `<svg class="wg-crop-visual" viewBox="0 0 64 64" fill="none"><ellipse cx="32" cy="40" rx="22" ry="15" fill="#16a34a" stroke="#14532d" stroke-width="2"/><ellipse cx="22" cy="34" rx="12" ry="10" fill="#22c55e"/><ellipse cx="42" cy="34" rx="12" ry="10" fill="#22c55e"/><ellipse cx="32" cy="28" rx="14" ry="11" fill="#4ade80"/><circle cx="22" cy="36" r="6" fill="#f43f5e" stroke="#fef08a" stroke-width="1.8"/><circle cx="42" cy="35" r="6" fill="#f59e0b" stroke="#fef08a" stroke-width="1.8"/><circle cx="32" cy="25" r="7" fill="#ec4899" stroke="#fef08a" stroke-width="2"/><circle cx="30" cy="23" r="2" fill="#fff"/></svg>`,
  };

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
    const fs = WORLD_DATA.farms_summary;
    const isl = WORLD_DATA.islands.find(i => i.slot === ACTIVE_ISLAND_SLOT) || WORLD_DATA.islands[0];

    const farmBadgeNum = fs.ready > 0 ? fs.ready : fs.empty;
    const farmBadgeStyle = fs.ready > 0 ? 'background:#f59e0b;color:#161005;' : 'background:#10b981;color:#fff;';

    // Floating Island selector chips (shown when in Island camera)
    const islChips = WORLD_DATA.islands.map(i => `
      <button class="wg-isl-chip ${i.slot === isl.slot ? 'active' : ''}" onclick="selectPortalIsland(${i.slot})">
        <span>${esc(i.name_vi)}</span>
        <span style="color:#f6d58e;">${fmtCompact(i.total_collectable)}</span>
      </button>`).join('');

    const unlockIslChip = WORLD_DATA.next_island
      ? `<button class="wg-isl-chip unlock" onclick="unlockPortalIsland(this)">
          + Mở ${esc(WORLD_DATA.next_island.name_vi)} (${fmtCompact(WORLD_DATA.next_island.cost)} ${WORLD_DATA.next_island.currency === 'gems' ? '💎' : '🪙'})
        </button>`
      : '';

    let sceneHtml = '';
    let backdropUrl = WORLD_ART[isl.theme] || WORLD_ART.meadow;
    let bottomStatusHtml = '';
    let quickDockHtml = '';

    if (WORLD_CAMERA === 'island') {
      const habByGrid = {};
      (isl.habitats || []).forEach(h => { habByGrid[Number(h.grid_slot)] = h; });

      const plotsHtml = Array.from({ length: 6 }, (_, idx) => {
        const gslot = idx + 1;
        const h = habByGrid[gslot];
        if (!h) {
          return `
            <div class="wg-plot-anchor slot-${gslot}">
              <div class="wg-empty-plot" title="Xây chuồng mới tại Ô #${gslot}" onclick="openBuildHabitatModal(${isl.slot}, ${gslot})">
                <span class="wg-empty-tag">+ Xây Chuồng #${gslot}</span>
              </div>
            </div>`;
        }
        const pct = h.capacity_gold > 0 ? Math.min(100, Math.round((h.stored_gold / h.capacity_gold) * 100)) : 0;
        const dragonsOnPad = h.dragons.slice(0, 3).map(d =>
          `<img class="wg-hab-dragon-sprite ${d.is_shiny ? 'shiny-img' : ''}" src="${esc(d.sprite)}" alt="${esc(d.name_vi)}">`
        ).join('');
        const coinBubble = h.stored_gold > 0
          ? `<button type="button" class="wg-coin-bubble ${pct >= 80 ? 'full' : ''}" title="Bấm để thu vàng ngay!" onclick="event.stopPropagation(); collectPortalGoldOnly(this)">
               ${SVG.coin} ${fmtNum(h.stored_gold)}
             </button>`
          : '';
        const upgChip = h.upgrade_cost
          ? `<button type="button" class="wg-hab-upg-chip" onclick="event.stopPropagation(); upgradePortalHabitat(${h.habitat_id}, this)">⬆ Lv.${h.level + 1} · ${fmtCompact(h.upgrade_cost)}</button>`
          : '';

        return `
          <div class="wg-plot-anchor slot-${gslot}">
            <div class="wg-habitat" style="--hab-col:${esc(h.element_color)};" onclick="openHabitatDetailModal(${h.habitat_id})">
              ${coinBubble}
              <div class="wg-hab-dragons">${dragonsOnPad}</div>
              <div class="wg-hab-pad"></div>
              <div class="wg-hab-plate">
                <span class="wg-hab-plate-title">${esc(h.element_emoji)} ${esc(h.element_name)}</span>
                <span class="wg-hab-plate-lv">Lv.${h.level}</span>
              </div>
              <div class="wg-hab-mini-bar" title="Tích lũy ${fmtNum(h.stored_gold)} / ${fmtNum(h.capacity_gold)} Vàng (${pct}%)">
                <div class="wg-hab-mini-fill" style="width:${pct}%"></div>
              </div>
              ${upgChip}
            </div>
          </div>`;
      }).join('');

      sceneHtml = `<div class="wg-world-layer habitat-grid">${plotsHtml}</div>`;
      bottomStatusHtml = `
        <div class="wg-status-pill">
          <strong>${esc(isl.name_vi)}</strong>
          <span>Chờ thu: <b style="color:#f6d58e;">${fmtNum(isl.total_collectable)}</b> Vàng</span>
          <span>• Rồng trong kho: <b style="color:#7dd3fc;">${WORLD_DATA.storage_dragons}</b></span>
          <span>• Mẹo: Bấm vào bong bóng vàng để thu nhanh hoặc bấm vào chuồng để xem chi tiết</span>
        </div>`;

      quickDockHtml = `
        <div class="wg-quick-dock">
          <div style="font-size:12.5px;color:#b6aec4;">
            <strong style="color:#fef0c7;">Lối tắt nhanh:</strong>
            Tổng vàng chờ thu toàn bộ đảo: <b style="color:#f6d58e;">${fmtNum(WORLD_DATA.total_collectable_gold)}</b> •
            Nông trại: <b style="color:#6ee7b7;">${fs.ready} chín / ${fs.growing} đang mọc / ${fs.empty} trống</b>
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            <button class="btn-sm" onclick="collectPortalGoldOnly(this)">Thu Toàn Bộ Vàng (${fmtCompact(WORLD_DATA.total_collectable_gold)})</button>
            <button class="btn-rpg hab" onclick="setWorldCamera('farm')">Sang Nông Trại Trên Mây</button>
          </div>
        </div>`;
    } else {
      // SKY FARM CAMERA
      backdropUrl = WORLD_ART.farm;
      const farmBySlot = {};
      (WORLD_DATA.farms || []).forEach(f => { farmBySlot[Number(f.slot_index)] = f; });

      const farmPlotsHtml = Array.from({ length: 6 }, (_, idx) => {
        const sno = idx + 1;
        const f = farmBySlot[sno];
        if (!f) {
          const nf = WORLD_DATA.next_farm;
          const canUnlock = nf && nf.slot_index === sno;
          return `
            <div class="wg-farm-anchor fslot-${sno}" onclick="${canUnlock ? 'openUnlockFarmModal()' : ''}">
              <div class="wg-soil-bed locked">
                <span style="font-size:18px;opacity:0.75;">🔒</span>
              </div>
              <span class="wg-farm-tag" style="color:${canUnlock ? '#f6d58e' : '#94a3b8'};">
                ${canUnlock ? `Mở Ô #${sno} (${fmtCompact(nf.cost_gold)})` : `Ô Khóa #${sno}`}
              </span>
            </div>`;
        }
        if (f.state === 'READY') {
          return `
            <div class="wg-farm-anchor fslot-${sno}" onclick="harvestPortalFarms(this)">
              <button type="button" class="wg-coin-bubble full" style="top:-58px;" onclick="event.stopPropagation(); harvestPortalFarms(this)">
                +${fmtCompact(f.yield_food)} Trái Cây
              </button>
              <div class="wg-soil-bed ready">${CROP_SVG.ripe}</div>
              <span class="wg-farm-tag" style="border-color:#fde047;color:#fef08a;">Thu hoạch #${sno}</span>
            </div>`;
        }
        if (f.state === 'GROWING') {
          return `
            <div class="wg-farm-anchor fslot-${sno}" title="${esc(f.crop_name)} (+${fmtNum(f.yield_food)} Trái Cây)">
              <div class="wg-soil-bed">${CROP_SVG.sprout}</div>
              <span class="wg-farm-tag" style="color:#7dd3fc;" data-world-cd="${f.remaining_sec}">⏳ ${fmtCountdown(f.remaining_sec)}</span>
            </div>`;
        }
        return `
          <div class="wg-farm-anchor fslot-${sno}" onclick="openPlantCropModal(${sno})">
            <div class="wg-soil-bed"><span style="color:#f6d58e;font-size:20px;font-weight:700;">+</span></div>
            <span class="wg-farm-tag" style="border-color:rgba(52,211,153,0.55);color:#6ee7b7;">Gieo Hạt Ô #${sno}</span>
          </div>`;
      }).join('');

      sceneHtml = `<div class="wg-world-layer habitat-grid">${farmPlotsHtml}</div>`;
      bottomStatusHtml = `
        <div class="wg-status-pill">
          <strong>Nông Trại Trên Mây</strong>
          <span>Chín: <b style="color:#f6d58e;">${fs.ready}</b> • Đang mọc: <b style="color:#7dd3fc;">${fs.growing}</b> • Trống: <b style="color:#6ee7b7;">${fs.empty}</b></span>
          <span>• Bấm vào luống đất để gieo hạt hoặc thu hoạch trực tiếp</span>
        </div>`;

      const quickPlantBtns = fs.empty > 0
        ? WORLD_DATA.crops.map(c => `
            <button class="btn-rpg feed" onclick="plantPortalCrop('${esc(c.key)}', null, this)">
              ${esc(c.name_vi.split(' (')[0])} (${fmtCompact(c.cost_gold * fs.empty)})
            </button>`).join('')
        : `<span style="font-size:12.5px;color:#94a3b8;">Tất cả ô vườn đã được gieo trồng.</span>`;

      quickDockHtml = `
        <div class="wg-quick-dock">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong style="font-size:12.5px;color:#fef0c7;">Gieo nhanh ${fs.empty} ô trống:</strong>
            ${quickPlantBtns}
          </div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;">
            ${fs.ready > 0 ? `<button class="btn-sm" onclick="harvestPortalFarms(this)">Thu Hoạch ${fs.ready} Ô Chín</button>` : ''}
            ${fs.growing > 0 ? `<button class="btn-rpg empower" onclick="speedupPortalFarms(this)">Chín Tức Thì (${fs.total_speedup_gems} Gems)</button>` : ''}
          </div>
        </div>`;
    }

    root.innerHTML = `
      <div class="wg-viewport">
        <div class="wg-backdrop" style="background-image:url('${esc(backdropUrl)}');"></div>
        <div class="wg-vignette"></div>
        <div class="wg-mist"></div>

        <div class="wg-hud-top">
          <div class="wg-hud-left">
            <div class="wg-camera-switch">
              <button class="wg-cam-btn ${WORLD_CAMERA === 'island' ? 'active' : ''}" onclick="setWorldCamera('island')">
                Đảo Bay (${WORLD_DATA.islands.length})
              </button>
              <button class="wg-cam-btn ${WORLD_CAMERA === 'farm' ? 'active' : ''}" onclick="setWorldCamera('farm')">
                Nông Trại
                ${farmBadgeNum > 0 ? `<span class="wg-cam-badge" style="${farmBadgeStyle}">${farmBadgeNum}</span>` : ''}
              </button>
            </div>
            ${WORLD_CAMERA === 'island' ? `<div class="wg-island-strip">${islChips}${unlockIslChip}</div>` : ''}
          </div>

          <div class="wg-hud-actions">
            ${WORLD_DATA.storage_dragons > 0 && WORLD_CAMERA === 'island'
              ? `<button class="wg-cta-glass" onclick="autoPlacePortalDragons(this)">Xếp ${WORLD_DATA.storage_dragons} Rồng Lên Đảo</button>`
              : ''}
            <button class="wg-cta-collect" onclick="collectAllPortalHub(this)">Thu Hoạch Tất Cả</button>
          </div>
        </div>

        ${sceneHtml}

        <div class="wg-hud-bottom">
          ${bottomStatusHtml}
        </div>
      </div>
      ${quickDockHtml}`;
  }

  window.setWorldCamera = function (cam) {
    WORLD_CAMERA = cam === 'farm' ? 'farm' : 'island';
    renderWorldView();
  };

  window.openHabitatDetailModal = function (habitatId) {
    if (!WORLD_DATA) return;
    let h = null;
    for (const isl of (WORLD_DATA.islands || [])) {
      const found = (isl.habitats || []).find(x => Number(x.habitat_id) === Number(habitatId));
      if (found) { h = found; break; }
    }
    if (!h) return;
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    const pct = h.capacity_gold > 0 ? Math.min(100, Math.round((h.stored_gold / h.capacity_gold) * 100)) : 0;
    const dRows = h.dragons.length
      ? h.dragons.map(d => `
          <div class="hab-mini-dragon" style="padding:8px 12px;" onclick="closeModal(); switchTab('dragons');">
            <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}" style="width:48px;height:48px;">
            <div>
              <div style="font-family:var(--font-display);font-size:15px;font-weight:700;color:#fff;">${esc(d.name_vi)}</div>
              <div style="font-size:12px;color:#f6d58e;">Lv.${d.level} ${d.stars ? d.stars + '★' : ''} • +${fmtNum(d.gold_per_min)} Vàng/phút</div>
            </div>
          </div>`).join('')
      : `<p style="color:#94a3b8;font-size:13px;">Chuồng đang trống — hãy bấm "Xếp Rồng Lên Đảo" hoặc vào tab Đàn Rồng.</p>`;
    body.style.gridTemplateColumns = '1fr';
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <h2 style="font-family:var(--font-display);color:${esc(h.element_color)};margin-bottom:4px;">${esc(h.element_emoji)} Chuồng ${esc(h.element_name)} • Cấp ${h.level}</h2>
        <p style="color:#b6aec4;font-size:13px;margin-bottom:12px;">Sức chứa rồng: <b>${h.dragons.length}/${h.max_dragons}</b> • Sản lượng: <b style="color:#f6d58e;">+${fmtNum(h.gold_per_min)} Vàng/phút</b></p>
        <div style="margin-bottom:14px;">
          <div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:5px;">
            <span style="color:#f6d58e;font-weight:700;">Vàng đang tích lũy: ${fmtNum(h.stored_gold)} / ${fmtNum(h.capacity_gold)}</span>
            <span style="color:#b6aec4;">${pct}%</span>
          </div>
          <div class="cap-bar"><div class="cap-fill" style="width:${pct}%"></div></div>
        </div>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;margin-bottom:16px;">${dRows}</div>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          ${h.stored_gold > 0 ? `<button class="btn-sm" onclick="closeModal(); collectPortalGoldOnly(this)">Thu Vàng Ngay</button>` : ''}
          ${h.upgrade_cost ? `<button class="btn-rpg empower" onclick="closeModal(); upgradePortalHabitat(${h.habitat_id}, this)">Nâng Chuồng Lv.${h.level + 1} (${fmtNum(h.upgrade_cost)} Vàng)</button>` : `<span class="hub-chip" style="color:#34d399;">Chuồng Đạt Cấp Tối Đa Lv.3</span>`}
          <button class="btn-rpg hab" onclick="closeModal(); switchTab('dragons')">Quản Lý Đàn Rồng</button>
        </div>
      </div>`;
    bg.classList.add('open');
  };

  window.openPlantCropModal = function (slotIndex) {
    if (!WORLD_DATA) return;
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <h2 style="font-family:var(--font-display);color:#fef0c7;margin-bottom:6px;">Gieo Hạt Giống — Luống #${slotIndex}</h2>
        <p style="color:#b6aec4;font-size:13px;margin-bottom:14px;">Chọn loại Trái Cây Rồng để gieo vào luống đất này:</p>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;">
          ${WORLD_DATA.crops.map(c => `
            <button class="btn-rpg" style="padding:12px;text-align:left;border-color:rgba(52,211,153,0.35);" onclick="closeModal(); plantPortalCrop('${esc(c.key)}', ${slotIndex}, this)">
              <div style="font-size:14px;font-weight:700;color:#6ee7b7;margin-bottom:4px;">${esc(c.name_vi)}</div>
              <div style="font-size:12px;color:#f6d58e;">Giá gieo: <b>${fmtNum(c.cost_gold)} Vàng</b></div>
              <div style="font-size:11.5px;color:#b6aec4;">Thu hoạch: <b>+${fmtNum(c.yield_food)} Trái Cây</b></div>
            </button>`).join('')}
        </div>
      </div>`;
    bg.classList.add('open');
  };

  window.openUnlockFarmModal = function () {
    if (!WORLD_DATA || !WORLD_DATA.next_farm) return;
    const nf = WORLD_DATA.next_farm;
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <h2 style="font-family:var(--font-display);color:#fef0c7;margin-bottom:6px;">Mở Khóa Luống Nông Trại #${nf.slot_index}</h2>
        <p style="color:#b6aec4;font-size:13px;margin-bottom:14px;">Mở thêm đất canh tác để tăng sản lượng Trái Cây nuôi rồng mỗi ngày.</p>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <button class="btn-rpg empower" onclick="closeModal(); unlockPortalFarm('gold', this)">Mở bằng ${fmtNum(nf.cost_gold)} Vàng</button>
          <button class="btn-rpg hab" onclick="closeModal(); unlockPortalFarm('gems', this)">Mở bằng ${nf.cost_gems} Gems</button>
        </div>
      </div>`;
    bg.classList.add('open');
  };

  window.selectPortalIsland = function (slot) {
    ACTIVE_ISLAND_SLOT = Number(slot);
    WORLD_CAMERA = 'island';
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

    const champ = (DRAGONS_FULL.dragons || []).slice().sort((a, b) => (b.power || 0) - (a.power || 0))[0];
    const champHtml = champ ? `
      <div class="hub-champion-spotlight">
        <img src="${esc(champ.sprite)}" alt="${esc(champ.name_display)}" class="${champ.is_shiny ? 'shiny-img' : ''}">
        <div>
          <div style="font-size:10.5px;text-transform:uppercase;letter-spacing:0.08em;color:#e5b85c;font-weight:700;">Chủ Lực Đàn Rồng</div>
          <div style="font-family:var(--font-display);font-size:16.5px;font-weight:700;color:#f6f2eb;">${esc(champ.name_display)}</div>
          <div style="font-size:12px;color:#b6aec4;">Lv.${champ.level}${champ.stars ? ' • ' + champ.stars + '★' : ''} • <b style="color:#f6d58e;">${fmtNum(champ.power)} LC</b></div>
        </div>
      </div>` : '';

    const headerHtml = `
      <div class="hub-hero" style="margin-bottom:16px;">
        <div>
          <h2 style="margin:0;">Thánh Điện Nuôi Rồng &amp; Tăng Sao</h2>
          <div class="hub-hero-lead">Huấn luyện cấp độ, khai mở sao rồng và khảm ngọc tăng sức mạnh chiến đấu</div>
          <div class="hub-stats-row">
            <span class="hub-chip">Tổng đàn rồng: <b>${DRAGONS_FULL.dragons.length}</b></span>
            <span class="hub-chip">${DRAGONS_FULL.happy_hour ? '<b style="color:#34d399 !important;">Happy Hour Cuối Tuần: Dùng tới 99 Mảnh Vạn Năng</b>' : 'Mảnh Vạn Năng: tối đa 20% (Cuối tuần 99!)'}</span>
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;">
          ${champHtml}
          <button class="btn-rpg hab" onclick="autoPlacePortalDragons(this)">Tự Động Xếp Chuồng</button>
        </div>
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
            <div class="my-d-card rar-${esc(s.rarity)}" style="--rar-col:${esc(s.rarity_color)};">
              <div class="dc-stage">
                ${SVG.runeRing}
                <div class="dc-top-bar">
                  <span class="dc-rar-tag">${esc(s.rarity)}</span>
                  <span class="dc-id-pill">#${esc(s.species_id)}</span>
                </div>
                <div class="dc-art-wrap"><img src="${esc(s.sprite)}" alt="${esc(s.name_vi)}"></div>
              </div>
              <div class="dc-body">
                <div class="dc-name">${esc(s.name_vi)}</div>
                <div style="font-size:12.5px;color:#b6aec4;">
                  Mảnh hiện có: <b style="color:#f6d58e;">${s.own_orbs}</b>${s.usable_joker ? ` + <b style="color:#7dd3fc;">${s.usable_joker} Vạn Năng</b>` : ''} / <b>${s.cost_orbs}</b>
                </div>
                <button class="btn-rpg ${s.can_summon ? 'empower' : ''}" style="width:100%;" ${s.can_summon ? '' : 'disabled'} onclick="summonPortalDragon('${esc(s.species_id)}', this)">
                  ${s.can_summon ? 'Triệu Hồi Vào Nhà Ấp' : `Còn thiếu ${Math.max(0, s.cost_orbs - s.own_orbs - s.usable_joker)} Mảnh`}
                </button>
              </div>
            </div>`).join('')
        : `<div class="live-card">Hiện bạn chưa có Mảnh Rồng riêng nào trong túi. Hãy Phân Rã rồng trùng hoặc đi Đấu Giá / Phó Bản để kiếm Mảnh!</div>`;
      root.innerHTML = `${headerHtml}<div class="my-dragon-grid">${sCards}</div>`;
      return;
    }

    if (DRAGON_SUBTAB === 'shop') {
      const gCards = DRAGONS_FULL.gold_shop.map(g => `
        <div class="my-d-card" style="--rar-col:#e5b85c;">
          <div class="dc-stage">
            ${SVG.runeRing}
            <div class="dc-top-bar">
              <span class="hub-chip">${esc(g.element_emoji)} ${esc(g.element_name)}</span>
              <span class="dc-id-pill">#${esc(g.species_id)}</span>
            </div>
            <div class="dc-art-wrap"><img src="${esc(g.sprite)}" alt="${esc(g.name_vi)}"></div>
          </div>
          <div class="dc-body">
            <div class="dc-name">${esc(g.name_vi)}</div>
            <div style="font-size:12px;color:#b6aec4;">Yêu cầu: Mở Đảo #${g.min_islands}</div>
            <button class="btn-rpg ${g.unlocked ? 'feed' : ''}" style="width:100%;" ${g.unlocked ? '' : 'disabled'} onclick="buyGoldPortalDragon('${esc(g.species_id)}', this)">
              ${g.unlocked ? `Mua Trứng • ${fmtNum(g.cost_gold)} Vàng` : `Cần mở Đảo #${g.min_islands}`}
            </button>
          </div>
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
      const starsHtml = Array.from({ length: 5 }, (_, i) =>
        i < d.stars ? '<span>★</span>' : '<span class="star-off">★</span>'
      ).join('');
      const habBadge = d.habitat_info
        ? `<span class="dc-loc">Đảo #${d.habitat_info.island_slot} · Ô #${d.habitat_info.grid_slot}</span>`
        : `<span class="dc-loc stored">Trong Kho</span>`;
      const emp = d.empower_info;
      const empHave = emp.own_orbs + (emp.usable_joker || 0);
      const empMain = emp.next_star === null ? 'MAX 5★' : `Lên ${emp.next_star}★`;
      const empSub = emp.next_star === null ? 'Tối đa' : `${empHave}/${emp.orb_cost} mảnh`;

      const fc = d.feed_costs;
      const isMaxLv = d.level >= DRAGONS_FULL.max_level;
      const rankPill = d.rank && d.rank.code !== 'UNRANKED'
        ? `<span class="hub-chip" style="padding:2px 7px;font-size:10px;">${esc(d.rank.short_label)}</span>`
        : '';
      const perkPills = (d.perks || []).map(pk =>
        `<span class="hub-chip" style="padding:2px 7px;font-size:10px;border-color:rgba(229,184,92,0.45);">Ngọc Lv.${pk.perk_level}</span>`
      ).join('');
      return `
        <div class="my-d-card rar-${esc(d.rarity)}" style="--rar-col:${esc(d.rarity_color)};">
          <div class="dc-stage">
            ${SVG.runeRing}
            <div class="dc-top-bar">
              <span class="dc-rar-tag">${esc(d.rarity)} · Lv.${d.level}</span>
              <span class="dc-stars">${starsHtml}</span>
            </div>
            <div class="dc-art-wrap">
              <img src="${esc(d.sprite)}" alt="${esc(d.name_display)}" class="${d.is_shiny ? 'shiny-img' : ''}">
            </div>
            <div class="dc-stage-foot">
              <span class="dc-id-pill">#${esc(d.species_id)}${d.is_shiny ? ' · SHINY' : ''}</span>
              <span class="dc-power-pill">${SVG.sword} ${fmtNum(d.power)}</span>
            </div>
          </div>

          <div class="dc-body">
            <div class="dc-title-row">
              <div class="dc-name" title="${esc(d.name_display)}">${esc(d.name_display)}</div>
              <button class="dc-icon-btn" title="Đổi biệt danh rồng" onclick="openRenameDragonModal('${esc(d.dragon_uid)}')">${SVG.pencil}</button>
            </div>

            <div class="dc-meta-row">
              <div class="dc-els">
                ${d.elements_detail.map(e => `<span class="el-mini" style="background:${esc(e.color)}cc;">${esc(e.emoji)} ${esc(e.name_vi)}</span>`).join('')}
                ${rankPill}${perkPills}
              </div>
              ${habBadge}
            </div>

            <div class="dc-stats-bar">
              <div class="dc-stat"><span class="dc-stat-lbl">${SVG.heart} HP</span><b>${fmtNum(d.stats.hp)}</b></div>
              <div class="dc-stat"><span class="dc-stat-lbl">${SVG.sword} ATK</span><b>${fmtNum(d.stats.atk)}</b></div>
              <div class="dc-stat"><span class="dc-stat-lbl">${SVG.coin} /Phút</span><b>+${fmtNum(d.gold_per_min)}</b></div>
            </div>

            <div class="dc-primary-actions">
              <button class="dc-btn-up feed" ${isMaxLv ? 'disabled' : ''} title="Tốn ${fmtNum(fc.plus_1)} Trái Cây" onclick="feedPortalDragon('${esc(d.dragon_uid)}', 1, this)">
                <span class="act-main">${isMaxLv ? 'MAX' : '+1 Cấp'}</span>
                <span class="act-cost">${isMaxLv ? 'Lv.40' : fmtCompact(fc.plus_1)}</span>
              </button>
              <button class="dc-btn-up feed" ${isMaxLv ? 'disabled' : ''} title="Tốn ${fmtNum(fc.plus_5)} Trái Cây" onclick="feedPortalDragon('${esc(d.dragon_uid)}', ${fc.plus_5_levels || 1}, this)">
                <span class="act-main">${isMaxLv ? 'MAX' : `+${fc.plus_5_levels} Cấp`}</span>
                <span class="act-cost">${isMaxLv ? 'Lv.40' : fmtCompact(fc.plus_5)}</span>
              </button>
              <button class="dc-btn-up ${emp.can_empower ? 'empower-ready' : 'empower-wait'}" ${emp.can_empower ? '' : 'disabled'} onclick="empowerPortalDragon('${esc(d.dragon_uid)}', this)">
                <span class="act-main">${empMain}</span>
                <span class="act-cost">${empSub}</span>
              </button>
            </div>

            <div class="dc-util-strip">
              <button class="dc-util-btn" onclick="openDragonArmoryModal('${esc(d.dragon_uid)}')">${SVG.spark}<span>Ngọc &amp; Skill</span></button>
              <button class="dc-util-btn" onclick="openDragonHabitatModal('${esc(d.dragon_uid)}')">${SVG.home}<span>Chuồng</span></button>
              <button class="dc-util-btn danger" onclick="recallPortalDragon('${esc(d.dragon_uid)}', this)">${SVG.recall}<span>Phân Rã</span></button>
            </div>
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
