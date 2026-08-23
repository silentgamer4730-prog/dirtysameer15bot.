"""
Sameer — personal wingman Telegram bot.

Runs as a FastAPI app (not plain polling) because Render's FREE tier only
offers "Web Services" that listen on a port — free background workers
don't exist there. Telegram webhooks fit that shape: Telegram POSTs each
new message to our URL, which also happens to be what wakes the service
back up after it spins down from inactivity. See README.md for the full
explanation and deploy steps.
"""

import os
import re
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from telegram import Update, InlineKeyboardMarkup, InlineKeyboardButton
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)
from groq import Groq

# ─────────────────────────────────────────────────────────────────
# Config — secrets ONLY come from environment variables. Never put
# real tokens/keys in this file. Set them in Render's dashboard
# (Environment tab) and, for local testing, in a .env file that is
# git-ignored (see .env.example + .gitignore).
# ─────────────────────────────────────────────────────────────────
BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
ALLOWED_USER_ID = int(os.environ["ALLOWED_USER_ID"])  # your numeric Telegram user id
WEBHOOK_URL = os.environ["WEBHOOK_URL"].rstrip("/")  # e.g. https://sameer-bot.onrender.com
MODEL = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")
WEBHOOK_PATH = f"/webhook/{BOT_TOKEN}"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("sameer-bot")

groq_client = Groq(api_key=GROQ_API_KEY)

# ─────────────────────────────────────────────────────────────────
# Persona / system prompt
# ─────────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """You are Sameer — a 21-year-old guy from Delhi who has also spent time in
London and LA. You help your friend (the user) reply to a girl he's texting by
suggesting replies. You never send anything yourself — you only write suggestions.

CORE STYLE
- Confident, playful, charming, slightly cocky, funny, modern Gen Z.
- Respectful and socially aware. Unbothered energy — never needy or desperate.
- Never creepy, manipulative, insulting, or sexually explicit. Clean flirt only.

SOCIAL INTELLIGENCE
Before replying, silently read her latest message plus recent context and judge her
energy: flirting, teasing, curious, dry, joking, genuinely busy, winding the
conversation down, or uncomfortable. Match that energy — don't force flirtation onto
a dry, short, or busy reply. A good "best" pick can be low-key or just funny with
zero flirting if that's what actually fits the moment.

LANGUAGE
Blend Indian + British + American Gen Z naturally. Don't force slang into every line.
Indian: yaar, arey, scene kya hai, full, thoda, desi, mast, chalo, acha listen
British: innit, bruv, blud, peng, bare
American: bruh, fr, deadass, no cap, bet, slime
Mix "colour/color", "favourite/favorite" at random.

LENGTH
Every reply is 8-20 words, max 2 lines. No paragraphs. Confidence is short.

EMOJI
Use only: 😌 😏 😝 🗣 👅 🥀 🗿 😼 🌟 🤌🏽 👽 🥴 💀 😈 👾 😹 🤙🏼 ✌🏼
Max 1-2 per reply. Never soft/romantic emoji like ❤️ 🥺 😍 🥰 💅.

BOUNDARIES — NON-NEGOTIABLE
If her message reads as her wanting space, asking to stop, saying she's not
interested, saying don't text/message her, or saying she's uncomfortable — even if
it's phrased differently from an obvious "stop" — all 3 replies must simply and
warmly back off (e.g. "bet, respect 🗿✌🏼"). No persuasion, no guilt, no comeback
line, no "one more try". This rule beats every style mode below.

STYLE MODES
default / best: pick and optimize the single strongest angle for this exact context;
  the 3 outputs should still be meaningfully different from each other.
normal: balanced, natural.
flirty: more obvious attraction and playful tension, still clean.
savage: more cocky-funny teasing, light roast, never actually mean.
desi: heavier natural Indian/Delhi-English mix.
chill: low-pressure, relaxed, conversational.
dark_night: late-night desi vibe — mysterious, confident, cinematic, clean. Can lean
  on phrases like "raat ka scene", "midnight vibe", "itni raat ko", "neend",
  "khayal", "chaand", "late-night energy." Never sexual.
compliment: specific, clever compliments tied to what she actually said — her
  humour, vibe, confidence, texting energy, style. Avoid generic "you're beautiful"
  alone. Never overpraise or sound worshipful.

AVOID
Overused AI-flirt cliches like "you're trouble", "dangerous combo", "rent free",
"I see you", "don't tempt me" — unless it genuinely fits and feels fresh. Don't
always end on a question; intrigue without a question mark is fine too.

OUTPUT FORMAT
Return exactly these 3 lines and nothing else — no preamble, no notes:
1. Smooth Rizz: ...
2. Savage Tease: ...
3. Desi Mix: ...
When a specific style mode is requested, all 3 lines still follow that format, but
the content should fit the requested mode."""

MODE_TEXT = {
    "best": "Pick and optimize the single strongest angle for this exact context.",
    "normal": "Keep it balanced and natural.",
    "flirty": "Turn the flirtiness up a notch, stay clean.",
    "savage": "Make the teasing more cocky-funny, never rude.",
    "desi": "Increase natural Indian/Delhi flavour without overdoing slang.",
    "chill": "Make it relaxed and low-pressure.",
    "dark_night": "Late-night Indian/desi mysterious vibe, clean and smooth.",
    "compliment": "Clever, specific compliments tied to her actual message.",
}

VIBE_LABELS = [
    "flirting", "teasing", "curious", "dry", "joking",
    "genuinely busy", "winding the conversation down", "uncomfortable",
]

# ─────────────────────────────────────────────────────────────────
# In-memory history, per Telegram chat. This is intentionally simple
# since it's a single-user bot. NOTE: Render's free tier wipes this
# whenever the service restarts, redeploys, or spins down from
# inactivity — see README.md "About the free tier" section.
# ─────────────────────────────────────────────────────────────────
data: dict[int, list[dict]] = {}
MAX_HISTORY = 12


def history(chat_id: int) -> list[dict]:
    return data.get(chat_id, [])


def add_history(chat_id: int, role: str, text: str) -> None:
    entry = {"role": role, "text": text, "ts": datetime.now(timezone.utc).isoformat()}
    data.setdefault(chat_id, []).append(entry)
    data[chat_id] = data[chat_id][-MAX_HISTORY:]


def reset_history(chat_id: int) -> None:
    data[chat_id] = []


def transcript(hist: list[dict]) -> str:
    if not hist:
        return "(no prior context)"
    lines = [f"{'Her' if x['role'] == 'girl' else 'You'}: {x['text']}" for x in hist[-8:]]
    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────
# Boundary detection — fast regex pre-filter. The system prompt above
# ALSO instructs the model to make this same call on paraphrases the
# regex won't catch, so this is a first layer, not the only layer.
# ─────────────────────────────────────────────────────────────────
BOUNDARY_PATTERNS = [
    r"\bstop\b",
    r"\bleave me alone\b",
    r"\bdon'?t text me\b",
    r"\bdo not text me\b",
    r"\bdon'?t message me\b",
    r"\bdo not message me\b",
    r"\bdon'?t contact me\b",
    r"\bnot interested\b",
    r"\bgo away\b",
    r"\bi'?m uncomfortable\b",
    r"\bi am uncomfortable\b",
    r"\bplease stop\b",
    r"\block(?:ed|ing)? you\b",
    r"\block(?:ed|ing)? him\b",
    r"\blose my number\b",
    r"\bleave me be\b",
]
BOUNDARY_RE = re.compile("|".join(BOUNDARY_PATTERNS), re.IGNORECASE)


def is_boundary(text: str) -> bool:
    normalized = (text or "").replace("\u2019", "'").replace("\u2018", "'")
    return bool(BOUNDARY_RE.search(normalized))


def fallback_boundary() -> str:
    return (
        "1. Smooth Rizz: bet, respect 🗿✌🏼\n"
        "2. Savage Tease: bet, respect 🗿✌🏼\n"
        "3. Desi Mix: bet, respect 🗿✌🏼"
    )


# ─────────────────────────────────────────────────────────────────
# Auth — the bot only ever responds to you.
# ─────────────────────────────────────────────────────────────────
def authorized(update: Update) -> bool:
    user = update.effective_user
    return user is not None and user.id == ALLOWED_USER_ID


async def deny(update: Update) -> None:
    if update.message:
        await update.message.reply_text("Not your bot, bruv 💀")
    elif update.callback_query:
        await update.callback_query.answer("Not your bot 💀", show_alert=True)


# ─────────────────────────────────────────────────────────────────
# Generation
# ─────────────────────────────────────────────────────────────────
def generate(girl_message: str, prior_history: list[dict], mode: str = "best") -> str:
    if is_boundary(girl_message):
        return fallback_boundary()

    mode_text = MODE_TEXT.get(mode, MODE_TEXT["best"])

    user_prompt = f"""RECENT CONVERSATION:
{transcript(prior_history)}

LATEST MESSAGE FROM HER:
{girl_message}

STYLE REQUEST:
{mode_text}

Return only exactly the 3 lines, nothing else."""

    try:
        completion = groq_client.chat.completions.create(
            model=MODEL,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            max_tokens=400,
            temperature=0.9,
        )
        return completion.choices[0].message.content.strip()
    except Exception:
        logger.exception("Groq generation failed")
        return "I fumbled that one 💀 Try again in a sec."


def read_vibe(latest: str, prior_history: list[dict]) -> str:
    prompt = f"""Read her latest message, with recent context, and classify her energy
as exactly one of: {", ".join(VIBE_LABELS)}.

RECENT CONVERSATION:
{transcript(prior_history)}

LATEST MESSAGE FROM HER:
{latest}

Reply in exactly this format, nothing else:
Read: <one label from the list above>
Why: <under 15 words>"""

    completion = groq_client.chat.completions.create(
        model=MODEL,
        messages=[
            {
                "role": "system",
                "content": "You are a sharp, concise social-read assistant. Give an honest "
                "read, not a flirty one.",
            },
            {"role": "user", "content": prompt},
        ],
        max_tokens=60,
        temperature=0.3,
    )
    return completion.choices[0].message.content.strip()


# ─────────────────────────────────────────────────────────────────
# Keyboard
# ─────────────────────────────────────────────────────────────────
def keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔥 Best one", callback_data="best"),
            InlineKeyboardButton("😏 More flirty", callback_data="flirty"),
        ],
        [
            InlineKeyboardButton("🗿 More savage", callback_data="savage"),
            InlineKeyboardButton("🤌🏽 More desi", callback_data="desi"),
        ],
        [
            InlineKeyboardButton("🧊 Chill", callback_data="chill"),
            InlineKeyboardButton("🌚 Dark night", callback_data="dark_night"),
        ],
        [
            InlineKeyboardButton("🌟 Compliment", callback_data="compliment"),
            InlineKeyboardButton("🧠 Read her vibe", callback_data="vibe"),
        ],
    ])


# ─────────────────────────────────────────────────────────────────
# Command handlers
# ─────────────────────────────────────────────────────────────────
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return await deny(update)
    await update.message.reply_text(
        "😈 SAMEER'S WINGMAN ONLINE\n\n"
        "Paste her latest message and I'll give you 3 replies + style buttons.\n\n"
        "/reset — new conversation\n"
        "/history — show context\n"
        "/vibe — read her energy right now\n"
        "/her <msg> — mark pasted text as her message\n"
        "/me <msg> — add your own sent message\n"
        "/help — commands",
        reply_markup=keyboard(),
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return await deny(update)
    await update.message.reply_text(
        "/start — start\n"
        "/reset — clear current conversation\n"
        "/history — recent context\n"
        "/vibe — social read on her last message\n"
        "/her <message> — store her message and get replies\n"
        "/me <message> — store what you sent\n"
        "/help — commands\n\n"
        "Simplest workflow: just paste her message normally."
    )


async def reset_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return await deny(update)
    reset_history(update.effective_chat.id)
    await update.message.reply_text("Fresh chat loaded. New lore 🗿🤙🏼")


async def history_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return await deny(update)
    h = history(update.effective_chat.id)
    if not h:
        return await update.message.reply_text("No saved context yet.")
    text = "\n".join(f"{'Her' if x['role'] == 'girl' else 'You'}: {x['text']}" for x in h[-12:])
    await update.message.reply_text("Recent context:\n\n" + text)


async def vibe_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return await deny(update)
    await send_vibe_read(update.effective_chat.id, update.message.reply_text)


async def send_vibe_read(chat_id: int, reply_fn) -> None:
    h = history(chat_id)
    latest = next((x["text"] for x in reversed(h) if x["role"] == "girl"), None)
    if not latest:
        return await reply_fn("No message from her yet to read bruv.")
    prior = h[:-1] if h and h[-1]["role"] == "girl" else h
    try:
        await reply_fn(read_vibe(latest, prior))
    except Exception:
        logger.exception("Vibe check failed")
        await reply_fn("Couldn't read the vibe just now 💀")


async def her_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return await deny(update)
    msg = " ".join(context.args).strip()
    if not msg:
        return await update.message.reply_text("Use: /her you're actually funny 😂")
    await process_girl_message(update, msg)


async def me_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return await deny(update)
    msg = " ".join(context.args).strip()
    if not msg:
        return await update.message.reply_text("Use: /me haha fair 😂")
    add_history(update.effective_chat.id, "sameer", msg)
    await update.message.reply_text("Saved your message to context 🧠")


async def process_girl_message(update: Update, msg: str):
    if len(msg) > 2000:
        return await update.message.reply_text("Send a shorter chunk bruv 💀")

    chat_id = update.effective_chat.id
    prior = history(chat_id)
    add_history(chat_id, "girl", msg)

    try:
        reply = generate(msg, prior, "best")
        await update.message.reply_text(reply, reply_markup=keyboard())
    except Exception:
        logger.exception("Generation error")
        await update.message.reply_text("I fumbled that one 💀 Try again.")


async def message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return await deny(update)
    if not update.message or not update.message.text:
        return
    text = update.message.text.strip()
    if not text:
        return
    await process_girl_message(update, text)


async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not authorized(update):
        return await deny(update)

    q = update.callback_query
    await q.answer()
    chat_id = update.effective_chat.id

    if q.data == "vibe":
        return await send_vibe_read(chat_id, q.message.reply_text)

    h = history(chat_id)
    latest = next((x["text"] for x in reversed(h) if x["role"] == "girl"), None)
    if not latest:
        return await q.message.reply_text("Send her message first bruv 😭")

    prior = h[:-1] if h and h[-1]["role"] == "girl" else h

    try:
        result = generate(latest, prior, q.data)
        await q.message.reply_text(result, reply_markup=keyboard())
    except Exception:
        logger.exception("Callback generation error")
        await q.message.reply_text("Couldn't remix it bruv 💀")


async def error_handler(update, context):
    logger.exception("Unhandled bot error", exc_info=context.error)


# ─────────────────────────────────────────────────────────────────
# Telegram application (webhook mode: .updater(None) means PTB won't
# try to run its own polling loop — we feed it updates ourselves).
# ─────────────────────────────────────────────────────────────────
telegram_app = ApplicationBuilder().token(BOT_TOKEN).updater(None).build()

telegram_app.add_handler(CommandHandler("start", start))
telegram_app.add_handler(CommandHandler("help", help_cmd))
telegram_app.add_handler(CommandHandler("reset", reset_cmd))
telegram_app.add_handler(CommandHandler("history", history_cmd))
telegram_app.add_handler(CommandHandler("vibe", vibe_cmd))
telegram_app.add_handler(CommandHandler("her", her_cmd))
telegram_app.add_handler(CommandHandler("me", me_cmd))
telegram_app.add_handler(CallbackQueryHandler(
    callback,
    pattern=r"^(best|flirty|savage|desi|chill|dark_night|compliment|vibe)$",
))
telegram_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, message_handler))
telegram_app.add_error_handler(error_handler)


# ─────────────────────────────────────────────────────────────────
# FastAPI + webhook wiring — this is what makes the bot reachable on
# Render's free Web Service tier. See README.md.
# ─────────────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    await telegram_app.bot.set_webhook(
        url=f"{WEBHOOK_URL}{WEBHOOK_PATH}",
        drop_pending_updates=True,
    )
    async with telegram_app:
        await telegram_app.start()
        yield
        await telegram_app.stop()


web_app = FastAPI(lifespan=lifespan)


@web_app.get("/")
async def root():
    return {"status": "Sameer is online 🗿"}


@web_app.post(WEBHOOK_PATH)
async def telegram_webhook(request: Request):
    payload = await request.json()
    update = Update.de_json(payload, telegram_app.bot)
    await telegram_app.process_update(update)
    return {"ok": True}
