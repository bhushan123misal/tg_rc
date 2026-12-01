# tg_rc: control your terminal from Telegram

`tg_rc` runs a program on your Mac (usually Claude Code) and lets you control it from Telegram. The program still runs in a normal Terminal window, and at the same time:

- With **Claude Code**, Claude's replies arrive as clean chat messages. When Claude needs you (a permission prompt or a menu), you get an alert with tappable buttons.
- With **any other program**, new screen output is sent to the chat once it stops changing.
- **Whatever you type in the chat** is typed into the program, and Enter is pressed.
- **Photos and files** you send are saved next to the program, and their path is typed in.
- **Voice notes** are transcribed on your Mac. The bot asks you before typing the text in.

There are two ways to use it:

| Mode | When | Where messages go |
|---|---|---|
| **Single session** | `./run claude` with no helper running | Your private chat with the bot |
| **Multi-session** | The background helper is installed | A Telegram group with Topics, one topic per session |

---

## Folder layout

```
~/Documents/tg_rc/
  tg_rc.py        the whole program (the SETTINGS block is at the top)
  run             launcher: uses the bundled Python environment
  .venv/          Python environment (pyte, for rendering the screen)
  .venv-voice/    faster-whisper, for voice notes (optional)
  .env            your bot token and chat id (private, not in git)
  .env.example    template for .env, with how to get each value
  README.md       this file
```

Always start it with `./run` so it uses the right Python.

---

## Setup (one time)

### 1. Create the bot

1. In Telegram, open **@BotFather** and send `/newbot`. Copy the token it gives you.
2. Open your new bot and press **Start**. A bot can't message you until you've done this.

### 2. Add your token and chat id

Copy the example file and fill it in. `.env.example` explains how to get each value.

```sh
cp .env.example .env
```

```sh
TELEGRAM_BOT_TOKEN=123456:ABC...   # from @BotFather
TELEGRAM_CHAT_ID=123456789         # your Telegram user id
```

Git ignores `.env`, so your token stays off GitHub. Anyone with the token can control the bot, and the bot can type into your terminal, so never commit it.

Don't know your id? Leave `TELEGRAM_CHAT_ID` out, run `./run`, and message the bot. It replies with your id.

You can also set these as environment variables, or fill them in the SETTINGS block at the top of `tg_rc.py`. The SETTINGS block wins over environment variables, and environment variables win over `.env`. Keep real values out of `tg_rc.py` if you push it anywhere.

Optional settings (an empty value uses the default):

| Setting | Default | What it does |
|---|---|---|
| `RC_SETTLE` | `2` | How many seconds the output must stop changing before it's sent |
| `RC_MAX_WAIT` | `10` | Longest wait before output is sent while it's still changing |
| `RC_STREAM` | auto | Raw screen output in chat. Auto means off for Claude (you get its clean replies instead) and on for other programs |
| `RC_KEYS` | on | The quick-keys keyboard below the chat box |
| `RC_REDACT` | on | Hides API keys, tokens and passwords in outgoing messages |
| `RC_IDLE_HOURS` | `6` | Stops the program after this many hours without activity (`0` = never) |
| `RC_WHISPER_MODEL` | `base` | Voice-note model: `tiny`, `base`, `small` or `medium` |

Every setting can also be given as an environment variable with the same name. A value in the file wins.

---

## Single session

```sh
cd ~/Documents/tg_rc
./run claude          # Claude Code
./run                 # your normal shell
./run npm run dev     # anything else
```

You get a 🟢 Started message in Telegram. Exit the program normally (or type `exit` in the shell) to stop.

Messages you sent while nothing was running are **skipped, not replayed**. The bot tells you how many it skipped, so stale commands never run by surprise.

---

## Multi-session (a group with Topics)

Each session gets its own **topic** in a private Telegram group, and its own **Terminal window** on the Mac. You can start sessions from your phone or from the Mac.

### Group setup (one time)

1. In Telegram, create a **new group** (just you and the bot), and make it private.
2. In **Group settings**, turn on **Topics**.
3. Add the bot and make it an **admin** with **Manage Topics**. Also give it Delete Messages and Pin Messages.
4. On the Mac, install the background helper:
   ```sh
   cd ~/Documents/tg_rc && ./run --install
   ```
5. In the group's **General** topic, send `/setup`. The bot checks that Topics and its permissions are right, and confirms your account. If it replies *"Your Telegram user id is X"*, put X in `TELEGRAM_CHAT_ID`, run `./run --restart`, and send `/setup` again.

### Commands in General

| Command | What it does |
|---|---|
| `/new` | Claude in your home folder: new topic and a new Terminal window |
| `/new projects/api` | Claude in `~/projects/api` |
| `/new projects/api backend` | Same, with the topic named "backend" |
| `/new shell projects/api` | A plain shell instead of Claude |
| `/list` | Running sessions, with links to their topics |
| `/stop backend` | Stop one session |
| `/stop all` | Stop every session |
| `/setup` | Link the group (only needed once) |

Folders are relative to your home folder.

**Inside a topic,** everything you type goes only to that session. When a session ends, its topic is closed.

**On the Mac,** `./run claude` also gets its own topic automatically while the helper is running. Without the helper, it falls back to single-session mode.

### Managing the helper

```sh
./run --status      # is it running, which group, which sessions
./run --restart     # after editing settings
./run --uninstall   # remove it completely (running sessions keep going)
```

The helper starts at login and restarts itself if it crashes. It is the only process that reads Telegram, so there are never two copies fighting over messages.

---

## Commands inside a session

| Command | What it does |
|---|---|
| *any text* | Typed into the program, then Enter |
| `//compact`, `//model`… | Sends `/compact`, `/model`… to Claude Code (a double slash means "pass it to the program") |
| `/screen` | Show the whole screen now |
| `/menu` | Show the on-screen menu as buttons (also sent automatically) |
| `/keys` | Show or hide the quick-keys keyboard |
| `/stream on` / `off` | Raw screen output on or off |
| `/get path/to/file` | Send a file from the Mac to you (up to 50 MB) |
| `/raw text` | Type text **without** pressing Enter |
| `/enter` `/esc` `/tab` `/stab` | Press Enter, Esc, Tab, Shift-Tab |
| `/up` `/down` `/left` `/right` | Arrow keys |
| `/c` `/d` | Ctrl-C, Ctrl-D |
| `/pause` `/resume` | Stop or restart sending output |
| `/help` | This list |

### Quick-keys keyboard

The keyboard replaces your phone keyboard (tap the keyboard icon to switch back):

```
⏎ Enter   ⎋ Esc    ⌃C
  ↑         ↓      ⇧Tab
🖥 Screen  🤖 Model  🧠 Effort     (Claude)
🖥 Screen  ⇥ Tab    ⌃D            (other programs)
```

**🤖 Model** and **🧠 Effort** open Claude's pickers as buttons.

### Files and voice

- **Photos and files you send** are saved in `tg_uploads/` inside the session's folder, and their path is typed in. You can add a caption to say what to do with them.
- **Voice notes** are transcribed on the Mac (nothing is sent to an outside service). The bot shows you the text with buttons to send it or cancel. The first voice note is slower while the model loads.

---

## Security

- The bot only obeys **your** user id (`TELEGRAM_CHAT_ID`), in your private chat or the group you linked with `/setup`. Anyone else who finds the bot is ignored, and you get a warning that someone tried.
- Messages to bots are **not end-to-end encrypted**. Telegram's servers can see them. Don't paste secrets, and leave `RC_REDACT` on.
- Anyone who has the bot token can read your sessions. Keep `tg_rc.py` private (it is saved as readable only by you). If the token leaks, use `/revoke` in @BotFather.
- Idle sessions stop after `RC_IDLE_HOURS`.

---

## Files it creates

| Path | What it is |
|---|---|
| `~/.tg_rc.log` | Errors only. Look here first when something breaks |
| `~/.tg_rc.offset` | The last Telegram update already handled, so nothing is processed twice |
| `~/.tg_rc.lock` | Stops two copies from reading Telegram at once |
| `~/.tg_rc/` | Helper state (linked group, sessions) and its socket |
| `~/Library/LaunchAgents/com.tg-rc.helper.plist` | The helper's login item (removed by `--uninstall`) |
| `<folder>/tg_uploads/` | Files you sent from Telegram |

Claude Code's hooks are passed with `--settings` for each run only, so your own Claude settings are never changed.

---

## Troubleshooting

| You see | Do this |
|---|---|
| "Another tg_rc is already running" | Another copy is reading Telegram. Stop it with `pkill -f tg_rc.py`, then start again |
| "You're inside a shell that tg_rc started" | Type `exit`, or run `pkill -f tg_rc.py` |
| "chat not found" | Open the bot in Telegram and press **Start** |
| Messages go to an old bot | There's a second `TELEGRAM_BOT_TOKEN` line in SETTINGS. Delete the old one |
| No messages arrive | Check `tail ~/.tg_rc.log`. SSL or "connection reset" errors mean the network dropped, and it reconnects by itself |
| `/new` does nothing | Run `./run --status`. The helper must be running, and a group must be linked with `/setup` |
| A topic says "session ended" | That session is gone. Send `/new` in General |
| Stuck process | `pkill -f tg_rc.py`. It stops within a few seconds |
