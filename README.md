# 🐉 Dragon Realm — Discord Bot & Web Portal

Bot game **Nuôi, Lai Tạo, Tiến Hóa, Săn Rồng Lạc & Đấu Trường Rồng 3v3** trên Discord (Discord-First 80% bằng ảnh PNG render HD + Web Portal & Admin 20% trên FastAPI), thiết kế cân bằng chống bão hòa lực chiến cho cộng đồng ~13 người chơi.

## Tính Năng Hoàn Thiện (M0 → M4)
- **Trọn bộ 120 Loài Rồng (4 Giai Đoạn `56 + 22 + 22 + 20`)**: Đủ 10 Nguyên tố đối xứng (mỗi hệ khắc 2, yếu 2), 40 chiêu chuẩn + 53 chiêu độc quyền + 12 dòng Nội tại thực thi thật (`Titan`, `Vampire`, `Karma`, `Ascended`, `Corrupted`, `Redemption`, `Legendary`, `Heroic`, `VIP Heroic`).
- **Vòng Lặp Cốt Lõi (`/dao`, `/nongtrai`, `/rong`, `/renluyen`, `/muarong`, `/lai`, `/aptrung`)**: Đảo bay 2.5D thu vàng theo timestamp (bền vững khi restart), Trang trại 4 gói Food, Tiến hóa lột xác `Lv10 / Lv25` có ảnh splash, Trung Tâm Rèn Luyện Kỹ Năng kiểu Dragon City (đổi skill theo hệ & rèn tăng cấp `Lv.1→Lv.5`, +10% Power/cấp), Hang Lai ẩn kết quả + Pity 10 + Shiny 1/64.
- **Săn Rồng Lạc, Đấu Trường 3v3 & PvE Co-op (`/ronglac`, `/arena`, `/doihinh`, `/dau`, `/phoban`, `/boss`, `/trom`)**: Bóng đen chống bot + khóa SQLite `BEGIN IMMEDIATE`, tự xây Đội Hình 3v3 từ Slot 1→3 (áp dụng cả Công & Thủ PvP, hỗ trợ hoán đổi slot & Auto Xếp Hợp Luật 1 click), 8 Luật Arena xoay vòng hàng tuần, Phó Bản Vượt Ải Tuần (3 Tháp × 6 Ải săn Mảnh/Food/Gold/Đá Bảo Toàn), Boss Thế Giới Co-op 13 người (HP chung + thưởng Last Hit & Top 1 MVP), và Trộm Trái Cây Trang Trại kèm Khiên Bảo Vệ & Rồng Canh Giữ.
- **Xã Hội, Đua Top, Thám Hiểm & Donate (`/manh`, `/phanra`, `/nangsao`, `/trieuhoi`, `/trade`, `/thamhiem`, `/tracuu`, `/duarong`, `/shop`)**: Phân rã lấy Mảnh Orbs, Nâng Sao `0★→5★`, Chợ Giao Dịch 13 người (mua bán Rồng & Trái Cây bằng Vàng/Gem + đổi Mảnh), Thám Hiểm Kho Rồng 4h/8h/12h, Tra Cứu Bách Khoa & Công Thức Lai, Heroic Race 5 Vòng × 4 Chặng kèm ảnh đường đua, Rương Mythic Pity 10 & Pháo Hoa Đảo Party Buff.
- **Web Visual Portal & Web Admin (FastAPI)**:
  - Portal (`/`, `/portal`): Dragon Book 120 loài có lọc & xem 3 giai đoạn + Shiny, Sân khấu mở Rương Gacha animation, Bảng đua Heroic Race & Chợ Trade live.
  - Admin (`/admin`): Duyệt cộng Gems (có `bill_ref` chống duyệt trùng), cấp Rồng/Orbs, mở & chốt sổ Heroic Race, xem sổ cái `currency_ledger`.

## Cài Đặt & Chạy Nhanh

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env   # Cấu hình DISCORD_TOKEN, DISCORD_GUILD_ID, WEB_ADMIN_PASSWORD
```

### Khởi chạy Discord Bot & Web Portal/Admin
```powershell
# Terminal 1: Discord Bot
.\.venv\Scripts\python.exe -m bot.main

# Terminal 2: Web Portal (http://127.0.0.1:8088/) & Web Admin (/admin)
.\.venv\Scripts\uvicorn.exe web.app:app --host 127.0.0.1 --port 8088
```

### Quy Trình Nạp Ảnh AI `1×3 Evolution Sheet`
1. Xem toàn bộ prompt chuẩn Semi-3D Stylized Fantasy tại `assets/manifests/phase4_prompts.json`.
2. Đặt file ảnh sheet 1×3 (`Baby | Warrior | Lord`) vào `assets/raw_sheets/<id>_<slug>.png` (hoặc `.jpg`).
3. Chạy xử lý tách 3 giai đoạn + xóa nền + tạo silhouette tự động:
```powershell
.\.venv\Scripts\python.exe scripts\process_assets.py --phase 4
.\.venv\Scripts\python.exe scripts\build_qa_gallery.py
```
4. Mở `assets/qa_gallery.html` bằng trình duyệt để duyệt trực quan toàn bộ 120 loài.

## Kiểm Thử Tự Động
```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe scripts\verify_web_portal_e2e.py
```
