# 🎵 Telegram Music & Video Downloader Bot

> **Bot Name:** Music & Video Downloader ([@songsuperzxbot](https://t.me/songsuperzxbot))
> **Developer:** Chandan ([@coder_chandan](https://t.me/coder_chandan))
> **Repository:** [chandan0000001/music-video_telegrambot](https://github.com/chandan0000001/music-video_telegrambot)
> **Runtime:** Local polling supported; optional AWS/systemd deployment instructions below. Hosting uptime depends on the running deployment.
> **HD Demo Video:** [Watch Demo Video (1080p 60fps MP4)](https://github.com/chandan0000001/music-video_telegrambot/raw/main/assets/demo.mp4)

An asynchronous Telegram bot built with **Python 3.11+**, **aiogram 3**, **SQLite (WAL mode + persistent FSM storage)**, and **FFmpeg**. It allows users anywhere in the world to search music, extract audio in high-fidelity formats (`MP3`, `M4A`, `WAV` at `128k`, `192k`, `320k`), and download videos in genuine resolutions (`144p` up to `2160p` / `4K` MP4) from authorized YouTube sources, Instagram, and X (Twitter), with native MTProto uploads up to **2000 MB (2 GB)**.

---

## 🎬 Video Demo

<div align="center">
  <a href="https://github.com/chandan0000001/music-video_telegrambot/raw/main/assets/demo.mp4" target="_blank">
    <img src="assets/demo.gif" alt="Telegram Music & Video Bot Demo" width="720" style="border-radius: 10px; box-shadow: 0 6px 20px rgba(0,0,0,0.25);" />
  </a>
  <br><br>
  <a href="https://github.com/chandan0000001/music-video_telegrambot/raw/main/assets/demo.mp4">
    <img src="https://img.shields.io/badge/GitHub-Watch_Crystal_Clear_1080p_Demo-181717?style=for-the-badge&logo=github&logoColor=white" alt="Watch 1080p Demo Video" />
  </a>
</div>

---

## Main menu and navigation

Send `/start` for a framed welcome card and a clean collapsible Quick Bar below the message box (toggled anytime via Telegram's keyboard icon; no cluttered `HIDE BAR` button or 15-button grid overlay on cancel):

| Row | Buttons |
| --- | --- |
| Platforms | ▶️ YOUTUBE · 📸 INSTAGRAM · 𝕏 X/Twitter |
| Actions | 🎵 SEARCH SONG · ❤️ DONATE · ☰ MORE |

Tap **☰ MORE** to switch the bar to secondary options:

| Row | Buttons |
| --- | --- |
| Rewards | 🎁 INVITE & EARN · 🎟 REDEEM COUPON |
| Utilities | 📜 HISTORY · ❔ HELP |
| Admin / Back | ⚙️ ADMIN · 🏠 MAIN MENU |

**YouTube** opens **Music & Audio** and **Video & Shorts** choices with quality selection buttons (`144p`–`2160p`). **Instagram** and **X** automatically fetch the original uploaded quality (no forced downscaling or upscaling). **❤️ DONATE** opens the INR UPI support flow (`₹4+`). **Main Menu** returns to the primary two-row bar. Old buttons remain recognized for chats with a cached keyboard; send `/start` to refresh it.

## 🏗️ Architecture & Workflow

Diagrams below use Mermaid code fences for rendering in GitHub’s README view. In a source editor or raw file view, the diagram source is shown.

### 1. User Interaction Flowchart

```mermaid
flowchart TD
    User[Telegram user] --> Access{Blocked or rate limited?}
    Access -->|Yes| Deny[Show access notice]
    Access -->|No| Input{Command, button or link?}
    Input -->|Start| Home[Welcome card and persistent keyboard]
    Home --> Platforms[YouTube / Instagram / X]
    Home --> Search[Search Music]
    Input -->|Song title| Search
    Input -->|Link| Validate[Validate supported URL]
    Platforms --> Validate
    Search --> Results[Select a search result]
    Results --> Choice[Choose audio or video and quality]
    Validate --> Choice
    Choice --> Queue[Download queue]
    Queue --> Process[Download and process media]
    Process --> Deliver[Deliver through Telegram]
    Deliver --> Cleanup[Clean temporary files]
```

---

### 2. Media Processing & Auto-Compression Pipeline

Telegram's standard cloud API enforces a **50 MB** upload limit for basic bots. To allow uploads up to **2000 MB (2 GB)** without errors or downgrades, this bot utilizes an intelligent **Smart Routing & Hardware-Accelerated Pipeline**:

```mermaid
flowchart TD
    Job[New media job] --> Download[Download to temporary job folder]
    Download --> Process[FFmpeg remux or transcode]
    Process --> Size{Fits configured Bot API limit?}
    Size -->|Yes| BotAPI[Upload through Bot API]
    Size -->|No| MT{MTProto available?}
    MT -->|Yes| Direct[Attempt direct MTProto upload]
    MT -->|No| Split[Split into smaller parts]
    Direct -->|Fallback required| Split
    Split --> BotAPI
    Direct -->|Delivered| Record[Record result]
    BotAPI --> Record
    Record --> Cleanup[Clean temporary job files]
```

---

### 3. Database Architecture & Optimization

The bot uses SQLite 3 with **Write-Ahead Logging (WAL)**, **SYNCHRONOUS=NORMAL**, and a **64MB Memory Cache** for high-concurrency non-blocking async operations:

- **`users`**: Records Telegram ID, username, first name, join timestamp, last active timestamp, and blocked status.
- **`search_history`**: Records every search query with user ID, timestamp, and source (indexed on `(telegram_id, searched_at DESC)` and `search_query`).
- **`downloads`**: Tracks all download requests, media type, format, bitrate/resolution, status (`pending`, `completed`, `failed`, `cancelled`), and timestamp.
- **`orders`**: Tracks payment & donation transactions, order IDs, 10-minute expiry timestamps, per-order verification attempt counts, 12-digit UTR numbers, and fulfillment status (indexed on `(status, id DESC)` and `(utr_number, status)`).
- **`user_subscriptions`**: Tracks active passes (`Light / Go`, `Pro`, `MAX`), daily quotas, and reset timestamps.
- **`bot_statistics`**: Real-time aggregated counters for total users, total searches, successful downloads, and failed downloads.
- **`coupons`**: Admin-generated voucher codes with plan tier, duration days, maximum redemptions, active status, and expiration timestamps.
- **`coupon_redemptions`**: Tracks user coupon redemptions to prevent duplicate usage per user.
- **`referrals`**: Tracks friend invitations via unique deep links (`ref_<user_id>`) with anti-fraud constraints.
- **`referral_rewards`**: Records milestone VIP access grants (+7 days VIP for every 3 friends invited).
- **`fsm_states`**: Persists active aiogram FSM flows (e.g., pending 12-digit UTR input, coupon redemption, admin broadcasts) cleanly across bot restarts via `SQLiteStorage`.

### 4. Subscription, Pricing & Support Donate Matrix

| Tier | Price (INR) | Validity | Daily Quota | Features & Perks |
| :--- | :--- | :--- | :--- | :--- |
| **Normal (Free)** | **₹0** | Lifetime | Unlimited | `144p`–`720p` MP4, Instagram, X & all music (`128k`–`320k`) |
| **⚡ Light 1080p** | **₹9** | 30 Days | 30 Videos/day | Full HD (`1080p`) YouTube unlocks for 1 month |
| **🚀 Pro 4K Pass** | **₹19** | 30 Days | 60 Videos/day | Above-1080p (`2K 1440p` & `4K 2160p`) + VIP Queue Priority |
| **👑 MAX VIP** | **₹149** | 365 Days | 150 Videos/day | All 4K/2GB downloads + Absolute VIP Fast-Track for 1 year |
| **❤️ Donate (INR UPI)** | **₹4+** | One-Time | — | Direct INR UPI QR support (`/donate`, minimum ₹4 to generate QR) |

---

### 5. Advanced Concurrency, VIP Priority & Anti-Spam Engine

```mermaid
flowchart TD
    Request[User request] --> Rate[Blocked-user check and request throttling]
    Rate --> Eligible{Admin or VIP?}
    Eligible -->|Yes| Jobs[Check per-user job limit]
    Eligible -->|No| Cooldown{Link cooldown passed?}
    Cooldown -->|No| Warning[Warn and track violations]
    Warning --> Repeated{Repeated violations?}
    Repeated -->|Yes| Ban[Temporary restriction]
    Cooldown -->|Yes| Jobs
    Jobs --> Capacity{Capacity available?}
    Capacity -->|User limit exceeded| Deny[Show concurrency notice]
    Capacity -->|Global slots available| Start[Start download]
    Capacity -->|Server busy| Priority[Apply queue priority]
    Priority --> Queue[Wait with position updates]
    Queue -->|Slot released| Start
```

#### Key Enterprise Capabilities:
1. **👑 Tiered VIP Priority & Queue Bypass:**
   - **Administrators:** Absolute bypass of all queues and concurrent limits.
   - **Paid Plan Subscribers (`Light / Go`, `Pro`, `MAX`):** Jump straight to the **front of the queue** ahead of free users (`VIP Fast-Track`), allowed up to **10 concurrent downloads**, and completely immune to the 6-second link cooldown.
   - **Free Users:** Standard FIFO queue, limited to **3 concurrent downloads**.
2. **⚡ Global Concurrency Safety & Queue Slots:**
   - Configurable global download and upload caps (`MAX_GLOBAL_DOWNLOADS`, `MAX_GLOBAL_UPLOADS`, defaulting to `4` each for safe 4 GB RAM VPS operation) safeguard memory, CPU, and disk I/O.
   - Download slots are released cleanly once FFmpeg processing finishes (with safe cancelled-waiter accounting), while uploads are paced via `asyncio.Condition` with admin bypasses excluded from decrements.
   - Multi-job `TaskRegistry` tracks concurrent active downloads per user cleanly without overwriting older jobs, and VIP daily quotas use atomic conditional SQLite deductions with automatic refunds (`refund_subscription_video_quota`) if a download fails or cancels.
3. **🛡️ YouTube IP-Flag Resilience, PO Tokens & Zero-Proxy-Bandwidth Failover:**
   - **Direct-First with Cookies & PO Token Engine:** All requests attempt direct server delivery first using authenticated `cookies.txt` (including `.google.com` + `.youtube.com` tokens) alongside a local `bgutil-ytdlp-pot-provider` HTTP POT server (`127.0.0.1:4416`) and Deno/Node JS challenge solver.
   - **Automatic Proxy Failover on Google IP Flags:** If Google/YouTube challenges or blocks the server IP (`403 Forbidden`, `We're sorry... automated queries`, `unusual traffic`, `LOGIN_REQUIRED`, or bot-check prompts) and proxies are configured in `proxies.txt` or `YOUTUBE_PROXIES`, `YouTubeProxyManager` immediately notifies the user and rotates through the proxy pool (`proxies.txt` hot-reloads without restarting the bot, with credentials masked in logs).
   - **Zero-Proxy-Bandwidth Download Architecture:** Proxies are used strictly for tiny YouTube metadata JSON lookups (~50 KB), while heavy media streams download directly from `googlevideo.com`, maximizing proxy longevity.
   - **Bounded 5-Minute Metadata Cache:** Eliminates redundant YouTube extraction hits across quality menus, payment checks, and post-download tagging while capping memory via TTL & max-entry eviction.
4. **🔄 Event-Driven Queue UI & Performance Telemetry:**
   - Waiting users receive a live HTML-escaped Telegram status message throttled cleanly (`>= 2s` per edit) showing `#1, #2, #3...` position and estimated wait time, while `utils/metrics.py` records request/download/FFmpeg/DB/cache latency and counts on the admin dashboard.
   - **6-Second Link Spam Guard:** Enforces a 6-second cooldown between link submissions for free users (3 violations within 30s triggers an automated **10-minute temporary ban**).
5. **🧹 Automated Temp Storage Cleaner & Active-Job Disk Guard:**
   - Background worker runs off the event loop every 5 minutes (`asyncio.to_thread`), removing abandoned top-level and nested (`temp/instagram/job_*`, `temp/twitter/job_*`) entries older than 30 minutes while protecting actively running or upload-queued job directories from premature deletion.
   - Pre-flight storage check verifies available disk space before heavy conversions without deleting active job workspaces.
   - Live server storage diagnostics on the Admin Dashboard display exact available free space, percentage, disk usage, and live operational metrics.
6. **📸 Instagram & 𝕏 X (Twitter) Multi-Media Downloaders:**
   - **Instagram Suite:**
     - **Reels & Posts:** High-definition single MP4 videos, full-resolution untouched photos, and bounded carousels (up to `MAX_CAROUSEL_ITEMS` / `MAX_CAROUSEL_TOTAL_MB` with `CAROUSEL_CONCURRENCY` semaphore bounds, shared HTTP session pooling, and non-blocking `aiofiles` streaming).
     - **Music & Audio Links:** Paste any Instagram audio link (`instagram.com/reels/audio/<id>`, `/audio/<id>`, or `/music/<id>`) to extract and receive native high-fidelity Telegram audio with full ID3 tags (artist, title, and cover artwork).
     - **Quality & Original Upload Fidelity:** Matches actual uploaded media fidelity with zero forced downscaling or upscaling — videos select the highest resolution/bitrate MP4 stream available (`sorted by resolution + bitrate`) and images deliver untouched.
     - **Stories & Highlights:** Download active public stories and highlight collections directly.
     - **Live Broadcast Handling:** Active live streams are blocked with clear notices, while ended live broadcasts saved by creators as Reels or Videos are fully supported for download.
     - **Profile DP & Bio Downloader:** Send profile links or `@username` to fetch original HD profile avatars and full account bios with follower/following stats.
     - **Instagram Cookie & Session Support:** Set `INSTAGRAM_SESSION_ID` in `.env` or place `cookies.txt` / `instagram_cookies.txt` in the root folder to completely bypass Instagram datacenter login walls and rate limits.
     - **Private Account Graceful Handling:** For private profiles, fetches full HD profile pictures and public bio data while cleanly notifying users that posts/stories remain private.
   - **X (Twitter):** Original raw photos (`?name=orig`), highest-bitrate HD MP4 videos, looping GIFs, and multi-media albums.
   - **Clean Navigation:** Sub-sections and cancellations return cleanly without cluttering chat history with extra inline grids.
   - Both feature live 0% to 100% download and upload progress meters with speed, ETA, and size metrics.
7. **🎬 YouTube Live & Premiere Ended VODs vs Active Broadcasts:**
   - **Completed Broadcasts Allowed:** Live streams that have ended (`was_live`) and concluded premiere videos are fully unlocked for standard audio and video downloading.
   - **Active Broadcast Blocking:** In-progress live streams and upcoming premieres that haven't aired yet display polite, informative warnings asking users to download the saved recording once completed.
8. **⚠️ YouTube Playlist Fair-Usage Warning:**
   - Pure YouTube playlist links (`youtube.com/playlist?list=...`) immediately return a friendly warning advising users that batch playlist downloading is disabled to ensure lightning-fast speeds and equal server bandwidth for everyone.
   - Video links containing playlist sharing parameters (`watch?v=...&list=...`) seamlessly download the individual selected video without blocking.
9. **🔍 Telegram Inline Search Mode (`@songsuperzxbot`):**
   - Type `@songsuperzxbot <song name>` inside any group chat, channel, or direct message to instantly search YouTube Music.
   - Generates interactive track cards with cover art, artist, and duration, plus a 1-tap `🎧 Download MP3 / 🎬 Video` button.
   - Deep-linked button (`/start dl_<video_id>`) opens the bot and immediately displays the audio/video quality selector.
   - Utilizes Telegram edge-caching (`cache_time=300`) to debounce keystrokes and prevent rate-limit penalties.
10. **🎁 Referral System (Invite Friends & Earn Free VIP):**
    - Every user gets a unique personal referral link: `https://t.me/songsuperzxbot?start=ref_<user_id>`.
    - **Milestone Rewards:** For **every 3 friends** invited who start the bot, the inviter automatically receives **+7 Days of VIP Access** (Go Pass) free.
    - Real-time stats dashboard displaying friends joined, total VIP days earned, and visual progress bars (`[ 🟩 🟩 ⬜ ] 2/3`).
    - Anti-fraud protections: Self-referrals are blocked (`inviter_id != new_user_id`) and duplicate joins are prevented by unique database constraints.
    - 1-tap Telegram sharing button (`https://t.me/share/url?url=...`).
11. **🎟️ Coupon & Promotional Code System:**
    - **User Redemption:** Users can redeem voucher codes via `/coupon <CODE>`, `/redeem <CODE>`, or interactive menu buttons.
    - **Subscription Stacking:** If a user already has an active VIP subscription, redeeming a coupon extends their expiration date (`current_exp + days`) rather than overwriting remaining days.
    - **Admin Management:** Administrators can generate, list, and revoke promo codes with customizable plans, validity days, maximum uses, and optional hour-based expiration:
      - `/coupon create <CODE> [days] [max_uses] [expires_hours] [plan]`
      - `/coupon revoke <CODE>`
      - `/coupon list`
    - Complete edge-case handling for expired codes, max usage caps, duplicate redemptions, and admin revocation.
12. **🎭 Compact Companion Animations (<700 KB):**
    - Entertains users during media download/upload pipelines with lightweight animated GIFs.
    - Dynamically discovered from `assets/animations/` without hardcoded filename dependencies.
    - All companion animations are strictly compressed under 700 KB to eliminate mobile latency.
    - Dispatched silently (`disable_notification=True`) and cleanly vanished automatically the instant media delivery completes.
13. **🇮🇳 Universal GMT+5:30 (IST) Timezone Formatting:**
    - All admin search/download logs, user history records, coupon redemptions, and subscription expiration notices are automatically converted and presented in Indian Standard Time (`DD-MM-YYYY hh:mm AM/PM IST`).
14. **⏳ 30-Minute Quality Session TTL & Link Supersession:**
    - Quality selection menus auto-expire after 30 minutes, preventing stale or abandoned download triggers.
    - Sending a new link automatically supersedes and invalidates any previous pending quality message (`🔄 Superseded by your newer link.`), preventing dual-pipeline conflicts.
    - Administrators have absolute exemption from session expirations.
15. **🛡️ Tiered Rate Limiting & Zero Admin Restriction:**
    - **Administrators (`ADMIN_IDS`):** 100% unrestricted. Zero cooldown, zero rate limit, unlimited concurrent downloads, absolute queue bypass.
    - **VIP / Paid Subscribers (`Light / Go`, `Pro`, `MAX`):** Elevated request limit (25 req/10s), zero link cooldown, 10 concurrent active jobs, VIP priority fast-track.
    - **Free Tier:** 5 req/10s for messages, 6s link cooldown, 3 concurrent active jobs, menu navigation callbacks exempt from throttling.

---

## 💻 Cross-Platform Installation Guide

The bot is pure Python with FFmpeg and SQLite, making it compatible with any modern operating system.

---

### A. Arch Linux

```bash
# 1. Update system and install system dependencies
sudo pacman -Syu python ffmpeg sqlite git

# 2. Clone or navigate to the project directory
cd /home/chandan/music_bot

# 3. Create and activate a Python virtual environment
python -m venv .venv
source .venv/bin/activate

# 4. Install Python dependencies
pip install -r requirements.txt

# 5. Verify FFmpeg installation
ffmpeg -version
```

---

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

---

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

---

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

# (If PowerShell blocks script execution, run: Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser)

# 5. Install dependencies
pip install -r requirements.txt
```

#### Option 2: Manual Windows Setup
1. Download & install Python from [python.org](https://www.python.org/downloads/) (check **"Add python.exe to PATH"** during installation).
2. Download FFmpeg from [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) (release essentials zip), extract to `C:\ffmpeg`, and add `C:\ffmpeg\bin` to your System Environment `PATH`.

---

### E. Android via Termux

You can run this bot 24/7 directly on an Android smartphone without root permissions!

```bash
# 1. Install Termux from F-Droid (do not use Google Play version)
# 2. Update Termux packages
pkg update && pkg upgrade -y

# 3. Install Python, FFmpeg, and build tools
pkg install python ffmpeg clang libxml2 libxslt -y

# 4. Grant storage permission (optional)
termux-setup-storage

# 5. Navigate to project directory
cd ~/music_bot

# 6. Create and activate virtual environment
python -m venv .venv
source .venv/bin/activate

# 7. Install dependencies
pip install -r requirements.txt

# 8. Prevent Android from sleeping while running
termux-wake-lock
```

---

## ⚙️ Bot Configuration Setup

### 1. Create Bot & Get Token via @BotFather

1. Open Telegram and search for [@BotFather](https://t.me/BotFather).
2. Send `/newbot`.
3. Choose a name (e.g. `Music & Video Downloader`) and a unique username ending in `bot` (e.g. `my_music_downloader_bot`).
4. BotFather will provide your **HTTP API Token** (e.g., `1234567890:AAFlLLXFL...`).
5. **Set Bot Metadata** (Optional but recommended):
   - Send `/setcommands` to BotFather, select your bot, and paste:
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
   - Send `/setinline` to BotFather, select your bot, and provide a placeholder like `Search songs, artists, or paste links...` to enable **Inline Mode**.
   - Send `/setdescription` and paste:
     ```text
     Fast music & video downloader. Search songs, download MP3 (128-320kbps) & MP4 videos (144p-4K) from authorized sources.
     ```

---

### 2. Find Your Telegram User ID

1. Open Telegram and message [@userinfobot](https://t.me/userinfobot).
2. It will reply with your numeric `Id` (e.g., `2063913663`).

---

### 3. Configure Environment Variables (`.env`)

Copy `.env.example` to create your private `.env` file (which is ignored by Git):

```bash
cp .env.example .env
```

Open `.env` in any text editor and paste your bot credentials:

```ini
# Telegram Bot Token from @BotFather
BOT_TOKEN=YOUR_TELEGRAM_BOT_TOKEN_HERE

# Administrator Telegram User IDs (Numeric)
ADMIN_IDS=2063913663

# Native MTProto 2GB Uploader (Get from https://my.telegram.org)
TELEGRAM_API_ID=your_api_id
TELEGRAM_API_HASH=your_api_hash

# Media Processing & Concurrency Limits (Optional)
MAX_UPLOAD_SIZE_MB=2000
MAX_DURATION_SECONDS=14400
MAX_CONCURRENT_DOWNLOADS=3
MAX_GLOBAL_DOWNLOADS=4
MAX_GLOBAL_UPLOADS=4

# Optional YouTube Proxy Pool (comma-separated, or put one proxy URL per line in proxies.txt)
# Used automatically ONLY for YouTube metadata fallback when Google flags the server IP
YOUTUBE_PROXIES=

# UPI Payment, INR Donation & Optional FamApp Gmail Auto-Verification
PAYMENT_UPI_ID=yourname@fam
PAYMENT_MERCHANT_NAME=Music & Video Bot
MIN_DONATE_AMOUNT=4
MAX_ACTIVE_PENDING_ORDERS=3
ENABLE_GMAIL_AUTO_VERIFY=false
GMAIL_USER=
GMAIL_APP_PASSWORD=
PAYMENT_EMAIL_SENDERS=no-reply@famapp.in,noreply@famapp.in
```

*(You can also configure `config.py` directly if preferred).*

---

## 🚀 Running the Bot

Always start the bot using your virtual environment:

### Linux / macOS:
```bash
source .venv/bin/activate
python bot.py
```

### Windows (PowerShell):
```powershell
.\.venv\Scripts\Activate.ps1
python bot.py
```

### Android (Termux):
```bash
source .venv/bin/activate
python bot.py
```

Upon launching, the bot output will confirm:
```text
[INFO] Starting Telegram long polling...
[INFO] Initializing Telegram Music & Video Downloader Bot...
[INFO] Database schema initialized and verified.
[INFO] FFmpeg engine verified successfully.
[INFO] Bot connected: @your_bot_username (ID: ...)
[INFO] Loaded 1 administrator ID(s).
```

---

## 📖 Bot Features & Usage Manual

### Searching Music
1. Type a song title or artist name directly (e.g. `Tum Hi Ho Arijit Singh`) or send `/search <query>`.
2. The bot queries YouTube search via non-blocking worker threads.
3. The **top 5 matching results** are displayed with title, artist, duration, and numbered inline buttons.
4. Click any track to choose **🎧 Audio** or **🎬 Video**.

### Dedicated YouTube Music Studio Downloader
- **Hub & Commands:** Use `/ytmusic`, `/music`, or choose **▶️ YOUTUBE → 🎧 Music & Audio** from the main menu.
- **Dedicated Hub Interface:** Provides a streamlined environment tailored for music audiophiles.
- **Instant 1-Tap Fast Download:** Paste any YouTube Music track (`music.youtube.com`), and download directly in `320 kbps MP3`, `192 kbps MP3`, `128 kbps MP3`, `M4A (AAC)`, or `Lossless WAV`.
- **Search Music:** You can also type any track title inside the YouTube Music Studio to search and download high-fidelity audio streams.
- **URL Validation:** This YouTube flow accepts supported YouTube links. Initial URL checks are not a substitute for connection-time SSRF protection; see the security review.

### Dedicated X (Twitter) Media Downloader
- **Hub & Commands:** Use `/twitter`, `/x`, or click **🐦 X (Twitter) Downloader** from the main navigation menu.
- **Original Uncompressed Photos:** Automatically queries `?name=orig` for maximum raw image fidelity (`pbs.twimg.com`).
- **Original HD Videos & GIFs:** Direct MP4 video extraction (720p / 1080p) delivered as native video (`sendVideo`) or looping animation (`sendAnimation`).
- **Multi-Media Album Support:** Supports multi-image and multi-video tweets (up to **15 media items**) dispatched as clean Telegram Media Albums (`sendMediaGroup`).
- **Clean Caption Delivery:** Delivers media cleanly without distracting blocks of tweet text cluttering the conversation.
- **Sensitive Content Shield:** Automatically respects privacy by detecting and gracefully declining 18+/sensitive-flagged posts.
- **Zero API Key Requirement:** Operates autonomously with zero third-party API keys or paid Twitter Developer accounts.

### Direct YouTube & YouTube Music Link Processing
1. Paste any valid YouTube or YouTube Music link (e.g. `https://music.youtube.com/watch?v=...`, `https://www.youtube.com/watch?v=...`, `https://youtu.be/...`, or YouTube Shorts).
2. **URL Validation:** This YouTube flow accepts supported YouTube links. Initial URL checks are not a substitute for connection-time SSRF protection; see the security review.
3. **1-Tap YouTube Music Fast Download:** When a YouTube Music track is pasted, the bot automatically presents instant 1-tap bitrate buttons (`320 kbps MP3`, `192 kbps`, `128 kbps`, `M4A`, `WAV`) so downloading starts without navigation friction.
4. For standard YouTube links, the bot inspects available streams and lets you choose between Audio or Video.

### Supported Formats & Quality
- **Audio:**
  - Formats: `MP3`, `M4A` (AAC), `WAV`
  - Bitrates: `128 kbps` (fast/lightweight), `192 kbps` (standard fidelity), `320 kbps` (maximum studio quality)
  - Native delivery using `sendAudio` with title, artist, duration, and thumbnail preview.
- **Video:**
  - Formats: `MP4` with H.264/HEVC/AV1 video and AAC audio.
  - Resolutions: Only **genuinely available** stream heights (`144p`, `240p`, `360p`, `480p`, `720p`, `1080p`, `1440p`, `2160p` / `4K`).
  - Streamable playback: Remuxed with `+faststart` so users can watch while downloading on Telegram.
  - **Intel VAAPI / QuickSync & Thread-Bounded Fallback:** Uses hardware GPU acceleration (`/dev/dri/renderD128`) when present, with thread-capped `libx264` fallback to protect low-RAM VPS hosts.
  - **Smart Routing & 2 GB Uploads:** Videos and songs up to **2000 MB** deliver directly without compression degradation when MTProto is configured. Files under 48 MB route via high-speed HTTP Bot API.

### FamPay / UPI Payments, INR Donations & Subscription Tiers (Light, Pro, MAX)
The bot generates dynamic INR-only UPI QR codes (valid for 10 minutes), supports both subscriptions and optional **❤️ Donate (`₹4+` INR)** contributions, and verifies 12-digit UTR submissions via synchronized Gmail IMAP alerts (when `ENABLE_GMAIL_AUTO_VERIFY=true`) with manual Administrator review fallback:
- **Free Video & Audio (Normal Tier):** All music searches, MP3 (128k–320k), M4A, WAV audio downloads, Instagram/X original-quality downloads, and YouTube resolutions from `144p` to `720p` are **100% Free** for all users.
- **Light & VIP Subscription Tiers (INR UPI):**
  - 🟢 **Normal (Free):** Standard `144p`–`720p` YouTube videos, Instagram/X original media, unlimited music downloads
  - ⚡ **Light 1080p (`go`):** `₹9 / 30 Days` (30 Full-HD `1080p` videos/day for 1 month)
  - 🚀 **Pro 4K Pass (`pro`):** `₹19 / 30 Days` (60 `2K`/`4K` videos/day + VIP Fast-Track queue)
  - 👑 **MAX VIP (`max`):** `₹149 / 365 Days (1 Full Year)` (150 `4K`/2GB videos/day + VIP Fast-Track queue)
  - ❤️ **Support Donate (`/donate` or `❤️ DONATE`):** Any custom or preset INR amount **>= ₹4** generates an instant UPI QR and triggers a **Thank You** receipt confirmation once verified.
- **Universal UPI App Compatibility:** Accepts INR UPI payments from **FamPay (`@fam`), Google Pay, PhonePe, Paytm, BHIM, CRED, Amazon Pay, and all Indian Bank UPI apps**.
- **Synchronized Queued Gmail Auto-Verification & Anti-Fraud Protection:**
  - Concurrent UTR checks queue behind a single-flight IMAP batch cache (`4s` snapshot of up to 30 `famapp.in` alerts + `2.5s` delayed retry) to handle traffic spikes without exceeding Gmail IMAP connection limits.
  - Strict verification enforces `DKIM=pass` (+ `SPF`/`DMARC`), exact `no-reply@famapp.in` sender, incoming credit direction, `order_created_at - 2m` timestamp window, exact INR amount, and 12-digit UTR format.
  - Anti-abuse & anti-spam rules enforce a **per-user cap (`MAX_ACTIVE_PENDING_ORDERS=3`)** on open pending orders, 5 verification attempts per order, SQLite `UNIQUE` UTR replay protection, weighted **30-minute payment cooldowns** on duplicate-UTR or admin-rejected fraud attempts (`PaymentAbuseGuard`), and a **120-second** per-user admin alert cooldown.
- **Permanent Admin Proof Receipts & Clean Navigation:** Every confirmed payment or donation forwards a permanent receipt to administrators with Order ID, User ID, Username, Plan, Amount, UTR, and timestamp. Tapping **`❌ Cancel Order`** deletes the QR cleanly and returns to video options or home without flooding chat history.

### In-Flight Download Cancellation
- Every active download presents a real-time progress card with an inline **🛑 Cancel Download** button.
- Clicking the button instantly terminates ongoing `yt-dlp` stream downloads and kills `ffmpeg` subprocesses on the server, purging all temporary data and releasing the worker slot immediately.

### User History
- Send `/history` or tap **📜 HISTORY** to see your recent search queries and download statuses.

---

## 🛡️ Administrator System

Only IDs configured in `ADMIN_IDS` can access admin tools. Unauthorized users receive an **"Access Denied"** notice.

### Admin VIP Access & Clean UI
- **Unlimited Free HD Access:** Administrators bypass all payment paywalls, subscription requirements, pending-order caps, and rate limits.
- **Admin-Tailored Quality UI:** Administrators never see monetary amounts (`₹9`, `₹19`, `₹149`) or lock icons on quality selection buttons. Instead, HD/4K streams are displayed as `👑 1080p (Admin VIP)` and `👑 2160p (Admin VIP)`.
- **Regular Users:** Regular free users see `144p`–`720p` free and transparent pricing badges (`🔒 1080p (₹9)`, `🔒 2160p (₹19)`).
- **Subscribed Users:** Users with active `Light (Go)`, `Pro`, or `MAX` passes see unlocked badges (`⚡ 1080p (VIP Pass)`).

### Admin Commands
| Command | Action |
|---|---|
| `/admin` | Interactive dashboard with real-time statistics and action buttons |
| `/stats` | View real-time metrics (Total users, today's joins, searches, successful/failed downloads) |
| `/users` | View recent registered users with IDs, usernames, and status |
| `/searchlogs` | View recent search queries across all users |
| `/downloadlogs` | View recent downloads with formats, qualities, and statuses |
| `/user <id>` | View complete profile, searches, and downloads for an individual user ID |
| `/block <id>` | Block a user from using the bot |
| `/unblock <id>` | Unblock a user |
| `/broadcast <msg>` | Broadcast an announcement to all registered users (with rate-limit pacing) |
| `/sub_activate <id> <plan> [days]` | Grant or extend user subscription (`go`, `pro`, `max`) |
| `/sub_deactivate <id>` | Revoke a user's subscription and return them to Normal Free tier |
| `/sub_status <id>` | View user's subscription tier, expiry date, and remaining daily quota |
| `/subscribers` | View subscribers directory by plan with usernames, user IDs, and quotas |
| `/orders` | View recent verified payment orders with usernames, user IDs, amounts, and UTRs |

### CSV Exports
From the `/admin` dashboard, click:
- `📥 CSV Users` — Downloads complete user directory as CSV.
- `📥 CSV Searches` — Downloads search logs as CSV.
- `📥 CSV Downloads` — Downloads media download logs as CSV.
- `📥 CSV Subscriptions` — Downloads subscribers and active plans as CSV.
- `📥 CSV Orders` — Downloads all payment orders and UTR logs as CSV.

---

## ☁️ Optional server deployment

The bot can run locally or on a server. This README does not establish the status of a remote AWS deployment. Configure the systemd service below if you want a server-managed process, then verify it with the commands in this section. Run only one polling instance per bot token.

Keep the production SQLite database and credentials separate from test data. Set `DATABASE_PATH` to a disposable path when running tests. Back up your database before migrating a deployment.

YouTube availability depends on the source, installed extractor version and authentication requirements. Cookies and JavaScript runtime configuration do not guarantee that every download will succeed. Never commit cookies or credentials.

### Server management after installing system services
```bash
# Enable auto-start on boot for bot & POT provider
sudo systemctl enable --now bgutil-pot.service
sudo systemctl enable --now musicbot.service

# Check 24/7 service status
sudo systemctl status musicbot.service bgutil-pot.service

# Stream live real-time logs
journalctl -u musicbot.service -f

# Restart bot after updates
sudo systemctl restart musicbot.service

# Sync fresh Chrome browser cookies into cookies.txt (if running Chrome on the server)
.venv/bin/python scripts/sync_chrome_cookies.py chrome cookies.txt

# Stop bot
sudo systemctl stop musicbot.service
```

---

## 🔄 Running 24/7 in the Background

### Linux (systemd service)

#### Option 1: Rootless User Service (Recommended — No Root / Sudo Required)
You can run the bot 24/7 under your own user account and have it automatically boot on machine startup:

1. Create user service directory and file:
   ```bash
   mkdir -p ~/.config/systemd/user
   nano ~/.config/systemd/user/musicbot.service
   ```

2. Add configuration:
   ```ini
   [Unit]
   Description=Telegram Music & Video 2GB Downloader Bot
   After=network.target

   [Service]
   Type=simple
   WorkingDirectory=/home/chandan/music_bot
   ExecStart=/home/chandan/music_bot/.venv/bin/python /home/chandan/music_bot/bot.py
   Restart=always
   RestartSec=5
   Environment=PYTHONUNBUFFERED=1

   [Install]
   WantedBy=default.target
   ```

3. Enable auto-boot on system startup (lingering) and launch service:
   ```bash
   loginctl enable-linger $USER
   systemctl --user daemon-reload
   systemctl --user enable --now musicbot.service
   ```

4. Manage and check logs:
   ```bash
   systemctl --user status musicbot.service
   journalctl --user -u musicbot.service -f
   ```

#### Option 2: System-wide Service (Requires Sudo)
1. Create a systemd service file:
   ```bash
   sudo nano /etc/systemd/system/musicbot.service
   ```

2. Add the following content:
   ```ini
   [Unit]
   Description=Telegram Music & Video Downloader Bot
   After=network.target

   [Service]
   Type=simple
   User=chandan
   WorkingDirectory=/home/chandan/music_bot
   ExecStart=/home/chandan/music_bot/.venv/bin/python /home/chandan/music_bot/bot.py
   Restart=always
   RestartSec=5
   Environment=PYTHONUNBUFFERED=1

   [Install]
   WantedBy=multi-user.target
   ```

3. Enable and start:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now musicbot.service
   ```

4. Check logs:
   ```bash
   journalctl -u musicbot.service -f
   ```

---

### Termux (Android Background Runner)

Keep the bot running even when you close the Termux app:

```bash
# 1. Acquire wake lock to keep CPU active
termux-wake-lock

# 2. Run with nohup in background
nohup .venv/bin/python bot.py > logs/bot_background.log 2>&1 &

# 3. Check status
ps aux | grep python
```

---

### Windows (Background Execution)

You can run the bot in the background using PowerShell:

```powershell
Start-Process -NoNewWindow -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "bot.py"
```

To stop it at any time:
```powershell
Stop-Process -Name "python"
```

---

## 🛡️ Security Architecture & Audit Hardening

Current controls include:

- **Payment ownership & strict approval:** Submission, cancellation, and recheck verify the acting user's order ownership. `mark_order_paid()` enforces strict pending/non-expired/unique-UTR atomic transactions with no permissive fallback override.
- **Per-order fulfillment lock:** Orders track `fulfilled_at` in SQLite (`claim_order_fulfillment()`), preventing repeated paid media deliveries or double admin approval triggers on duplicate clicks or concurrent rechecks.
- **Atomic premium quota consumption:** Daily HD subscription quotas use a conditional SQLite write (`WHERE ... used < daily_limit` with midnight rollover) so concurrent requests cannot claim the final quota unit twice.
- **Payment & donation anti-fraud / anti-spam:** Email auto-verification is disabled by default (`ENABLE_GMAIL_AUTO_VERIFY=false`), keeping payments in manual admin review unless explicitly enabled with a Gmail App Password. When enabled, `GmailService` strictly validates `no-reply@famapp.in` sender headers, `DKIM=pass` (+ `SPF`/`DMARC`), incoming credit direction (rejecting outgoing payments), order timestamp window, exact INR amount, and 12-digit UTR — queued behind a serialized single-flight batch IMAP cache (`4s` snapshot + `2.5s` delayed retry). Open pending orders are capped per user (`MAX_ACTIVE_PENDING_ORDERS=3`), per-order attempts cap at `5`, duplicate/admin-rejected UTR abuse triggers weighted **30-minute payment cooldowns** (`PaymentAbuseGuard`), and unverified admin alerts are throttled to once per 120s per user.
- **Balanced queue & privacy controls:** Admin upload bypasses do not decrement counted upload slots held by other users, and `/history` routes personal search/download history to private DM when invoked outside private chats.
- **Active temp job protection:** Download/upload job directories are tracked in an active registry so low-disk cleanup sweeps skip active or upload-queued folders.
- **Access controls:** Message and callback middleware checks blocked users and throttles requests, including download/search/coupon callbacks. Admin handlers check configured IDs.
- **TLS & input handling:** Media extraction uses certificate verification; welcome names are HTML-escaped; FFmpeg uses argument lists and sanitized metadata.
- **URL validation & deployment:** Initial URL checks reject many private-network targets (connection-time DNS/redirect SSRF checks remain a review item). Keep credentials out of Git and restrict local `.env` permissions.

No claim of a complete penetration test or vulnerability-free deployment is made.

---

## 🧪 Automated Testing

The bot includes a comprehensive automated test suite covering core workflows, HTTP/SQLite pooling, bounded carousels, queue & VIP quota atomicity, payment idempotency, active temp protection, proxy failover, and security hardening:

```bash
# Activate virtual environment
source .venv/bin/activate

# Run pytest
pytest tests/ -v
```

Latest verified suite result:
```text
============================= 219 passed in 22.54s =============================
```

---

## ❓ Troubleshooting & FAQs

### Q: Why does the bot say `BOT TOKEN NOT CONFIGURED`?
**A:** Open `config.py` and replace `PASTE_NEW_REGENERATED_BOT_TOKEN_HERE` with your actual token from `@BotFather`.

### Q: How does the bot send files larger than 50 MB on Telegram?
**A:** The bot features dual upload routing:
1. **Native Telegram MTProto (up to 2000 MB / 2 GB):** By providing `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` in `.env`, the bot uploads files directly to Telegram Data Centers with zero compression loss up to 2 GB!
2. **Lossless Zero-Reencode Chunking (Fallback):** If MTProto is not configured and the video exceeds 48 MB, the bot splits the stream into 40–45 MB MP4 parts without re-encoding to preserve 100% original visual quality.

### Q: Why does YouTube download in 2 parts (video + audio) on AWS and upload in 1 part?
**A:** YouTube uses DASH adaptive streaming, serving high-definition video (silent) and audio (no video) as two separate streams. On your AWS server, `yt-dlp` downloads both parts, then instantly merges them with FFmpeg into one complete `.mp4` file (`merge_output_format: "mp4"`). Since the merged file (e.g. 115 MB) is under the 2000 MB (2 GB) MTProto limit, the bot uploads the complete video as a single file directly to the user!

### Q: How do I provide `cookies.txt` or fallback proxies when deploying to Cloud Providers (AWS, Railway, Render, VPS)?
**A:** Because `cookies.txt` and `proxies.txt` are in `.gitignore`, you can supply them in several ways:
- **Admin Upload in Telegram Chat:** As an admin, simply send `cookies.txt`, Chrome's `www.youtube.com_cookies.txt` export, or `proxies.txt` directly to the bot in Telegram to apply immediately without restarting.
- **On-Server Chrome Sync (`scripts/sync_chrome_cookies.py`):** If Google Chrome is logged in on your Linux/EC2 host, run `.venv/bin/python scripts/sync_chrome_cookies.py chrome` (or schedule a systemd timer) to sync live `.google.com` + `.youtube.com` cookies cleanly into `cookies.txt`.
- **Fallback Proxies (`proxies.txt` / `YOUTUBE_PROXIES`):** Add HTTP/SOCKS5 proxy URLs one per line in `proxies.txt` (or comma-separated in `.env`). The bot always tries direct server connection first and **automatically fails over to the proxy pool only if Google flags the server IP**, using zero proxy bandwidth for media streaming.
- **Cloud / PaaS (Railway, Render, Heroku, Fly.io):** Convert your `cookies.txt` to Base64 (`base64 -w 0 cookies.txt`) and set `YOUTUBE_COOKIES_BASE64=<base64_string>`.

### Q: Does the bot clean up downloaded files?
**A:** Yes. Each download job operates in an isolated folder under `temp/job_<UUID>/` and is completely deleted in a `finally` block immediately after delivery or if an error occurs.

### Q: How can I change the rate limit?
**A:** Edit `RATE_LIMIT_REQUESTS` and `RATE_LIMIT_WINDOW` in `config.py`.

### Q: How do I check hosting costs?
**A:** Review your cloud provider's billing breakdown for compute, storage, public IP addresses and outbound traffic. Rates and allowances depend on your region and account; this repository does not specify a fixed monthly bill.

### Security review — 26 November 2026

The current hardening changes enforce order ownership for payment submission,
recheck and cancellation; share a five-attempt verification budget across entry
points; throttle download/search/coupon callbacks; check blocked users before
message and callback handlers; and restore TLS certificate verification in
media extraction. Home-screen names are HTML-escaped and navigation uses the
same HTML rendering mode.

**Payment behavior:** email text is no longer accepted as proof of payment.
The old checker did not authenticate the sender and could approve missing or
ambiguous amounts. UTR submissions now require the existing administrator
approval workflow. Administrators must verify the actual bank/provider credit;
a user's UTR or submitted message alone is not proof. Automatic approval should
only return after implementing authenticated payment-provider events with
amount, currency, merchant, order binding and replay checks.

**Remaining review areas:** this is not a guarantee of complete security.
Outbound media URLs and redirects still need connection-time SSRF protection,
and `yt-dlp` direct streams outside carousel batch downloads need download byte
limits across all providers. Per-order payment fulfillment idempotency
(`fulfilled_at` + strict `mark_order_paid`), atomic daily subscription quota
deductions, bounded metadata caches, admin upload slot accounting, `/history`
private DM routing, and active temp-job cleanup protection have been added;
continue reviewing dependency advisories and credential/log handling separately.

### Payment, Quality & Anti-Abuse Update — 29 November 2026

- **Strict DKIM/SPF FamApp Auto-Verification (`services/gmail_service.py`):** When `ENABLE_GMAIL_AUTO_VERIFY=true`, automated UPI verification accepts only `no-reply@famapp.in` / `noreply@famapp.in` messages passing `DKIM=pass` + `SPF`/`DMARC`, strictly matching incoming credit direction, `order_created_at - 2m` recency, exact INR amount, and 12-digit UTR, queued through a serialized batch IMAP snapshot (`4s` TTL + `2.5s` automatic retry).
- **Payment Anti-Fraud & Anti-Spam (`utils/rate_limiter.py`, `handlers/payment.py`, `database.py`):** Enforces `MAX_ACTIVE_PENDING_ORDERS=3` open pending orders per user, cross-order weighted cooldowns (`PaymentAbuseGuard`: 30-minute block on duplicate/rejected UTR abuse), and 120-second per-user admin alert cooldowns.
- **Original Media Quality & Clean Quick Bar:** Instagram and X select maximum available video quality without forced 1080p FFmpeg downscaling, while `/start` uses a clean collapsible Quick Bar with `❤️ DONATE` (`₹4+` INR UPI) on page 1.
