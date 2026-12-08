/* Phase 1: Visual TCG Deck Builder (Bo3 9 Dragons Drag/Click + Coverage) & PvP Match History */
(function () {
  'use strict';

  const { esc, fmtNum, toast, burst, apiJson } = window.DRFX;

  const SQUAD_SHORT = { 1: 'Trước', 2: 'Giữa', 3: 'Sau' };
  const ROUND_TITLES = ['Ván 1 · Tiên Phong', 'Ván 2 · Trung Quân', 'Ván 3 · Hậu Vệ'];

  let STATE = {
    draft: { 1: ['', '', ''], 2: ['', '', ''], 3: ['', '', ''] },
    dragons: [],
    squadsMeta: [],
    matchOrder: [1, 2, 3],
    selectedSlot: null, // { sqIdx, slotPos } (slotPos 0..2)
    search: '',
    rarityFilter: 'ALL',
    hideBanned: true,
    dirty: false,
  };

  function dragonByUid(uid) {
    if (!uid) return null;
    return STATE.dragons.find(d => d.dragon_uid === uid) || null;
  }

  function findAssignedLocation(uid) {
    if (!uid) return null;
    for (const sqIdx of [1, 2, 3]) {
      const idx = (STATE.draft[sqIdx] || []).indexOf(uid);
      if (idx !== -1) return { sqIdx, slotPos: idx };
    }
    return null;
  }

  function syncFromArenaData(arenaData, matchOrder) {
    STATE.dragons = Array.isArray(arenaData.squad_dragons) ? arenaData.squad_dragons : [];
    STATE.squadsMeta = Array.isArray(arenaData.squads) ? arenaData.squads : [];
    STATE.matchOrder = Array.isArray(matchOrder) && matchOrder.length === 3 ? matchOrder.slice() : [1, 2, 3];
    const nextDraft = { 1: ['', '', ''], 2: ['', '', ''], 3: ['', '', ''] };
    for (const sqIdx of [1, 2, 3]) {
      const sq = STATE.squadsMeta.find(s => s.squad_index === sqIdx);
      const slots = (sq && sq.slots) || [];
      for (let i = 0; i < 3; i++) {
        nextDraft[sqIdx][i] = (slots[i] && slots[i].dragon_uid) ? slots[i].dragon_uid : '';
      }
    }
    STATE.draft = nextDraft;
    STATE.dirty = false;
  }

  function assignDragonToSlot(uid, targetSqIdx, targetSlotPos) {
    if (!uid) return;
    const dr = dragonByUid(uid);
    if (!dr) return;
    if (dr.banned) {
      toast('🚫 Rồng này bị cấm bởi Luật Tuần hiện tại!', false);
      return;
    }
    const existingLoc = findAssignedLocation(uid);
    const displacedUid = STATE.draft[targetSqIdx][targetSlotPos] || '';
    if (existingLoc) {
      if (existingLoc.sqIdx === targetSqIdx && existingLoc.slotPos === targetSlotPos) return;
      // Swap smoothly!
      STATE.draft[existingLoc.sqIdx][existingLoc.slotPos] = displacedUid;
    }
    STATE.draft[targetSqIdx][targetSlotPos] = uid;
    STATE.dirty = true;
    if (window.DragonAudio) window.DragonAudio.play('card_deal');
    // Auto-advance selected slot to next empty slot for super fast 1-click deck building!
    STATE.selectedSlot = findNextEmptySlot() || null;
    rerenderMounted();
  }

  function clearSlot(sqIdx, slotPos) {
    if (!STATE.draft[sqIdx][slotPos]) return;
    STATE.draft[sqIdx][slotPos] = '';
    STATE.dirty = true;
    STATE.selectedSlot = { sqIdx, slotPos };
    if (window.DragonAudio) window.DragonAudio.play('click');
    rerenderMounted();
  }

  function findNextEmptySlot() {
    for (const sqIdx of STATE.matchOrder) {
      for (let pos = 0; pos < 3; pos++) {
        if (!STATE.draft[sqIdx][pos]) return { sqIdx, slotPos: pos };
      }
    }
    return null;
  }

  function computeElementCoverage() {
    const counts = {};
    let totalDragons = 0;
    let totalCp = 0;
    for (const sqIdx of [1, 2, 3]) {
      for (const uid of STATE.draft[sqIdx]) {
        const d = dragonByUid(uid);
        if (!d) continue;
        totalDragons += 1;
        totalCp += Number(d.cp || 0);
        (d.elements || []).forEach(e => {
          const key = e.code || e.name_vi;
          if (!counts[key]) counts[key] = { emoji: e.emoji, name: e.name_vi, color: e.color || '#64748b', n: 0 };
          counts[key].n += 1;
        });
      }
    }
    const list = Object.values(counts).sort((a, b) => b.n - a.n);
    return { list, totalDragons, totalCp };
  }

  function renderDeckBuilderInner() {
    const cov = computeElementCoverage();
    const orderStr = STATE.matchOrder.map((sqId, pos) => `Ván ${pos + 1}: <b>${SQUAD_SHORT[sqId]}</b>`).join(' → ');

    const covHtml = cov.list.length
      ? cov.list.slice(0, 8).map(e =>
          `<span class="db-el-chip" style="background:${esc(e.color)}cc;">${esc(e.emoji)} ${esc(e.name)} ×${e.n}</span>`
        ).join('')
      : '<span style="color:#94a3b8;">Chưa xếp rồng vào bộ bài</span>';

    const traysHtml = [0, 1, 2].map(roundPos => {
      const sqIdx = STATE.matchOrder[roundPos];
      const sqMeta = STATE.squadsMeta.find(s => s.squad_index === sqIdx) || { valid: true, error: '' };
      const slotUids = STATE.draft[sqIdx] || ['', '', ''];
      const sqCp = slotUids.reduce((acc, uid) => acc + (dragonByUid(uid)?.cp || 0), 0);

      const slotsHtml = [0, 1, 2].map(pos => {
        const uid = slotUids[pos];
        const dr = dragonByUid(uid);
        const isSel = STATE.selectedSlot && STATE.selectedSlot.sqIdx === sqIdx && STATE.selectedSlot.slotPos === pos;
        if (!dr) {
          return `
            <div class="db-slot ${isSel ? 'selected-target' : ''}"
                 data-db-sq="${sqIdx}" data-db-pos="${pos}"
                 title="Bấm chọn ô này rồi bấm vào rồng bên dưới (hoặc kéo-thả rồng vào đây)">
              <span style="font-size:18px;color:${isSel ? '#4ade80' : '#475569'};">＋</span>
              <span style="font-size:10px;color:${isSel ? '#6ee7b7' : '#64748b'};font-weight:700;">Ô ${pos + 1}</span>
            </div>`;
        }
        const elDots = (dr.elements || []).slice(0, 3).map(e => esc(e.emoji)).join('');
        return `
          <div class="db-slot filled ${isSel ? 'selected-target' : ''}"
               draggable="true"
               data-db-sq="${sqIdx}" data-db-pos="${pos}" data-db-uid="${esc(dr.dragon_uid)}"
               style="--slot-col:${esc(dr.rarity_color || '#f6d58e')};"
               title="${esc(dr.name_vi)} • Lv.${dr.level} • ${fmtNum(dr.cp)} CP (Kéo sang ô khác để đổi vị trí)">
            <button type="button" class="db-slot-remove" data-db-clear-sq="${sqIdx}" data-db-clear-pos="${pos}" title="Gỡ rồng khỏi ô">✕</button>
            <img src="${esc(dr.sprite)}" alt="${esc(dr.name_vi)}" class="${dr.is_shiny ? 'shiny-img' : ''}">
            <div class="db-slot-name">${esc(dr.name_vi)}</div>
            <div class="db-slot-meta">${elDots} Lv.${dr.level}${dr.stars ? ` ${dr.stars}★` : ''}</div>
          </div>`;
      }).join('');

      const sqDragonsLive = slotUids.map(u => dragonByUid(u)).filter(Boolean);
      const liveSyns = window.DragonBigUpdate
        ? window.DragonBigUpdate.evaluateSquadSynergiesClient(sqDragonsLive)
        : (sqMeta.synergies || []);
      const synRowHtml = window.DragonBigUpdate
        ? `<div class="syn-row">${window.DragonBigUpdate.renderSynergyPillsHtml(liveSyns, true)}</div>`
        : '';

      return `
        <div class="db-tray ${sqMeta.valid ? '' : 'invalid'}">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <div>
              <div style="font-size:10.5px;font-weight:800;color:#e5b85c;text-transform:uppercase;">${ROUND_TITLES[roundPos]}</div>
              <div style="font-family:var(--font-display);font-size:14.5px;color:#fff;font-weight:700;">Đội ${SQUAD_SHORT[sqIdx]}</div>
            </div>
            <span class="hub-chip" style="padding:2px 8px;font-size:11px;">${fmtNum(sqCp)} CP</span>
          </div>
          <div class="db-tray-slots">${slotsHtml}</div>
          ${synRowHtml}
          ${sqMeta.error && !STATE.dirty ? `<div style="font-size:11px;color:#f87171;">⚠️ ${esc(sqMeta.error)}</div>` : ''}
        </div>`;
    }).join('');

    const q = STATE.search.trim().toLowerCase();
    const filtered = STATE.dragons.filter(d => {
      if (STATE.hideBanned && d.banned) return false;
      if (STATE.rarityFilter !== 'ALL' && d.rarity !== STATE.rarityFilter) return false;
      if (q && !d.name_vi.toLowerCase().includes(q) && !String(d.species_id).includes(q)) return false;
      return true;
    });

    const vaultHtml = filtered.length
      ? filtered.slice(0, 60).map(d => {
          const loc = findAssignedLocation(d.dragon_uid);
          const locLabel = loc ? `${SQUAD_SHORT[loc.sqIdx]}#${loc.slotPos + 1}` : '';
          const els = (d.elements || []).slice(0, 3).map(e => esc(e.emoji)).join('');
          return `
            <div class="db-vault-card ${loc ? 'is-assigned' : ''} ${d.banned ? 'is-banned' : ''}"
                 draggable="${d.banned ? 'false' : 'true'}"
                 data-vault-uid="${esc(d.dragon_uid)}"
                 style="--vc-col:${esc(d.rarity_color || '#475569')};"
                 title="${d.banned ? 'Bị cấm bởi Luật Tuần' : 'Bấm hoặc kéo-thả vào 1 trong 9 ô đội hình phía trên'}">
              ${loc ? `<span class="db-assigned-tag">${esc(locLabel)}</span>` : ''}
              ${d.banned ? `<span class="db-assigned-tag" style="background:#dc2626;color:#fff;">🚫 Cấm</span>` : ''}
              <img src="${esc(d.sprite)}" alt="${esc(d.name_vi)}" class="${d.is_shiny ? 'shiny-img' : ''}">
              <div class="db-slot-name">${esc(d.name_vi)}</div>
              <div style="font-size:9.5px;color:#fde047;font-weight:800;">${els} Lv.${d.level}${d.stars ? ` ${d.stars}★` : ''}</div>
              <div style="font-size:9.5px;color:#94a3b8;">${fmtNum(d.cp)} CP • ⚡${d.spd}</div>
            </div>`;
        }).join('')
      : '<div style="grid-column:1/-1;text-align:center;padding:16px;color:#94a3b8;font-size:12.5px;">Không tìm thấy rồng phù hợp bộ lọc.</div>';

    const rarPills = ['ALL', 'H', 'M', 'L', 'E', 'VR', 'R', 'C'].map(r => `
      <button type="button" class="trade-pill ${STATE.rarityFilter === r ? 'active' : ''}" data-db-rar="${r}" style="padding:4px 9px;font-size:11px;">
        ${r === 'ALL' ? 'Tất cả' : r}
      </button>`).join('');

    return `
      <div class="db-shell" id="dr-deck-builder">
        <div class="db-header">
          <div>
            <h3 style="font-family:var(--font-display);font-size:18px;color:#fef0c7;margin:0;">🃏 TCG Deck Builder — Bố Trí Bộ Bài 3 Đội Bo3 (9 Rồng)</h3>
            <div style="font-size:12px;color:#cbd5e1;margin-top:2px;">Kéo-thả hoặc <b>bấm chọn ô → bấm thẻ rồng bên dưới</b> • Thứ tự trận này: <span style="color:#6ee7b7;">${orderStr}</span></div>
          </div>
          <div style="display:flex;gap:6px;flex-wrap:wrap;">
            <button type="button" class="btn-sm sec" onclick="swapMatchOrder(0, 1)">⇄ Trước↔Giữa</button>
            <button type="button" class="btn-sm sec" onclick="swapMatchOrder(1, 2)">⇄ Giữa↔Sau</button>
            <button type="button" class="btn-sm sec" onclick="swapMatchOrder(0, 2)">⇄ Trước↔Sau</button>
            <button type="button" class="btn-sm" onclick="autoFillBo3Squads(this)">⚡ Auto Xếp 9 Rồng</button>
            <button type="button" class="btn-rpg empower" id="db-save-btn" onclick="DragonDeckBuilder.save(this)">
              ${STATE.dirty ? '💾 Lưu Bộ Bài*' : '💾 Lưu 3 Đội'}
            </button>
          </div>
        </div>

        <div class="db-coverage-strip">
          <div class="db-el-chips"><b style="color:#f6d58e;margin-right:4px;">Phủ nguyên tố (${cov.totalDragons}/9):</b> ${covHtml}</div>
          <div style="font-weight:800;color:#7dd3fc;">Tổng lực chiến bộ bài: <b style="color:#fde047;">${fmtNum(cov.totalCp)} CP</b></div>
        </div>

        <div class="db-trays-grid">${traysHtml}</div>

        <div class="db-vault-bar">
          <input type="text" id="db-search-in" placeholder="🔍 Tìm rồng trong kho theo tên hoặc mã số..." value="${esc(STATE.search)}">
          <div style="display:flex;gap:4px;flex-wrap:wrap;">${rarPills}</div>
          <label style="display:inline-flex;align-items:center;gap:5px;font-size:11.5px;color:#cbd5e1;cursor:pointer;">
            <input type="checkbox" id="db-hide-banned" ${STATE.hideBanned ? 'checked' : ''}> Ẩn rồng bị cấm
          </label>
        </div>
        <div class="db-vault-grid">${vaultHtml}</div>
      </div>`;
  }

  function bindDeckBuilderEvents(container) {
    if (!container) return;
    let draggedUid = '';

    // Clear slot buttons
    container.querySelectorAll('[data-db-clear-sq]').forEach(btn => {
      btn.onclick = (e) => {
        e.stopPropagation();
        clearSlot(Number(btn.getAttribute('data-db-clear-sq')), Number(btn.getAttribute('data-db-clear-pos')));
      };
    });

    // Slot click & drag-drop
    container.querySelectorAll('.db-slot').forEach(slotEl => {
      const sqIdx = Number(slotEl.getAttribute('data-db-sq'));
      const pos = Number(slotEl.getAttribute('data-db-pos'));
      const uid = slotEl.getAttribute('data-db-uid') || '';

      slotEl.onclick = () => {
        if (STATE.selectedSlot && STATE.selectedSlot.sqIdx === sqIdx && STATE.selectedSlot.slotPos === pos) {
          STATE.selectedSlot = null;
        } else if (STATE.selectedSlot && uid) {
          // Click another filled slot while one is selected -> swap!
          assignDragonToSlot(uid, STATE.selectedSlot.sqIdx, STATE.selectedSlot.slotPos);
          return;
        } else {
          STATE.selectedSlot = { sqIdx, slotPos: pos };
        }
        rerenderMounted();
      };

      slotEl.addEventListener('dragstart', (e) => {
        if (!uid) return;
        draggedUid = uid;
        e.dataTransfer.setData('text/plain', uid);
      });
      slotEl.addEventListener('dragover', (e) => { e.preventDefault(); slotEl.classList.add('drag-over'); });
      slotEl.addEventListener('dragleave', () => slotEl.classList.remove('drag-over'));
      slotEl.addEventListener('drop', (e) => {
        e.preventDefault();
        slotEl.classList.remove('drag-over');
        const incoming = e.dataTransfer.getData('text/plain') || draggedUid;
        if (incoming) assignDragonToSlot(incoming, sqIdx, pos);
      });
    });

    // Vault card click & drag
    container.querySelectorAll('.db-vault-card').forEach(cardEl => {
      const uid = cardEl.getAttribute('data-vault-uid') || '';
      cardEl.addEventListener('dragstart', (e) => {
        draggedUid = uid;
        e.dataTransfer.setData('text/plain', uid);
      });
      cardEl.onclick = () => {
        const target = STATE.selectedSlot || findNextEmptySlot() || { sqIdx: STATE.matchOrder[0], slotPos: 0 };
        assignDragonToSlot(uid, target.sqIdx, target.slotPos);
      };
    });

    // Filters
    const searchIn = container.querySelector('#db-search-in');
    if (searchIn) {
      searchIn.oninput = () => {
        STATE.search = searchIn.value;
        rerenderMounted(true);
      };
    }
    container.querySelectorAll('[data-db-rar]').forEach(btn => {
      btn.onclick = () => {
        STATE.rarityFilter = btn.getAttribute('data-db-rar') || 'ALL';
        rerenderMounted();
      };
    });
    const chk = container.querySelector('#db-hide-banned');
    if (chk) {
      chk.onchange = () => { STATE.hideBanned = chk.checked; rerenderMounted(); };
    }
  }

  function rerenderMounted(keepSearchFocus = false) {
    const host = document.getElementById('dr-deck-builder-host');
    if (!host) return;
    host.innerHTML = renderDeckBuilderInner();
    bindDeckBuilderEvents(host);
    if (keepSearchFocus) {
      const inp = host.querySelector('#db-search-in');
      if (inp) { inp.focus(); inp.setSelectionRange(inp.value.length, inp.value.length); }
    }
  }

  function renderMatchHistoryHtml(history) {
    const list = Array.isArray(history) ? history : [];
    if (!list.length) {
      return `
        <div class="pvp-history-box">
          <h3 style="font-family:var(--font-display);font-size:17px;color:#fef0c7;margin:0;">📜 Lịch Sử Giao Tranh Đấu Trường</h3>
          <p style="color:#94a3b8;font-size:12.5px;margin-top:6px;">Chưa có trận đấu nào gần đây — hãy bấm <b>🃏 Đấu Thẻ Bài</b> để mở màn chuỗi thắng!</p>
        </div>`;
    }
    const items = list.map(m => {
      const roleTag = m.role === 'ATK' ? '⚔️ Công' : '🛡️ Thủ';
      const oppEl = m.is_pvp && m.opponent_uid_str
        ? `<button type="button" class="player-link-btn" style="color:#fff;font-size:13px;" onclick="openPlayerProfile('${esc(m.opponent_uid_str)}')">${esc(m.opponent_name)}</button>`
        : `<span style="color:#cbd5e1;font-weight:800;font-size:13px;">🤖 ${esc(m.opponent_name)}</span>`;
      return `
        <div class="pvp-hist-item ${m.won ? 'won' : 'lost'}">
          <div style="min-width:0;">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
              <span style="font-size:10.5px;font-weight:900;color:${m.won ? '#34d399' : '#f87171'};">${m.won ? '🏆 THẮNG' : '💀 THUA'}</span>
              <span style="font-size:10px;color:#94a3b8;">${roleTag}</span>
              ${oppEl}
            </div>
            <div style="font-size:11px;color:#94a3b8;margin-top:2px;">Tỉ số: <b style="color:#fde047;">${esc(m.score)}</b> • ${esc(m.created_at_str)}</div>
          </div>
          ${m.is_pvp && m.opponent_uid_str
            ? `<button type="button" class="btn-sm sec" style="padding:5px 9px;font-size:11px;white-space:nowrap;" onclick="startCardDuelPortal('${esc(m.opponent_uid_str)}', this)">🃏 Tái Đấu</button>`
            : ''}
        </div>`;
    }).join('');
    return `
      <div class="pvp-history-box">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
          <h3 style="font-family:var(--font-display);font-size:17px;color:#fef0c7;margin:0;">📜 Lịch Sử 10 Trận Đấu Trường Gần Nhất</h3>
          <span style="font-size:11.5px;color:#94a3b8;">Bấm tên đối thủ để soi hồ sơ &amp; tái đấu</span>
        </div>
        <div class="pvp-history-grid">${items}</div>
      </div>`;
  }

  window.DragonDeckBuilder = {
    mount(arenaData, matchOrder) {
      syncFromArenaData(arenaData, matchOrder);
      rerenderMounted();
    },
    renderMatchHistoryHtml,
    async save(btn) {
      const payload = { 1: {}, 2: {}, 3: {} };
      for (const sqIdx of [1, 2, 3]) {
        for (let pos = 0; pos < 3; pos++) {
          payload[sqIdx][pos + 1] = STATE.draft[sqIdx][pos] || '';
        }
      }
      const res = await apiJson('/api/portal/me/arena/squads', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'save', squads: payload }),
      });
      if (!res.ok) { toast(res.error || 'Không thể lưu bộ bài 3 đội!', false); return; }
      STATE.dirty = false;
      burst(btn, '🃏', 12);
      toast(res.message, true);
      await Promise.all([
        typeof loadPortalCombat === 'function' ? loadPortalCombat() : Promise.resolve(),
        typeof loadMe === 'function' ? loadMe() : Promise.resolve(),
      ]);
    },
  };
})();
