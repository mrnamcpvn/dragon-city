# Dragon Realm 3D Models (.glb) — Webgame Only

Drop any `.glb` 3D model named by its 3-digit species ID into this folder, e.g.:
  - `056.glb`  (or `056_high_chronos.glb`) -> #056 Thiên Đế Thời Không (Heroic)
  - `053.glb`                              -> #053 Tinh Vân Thánh Long (Legendary)

The Web Portal automatically discovers all `.glb` files in this folder via `/api/portal/dragons`
and `/api/portal/models_3d`, rendering them in interactive 360° PBR 3D (with skeletal animation
autoplay if the `.glb` is rigged) inside Dragon Detail, Live Auction Spotlight, etc.
Discord bot assets remain 100% untouched.
