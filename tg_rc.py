#!/usr/bin/env python3

# ============================== SETTINGS ==============================
# Fill these in once and just run `python3 tg_rc.py claude`.
# Anything left empty falls back to the environment variable of the same name,
# then to a NAME=value line in a .env file next to this script. Git ignores .env,
# so the token and chat id are best kept there rather than here.
TELEGRAM_BOT_TOKEN = ""   # token from @BotFather (required)
TELEGRAM_CHAT_ID = ""     # your chat id; leave empty once and the bot will tell you yours
RC_SETTLE = ""            # seconds output must be quiet before sending (default 2)
RC_MAX_WAIT = ""          # send anyway after this long while streaming (default 10)
RC_STREAM = ""            # raw screen output in chat: "" = auto (off for Claude, whose clean replies are sent instead), "on", "off"
RC_KEYS = ""              # quick-keys keyboard under the chat box: "" = on, "off"
RC_REDACT = ""            # hide API keys / passwords in outgoing messages: "" = on, "off"
RC_IDLE_HOURS = ""        # stop the program after this many hours with no activity (default 6, 0 = never)
RC_WHISPER_MODEL = ""     # voice-note transcription model: tiny, base (default), small, medium
# ======================================================================

"""
tg_rc.py - read and write a terminal program from Telegram. No tmux needed.

    python3 tg_rc.py claude          # run Claude Code, mirrored to Telegram
    python3 tg_rc.py                 # run your normal shell, mirrored
    python3 tg_rc.py npm run dev     # anything else

The program runs right here in your terminal as usual, and at the same time:
  * with Claude Code: its replies arrive as clean chat messages, and you get
    an alert (with buttons) whenever it needs you
  * with anything else: new output is sent to your chat once it settles
  * anything you type in the chat is typed into the program (+ Enter);
    photos/files you send are saved and their path typed in; voice notes are
    transcribed locally

Several sessions at once (macOS): a Telegram group with Topics, one topic each.
    ./run --install      background helper, starts at login (--uninstall, --restart, --status)
    /setup               in the group, once (Topics on, bot = admin with Manage Topics)
    /new [folder]        in the group's General topic: Claude in a new Terminal window + topic
    ./run claude         on the Mac while the helper runs: also gets its own topic

Needs Python 3.8+ on macOS or Linux. Optional but recommended:
    pip3 install pyte
(renders full-screen apps like Claude Code properly; without it, colour and
cursor codes are stripped as best as possible).
Voice notes need faster-whisper (in ./.venv-voice next to this file, or in the
Python running this script).

Settings (set them in the SETTINGS block at the top of this file,
or as environment variables):
  TELEGRAM_BOT_TOKEN   token from @BotFather                 (required)
  TELEGRAM_CHAT_ID     your chat id - only this chat is obeyed
                       (leave unset once; the bot will tell you yours)
  RC_SETTLE            seconds output must be quiet before sending, default 2
  RC_MAX_WAIT          send anyway after this long while streaming, default 10
  RC_STREAM            raw output in chat: auto (default) / on / off
  RC_KEYS              quick-keys keyboard: on (default) / off
  RC_REDACT            hide secrets in outgoing messages: on (default) / off
  RC_IDLE_HOURS        stop after this many idle hours, default 6 (0 = never)
  RC_WHISPER_MODEL     voice transcription model, default base
"""

import json
import os
import socket
import sys


def _hook_client():
    """`tg_rc.py --hook`: run by Claude Code's hooks. Forward the event to the
    running tg_rc and exit at once. Must never block or fail Claude."""
    try:
        data = sys.stdin.buffer.read(8_000_000)
        path = os.environ.get("TG_RC_HOOK_SOCK")
        if path and data:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(2)
            s.connect(path)
            s.sendall(data)
            s.close()
    except Exception:
        pass
    sys.exit(0)


def _transcribe_cli():
    """`tg_rc.py --transcribe <audio> <model>`: print the transcript as JSON.
    Runs in whichever Python has faster-whisper (e.g. ./.venv-voice)."""
    from faster_whisper import WhisperModel
    audio, model = sys.argv[2], sys.argv[3]
    m = WhisperModel(model, device="cpu", compute_type="int8")
    segments, _info = m.transcribe(audio, beam_size=1)
    print(json.dumps({"text": " ".join(s.text.strip() for s in segments).strip()}))
    sys.exit(0)


if __name__ == "__main__" and sys.argv[1:2] == ["--hook"]:
    _hook_client()
if __name__ == "__main__" and sys.argv[1:2] == ["--transcribe"]:
    _transcribe_cli()

import codecs
import difflib
import fcntl
import html
import mimetypes
import pty
import re
import select
import shlex
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
import tty
import urllib.error
import urllib.parse
import urllib.request
import uuid

try:
    import pyte
except ImportError:
    pyte = None


def _load_dotenv():
    """Fill missing env vars from NAME=value lines in .env next to this script."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")) as f:
            lines = f.read().splitlines()
    except OSError:
        return
    for line in lines:
        name, sep, value = line.strip().partition("=")
        if sep and name and not name.startswith("#"):
            value = value.strip()
            quote = value[:1]
            if quote in ("'", '"') and quote in value[1:]:
                value = value[1:value.index(quote, 1)]
            else:
                value = re.split(r"\s#", value, maxsplit=1)[0].strip()  # drop a trailing "# comment"
            os.environ.setdefault(name.strip(), value)


_load_dotenv()


def _setting(name, value, default=""):
    """Value from the SETTINGS block at the top, else the env var (or .env), else default."""
    value = str(value).strip()
    return value or os.environ.get(name, "").strip() or default


def _on(name, value):
    return _setting(name, value, "on").lower() not in ("off", "0", "no", "false")


TOKEN = _setting("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN)
CHAT_ID = _setting("TELEGRAM_CHAT_ID", TELEGRAM_CHAT_ID)
SETTLE = float(_setting("RC_SETTLE", RC_SETTLE, "2"))
MAX_WAIT = float(_setting("RC_MAX_WAIT", RC_MAX_WAIT, "10"))
STREAM_SETTING = _setting("RC_STREAM", RC_STREAM, "auto").lower()
KEYS_ON = _on("RC_KEYS", RC_KEYS)
REDACT = _on("RC_REDACT", RC_REDACT)
IDLE_HOURS = float(_setting("RC_IDLE_HOURS", RC_IDLE_HOURS, "6"))
WHISPER_MODEL = _setting("RC_WHISPER_MODEL", RC_WHISPER_MODEL, "base")
POLL = 0.7
CHUNK = 3500  # Telegram allows 4096 chars per message
MSG_LIMIT = 3800  # room for HTML tags when packing formatted replies
UPLOAD_LIMIT = 20 * 1024 * 1024   # bots can download files up to 20 MB
SEND_LIMIT = 50 * 1024 * 1024     # ...and send files up to 50 MB
IDLE_WARN = 600   # warn this many seconds before an idle stop
IDLE_CHECK = 30   # how often to check for idleness
API = f"https://api.telegram.org/bot{TOKEN}/"
FILE_API = f"https://api.telegram.org/file/bot{TOKEN}/"
HOME = os.path.expanduser("~")
LOG_FILE = os.path.join(HOME, ".tg_rc.log")
START_DIR = os.getcwd()
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

HELP = """<b>Terminal remote</b>
Type anything: it's typed into the program and Enter is pressed.
With Claude Code you get its replies as messages, and an alert when it needs you.

/screen - show the whole screen now
/menu - show the on-screen menu as buttons (sent automatically too)
/keys - show / hide the quick-keys keyboard
/stream - raw screen output on/off (<code>/stream on</code>)
/get &lt;path&gt; - send me a file from the computer
/raw &lt;text&gt; - type text without pressing Enter
/enter /esc /tab /up /down /left /right - press that key
/c - Ctrl-C      /d - Ctrl-D      /stab - Shift-Tab
/pause /resume - stop / start sending output
<code>//cmd</code> - send <code>/cmd</code> to the program (e.g. <code>//compact</code> for Claude Code)

📎 Send a photo or file: it's saved next to the program and its path typed in.
🎙 Send a voice note: I transcribe it and ask before typing it in."""

KEYS = {
    "/enter": b"\r", "/esc": b"\x1b", "/tab": b"\t", "/stab": b"\x1b[Z",
    "/up": b"\x1b[A", "/down": b"\x1b[B", "/right": b"\x1b[C", "/left": b"\x1b[D",
    "/c": b"\x03", "/d": b"\x04",
}

# Quick-keys keyboard (Telegram shows it in place of the phone keyboard).
QUICK_SEND = {"⏎ Enter": b"\r", "⎋ Esc": b"\x1b", "⌃C": b"\x03", "↑": b"\x1b[A",
              "↓": b"\x1b[B", "⇧Tab": b"\x1b[Z", "⇥ Tab": b"\t", "⌃D": b"\x04"}
QUICK_TYPE = {"🤖 Model": "/model", "🧠 Effort": "/effort"}
QUICK_SCREEN = "🖥 Screen"


def quick_keyboard(is_claude):
    third = [QUICK_SCREEN, "🤖 Model", "🧠 Effort"] if is_claude else [QUICK_SCREEN, "⇥ Tab", "⌃D"]
    rows = [["⏎ Enter", "⎋ Esc", "⌃C"], ["↑", "↓", "⇧Tab"], third]
    return {"keyboard": [[{"text": t} for t in r] for r in rows],
            "resize_keyboard": True, "is_persistent": True}


state = {"paused": False, "stream": True, "keys": KEYS_ON, "claude": False,
         "menu": None, "menu_msg_id": None, "effort_shown": False,
         "last_activity": time.time(), "idle_warned": False, "idle_stop": False,
         "exited": False, "last_reply_at": 0.0, "hooks_seen": False, "voice": {}}
menu_lock = threading.Lock()
_lock = None
log_lock = threading.Lock()

# Multi-session mode (see "helper" below). In a session started through the
# helper, everything this file sends "to CHAT_ID" goes to DEST instead, inside
# forum topic THREAD. Standalone (no helper) leaves these alone.
DEST = None        # chat to send to (the group), None = CHAT_ID
THREAD = None      # forum topic id of this session
GROUP_ID = None    # the linked group: the owner is obeyed there as well as in private
link = None        # HelperLink while running as a session
THREAD_METHODS = {"sendMessage", "sendDocument", "sendPhoto", "sendVideo", "sendAudio", "sendVoice",
                  "sendAnimation", "sendChatAction", "sendMediaGroup", "copyMessage", "forwardMessage"}


def log(msg):
    # The local terminal is in raw mode while the program runs, so log to a file.
    with log_lock, open(LOG_FILE, "a") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


def touch():
    """The owner did something: reset the idle timer."""
    state["last_activity"] = time.time()
    state["idle_warned"] = False
    if link:
        link.activity()


# ------------------------------------------------------------------ secrets

R = "«redacted»"
SECRET_RES = [
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)"),
    re.compile(r"(?<![A-Za-z0-9])sk-ant-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9])sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"(?<![A-Z0-9])(?:AKIA|ASIA)[0-9A-Z]{16}(?![A-Z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"(?<![A-Za-z0-9])github_pat_[A-Za-z0-9_]{22,}"),
    re.compile(r"(?<![A-Za-z0-9])xox[abposr]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"(?<![A-Za-z0-9])AIza[0-9A-Za-z_\-]{35}"),
    re.compile(r"(?<![A-Za-z0-9_\-])eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?<![0-9])\d{8,10}:AA[A-Za-z0-9_\-]{33}"),  # Telegram bot tokens
]
# NAME_KEY=value / password: "value" with a long value; the name is kept.
ASSIGN_RE = re.compile(
    r"(?i)\b([A-Z0-9_.\-]*(?:API[_-]?KEY|SECRET|TOKEN|PASSWORD|PASSWD|PWD|PRIVATE[_-]?KEY|ACCESS[_-]?KEY|AUTH)"
    r"[A-Z0-9_.\-]*[\"']?\s*[:=]\s*)(\"|'|&quot;|&#x27;)?([^\s\"'<&,;]{8,})")


def _secretish(v):
    """Looks like a real secret value, not code like `os.environ` or `get_token()`."""
    if "(" in v or v.startswith(("os.", "process.", "self.", "config.")):
        return False
    return bool(re.search(r"\d", v) and re.search(r"[A-Za-z]", v)) or len(v) >= 24


def redact(text):
    if not REDACT or not isinstance(text, str) or not text:
        return text
    if TOKEN:
        text = text.replace(TOKEN, R)
    for rx in SECRET_RES:
        text = rx.sub(R, text)
    return ASSIGN_RE.sub(lambda m: m.group(1) + (m.group(2) or "") + R if _secretish(m.group(3)) else m.group(0), text)


def _redact_markup(markup):
    if not REDACT or not isinstance(markup, dict) or "inline_keyboard" not in markup:
        return markup
    return dict(markup, inline_keyboard=[[dict(b, text=redact(b.get("text", ""))) for b in row]
                                          for row in markup["inline_keyboard"]])


# ------------------------------------------------------------------ telegram

def _field(v):
    return json.dumps(v) if isinstance(v, (list, dict)) else str(v)


def multipart(fields, files):
    """Encode a multipart/form-data body. files = {name: (filename, content_type, bytes)}."""
    boundary = "tgrc" + uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n'.encode()
                   + _field(v).encode() + b"\r\n")
    for k, (fname, ctype, data) in files.items():
        fname = re.sub(r'["\r\n\\]', "_", fname)
        out.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                   f"Content-Type: {ctype}\r\n\r\n".encode() + data + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


def api(method, files=None, **params):
    if DEST is not None and "chat_id" in params:
        if str(params["chat_id"]) == str(CHAT_ID):
            params["chat_id"] = DEST  # session: "the owner's chat" means this session's topic
        if THREAD and method in THREAD_METHODS and str(params["chat_id"]) == str(DEST):
            params.setdefault("message_thread_id", THREAD)
    for key in ("text", "caption"):
        if key in params:
            params[key] = redact(params[key])
    if "reply_markup" in params:
        params["reply_markup"] = _redact_markup(params["reply_markup"])
    if files:
        data, ctype = multipart(params, files)
    else:
        data = urllib.parse.urlencode({k: _field(v) for k, v in params.items()}).encode()
        ctype = "application/x-www-form-urlencoded"
    for attempt in range(4):
        try:
            req = urllib.request.Request(API + method, data=data, headers={"Content-Type": ctype})
            with urllib.request.urlopen(req, timeout=int(params.get("timeout", 0)) + 30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code == 429 and attempt < 3:  # rate limited: wait as told, then retry
                try:
                    wait = float(json.loads(body)["parameters"]["retry_after"])
                except Exception:
                    wait = 3
                time.sleep(min(wait, 60) + 0.5)
                continue
            log(f"{method} failed: {e.code} {body}")
            try:
                return json.loads(body)  # {"ok": false, "description": ...}
            except Exception:
                pass
        except Exception as e:  # network blips
            log(f"{method} error: {e}")
        break
    return {"ok": False}


def msg_id(res):
    return (res.get("result") or {}).get("message_id") if isinstance(res, dict) else None


def send_text(chat_id, text, **extra):
    return api("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
               disable_web_page_preview="true", **extra)


def send_html(chat_id, text, **extra):
    """Send HTML; if Telegram rejects the markup, send it as plain text instead."""
    res = send_text(chat_id, text, **extra)
    if not res.get("ok") and "parse" in str(res.get("description", "")).lower():
        plain = html.unescape(re.sub(r"<[^>]+>", "", text))
        res = api("sendMessage", chat_id=chat_id, text=plain, disable_web_page_preview="true", **extra)
    return res


def send_block(chat_id, text):
    """Send terminal text as monospace, split into Telegram-sized chunks."""
    text = text.rstrip("\n")
    if not text.strip():
        return
    chunk = ""
    for line in text.split("\n"):
        while len(line) > CHUNK:
            if chunk:
                _pre(chat_id, chunk)
                chunk = ""
            _pre(chat_id, line[:CHUNK])
            line = line[CHUNK:]
        if len(chunk) + len(line) + 1 > CHUNK:
            _pre(chat_id, chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        _pre(chat_id, chunk)


def _pre(chat_id, s):
    api("sendMessage", chat_id=chat_id, parse_mode="HTML",
        text=f"<pre>{html.escape(s.rstrip())}</pre>")
    time.sleep(0.3)  # stay under Telegram's per-chat rate limit


def fetch_url(url, timeout=120):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


# ------------------------------------------------------------------ markdown

FENCE_RE = re.compile(r"^\s*(```|~~~)\s*([\w+#.\-]*)\s*$")


def md_inline(s):
    """Inline Markdown -> Telegram HTML for one line."""
    s = s.replace("\x00", "").replace("\x01", "")
    codes, links = [], []

    def keep_code(m):
        codes.append(m.group(1))
        return f"\x00{len(codes) - 1}\x00"

    def keep_link(m):
        links.append((m.group(1), m.group(2)))
        return f"\x01{len(links) - 1}\x01"

    s = re.sub(r"`([^`\n]+)`", keep_code, s)
    s = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", keep_link, s)
    s = html.escape(s, quote=False)
    s = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<!\w)__(?=\S)(.+?)(?<=\S)__(?!\w)", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])", r"<i>\1</i>", s)
    s = re.sub(r"(?<![\w])_(?=[^\s_])(.+?)(?<=[^\s_])_(?![\w])", r"<i>\1</i>", s)
    s = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", r"<s>\1</s>", s)
    s = re.sub("\x01(\\d+)\x01", lambda m: '<a href="{}">{}</a>'.format(
        html.escape(links[int(m.group(1))][1], quote=True),
        html.escape(links[int(m.group(1))][0], quote=False)), s)
    s = re.sub("\x00(\\d+)\x00", lambda m: f"<code>{html.escape(codes[int(m.group(1))], quote=False)}</code>", s)
    return s


def _pre_units(code_lines, lang=""):
    """A code block as one or more self-contained <pre> units, each under the limit."""
    open_tag = f'<pre><code class="language-{html.escape(lang)}">' if lang else "<pre>"
    close_tag = "</code></pre>" if lang else "</pre>"
    room = MSG_LIMIT - len(open_tag) - len(close_tag) - 10
    units, cur = [], ""
    for line in code_lines:
        line = html.escape(line, quote=False)
        while len(line) > room:
            if cur:
                units.append(cur)
                cur = ""
            units.append(line[:room])
            line = line[room:]
        if cur and len(cur) + len(line) + 1 > room:
            units.append(cur)
            cur = ""
        cur = line if not cur else cur + "\n" + line
    if cur or not units:
        units.append(cur)
    return [open_tag + u + close_tag for u in units]


def md_units(md):
    """Markdown -> list of self-contained Telegram-HTML pieces (lines / code blocks)."""
    lines = md.replace("\r\n", "\n").split("\n")
    units, i = [], 0
    while i < len(lines):
        line = lines[i]
        fence = FENCE_RE.match(line)
        if fence:
            j, code = i + 1, []
            while j < len(lines) and not lines[j].strip().startswith(fence.group(1)):
                code.append(lines[j])
                j += 1
            units.extend(_pre_units(code, fence.group(2)))
            i = j + 1
            continue
        if line.lstrip().startswith("|"):  # Markdown table: keep it aligned as monospace
            j = i
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            units.extend(_pre_units(lines[i:j]))
            i = j
            continue
        i += 1
        if len(line) > MSG_LIMIT - 100:  # absurdly long line: plain text pieces
            for k in range(0, len(line), 3000):
                units.append(html.escape(line[k:k + 3000], quote=False))
            continue
        m = re.match(r"^\s*#{1,6}\s+(.*)$", line)
        if m:
            units.append(f"<b>{md_inline(m.group(1))}</b>")
        elif re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", line):
            units.append("──────────")
        elif re.match(r"^\s*>\s?", line):
            units.append("▎ " + md_inline(re.sub(r"^\s*>\s?", "", line)))
        else:
            line = re.sub(r"^(\s*)[-*+]\s+(?=\S)", r"\1• ", line)
            units.append(md_inline(line))
    return units


def md_to_messages(md, limit=MSG_LIMIT):
    """Markdown -> Telegram-HTML messages, split between whole pieces (never inside a tag)."""
    msgs, cur = [], ""
    for u in md_units(md):
        joined = u if not cur else cur + "\n" + u
        if cur and len(joined) > limit:
            msgs.append(cur)
            cur = u
        else:
            cur = joined
    msgs.append(cur)
    out = []
    for m in msgs:
        m = re.sub(r"\n{3,}", "\n\n", m).strip("\n")
        if m.strip():
            out.append(m)
    return out


def send_reply(md):
    for part in md_to_messages(md):
        send_html(CHAT_ID, part)
        time.sleep(0.3)


# ------------------------------------------------------------------ terminal

ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"          # CSI: colours, cursor moves
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC: window titles, links
    r"|\x1b[0-~]"                       # other 2-byte escapes (ESC 7, ESC 8, ESC =, ...)
    r"|\x1b[()*+][0-9A-Za-z]"           # charset switches
)


if pyte:
    class SafeScreen(pyte.HistoryScreen):
        """pyte screen that ignores terminal queries it doesn't understand.

        The real terminal (or nobody) answers them; pyte only draws the screen.
        """
        def report_device_status(self, *args, **kwargs):
            pass

        def report_device_attributes(self, *args, **kwargs):
            pass


class Term:
    """Runs a program in a pseudo-terminal and keeps a text copy of its screen."""

    def __init__(self, argv, cols, rows, env=None):
        self.lock = threading.Lock()
        self.input_lock = threading.RLock()  # keeps multi-key sequences from interleaving
        pid, fd = pty.fork()
        if pid == 0:  # child
            os.environ.setdefault("TERM", "xterm-256color")
            os.environ["TG_RC_ACTIVE"] = "1"
            os.environ.update(env or {})
            try:
                os.execvp(argv[0], argv)
            except Exception as e:
                sys.stderr.write(f"tg_rc: cannot run {argv[0]}: {e}\n")
                os._exit(127)
        self.pid, self.fd = pid, fd
        if pyte:
            self.screen = SafeScreen(cols, rows, history=2000)
            self.stream = pyte.ByteStream(self.screen)
        else:
            self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            self.lines = [""]
            self.rows = rows
        self.resize(cols, rows)

    def resize(self, cols, rows):
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        with self.lock:
            if pyte:
                self.screen.resize(rows, cols)
            else:
                self.rows = rows

    def feed(self, data):
        with self.lock:
            if pyte:
                try:
                    self.stream.feed(data)
                except Exception as e:  # never let an odd escape code kill the mirror
                    log(f"pyte: {e!r}")
                    self.stream = pyte.ByteStream(self.screen)
                return
            text = ANSI_RE.sub("", self.decoder.decode(data)).replace("\r\n", "\n")
            for ch in text:
                if ch == "\n":
                    self.lines.append("")
                elif ch == "\r":
                    self.lines[-1] = ""
                elif ch == "\b":
                    self.lines[-1] = self.lines[-1][:-1]
                elif ch == "\t" or ch >= " ":
                    self.lines[-1] += ch
            del self.lines[:-1000]

    def write(self, data):
        try:
            os.write(self.fd, data)
        except OSError as e:  # program already exited
            log(f"write: {e}")

    def type_text(self, text, enter=True):
        with self.input_lock:
            self.write(text.encode())
            if enter:
                time.sleep(0.15)  # so apps don't treat text+Enter as one paste
                self.write(b"\r")

    def keys(self, key, times, gap=0.1):
        with self.input_lock:
            for _ in range(times):
                self.write(key)
                time.sleep(gap)

    def _row(self, line):
        return "".join(line[x].data for x in range(self.screen.columns)).rstrip()

    def snapshot(self):
        """Recent scrollback + screen, used to spot new output."""
        with self.lock:
            if pyte:
                hist = list(self.screen.history.top)[-200:]
                lines = [self._row(l) for l in hist] + [l.rstrip() for l in self.screen.display]
            else:
                lines = [l.rstrip() for l in self.lines[-200:]]
        while lines and not lines[-1]:
            lines.pop()
        return lines

    def visible(self):
        with self.lock:
            if pyte:
                return "\n".join(l.rstrip() for l in self.screen.display)
            return "\n".join(self.lines[-self.rows:])


SPINNER_RE = re.compile(r"^\s*[✻✽✶✳✢✺✹]\s|esc to interrupt", re.I)


def new_lines(prev, cur):
    """Lines in cur that weren't in prev (works for scrolling and full redraws)."""
    out = []
    sm = difflib.SequenceMatcher(None, prev, cur, autojunk=False)
    for tag, _i1, _i2, j1, j2 in sm.get_opcodes():
        if tag in ("insert", "replace"):
            out.extend(l for l in cur[j1:j2] if not SPINNER_RE.search(l))
    while out and not out[0].strip():
        out.pop(0)
    return "\n".join(out)


# ------------------------------------------------------------------ menus

CURSOR_MARKS = "❯›▶➤"
BOX_CHARS = str.maketrans({c: " " for c in "│┃║╎╏┆┇┊┋"})
MENU_HINTS = ("enter to confirm", "esc to cancel", "to select", "to navigate", "↑/↓", "↑↓")
NUMBERED = re.compile(r"^\d+[.)]\s")
RULE_RE = re.compile(r"^\s*[─━▔▁═╌\-]{10,}\s*$")


def find_menu(screen_text):
    """Spot an arrow-key menu (a line marked with ❯ plus its sibling options).

    Only looks between the last horizontal rule and the hint line ("Esc to cancel"…),
    so prompts echoed earlier in the conversation ("❯ /model") don't count.
    Returns (options, selected_index) or None.
    """
    lines = [l.translate(BOX_CHARS).rstrip() for l in screen_text.split("\n")]
    hints = [i for i, l in enumerate(lines) if any(h in l.lower() for h in MENU_HINTS)]
    if not hints:
        return None
    bottom = hints[-1]
    top = 0
    for i in range(bottom - 1, -1, -1):
        if RULE_RE.match(lines[i]):
            top = i + 1
            break
    for i in range(bottom - 1, top - 1, -1):  # bottom-most menu wins
        m = re.match(r"^(\s*)([" + CURSOR_MARKS + r"])\s+(\S.*)$", lines[i])
        if not m or m.group(3).startswith("⎿"):
            continue
        col = len(lines[i]) - len(m.group(3))  # column where option text starts

        def option_at(j):
            s = lines[j]
            indent = len(s) - len(s.lstrip())
            if not s.strip() or indent != col or s.strip().startswith("⎿"):
                return None
            return s.strip()

        above = []
        j = i - 1
        while j >= top and option_at(j):
            above.insert(0, option_at(j))
            j -= 1
        below = []
        j = i + 1
        while j < bottom and lines[j].strip():
            s = lines[j]
            indent = len(s) - len(s.lstrip())
            if indent == col and not s.strip().startswith("⎿"):
                below.append(s.strip())
            elif indent < col:
                break
            j += 1  # deeper indent = wrapped description, skip it
        options = above + [m.group(3).strip()] + below
        if len(options) >= 2:
            return options, len(above)
    return None


def menu_buttons(options):
    return {"inline_keyboard": [[{"text": " ".join(o.split())[:60], "callback_data": f"menu:{n}"}]
                                for n, o in enumerate(options)]}


def send_menu(chat_id, options, text="👆 Pick an option:"):
    res = api("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
              reply_markup=menu_buttons(options))
    state["menu_msg_id"] = msg_id(res)
    return res


def claim_menu(options):
    """Mark this menu as sent; False if it was already sent (by the watcher or an alert)."""
    with menu_lock:
        if state.get("menu") == options:
            return False
        state["menu"] = options
        state["menu_msg_id"] = None
        return True


def is_owner(user, chat):
    """Only obey CHAT_ID: in a private chat with the bot, or in the one group
    linked with /setup (never any other group)."""
    if not CHAT_ID or str(user.get("id")) != CHAT_ID:
        return False
    if chat.get("type") == "private":
        return str(chat.get("id")) == CHAT_ID
    return GROUP_ID is not None and str(chat.get("id")) == str(GROUP_ID)


def warn_stranger(user):
    """Tell the owner (once per person per run) that someone else tried the bot."""
    uid = str(user.get("id"))
    if not CHAT_ID or uid in state.setdefault("strangers", set()):
        return
    state["strangers"].add(uid)
    who = "@" + user["username"] if user.get("username") else user.get("first_name", "someone")
    send_text(CHAT_ID, f"🚫 Ignored {html.escape(who)} (id <code>{uid}</code>). "
                       f"Only you can control this bot.")


def answer(cb, text=""):
    api("answerCallbackQuery", callback_query_id=cb["id"], text=text[:190])


def press_option(term, cb):
    """A menu button was tapped: arrow to that option and press Enter."""
    msg = cb.get("message", {})
    target = int(cb["data"].split(":")[1])
    menu = find_menu(term.visible())
    wanted = state.get("menu")
    if not menu or menu[0] != wanted or target >= len(menu[0]):
        answer(cb, "That menu isn't on screen any more. Try /screen.")
        return
    options, current = menu
    choose(term, options, current, target)
    answer(cb, options[target][:150])
    api("editMessageText", chat_id=CHAT_ID, message_id=msg["message_id"],
        text=f"✅ {options[target]}")


def choose(term, options, current, target):
    with term.input_lock:
        key = b"\x1b[B" if target > current else b"\x1b[A"
        term.keys(key, abs(target - current), gap=0.08)
        time.sleep(0.1)
        term.write(b"\r")
    state["menu"] = None


def pick_by_text(term, text):
    """If a menu is on screen and the message names one option, select it."""
    menu = find_menu(term.visible())
    if not menu:
        return False
    options, current = menu
    t = text.strip().lower()
    for n, o in enumerate(options):
        bare = NUMBERED.sub("", o).strip().lower()
        if t in (o.lower(), bare) or (t.isdigit() and NUMBERED.match(o) and o.split(".")[0].split(")")[0] == t):
            choose(term, options, current, n)
            send_text(CHAT_ID, f"✅ {html.escape(o)}")
            return True
    return False


# ------------------------------------------------------------------ effort

EFFORT_LEVELS = ["low", "medium", "high", "xhigh", "max"]
EFFORT_LABELS = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "xHigh", "max": "Max"}
EFFORT_WORD = re.compile(r"(?<![A-Za-z])(low|medium|high|xhigh|max)(?![A-Za-z])", re.I)


def find_effort(screen_text):
    """Claude Code's effort control, if on screen: its current level, '?' if unreadable, else None.

    Two styles: the /model picker ("● High effort ←/→ to adjust") and the
    /effort slider (a ▲ above "low  medium  high  xhigh  max").
    """
    if "←/→" not in screen_text:
        return None
    lines = screen_text.split("\n")
    for l in lines:
        m = re.search(r"(?<![A-Za-z])(low|medium|high|xhigh|max)\s+effort\b", l, re.I)
        if m and "←/→" in l:
            return m.group(1).lower()
    for i, l in enumerate(lines):
        words = [(m.start(), m.end(), m.group(1).lower()) for m in EFFORT_WORD.finditer(l)]
        if {w[2] for w in words} >= set(EFFORT_LEVELS) and i > 0:
            col = lines[i - 1].find("▲")
            if col >= 0:
                return min(words, key=lambda w: abs((w[0] + w[1] - 1) / 2 - col))[2]
            return "?"
    return None


def effort_markup():
    return {"inline_keyboard": [
        [{"text": EFFORT_LABELS[l], "callback_data": f"eff:{l}"} for l in EFFORT_LEVELS],
        [{"text": "💾 Save", "callback_data": "eff:save"},
         {"text": "⏱ This session only", "callback_data": "eff:session"},
         {"text": "✖ Cancel", "callback_data": "eff:cancel"}]]}


def effort_text(level):
    shown = EFFORT_LABELS.get(level, "?")
    return f"🧠 Effort: <b>{shown}</b>\nTap a level, then 💾 Save (or ⏱ This session only)."


def send_effort(level):
    send_text(CHAT_ID, effort_text(level), reply_markup=effort_markup())


def press_effort(term, cb):
    what = cb["data"].split(":", 1)[1]
    msg = cb.get("message", {})
    current = find_effort(term.visible())
    if current is None:
        answer(cb, "The effort control isn't on screen any more. Tap 🧠 Effort to open it.")
        return
    if what in ("save", "session", "cancel"):
        term.write({"save": b"\r", "session": b"s", "cancel": b"\x1b"}[what])
        answer(cb, {"save": "Saved", "session": "Using it for this session", "cancel": "Cancelled"}[what])
        done = {"save": "💾 Saved", "session": "⏱ This session only", "cancel": "✖ Cancelled"}[what]
        api("editMessageText", chat_id=CHAT_ID, message_id=msg.get("message_id"), parse_mode="HTML",
            text=f"🧠 Effort: <b>{EFFORT_LABELS.get(current, '?')}</b> — {done}")
        state["effort_shown"] = False
        return
    if current == "?":
        answer(cb, "Couldn't read the current level. Use /left and /right.")
        return
    steps = EFFORT_LEVELS.index(what) - EFFORT_LEVELS.index(current)
    term.keys(b"\x1b[C" if steps > 0 else b"\x1b[D", abs(steps))
    time.sleep(0.4)
    now = find_effort(term.visible()) or what
    answer(cb, f"Effort: {EFFORT_LABELS.get(now, now)}")
    api("editMessageText", chat_id=CHAT_ID, message_id=msg.get("message_id"), parse_mode="HTML",
        text=effort_text(now), reply_markup=effort_markup())


# ------------------------------------------------------------------ files & voice

def safe_name(name, fallback="file"):
    name = os.path.basename(name or "") or fallback
    name = re.sub(r"[^\w.\-]+", "_", name).strip("._") or fallback
    return name[:80]


def download(file_id, size=None):
    """Fetch a file the owner sent. Returns bytes; raises ValueError with a friendly message."""
    if size and size > UPLOAD_LIMIT:
        raise ValueError(f"That file is {size / 1048576:.0f} MB; Telegram lets bots download up to 20 MB.")
    res = api("getFile", file_id=file_id)
    if not res.get("ok"):
        desc = res.get("description", "")
        if "too big" in desc.lower():
            raise ValueError("That file is over 20 MB; Telegram lets bots download up to 20 MB.")
        raise ValueError(f"Telegram wouldn't give me the file ({html.escape(desc) or 'unknown error'}).")
    return fetch_url(FILE_API + res["result"]["file_path"])


def save_upload(data, name):
    folder = os.path.join(START_DIR, "tg_uploads")
    os.makedirs(folder, exist_ok=True)
    ignore = os.path.join(folder, ".gitignore")
    if not os.path.exists(ignore):  # keep uploads out of git
        with open(ignore, "w") as f:
            f.write("*\n")
    base = time.strftime("%Y%m%d-%H%M%S_") + safe_name(name)
    path, n = os.path.join(folder, base), 1
    while os.path.exists(path):
        stem, ext = os.path.splitext(base)
        path, n = os.path.join(folder, f"{stem}-{n}{ext}"), n + 1
    with open(path, "wb") as f:
        f.write(data)
    return path


def media_of(msg):
    """(kind, file_id, size, filename) for a photo/file in the message, or None."""
    if msg.get("photo"):
        p = max(msg["photo"], key=lambda p: (p.get("file_size") or 0, p.get("width", 0)))
        return "photo", p["file_id"], p.get("file_size"), "photo.jpg"
    for kind in ("document", "video", "audio", "animation"):
        d = msg.get(kind)
        if d:
            ext = mimetypes.guess_extension(d.get("mime_type") or "") or ""
            return kind, d["file_id"], d.get("file_size"), d.get("file_name") or f"{kind}{ext}"
    return None


def handle_upload(term, msg, media):
    _kind, file_id, size, name = media
    try:
        path = save_upload(download(file_id, size), name)
    except ValueError as e:
        send_text(CHAT_ID, f"⚠️ {e}")
        return
    except Exception as e:
        log(f"upload: {e!r}")
        send_text(CHAT_ID, "⚠️ Couldn't download that file. Try again?")
        return
    caption = (msg.get("caption") or "").strip()
    if caption:
        term.type_text(f"{caption} {path}")
        send_text(CHAT_ID, f"📥 Saved <code>{html.escape(path)}</code> and sent it with your caption.")
    else:
        term.type_text(path + " ", enter=False)
        send_text(CHAT_ID, f"📥 Saved <code>{html.escape(path)}</code>\n"
                           f"Its path is typed in: add your message and send it, or tap ⏎ Enter.")


def cmd_get(arg):
    arg = arg.strip().strip("\"'")
    if not arg:
        send_text(CHAT_ID, "Usage: <code>/get path/to/file</code> (relative to where I was started, or ~/…)")
        return
    path = os.path.expanduser(arg)
    if not os.path.isabs(path):
        path = os.path.join(START_DIR, path)
    path = os.path.normpath(path)
    shown = html.escape(path)
    if not os.path.exists(path):
        send_text(CHAT_ID, f"⚠️ Not found: <code>{shown}</code>")
        return
    if os.path.isdir(path):
        send_text(CHAT_ID, f"⚠️ <code>{shown}</code> is a folder. Send a file path (zip it first if you need the folder).")
        return
    size = os.path.getsize(path)
    if size > SEND_LIMIT:
        send_text(CHAT_ID, f"⚠️ That file is {size / 1048576:.0f} MB; Telegram bots can send up to 50 MB.")
        return
    with open(path, "rb") as f:
        data = f.read()
    name = os.path.basename(path)
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    res = api("sendDocument", files={"document": (name, ctype, data)}, chat_id=CHAT_ID,
              caption=f"📎 {name} — sent as-is (secrets in files aren't hidden)")
    if not res.get("ok"):
        send_text(CHAT_ID, f"⚠️ Couldn't send it: {html.escape(str(res.get('description', 'unknown error')))}")


def whisper_python():
    """A Python that has faster-whisper: ./.venv-voice first, then the one running us."""
    venv = os.path.join(SCRIPT_DIR, ".venv-voice", "bin", "python")
    if os.path.exists(venv):
        return venv
    try:
        import importlib.util
        if importlib.util.find_spec("faster_whisper"):
            return sys.executable
    except Exception:
        pass
    return None


def transcribe(path):
    py = whisper_python()
    out = subprocess.run([py, os.path.abspath(__file__), "--transcribe", path, WHISPER_MODEL],
                         capture_output=True, text=True, timeout=600,
                         env=dict(os.environ, TG_RC_HOOK_SOCK=""))
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip()[-500:])
    return json.loads(out.stdout.strip().splitlines()[-1])["text"]


def handle_voice(msg):
    v = msg.get("voice") or msg.get("audio")
    if not whisper_python():
        send_text(CHAT_ID, "🎙 Voice notes need faster-whisper. Install it with:\n"
                           f"<code>cd {html.escape(SCRIPT_DIR)} &amp;&amp; uv venv --python 3.12 .venv-voice "
                           "&amp;&amp; uv pip install --python .venv-voice/bin/python faster-whisper 'av&lt;16'</code>")
        return
    first = not state.get("whisper_used")
    note = " (first time: downloading the speech model, ~150 MB)" if first else ""
    status = msg_id(send_text(CHAT_ID, f"🎙 Transcribing…{note}"))
    tmpdir = tempfile.mkdtemp(prefix="tg_rc-voice-")
    try:
        audio = os.path.join(tmpdir, "note.ogg")
        with open(audio, "wb") as f:
            f.write(download(v["file_id"], v.get("file_size")))
        text = transcribe(audio)
        state["whisper_used"] = True
    except ValueError as e:
        api("editMessageText", chat_id=CHAT_ID, message_id=status, text=f"⚠️ {e}")
        return
    except Exception as e:
        log(f"voice: {e!r}")
        api("editMessageText", chat_id=CHAT_ID, message_id=status,
            text="⚠️ Couldn't transcribe that voice note (details in ~/.tg_rc.log).")
        return
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if not text:
        api("editMessageText", chat_id=CHAT_ID, message_id=status, text="🎙 I couldn't make out any words.")
        return
    state["voice"][status] = text
    api("editMessageText", chat_id=CHAT_ID, message_id=status, parse_mode="HTML",
        text=f"🎙 I heard:\n<i>{html.escape(text)}</i>",
        reply_markup={"inline_keyboard": [[{"text": "✅ Send", "callback_data": "voice:send"},
                                           {"text": "✖ Cancel", "callback_data": "voice:cancel"}]]})


def press_voice(term, cb):
    msg = cb.get("message", {})
    mid = msg.get("message_id")
    text = state["voice"].pop(mid, None)
    if text is None:
        answer(cb, "That voice note has expired. Send it again.")
        return
    if cb["data"] == "voice:send":
        term.type_text(text)
        answer(cb, "Sent")
        api("editMessageText", chat_id=CHAT_ID, message_id=mid, parse_mode="HTML",
            text=f"🎙✅ Sent: <i>{html.escape(text)}</i>")
    else:
        answer(cb, "Cancelled")
        api("editMessageText", chat_id=CHAT_ID, message_id=mid, parse_mode="HTML",
            text=f"🎙✖ Cancelled: <s>{html.escape(text)}</s>")


# ------------------------------------------------------------------ claude hooks

class HookServer:
    """Receives Claude Code hook events from `tg_rc.py --hook` over a private unix socket."""

    def __init__(self, term):
        self.term = term
        base = None if len(tempfile.gettempdir()) < 60 else "/tmp"
        self.dir = tempfile.mkdtemp(prefix="tg_rc-", dir=base)  # 0700: only you can reach it
        self.path = os.path.join(self.dir, "hook.sock")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(self.path)
        os.chmod(self.path, 0o600)
        self.sock.listen(16)
        threading.Thread(target=self._serve, daemon=True).start()

    def settings_file(self):
        cmd = f"{shlex.quote(sys.executable)} {shlex.quote(os.path.abspath(__file__))} --hook"
        hook = [{"hooks": [{"type": "command", "command": cmd, "timeout": 10}]}]
        settings = {"hooks": {"SessionStart": hook, "Stop": hook, "Notification": hook}}
        path = os.path.join(self.dir, "settings.json")
        with open(path, "w") as f:
            json.dump(settings, f)
        return path

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        chunks = []
        try:
            conn.settimeout(5)
            while True:
                b = conn.recv(65536)
                if not b:
                    break
                chunks.append(b)
        except Exception as e:
            log(f"hook recv: {e!r}")
        finally:
            conn.close()
        try:
            event = json.loads(b"".join(chunks) or b"{}")
            on_hook(self.term, event)
        except Exception as e:
            log(f"hook: {e!r}")

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass
        shutil.rmtree(self.dir, ignore_errors=True)


def last_reply_from_transcript(path):
    """Text of the final assistant message in a Claude Code transcript (JSONL)."""
    try:
        with open(path) as f:
            entries = [json.loads(l) for l in f if l.strip()]
    except Exception:
        return ""
    parts = []
    for e in reversed(entries):
        if e.get("type") == "user":
            break
        if e.get("type") != "assistant":
            continue
        content = (e.get("message") or {}).get("content") or []
        if isinstance(content, str):
            parts.insert(0, content)
            continue
        if any(b.get("type") == "tool_use" for b in content):
            break
        parts[:0] = [b.get("text", "") for b in content if b.get("type") == "text"]
    return "\n\n".join(p for p in parts if p.strip())


def on_hook(term, event):
    state["hooks_seen"] = True
    name = event.get("hook_event_name")
    if not CHAT_ID or name == "SessionStart":
        return
    if name == "Stop":
        text = event.get("last_assistant_message")
        if not isinstance(text, str):
            text = ""
        for _ in range(5):
            if text.strip():
                break
            time.sleep(0.3)  # transcript may still be flushing
            text = last_reply_from_transcript(event.get("transcript_path", ""))
        if text.strip() and not state["paused"]:
            send_reply(text)
            state["last_reply_at"] = time.time()
    elif name == "Notification":
        message = (event.get("message") or event.get("title") or "Claude needs you").strip()
        idle = event.get("notification_type") == "idle_prompt" or "waiting for your input" in message.lower()
        if idle and state["last_reply_at"] >= state["last_activity"]:
            return  # its reply already pinged you
        alert(term, message)


def alert(term, message):
    """A notifying 'Claude needs you' message, with the on-screen menu's buttons attached."""
    text = f"🔔 <b>{html.escape(message)}</b>"
    menu = None
    for _ in range(12):  # the prompt may take a moment to draw
        menu = find_menu(term.visible())
        if menu:
            break
        time.sleep(0.25)
    if not menu:
        send_text(CHAT_ID, text)
        return
    options = menu[0]
    if claim_menu(options):
        send_menu(CHAT_ID, options, text=text + "\n\n👆 Pick an option:")
        return
    # The watcher already sent these buttons: add the alert text to that message.
    for _ in range(8):
        if state.get("menu_msg_id"):
            break
        time.sleep(0.25)
    if state.get("menu_msg_id"):
        api("editMessageText", chat_id=CHAT_ID, message_id=state["menu_msg_id"], parse_mode="HTML",
            text=text + "\n\n👆 Pick an option:", reply_markup=menu_buttons(options))
    else:
        send_text(CHAT_ID, text + "\n(buttons are just above)")


def hooks_fallback(term, started):
    """If Claude never runs our hooks (e.g. disabled by an org policy), turn the raw stream on."""
    while time.time() - started < 600 and not state["exited"]:
        time.sleep(5)
        if state["hooks_seen"]:
            return
        if time.time() - started > 25 and not find_menu(term.visible()):
            if not state["stream"]:
                state["stream"] = True
                send_text(CHAT_ID, "⚠️ Claude Code didn't run my hooks (they may be disabled by a policy), "
                                   "so I can't send clean replies. Showing raw screen output instead.")
            return


# ------------------------------------------------------------------ threads

def watcher(term):
    last_sent = last_seen = term.snapshot()
    changed_at = first_change = None
    while True:
        time.sleep(POLL)
        cur = term.snapshot()
        now = time.time()
        if cur != last_seen:
            last_seen, changed_at = cur, now
            first_change = first_change or now
        if changed_at is None:
            continue
        if now - changed_at >= SETTLE or now - first_change >= MAX_WAIT:
            if not state["paused"]:
                if state["stream"]:
                    diff = new_lines(last_sent, cur)
                    if diff.strip():
                        send_block(CHAT_ID, diff)
                screen = term.visible()
                menu = find_menu(screen)
                if menu and claim_menu(menu[0]):
                    send_menu(CHAT_ID, menu[0])
                elif not menu:
                    with menu_lock:
                        state["menu"] = None
                effort = find_effort(screen)
                if effort and not state["effort_shown"]:
                    state["effort_shown"] = True
                    send_effort(effort)
                elif not effort:
                    state["effort_shown"] = False
            last_sent = cur
            changed_at = first_change = None


def idle_watch(term):
    """Stop the program after IDLE_HOURS without you doing anything (warn first)."""
    limit = IDLE_HOURS * 3600
    while not state["exited"]:
        time.sleep(IDLE_CHECK)
        idle = time.time() - state["last_activity"]
        if idle >= limit:
            state["idle_stop"] = True
            send_text(CHAT_ID, f"💤 Nothing from you for {fmt_hours(IDLE_HOURS)} — stopping the program.")
            stop_child(term)
            return
        if idle >= limit - IDLE_WARN and not state["idle_warned"]:
            state["idle_warned"] = True
            mins = max(1, round((limit - idle) / 60))
            send_text(CHAT_ID, f"⏳ Stopping in {mins} min (idle). Tap below or send anything to keep it running.",
                      reply_markup={"inline_keyboard": [[{"text": "Keep running", "callback_data": "idle:keep"}]]})


def fmt_hours(h):
    return f"{h:g} hour{'s' if h != 1 else ''}" if h >= 1 else f"{round(h * 60)} min"


def reap_child(term):
    """Wait for the program to end; if it won't, escalate so we never hang.

    An interactive shell can ignore SIGHUP, which used to leave tg_rc stuck
    in waitpid forever after `pkill -f tg_rc.py`.
    """
    def wait_for(seconds):
        end = time.time() + seconds
        while True:
            try:
                done, status = os.waitpid(term.pid, os.WNOHANG)
            except ChildProcessError:
                return 0
            if done:
                return status
            if time.time() >= end:
                return None
            time.sleep(0.1)

    status = wait_for(2)  # a normally-exiting program finishes on its own
    if status is not None:
        return status
    try:
        os.close(term.fd)  # hang up the terminal, like closing the window
    except OSError:
        pass
    for sig, seconds in ((signal.SIGHUP, 2), (signal.SIGTERM, 2), (signal.SIGKILL, 5)):
        try:
            os.kill(term.pid, sig)
        except ProcessLookupError:
            pass
        status = wait_for(seconds)
        if status is not None:
            return status
    log("child would not exit even after SIGKILL")
    return 0


def stop_child(term):
    for sig, wait in ((signal.SIGHUP, 10), (signal.SIGTERM, 5), (signal.SIGKILL, 0)):
        if state["exited"]:
            return
        try:
            os.kill(term.pid, sig)
        except ProcessLookupError:
            return
        end = time.time() + wait
        while time.time() < end and not state["exited"]:
            time.sleep(0.2)


def handle(term, msg):
    chat_id = str(msg["chat"]["id"])
    text = msg.get("text")
    if not CHAT_ID and msg["chat"].get("type") == "private":
        send_text(chat_id, f"Your chat id is <code>{chat_id}</code>.\n"
                           f"Put <code>TELEGRAM_CHAT_ID = \"{chat_id}\"</code> at the top of tg_rc.py and restart.")
        return
    if not CHAT_ID:
        return
    if not is_owner(msg.get("from", {}), msg["chat"]):
        warn_stranger(msg.get("from", {}))
        return  # ignore everyone else
    touch()

    if msg.get("voice"):
        threading.Thread(target=handle_voice, args=(msg,), daemon=True).start()
        return
    media = media_of(msg)
    if media:
        threading.Thread(target=handle_upload, args=(term, msg, media), daemon=True).start()
        return
    if not text:
        return

    if text in QUICK_SEND:
        term.write(QUICK_SEND[text])
        return
    if text in QUICK_TYPE:
        term.type_text(QUICK_TYPE[text])
        return
    if text == QUICK_SCREEN:
        text = "/screen"

    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()  # /screen@MyBot -> /screen

    if cmd in ("/start", "/help"):
        send_text(chat_id, HELP + ("\n\n<i>This topic is one session. /new, /list and /stop are in General.</i>"
                                   if THREAD else ""))
    elif THREAD and cmd in ("/new", "/list", "/stop", "/setup"):
        send_text(chat_id, f"<code>{cmd}</code> works in the General topic. Here, everything goes to this session.")
    elif cmd == "/screen":
        s = term.visible()
        send_block(chat_id, s) if s.strip() else send_text(chat_id, "(screen is empty)")
    elif cmd == "/menu":
        menu = find_menu(term.visible())
        if menu:
            with menu_lock:
                state["menu"] = menu[0]
            send_menu(chat_id, menu[0])
        else:
            send_text(chat_id, "No menu on screen right now.")
    elif cmd == "/keys":
        state["keys"] = not state["keys"]
        if state["keys"]:
            send_text(chat_id, "⌨️ Quick keys on.", reply_markup=quick_keyboard(state["claude"]))
        else:
            send_text(chat_id, "⌨️ Quick keys hidden. /keys brings them back.",
                      reply_markup={"remove_keyboard": True})
    elif cmd == "/stream":
        a = arg.strip().lower()
        state["stream"] = (a == "on") if a in ("on", "off") else not state["stream"]
        send_text(chat_id, "📜 Raw screen output " + ("on." if state["stream"] else "off."))
    elif cmd == "/get":
        threading.Thread(target=cmd_get, args=(arg,), daemon=True).start()
    elif cmd == "/raw":
        term.type_text(arg, enter=False)
    elif cmd in KEYS:
        term.write(KEYS[cmd])
    elif cmd == "/pause":
        state["paused"] = True
        send_text(chat_id, "⏸ Output paused. /resume to continue.")
    elif cmd == "/resume":
        state["paused"] = False
        send_text(chat_id, "▶️ Output resumed.")
    elif pick_by_text(term, text):
        pass
    elif text.startswith("//"):
        term.type_text(text[1:])
    else:
        term.type_text(text)


def on_callback(term, cb):
    if not is_owner(cb.get("from", {}), cb.get("message", {}).get("chat", {})):
        return
    touch()
    data = cb.get("data") or ""
    if data.startswith("menu:"):
        press_option(term, cb)
    elif data.startswith("eff:"):
        press_effort(term, cb)
    elif data.startswith("voice:"):
        press_voice(term, cb)
    elif data == "idle:keep":
        answer(cb, "👍 Staying on")
        api("editMessageText", chat_id=CHAT_ID, message_id=cb["message"]["message_id"],
            text="👍 Staying on.")
    else:
        answer(cb)


def describe(msg):
    if msg.get("text"):
        return msg["text"]
    kind = next((k for k in ("photo", "voice", "document", "video", "audio") if msg.get(k)), "message")
    return f"({kind})" + (f" {msg['caption']}" if msg.get("caption") else "")


def report_skipped(skipped):
    """Tell the user which messages were ignored because they predate this run."""
    if not skipped or not CHAT_ID:
        return
    shown = "\n".join(f"• {html.escape(t[:60] + ('…' if len(t) > 60 else ''))}" for t in skipped[:10])
    more = f"\n…and {len(skipped) - 10} more" if len(skipped) > 10 else ""
    n = len(skipped)
    send_text(CHAT_ID, f"⏭ Skipped {n} message{'s' if n != 1 else ''} sent while I was offline:\n"
                       f"{shown}{more}\nResend anything you still want.")


OFFSET_FILE = os.path.join(HOME, ".tg_rc.offset")
BOT_ID = TOKEN.split(":")[0]


def load_offset():
    try:
        with open(OFFSET_FILE) as f:
            return json.load(f).get(BOT_ID)
    except Exception:
        return None


def save_offset(offset):
    try:
        with open(OFFSET_FILE) as f:
            data = json.load(f)
    except Exception:
        data = {}
    data[BOT_ID] = offset
    with open(OFFSET_FILE, "w") as f:
        json.dump(data, f)


def telegram_loop(term, started_at):
    offset = load_offset()  # updates below this were already handled by an earlier run
    while True:
        params = {"timeout": 30, "allowed_updates": ["message", "callback_query"]}
        if offset:
            params["offset"] = offset
        res = api("getUpdates", **params)
        if not res.get("ok"):
            time.sleep(3)
            continue
        skipped = []
        for upd in res["result"]:
            offset = upd["update_id"] + 1
            msg = upd.get("message")
            if msg and msg.get("date", 0) < started_at:
                # Sent while the bot wasn't running: don't type it into this session.
                if is_owner(msg.get("from", {}), msg["chat"]):
                    skipped.append(describe(msg))
                continue
            process_update(term, upd)
        if res["result"]:
            save_offset(offset)
        report_skipped(skipped)


def process_update(term, upd):
    if "message" in upd:
        try:
            handle(term, upd["message"])
        except Exception as e:
            log(f"handle: {e!r}")
    elif "callback_query" in upd:
        try:
            on_callback(term, upd["callback_query"])
        except Exception as e:
            log(f"button: {e!r}")


# ------------------------------------------------------------------ helper (multi-session)
#
#   tg_rc.py --daemon      the helper: the ONLY process that reads Telegram. It
#                          routes each forum topic's messages to its session and
#                          runs /new /list /stop /setup in the General topic.
#   tg_rc.py --session N   one session, in its own Terminal window, bound to
#                          topic N (0 = the private chat). Started by /new, or
#                          automatically by `./run claude` while the helper runs.
#
# Sessions talk to the helper over a unix socket in ~/.tg_rc (0700), one JSON
# object per line.

RC_DIR = os.path.join(HOME, ".tg_rc")
HELPER_SOCK = os.path.join(RC_DIR, "helper.sock")
STATE_FILE = os.path.join(RC_DIR, "state.json")
LAUNCH_DIR = os.path.join(RC_DIR, "launch")
LOCK_FILE = os.path.join(HOME, ".tg_rc.lock")
LABEL = "com.tg-rc.helper"
PLIST = os.path.join(HOME, "Library", "LaunchAgents", LABEL + ".plist")
PENDING_TIMEOUT = 45   # a /new window that hasn't checked in by then failed to start
TOPIC_COLORS = [7322096, 16766590, 13338331, 9367192, 16749490, 16478047]

GROUP_HELP = """<b>Claude sessions</b>
/new [folder] [name] - open Claude in a new Terminal window, with its own topic here
/new shell [folder] - a plain shell instead of Claude
/list - running sessions
/stop &lt;name&gt; - stop one (<code>/stop all</code> stops every session)
/setup - link this group (only needed once)

Each session gets its own topic: type there to talk to it. Running
<code>./run claude</code> on the Mac also gets a topic.
Folders are relative to your home folder: <code>/new projects/api</code>"""


def ensure_rc_dir():
    os.makedirs(RC_DIR, mode=0o700, exist_ok=True)
    os.chmod(RC_DIR, 0o700)


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(data):
    ensure_rc_dir()
    tmp = STATE_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, STATE_FILE)


def jline(obj):
    return (json.dumps(obj) + "\n").encode()


def helper_connect(timeout=3):
    """A socket to the running helper, or None if it isn't running."""
    if not os.path.exists(HELPER_SOCK):
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(HELPER_SOCK)
    except OSError:
        s.close()
        return None
    return s


def helper_request(s, obj, timeout=30):
    """Send one request and read one reply line."""
    s.settimeout(timeout)
    s.sendall(jline(obj))
    buf = b""
    while not buf.endswith(b"\n"):
        b = s.recv(65536)
        if not b:
            break
        buf += b
    return json.loads(buf or b"{}")


def short_path(p):
    return "~" + p[len(HOME):] if p == HOME or p.startswith(HOME + os.sep) else p


def fmt_dur(sec):
    sec = int(max(0, sec))
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m"
    return f"{sec // 3600}h {sec % 3600 // 60}m"


def topic_link(group, tid):
    g = str(group)
    return f"https://t.me/c/{g[4:]}/{tid}" if g.startswith("-100") and tid else None


class HelperLink:
    """Session side of the helper connection: receives routed updates, reports activity."""

    def __init__(self, sock, hello):
        self.sock = sock
        self.hello = hello            # re-sent (as "register") if we have to reconnect
        self.wlock = threading.Lock()
        self.last_report = 0.0
        self.closed = False

    def send(self, obj):
        try:
            with self.wlock:
                self.sock.sendall(jline(obj))
            return True
        except OSError:
            return False

    def activity(self):
        now = time.time()
        if now - self.last_report > 20:
            self.last_report = now
            self.send({"op": "activity", "t": now})

    def start(self, term):
        threading.Thread(target=self._run, args=(term,), daemon=True).start()

    def _run(self, term):
        while not state["exited"] and not self.closed:
            try:
                self.sock.settimeout(None)
                f = self.sock.makefile("rb")
                for line in f:
                    msg = json.loads(line)
                    op = msg.get("op")
                    if op == "update":
                        process_update(term, msg["update"])
                    elif op == "stop":
                        threading.Thread(target=stop_child, args=(term,), daemon=True).start()
            except Exception as e:
                log(f"helper link: {e!r}")
            if state["exited"] or self.closed:
                return
            self._reconnect()

    def _reconnect(self):
        """The helper went away (restarted?): keep the program running and re-attach when it's back."""
        log("helper link lost; reconnecting")
        while not state["exited"] and not self.closed:
            time.sleep(3)
            s = helper_connect()
            if not s:
                continue
            try:
                reply = helper_request(s, dict(self.hello, op="register"), timeout=15)
            except Exception:
                s.close()
                continue
            if reply.get("ok"):
                with self.wlock:
                    self.sock = s
                log("helper link restored")
                return
            s.close()

    def bye(self):
        self.closed = True
        self.send({"op": "bye"})
        try:
            self.sock.close()
        except OSError:
            pass


def default_shell():
    try:
        import pwd
        return os.environ.get("SHELL") or pwd.getpwuid(os.getuid()).pw_shell or "/bin/zsh"
    except Exception:
        return "/bin/zsh"


def launch_window(cwd, args):
    """Open a new Terminal window running `run <args>` in cwd. Returns (ok, error).

    Uses a self-deleting .command file opened with `open -a Terminal`, which needs
    no Automation permission; falls back to AppleScript.
    """
    ensure_rc_dir()
    os.makedirs(LAUNCH_DIR, mode=0o700, exist_ok=True)
    cmd = " ".join(shlex.quote(a) for a in [os.path.join(SCRIPT_DIR, "run")] + args)
    path = os.path.join(LAUNCH_DIR, f"tg_rc-{uuid.uuid4().hex[:10]}.command")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(fd, "w") as f:
        f.write(f'#!/bin/sh\nrm -f "$0"\ncd {shlex.quote(cwd)} || exit 1\nclear\nexec {cmd}\n')
    errors = []
    try:
        r = subprocess.run(["open", "-a", "Terminal", path], capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            return True, ""
        errors.append((r.stderr or r.stdout).strip())
    except Exception as e:
        errors.append(repr(e))
    try:
        os.remove(path)
    except OSError:
        pass
    shell_cmd = f"cd {shlex.quote(cwd)} && clear && exec {cmd}"
    script = 'tell application "Terminal"\nactivate\ndo script "%s"\nend tell' % (
        shell_cmd.replace("\\", "\\\\").replace('"', '\\"'))
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=30)
        if r.returncode == 0:
            return True, ""
        errors.append((r.stderr or r.stdout).strip())
    except Exception as e:
        errors.append(repr(e))
    return False, " / ".join(e for e in errors if e) or "unknown error"


LAUNCHER = launch_window   # tests swap this for one that uses a pseudo-terminal


class Daemon:
    def __init__(self):
        self.lock = threading.RLock()
        self.sessions = {}   # topic id (0 = private chat) -> session info
        self.pending = {}    # topic id -> {name, cwd, program, at, reply_to}
        self.state = load_state()
        self.color = 0
        self.strangers = set()
        self.started_at = int(time.time())
        global GROUP_ID
        GROUP_ID = self.state.get("group")

    # -- telegram helpers
    @property
    def group(self):
        return self.state.get("group")

    def reply(self, msg, text, **extra):
        chat = msg["chat"]["id"]
        if msg.get("is_topic_message") and msg.get("message_thread_id"):
            extra.setdefault("message_thread_id", msg["message_thread_id"])
        return send_text(chat, text, **extra)

    def notify(self, text, **extra):
        """A notice for the owner: General topic of the group, else the private chat."""
        if self.group:
            return send_text(self.group, text, **extra)
        if CHAT_ID:
            return send_text(CHAT_ID, text, **extra)

    def warn_stranger(self, user):
        uid = str(user.get("id"))
        if not CHAT_ID or uid in self.strangers or uid == CHAT_ID:
            return
        self.strangers.add(uid)
        who = "@" + user["username"] if user.get("username") else user.get("first_name", "someone")
        self.notify(f"🚫 Ignored {html.escape(who)} (id <code>{uid}</code>). Only you can control this bot.")

    # -- sessions
    def unique_name(self, name):
        with self.lock:
            taken = {s["name"].lower() for s in self.sessions.values()} | \
                    {p["name"].lower() for p in self.pending.values()}
        base, n = name, 2
        while name.lower() in taken:
            name = f"{base}-{n}"
            n += 1
        return name

    def new_topic(self, name):
        """Create a forum topic; (topic id, None) or (None, error)."""
        color = TOPIC_COLORS[self.color % len(TOPIC_COLORS)]
        self.color += 1
        r = api("createForumTopic", chat_id=self.group, name=name[:128], icon_color=color)
        tid = (r.get("result") or {}).get("message_thread_id") if r.get("ok") else None
        if not tid:
            return None, r.get("description") or "Telegram didn't create the topic"
        return tid, None

    def close_topic(self, tid, note=None):
        if not tid or not self.group:
            return
        if note:
            send_text(self.group, note, message_thread_id=tid)
        api("closeForumTopic", chat_id=self.group, message_thread_id=tid)

    def route(self, tid, upd):
        with self.lock:
            s = self.sessions.get(tid)
        if not s:
            return False
        try:
            with s["wlock"]:
                s["conn"].sendall(jline({"op": "update", "update": upd}))
            s["last"] = time.time()
            return True
        except OSError:
            return False

    # -- socket server
    def serve(self):
        ensure_rc_dir()
        try:
            os.unlink(HELPER_SOCK)  # stale socket from a previous run (we hold the lock)
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(HELPER_SOCK)
        os.chmod(HELPER_SOCK, 0o600)
        srv.listen(32)
        self.srv = srv
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._conn, args=(conn,), daemon=True).start()

    def _conn(self, conn):
        key, clean = None, False
        f = conn.makefile("rb")
        try:
            first = f.readline()
            if not first:
                return
            hello = json.loads(first)
            op = hello.get("op")
            if op == "status":
                conn.sendall(jline(self.status()))
                return
            if op == "create":
                reply = self.create_local(hello)
            elif op == "register":
                reply = self.register(hello)
            else:
                reply = {"ok": False, "error": f"unknown request {op!r}"}
            conn.sendall(jline(reply))
            if not reply.get("ok"):
                return
            key = reply["topic"]
            with self.lock:
                old = self.sessions.get(key)
                self.sessions[key] = {
                    "conn": conn, "wlock": threading.Lock(), "name": reply["name"],
                    "cwd": hello.get("cwd", ""), "program": hello.get("program", ""),
                    "pid": hello.get("pid"), "started": (old or {}).get("started", time.time()),
                    "last": time.time()}
                self.pending.pop(key, None)
            for line in f:
                m = json.loads(line)
                if m.get("op") == "activity":
                    with self.lock:
                        if key in self.sessions:
                            self.sessions[key]["last"] = float(m.get("t") or time.time())
                elif m.get("op") == "bye":
                    clean = True
                    break
        except Exception as e:
            log(f"helper conn: {e!r}")
        finally:
            try:
                conn.close()
            except OSError:
                pass
            if key is not None:
                with self.lock:
                    mine = self.sessions.get(key, {}).get("conn") is conn
                    if mine:
                        del self.sessions[key]
                if mine:
                    self.close_topic(key, None if clean else
                                     "⚠️ This session ended unexpectedly. /new in General to start another.")

    def register(self, hello):
        """A session window checking in for a topic /new created (or re-attaching after a helper restart)."""
        tid = int(hello.get("topic") or 0)
        if tid and not self.group:
            return {"ok": False, "error": "no group is linked; send /setup in your Telegram group"}
        with self.lock:
            live = self.sessions.get(tid)
            if live and live.get("pid") != hello.get("pid"):
                return {"ok": False, "error": f"topic {tid} already has a running session ({live['name']})"}
            name = (self.pending.get(tid) or {}).get("name") or hello.get("name") or "session"
        return {"ok": True, "topic": tid, "group": self.group if tid else None, "name": name}

    def create_local(self, hello):
        """`./run claude` typed on the Mac while the helper runs: give it a topic of its own."""
        name = self.unique_name(clean_name(hello.get("name") or "session"))
        if self.group:
            tid, err = self.new_topic(name)
            if not tid:
                return {"ok": False, "error": f"couldn't create a topic: {err}. Check the bot is an admin "
                                              f"with 'Manage Topics' (send /setup in the group)."}
            with self.lock:
                self.pending[tid] = {"name": name, "at": time.time()}
            return {"ok": True, "topic": tid, "group": self.group, "name": name}
        with self.lock:
            if 0 in self.sessions:
                return {"ok": False, "error": "a session is already using your private chat with the bot. "
                                              "To run several, link a group with Topics: send /setup in it."}
        return {"ok": True, "topic": 0, "group": None, "name": name}

    def status(self):
        with self.lock:
            sessions = [{"topic": k, "name": s["name"], "cwd": s["cwd"], "program": s["program"],
                         "pid": s["pid"], "up": time.time() - s["started"], "idle": time.time() - s["last"]}
                        for k, s in self.sessions.items()]
        return {"ok": True, "pid": os.getpid(), "group": self.group, "title": self.state.get("title"),
                "sessions": sessions}

    # -- commands (General topic / private chat)
    def command(self, msg, text):
        cmd, _, arg = text.strip().partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd in ("/start", "/help"):
            self.reply(msg, GROUP_HELP if self.group else
                       GROUP_HELP + "\n\n⚠️ No group linked yet: send /setup in your group (Topics on, bot as admin).")
        elif cmd == "/new":
            threading.Thread(target=self.cmd_new, args=(msg, arg), daemon=True).start()
        elif cmd in ("/list", "/sessions"):
            self.cmd_list(msg)
        elif cmd == "/stop":
            self.cmd_stop(msg, arg)
        elif cmd == "/setup":
            self.reply(msg, "Send /setup in the group you want to use (Topics on, the bot as an admin).")
        else:
            where = "This is the control topic." if msg["chat"].get("type") != "private" else "No session is running here."
            self.reply(msg, f"{where} <code>/new [folder]</code> starts Claude in a new topic, "
                            f"<code>/list</code> shows sessions. /help for more.")

    def cmd_new(self, msg, arg):
        try:
            toks = shlex.split(arg)
        except ValueError:
            toks = arg.split()
        shell = bool(toks) and toks[0].lower() in ("shell", "--shell")
        if shell:
            toks = toks[1:]
        path = os.path.abspath(os.path.join(HOME, os.path.expanduser(toks[0] if toks else "~")))
        if not os.path.isdir(path):
            self.reply(msg, f"❌ No folder <code>{html.escape(short_path(path))}</code> on the Mac.")
            return
        name = self.unique_name(clean_name(" ".join(toks[1:]) or os.path.basename(path) or "home"))
        if self.group:
            tid, err = self.new_topic(name)
            if not tid:
                self.reply(msg, f"❌ Couldn't create a topic: {html.escape(err)}\n"
                                f"The bot needs to be an admin with <b>Manage Topics</b>. /setup checks this.")
                return
        else:
            with self.lock:
                busy = 0 in self.sessions or 0 in self.pending
            if busy:
                self.reply(msg, "A session is already running in this chat. To run several at once, "
                                "link a group with Topics: send /setup in it.")
                return
            tid = 0
        program = [] if shell else ["claude"]
        with self.lock:
            self.pending[tid] = {"name": name, "cwd": path, "at": time.time(), "msg": msg}
        ok, err = LAUNCHER(path, ["--session", str(tid), "--name", name] + program)
        what = "a shell" if shell else "Claude"
        if not ok:
            manual = " ".join(shlex.quote(a) for a in
                              [os.path.join(SCRIPT_DIR, "run"), "--session", str(tid), "--name", name] + program)
            self.reply(msg, f"❌ Couldn't open a Terminal window ({html.escape(err)}).\n"
                            f"On the Mac, run:\n<pre>cd {html.escape(shlex.quote(path))} && "
                            f"{html.escape(manual)}</pre>")
            return
        where = f" → <a href=\"{topic_link(self.group, tid)}\">{html.escape(name)}</a>" if topic_link(self.group, tid) else ""
        self.reply(msg, f"🚀 Opening {what} in <code>{html.escape(short_path(path))}</code>{where}")
        threading.Thread(target=self._pending_check, args=(tid, msg), daemon=True).start()

    def _pending_check(self, tid, msg):
        time.sleep(PENDING_TIMEOUT)
        with self.lock:
            p = self.pending.get(tid)
            if not p or p.get("msg") is not msg:
                return
            del self.pending[tid]
        self.reply(msg, f"⚠️ <b>{html.escape(p['name'])}</b> didn't start within {PENDING_TIMEOUT}s. "
                        f"Is the Mac awake and logged in? Check the Terminal window for errors.")
        self.close_topic(tid)

    def cmd_list(self, msg):
        st = self.status()
        with self.lock:
            pending = [p["name"] for p in self.pending.values()]
        if not st["sessions"] and not pending:
            self.reply(msg, "No sessions running. <code>/new [folder]</code> starts one.")
            return
        lines = []
        for s in sorted(st["sessions"], key=lambda s: -s["up"]):
            prog = os.path.basename((s["program"] or "shell").split()[0])
            link_ = topic_link(self.group, s["topic"])
            name = f'<a href="{link_}">{html.escape(s["name"])}</a>' if link_ else f"<b>{html.escape(s['name'])}</b>"
            lines.append(f"• {name} · {html.escape(prog)} in <code>{html.escape(short_path(s['cwd']))}</code>\n"
                         f"   up {fmt_dur(s['up'])} · idle {fmt_dur(s['idle'])}")
        lines += [f"• <b>{html.escape(n)}</b> · starting…" for n in pending]
        self.reply(msg, "<b>Sessions</b>\n" + "\n".join(lines))

    def cmd_stop(self, msg, arg):
        name = arg.strip().lower()
        if not name:
            self.reply(msg, "Which one? <code>/stop name</code> (see /list), or <code>/stop all</code>.")
            return
        with self.lock:
            targets = [(k, s) for k, s in self.sessions.items() if name == "all" or s["name"].lower() == name]
        if not targets:
            self.reply(msg, f"No session called <b>{html.escape(arg.strip())}</b>. /list shows them.")
            return
        for _k, s in targets:
            try:
                with s["wlock"]:
                    s["conn"].sendall(jline({"op": "stop"}))
            except OSError:
                pass
        self.reply(msg, "🛑 Stopping " + ", ".join(f"<b>{html.escape(s['name'])}</b>" for _k, s in targets) + "…")

    def cmd_setup(self, msg):
        user = msg.get("from", {})
        uid = str(user.get("id"))
        chat = msg["chat"]
        if not CHAT_ID or uid != CHAT_ID:
            note = "" if not CHAT_ID else "\nRight now a different id is set, so I'm not taking commands from you."
            self.reply(msg, f"Your Telegram user id is <code>{uid}</code>.{note}\n"
                            f"To control this bot, put <code>TELEGRAM_CHAT_ID = \"{uid}\"</code> at the top of "
                            f"tg_rc.py, run <code>./run --restart</code> on the Mac, then send /setup here again.")
            return
        problems = []
        info = api("getChat", chat_id=chat["id"]).get("result") or {}
        src = info or chat   # getChat is authoritative; the message's copy is a fallback
        if src.get("type") != "supergroup" or not src.get("is_forum"):
            problems.append("turn on <b>Topics</b> (group info → Edit → Topics)")
        me = api("getMe").get("result") or {}
        member = api("getChatMember", chat_id=chat["id"], user_id=me.get("id")).get("result") or {}
        if member.get("status") != "administrator":
            problems.append("make the bot an <b>admin</b> (Edit → Administrators → Add Admin)")
        else:
            if not member.get("can_manage_topics"):
                problems.append("give the bot <b>Manage Topics</b>")
            if not member.get("can_delete_messages"):
                problems.append("give the bot <b>Delete Messages</b> (optional)")
        blocking = [p for p in problems if "optional" not in p]
        if blocking:
            self.reply(msg, "Almost there. Please:\n" + "\n".join(f"• {p}" for p in problems) +
                       "\nthen send /setup again.")
            return
        global GROUP_ID
        old = self.group
        self.state.update(group=chat["id"], title=chat.get("title") or info.get("title") or "")
        save_state(self.state)
        GROUP_ID = chat["id"]
        extra = ("\nThe previously linked group is no longer used." if old and str(old) != str(chat["id"]) else "")
        tip = ("\n(Optional: " + problems[0] + ".)") if problems else ""
        self.reply(msg, f"✅ Linked <b>{html.escape(self.state['title'] or 'this group')}</b>. "
                        f"Your id {uid} is the only one I'll obey here.{extra}{tip}\n\n" + GROUP_HELP)

    # -- telegram updates
    def handle_update(self, upd):
        if "callback_query" in upd:
            cb = upd["callback_query"]
            m = cb.get("message") or {}
            if not is_owner(cb.get("from", {}), m.get("chat", {})):
                self.warn_stranger(cb.get("from", {}))
                return
            tid = m.get("message_thread_id") if m.get("chat", {}).get("type") != "private" else 0
            if not self.route(tid if tid is not None else -1, upd):
                api("answerCallbackQuery", callback_query_id=cb["id"], text="This session has ended.")
            return
        msg = upd.get("message")
        if not msg:
            return
        chat, user = msg["chat"], msg.get("from", {})
        if str(chat.get("id")) == str(self.group) and msg.get("migrate_to_chat_id"):
            self.state["group"] = msg["migrate_to_chat_id"]   # group upgraded to a supergroup
            save_state(self.state)
            global GROUP_ID
            GROUP_ID = self.state["group"]
            return
        text = msg.get("text") or ""
        if chat.get("type") == "private":
            if not CHAT_ID:
                send_text(chat["id"], f"Your chat id is <code>{chat['id']}</code>.\nPut <code>TELEGRAM_CHAT_ID = "
                                      f"\"{chat['id']}\"</code> at the top of tg_rc.py and run "
                                      f"<code>./run --restart</code>.")
                return
            if not is_owner(user, chat):
                self.warn_stranger(user)
                return
            cmd = text.split(" ")[0].split("@")[0].lower()
            if 0 in self.sessions and cmd not in ("/new", "/list", "/sessions", "/stop"):
                self.route(0, upd)
            elif text.startswith("/") or not (0 in self.sessions):
                self.command(msg, text) if text else None
            return
        if chat.get("type") not in ("group", "supergroup"):
            return
        if text.split(" ")[0].split("@")[0].lower() == "/setup":
            self.cmd_setup(msg)
            return
        if str(chat.get("id")) != str(self.group):
            return   # not our group
        if not is_owner(user, chat):
            if user.get("id") and not user.get("is_bot"):
                self.warn_stranger(user)
            return
        tid = msg.get("message_thread_id")
        if tid is not None and self.route(tid, upd):
            return
        if msg.get("is_topic_message"):
            if text or media_of(msg) or msg.get("voice"):
                self.reply(msg, "This session has ended. Send <code>/new</code> in General to start another.")
            return
        if text:
            self.command(msg, text)

    def poll(self):
        offset = load_offset()
        while True:
            res = api("getUpdates", timeout=30, allowed_updates=["message", "callback_query"],
                      **({"offset": offset} if offset else {}))
            if not res.get("ok"):
                time.sleep(3)
                continue
            skipped = []
            for upd in res["result"]:
                offset = upd["update_id"] + 1
                msg = upd.get("message")
                if msg and msg.get("date", 0) < self.started_at:
                    if is_owner(msg.get("from", {}), msg["chat"]) and (msg.get("text") or media_of(msg) or msg.get("voice")):
                        skipped.append(describe(msg))
                    continue
                try:
                    self.handle_update(upd)
                except Exception as e:
                    log(f"helper update: {e!r}")
            if res["result"]:
                save_offset(offset)
            if skipped and CHAT_ID:
                n = len(skipped)
                shown = "\n".join(f"• {html.escape(t[:60] + ('…' if len(t) > 60 else ''))}" for t in skipped[:10])
                more = f"\n…and {n - 10} more" if n > 10 else ""
                self.notify(f"⏭ Skipped {n} message{'s' if n != 1 else ''} sent while I was offline:\n"
                            f"{shown}{more}\nResend anything you still want.")


def clean_name(name):
    name = re.sub(r"[^\w .\-]", "", name or "").strip()[:32]
    return name or "session"


HELPER_COMMANDS = [("new", "Start a session: /new folder"), ("list", "Running sessions"),
                   ("stop", "Stop a session: /stop name"), ("setup", "Link this group")]


def daemon_main():
    ensure_rc_dir()
    log(f"helper starting (pid {os.getpid()})")
    if not TOKEN:
        log("helper: TELEGRAM_BOT_TOKEN is not set; waiting")
        time.sleep(3600)
        sys.exit(1)
    global _lock
    _lock = open(LOCK_FILE, "w")
    said = False
    while True:  # a standalone ./run may hold the lock; wait for it rather than fight over Telegram
        try:
            fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if not said:
                log("helper: another tg_rc is running; waiting for it to stop")
                said = True
            time.sleep(10)
    delay = 5
    while not api("getMe").get("ok"):   # no network yet (e.g. just after login)
        time.sleep(delay)
        delay = min(delay * 2, 300)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    d = Daemon()
    d.serve()
    api("setMyCommands", commands=[{"command": c, "description": t} for c, t in HELPER_COMMANDS + BOT_COMMANDS])
    for f in os.listdir(LAUNCH_DIR) if os.path.isdir(LAUNCH_DIR) else []:
        try:   # .command files whose window never opened
            p = os.path.join(LAUNCH_DIR, f)
            if time.time() - os.path.getmtime(p) > 3600:
                os.remove(p)
        except OSError:
            pass
    if d.group and time.time() - float(d.state.get("online_notice", 0)) > 600:
        d.state["online_notice"] = time.time()
        save_state(d.state)
        d.notify("🟢 Helper is online. <code>/new [folder]</code> starts a session.")
    try:
        d.poll()
    finally:
        try:
            os.unlink(HELPER_SOCK)
        except OSError:
            pass


# ------------------------------------------------------------------ install (launchd)

def _launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def cmd_install():
    import plistlib
    claude = shutil.which("claude")
    path = []
    for p in ([os.path.dirname(claude)] if claude else []) + ["/opt/homebrew/bin", "/usr/local/bin",
                                                             "/usr/bin", "/bin", "/usr/sbin", "/sbin"]:
        if p not in path:
            path.append(p)
    plist = {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, os.path.abspath(__file__), "--daemon"],
        "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
        "ProcessType": "Interactive", "WorkingDirectory": HOME,
        "StandardOutPath": LOG_FILE, "StandardErrorPath": LOG_FILE,
        "EnvironmentVariables": {"PATH": ":".join(path), "HOME": HOME, "LANG": "en_US.UTF-8"},
    }
    os.makedirs(os.path.dirname(PLIST), exist_ok=True)
    with open(PLIST, "wb") as f:
        plistlib.dump(plist, f)
    uid = os.getuid()
    _launchctl("bootout", f"gui/{uid}/{LABEL}")
    r = _launchctl("bootstrap", f"gui/{uid}", PLIST)
    if r.returncode != 0:
        sys.exit(f"launchctl couldn't start the helper: {(r.stderr or r.stdout).strip()}")
    print(f"✅ Helper installed: it starts automatically when you log in.\n   ({PLIST})")
    if not claude:
        print("   ⚠️  `claude` isn't on your PATH here, so /new may not find it.")
    with open(LOCK_FILE, "a") as lf:
        try:
            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lf, fcntl.LOCK_UN)
        except OSError:
            print("   ⚠️  Another tg_rc is running; the helper takes over once it stops (pkill -f tg_rc.py).")
    print("Next: send /setup in your Telegram group, then /new [folder].")


def cmd_uninstall():
    _launchctl("bootout", f"gui/{os.getuid()}/{LABEL}")
    try:
        os.remove(PLIST)
        print("Helper removed. Running sessions keep going; ./run works on its own again.")
    except FileNotFoundError:
        print("The helper wasn't installed.")


def cmd_restart():
    r = _launchctl("kickstart", "-k", f"gui/{os.getuid()}/{LABEL}")
    print("Helper restarted." if r.returncode == 0 else
          f"Couldn't restart the helper ({(r.stderr or r.stdout).strip()}). Is it installed? ./run --install")


def cmd_status():
    installed = os.path.exists(PLIST)
    r = _launchctl("print", f"gui/{os.getuid()}/{LABEL}")
    m = re.search(r"\bstate = (\w+)", r.stdout or "")
    print(f"Helper: {'installed' if installed else 'not installed'}"
          + (f", launchd state: {m.group(1)}" if m else ""))
    s = helper_connect()
    if not s:
        print("Not reachable (not running). ./run works on its own in this case.")
        return
    try:
        st = helper_request(s, {"op": "status"}, timeout=5)
    finally:
        s.close()
    print(f"Running (pid {st.get('pid')}). Group: "
          + (f"{st.get('title') or st.get('group')}" if st.get("group") else "none yet (send /setup in it)"))
    for x in st.get("sessions", []):
        print(f"  • {x['name']}: {x['program'] or 'shell'} in {short_path(x['cwd'])} "
              f"(up {fmt_dur(x['up'])}, idle {fmt_dur(x['idle'])}, pid {x['pid']})")
    if not st.get("sessions"):
        print("  no sessions")


# ------------------------------------------------------------------ main

def term_size():
    try:
        s = os.get_terminal_size(sys.stdout.fileno())
        if s.columns and s.lines:
            return s.columns, s.lines
    except OSError:
        pass
    return 100, 30


BOT_COMMANDS = [
    ("screen", "Show the whole screen"), ("keys", "Show / hide quick keys"),
    ("menu", "On-screen menu as buttons"), ("get", "Send me a file: /get path"),
    ("stream", "Raw output on/off"), ("enter", "Press Enter"), ("esc", "Press Escape"),
    ("c", "Ctrl-C"), ("up", "Arrow up"), ("down", "Arrow down"), ("tab", "Press Tab"),
    ("raw", "Type without Enter"), ("pause", "Pause output"), ("resume", "Resume output"),
    ("help", "Help")]


def parse_args(args):
    """Leading tg_rc flags, then the program to run."""
    flags = {}
    while args and args[0].startswith("--"):
        a = args[0]
        if a in ("--daemon", "--install", "--uninstall", "--restart", "--status"):
            flags[a[2:]] = True
            args = args[1:]
        elif a in ("--session", "--name") and len(args) > 1:
            flags[a[2:]] = args[1]
            args = args[2:]
        else:
            break
    return flags, args


def attach_to_helper(flags, argv):
    """Join the running helper as a session (own topic). None = run standalone."""
    global DEST, THREAD, GROUP_ID, link
    s = helper_connect()
    if not s:
        if "session" in flags:
            sys.exit("The tg_rc helper isn't running, so this window can't join its topic.\n"
                     "Start it with ./run --install (or run ./run on its own).")
        return None
    hello = {"op": "register" if "session" in flags else "create",
             "topic": int(flags.get("session") or 0),
             "name": flags.get("name") or os.path.basename(START_DIR) or "home",
             "cwd": START_DIR, "program": " ".join(argv), "pid": os.getpid()}
    try:
        reply = helper_request(s, hello)
    except Exception as e:
        s.close()
        sys.exit(f"The tg_rc helper didn't answer ({e!r}). Try ./run --restart.")
    if not reply.get("ok"):
        s.close()
        sys.exit("tg_rc helper: " + str(reply.get("error")))
    THREAD = reply["topic"] or None
    GROUP_ID = reply.get("group")
    DEST = GROUP_ID if THREAD else CHAT_ID
    hello.update(topic=reply["topic"], name=reply.get("name", hello["name"]))
    link = HelperLink(s, hello)
    return reply


def main():
    flags, args = parse_args(sys.argv[1:])
    if flags.get("daemon"):
        return daemon_main()
    for f, fn in (("install", cmd_install), ("uninstall", cmd_uninstall),
                  ("restart", cmd_restart), ("status", cmd_status)):
        if flags.get(f):
            return fn()
    if os.environ.get("TG_RC_ACTIVE"):
        sys.exit("You're inside a shell that tg_rc started (it's still mirroring to Telegram).\n"
                 "Leave it with:\n\n"
                 "    exit\n\n"
                 "or stop every running copy with:\n\n"
                 "    pkill -f tg_rc.py\n\n"
                 "then start tg_rc again.")
    if not TOKEN:
        sys.exit("Set TELEGRAM_BOT_TOKEN at the top of tg_rc.py first (get one from @BotFather).")
    argv = args or [default_shell()]
    session = attach_to_helper(flags, argv) if CHAT_ID else None
    if not session:
        global _lock
        _lock = open(LOCK_FILE, "w")
        try:
            fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            sys.exit("Another tg_rc is already running (in another tab or window).\n"
                     "Stop it with:\n\n"
                     "    pkill -f tg_rc.py\n\n"
                     "then start this one again.")
    started_at = int(time.time())  # messages older than this are from before this run
    me = api("getMe")
    if not me.get("ok"):
        sys.exit(f"Couldn't reach Telegram or bad token (details in {LOG_FILE}).")

    state["claude"] = os.path.basename(argv[0]) == "claude"
    hooks = None
    if state["claude"] and CHAT_ID and "--settings" not in argv:
        hooks = HookServer(None)
    state["stream"] = STREAM_SETTING == "on" or (STREAM_SETTING not in ("on", "off") and not hooks)
    if not session:   # the helper sets the command list when it runs
        api("setMyCommands", commands=[{"command": c, "description": d} for c, d in BOT_COMMANDS])

    print(f"📱 @{me['result']['username']} is mirroring: {' '.join(argv)}")
    if session:
        print(f"   Telegram: " + (f"topic \"{session['name']}\" in your group" if THREAD else "your private chat")
              + " (via the tg_rc helper)")
    if hooks:
        print("   Claude's replies and alerts go to Telegram as clean messages"
              + ("" if state["stream"] else " (raw output off: /stream on to see it)."))
    if not pyte:
        print("   Tip: `pip3 install pyte` makes full-screen apps like Claude Code readable.")
    if not CHAT_ID:
        print("   TELEGRAM_CHAT_ID not set: message the bot to get your id, then put it at the top of tg_rc.py.")
    time.sleep(1)

    run_argv = argv
    env = {}
    if hooks:
        run_argv = [argv[0], "--settings", hooks.settings_file()] + argv[1:]
        env["TG_RC_HOOK_SOCK"] = hooks.path
    cols, rows = term_size()
    term = Term(run_argv, cols, rows, env=env)
    if hooks:
        hooks.term = term

    interactive = sys.stdin.isatty()
    old_tty = termios.tcgetattr(0) if interactive else None
    wake_r, wake_w = os.pipe()
    os.set_blocking(wake_w, False)

    def poke(*_):
        try:
            os.write(wake_w, b"x")
        except OSError:
            pass

    if interactive:
        tty.setraw(0)
        signal.signal(signal.SIGWINCH, poke)
    # `pkill tg_rc.py` should still restore your terminal and stop the program cleanly
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    touch()
    if session:
        link.start(term)   # the helper routes this topic's messages to us
    else:
        threading.Thread(target=telegram_loop, args=(term, started_at), daemon=True).start()
    if CHAT_ID:
        threading.Thread(target=watcher, args=(term,), daemon=True).start()
        extra = {"reply_markup": quick_keyboard(state["claude"])} if state["keys"] else {}
        send_text(CHAT_ID, f"🟢 Started <code>{html.escape(' '.join(argv))}</code>. /help", **extra)
        if hooks:
            threading.Thread(target=hooks_fallback, args=(term, time.time()), daemon=True).start()
        if IDLE_HOURS > 0:
            threading.Thread(target=idle_watch, args=(term,), daemon=True).start()

    fds = [term.fd, wake_r] + ([0] if interactive else [])
    try:
        while True:
            try:
                ready, _, _ = select.select(fds, [], [])
            except InterruptedError:
                continue
            if term.fd in ready:
                try:
                    data = os.read(term.fd, 65536)
                except OSError:
                    data = b""
                if not data:
                    break  # program exited
                os.write(1, data)
                term.feed(data)
            if wake_r in ready:
                os.read(wake_r, 1024)
                term.resize(*term_size())
            if 0 in ready:
                data = os.read(0, 65536)
                if data:
                    touch()
                    term.write(data)
    finally:
        state["exited"] = True
        if old_tty:
            termios.tcsetattr(0, termios.TCSADRAIN, old_tty)
        status = reap_child(term)
        code = os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else status
        if CHAT_ID:
            time.sleep(POLL + SETTLE)  # let the last output go out
            why = f" after {fmt_hours(IDLE_HOURS)} idle" if state["idle_stop"] else ""
            send_text(CHAT_ID, f"🔴 <code>{html.escape(' '.join(argv))}</code> exited ({code}){why}.",
                      # in a group the keyboard is shared by every topic, so leave it there
                      **({"reply_markup": {"remove_keyboard": True}} if state["keys"] and not THREAD else {}))
        if hooks:
            hooks.close()
        if link:
            link.bye()   # the helper closes this session's topic
        print(f"\n[tg_rc] program exited ({code})")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
