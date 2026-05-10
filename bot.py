import os
import asyncio
import logging
import time
from datetime import datetime, timezone, timedelta

from dotenv import load_dotenv
from telegram import Update, Bot
from telegram.ext import (
    Application,
    MessageHandler,
    ContextTypes,
    filters,
)
from notion_client import Client

load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
NOTION_API_KEY = os.getenv("NOTION_API_KEY")
NOTION_PAGE_ID = os.getenv("NOTION_PAGE_ID", "052f69293a244e48b57eb06eba48b38c")
CHAT_ID = int(os.getenv("TELEGRAM_CHAT_ID"))
NOTION_DAILY_DB = "3304aab593b2809ea6f2f39cf357e067"

VN_TZ = timezone(timedelta(hours=7))
INTERVAL_MINUTES = 15
QUESTION = "Bạn sẽ làm gì trong 15 phút tới?"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

notion = Client(auth=NOTION_API_KEY, timeout_ms=60_000)


def _notion_call(fn, *args, retries=3, **kwargs):
    """Call a Notion SDK function with exponential-backoff retry on transient errors."""
    for attempt in range(retries):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            status = getattr(e, "status", None) or getattr(e, "code", None)
            # Don't retry auth/not-found errors
            if status in (400, 401, 403, 404):
                raise
            if attempt == retries - 1:
                raise
            wait = 2 ** attempt  # 1s, 2s, 4s
            logger.warning("Notion call failed (attempt %d/%d), retrying in %ds: %s", attempt + 1, retries, wait, e)
            time.sleep(wait)

# State
last_answer: str | None = None
last_ask_time: datetime | None = None


def get_vn_now() -> datetime:
    return datetime.now(VN_TZ)


def seconds_until_next_interval() -> float:
    """Calculate seconds until the next :00, :15, :30, or :45."""
    now = get_vn_now()
    minute = now.minute
    next_quarter = ((minute // 15) + 1) * 15
    target = now.replace(second=0, microsecond=0) + timedelta(minutes=next_quarter - minute)
    return (target - now).total_seconds()


def get_all_entries() -> list[dict]:
    """Fetch all rows from the Notion database."""
    entries = []
    result = _notion_call(notion.databases.query, database_id=NOTION_PAGE_ID)
    entries.extend(result["results"])
    while result.get("has_more"):
        result = _notion_call(notion.databases.query, database_id=NOTION_PAGE_ID, start_cursor=result["next_cursor"])
        entries.extend(result["results"])
    return entries


def daily_summary_and_clear() -> str:
    """Build summary of non-null activities, then delete all rows. Returns summary text."""
    entries = get_all_entries()

    # Count non-null activities
    count = 0
    for page in entries:
        activity_val = page["properties"]["Activity"]["rich_text"]
        if activity_val and activity_val[0]["plain_text"]:
            count += 1

    summary = f"Hôm nay bạn đã hoàn thành {count} hoạt động."

    # Update daily database with the count
    yesterday = get_vn_now() - timedelta(days=1)
    today_str = yesterday.strftime("%Y-%m-%d")
    try:
        # Find today's row
        query = _notion_call(notion.databases.query, database_id=NOTION_DAILY_DB, filter={"property": "Date", "date": {"equals": today_str}})
        props = {
            "Name": {"title": [{"text": {"content": str(count)}}]},
            "num": {"number": count},
        }
        if query["results"]:
            _notion_call(notion.pages.update, page_id=query["results"][0]["id"], properties=props)
        else:
            props["Date"] = {"date": {"start": today_str}}
            _notion_call(notion.pages.create, parent={"database_id": NOTION_DAILY_DB}, properties=props)
    except Exception as e:
        logger.error("Failed to update daily DB: %s", e)

    # Delete all rows
    for page in entries:
        _notion_call(notion.pages.update, page_id=page["id"], archived=True)

    return summary


def log_to_notion(time_str: str, activity: str) -> None:
    """Create a new row in the Notion database with Time and Activity."""
    _notion_call(
        notion.pages.create,
        parent={"database_id": NOTION_PAGE_ID},
        properties={
            "Time": {"title": [{"text": {"content": time_str}}]},
            "Activity": {"rich_text": [{"text": {"content": activity}}]},
        },
    )
    logger.info("Logged to Notion: %s — %s", time_str, activity)


async def ask_question(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Called every 15 minutes at :00/:15/:30/:45 — log previous answer, then ask."""
    global last_answer, last_ask_time

    now = get_vn_now()

    # Log to Notion (with or without activity)
    if last_ask_time:
        time_str = last_ask_time.strftime("%H:%M")
        try:
            log_to_notion(time_str, last_answer or "")
        except Exception as e:
            logger.error("Failed to log to Notion: %s", e)
            await context.bot.send_message(chat_id=CHAT_ID, text=f"⚠️ Lỗi ghi Notion: {e}")

    # Reset and ask
    last_answer = None
    last_ask_time = now
    await context.bot.send_message(chat_id=CHAT_ID, text=QUESTION)
    logger.info("Asked question at %s", now.strftime("%H:%M"))


async def handle_reply(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Store the user's reply as the activity for the current interval."""
    global last_answer

    if update.effective_chat.id != CHAT_ID:
        return

    last_answer = update.message.text


async def daily_reset(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Run at 00:15 — send summary and clear all rows."""
    try:
        summary = await asyncio.to_thread(daily_summary_and_clear)
        await context.bot.send_message(chat_id=CHAT_ID, text=summary)
        logger.info("Daily summary sent and database cleared.")
    except Exception as e:
        logger.error("Failed daily reset: %s", e)
        await context.bot.send_message(chat_id=CHAT_ID, text=f"⚠️ Lỗi tổng kết: {e}")


async def schedule_first_job(app: Application) -> None:
    """Schedule the repeating question and the daily reset at 00:15."""
    wait = seconds_until_next_interval()
    now = get_vn_now()
    next_time = now + timedelta(seconds=wait)
    logger.info(
        "Now: %s — first question at %s (in %.0f seconds)",
        now.strftime("%H:%M:%S"),
        next_time.strftime("%H:%M"),
        wait,
    )

    # Schedule: first fires after `wait` seconds, then every 15 min
    app.job_queue.run_repeating(
        ask_question,
        interval=INTERVAL_MINUTES * 60,
        first=wait,
        chat_id=CHAT_ID,
        name="ask_loop",
    )

    # Schedule daily reset at 00:15 VN time
    from datetime import time as dt_time
    app.job_queue.run_daily(
        daily_reset,
        time=dt_time(hour=0, minute=5, tzinfo=VN_TZ),
        chat_id=CHAT_ID,
        name="daily_reset",
    )


def main() -> None:
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_reply))

    # Schedule the aligned repeating job after app starts
    app.post_init = schedule_first_job

    logger.info("Bot is running... Chat ID: %s", CHAT_ID)
    app.run_polling()


if __name__ == "__main__":
    main()
