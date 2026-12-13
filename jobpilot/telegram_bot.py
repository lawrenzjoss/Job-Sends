"""Telegram approval bot: sends each job with Approve / Skip / Edit later buttons and reads your taps.

Taps are processed by `python -m jobpilot bot` (and at the start of every run-all), using
getUpdates polling. Only button presses from TELEGRAM_CHAT_ID are accepted.
"""
from __future__ import annotations

import asyncio
import time

from loguru import logger
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update

from . import db
from .approval import decide, job_files, summary_text
from .context import Context
from .models import Job, JobStatus

OFFSET_KEY = "telegram_update_offset"
ACTIONS = {"ap": "approve", "rj": "reject", "lt": "later"}
LABELS = {"approve": "Approved", "reject": "Skipped", "later": "Kept for later"}
MAX_MESSAGE = 4000


def keyboard(job_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("Approve", callback_data=f"ap:{job_id}"),
        InlineKeyboardButton("Skip", callback_data=f"rj:{job_id}"),
        InlineKeyboardButton("Edit later", callback_data=f"lt:{job_id}"),
    ]])


def parse_callback(data: str) -> tuple[str, int] | None:
    try:
        action, job_id = data.split(":", 1)
        return ACTIONS[action], int(job_id)
    except (ValueError, KeyError):
        return None


async def _send_jobs(ctx: Context, jobs: list[Job]) -> None:
    env = ctx.settings.env
    async with Bot(env.telegram_bot_token) as bot:
        for job in jobs:
            row = db.get_job_row(ctx.conn, job.id) or {}
            text = summary_text(ctx, job, row)[:MAX_MESSAGE]
            markup = keyboard(job.id) if job.status == JobStatus.PENDING_APPROVAL else None
            await bot.send_message(env.telegram_chat_id, text, reply_markup=markup,
                                   disable_web_page_preview=True)
            for f in job_files(job):
                with f.open("rb") as fh:
                    await bot.send_document(env.telegram_chat_id, document=fh,
                                            filename=f"{job.id}_{f.name}")


def send_approval_requests(ctx: Context, jobs: list[Job]) -> None:
    asyncio.run(_send_jobs(ctx, jobs))


async def _handle_update(ctx: Context, bot: Bot, update: Update) -> None:
    allowed_chat = str(ctx.settings.env.telegram_chat_id)
    if update.message:
        chat_id = str(update.message.chat_id)
        if not allowed_chat:
            print(f"Message from chat id {chat_id}: put TELEGRAM_CHAT_ID={chat_id} in .env")
        elif chat_id == allowed_chat and (update.message.text or "").startswith("/pending"):
            pending = db.list_jobs(ctx.conn, statuses=[JobStatus.PENDING_APPROVAL])
            await bot.send_message(chat_id, "\n".join(f"#{j.id} {j.title} @ {j.company} ({j.fit_score})"
                                                      for j in pending) or "Nothing pending.")
        return
    query = update.callback_query
    if not query:
        return
    chat_id = str(query.message.chat_id) if query.message else ""
    if chat_id != allowed_chat:
        logger.warning("Ignoring button press from unknown chat {}", chat_id)
        await query.answer("Not allowed.")
        return
    parsed = parse_callback(query.data or "")
    if not parsed:
        await query.answer("Unknown action.")
        return
    decision, job_id = parsed
    ok = decide(ctx, job_id, decision, via="telegram")
    label = LABELS[decision] if ok else "No change (already decided?)"
    await query.answer(label)
    if ok and query.message:
        job = db.get_job(ctx.conn, job_id)
        await bot.edit_message_reply_markup(chat_id, query.message.message_id, reply_markup=None)
        await bot.send_message(chat_id, f"#{job_id}: {label} -> status {job.status.value}")


async def _listen(ctx: Context, minutes: float) -> int:
    handled = 0
    deadline = None if minutes < 0 else time.monotonic() + minutes * 60
    offset = int(db.kv_get(ctx.conn, OFFSET_KEY, "0") or 0)
    async with Bot(ctx.settings.env.telegram_bot_token) as bot:
        while True:
            remaining = 0 if deadline is None else max(0, deadline - time.monotonic())
            poll = 25 if (deadline is None or remaining > 25) else int(remaining)
            updates = await bot.get_updates(offset=offset or None, timeout=poll,
                                            allowed_updates=["callback_query", "message"])
            for update in updates:
                try:
                    await _handle_update(ctx, bot, update)
                    handled += 1
                except Exception as e:
                    logger.error("Telegram update {} failed: {}", update.update_id, e)
                offset = update.update_id + 1
                db.kv_set(ctx.conn, OFFSET_KEY, str(offset))
            if deadline is not None and time.monotonic() >= deadline and not updates:
                return handled


def run_listener(ctx: Context, minutes: float = 0) -> int:
    """Process button presses. minutes=0: handle what is waiting and exit; -1: run until Ctrl+C."""
    if not ctx.settings.env.telegram_bot_token:
        print("TELEGRAM_BOT_TOKEN is not set in .env; Telegram approval is off. Use `approve` or `review`.")
        return 0
    handled = asyncio.run(_listen(ctx, minutes))
    logger.info("Telegram: processed {} update(s)", handled)
    return handled
