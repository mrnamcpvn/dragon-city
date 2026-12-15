from __future__ import annotations

import asyncio
import io
import time
from typing import TYPE_CHECKING, Awaitable, Callable

import discord

from bot.engine.harvest_guard import (
    check_and_record_harvest_action,
    verify_harvest_captcha,
)
from bot.renderer.kinetic_captcha import generate_kinetic_captcha_gif

if TYPE_CHECKING:
    from bot.main import DragonRealmBot


class HarvestCaptchaModal(discord.ui.Modal, title="🛡️ Xác Minh Chống Auto Thu Hoạch"):
    code_input = discord.ui.TextInput(
        label="Đáp án khung thử thách trên ảnh",
        placeholder="Đọc kỹ hướng dẫn trong ảnh (không phân biệt hoa/thường)...",
        required=True,
        min_length=1,
        max_length=12,
    )

    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        prompt_view: "HarvestCaptchaPromptView",
        on_verified: Callable[[], Awaitable[str]],
    ) -> None:
        super().__init__()
        self.bot = bot
        self.owner_id = owner_id
        self.prompt_view = prompt_view
        self.on_verified = on_verified

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        res = await verify_harvest_captcha(
            self.bot.db,
            self.owner_id,
            self.code_input.value,
            username=interaction.user.display_name,
        )
        if res["status"] != "PASS":
            await interaction.followup.send(res["message"], ephemeral=True)
            return

        self.prompt_view.disable_all()
        try:
            action_msg = await self.on_verified()
            await interaction.followup.send(
                f"✅ **Xác minh thành công!**\n{action_msg}",
                ephemeral=True,
            )
        except Exception as exc:
            await interaction.followup.send(f"✅ Đã xác minh xong nhưng có lỗi thao tác: {exc}", ephemeral=True)


class HarvestCaptchaPromptView(discord.ui.View):
    def __init__(
        self,
        bot: "DragonRealmBot",
        owner_id: int,
        on_verified: Callable[[], Awaitable[str]],
    ) -> None:
        super().__init__(timeout=180.0)
        self.bot = bot
        self.owner_id = owner_id
        self.on_verified = on_verified
        self._completed = False

    def disable_all(self) -> None:
        self._completed = True
        for child in self.children:
            child.disabled = True

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Mã xác minh này thuộc về người chơi khác.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Nhập Mã Xác Minh", emoji="🔐", style=discord.ButtonStyle.primary)
    async def btn_open_modal(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self._completed:
            await interaction.response.send_message("✅ Phiên xác minh này đã hoàn tất rồi.", ephemeral=True)
            return
        await interaction.response.send_modal(
            HarvestCaptchaModal(self.bot, self.owner_id, self, self.on_verified)
        )


async def guard_harvest_interaction(
    bot: "DragonRealmBot",
    interaction: discord.Interaction,
    *,
    owner_id: int,
    action: str,
    view_created_ms: int | None,
    on_verified: Callable[[], Awaitable[str]],
) -> bool:
    """
    Run behavioral anti-bot gate BEFORE deferring the Discord interaction.
    Returns True when allowed to proceed immediately, False when blocked or prompting CAPTCHA.
    """
    res = await check_and_record_harvest_action(
        bot.db,
        owner_id,
        action=action,
        username=interaction.user.display_name,
        source="discord",
        view_created_ms=view_created_ms,
        now_ms=int(time.time() * 1000),
    )
    if res["status"] == "ALLOW":
        return True

    if res["status"] == "LOCKED_OUT":
        await interaction.response.send_message(res["message"], ephemeral=True)
        return False

    ch = res["challenge"]
    if ch.get("kind") == "KINETIC_GIF":
        gif_bytes = await asyncio.to_thread(generate_kinetic_captcha_gif, str(ch["answer"]), str(ch["mode"]))
        captcha_file = discord.File(io.BytesIO(gif_bytes), filename="harvest_captcha.gif")
        prompt_text = str(ch.get("prompt") or "Xem ảnh GIF động bên dưới và nhập 4 ký tự xác minh:")
    else:
        png_bytes = bot.renderer.render_antibot_challenge_png(ch)
        captcha_file = discord.File(io.BytesIO(png_bytes), filename="harvest_captcha.png")
        prompt_text = "Hãy xem ảnh thử thách bên dưới và bấm **🔐 Nhập Mã Xác Minh** để tiếp tục:"

    prompt_view = HarvestCaptchaPromptView(bot, owner_id, on_verified=on_verified)
    await interaction.response.send_message(
        content=(
            "🛡️ **Xác Minh Chống Auto Thu Hoạch**\n"
            "Hệ thống phát hiện thao tác thu hoạch bất thường hoặc đến kỳ kiểm tra định kỳ.\n"
            f"{prompt_text}"
        ),
        file=captcha_file,
        view=prompt_view,
        ephemeral=True,
    )
    return False
