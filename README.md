# Sameer — personal wingman bot

A private Telegram bot (only responds to you) that reads a message from a girl
you're texting and gives you 3 reply options — Smooth Rizz, Savage Tease, Desi
Mix — plus buttons to remix the tone (flirty, savage, desi, chill, dark night,
compliment) or get a quick read on her vibe. It never sends anything for you —
you copy whichever line you like into your real conversation.

Runs on Groq (free, fast LLM inference) + Render (free hosting).

---

## 0. Do this first — rotate your keys

The bot token and Groq key you shared in our chat are now exposed (this
conversation may be stored/logged), so treat them as burned. **Before doing
anything else:**

1. **Telegram**: open a chat with **@BotFather** → `/mybots` → your bot →
   **API Token** → **Revoke current token**. Copy the new one.
2. **Groq**: go to [console.groq.com](https://console.groq.com) → **API Keys**
   → delete the old key → create a new one.

Use only the *new* values everywhere below. Don't paste real keys into chat
with any AI assistant, ever — always hand them over as environment variables.

---

## 1. Get your Telegram numeric user ID

The bot only replies to you. Message **@userinfobot** on Telegram — it
replies with your numeric ID. Save that number, you'll need it as
`ALLOWED_USER_ID` in step 4.

---

## 2. What's in this folder

```
sameer-bot/
├── bot.py            # the whole bot (FastAPI + python-telegram-bot + Groq)
├── requirements.txt  # dependencies
├── .env.example      # template for local testing — copy to .env, fill it in
├── .gitignore         # keeps .env and junk out of git
├── render.yaml        # optional one-click Render Blueprint
└── README.md          # this file
```

`bot.py` covers everything from your spec: the persona, the Indian/British/
American slang blend, the 8-20 word length cap, the emoji whitelist, the
boundary-respecting shutdown ("bet, respect 🗿✌🏼"), all the style-mode
buttons, plus a `/vibe` command / 🧠 button — the "social intelligence" read
you asked for, which classifies her latest message (flirting / dry / busy /
uncomfortable / etc.) so replies match her actual energy instead of always
pushing flirtation.

---

## 3. Push to GitHub

```bash
cd sameer-bot
git init
git add .
git commit -m "Sameer wingman bot"
gh repo create sameer-bot --private --source=. --push
# or: create an empty repo on github.com, then
# git remote add origin <your-repo-url> && git push -u origin main
```

Make it a **private** repo — the code itself has no secrets in it (they're
all environment variables), but there's no reason to make it public.

---

## 4. Deploy on Render

**Option A — Blueprint (uses `render.yaml`, fewer clicks):**
Render dashboard → **New +** → **Blueprint** → connect the repo → it reads
`render.yaml` and asks you to fill in the secret values below.

**Option B — Manual:**
Render dashboard → **New +** → **Web Service** → connect the repo, then set:
- **Runtime**: Python 3
- **Build Command**: `pip install -r requirements.txt`
- **Start Command**: `uvicorn bot:web_app --host 0.0.0.0 --port $PORT`
- **Instance Type**: Free

Either way, add these environment variables in the **Environment** tab
(never in code, never committed):

| Key | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | the *new* token from step 0 |
| `GROQ_API_KEY` | the *new* key from step 0 |
| `ALLOWED_USER_ID` | your numeric ID from step 1 |
| `WEBHOOK_URL` | `https://<your-service-name>.onrender.com` (Render shows you this URL once the service is created — save it, then add this var and redeploy) |
| `GROQ_MODEL` | `llama-3.3-70b-versatile` (optional — this is the default) |
| `PYTHON_VERSION` | `3.12.7` (optional but recommended) |

Deploy. On startup the bot automatically registers its webhook with
Telegram — nothing else to configure. Message your bot on Telegram and it
should respond within a few seconds (see cold-start note below).

---

## 5. About the free tier (read this so nothing looks "broken")

- **Cold starts**: Render spins a free web service down after ~15 minutes with
  no traffic. The *next* message you send wakes it back up, but that first
  reply can take 30-60 seconds. Totally normal — not a bug.
- **Memory resets**: conversation history (`/history`) lives in RAM, not a
  database. Every time the service restarts, redeploys, or spins down, it's
  wiped. Fine for a personal tool; just know `/reset` isn't the only thing
  that clears context. If you later want it to persist, the next step up is
  a small free database (e.g. Render's free Postgres, though that one
  expires after 30 days) — not needed to get started.
- **Optional — avoid cold starts**: a free uptime pinger (e.g. UptimeRobot,
  cron-job.org) hitting `https://<your-service>.onrender.com/` every 10
  minutes keeps it warm. Not required, just removes the occasional wait.
- **Rate limits**: Groq's free tier is generous for one person (roughly
  30 requests/minute on `llama-3.3-70b-versatile`) — you won't hit it in
  normal use.

---

## 6. Commands

| Command | What it does |
|---|---|
| Just paste her message | Fastest path — treated as her latest message, get 3 replies |
| `/her <message>` | Same as above, explicit |
| `/me <message>` | Log something you sent, so future replies have context |
| `/vibe` or 🧠 button | Reads her latest message's energy (flirting/dry/busy/etc.) |
| Style buttons | Remix the last reply in a different mode |
| `/history` | Show recent saved context |
| `/reset` | Clear the conversation |
| `/help` | List commands |

---

## 7. Customizing

- **Change the model**: edit the `GROQ_MODEL` env var on Render — no code
  change needed. `llama-3.1-8b-instant` is faster with a much higher daily
  request cap if you ever want snappier/cheaper responses over top quality.
- **Tweak the persona**: everything about tone, slang, and rules lives in
  `SYSTEM_PROMPT` near the top of `bot.py`.
- **Add/remove boundary phrases**: edit `BOUNDARY_PATTERNS`. Note the model
  is also instructed (in `SYSTEM_PROMPT`) to back off on paraphrases that
  don't match the regex, as a second layer.
