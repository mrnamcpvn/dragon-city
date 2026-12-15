/* Dragon Realm Portal V2 — Interactive Trade Market & Orb Swap Hub */
(function () {
  const { esc, fmtNum, toast, burst, apiJson } = window.DRFX;

  let PORTAL_TRADE_SNAP = null;
  let PORTAL_TRADE_FILTER = 'ALL';
  let PORTAL_TRADE_HISTORY = false;

  window.getPortalTradeSnap = () => PORTAL_TRADE_SNAP;

  window.setPortalTradeFilter = function setPortalTradeFilter(f, btn) {
    PORTAL_TRADE_FILTER = f;
    document.querySelectorAll('#tab-trade .trade-pill').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    renderPortalTrades();
  };

  window.togglePortalTradeHistory = async function togglePortalTradeHistory() {
    PORTAL_TRADE_HISTORY = !PORTAL_TRADE_HISTORY;
    const btn = document.getElementById('pt-history-btn');
    if (btn) {
      btn.classList.toggle('active', PORTAL_TRADE_HISTORY);
      btn.textContent = PORTAL_TRADE_HISTORY ? '🔥 Chỉ Hiện Đang Mở' : '📜 Xem Lịch Sử';
    }
    await loadPortalTrades();
  };

  function showPortalTradeToast(msg, ok = true) {
    toast(msg, ok);
    const el = document.getElementById('portal-trade-toast');
    if (!el) return;
    el.style.display = 'block';
    el.className = 'trade-toast ' + (ok ? 'ok' : 'err');
    el.textContent = (ok ? '✅ ' : '⚠️ ') + msg;
  }
  window.showPortalTradeToast = showPortalTradeToast;

  window.renderPortalSellForms = function renderPortalSellForms() {
    const box = document.getElementById('portal-trade-sell-box');
    if (!box) return;
    const me = window.ME_DATA;
    if (!me || !me.logged_in) {
      box.innerHTML = `<p style="color:#94a3b8; font-size:13px; margin-bottom:12px;">💡 Bạn đang ở chế độ xem công khai. Đăng nhập bằng mã <code>/web</code> ở góc phải trên để <strong>Mua Rồng / Trái Cây</strong>, <strong>Tạo &amp; Khớp Lệnh Đổi Mảnh</strong> hoặc <strong>Đăng Bán</strong> trực tiếp ngay trên Web!</p>`;
      return;
    }

    const p = me.player;
    const snap = PORTAL_TRADE_SNAP || {};
    const feeGold = Number(snap.trade_fee_gold || 10000);
    const sellableDragons = (me.dragons || []).filter(d => !d.trade_locked);
    const drOpts = sellableDragons.length
      ? sellableDragons.map(d =>
          `<option value="${esc(d.dragon_uid)}">#${esc(d.species_id)} ${esc(d.name_vi)} (${esc(d.rarity)} • Lv.${d.level}${d.stars ? ' ' + d.stars + '★' : ''})</option>`
        ).join('')
      : `<option value="">🔒 Tất cả rồng hiện tại đều đã Khóa Trade (Soulbound)</option>`;

    const myOrbs = snap.my_orbs || [];
    const giveOrbOpts = myOrbs.length
      ? myOrbs.map(o =>
          `<option value="${esc(o.species_id)}">#${esc(o.species_id)} ${esc(o.name_vi)} (${esc(o.rarity)} • có ${o.amount} mảnh)</option>`
        ).join('')
      : `<option value="">Kho hiện chưa có Mảnh Rồng nào</option>`;

    const spChoices = snap.species_choices || (window.ALL_DRAGONS || []).map(d => ({
      species_id: d.id, name_vi: d.name_vi, rarity: d.rarity,
    }));
    const defaultGiveSid = myOrbs.length ? String(myOrbs[0].species_id) : '';
    const defaultWant = spChoices.find(d => String(d.species_id) !== defaultGiveSid) || spChoices[0];
    const defaultWantSid = defaultWant ? String(defaultWant.species_id) : '';
    const wantOrbOpts = spChoices.map(d =>
      `<option value="${esc(d.species_id)}" ${String(d.species_id) === defaultWantSid ? 'selected' : ''}>#${esc(d.species_id)} ${esc(d.name_vi)} (${esc(d.rarity)})</option>`
    ).join('');

    const playerOpts = (snap.other_players || []).map(pl =>
      `<option value="${esc(pl.user_id_str)}">Riêng: ${esc(pl.username)}</option>`
    ).join('');

    const visualDragonStrip = sellableDragons.length
      ? `<div class="mkt-visual-strip">
           ${sellableDragons.slice(0, 18).map((d, idx) => `
             <div class="mkt-pick-chip ${idx === 0 ? 'selected' : ''}" data-pick-dr="${esc(d.dragon_uid)}"
                  onclick="selectMarketDragonChip('${esc(d.dragon_uid)}', this)"
                  title="#${esc(d.species_id)} ${esc(d.name_vi)} (Lv.${d.level})">
               <img src="${esc(d.sprite || '')}" alt="${esc(d.name_vi)}">
               <span>${esc(d.name_vi)}</span>
             </div>`).join('')}
         </div>`
      : '';

    const sellableEquip = ((window.__EQUIP_CACHE && window.__EQUIP_CACHE.items) || [])
      .filter(e => !e.equipped_dragon_uid && !e.is_listed && !e.trade_locked);
    const eqOpts = sellableEquip.length
      ? sellableEquip.map(e => `<option value="${esc(e.equip_uid)}">${esc(e.slot_emoji || '⚔️')} ${esc(e.title_vi)} (CP ~${fmtNum(e.power_score || 0)})</option>`).join('')
      : `<option value="">-- Không có trang bị có thể bán (chưa khóa / chưa mặc) --</option>`;

    box.innerHTML = `
      <div style="font-size:12.5px; color:#86efac; margin-bottom:10px;">
        👤 Đang giao dịch: <strong>${esc(p.username)}</strong> • 🪙 <strong>${fmtNum(p.gold)}</strong> • 🍖 <strong>${fmtNum(p.food)}</strong> • 💎 <strong>${fmtNum(p.gems)}</strong>
        <span style="color:#94a3b8;"> • Phí đăng tin: <strong>${fmtNum(feeGold)} 🪙</strong> • Thuế sàn rồng/trái cây/mảnh/trang bị: <strong>10%</strong> (VIP 3+: <strong>5%</strong>)</span>
      </div>
      <div class="trade-form-grid">
        <div class="trade-form-box">
          <strong style="color:#fde047; font-size:13.5px;">🐉 Đăng Bán Rồng Nhanh</strong>
          ${visualDragonStrip}
          <select id="pt-sell-dragon-uid" onchange="syncMarketDragonChip(this.value)">${drOpts}</select>
          <div style="display:flex; gap:6px; margin-top:6px; align-items:center;">
            <select id="pt-sell-dragon-curr" style="margin-top:0; width:96px; flex:0 0 96px;">
              <option value="gold">🪙 Vàng</option>
              <option value="gems">💎 Gems</option>
            </select>
            <input id="pt-sell-dragon-price" type="number" min="1" placeholder="Giá bán" value="5000" style="margin-top:0; flex:1 1 80px; min-width:0;">
            <button class="btn-sm" style="white-space:nowrap; flex:0 0 auto;" onclick="portalSellDragon(this)">Đăng Bán</button>
          </div>
        </div>

        <div class="trade-form-box">
          <strong style="color:#4ade80; font-size:13.5px;">🍖 Đăng Bán Trái Cây Nhanh</strong>
          <input id="pt-sell-food-amt" type="number" min="500" max="200000" step="500" value="5000" placeholder="Số Trái Cây (500–200,000)">
          <div style="display:flex; gap:6px; margin-top:6px; align-items:center;">
            <select id="pt-sell-food-curr" style="margin-top:0; width:96px; flex:0 0 96px;">
              <option value="gold">🪙 Vàng</option>
              <option value="gems">💎 Gems</option>
            </select>
            <input id="pt-sell-food-price" type="number" min="1" placeholder="Giá bán" value="10000" style="margin-top:0; flex:1 1 80px; min-width:0;">
            <button class="btn-sm" style="white-space:nowrap; flex:0 0 auto;" onclick="portalSellFood(this)">Đăng Bán</button>
          </div>
        </div>

        <div class="trade-form-box" style="border-color:rgba(125,211,252,0.28);">
          <strong style="color:#7dd3fc; font-size:13.5px;">🔮 Tạo Lệnh Đổi Mảnh Rồng (1:1)</strong>
          <select id="pt-orb-give">${giveOrbOpts}</select>
          <select id="pt-orb-want">${wantOrbOpts}</select>
          <div style="display:flex; gap:8px; margin-top:6px; flex-wrap:wrap; align-items:center;">
            <input id="pt-orb-amt" type="number" min="1" max="200" value="10" placeholder="Số mảnh" style="margin-top:0; width:76px; flex:0 0 76px;">
            <select id="pt-orb-target" style="margin-top:0; flex:1 1 130px; min-width:0;">
              <option value="">🌐 Công khai (ai cũng khớp được)</option>
              ${playerOpts}
            </select>
            <button class="btn-sm" style="white-space:nowrap; flex:0 0 auto; background:linear-gradient(90deg,#6366f1,#06b6d4); color:#fff;" onclick="portalCreateOrbTrade(this)">Tạo Lệnh</button>
          </div>
        </div>

        <div class="trade-form-box" style="border-color:rgba(245,158,11,0.32);">
          <strong style="color:#fbbf24; font-size:13.5px;">⚔️ Đăng Bán Trang Bị (Trade 1 Lần)</strong>
          <select id="pt-sell-equip-uid">${eqOpts}</select>
          <div style="display:flex; gap:6px; margin-top:6px; align-items:center;">
            <select id="pt-sell-equip-curr" style="margin-top:0; width:96px; flex:0 0 96px;">
              <option value="gold">🪙 Vàng</option>
              <option value="gems">💎 Gems</option>
            </select>
            <input id="pt-sell-equip-price" type="number" min="1" placeholder="Giá bán" value="5000" style="margin-top:0; flex:1 1 80px; min-width:0;">
            <button class="btn-sm" style="white-space:nowrap; flex:0 0 auto;" onclick="portalSellEquipment(this)">Đăng Bán</button>
          </div>
          <div style="font-size:11px;color:#94a3b8;margin-top:4px;">🔒 Trang bị sau khi mua sẽ bị khóa vĩnh viễn (chống đầu cơ).</div>
        </div>
      </div>`;
  };

  window.loadPortalTrades = async function loadPortalTrades() {
    renderPortalSellForms();
    if (window.ME_DATA && window.ME_DATA.logged_in && !window.__EQUIP_CACHE && typeof window.loadPortalEquipment === 'function') {
      window.loadPortalEquipment().then(() => renderPortalSellForms());
    }
    const q = PORTAL_TRADE_HISTORY ? '?include_history=1' : '';
    const res = await apiJson(`/api/portal/trades${q}`);
    if (res.ok) {
      PORTAL_TRADE_SNAP = res;
      renderPortalSellForms();
      renderPortalTrades();
    }
  };

  window.renderPortalTrades = function renderPortalTrades() {
    const wrap = document.getElementById('portal-trade-table');
    if (!wrap || !PORTAL_TRADE_SNAP) return;

    const snap = PORTAL_TRADE_SNAP;
    const openAll = (snap.open_market_count || 0) + (snap.open_orb_count || 0);
    const elAll = document.getElementById('pt-cnt-all'); if (elAll) elAll.textContent = String(openAll);
    const elDr = document.getElementById('pt-cnt-dragon'); if (elDr) elDr.textContent = String(snap.open_dragon_count || 0);
    const elFd = document.getElementById('pt-cnt-food'); if (elFd) elFd.textContent = String(snap.open_food_count || 0);
    const elEq = document.getElementById('pt-cnt-equip'); if (elEq) elEq.textContent = String(snap.open_equipment_count || 0);
    const elOb = document.getElementById('pt-cnt-orb'); if (elOb) elOb.textContent = String(snap.open_orb_count || 0);

    const me = window.ME_DATA;
    const meUid = (me && me.logged_in) ? String(me.player.user_id_str || me.player.user_id || '') : '';
    const rows = [];
    for (const m of (snap.market_listings || [])) {
      if (PORTAL_TRADE_FILTER === 'DRAGON' && m.item_type !== 'DRAGON') continue;
      if (PORTAL_TRADE_FILTER === 'FOOD' && m.item_type !== 'FOOD') continue;
      if (PORTAL_TRADE_FILTER === 'EQUIPMENT' && m.item_type !== 'EQUIPMENT') continue;
      if (PORTAL_TRADE_FILTER === 'ORB') continue;
      rows.push({ kind: 'market', ts: m.created_at, statusOrder: m.status === 'OPEN' ? 0 : 1, data: m });
    }
    for (const o of (snap.orb_trades || [])) {
      if (PORTAL_TRADE_FILTER === 'DRAGON' || PORTAL_TRADE_FILTER === 'FOOD' || PORTAL_TRADE_FILTER === 'EQUIPMENT') continue;
      rows.push({ kind: 'orb', ts: o.created_at, statusOrder: o.status === 'OPEN' ? 0 : 1, data: o });
    }
    rows.sort((a, b) => (a.statusOrder - b.statusOrder) || (b.ts - a.ts));

    if (!rows.length) {
      wrap.innerHTML = `<p style="color:#94a3b8; font-size:13px;">Hiện chưa có tin giao dịch nào trong mục này.</p>`;
      return;
    }

    const statusPill = st => {
      if (st === 'OPEN') return `<span class="pt-st open">ĐANG MỞ</span>`;
      if (st === 'COMPLETED') return `<span class="pt-st done">HOÀN TẤT</span>`;
      return `<span class="pt-st cancel">ĐÃ HỦY</span>`;
    };

    const cards = rows.map(item => {
      if (item.kind === 'market') {
        const m = item.data;
        const isDr = m.item_type === 'DRAGON';
        const isEq = m.item_type === 'EQUIPMENT';
        const eq = m.equipment || {};
        const col = (isDr || isEq) ? (m.rarity_color || '#f59e0b') : '#4ade80';
        const sellerIdStr = String(m.seller_id_str || m.seller_id || '');
        const sellerBtn = sellerIdStr
          ? `<button type="button" class="player-link-btn" style="font-size:12px;color:#cbd5e1;" onclick="openPlayerProfile('${esc(sellerIdStr)}')">👤 ${esc(m.seller_name)}</button>`
          : `<span style="font-size:12px;color:#cbd5e1;">👤 ${esc(m.seller_name)}</span>`;
        let act = statusPill(m.status);
        if (m.status === 'OPEN') {
          if (!meUid) act = `<span style="color:#64748b; font-size:11.5px;">Đăng nhập để mua</span>`;
          else if (meUid === sellerIdStr) act = `<button class="btn-sm sec" style="color:#fca5a5;" onclick="portalCancelMarket(${m.listing_id}, this)">❌ Hủy Tin</button>`;
          else act = `<button class="btn-tcg-duel" style="padding:6px 12px;font-size:12px;" onclick="portalBuyMarket(${m.listing_id}, this)">🛒 Mua Ngay</button>`;
        } else if (m.buyer_name) {
          act = `<span style="font-size:11px;color:#94a3b8;">Mua bởi <b>${esc(m.buyer_name)}</b></span>`;
        }
        return `
          <div class="mkt-card ${m.status !== 'OPEN' ? 'closed' : ''}" style="--mkt-col:${esc(col)};">
            <div>
              <div class="mkt-card-top">
                <span style="font-weight:900;color:${esc(col)};">${isDr ? '🐉 Rồng' : (isEq ? '⚔️ Trang Bị' : '🍖 Trái Cây')} <code style="color:#94a3b8;">#${m.listing_id}</code></span>
                ${statusPill(m.status)}
              </div>
              <div class="mkt-card-stage" style="margin-top:8px;">
                ${isDr && m.sprite
                  ? `<img src="${esc(m.sprite)}" alt="${esc(m.title)}">`
                  : isEq
                    ? `<div style="width:56px;height:56px;display:flex;align-items:center;justify-content:center;font-size:32px;flex-shrink:0;border-radius:12px;background:rgba(15,23,42,0.7);border:1px solid ${esc(col)}55;">${esc(eq.slot_emoji || '⚔️')}</div>`
                    : `<div style="width:56px;height:56px;display:flex;align-items:center;justify-content:center;font-size:34px;flex-shrink:0;">🍖</div>`}
                <div style="min-width:0;">
                  <div style="font-family:var(--font-display);font-size:14.5px;font-weight:700;color:#fff;line-height:1.25;">${esc(m.title)}</div>
                  ${isEq && eq.substats_text ? `<div style="font-size:11px;color:#cbd5e1;margin-top:3px;">${esc(eq.substats_text)}</div>` : ''}
                  ${isEq ? `<div style="font-size:10.5px;color:#fbbf24;margin-top:2px;">🔒 Sẽ khóa sau khi mua</div>` : ''}
                  <div style="margin-top:4px;">${sellerBtn}</div>
                  <div style="font-size:10.5px;color:#64748b;margin-top:2px;">🕒 ${esc(m.created_at_str)}</div>
                </div>
              </div>
            </div>
            <div class="mkt-card-foot">
              <span class="mkt-price-tag" style="color:${m.price_currency === 'gems' ? '#f9a8d4' : '#fde047'};">${esc(m.price_label)}</span>
              ${act}
            </div>
          </div>`;
      } else {
        const o = item.data;
        const proposerIdStr = String(o.proposer_id_str || o.proposer_id || '');
        const targetIdStr = String(o.target_id_str || (o.target_id || ''));
        const proposerBtn = proposerIdStr
          ? `<button type="button" class="player-link-btn" style="font-size:12px;color:#cbd5e1;" onclick="openPlayerProfile('${esc(proposerIdStr)}')">👤 ${esc(o.proposer_name)}</button>`
          : `<span style="font-size:12px;color:#cbd5e1;">👤 ${esc(o.proposer_name)}</span>`;
        let act = statusPill(o.status);
        if (o.status === 'OPEN') {
          if (!meUid) act = `<span style="color:#64748b; font-size:11.5px;">Đăng nhập để khớp</span>`;
          else if (meUid === proposerIdStr) act = `<button class="btn-sm sec" style="color:#fca5a5;" onclick="portalCancelOrb(${o.trade_id}, this)">❌ Hủy Lệnh</button>`;
          else if (targetIdStr && meUid !== targetIdStr) act = `<span style="color:#f59e0b; font-size:11.5px;">🔒 Riêng: ${esc(o.target_name)}</span>`;
          else act = `<button class="btn-sm" onclick="portalAcceptOrb(${o.trade_id}, this)">🤝 Khớp Lệnh</button>`;
        } else if (o.status === 'COMPLETED') {
          act = `<span style="font-size:11px;color:#7dd3fc;font-weight:700;">⇄ ${esc(o.acceptor_name || 'Đã khớp')}</span>`;
        }
        return `
          <div class="mkt-card ${o.status !== 'OPEN' ? 'closed' : ''}" style="--mkt-col:#38bdf8;">
            <div>
              <div class="mkt-card-top">
                <span style="font-weight:900;color:#7dd3fc;">🔮 Đổi Mảnh 1:1 <code style="color:#94a3b8;">#${o.trade_id}</code></span>
                ${statusPill(o.status)}
              </div>
              <div class="mkt-card-stage" style="margin-top:8px;justify-content:space-between;gap:6px;">
                <div style="text-align:center;flex:1;min-width:0;">
                  ${o.give_sprite ? `<img src="${esc(o.give_sprite)}" style="width:46px;height:46px;margin:0 auto;display:block;" alt="">` : ''}
                  <div style="font-size:11px;font-weight:900;color:${esc(o.give_rarity_color)};white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${o.amount}× ${esc(o.give_name)}</div>
                </div>
                <span style="font-size:18px;color:#7dd3fc;font-weight:900;">⇄</span>
                <div style="text-align:center;flex:1;min-width:0;">
                  ${o.want_sprite ? `<img src="${esc(o.want_sprite)}" style="width:46px;height:46px;margin:0 auto;display:block;" alt="">` : ''}
                  <div style="font-size:11px;font-weight:900;color:${esc(o.want_rarity_color)};white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${o.amount}× ${esc(o.want_name)}</div>
                </div>
              </div>
              <div style="display:flex;justify-content:space-between;align-items:center;margin-top:6px;">
                ${proposerBtn}
                ${targetIdStr ? `<span style="font-size:10.5px;color:#f59e0b;">🔒 ${esc(o.target_name)}</span>` : `<span style="font-size:10.5px;color:#64748b;">🕒 ${esc(o.completed_at_str && o.status === 'COMPLETED' ? o.completed_at_str : o.created_at_str)}</span>`}
              </div>
            </div>
            <div class="mkt-card-foot">
              <span style="color:#7dd3fc;font-size:12.5px;font-weight:900;">${o.amount} mảnh ⇄ ${o.amount} mảnh</span>
              ${act}
            </div>
          </div>`;
      }
    }).join('');

    wrap.innerHTML = `<div class="mkt-card-grid">${cards}</div>`;
  };

  window.selectMarketDragonChip = function (uid, chipEl) {
    const sel = document.getElementById('pt-sell-dragon-uid');
    if (sel) sel.value = uid;
    document.querySelectorAll('.mkt-pick-chip').forEach(c => c.classList.remove('selected'));
    if (chipEl) chipEl.classList.add('selected');
  };

  window.syncMarketDragonChip = function (uid) {
    document.querySelectorAll('.mkt-pick-chip').forEach(c => {
      c.classList.toggle('selected', c.getAttribute('data-pick-dr') === uid);
    });
  };

  async function refreshAfterTradeAction() {
    if (typeof loadMe === 'function') await loadMe();
    await loadPortalTrades();
  }

  window.portalBuyMarket = async function portalBuyMarket(listingId, btn) {
    if (!confirm(`Xác nhận mua tin rao #${listingId}?`)) return;
    const res = await apiJson(`/api/portal/trades/market/${listingId}/buy`, { method: 'POST' });
    if (!res.ok) { showPortalTradeToast(res.error || 'Mua thất bại!', false); return; }
    burst(btn, '🛒', 10);
    showPortalTradeToast(res.message, true);
    await refreshAfterTradeAction();
  };

  window.portalCancelMarket = async function portalCancelMarket(listingId, btn) {
    if (!confirm(`Xác nhận hủy tin rao #${listingId}?`)) return;
    const res = await apiJson(`/api/portal/trades/market/${listingId}/cancel`, { method: 'POST' });
    if (!res.ok) { showPortalTradeToast(res.error || 'Hủy thất bại!', false); return; }
    burst(btn, '♻️', 8);
    showPortalTradeToast(res.message, true);
    await refreshAfterTradeAction();
  };

  window.portalAcceptOrb = async function portalAcceptOrb(tradeId, btn) {
    if (!confirm(`Xác nhận khớp lệnh đổi mảnh #${tradeId}?`)) return;
    const res = await apiJson(`/api/portal/trades/orb/${tradeId}/accept`, { method: 'POST' });
    if (!res.ok) { showPortalTradeToast(res.error || 'Khớp lệnh thất bại!', false); return; }
    burst(btn, '🔮', 10);
    showPortalTradeToast(res.message, true);
    await refreshAfterTradeAction();
  };

  window.portalCancelOrb = async function portalCancelOrb(tradeId, btn) {
    if (!confirm(`Xác nhận hủy lệnh đổi mảnh #${tradeId}?`)) return;
    const res = await apiJson(`/api/portal/trades/orb/${tradeId}/cancel`, { method: 'POST' });
    if (!res.ok) { showPortalTradeToast(res.error || 'Hủy lệnh thất bại!', false); return; }
    burst(btn, '♻️', 8);
    showPortalTradeToast(res.message, true);
    await refreshAfterTradeAction();
  };

  window.portalSellDragon = async function portalSellDragon(btn) {
    const dragon_uid = (document.getElementById('pt-sell-dragon-uid') || {}).value || '';
    const currency = (document.getElementById('pt-sell-dragon-curr') || {}).value || 'gold';
    const price = Number((document.getElementById('pt-sell-dragon-price') || {}).value || 0);
    const res = await apiJson('/api/portal/trades/market/sell_dragon', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dragon_uid, currency, price }),
    });
    if (!res.ok) { showPortalTradeToast(res.error || 'Đăng bán thất bại!', false); return; }
    burst(btn, '🐉', 10);
    showPortalTradeToast(res.message, true);
    await refreshAfterTradeAction();
  };

  window.portalSellFood = async function portalSellFood(btn) {
    const food_amount = Number((document.getElementById('pt-sell-food-amt') || {}).value || 0);
    const currency = (document.getElementById('pt-sell-food-curr') || {}).value || 'gold';
    const price = Number((document.getElementById('pt-sell-food-price') || {}).value || 0);
    const res = await apiJson('/api/portal/trades/market/sell_food', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ food_amount, currency, price }),
    });
    if (!res.ok) { showPortalTradeToast(res.error || 'Đăng bán thất bại!', false); return; }
    burst(btn, '🍖', 10);
    showPortalTradeToast(res.message, true);
    await refreshAfterTradeAction();
  };

  window.portalSellEquipment = async function portalSellEquipment(btn) {
    const equip_uid = (document.getElementById('pt-sell-equip-uid') || {}).value || '';
    if (!equip_uid) { showPortalTradeToast('Chưa chọn trang bị hợp lệ!', false); return; }
    const currency = (document.getElementById('pt-sell-equip-curr') || {}).value || 'gold';
    const price = Number((document.getElementById('pt-sell-equip-price') || {}).value || 0);
    const res = await apiJson('/api/portal/trades/market/sell_equipment', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ equip_uid, currency, price }),
    });
    if (!res.ok) { showPortalTradeToast(res.error || 'Đăng bán trang bị thất bại!', false); return; }
    if (typeof window.loadPortalEquipment === 'function') await window.loadPortalEquipment();
    burst(btn, '⚔️', 10);
    showPortalTradeToast(res.message, true);
    await refreshAfterTradeAction();
  };

  window.portalCreateOrbTrade = async function portalCreateOrbTrade(btn) {
    const give_species_id = (document.getElementById('pt-orb-give') || {}).value || '';
    const want_species_id = (document.getElementById('pt-orb-want') || {}).value || '';
    const amount = Number((document.getElementById('pt-orb-amt') || {}).value || 0);
    const target_id = (document.getElementById('pt-orb-target') || {}).value || '';
    const res = await apiJson('/api/portal/trades/orb/create', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        give_species_id,
        want_species_id,
        amount,
        target_id,
        include_history: PORTAL_TRADE_HISTORY,
      }),
    });
    if (!res.ok) { showPortalTradeToast(res.error || 'Tạo lệnh đổi mảnh thất bại!', false); return; }
    burst(btn, '🔮', 12);
    showPortalTradeToast(res.message, true);
    await refreshAfterTradeAction();
  };
})();
