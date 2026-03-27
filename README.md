# Bot Log Work

Telegram bot that asks what you're doing every 15 minutes and logs it to Notion.

## How it works

- Every 15 minutes (at :00, :15, :30, :45), the bot sends: **"Bạn sẽ làm gì trong 15 phút tới?"**
- Your reply is logged to a Notion database (Time + Activity)
- If you don't reply, it still logs the time with empty activity
- At 00:05 daily, the bot sends total activity count, updates a daily summary database, and clears the log

## Setup

1. Create a Telegram bot via [@BotFather](https://t.me/BotFather)
2. Create a [Notion integration](https://www.notion.so/my-integrations) and connect it to your pages
3. Copy `.env.example` to `.env` and fill in your credentials:

```bash
cp .env.example .env
```

4. Install dependencies and run:

```bash
pip install -r requirements.txt
python bot.py
```

## Notion databases

### Log Work database
Columns: `Time` (title), `Activity` (rich_text), `Status`, `Note`, `Property`

### Daily Summary database
Columns: `Name` (title), `num` (number), `Date` (date)

## Environment variables

| Variable | Description |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Bot token from @BotFather |
| `TELEGRAM_CHAT_ID` | Your Telegram user ID (get from @userinfobot) |
| `NOTION_API_KEY` | Notion integration secret |
| `NOTION_PAGE_ID` | Log Work database ID |
