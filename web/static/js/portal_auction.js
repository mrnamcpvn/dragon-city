/* Live Server Auction Hall Controller for Dragon Realm Portal V2 */
(function () {
  const { esc, fmtNum, fmtCountdown, toast, burst, apiJson } = window.DRFX;

  let AUCTION_DATA = null;
  let AUC_TIMER_ID = null;

  window.loadPortalAuctions = async function loadPortalAuctions() {
    const root = document.getElementById('auction-hall-root');
    if (!root) return;
    const data = await apiJson('/api/portal/auctions');
    if (!data.ok) {
      root.innerHTML = `<div class="live-card">Không thể tải Sàn Đấu Giá: ${esc(data.error || '')}</div>`;
      return;
    }
    AUCTION_DATA = data;
    renderAuctionHall();
    ensureAuctionTick();
  };

  function ensureAuctionTick() {
    if (AUC_TIMER_ID) clearInterval(AUC_TIMER_ID);
    AUC_TIMER_ID = setInterval(() => {
      document.querySelectorAll('[data-auc-cd]').forEach(el => {
        const cur = Number(el.getAttribute('data-auc-cd') || 0);
        const card = el.closest('.auc-card');
        if (cur <= 0) {
          el.textContent = '⌛ Hết giờ — Bấm Chốt Sổ!';
          if (card) card.classList.remove('anti-snipe');
          return;
        }
        const next = cur - 1;
        el.setAttribute('data-auc-cd', String(next));
        el.textContent = `⏱️ ${fmtCountdown(next)}`;
        if (card) {
          if (next <= 30 && next > 0) card.classList.add('anti-snipe');
          else card.classList.remove('anti-snipe');
        }
      });
    }, 1000);
  }

  function renderAuctionHall() {
    const root = document.getElementById('auction-hall-root');
    if (!root || !AUCTION_DATA) return;
    const myUidStr = AUCTION_DATA.current_user_id_str
      ? String(AUCTION_DATA.current_user_id_str)
      : (AUCTION_DATA.current_user_id != null
          ? String(AUCTION_DATA.current_user_id)
          : (window.ME_DATA && window.ME_DATA.logged_in ? String(window.ME_DATA.player.user_id_str || window.ME_DATA.player.user_id) : ''));
    const myGold = AUCTION_DATA.player_gold;

    const topBar = `
      <div class="hub-hero" style="margin-bottom:16px;">
        <div>
          <h2 style="font-size:21px;color:#fde047;margin:0;">🔨 SÀN ĐẤU GIÁ SERVER TRỰC TIẾP</h2>
          <div class="hub-stats-row">
            <span class="hub-chip">🛡️ Chống cướp phút chót: <b>+30s Anti-Snipe</b></span>
            <span class="hub-chip">♻️ Vượt giá: <b>Hoàn 100% Vàng ngay lập tức</b></span>
            ${myGold !== null ? `<span class="hub-chip">🪙 Ví của bạn: <b>${fmtNum(myGold)}</b></span>` : `<span class="hub-chip" style="color:#fbbf24;">🔑 Đăng nhập /web để trả giá</span>`}
          </div>
        </div>
        <button class="btn-sm" onclick="loadPortalAuctions()">🔄 Cập Nhật Phiên Live</button>
      </div>`;

    const activeCards = (AUCTION_DATA.active || []).length
      ? AUCTION_DATA.active.map(a => {
          const leaderIdStr = String(a.highest_bidder_id_str || (a.highest_bidder_id != null ? a.highest_bidder_id : ''));
          const isLeader = Boolean(myUidStr && leaderIdStr && leaderIdStr === myUidStr);
          const snipeCls = !a.ended && a.remaining_sec <= 30 ? 'anti-snipe' : '';
          const glb3d = (window.MODELS_3D && a.reward_code) ? window.MODELS_3D[String(a.reward_code).padStart(3, '0')] : null;
          const spriteHtml = glb3d
            ? `<div class="auc-spotlight-stage">
                 <model-viewer src="${esc(glb3d)}" alt="${esc(a.title_vi)} 3D" camera-controls auto-rotate autoplay shadow-intensity="1" exposure="1.15" style="width:100%;height:174px;position:relative;z-index:2;background:transparent;"></model-viewer>
               </div>`
            : a.sprite
              ? `<div class="auc-spotlight-stage">
                   <div class="gacha-light-beam" style="width:150px;--gacha-col:${esc(a.rarity_color)};"></div>
                   <svg class="dc-rune-ring" style="width:150px;height:150px;color:${esc(a.rarity_color)};opacity:0.30;" viewBox="0 0 160 160" fill="none" stroke="currentColor"><circle cx="80" cy="80" r="72" stroke-width="1.2" stroke-dasharray="5 6"/><circle cx="80" cy="80" r="54" stroke-width="1"/></svg>
                   <img src="${esc(a.sprite)}" alt="${esc(a.title_vi)}" style="filter:drop-shadow(0 12px 22px rgba(0,0,0,0.85)) drop-shadow(0 0 22px ${esc(a.rarity_color)}88);" class="${a.is_shiny ? 'shiny-img' : ''}">
                 </div>`
              : `<div class="auc-spotlight-stage"><div style="font-size:58px;position:relative;z-index:2;">🏆</div></div>`;

          const leaderText = a.highest_bidder_id
            ? (isLeader
                ? `<span style="color:#34d399;font-weight:900;">👑 Bạn đang dẫn đầu!</span>`
                : `<span style="color:#7dd3fc;font-weight:800;">Dẫn đầu: <button type="button" class="player-link-btn" style="color:#7dd3fc;font-size:12px;" onclick="openPlayerProfile('${esc(leaderIdStr)}')">${esc(a.highest_bidder_name)}</button></span>`)
            : `<span style="color:#94a3b8;">Chưa có ai trả giá (Khởi điểm ${fmtNum(a.start_price)} 🪙)</span>`;

          const curBase = Math.max(Number(a.current_bid || a.start_price || 0), Number(a.next_min_bid || 0));
          const bidPlus5 = Math.max(Number(a.next_min_bid || 0), Math.ceil((curBase * 1.05) / 100) * 100);
          const bidPlus10 = Math.max(Number(a.next_min_bid || 0) + Number(a.min_increment || 1000), Math.ceil((curBase * 1.10) / 100) * 100);

          const actionArea = a.ended
            ? `<button class="btn-hub-master" style="width:100%;margin-top:8px;" ${myUidStr ? '' : 'disabled'} onclick="settlePortalAuction(${a.auction_id}, this)">
                 ${myUidStr ? '🏆 Chốt Sổ &amp; Trao Quà Ngay!' : '🔑 Đăng nhập để Chốt Sổ'}
               </button>`
            : myUidStr
              ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">
                   <button class="btn-tcg-duel" style="flex:1;padding:7px 10px;font-size:12px;" onclick="bidPortalAuction(${a.auction_id}, ${a.next_min_bid}, this)">🔨 Tối Thiểu (${fmtNum(a.next_min_bid)})</button>
                   <button class="btn-rpg hab" onclick="bidPortalAuction(${a.auction_id}, ${bidPlus5}, this)">⚡ +5% (${fmtNum(bidPlus5)})</button>
                   <button class="btn-rpg feed" onclick="bidPortalAuction(${a.auction_id}, ${bidPlus10}, this)">🔥 +10% (${fmtNum(bidPlus10)})</button>
                 </div>
                 <div class="auc-bid-row">
                   <input id="auc-in-${a.auction_id}" type="number" min="${a.next_min_bid}" value="${a.next_min_bid}" placeholder="Nhập giá Vàng...">
                   <button class="btn-sm" onclick="bidCustomPortalAuction(${a.auction_id}, this)">Đặt Giá</button>
                 </div>`
              : `<div style="color:#fbbf24;font-size:12.5px;margin-top:8px;">🔑 Đăng nhập bằng mã <code>/web</code> để tham gia đấu giá!</div>`;

          return `
            <div class="auc-card ${snipeCls}">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                <span class="rar-pill" style="background:${esc(a.rarity_color)};font-size:11px;font-weight:900;">PHIÊN #${a.auction_id} • ${a.bid_count} LƯỢT</span>
                <span style="font-size:12.5px;font-weight:900;color:${a.remaining_sec <= 30 ? '#f87171' : '#fde047'};" data-auc-cd="${a.remaining_sec}">
                  ${a.ended ? '⌛ Hết giờ — Bấm Chốt Sổ!' : '⏱️ ' + fmtCountdown(a.remaining_sec)}
                </span>
              </div>
              <h3 style="font-size:16px;color:#fff;margin:8px 0 4px;">${esc(a.title_vi)}</h3>
              ${spriteHtml}
              <div class="auc-price-box">
                <div>
                  <div style="font-size:11px;color:#94a3b8;">GIÁ CAO NHẤT HIỆN TẠI</div>
                  <div style="font-size:20px;font-weight:900;color:#fde047;">${fmtNum(a.current_bid || a.start_price)} 🪙</div>
                </div>
                <div style="text-align:right;font-size:12px;">
                  ${leaderText}
                  <div style="color:#94a3b8;font-size:11px;">Bước giá: +${fmtNum(a.min_increment)} 🪙</div>
                </div>
              </div>
              ${actionArea}
            </div>`;
        }).join('')
      : `<div class="live-card" style="grid-column:1/-1;text-align:center;padding:28px;">
           <div style="font-size:44px;margin-bottom:8px;">🔨</div>
           <h3 style="color:#fde047;">Hiện Chưa Có Phiên Đấu Giá Đang Mở</h3>
           <p style="color:#94a3b8;font-size:13px;margin-top:6px;">Khi Admin tạo phiên mới trên Discord <code>/daugia</code> hoặc Web Admin, vật phẩm sẽ xuất hiện ngay tại đây!</p>
         </div>`;

    const histRows = (AUCTION_DATA.history || []).map(h => `
      <div class="bxh-rank-row">
        <div style="display:flex;align-items:center;gap:10px;min-width:0;">
          <span class="rar-pill" style="background:${h.status === 'SETTLED' ? '#34d399' : '#64748b'};font-size:10.5px;">#${h.auction_id} ${esc(h.status)}</span>
          <div style="min-width:0;">
            <div style="font-weight:800;color:#fff;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${esc(h.title_vi)}</div>
            <div style="font-size:11px;color:#94a3b8;">Người thắng: <b style="color:#7dd3fc;">${h.highest_bidder_name ? esc(h.highest_bidder_name) : '—'}</b></div>
          </div>
        </div>
        <span style="color:#fde047;font-weight:900;font-size:13.5px;white-space:nowrap;">${h.current_bid ? fmtNum(h.current_bid) + ' 🪙' : '—'}</span>
      </div>`).join('');

    root.innerHTML = `
      ${topBar}
      <div class="auction-grid">${activeCards}</div>
      <div class="live-card" style="margin-top:20px;">
        <h3 style="color:#fde047;margin-bottom:10px;">📜 Lịch Sử Phiên Đấu Giá Gần Đây</h3>
        ${histRows ? `<div class="bxh-rank-list">${histRows}</div>` : '<p style="color:#94a3b8;font-size:13px;">Chưa có lịch sử đấu giá.</p>'}
      </div>`;
  }

  window.bidPortalAuction = async function (auctionId, amount, btn) {
    const res = await apiJson(`/api/portal/auctions/${auctionId}/bid`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bid_amount: Number(amount) }),
    });
    if (!res.ok) { toast(res.error || 'Trả giá thất bại', false); return; }
    if (window.DragonAudio) window.DragonAudio.play('card_play');
    burst(btn, '🔨', 12);
    toast(res.message, true);
    await Promise.all([loadPortalAuctions(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.bidCustomPortalAuction = function (auctionId, btn) {
    const inp = document.getElementById(`auc-in-${auctionId}`);
    const val = Number(inp?.value || 0);
    if (!val || val <= 0) { toast('Hãy nhập số Vàng hợp lệ!', false); return; }
    window.bidPortalAuction(auctionId, val, btn);
  };

  window.settlePortalAuction = async function (auctionId, btn) {
    const res = await apiJson(`/api/portal/auctions/${auctionId}/settle`, { method: 'POST' });
    if (!res.ok) { toast(res.error || 'Không thể chốt sổ', false); return; }
    burst(btn, '🏆', 14);
    toast(res.message, true);
    await Promise.all([loadPortalAuctions(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };
})();
