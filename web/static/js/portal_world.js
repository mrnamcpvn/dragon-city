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
  let ACTIVE_FARM_GARDEN = 'normal';
  let WORLD_CAMERA = 'island';
  let DRAGONS_FULL = null;
  let DRAGON_SUBTAB = 'roster';
  let WORLD_TICK_ID = null;

  // Unified Archipelago Realm (3960 x 2340 world space) Camera & Canvas State
  const WORLD_W = 3960;
  const WORLD_H = 2340;
  const NODE_W = 1120;
  const NODE_H = 625;
  const REALM_MIN_ZOOM = 0.24;
  const REALM_MAX_ZOOM = 1.45;
  const REALM_CAM = { x: 0, y: 0, zoom: 0.88, initialized: false, focusedId: 'island_1' };
  let REALM_RAF_ID = null;
  let REALM_BIND_AC = null;

  const REALM_LAYOUT = {
    farm_vip: { id: 'farm_vip', left: 190, top: 135, label: '💎 Nông Trại Pha Lê VIP', aura: 'rgba(56, 189, 248, 0.20)' },
    island_3: { id: 'island_3', slot: 3, left: 1420, top: 80, theme: 'frost', defaultName: 'Đảo Băng Tâm', unlockCost: '65K 🪙', reqSlot: 2, aura: 'rgba(125, 211, 252, 0.18)' },
    island_4: { id: 'island_4', slot: 4, left: 2660, top: 135, theme: 'eclipse', defaultName: 'Đảo Quang Ám', unlockCost: '220K 🪙', reqSlot: 3, aura: 'rgba(192, 132, 252, 0.18)' },
    farm_normal: { id: 'farm_normal', left: 190, top: 880, label: '🌾 Nông Trại Trên Mây', aura: 'rgba(74, 222, 128, 0.16)' },
    island_1: { id: 'island_1', slot: 1, left: 1420, top: 840, theme: 'meadow', defaultName: 'Đảo Thảo Nguyên', aura: 'rgba(250, 204, 21, 0.18)' },
    island_2: { id: 'island_2', slot: 2, left: 2660, top: 880, theme: 'volcanic', defaultName: 'Đảo Dung Nham', unlockCost: '15K 🪙', reqSlot: 1, aura: 'rgba(251, 146, 60, 0.20)' },
    island_5: { id: 'island_5', slot: 5, left: 1420, top: 1600, theme: 'crystal_vip', defaultName: 'Đảo Pha Lê VIP', unlockCost: '400 💎', reqSlot: 4, aura: 'rgba(244, 114, 182, 0.20)' },
  };

  const REALM_BRIDGES = [
    ['farm_normal', 'island_1', '#4ade80', -45],
    ['farm_vip', 'farm_normal', '#38bdf8', 0],
    ['farm_vip', 'island_1', '#7dd3fc', -35],
    ['island_1', 'island_2', '#fb923c', -45],
    ['island_1', 'island_3', '#60a5fa', 0],
    ['island_1', 'island_4', '#c084fc', -35],
    ['island_1', 'island_5', '#f472b6', 0],
  ];

  const WORLD_ART = {
    meadow: '/static/img/world/cutout_meadow.webp',
    volcanic: '/static/img/world/cutout_volcanic.webp',
    frost: '/static/img/world/cutout_frost.webp',
    eclipse: '/static/img/world/cutout_eclipse.webp',
    crystal_vip: '/static/img/world/cutout_crystal_vip.webp',
    farm: '/static/img/world/cutout_farm.webp',
    farm_vip: '/static/img/world/cutout_farm_vip.webp',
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

  function renderIsoHabitatBaseSvg(elCode, elColor, level) {
    const col = elColor || '#f59e0b';
    const lv = Number(level || 1);
    const code = String(elCode || '').toUpperCase();
    // Element-tailored stone/surface palettes
    const palettes = {
      FI: { top: '#3c1c18', sideL: '#29110e', sideR: '#1a0a08', inner: '#7c2d12', accent: '#fb923c', decor: 'fire' },
      SE: { top: '#133b52', sideL: '#0d293b', sideR: '#081b28', inner: '#0e7490', accent: '#38bdf8', decor: 'sea' },
      NA: { top: '#1d4029', sideL: '#142d1d', sideR: '#0c1d12', inner: '#15803d', accent: '#4ade80', decor: 'nature' },
      EA: { top: '#4a3520', sideL: '#362616', sideR: '#24180d', inner: '#78350f', accent: '#f59e0b', decor: 'earth' },
      EL: { top: '#2b2548', sideL: '#1d1834', sideR: '#120f24', inner: '#713f12', accent: '#fde047', decor: 'electric' },
      IC: { top: '#1c425e', sideL: '#143047', sideR: '#0c1f30', inner: '#0369a1', accent: '#bae6fd', decor: 'ice' },
      LI: { top: '#4c422c', sideL: '#372f1e', sideR: '#241e13', inner: '#a16207', accent: '#fef08a', decor: 'light' },
      DA: { top: '#2c173d', sideL: '#1e0f2b', sideR: '#13081c', inner: '#581c87', accent: '#c084fc', decor: 'dark' },
      TI: { top: '#1a3548', sideL: '#112534', sideR: '#0a1822', inner: '#0f766e', accent: '#2dd4bf', decor: 'time' },
      CH: { top: '#3a1647', sideL: '#270e30', sideR: '#18071f', inner: '#86198f', accent: '#f472b6', decor: 'chaos' },
      PU: { top: '#243456', sideL: '#18243d', sideR: '#0f1729', inner: '#1d4ed8', accent: '#93c5fd', decor: 'pure' },
      PR: { top: '#3c2e1c', sideL: '#2a2013', sideR: '#1c150c', inner: '#92400e', accent: '#fbbf24', decor: 'primal' },
    };
    const pal = palettes[code] || { top: '#2b243f', sideL: '#1c172b', sideR: '#120e1c', inner: col, accent: col, decor: 'default' };
    const lvRing = lv >= 2
      ? `<polygon points="22,48 90,16 158,48 90,80" fill="none" stroke="${pal.accent}" stroke-width="${lv >= 3 ? 2.2 : 1.3}" stroke-opacity="${lv >= 3 ? 0.9 : 0.6}"/>`
      : '';
    const crystalGem = (x, y) => `
      <g transform="translate(${x},${y})">
        <polygon points="0,-12 5,-3 0,2 -5,-3" fill="${pal.accent}" stroke="#0b0816" stroke-width="0.9"/>
        <polygon points="0,-12 2,-3 0,0 -3,-3" fill="#ffffff" opacity="0.58"/>
      </g>`;
    let decorSvg = '';
    if (pal.decor === 'fire') {
      decorSvg = `
        <path d="M56 46 Q78 38 92 48 Q112 56 126 44" fill="none" stroke="#fb923c" stroke-width="2.4" stroke-linecap="round" opacity="0.88"/>
        <path d="M68 56 Q90 46 112 58" fill="none" stroke="#fde047" stroke-width="1.6" stroke-linecap="round" opacity="0.8"/>`;
    } else if (pal.decor === 'sea') {
      decorSvg = `
        <ellipse cx="90" cy="48" rx="44" ry="18" fill="#0ea5e9" fill-opacity="0.34" stroke="#7dd3fc" stroke-width="1.3"/>
        <ellipse cx="90" cy="48" rx="24" ry="9" fill="none" stroke="#e0f2fe" stroke-width="1.1" opacity="0.72"/>`;
    } else if (pal.decor === 'ice') {
      decorSvg = `
        <polygon points="44,44 52,24 60,44" fill="#7dd3fc" opacity="0.82"/>
        <polygon points="122,42 132,20 140,42" fill="#bae6fd" opacity="0.86"/>`;
    } else if (pal.decor === 'time' || pal.decor === 'light') {
      decorSvg = `
        <ellipse cx="90" cy="48" rx="40" ry="16" fill="none" stroke="${pal.accent}" stroke-width="1.3" stroke-dasharray="6 4" opacity="0.82"/>
        <ellipse cx="90" cy="48" rx="22" ry="9" fill="none" stroke="#fef08a" stroke-width="1.2" opacity="0.75"/>`;
    } else {
      decorSvg = `<ellipse cx="90" cy="48" rx="38" ry="15" fill="${pal.accent}" fill-opacity="0.18" stroke="${pal.accent}" stroke-width="1.2" stroke-opacity="0.65"/>`;
    }
    const pillars = lv >= 3
      ? `${crystalGem(22, 46)}${crystalGem(158, 46)}${crystalGem(90, 14)}${crystalGem(90, 82)}`
      : (lv === 2 ? `${crystalGem(22, 46)}${crystalGem(158, 46)}` : '');

    return `
      <svg class="wg-hab-iso-svg" viewBox="0 0 180 104" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <ellipse cx="90" cy="64" rx="76" ry="30" fill="rgba(5,4,14,0.52)"/>
        <polygon points="12,48 90,86 90,98 12,60" fill="${pal.sideL}" stroke="#090714" stroke-width="1.1"/>
        <polygon points="90,86 168,48 168,60 90,98" fill="${pal.sideR}" stroke="#090714" stroke-width="1.1"/>
        <polygon points="12,48 90,10 168,48 90,86" fill="${pal.top}" stroke="${pal.accent}" stroke-opacity="0.78" stroke-width="1.8"/>
        <polygon points="30,48 90,20 150,48 90,76" fill="${pal.inner}" fill-opacity="0.58" stroke="rgba(255,255,255,0.18)" stroke-width="1"/>
        ${decorSvg}
        ${lvRing}
        ${pillars}
      </svg>`;
  }

  function renderIsoEmptyIslandPadSvg(theme) {
    const isCrystal = theme === 'crystal_vip' || theme === 'eclipse';
    const rimHi = isCrystal ? '#c4b5fd' : '#f6d58e';
    const rimLo = isCrystal ? '#6d28d9' : '#926227';
    const coreGlow = isCrystal ? '#38bdf8' : '#fbbf24';
    const stoneTop = isCrystal ? '#2d2352' : '#2d2a3d';
    const stoneSide = isCrystal ? '#1a1236' : '#191724';
    return `
      <svg class="wg-empty-pad-svg" viewBox="0 0 160 88" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <ellipse cx="80" cy="54" rx="70" ry="26" fill="rgba(5,4,14,0.44)"/>
        <path d="M16 44 L80 18 L144 44 L144 54 L80 80 L16 54 Z" fill="${stoneSide}" stroke="rgba(0,0,0,0.55)" stroke-width="1.2"/>
        <polygon points="16,44 80,18 144,44 80,70" fill="${stoneTop}" stroke="${rimHi}" stroke-opacity="0.72" stroke-width="1.8"/>
        <polygon points="28,44 80,23 132,44 80,65" fill="none" stroke="${rimLo}" stroke-opacity="0.7" stroke-width="1.2" stroke-dasharray="5 3"/>
        <ellipse cx="80" cy="44" rx="28" ry="11" fill="${coreGlow}" fill-opacity="0.16" stroke="${coreGlow}" stroke-opacity="0.75" stroke-width="1.4"/>
        <path d="M74 44 H86 M80 40 V48" stroke="${rimHi}" stroke-width="2.2" stroke-linecap="round"/>
      </svg>`;
  }

  function renderIsoFarmBedSvg(isVip, state, canUnlock) {
    // Mathematically parallel 2.5D Isometric Raised Planter Beds!
    if (isVip) {
      // Exact 2:1 Isometric Marble-Gold Crystal Terrarium matching island_farm_vip.webp
      // Outer: L(8,70.5) T(140,8.9) R(232,54.5) B(100,116.1)
      // Inner: L(28.2,69.1) T(136.4,18.6) R(211.8,55.9) B(103.6,106.4)
      const isLocked = state === 'LOCKED';
      const isReady = state === 'READY';
      const soilFill = isLocked
        ? 'rgba(30, 42, 62, 0.88)'
        : (isReady ? '#4a3019' : '#3a2420');
      const rimStroke = isReady ? '#fde047' : (isLocked ? '#94a3b8' : '#e5c166');
      const crystalCol = isReady ? '#fde047' : (isLocked ? '#64748b' : '#38bdf8');
      const crystalHi = isReady ? '#fef9c3' : (isLocked ? '#cbd5e1' : '#e0f2fe');
      const furrows = isLocked
        ? `
          <line x1="56" y1="76" x2="184" y2="49" stroke="rgba(148,163,184,0.35)" stroke-width="2" stroke-dasharray="5 4"/>
          <line x1="78" y1="36" x2="162" y2="88" stroke="rgba(148,163,184,0.35)" stroke-width="2" stroke-dasharray="5 4"/>
          <g transform="translate(120,47)">
            <ellipse cx="0" cy="6" rx="16" ry="9" fill="rgba(15,23,42,0.78)" stroke="${canUnlock ? '#fbbf24' : '#64748b'}" stroke-width="1.5"/>
            <rect x="-6.5" y="-1" width="13" height="10" rx="2.5" fill="${canUnlock ? '#f59e0b' : '#64748b'}" stroke="#0f172a" stroke-width="1.2"/>
            <path d="M-3.8,-1 V-4.8 A3.8,3.8 0 0 1 3.8,-4.8 V-1" fill="none" stroke="${canUnlock ? '#fde68a' : '#cbd5e1'}" stroke-width="2" stroke-linecap="round"/>
          </g>`
        : `
          <line x1="48" y1="68" x2="148" y2="21.5" stroke="#1e1116" stroke-width="3.2" stroke-linecap="round" opacity="0.72"/>
          <line x1="66" y1="77" x2="166" y2="30.5" stroke="#1e1116" stroke-width="3.2" stroke-linecap="round" opacity="0.72"/>
          <line x1="84" y1="86" x2="184" y2="39.5" stroke="#1e1116" stroke-width="3.2" stroke-linecap="round" opacity="0.72"/>
          <line x1="102" y1="95" x2="200" y2="49.5" stroke="#1e1116" stroke-width="3.2" stroke-linecap="round" opacity="0.72"/>
          <line x1="49" y1="69.5" x2="149" y2="23" stroke="${crystalCol}" stroke-width="1.1" opacity="0.45"/>
          <line x1="67" y1="78.5" x2="167" y2="32" stroke="${crystalCol}" stroke-width="1.1" opacity="0.45"/>
          <line x1="85" y1="87.5" x2="185" y2="41" stroke="${crystalCol}" stroke-width="1.1" opacity="0.45"/>
          ${state === 'EMPTY' ? `
            <g transform="translate(120,47)">
              <ellipse cx="0" cy="0" rx="16" ry="8.5" fill="rgba(56,189,248,0.20)" stroke="#7dd3fc" stroke-width="1.5" stroke-dasharray="4 3"/>
              <path d="M-5.5,0 H5.5 M0,-4 V4" stroke="#e0f2fe" stroke-width="2.3" stroke-linecap="round"/>
            </g>` : ''}`;
      const crystalPost = (x, y) => `
        <g transform="translate(${x},${y})">
          <polygon points="0,-13 5,-4 0,1 -5,-4" fill="${crystalCol}" stroke="#0f172a" stroke-width="0.9"/>
          <polygon points="0,-13 2,-4 0,0 -3,-4" fill="${crystalHi}" opacity="0.72"/>
        </g>`;
      return `
        <svg class="wg-iso-bed-svg" viewBox="0 0 240 138" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
          <polygon points="10,80 142,18 235,64 102,128" fill="rgba(8, 22, 34, 0.40)"/>
          <polygon points="8,70.5 100,116.1 100,127.5 8,81.9" fill="#c7dce9" stroke="#334155" stroke-width="1.1"/>
          <polygon points="100,116.1 232,54.5 232,65.9 100,127.5" fill="#8ca8bd" stroke="#334155" stroke-width="1.1"/>
          <line x1="16" y1="79.5" x2="93" y2="117.8" stroke="${crystalCol}" stroke-width="2.2" opacity="0.78"/>
          <line x1="108" y1="117.2" x2="224" y2="63.1" stroke="${crystalCol}" stroke-width="2.0" opacity="0.65"/>
          <polygon points="8,70.5 140,8.9 232,54.5 100,116.1" fill="#edf5fa" stroke="${rimStroke}" stroke-width="2"/>
          <polygon points="28.2,69.1 136.4,18.6 211.8,55.9 103.6,106.4" fill="${soilFill}" stroke="#b8923e" stroke-width="1.6"/>
          ${furrows}
          ${crystalPost(140, 10)}
          ${crystalPost(12, 70)}
          ${crystalPost(228, 54)}
          ${crystalPost(100, 115)}
        </svg>`;
    }

    // Normal Sky Farm — Exact Isometric Oak Timber Raised Garden Bed matching island_farm.webp
    // Outer: L(8,46.5) T(128.2,9.1) R(212,40.5) B(91.8,77.9)
    // Inner: L(26.4,45.9) T(124.9,15.3) R(193.6,41.1) B(95.1,71.7)
    const isLocked = state === 'LOCKED';
    const isReady = state === 'READY';
    const soilFill = isLocked ? '#333b2e' : (isReady ? '#6e3d19' : '#5e3417');
    const frameTop = isLocked ? '#756859' : (isReady ? '#e6a844' : '#c9853f');
    const frameLeft = isLocked ? '#574c41' : '#9c5d26';
    const frameRight = isLocked ? '#3f372f' : '#6e3d16';
    const furrows = isLocked
      ? `
        <line x1="48" y1="53" x2="174" y2="34" stroke="#8c7a66" stroke-width="4.5" stroke-linecap="round" opacity="0.85"/>
        <line x1="64" y1="29" x2="156" y2="59" stroke="#756452" stroke-width="4.5" stroke-linecap="round" opacity="0.85"/>
        <g transform="translate(110,33)">
          <ellipse cx="0" cy="4" rx="15" ry="7.5" fill="rgba(15,23,42,0.78)" stroke="${canUnlock ? '#fbbf24' : '#94a3b8'}" stroke-width="1.4"/>
          <rect x="-6" y="-2" width="12" height="9.5" rx="2" fill="${canUnlock ? '#f59e0b' : '#64748b'}" stroke="#1e293b" stroke-width="1.1"/>
          <path d="M-3.2,-2 V-5 A3.2,3.2 0 0 1 3.2,-5 V-2" fill="none" stroke="${canUnlock ? '#fde68a' : '#cbd5e1'}" stroke-width="1.8" stroke-linecap="round"/>
        </g>`
      : `
        <line x1="45" y1="47.5" x2="136" y2="19.3" stroke="#361b09" stroke-width="3" stroke-linecap="round" opacity="0.72"/>
        <line x1="63" y1="54.2" x2="154" y2="26.0" stroke="#361b09" stroke-width="3" stroke-linecap="round" opacity="0.72"/>
        <line x1="81" y1="60.9" x2="172" y2="32.7" stroke="#361b09" stroke-width="3" stroke-linecap="round" opacity="0.72"/>
        <line x1="99" y1="67.2" x2="186" y2="40.2" stroke="#361b09" stroke-width="3" stroke-linecap="round" opacity="0.72"/>
        ${state === 'EMPTY' ? `
          <g transform="translate(110,33)">
            <ellipse cx="0" cy="0" rx="16" ry="7.5" fill="rgba(251,191,36,0.18)" stroke="#f6d58e" stroke-width="1.4" stroke-dasharray="4 3"/>
            <path d="M-5,0 H5 M0,-3.5 V3.5" stroke="#fef0c7" stroke-width="2.1" stroke-linecap="round"/>
          </g>` : ''}`;
    const woodPost = (x, y) => `<rect x="${x - 3.5}" y="${y - 6}" width="7" height="9" rx="1.2" fill="#d49249" stroke="#47260d" stroke-width="1"/>`;
    return `
      <svg class="wg-iso-bed-svg" viewBox="0 0 220 100" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
        <polygon points="10,54 130,17 215,48 94,88" fill="rgba(20, 32, 10, 0.40)"/>
        <polygon points="8,46.5 91.8,77.9 91.8,88.2 8,56.8" fill="${frameLeft}" stroke="#3d200a" stroke-width="1.1"/>
        <polygon points="91.8,77.9 212,40.5 212,50.8 91.8,88.2" fill="${frameRight}" stroke="#3d200a" stroke-width="1.1"/>
        <polygon points="8,46.5 128.2,9.1 212,40.5 91.8,77.9" fill="${frameTop}" stroke="${isReady ? '#fde047' : '#5c3111'}" stroke-width="1.6"/>
        <polygon points="26.4,45.9 124.9,15.3 193.6,41.1 95.1,71.7" fill="${soilFill}" stroke="#3f210b" stroke-width="1.4"/>
        ${furrows}
        ${woodPost(128, 10)}
        ${woodPost(11, 46)}
        ${woodPost(209, 40)}
        ${woodPost(92, 77)}
      </svg>`;
  }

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

  function _nodeCenter(nodeId) {
    const cfg = REALM_LAYOUT[nodeId] || REALM_LAYOUT.island_1;
    return { cx: cfg.left + NODE_W / 2, cy: cfg.top + NODE_H / 2 };
  }

  function _clampCamera(vpW, vpH) {
    const z = Math.max(REALM_MIN_ZOOM, Math.min(REALM_MAX_ZOOM, REALM_CAM.zoom));
    REALM_CAM.zoom = z;
    const scaledW = WORLD_W * z;
    const scaledH = WORLD_H * z;
    const padX = Math.max(120, vpW * 0.25);
    const padY = Math.max(100, vpH * 0.25);
    if (scaledW <= vpW) {
      REALM_CAM.x = (vpW - scaledW) / 2;
    } else {
      REALM_CAM.x = Math.max(vpW - scaledW - padX, Math.min(padX, REALM_CAM.x));
    }
    if (scaledH <= vpH) {
      REALM_CAM.y = (vpH - scaledH) / 2;
    } else {
      REALM_CAM.y = Math.max(vpH - scaledH - padY, Math.min(padY, REALM_CAM.y));
    }
  }

  function _applyRealmTransform(animate = false) {
    const vp = document.getElementById('wg-realm-viewport');
    const plane = document.getElementById('wg-realm-plane');
    if (!vp || !plane) return;
    _clampCamera(vp.clientWidth || 1000, vp.clientHeight || 600);
    plane.classList.toggle('is-animating', Boolean(animate));
    plane.style.transform = `translate3d(${REALM_CAM.x.toFixed(1)}px, ${REALM_CAM.y.toFixed(1)}px, 0) scale(${REALM_CAM.zoom.toFixed(4)})`;
    const isOverview = REALM_CAM.zoom < 0.56;
    vp.classList.toggle('is-overview', isOverview);
    const invScale = isOverview ? Math.min(2.25, Math.max(1.0, 0.86 / REALM_CAM.zoom)) : 1.0;
    plane.style.setProperty('--banner-inv-scale', invScale.toFixed(3));
    const readout = document.getElementById('wg-zoom-readout');
    if (readout) readout.textContent = `${Math.round(REALM_CAM.zoom * 100)}%`;
  }

  function _focusPoint(cx, cy, zoomTarget, animate = true) {
    const vp = document.getElementById('wg-realm-viewport');
    const vpW = (vp && vp.clientWidth) || 1000;
    const vpH = (vp && vp.clientHeight) || 600;
    REALM_CAM.zoom = Math.max(REALM_MIN_ZOOM, Math.min(REALM_MAX_ZOOM, zoomTarget));
    REALM_CAM.x = vpW / 2 - cx * REALM_CAM.zoom;
    REALM_CAM.y = vpH / 2 - cy * REALM_CAM.zoom;
    _applyRealmTransform(animate);
  }

  function _overviewZoomForViewport(vpW, vpH) {
    return Math.max(REALM_MIN_ZOOM, Math.min(0.46, Math.min((vpW - 40) / WORLD_W, (vpH - 40) / WORLD_H)));
  }

  function _isNodeUnlocked(nodeId) {
    if (!WORLD_DATA) return nodeId === 'island_1' || nodeId === 'farm_normal';
    if (nodeId === 'farm_normal') return true;
    if (nodeId === 'farm_vip') return Boolean(WORLD_DATA.vip_farm && WORLD_DATA.vip_farm.unlocked);
    const slot = REALM_LAYOUT[nodeId]?.slot;
    if (!slot) return false;
    return (WORLD_DATA.islands || []).some(i => Number(i.slot) === Number(slot));
  }

  function _rimPoint(fromCenter, toCenter) {
    const dx = toCenter.cx - fromCenter.cx;
    const dy = toCenter.cy - fromCenter.cy;
    const rx = NODE_W * 0.36;
    const ry = NODE_H * 0.34;
    const angle = Math.atan2(dy, dx);
    return {
      x: fromCenter.cx + Math.cos(angle) * rx,
      y: fromCenter.cy + Math.sin(angle) * ry,
    };
  }

  function _mountRealmSkyCanvas() {
    if (REALM_RAF_ID) { cancelAnimationFrame(REALM_RAF_ID); REALM_RAF_ID = null; }
    const canvas = document.getElementById('world-vfx-canvas');
    const vp = document.getElementById('wg-realm-viewport');
    if (!canvas || !vp) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const stars = Array.from({ length: 110 }, (_, idx) => ({
      x: ((idx * 397) % WORLD_W),
      y: ((idx * 241) % (WORLD_H * 0.72)),
      r: 0.7 + (idx % 3) * 0.45,
      phase: idx * 0.7,
      spd: 0.015 + (idx % 5) * 0.006,
    }));

    // Fluffy multi-puff cumulus sky clouds (warm cream & lavender tint)
    const skyClouds = Array.from({ length: 12 }, (_, i) => ({
      x: (i * 390) % WORLD_W,
      y: 140 + ((i * 310) % (WORLD_H - 220)),
      scale: 0.85 + (i % 4) * 0.25,
      vx: 0.14 + (i % 3) * 0.06,
      alpha: 0.10 + (i % 3) * 0.035,
    }));

    function drawCloudBank(cx, cy, s, alpha, tint = '245, 240, 255') {
      const puffs = [
        [0, 0, 145 * s],
        [-105 * s, 18 * s, 98 * s],
        [108 * s, 16 * s, 102 * s],
        [-52 * s, -28 * s, 88 * s],
        [54 * s, -22 * s, 92 * s],
      ];
      for (const [ox, oy, rad] of puffs) {
        const g = ctx.createRadialGradient(cx + ox, cy + oy, rad * 0.08, cx + ox, cy + oy, rad);
        g.addColorStop(0, `rgba(${tint}, ${alpha})`);
        g.addColorStop(0.55, `rgba(${tint}, ${(alpha * 0.52).toFixed(3)})`);
        g.addColorStop(1, `rgba(${tint}, 0)`);
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(cx + ox, cy + oy, rad, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    function syncSize() {
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.max(300, vp.clientWidth);
      const h = Math.max(240, vp.clientHeight);
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      }
      return { w, h };
    }

    let t = 0;
    function frame() {
      if (!document.body.contains(canvas)) { REALM_RAF_ID = null; return; }
      t += 1;
      const { w, h } = syncSize();
      ctx.clearRect(0, 0, w, h);

      ctx.save();
      ctx.translate(REALM_CAM.x, REALM_CAM.y);
      ctx.scale(REALM_CAM.zoom, REALM_CAM.zoom);

      // 1. Soft twinkling zenith stars
      for (const s of stars) {
        const a = 0.20 + 0.50 * (0.5 + 0.5 * Math.sin(t * s.spd + s.phase));
        ctx.fillStyle = `rgba(254, 243, 199, ${a.toFixed(2)})`;
        ctx.beginPath();
        ctx.arc(s.x, s.y, s.r / Math.max(0.45, REALM_CAM.zoom * 0.85), 0, Math.PI * 2);
        ctx.fill();
      }

      // 2. Drifting layered sky cloud banks
      for (const c of skyClouds) {
        c.x += c.vx;
        if (c.x - 280 > WORLD_W) c.x = -280;
        drawCloudBank(c.x, c.y, c.scale, c.alpha, '228, 232, 255');
      }

      // 3. Soft sunlit cloud cradles & elemental glow beneath each floating island
      for (const cfg of Object.values(REALM_LAYOUT)) {
        const c = _nodeCenter(cfg.id);
        const aura = cfg.aura || 'rgba(250, 204, 21, 0.16)';
        const ag = ctx.createRadialGradient(c.cx, c.cy + 40, 40, c.cx, c.cy + 40, NODE_W * 0.50);
        ag.addColorStop(0, aura);
        ag.addColorStop(1, 'rgba(0, 0, 0, 0)');
        ctx.fillStyle = ag;
        ctx.beginPath();
        ctx.ellipse(c.cx, c.cy + 40, NODE_W * 0.50, NODE_H * 0.44, 0, 0, Math.PI * 2);
        ctx.fill();
        drawCloudBank(c.cx, cfg.top + NODE_H - 35, 1.45, 0.16, '255, 244, 224');
      }

      // 4. Illustrated Sky Bridges connecting island outer rims (never passing under island centers!)
      for (let idx = 0; idx < REALM_BRIDGES.length; idx++) {
        const [aId, bId, col, arcLift] = REALM_BRIDGES[idx];
        const ac = _nodeCenter(aId);
        const bc = _nodeCenter(bId);
        const pA = _rimPoint(ac, bc);
        const pB = _rimPoint(bc, ac);
        const mx = (pA.x + pB.x) / 2;
        const my = (pA.y + pB.y) / 2 + (arcLift || -35);
        const bothUnlocked = _isNodeUnlocked(aId) && _isNodeUnlocked(bId);

        ctx.save();
        if (bothUnlocked) {
          // Outer golden energy glow ribbon
          ctx.strokeStyle = col;
          ctx.globalAlpha = 0.24;
          ctx.lineWidth = 22;
          ctx.lineCap = 'round';
          ctx.beginPath();
          ctx.moveTo(pA.x, pA.y);
          ctx.quadraticCurveTo(mx, my, pB.x, pB.y);
          ctx.stroke();

          // Carved floating stepping-stone slabs along the bridge curve
          const steps = 11;
          for (let s = 1; s < steps; s++) {
            const u = s / steps;
            const inv = 1 - u;
            const bx = inv * inv * pA.x + 2 * inv * u * mx + u * u * pB.x;
            const by = inv * inv * pA.y + 2 * inv * u * my + u * u * pB.y + Math.sin(t * 0.04 + s) * 2.5;
            ctx.globalAlpha = 0.86;
            ctx.fillStyle = '#334155';
            ctx.strokeStyle = '#f6d58e';
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.ellipse(bx, by, 14, 7.5, 0, 0, Math.PI * 2);
            ctx.fill();
            ctx.stroke();
          }

          // Traveling spirit mote along active bridge
          const prog = ((t * 0.006 + idx * 0.21) % 1);
          const invP = 1 - prog;
          const ox = invP * invP * pA.x + 2 * invP * prog * mx + prog * prog * pB.x;
          const oy = invP * invP * pA.y + 2 * invP * prog * my + prog * prog * pB.y;
          ctx.globalAlpha = 0.95;
          ctx.fillStyle = '#fef08a';
          ctx.beginPath();
          ctx.arc(ox, oy, 6.5, 0, Math.PI * 2);
          ctx.fill();
        } else {
          // Faint misty guide trail to unexplored island
          ctx.strokeStyle = col;
          ctx.globalAlpha = 0.18;
          ctx.lineWidth = 4;
          ctx.setLineDash([10, 14]);
          ctx.lineDashOffset = -(t * 0.5);
          ctx.beginPath();
          ctx.moveTo(pA.x, pA.y);
          ctx.quadraticCurveTo(mx, my, pB.x, pB.y);
          ctx.stroke();
        }
        ctx.restore();
      }

      ctx.restore();
      REALM_RAF_ID = requestAnimationFrame(frame);
    }

    REALM_RAF_ID = requestAnimationFrame(frame);
  }

  function _bindRealmInteractions() {
    const vp = document.getElementById('wg-realm-viewport');
    if (!vp) return;
    if (REALM_BIND_AC) REALM_BIND_AC.abort();
    REALM_BIND_AC = new AbortController();
    const sig = REALM_BIND_AC.signal;

    const pointers = new Map();
    let dragState = null;
    let pinchState = null;
    let suppressClickUntil = 0;

    vp.addEventListener('click', (e) => {
      if (Date.now() < suppressClickUntil) {
        e.preventDefault();
        e.stopPropagation();
      }
    }, { capture: true, signal: sig });

    vp.addEventListener('pointerdown', (e) => {
      if (e.target.closest('.wg-hud-top, .wg-hud-bottom')) return;
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

      if (pointers.size === 1) {
        dragState = {
          pointerId: e.pointerId,
          startX: e.clientX,
          startY: e.clientY,
          origCamX: REALM_CAM.x,
          origCamY: REALM_CAM.y,
          moved: false,
        };
        pinchState = null;
      } else if (pointers.size === 2) {
        const pts = Array.from(pointers.values());
        const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        pinchState = { dist: Math.max(10, dist), origZoom: REALM_CAM.zoom };
        dragState = null;
      }
    }, { signal: sig });

    window.addEventListener('pointermove', (e) => {
      if (!document.body.contains(vp) || !pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

      if (pointers.size === 2 && pinchState) {
        const pts = Array.from(pointers.values());
        const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        const midX = (pts[0].x + pts[1].x) / 2;
        const midY = (pts[0].y + pts[1].y) / 2;
        const rect = vp.getBoundingClientRect();
        const vx = midX - rect.left;
        const vy = midY - rect.top;
        const oldZ = REALM_CAM.zoom;
        const newZ = Math.max(REALM_MIN_ZOOM, Math.min(REALM_MAX_ZOOM, pinchState.origZoom * (dist / pinchState.dist)));
        const wx = (vx - REALM_CAM.x) / oldZ;
        const wy = (vy - REALM_CAM.y) / oldZ;
        REALM_CAM.zoom = newZ;
        REALM_CAM.x = vx - wx * newZ;
        REALM_CAM.y = vy - wy * newZ;
        suppressClickUntil = Date.now() + 120;
        _applyRealmTransform(false);
        return;
      }

      if (dragState && dragState.pointerId === e.pointerId) {
        const dx = e.clientX - dragState.startX;
        const dy = e.clientY - dragState.startY;
        if (!dragState.moved && Math.hypot(dx, dy) > 6) {
          dragState.moved = true;
          vp.classList.add('is-dragging');
        }
        if (dragState.moved) {
          REALM_CAM.x = dragState.origCamX + dx;
          REALM_CAM.y = dragState.origCamY + dy;
          _applyRealmTransform(false);
        }
      }
    }, { signal: sig });

    function endPointer(e) {
      if (!pointers.has(e.pointerId)) return;
      if (dragState && dragState.pointerId === e.pointerId && dragState.moved) {
        suppressClickUntil = Date.now() + 90;
      }
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinchState = null;
      if (pointers.size === 0) {
        dragState = null;
        vp.classList.remove('is-dragging');
      }
    }
    window.addEventListener('pointerup', endPointer, { signal: sig });
    window.addEventListener('pointercancel', endPointer, { signal: sig });

    vp.addEventListener('wheel', (e) => {
      e.preventDefault();
      const rect = vp.getBoundingClientRect();
      const vx = e.clientX - rect.left;
      const vy = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.12 : 0.89;
      const oldZ = REALM_CAM.zoom;
      const newZ = Math.max(REALM_MIN_ZOOM, Math.min(REALM_MAX_ZOOM, oldZ * factor));
      const wx = (vx - REALM_CAM.x) / oldZ;
      const wy = (vy - REALM_CAM.y) / oldZ;
      REALM_CAM.zoom = newZ;
      REALM_CAM.x = vx - wx * newZ;
      REALM_CAM.y = vy - wy * newZ;
      _applyRealmTransform(false);
    }, { passive: false, signal: sig });
  }

  function _renderIslandPlotsHtml(isl) {
    const habByGrid = {};
    (isl.habitats || []).forEach(h => { habByGrid[Number(h.grid_slot)] = h; });
    return Array.from({ length: 6 }, (_, idx) => {
      const gslot = idx + 1;
      const h = habByGrid[gslot];
      if (!h) {
        return `
          <div class="wg-plot-anchor slot-${gslot}">
            <div class="wg-empty-plot" title="Xây chuồng mới tại Ô #${gslot}" onclick="openBuildHabitatModal(${isl.slot}, ${gslot})">
              ${renderIsoEmptyIslandPadSvg(isl.theme)}
              <span class="wg-empty-tag">+ Xây Chuồng #${gslot}</span>
            </div>
          </div>`;
      }
      const pct = h.capacity_gold > 0 ? Math.min(100, Math.round((h.stored_gold / h.capacity_gold) * 100)) : 0;
      const visibleDragons = (h.dragons || []).slice(0, 4);
      const dragonsOnPad = visibleDragons.map(d =>
        `<img class="wg-hab-dragon-sprite ${d.is_shiny ? 'shiny-img' : ''}" src="${esc(d.sprite)}" alt="${esc(d.name_vi)}">`
      ).join('');
      const dragonCountClass = visibleDragons.length >= 4 ? ' count-4' : '';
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
            <div class="wg-hab-dragons${dragonCountClass}">${dragonsOnPad}</div>
            <div class="wg-hab-iso-wrap">${renderIsoHabitatBaseSvg(h.element, h.element_color, h.level)}</div>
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
  }

  function _renderFarmPlotsHtml(isVipGarden, farmBySlot) {
    const slotOffset = isVipGarden ? 6 : 0;
    const gardenKey = isVipGarden ? 'vip' : 'normal';
    return Array.from({ length: 6 }, (_, idx) => {
      const localNo = idx + 1;
      const sno = slotOffset + localNo;
      const f = farmBySlot[sno];
      if (!f) {
        const nf = isVipGarden ? WORLD_DATA.next_vip_farm : WORLD_DATA.next_farm;
        const canUnlock = nf && nf.slot_index === sno;
        return `
          <div class="wg-farm-anchor fslot-${localNo}" onclick="${canUnlock ? `openUnlockFarmModal('${gardenKey}')` : ''}">
            <div class="wg-iso-bed-wrap locked">
              ${renderIsoFarmBedSvg(isVipGarden, 'LOCKED', canUnlock)}
            </div>
            <span class="wg-farm-tag" style="color:${canUnlock ? '#f6d58e' : '#94a3b8'};">
              ${canUnlock ? `Mở Luống #${localNo} (${fmtCompact(nf.cost_gold)})` : `Luống Khóa #${localNo}`}
            </span>
          </div>`;
      }
      if (f.state === 'READY') {
        return `
          <div class="wg-farm-anchor fslot-${localNo}" onclick="harvestPortalFarms(this)">
            <button type="button" class="wg-coin-bubble full" style="top:-36px;" onclick="event.stopPropagation(); harvestPortalFarms(this)">
              +${fmtCompact(f.yield_food)} Trái Cây
            </button>
            <div class="wg-iso-bed-wrap ready">
              ${renderIsoFarmBedSvg(isVipGarden, 'READY', false)}
              ${CROP_SVG.ripe}
            </div>
            <span class="wg-farm-tag" style="border-color:#fde047;color:#fef08a;">Thu hoạch #${localNo}</span>
          </div>`;
      }
      if (f.state === 'GROWING') {
        return `
          <div class="wg-farm-anchor fslot-${localNo}" title="${esc(f.crop_name)} (+${fmtNum(f.yield_food)} Trái Cây)">
            <div class="wg-iso-bed-wrap growing">
              ${renderIsoFarmBedSvg(isVipGarden, 'GROWING', false)}
              ${CROP_SVG.sprout}
            </div>
            <span class="wg-farm-tag" style="color:${isVipGarden ? '#38bdf8' : '#7dd3fc'};" data-world-cd="${f.remaining_sec}">⏳ ${fmtCountdown(f.remaining_sec)}</span>
          </div>`;
      }
      return `
        <div class="wg-farm-anchor fslot-${localNo}" onclick="openPlantCropModal(${sno}, ${isVipGarden})">
          <div class="wg-iso-bed-wrap empty">
            ${renderIsoFarmBedSvg(isVipGarden, 'EMPTY', false)}
          </div>
          <span class="wg-farm-tag" style="border-color:${isVipGarden ? 'rgba(56,189,248,0.65)' : 'rgba(52,211,153,0.55)'};color:${isVipGarden ? '#7dd3fc' : '#6ee7b7'};">
            ${isVipGarden ? `⚡ Luống VIP #${localNo}` : `Gieo Hạt #${localNo}`}
          </span>
        </div>`;
    }).join('');
  }

  function renderWorldView() {
    const root = document.getElementById('island-world-root');
    if (!root || !WORLD_DATA) return;
    const fs = WORLD_DATA.farms_summary;
    const vf = WORLD_DATA.vip_farm || { unlocked: false, cost_gems: 350, speed_bonus_pct: 25 };
    const farmBySlot = {};
    (WORLD_DATA.farms || []).forEach(f => { farmBySlot[Number(f.slot_index)] = f; });
    const unlockedBySlot = {};
    WORLD_DATA.islands.forEach(i => { unlockedBySlot[Number(i.slot)] = i; });

    // Build all 7 floating archipelago nodes on the single unified plane
    const islandNodesHtml = [1, 2, 3, 4, 5].map(slot => {
      const cfg = REALM_LAYOUT[`island_${slot}`];
      const isl = unlockedBySlot[slot];
      const isFocused = REALM_CAM.focusedId === cfg.id;
      const theme = isl ? isl.theme : cfg.theme;
      const art = WORLD_ART[theme] || WORLD_ART.meadow;
      if (isl) {
        return `
          <div class="wg-realm-node theme-${esc(theme)} ${isFocused ? 'is-focused' : ''}" id="node-${cfg.id}" style="left:${cfg.left}px;top:${cfg.top}px;">
            <div class="wg-node-backdrop" style="background-image:url('${esc(art)}');"></div>
            <div class="wg-node-banner" onclick="focusRealmNode('${cfg.id}')">🏝️ ${esc(isl.name_vi)} • <span style="color:#f6d58e;">${fmtCompact(isl.total_collectable)} 🪙</span></div>
            <div class="wg-world-layer">${_renderIslandPlotsHtml(isl)}</div>
          </div>`;
      }
      const isNext = WORLD_DATA.next_island && Number(WORLD_DATA.next_island.slot) === slot;
      const unlockAction = isNext
        ? `<button type="button" class="wg-cta-collect" onclick="event.stopPropagation(); unlockPortalIsland(this)">🔓 Mở ${esc(WORLD_DATA.next_island.name_vi)} (${fmtCompact(WORLD_DATA.next_island.cost)} ${WORLD_DATA.next_island.currency === 'gems' ? '💎' : '🪙'})</button>`
        : `<span style="font-size:12px;color:#94a3b8;">🔒 Mở Đảo #${cfg.reqSlot} trước</span>`;
      return `
        <div class="wg-realm-node theme-${esc(theme)} is-locked" id="node-${cfg.id}" style="left:${cfg.left}px;top:${cfg.top}px;" onclick="focusRealmNode('${cfg.id}')">
          <div class="wg-node-backdrop" style="background-image:url('${esc(art)}');"></div>
          <div class="wg-node-banner" style="opacity:0.86;" onclick="event.stopPropagation(); focusRealmNode('${cfg.id}')">🌫️ Đảo #${slot} • ${esc(cfg.defaultName)}</div>
          <div class="wg-node-unlock-card">
            <div style="font-family:var(--font-display);font-size:16px;color:#fef0c7;">Lãnh Địa Chưa Khai Phá</div>
            ${unlockAction}
          </div>
        </div>`;
    }).join('');

    // Normal Sky Farm Node
    const farmCfg = REALM_LAYOUT.farm_normal;
    const farmNodeHtml = `
      <div class="wg-realm-node theme-farm ${REALM_CAM.focusedId === 'farm_normal' ? 'is-focused' : ''}" id="node-farm_normal" style="left:${farmCfg.left}px;top:${farmCfg.top}px;">
        <div class="wg-node-backdrop" style="background-image:url('${esc(WORLD_ART.farm)}');"></div>
        <div class="wg-node-banner" onclick="focusRealmNode('farm_normal')">🌾 Nông Trại Trên Mây • <span style="color:#6ee7b7;">${fs.ready} chín / ${fs.empty} trống</span></div>
        <div class="wg-world-layer">${_renderFarmPlotsHtml(false, farmBySlot)}</div>
      </div>`;

    // VIP Crystal Farm Node (Active or Misty Locked Unlock Card)
    const vipCfg = REALM_LAYOUT.farm_vip;
    const vipFarmNodeHtml = vf.unlocked
      ? `<div class="wg-realm-node theme-farm_vip ${REALM_CAM.focusedId === 'farm_vip' ? 'is-focused' : ''}" id="node-farm_vip" style="left:${vipCfg.left}px;top:${vipCfg.top}px;">
           <div class="wg-node-backdrop" style="background-image:url('${esc(WORLD_ART.farm_vip)}');"></div>
           <div class="wg-node-banner" style="border-color:rgba(56,189,248,0.65);color:#bae6fd;" onclick="focusRealmNode('farm_vip')">💎 Nông Trại Pha Lê VIP (+${vf.speed_bonus_pct}% Nhanh)</div>
           <div class="wg-world-layer">${_renderFarmPlotsHtml(true, farmBySlot)}</div>
         </div>`
      : `<div class="wg-realm-node theme-farm_vip is-locked" id="node-farm_vip" style="left:${vipCfg.left}px;top:${vipCfg.top}px;" onclick="focusRealmNode('farm_vip')">
           <div class="wg-node-backdrop" style="background-image:url('${esc(WORLD_ART.farm_vip)}');"></div>
           <div class="wg-node-banner" style="opacity:0.86;" onclick="event.stopPropagation(); focusRealmNode('farm_vip')">💎 Nông Trại Pha Lê VIP</div>
           <div class="wg-node-unlock-card" style="border-color:rgba(56,189,248,0.65);">
             <div style="font-family:var(--font-display);font-size:16px;color:#bae6fd;">Vườn Pha Lê Tăng +${vf.speed_bonus_pct}% Tốc Độ</div>
             <button type="button" class="wg-cta-collect" onclick="event.stopPropagation(); unlockPortalVipFarm(this)">💎 Mở Khóa VIP (${vf.cost_gems} Gems)</button>
           </div>
         </div>`;

    // Quick Camera Jump Chips in HUD
    const jumpChips = [
      `<button class="wg-isl-chip ${REALM_CAM.focusedId === 'overview' ? 'active' : ''}" onclick="focusRealmNode('overview')">🗺️ Toàn Cảnh</button>`,
      ...WORLD_DATA.islands.map(i => `
        <button class="wg-isl-chip ${REALM_CAM.focusedId === `island_${i.slot}` ? 'active' : ''}" onclick="focusRealmNode('island_${i.slot}')">
          <span>${esc(i.name_vi.replace(/^Đảo\s+/i, ''))}</span>
          <span style="color:#f6d58e;">${fmtCompact(i.total_collectable)} 🪙</span>
        </button>`),
      `<button class="wg-isl-chip ${REALM_CAM.focusedId === 'farm_normal' ? 'active' : ''}" onclick="focusRealmNode('farm_normal')">🌾 Nông Trại (${fs.ready})</button>`,
      `<button class="wg-isl-chip ${REALM_CAM.focusedId === 'farm_vip' ? 'active' : ''}" style="border-color:rgba(56,189,248,0.55);" onclick="focusRealmNode('farm_vip')">💎 Trại VIP</button>`,
    ].join('');

    const quickDockHtml = `<div class="wg-quick-dock" id="wg-quick-dock">${_buildQuickDockInner()}</div>`;

    root.innerHTML = `
      <div class="wg-viewport" id="wg-realm-viewport">
        <canvas id="world-vfx-canvas" class="wg-vfx-canvas"></canvas>
        <div class="wg-vignette"></div>

        <div class="wg-realm-plane" id="wg-realm-plane">
          ${islandNodesHtml}
          ${farmNodeHtml}
          ${vipFarmNodeHtml}
        </div>

        <div class="wg-hud-top">
          <div class="wg-hud-left">
            <div class="wg-island-strip">${jumpChips}</div>
          </div>
          <div class="wg-hud-actions">
            ${WORLD_DATA.storage_dragons > 0
              ? `<button class="wg-cta-glass" onclick="autoPlacePortalDragons(this)">Xếp ${WORLD_DATA.storage_dragons} Rồng</button>`
              : ''}
            <button class="wg-cta-collect" onclick="collectAllPortalHub(this)">Thu Hoạch Tất Cả</button>
          </div>
        </div>

        <div class="wg-hud-bottom">
          <div class="wg-status-pill">
            <strong>🗺️ Lãnh Địa Chung (${WORLD_DATA.islands.length}/5 Đảo)</strong>
            <span>Kéo thả để di chuyển • Cuộn/Chụm để thu phóng</span>
          </div>
          <div class="wg-zoom-controls">
            <button type="button" class="wg-zoom-btn" onclick="zoomRealmBy(0.82)" title="Thu nhỏ">➖</button>
            <span class="wg-zoom-readout" id="wg-zoom-readout">${Math.round(REALM_CAM.zoom * 100)}%</span>
            <button type="button" class="wg-zoom-btn" onclick="zoomRealmBy(1.22)" title="Phóng to">➕</button>
            <button type="button" class="wg-zoom-btn" onclick="focusRealmNode('overview')" title="Xem Toàn Cảnh Lãnh Địa">🗺️ Toàn Cảnh</button>
          </div>
        </div>
      </div>
      ${quickDockHtml}`;

    _bindRealmInteractions();
    requestAnimationFrame(() => {
      const vp = document.getElementById('wg-realm-viewport');
      if (vp && !REALM_CAM.initialized) {
        REALM_CAM.initialized = true;
        REALM_CAM.focusedId = 'island_1';
        const vpW = vp.clientWidth || 1000;
        const vpH = vp.clientHeight || 600;
        const { cx, cy } = _nodeCenter('island_1');
        const startZoom = Math.max(0.45, Math.min(0.92, Math.min((vpW - 48) / NODE_W, (vpH - 92) / NODE_H)));
        _focusPoint(cx, cy, startZoom, false);
      } else {
        _applyRealmTransform(false);
      }
      _mountRealmSkyCanvas();
    });
  }

  window.getRealmCameraState = function () {
    return { ...REALM_CAM };
  };

  function _buildQuickDockInner() {
    if (!WORLD_DATA) return '';
    const fs = WORLD_DATA.farms_summary;
    const vf = WORLD_DATA.vip_farm || { unlocked: false };
    const allNormalFarms = (WORLD_DATA.farms || []).filter(f => f.slot_index <= 6);
    const nEmpty = allNormalFarms.filter(f => f.state === 'EMPTY').length;
    const vFarms = (WORLD_DATA.farms || []).filter(f => f.slot_index >= 7);
    const vEmpty = vFarms.filter(f => f.state === 'EMPTY').length;
    const preferVip = (REALM_CAM.focusedId === 'farm_vip' || ACTIVE_FARM_GARDEN === 'vip') && vf.unlocked && vEmpty > 0;
    const useVip = preferVip || (nEmpty === 0 && vf.unlocked && vEmpty > 0);
    const activeEmpty = useVip ? vEmpty : nEmpty;
    const activeGarden = useVip ? 'vip' : 'normal';
    const quickPlantBtns = activeEmpty > 0
      ? WORLD_DATA.crops.map(c =>
          `<button class="btn-rpg ${useVip ? 'hab' : 'feed'}" onclick="plantPortalCrop('${esc(c.key)}', null, this, '${activeGarden}')">${useVip ? '💎' : '🌾'} ${esc(c.name_vi.split(' (')[0])} (${fmtCompact(c.cost_gold * activeEmpty)})</button>`
        ).join('')
      : '';
    const gardenToggleBtn = (vf.unlocked && nEmpty > 0 && vEmpty > 0)
      ? `<button type="button" class="btn-rpg" style="background:rgba(56,189,248,0.14);border-color:rgba(56,189,248,0.45);color:#bae6fd;" onclick="selectPortalFarmGarden('${useVip ? 'normal' : 'vip'}')">${useVip ? '🌾 Gieo Trại Thường' : '💎 Gieo Trại VIP'}</button>`
      : '';
    return `
      <div style="font-size:12px;color:#b6aec4;white-space:nowrap;">
        <strong style="color:#fef0c7;">Lãnh Địa:</strong>
        <b style="color:#f6d58e;">${fmtNum(WORLD_DATA.total_collectable_gold)} 🪙</b> •
        <b style="color:#6ee7b7;">${fs.ready} chín / ${fs.growing} mọc / ${fs.empty} trống</b> •
        Kho: <b style="color:#7dd3fc;">${WORLD_DATA.storage_dragons}</b>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
        ${quickPlantBtns}
        ${gardenToggleBtn}
        ${fs.ready > 0 ? `<button class="btn-sm" onclick="harvestPortalFarms(this)">Thu Hoạch ${fs.ready} Ô Chín</button>` : ''}
        ${fs.growing > 0 ? `<button class="btn-rpg empower" onclick="speedupPortalFarms(this)">Chín Tức Thì (${fs.total_speedup_gems} Gems)</button>` : ''}
      </div>`;
  }

  window.focusRealmNode = function (nodeId) {
    if (window.DragonAudio) DragonAudio.play('tab');
    const vp = document.getElementById('wg-realm-viewport');
    const vpW = (vp && vp.clientWidth) || 1000;
    const vpH = (vp && vp.clientHeight) || 600;
    REALM_CAM.focusedId = nodeId;
    if (nodeId === 'farm_vip') ACTIVE_FARM_GARDEN = 'vip';
    else if (nodeId === 'farm_normal') ACTIVE_FARM_GARDEN = 'normal';
    if (nodeId === 'overview') {
      _focusPoint(WORLD_W / 2, WORLD_H / 2, _overviewZoomForViewport(vpW, vpH), true);
    } else {
      const { cx, cy } = _nodeCenter(nodeId);
      const focusZoom = Math.max(0.45, Math.min(0.95, Math.min((vpW - 80) / NODE_W, (vpH - 110) / NODE_H)));
      _focusPoint(cx, cy, focusZoom, true);
    }
    document.querySelectorAll('.wg-isl-chip').forEach(btn => {
      btn.classList.toggle('active', (btn.getAttribute('onclick') || '').includes(`'${nodeId}'`));
    });
    document.querySelectorAll('.wg-realm-node').forEach(el => {
      el.classList.toggle('is-focused', el.id === `node-${nodeId}`);
    });
    const qd = document.getElementById('wg-quick-dock');
    if (qd) qd.innerHTML = _buildQuickDockInner();
  };

  window.zoomRealmBy = function (factor) {
    const vp = document.getElementById('wg-realm-viewport');
    if (!vp) return;
    const vpW = vp.clientWidth || 1000;
    const vpH = vp.clientHeight || 600;
    const vx = vpW / 2;
    const vy = vpH / 2;
    const oldZ = REALM_CAM.zoom;
    const newZ = Math.max(REALM_MIN_ZOOM, Math.min(REALM_MAX_ZOOM, oldZ * factor));
    const wx = (vx - REALM_CAM.x) / oldZ;
    const wy = (vy - REALM_CAM.y) / oldZ;
    REALM_CAM.zoom = newZ;
    REALM_CAM.x = vx - wx * newZ;
    REALM_CAM.y = vy - wy * newZ;
    _applyRealmTransform(true);
  };

  window.setWorldCamera = function (cam) {
    if (cam === 'farm') {
      focusRealmNode(ACTIVE_FARM_GARDEN === 'vip' ? 'farm_vip' : 'farm_normal');
    } else {
      focusRealmNode(`island_${ACTIVE_ISLAND_SLOT || 1}`);
    }
  };

  window.selectPortalFarmGarden = function (garden) {
    ACTIVE_FARM_GARDEN = garden === 'vip' ? 'vip' : 'normal';
    focusRealmNode(ACTIVE_FARM_GARDEN === 'vip' ? 'farm_vip' : 'farm_normal');
  };

  window.unlockPortalVipFarm = async function (btn) {
    const cost = WORLD_DATA?.vip_farm?.cost_gems || 350;
    if (!confirm(`Mở khóa vĩnh viễn Nông Trại Pha Lê VIP với ${cost} Gems? (+6 luống pha lê, tốc độ tăng trưởng cây trồng nhanh hơn 25%!)`)) return;
    const res = await apiJson('/api/portal/me/farm/unlock_vip', { method: 'POST' });
    if (!res.ok) { if (window.DragonAudio) DragonAudio.play('error'); toast(res.error || 'Chưa đủ Gems để mở Nông Trại Pha Lê VIP!', false); return; }
    if (window.DragonAudio) DragonAudio.play('ascend');
    if (window.DragonFX) {
      DragonFX.burst(btn, '#38bdf8', 32);
      DragonFX.floatText(btn, '💎 MỞ NÔNG TRẠI PHA LÊ VIP!', '#7dd3fc');
    }
    toast(res.message, true);
    ACTIVE_FARM_GARDEN = 'vip';
    await Promise.all([loadPortalWorld(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
    focusRealmNode('farm_vip');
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

  window.openPlantCropModal = function (slotIndex, isVipGarden = false) {
    if (!WORLD_DATA) return;
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    const localNo = isVipGarden ? slotIndex - 6 : slotIndex;
    body.style.gridTemplateColumns = '1fr';
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <h2 style="font-family:var(--font-display);color:#fef0c7;margin-bottom:6px;">${isVipGarden ? `💎 Gieo Hạt Luống Pha Lê VIP #${localNo} (Nhanh +25%)` : `Gieo Hạt Giống — Luống #${localNo}`}</h2>
        <p style="color:#b6aec4;font-size:13px;margin-bottom:14px;">Chọn loại Trái Cây Rồng để gieo vào luống đất này:</p>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:10px;">
          ${WORLD_DATA.crops.map(c => `
            <button class="btn-rpg" style="padding:12px;text-align:left;border-color:${isVipGarden ? 'rgba(56,189,248,0.45)' : 'rgba(52,211,153,0.35)'};" onclick="closeModal(); plantPortalCrop('${esc(c.key)}', ${slotIndex}, this, '${isVipGarden ? 'vip' : 'normal'}')">
              <div style="font-size:14px;font-weight:700;color:${isVipGarden ? '#7dd3fc' : '#6ee7b7'};margin-bottom:4px;">${esc(c.name_vi)}</div>
              <div style="font-size:12px;color:#f6d58e;">Giá gieo: <b>${fmtNum(c.cost_gold)} Vàng</b></div>
              <div style="font-size:11.5px;color:#b6aec4;">Thu hoạch: <b>+${fmtNum(c.yield_food)} Trái Cây</b>${isVipGarden ? ' • <b style="color:#38bdf8;">-25% giờ</b>' : ''}</div>
            </button>`).join('')}
        </div>
      </div>`;
    bg.classList.add('open');
  };

  window.openUnlockFarmModal = function (garden = 'normal') {
    if (!WORLD_DATA) return;
    const isVip = garden === 'vip';
    const nf = isVip ? WORLD_DATA.next_vip_farm : WORLD_DATA.next_farm;
    if (!nf) return;
    const bg = document.getElementById('d-modal');
    const body = document.getElementById('d-modal-body');
    if (!bg || !body) return;
    body.style.gridTemplateColumns = '1fr';
    body.innerHTML = `
      <button class="close-btn" onclick="closeModal()">✕</button>
      <div>
        <h2 style="font-family:var(--font-display);color:#fef0c7;margin-bottom:6px;">${isVip ? `💎 Mở Luống Pha Lê VIP #${nf.local_index}` : `Mở Khóa Luống Nông Trại #${nf.slot_index}`}</h2>
        <p style="color:#b6aec4;font-size:13px;margin-bottom:14px;">Mở thêm đất canh tác${isVip ? ' pha lê (tốc độ tăng trưởng nhanh hơn 25%!)' : ' để tăng sản lượng Trái Cây nuôi rồng mỗi ngày'}.</p>
        <div style="display:flex;gap:10px;flex-wrap:wrap;">
          <button class="btn-rpg empower" onclick="closeModal(); unlockPortalFarm('gold', this, '${garden}')">Mở bằng ${fmtNum(nf.cost_gold)} Vàng</button>
          <button class="btn-rpg hab" onclick="closeModal(); unlockPortalFarm('gems', this, '${garden}')">Mở bằng ${nf.cost_gems} Gems</button>
        </div>
      </div>`;
    bg.classList.add('open');
  };

  window.selectPortalIsland = function (slot) {
    ACTIVE_ISLAND_SLOT = Number(slot);
    focusRealmNode(`island_${ACTIVE_ISLAND_SLOT}`);
  };

  window.collectAllPortalHub = async function (btn) {
    const res = await apiJson('/api/portal/me/hub/collect', { method: 'POST' });
    if (!res.ok) { if (window.DragonAudio) DragonAudio.play('error'); toast(res.error || 'Thu hoạch thất bại', false); return; }
    if (window.DragonAudio) DragonAudio.play('coin');
    if (window.DragonFX) {
      DragonFX.burst(btn, '#fbbf24', 24);
      DragonFX.flyResource(btn, '#player-auth-bar .res-chip', '#fbbf24', 9);
      DragonFX.floatText(btn, '🪙 Thu Hoạch Thành Công!', '#fde047');
    }
    toast(res.message, true);
    await Promise.all([loadPortalWorld(), typeof loadMe === 'function' ? loadMe() : Promise.resolve()]);
  };

  window.collectPortalGoldOnly = async function (btn) {
    const res = await apiJson('/api/portal/me/island/collect_gold', { method: 'POST' });
    if (!res.ok) { if (window.DragonAudio) DragonAudio.play('error'); toast(res.error || 'Lỗi thu vàng', false); return; }
    if (window.DragonAudio) DragonAudio.play('coin');
    if (window.DragonFX) {
      DragonFX.burst(btn, '#fbbf24', 20);
      DragonFX.flyResource(btn, '#player-auth-bar .res-chip', '#fbbf24', 8);
    }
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
    focusRealmNode(`island_${ACTIVE_ISLAND_SLOT}`);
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

  window.plantPortalCrop = async function (crop_type, slot_index, btn, garden) {
    const res = await apiJson('/api/portal/me/farm/plant', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ crop_type, slot_index, garden: garden || ACTIVE_FARM_GARDEN }),
    });
    if (!res.ok) { if (window.DragonAudio) DragonAudio.play('error'); toast(res.error || 'Gieo hạt thất bại', false); return; }
    if (window.DragonAudio) DragonAudio.play('plant');
    if (window.DragonFX) {
      DragonFX.burst(btn, '#34d399', 18);
      DragonFX.floatText(btn, '🌱 Đã Gieo Hạt!', '#6ee7b7');
    }
    toast(res.message, true);
    await loadPortalWorld();
  };

  window.harvestPortalFarms = async function (btn) {
    const res = await apiJson('/api/portal/me/farm/harvest', { method: 'POST' });
    if (!res.ok) { if (window.DragonAudio) DragonAudio.play('error'); toast(res.error || 'Thu hoạch thất bại', false); return; }
    if (window.DragonAudio) DragonAudio.play('harvest');
    if (window.DragonFX) {
      DragonFX.burst(btn, '#34d399', 26);
      DragonFX.flyResource(btn, '#player-auth-bar .res-chip:nth-child(2)', '#34d399', 8);
      DragonFX.floatText(btn, '🍎 Thu Hoạch Trái Cây!', '#6ee7b7');
    }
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

  window.unlockPortalFarm = async function (currency, btn, garden) {
    const res = await apiJson('/api/portal/me/farm/unlock', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ currency, garden: garden || ACTIVE_FARM_GARDEN }),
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
                <div style="font-size:11.5px;color:#fde047;">Phí triệu hồi: <b>${fmtNum(s.cost_gold || 10000)} Vàng</b></div>
                <button class="btn-rpg ${s.can_summon ? 'empower' : ''}" style="width:100%;" ${s.can_summon ? '' : 'disabled'} onclick="summonPortalDragon('${esc(s.species_id)}', this)">
                  ${s.can_summon ? `Triệu Hồi • ${fmtCompact(s.cost_gold || 10000)} Vàng` : `Còn thiếu ${Math.max(0, s.cost_orbs - s.own_orbs - s.usable_joker)} Mảnh`}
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
      const empSub = emp.next_star === null ? 'Tối đa' : `${empHave}/${emp.orb_cost} mảnh • ${fmtCompact(emp.gold_cost || 0)}🪙`;

      const fc = d.feed_costs;
      const lcap = Number(d.level_cap || 40);
      const isAtCap = d.level >= lcap;
      const canLimitBreak = isAtCap && lcap < DRAGONS_FULL.max_level;
      const rp = d.rank_progress || {};
      const rankPill = d.rank && d.rank.code !== 'UNRANKED'
        ? (window.DRCrest ? window.DRCrest.renderBadge(d.rank, { short: true, size: 15 }) : `<span class="hub-chip" style="padding:2px 7px;font-size:10px;">${esc(d.rank.short_label)}</span>`)
        : '';
      const ascendPing = rp.ascension_ready
        ? `<button type="button" class="rank-ascend-ping" title="Đủ chiến tích để Đột Phá lên ${esc(rp.ascension_target_name || '')}!" onclick="openDragonArmoryModal('${esc(d.dragon_uid)}', 'overview')">⚡ Đột Phá</button>`
        : '';
      const perkPills = (d.perks || []).map(pk =>
        `<span class="hub-chip" style="padding:2px 7px;font-size:10px;border-color:rgba(229,184,92,0.45);">Ngọc Lv.${pk.perk_level}</span>`
      ).join('');
      const feedBtnsHtml = canLimitBreak
        ? `<button class="dc-btn-up empower-ready" style="grid-column:span 2;" onclick="openDragonArmoryModal('${esc(d.dragon_uid)}', 'overview')">
             <span class="act-main">⚡ Đột Phá Lv.${lcap + 5}</span>
             <span class="act-cost">Mở trần Lv.${lcap} → ${lcap + 5}</span>
           </button>`
        : `<button class="dc-btn-up feed" ${isAtCap ? 'disabled' : ''} title="Tốn ${fmtNum(fc.plus_1)} Trái Cây" onclick="feedPortalDragon('${esc(d.dragon_uid)}', 1, this)">
             <span class="act-main">${isAtCap ? 'MAX' : '+1 Cấp'}</span>
             <span class="act-cost">${isAtCap ? 'Lv.' + lcap : fmtCompact(fc.plus_1)}</span>
           </button>
           <button class="dc-btn-up feed" ${isAtCap ? 'disabled' : ''} title="Tốn ${fmtNum(fc.plus_5)} Trái Cây" onclick="feedPortalDragon('${esc(d.dragon_uid)}', ${fc.plus_5_levels || 1}, this)">
             <span class="act-main">${isAtCap ? 'MAX' : `+${fc.plus_5_levels} Cấp`}</span>
             <span class="act-cost">${isAtCap ? 'Lv.' + lcap : fmtCompact(fc.plus_5)}</span>
           </button>`;
      const isFoil = ['E', 'L', 'M', 'H'].includes(d.rarity) || d.is_shiny;
      return `
        <div class="my-d-card rar-${esc(d.rarity)} ${isFoil ? 'holo-card' : ''} ${d.is_shiny ? 'is-shiny-card' : ''}" style="--rar-col:${esc(d.rarity_color)};">
          ${isFoil ? '<div class="holo-foil" aria-hidden="true"></div>' : ''}
          <div class="dc-stage" style="cursor:pointer;" title="Bấm để mở Dragon Power Studio (Rèn Huyết Mạch, Bậc Rank & Ngọc)" onclick="openDragonArmoryModal('${esc(d.dragon_uid)}', 'overview')">
            ${SVG.runeRing}
            <div class="dc-top-bar">
              <span class="dc-rar-tag">${esc(d.rarity)} · Lv.${d.level}${lcap > 40 ? '/' + lcap : ''}</span>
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
                ${rankPill}${ascendPing}${perkPills}
              </div>
              ${habBadge}
            </div>

            <div class="dc-stats-bar">
              <div class="dc-stat"><span class="dc-stat-lbl">${SVG.heart} HP</span><b>${fmtNum(d.stats.hp)}</b></div>
              <div class="dc-stat"><span class="dc-stat-lbl">${SVG.sword} ATK</span><b>${fmtNum(d.stats.atk)}</b></div>
              <div class="dc-stat"><span class="dc-stat-lbl">${SVG.coin} /Phút</span><b>+${fmtNum(d.gold_per_min)}</b></div>
            </div>

            <div class="dc-primary-actions">
              ${feedBtnsHtml}
              <button class="dc-btn-up ${emp.can_empower ? 'empower-ready' : 'empower-wait'}" ${emp.can_empower ? '' : 'disabled'} onclick="empowerPortalDragon('${esc(d.dragon_uid)}', this)">
                <span class="act-main">${empMain}</span>
                <span class="act-cost">${empSub}</span>
              </button>
            </div>

            <div class="dc-util-strip">
              <button class="dc-util-btn" onclick="openDragonArmoryModal('${esc(d.dragon_uid)}', 'tempering')">🔥<span>Huyết Mạch</span></button>
              <button class="dc-util-btn" onclick="openDragonArmoryModal('${esc(d.dragon_uid)}', 'overview')">${SVG.spark}<span>Bậc &amp; Ngọc</span></button>
              <button class="dc-util-btn" onclick="openDragonHabitatModal('${esc(d.dragon_uid)}')">${SVG.home}<span>Chuồng</span></button>
              <button class="dc-util-btn danger" title="Phân rã nhận +${d.recall_orbs} Mảnh (Phí ${fmtNum(d.recall_cost_gold || 5000)} Vàng)" onclick="recallPortalDragon('${esc(d.dragon_uid)}', this)">${SVG.recall}<span>Phân Rã</span></button>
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
    const goldCost = dObj ? (dObj.recall_cost_gold || 5000) : 5000;
    if (!confirm(`⚠️ Xác nhận PHÂN RÃ ${dName} (tốn ${fmtNum(goldCost)} Vàng) để nhận +${orbs} Mảnh Rồng?\nCon rồng này sẽ biến mất vĩnh viễn!`)) return;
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
