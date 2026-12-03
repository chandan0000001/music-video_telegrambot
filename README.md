# 🎵 Telegram Music & Video Downloader Bot

> **Bot Name:** Music & Video Downloader ([@songsuperzxbot](https://t.me/songsuperzxbot))
> **Developer:** Chandan ([@coder_chandan](https://t.me/coder_chandan))
> **Repository:** [chandan0000001/music-video_telegrambot](https://github.com/chandan0000001/music-video_telegrambot)
> **HD Demo Video:** [Watch Demo Video (1080p 60fps MP4)](https://github.com/chandan0000001/music-video_telegrambot/raw/main/assets/demo.mp4) · [English 9:16 Demo](https://github.com/chandan0000001/music-video_telegrambot/raw/main/video/music-video-bot-9x16-english.mp4) · [Hindi 9:16 Demo](https://github.com/chandan0000001/music-video_telegrambot/raw/main/video/music-video-bot-9x16-hindi.mp4)

An asynchronous Telegram bot built with **Python 3.11+**, **aiogram 3**, **SQLite (WAL + persistent FSM storage)**, and **FFmpeg**. Searches music, extracts high-fidelity audio (`MP3`, `M4A`, `WAV` up to `320k`), downloads YouTube (`144p`–`2160p`/`4K` MP4), and fetches **original uploaded quality** from **Instagram** and **𝕏 (Twitter)** — with native MTProto uploads up to **2000 MB (2 GB)**.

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
  <br><br>
  <a href="https://github.com/chandan0000001/music-video_telegrambot/raw/main/video/music-video-bot-9x16-english.mp4">
    <img src="https://img.shields.io/badge/Demo_9%3A16-English_Reel_(MP4)-2563EB?style=for-the-badge&logo=youtube&logoColor=white" alt="Watch English 9:16 Demo Video" />
  </a>
  &nbsp;
  <a href="https://github.com/chandan0000001/music-video_telegrambot/raw/main/video/music-video-bot-9x16-hindi.mp4">
    <img src="https://img.shields.io/badge/Demo_9%3A16-Hindi_Reel_(MP4)-EA580C?style=for-the-badge&logo=youtube&logoColor=white" alt="Watch Hindi 9:16 Demo Video" />
  </a>
</div>

---

## 📚 Documentation Hub

Detailed guides live in [`docs/`](docs/):

| Guide | What It Covers |
| :--- | :--- |
| **[💻 Installation & Deployment](docs/INSTALLATION.md)** | Arch, Ubuntu, macOS, Windows & Termux setup, `@BotFather`, `.env` configuration, and 24/7 `systemd` VPS setup |
| **[📖 Features, Payments & Admin](docs/FEATURES_AND_PAYMENTS.md)** | YouTube Music/4K, Instagram & X original quality, FamPay UPI & queued Gmail auto-verification, referrals, coupons & `/admin` commands |
| **[🛡️ Security, Testing & FAQs](docs/SECURITY_AND_FAQ.md)** | Payment anti-fraud/anti-spam rules, DKIM/SPF checks, security review logs, `pytest` guide (`299 passed`) & FAQs |
| **[⚙️ Environment Template](.env.example)** | Ready-to-copy `.env` variables for tokens, FamPay UPI, Gmail IMAP verification, tiers & concurrency limits |

---

## 📱 Main Menu & Navigation

Send `/start` for a welcome message and two rows of Telegram reply buttons.

| Row | Buttons |
| --- | --- |
| Platforms | ▶️ YouTube · 📸 Instagram · 𝕏 X/Twitter |
| Actions | 🎵 Search Song · ☰ More |
| More | VIP Plans · Status · Invite & Earn · Redeem Coupon · History · Help · Donate · Main Menu |

Administrators also see the Admin button under **More**.

- **YouTube:** Paste a link or open the YouTube menu. Available video qualities through 720p are free. Choose a paid pass for higher qualities.
- **Checkout:** Pay the exact amount shown in the UPI QR card, then submit the 12-digit UTR. Use **Check status** if your payment is under review.
- **Instagram & X:** Paste a link to fetch media in its original quality.

---

## 💎 Pricing & Support Tiers (INR UPI)

| Tier | Price (INR) | Validity | Daily Quota | Unlocks |
| :--- | :--- | :--- | :--- | :--- |
| **Normal (Free)** | **₹0** | Lifetime | Unlimited | `144p`–`720p` YouTube MP4, IG/X original media & all music (`128k`–`320k`) |
| **⚡ Light 1080p (`go`)** | **₹9** | 30 Days | 30 Videos/day | Unlocks Full HD `1080p` YouTube downloads for 1 month |
| **🚀 Pro 4K (`pro`)** | **₹19** | 30 Days | 60 Videos/day | Unlocks `2K 1440p` & `4K 2160p` + VIP Queue Priority |
| **👑 MAX VIP (`max`)** | **₹149** | 365 Days | 150 Videos/day | Full year `4K` + 2 GB MTProto downloads + VIP Fast-Track |
| **❤️ Donate (`/donate`)** | **₹4+** | One-Time | — | INR-only UPI QR support with synchronized auto receipt confirmation |

---

## 🏗️ Architecture & Animated Workflow

<div align="center">
  <img src="assets/workflow-flow.gif" alt="Animated end-to-end Telegram bot workflow: Input & Spam Guard -> Quality Picker -> FamPay UPI & DKIM -> Priority Queue -> yt-dlp + FFmpeg -> MTProto Upload" width="820" />
</div>

<br>

```mermaid
flowchart TD
    User[Telegram User] --> Guard{Blocked / Throttled / Spam?}
    Guard -->|Yes| Deny[Restrict Access]
    Guard -->|No| Input{Platform / Search / Link}
    Input -->|YouTube| Quality[Select Audio or Video Quality]
    Input -->|Instagram / X| Original[Original Quality Extractor]
    Quality -->|HD/4K Paywall| UPI[FamPay UPI QR + Queued Gmail DKIM Check]
    UPI -->|Verified| Queue[VIP Priority / FIFO Queue]
    Quality -->|Free| Queue
    Original --> Queue
    Queue --> Proc[yt-dlp + FFmpeg + Proxy Failover]
    Proc --> Upload[Bot API <=48MB or MTProto <=2GB]
    Upload --> Clean[Temp Dir & Session Cleanup]
```

---

## ⚡ Quick Start

```bash
git clone https://github.com/chandan0000001/music-video_telegrambot.git
cd music-video_telegrambot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # Fill BOT_TOKEN, ADMIN_IDS, PAYMENT_UPI_ID, etc.
python bot.py
```

Run the test suite (`299 passed in 36.30s`):
```bash
pytest tests/ -v
```

👉 Full platform-specific steps, `systemd` services, `.env` options, security hardening details, and FAQs are in **[docs/](docs/)**.

---

## ❤️ Support Maintaining This Open-Source Project

If this repository helps you or saves you time, you can support ongoing server, proxy, and open-source maintenance costs:

### 🇮🇳 Inside India — UPI QR (FamPay / GPay / PhonePe / Paytm)

<div align="center">
  <img src="assets/donate_upi_qr.png" alt="Support via UPI QR (Inside India)" width="240" />
</div>

### 🌍 Outside India — Solana (`SOL`)

```text
AaBsnrCH31ScYcPbQnMtjy36eas2bjTheQDnPDzEWZq3
```
