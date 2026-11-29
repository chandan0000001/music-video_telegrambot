# 📖 Features, Payments, Donations & Admin Manual

[← Back to README](../README.md)

---

## 🎵 Media Download & Search Workflows

### 1. Music Search & YouTube Music Studio
- **Text / Command Search:** Type any song/artist or run `/search <query>` to inspect top 5 tracks with numbered inline choices (`🎧 Audio` or `🎬 Video`).
- **YouTube Music Hub (`/ytmusic` / `/music`):** Paste `music.youtube.com` tracks for 1-tap studio audio extraction (`MP3 128k/192k/320k`, `M4A AAC`, `Lossless WAV`) delivered with ID3 metadata and thumbnail artwork.
- **Inline Search Mode (`@songsuperzxbot <song>`):** Search inside any Telegram chat with `cache_time=300` debouncing and deep-linked `/start dl_<video_id>` downloads.

### 2. YouTube Video (`144p`–`2160p` / `4K`), Shorts & Live VODs
- Displays only genuinely available resolutions (`144p`–`2160p`) and remuxes MP4 streams with `+faststart`.
- Uses Intel VAAPI hardware acceleration (`/dev/dri/renderD128`) when available, falling back to thread-bounded `libx264`.
- **Smart Upload Routing:** Files up to 48 MB use Bot API; files up to **2000 MB (2 GB)** stream over native MTProto (`TELEGRAM_API_ID` + `TELEGRAM_API_HASH`), with lossless MP4 chunking if MTProto is unavailable.
- **Live & Playlist Rules:** Completed VODs/ended premieres are allowed; active broadcasts are politely declined; pure playlist URLs (`/playlist?list=...`) warn about fair usage while single `watch?v=...&list=...` links download seamlessly.

### 3. Instagram & 𝕏 X (Twitter) — Original Uploaded Quality
- **Instagram (`/instagram`):**
  - Reels, posts, bounded carousels (`MAX_CAROUSEL_ITEMS`, `MAX_CAROUSEL_TOTAL_MB`, `CAROUSEL_CONCURRENCY`), stories, highlights, ended live VODs, public/private profile DPs + bios, and Instagram Audio links (`/audio/<id>`).
  - **Original Quality:** No forced 1080p FFmpeg downscaling or upscaling — selects highest resolution/bitrate MP4 available and leaves images untouched.
  - Supports `INSTAGRAM_SESSION_ID`, `instagram_cookies.txt`, or `cookies.txt` to avoid login walls.
- **X / Twitter (`/twitter`, `/x`):**
  - Original raw photos (`?name=orig`), highest-bitrate MP4 videos, looping GIFs, and multi-media albums (up to 15 items). Sensitive-flagged posts are gracefully declined; no Twitter API key required.

### 4. Queue, YouTube IP-Flag Failover & Session Safety
- **Tiered VIP Priority:** Admins bypass all queues; `Light (Go)`, `Pro`, and `MAX` subscribers jump ahead of free users (`10` concurrent jobs vs `3` for free users, exempt from the `6s` link cooldown).
- **YouTube Proxy Failover & PO Tokens:** Attempts direct download first using cookies + local `bgutil-ytdlp-pot-provider` (`127.0.0.1:4416`) and fails over to `proxies.txt` / `YOUTUBE_PROXIES` for metadata JSON (~50 KB) only when Google flags the server IP.
- **In-Flight Cancellation & 30-Min Quality TTL:** Inline `🛑 Cancel Download` immediately terminates `yt-dlp`/`ffmpeg` subprocesses and frees worker slots. Sending a new link supersedes stale selection menus; unused menus expire after 30 minutes.
- **Automated Temp Disk Cleaner & Animations:** Purges abandoned temp folders older than 30 minutes off the event loop (`asyncio.to_thread`) while protecting active/queued jobs (`TaskRegistry`). Silenced `<700 KB` companion GIFs vanish upon delivery. All logs and expiries render in GMT+5:30 (`IST`).

---

## 💎 FamPay / UPI Payments, Donations & Subscription Tiers

| Tier | Price (INR) | Validity | Daily Quota | Features & Perks |
| :--- | :--- | :--- | :--- | :--- |
| **Normal (Free)** | **₹0** | Lifetime | Unlimited | `144p`–`720p` YouTube MP4, IG/X original quality, all music (`128k`–`320k`) |
| **⚡ Light 1080p (`go`)** | **₹9** | 30 Days | 30 Videos/day | Unlocks Full HD `1080p` YouTube downloads for 1 month |
| **🚀 Pro 4K (`pro`)** | **₹19** | 30 Days | 60 Videos/day | Unlocks `2K 1440p` & `4K 2160p` + VIP Fast-Track Queue |
| **👑 MAX VIP (`max`)** | **₹149** | 365 Days | 150 Videos/day | Full year `4K` + 2 GB MTProto downloads + VIP Fast-Track |
| **❤️ Donate (`/donate`)** | **₹4+** | One-Time | — | INR-only UPI support QR (minimum `₹4` to generate QR) |

### Payment Flow & Synchronized Queued Verification
- **Dynamic INR UPI QRs:** Accepts FamPay (`@fam`), Google Pay, PhonePe, Paytm, BHIM, CRED, Amazon Pay, and all Indian Bank UPI apps with 10-minute expiry.
- **Synchronized Queued Gmail Auto-Verification (`services/gmail_service.py`):**
  - Enabled explicitly via `ENABLE_GMAIL_AUTO_VERIFY=true` with Gmail App Password.
  - Concurrent verification requests serialize behind a single-flight IMAP lock and share a **`4s` INBOX snapshot cache** of recent `famapp.in` alerts (up to 30 messages). If the email arrives slightly late, it automatically waits **`2.5s`** and performs 1 coalesced refresh.
  - Every confirmed payment or donation forwards a permanent receipt (`Order ID`, `User`, `Amount`, `UTR`, `Timestamp`) to admins; donations show a dedicated **Thank You / receipt confirmation** flow.
  - Manual admin fallback (`✅ Force Approve` / `❌ Reject`) handles any edge cases.
- **Referrals (`/referral`) & Coupons (`/coupon`):** Every 3 friends invited grants **+7 Days Go VIP** (self-referrals & duplicate claims blocked); promo codes stack onto active VIP expiry dates.

---

## 🛠️ Database Schema Summary

SQLite 3 runs with `WAL`, `SYNCHRONOUS=NORMAL`, `64MB` cache, and persistent `SQLiteStorage` FSM states (`fsm_states`):
- `users`, `search_history`, `downloads`, `orders`, `user_subscriptions`, `bot_statistics`, `coupons`, `coupon_redemptions`, `referrals`, `referral_rewards`, `fsm_states`.

---

## 🛡️ Administrator System (`ADMIN_IDS`)

Admins bypass paywalls, daily quotas, pending-order caps, and rate limits (`👑 1080p (Admin VIP)` / `👑 2160p (Admin VIP)` UI).

| Command | Action |
|---|---|
| `/admin` | Interactive dashboard with live telemetry, storage diagnostics & CSV exports |
| `/stats` | Real-time stats (users, daily joins, searches, downloads) |
| `/users` | Recent users directory |
| `/searchlogs` / `/downloadlogs` | Recent search & download logs in IST |
| `/user <id>` | Inspect single user profile and activity |
| `/block <id>` / `/unblock <id>` | Restrict or restore user access |
| `/broadcast <msg>` | Rate-paced announcement/media broadcast (`<= 30 MB`) |
| `/sub_activate <id> <plan> [days]` | Grant or extend `go`, `pro`, or `max` pass |
| `/sub_deactivate <id>` / `/sub_status <id>` | Revoke or inspect subscription & quota |
| `/subscribers` / `/orders` | List active subscribers and payment/donation orders |
| `/coupon create\|list\|revoke` | Manage promo vouchers |
