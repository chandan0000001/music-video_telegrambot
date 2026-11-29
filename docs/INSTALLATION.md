# 💻 Installation, Configuration & 24/7 Deployment Guide

[← Back to README](../README.md)

The bot is pure Python with FFmpeg and SQLite, making it compatible with Linux, macOS, Windows, and Android Termux.

---

## 📦 Cross-Platform Installation

### A. Arch Linux
```bash
# 1. Update system and install system dependencies
sudo pacman -Syu python ffmpeg sqlite git

# 2. Clone or navigate to the project directory
cd /path/to/music_bot

# 3. Create and activate a Python virtual environment
python -m venv .venv
source .venv/bin/activate

# 4. Install Python dependencies
pip install -r requirements.txt

# 5. Verify FFmpeg installation
ffmpeg -version
```

### B. Ubuntu / Debian
```bash
# 1. Update repositories and install required packages
sudo apt update && sudo apt install -y python3 python3-venv python3-pip ffmpeg sqlite3 git

# 2. Navigate to project directory
cd /path/to/music_bot

# 3. Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 4. Install dependencies
pip install -r requirements.txt
```

### C. macOS (Apple Silicon & Intel)
```bash
# 1. Install Homebrew (if not already installed)
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

# 2. Install Python and FFmpeg via Homebrew
brew install python ffmpeg sqlite

# 3. Navigate to project folder
cd /path/to/music_bot

# 4. Create and activate virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 5. Install dependencies
pip install -r requirements.txt
```

### D. Windows 10 / 11

#### Option 1: Using Windows Package Manager (`winget`)
Open **PowerShell as Administrator**:
```powershell
# 1. Install Python and FFmpeg
winget install Python.Python.3.11
winget install Gyan.FFmpeg

# 2. Close and reopen PowerShell so PATH updates, then verify:
python --version
ffmpeg -version

# 3. Navigate to your project folder
cd C:\Users\YourUsername\music_bot

# 4. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1
# (If PowerShell blocks script execution: Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser)

# 5. Install dependencies
pip install -r requirements.txt
```

#### Option 2: Manual Windows Setup
1. Download & install Python from [python.org](https://www.python.org/downloads/) (check **"Add python.exe to PATH"**).
2. Download FFmpeg from [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) (release essentials zip), extract to `C:\ffmpeg`, and add `C:\ffmpeg\bin` to System `PATH`.

### E. Android via Termux
Run the bot directly on Android without root:
```bash
# 1. Install Termux from F-Droid (do not use Google Play version)
pkg update && pkg upgrade -y
pkg install python ffmpeg clang libxml2 libxslt -y
termux-setup-storage

cd ~/music_bot
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
termux-wake-lock
```

---

## ⚙️ Bot Configuration Setup

### 1. Create Bot & Get Token via @BotFather
1. Open Telegram and message [@BotFather](https://t.me/BotFather).
2. Send `/newbot`, choose a display name and a username ending in `bot`.
3. Save the **HTTP API Token**.
4. Configure optional BotFather metadata:
   - **`/setcommands`**:
     ```text
     start - Launch the bot & main menu
     ytmusic - YouTube Music Studio Downloader
     instagram - Instagram Reels & Media Downloader
     twitter - X (Twitter) Media Downloader
     search - Search songs by title or artist
     donate - Support the bot via INR UPI
     referral - Invite Friends & Earn VIP
     coupon - Redeem Coupon or Promo Code
     history - View your search & download records
     help - Bot guide & supported media formats
     about - Architecture & bot specifications
     admin - Administrator control panel
     ```
   - **`/setinline`**: Set placeholder to `Search songs, artists, or paste links...`
   - **`/setdescription`**:
     ```text
     Fast music & video downloader. Search songs, download MP3 (128-320kbps) & MP4 videos (144p-4K) from authorized sources.
     ```

### 2. Find Your Telegram User ID
Message [@userinfobot](https://t.me/userinfobot) on Telegram to copy your numeric `Id`.

### 3. Configure `.env`
Copy [`.env.example`](../.env.example) to `.env` (gitignored):
```bash
cp .env.example .env
```

See [`.env.example`](../.env.example) for the complete reference of Bot credentials, MTProto 2 GB keys, worker caps, FamPay UPI & Donate defaults, Gmail IMAP auto-verification toggles, pricing tiers, and optional proxy/cookie variables.

---

## 🚀 Running the Bot Locally

```bash
# Linux / macOS / Termux
source .venv/bin/activate
python bot.py
```

```powershell
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
python bot.py
```

Expected startup output:
```text
[INFO] Starting Telegram long polling...
[INFO] Initializing Telegram Music & Video Downloader Bot...
[INFO] Database schema initialized and verified.
[INFO] FFmpeg engine verified successfully.
[INFO] Bot connected: @your_bot_username (ID: ...)
[INFO] Loaded 1 administrator ID(s).
```

---

## ☁️ 24/7 Server Deployment (systemd / VPS)

Run only one polling instance per bot token. Keep production SQLite and `.env` separate from test environments (`DATABASE_PATH`), and never commit cookies or credentials.

### Option 1: Rootless User Service (Recommended)
1. Create `~/.config/systemd/user/musicbot.service`:
   ```ini
   [Unit]
   Description=Telegram Music & Video 2GB Downloader Bot
   After=network.target

   [Service]
   Type=simple
   WorkingDirectory=/path/to/music_bot
   ExecStart=/path/to/music_bot/.venv/bin/python /path/to/music_bot/bot.py
   Restart=always
   RestartSec=5
   Environment=PYTHONUNBUFFERED=1

   [Install]
   WantedBy=default.target
   ```
2. Enable lingering & start:
   ```bash
   loginctl enable-linger $USER
   systemctl --user daemon-reload
   systemctl --user enable --now musicbot.service
   journalctl --user -u musicbot.service -f
   ```

### Option 2: System-Wide Service (`sudo`)
Create `/etc/systemd/system/musicbot.service` (specifying `User=...`, `WorkingDirectory=...`, `ExecStart=...`), then run:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now bgutil-pot.service
sudo systemctl enable --now musicbot.service
sudo systemctl status musicbot.service bgutil-pot.service
journalctl -u musicbot.service -f
```

Useful maintenance commands:
```bash
# Restart after pulling updates
sudo systemctl restart musicbot.service

```

Export cookies on the machine where you are signed in to your browser (a headless
server usually has no browser session):

```bash
.venv/bin/python scripts/sync_chrome_cookies.py chrome cookies.txt
# Use brave instead of chrome if that is your signed-in browser.
# Add --include-social to include Instagram, Twitter and X sessions too.
```

The helper exports only unexpired cookies for the selected media domains, sets
file permissions to `0600`, and replaces the destination atomically. An empty or
failed export preserves the existing file. Keep this file out of Git and transfer
it only to your own server using SSH/SCP.

Exporting a session does not guarantee that YouTube will accept it on a server.
YouTube can rotate cookies or reject requests from another IP. For persistent
authentication failures, follow the official
[YouTube cookie export instructions](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies)
for a private browser session. Verify extraction on the target server before
replacing its working cookie file. Missing Google-domain cookies alone do not
establish the cause of an extraction failure.

### Termux / Windows Background Execution
- **Termux:** `termux-wake-lock && nohup .venv/bin/python bot.py > logs/bot_background.log 2>&1 &`
- **Windows:** `Start-Process -NoNewWindow -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "bot.py"`
