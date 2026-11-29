# 🛡️ Security Hardening, Automated Testing & FAQs

[← Back to README](../README.md)

---

## 🔒 Security Architecture & Audit Hardening

Current controls include:

- **Payment ownership & strict approval:** Submission, cancellation, and recheck verify `order["telegram_id"] == user.id`. `atomic_claim_and_mark_paid()` / `mark_order_paid()` enforce strict `pending` + non-expired + SQLite `UNIQUE(utr_number)` transactions with no permissive fallback.
- **Per-order fulfillment lock:** `orders.fulfilled_at` (`claim_order_fulfillment()`) prevents repeated paid deliveries or duplicate admin approval triggers.
- **Atomic premium quota consumption:** Daily HD subscription quotas use conditional SQLite writes (`WHERE ... used < daily_limit` with midnight rollover) and automatic failure/cancel refunds (`refund_subscription_video_quota()`).
- **Strict FamApp Gmail auto-verification & anti-abuse (`GmailService`, `PaymentAbuseGuard`):**
  - Disabled by default (`ENABLE_GMAIL_AUTO_VERIFY=false`).
  - Validates exact `no-reply@famapp.in` / `noreply@famapp.in` sender, cryptographic `DKIM=pass` (+ `SPF`/`DMARC`), incoming credit direction (rejects `"Your payment ... is successful"` / `"successfully paid"`), `order_created_at - 2m` window, exact INR amount, and 12-digit UTR — behind a single-flight `4s` IMAP snapshot queue + `2.5s` auto-retry.
  - Enforces max **`MAX_ACTIVE_PENDING_ORDERS=3`** open pending orders per user, **5** verification attempts per order, SQLite-persisted weighted **30-minute payment bans** (`max_points=6` over 15m across restarts from duplicate UTRs, admin rejections, or exhausted orders), and **120-second** per-user admin alert cooldowns.
- **Access & spam controls:** `ThrottlingMiddleware` enforces blocked-user checks and sliding-window request caps across messages, callbacks, and inline queries (`RATE_LIMIT_REQUESTS=5` per `10s`; `15` per `60s` for inline searches; `25` per window for VIPs; exempt for admins). `LinkSpamGuard` enforces a `6s` download link cooldown with automatic `10-minute` bans on repeated violations.
- **Privacy & queue isolation:** `/history` routes personal history to private DM in groups; admin upload bypasses exclude counted queue slots; active/upload-queued job directories are protected from temp disk sweeps.
- **Log secret redaction & sanitization:** `RedactingFilter` + `RedactingFormatter` scrub `BOT_TOKEN`, `GMAIL_APP_PASSWORD`, and `TELEGRAM_API_HASH` from log messages, arguments, and rendered tracebacks (`exc_info=True`). Media extractors keep TLS verification enabled; UI names are HTML-escaped; FFmpeg runs argument lists without shell interpolation and sanitizes metadata.
- **URL validation & credentials:** Initial SSRF filters block private/loopback/metadata IPs (connection-time DNS/redirect SSRF checks remain a review item). Secrets stay out of Git via `.env`.

No claim of a complete penetration test or vulnerability-free deployment is made.

---

## 📜 Chronological Security Review Notes

### Security review — 26 November 2026
Hardened order ownership for payment submission, recheck and cancellation; shared a five-attempt verification budget across entry points; throttled download/search/coupon callbacks; added pre-handler blocked-user checks; restored TLS verification; HTML-escaped welcome names; added per-order fulfillment idempotency (`fulfilled_at`), atomic quota deductions, bounded caches, admin upload slot accounting, `/history` private DM routing, and active-job cleanup protection. Remaining review items noted: connection-time redirect SSRF checks, direct `yt-dlp` byte caps outside bounded carousels, and dependency advisories.

### Payment, Quality & Anti-Abuse Update — 29 November 2026
- **Strict DKIM/SPF FamApp Auto-Verification (`services/gmail_service.py`):** Requires `no-reply@famapp.in` + `DKIM=pass` (+ `SPF`/`DMARC`), incoming credit wording, `order_created_at - 2m` recency, exact INR amount, and 12-digit UTR behind a serialized batch IMAP snapshot (`4s` TTL + `2.5s` automatic retry).
- **Payment Anti-Fraud & Anti-Spam (`utils/rate_limiter.py`, `handlers/payment.py`, `database.py`):** Added `MAX_ACTIVE_PENDING_ORDERS=3`, cross-order weighted `PaymentAbuseGuard` cooldowns (30-min block persisted in SQLite `payment_bans` across restarts), and 120s per-user admin alert cooldowns.
- **Original Media Quality & Clean Quick Bar:** Removed 1080p FFmpeg downscaling from Instagram and added `❤️ DONATE` (`₹4+` INR UPI) on page 1 of a collapsible Quick Bar.
- **Post-Audit Hardening (`HIGH-1`, `HIGH-2`, `MED-3`, `MED-4`, `LOW-2`, `LOW-3`, `LOW-4`):**
  - Attached `ThrottlingMiddleware` to `dp.inline_query` (`bot.py`, `utils/rate_limiter.py`) with blocked-user handling and a dedicated `15/60s` inline search sliding window (`inline_rate_limiter`) to prevent `yt-dlp` inline flood exhaustion without disrupting fast typing.
  - Cleaned redundant dead order checks and added explicit `from_user` null guards in `handlers/payment.py`.
  - Persisted `PaymentAbuseGuard` bans in SQLite (`payment_bans` table via `database.py`) so active fraud cooldowns survive bot restarts.
  - Upgraded `utils/logger.py` with `RedactingFormatter` + extended `RedactingFilter` to redact `BOT_TOKEN`, `GMAIL_APP_PASSWORD`, and `TELEGRAM_API_HASH` inside formatted exception tracebacks (`exc_info=True`).
  - Added explicit `yt-dlp` `max_filesize` + pre-flight/progress size cap (`MAX_DOWNLOAD_SIZE_MB=1980` / 1.98 GB) in `services/media_service.py` with user warning (`coming soon`) and automatic VIP quota refund.
  - Added bounded eviction (`prune_stale()`, `max_tracked_users=10000`) to `UserRateLimiter`, `LinkSpamGuard`, and `PaymentAbuseGuard`, wired into the periodic cleaner sweep (`utils/disk_cleaner.py`).
  - Wrapped `DownloadQueueManager._queue_loop()` (`utils/queue_manager.py`) in exception recovery handling so transient errors never kill queue updates.

---

## 🧪 Automated Testing

```bash
source .venv/bin/activate
pytest tests/ -v
```

Latest verified suite result:
```text
============================= 226 passed in 22.89s =============================
```

---

## ❓ Troubleshooting & FAQs

### Q: Why does the bot say `BOT TOKEN NOT CONFIGURED`?
Set `BOT_TOKEN` cleanly in your `.env` file with the token from `@BotFather`.

### Q: How does the bot upload files larger than 50 MB on Telegram?
1. **Native MTProto (up to 2000 MB / 2 GB):** Configure `TELEGRAM_API_ID` and `TELEGRAM_API_HASH` in `.env` for uncompressed uploads directly to Telegram Data Centers.
2. **Zero-Reencode Chunking (Fallback):** Without MTProto, files above 48 MB split losslessly into 40–45 MB MP4 parts.

### Q: Why does YouTube download separate video + audio streams on AWS?
YouTube serves high-res adaptive streams separately (`DASH`). The server downloads both and merges them with FFmpeg (`merge_output_format: "mp4"`) before uploading a single playable `.mp4`.

### Q: How do I supply `cookies.txt` or fallback proxies?
- **Telegram Upload:** As admin, upload `cookies.txt` or `proxies.txt` directly in chat to apply live without restarting.
- **Server Chrome Sync:** Run `.venv/bin/python scripts/sync_chrome_cookies.py chrome cookies.txt`.
- **Fallback Proxies:** Populate `proxies.txt` or `YOUTUBE_PROXIES`; proxies only serve tiny JSON metadata requests (~50 KB) when Google flags the server IP.
- **PaaS (`Railway`/`Render`):** Encode `base64 -w 0 cookies.txt` into `YOUTUBE_COOKIES_BASE64`.

### Q: Are temp download files cleaned up automatically?
Yes. Every job uses an isolated folder under `temp/` cleaned immediately inside `finally`, plus a background 30-minute safety sweeper.

### Q: How do I adjust rate limits or payment caps?
Edit `RATE_LIMIT_REQUESTS`, `RATE_LIMIT_WINDOW`, `MAX_ACTIVE_PENDING_ORDERS`, `MIN_DONATE_AMOUNT`, or pricing keys in `.env`.
