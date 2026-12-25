import asyncio

import logging

import os

import re

import sqlite3

from datetime import datetime, timezone

from pathlib import Path

from telegram import Bot

from telethon import TelegramClient, events

from telethon.sessions import StringSession

logging.basicConfig(

    level=logging.INFO,

    format="%(asctime)s %(levelname)s: %(message)s",

)

logger = logging.getLogger("secret-code-radar")

PROMO_KEYWORD = re.compile(

    r"promo(?:tional)?[\s_-]*code|promo|промокод|промо[\s_-]*код|код|code",

    re.IGNORECASE,

)

CODE_CANDIDATE = re.compile(

    r"(?<!\w)([A-Z0-9][A-Z0-9_-]{4,23})(?!\w)",

    re.IGNORECASE,

)

def required_env(name):

    value = os.getenv(name, "").strip()

    if not value:

        raise RuntimeError(f"Missing setting: {name}")

    return value

def extract_codes(text):

    found = set()

    for line in text.splitlines():

        for keyword in PROMO_KEYWORD.finditer(line):

            nearby = line[keyword.end():keyword.end() + 120]

            for candidate in CODE_CANDIDATE.findall(nearby):

                code = candidate.upper().strip("_-")

                if len(code) >= 5 and any(c.isdigit() for c in code):

                    found.add(code)

    return found

class CodeStore:

    def __init__(self, path):

        self.path = Path(path)

        self.path.parent.mkdir(parents=True, exist_ok=True)

        self.db = sqlite3.connect(self.path)

        self.db.execute("""

            CREATE TABLE IF NOT EXISTS promo_codes (

                code TEXT PRIMARY KEY,

                detected_at TEXT NOT NULL,

                source TEXT NOT NULL,

                notified INTEGER DEFAULT 0

            )

        """)

        self.db.commit()

    def add(self, code, source):

        cur = self.db.execute(

            "INSERT OR IGNORE INTO promo_codes "

            "(code, detected_at, source) VALUES (?, ?, ?)",

            (code, datetime.now(timezone.utc).isoformat(), source),

        )

        self.db.commit()

        return cur.rowcount == 1

    def pending(self):

        return self.db.execute(

            "SELECT code, source FROM promo_codes "

            "WHERE notified=0 ORDER BY detected_at"

        ).fetchall()

    def mark_sent(self, code):

        self.db.execute(

            "UPDATE promo_codes SET notified=1 WHERE code=?",

            (code,),

        )

        self.db.commit()

async def main():

    token = required_env("TELEGRAM_BOT_TOKEN")

    chat_id = required_env("TELEGRAM_CHAT_ID")

    api_id = int(required_env("TELEGRAM_API_ID"))

    api_hash = required_env("TELEGRAM_API_HASH")

    session = required_env("TELETHON_SESSION")

    channels = [

        x.strip()

        for x in required_env("TELEGRAM_CHANNELS").split(",")

        if x.strip()

    ]

    store = CodeStore(os.getenv("DATABASE_PATH", "data/codes.sqlite3"))

    bot = Bot(token=token)

    client = TelegramClient(

        StringSession(session), api_id, api_hash

    )

    lock = asyncio.Lock()

    async def send_code(code, source):

        await bot.send_message(

            chat_id=chat_id,

            text=(

                "🚨 YANGI STANDOFF 2 SECRET CODE!\n\n"

                f"🎁 CODE: {code}\n"

                f"📢 Kanal: {source}\n\n"

                "Kodning amal qilishini tekshiring."

            ),

        )

        store.mark_sent(code)

        logger.info("Sent: %s", code)

    async def retry_pending():

        for code, source in store.pending():

            await send_code(code, source)

    @client.on(events.NewMessage(chats=channels))

    async def handler(event):

        codes = extract_codes(event.raw_text or "")

        if not codes:

            return

        chat = await event.get_chat()

        source = (

            "@" + chat.username

            if getattr(chat, "username", None)

            else str(chat.id)

        )

        async with lock:

            await retry_pending()

            for code in sorted(codes):

                if store.add(code, source):

                    await send_code(code, source)

    try:

        delay = 5

        while True:

            try:

                if not client.is_connected():

                    await client.connect()

                if not await client.is_user_authorized():

                    raise RuntimeError("Telethon session authorization required")

                for channel in channels:

                    await client.get_entity(channel)

                async with bot:

                    logger.info(

                        "RADAR ishlayapti. Kanallar: %s",

                        channels,

                    )

                    await retry_pending()

                    await client.run_until_disconnected()

            except asyncio.CancelledError:

                raise

            except Exception:

                logger.exception("Xatolik. Qayta ulanmoqda...")

            await asyncio.sleep(delay)

            delay = min(delay * 2, 300)

    finally:

        await client.disconnect()

        store.db.close()

if __name__ == "__main__":

    asyncio.run(main())
