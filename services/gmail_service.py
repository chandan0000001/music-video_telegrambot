"""
Hardened FamApp / UPI Gmail IMAP Payment Verification Service
Verifies incoming FamApp credit alerts strictly by:
1. Explicit opt-in flag (ENABLE_GMAIL_AUTO_VERIFY)
2. Official sender address match (no-reply@famapp.in)
3. Verified DKIM=pass (+ SPF/DMARC) in Authentication-Results headers
4. Incoming credit direction (explicitly rejects outgoing 'paid' emails)
5. Order creation time window check + exact INR amount + 12-digit UTR match
"""
import asyncio
import email
import html as html_lib
import imaplib
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.utils import parseaddr, parsedate_to_datetime
from typing import List, Optional, Tuple

from config import (
    ENABLE_GMAIL_AUTO_VERIFY,
    GMAIL_APP_PASSWORD,
    GMAIL_USER,
    PAYMENT_EMAIL_SENDERS,
)

logger = logging.getLogger(__name__)


def _decode_header_str(raw_value: Optional[str]) -> str:
    if not raw_value:
        return ""
    parts = []
    for chunk, encoding in decode_header(raw_value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(encoding or "utf-8", errors="replace"))
        else:
            parts.append(chunk)
    return "".join(parts)


def _extract_text_body(msg: email.message.Message) -> str:
    """Extract normalized text from plain and HTML MIME parts."""
    plain_chunks = []
    html_chunks = []
    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        ctype = (part.get_content_type() or "").lower()
        if part.get_content_maintype() == "multipart":
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        charset = part.get_content_charset() or "utf-8"
        decoded = payload.decode(charset, errors="replace")
        if ctype == "text/plain":
            plain_chunks.append(decoded)
        elif ctype == "text/html":
            stripped = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", decoded, flags=re.I | re.S)
            stripped = re.sub(r"<[^>]+>", " ", stripped)
            html_chunks.append(html_lib.unescape(stripped))
    combined = "\n".join(plain_chunks + html_chunks)
    return re.sub(r"\s+", " ", combined).strip()


def _parse_order_created_utc(order_created_at: Optional[str]) -> Optional[datetime]:
    if not order_created_at:
        return None
    try:
        clean = str(order_created_at).strip().replace("Z", "+00:00").replace(" ", "T")
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _has_verified_dkim_and_auth(msg: email.message.Message, sender_domain: str) -> bool:
    """Require DKIM pass for the sender domain alongside SPF or DMARC pass."""
    # Gmail prepends its own result. Never combine results across trust domains
    # or accept an upstream pass when Gmail reports authentication failure.
    headers = [str(h).lower() for h in msg.get_all("Authentication-Results", [])]
    trusted = [h for h in headers if re.match(r"^\s*mx\.google\.com\s*;", h)]
    if len(trusted) != 1:
        return False
    result = trusted[0]
    if re.search(r"\b(?:dkim|spf|dmarc)\s*=\s*(?:fail|softfail|permerror|temperror|none)\b", result):
        return False
    dkim_ok = False
    for clause in result.split(";")[1:]:
        if not re.match(r"\s*dkim\s*=\s*pass\b", clause):
            continue
        domains = re.findall(r"header\.d\s*=\s*([a-z0-9.-]+)", clause)
        domains += re.findall(r"header\.i\s*=\s*[^@\s]*@([a-z0-9.-]+)", clause)
        if domains and all(d == sender_domain or d.endswith("." + sender_domain) for d in domains):
            dkim_ok = True
    return dkim_ok and bool(re.search(r"\b(?:spf|dmarc)\s*=\s*pass\b", result))


class GmailService:
    """Verifies incoming FamApp credit notifications securely over Gmail IMAP."""

    def __init__(
        self,
        user: str = GMAIL_USER,
        app_password: str = GMAIL_APP_PASSWORD,
        auto_verify: bool = ENABLE_GMAIL_AUTO_VERIFY,
        allowed_senders: tuple[str, ...] = PAYMENT_EMAIL_SENDERS,
        batch_cache_ttl: float = 4.0,
        retry_delay: float = 2.5,
    ):
        self.user = (user or "").strip()
        self.app_password = (app_password or "").replace(" ", "").strip()
        self.auto_verify = bool(auto_verify)
        self.allowed_senders = tuple(s.lower() for s in allowed_senders if s)
        self.batch_cache_ttl = max(0.0, float(batch_cache_ttl))
        self.retry_delay = max(0.0, float(retry_delay))
        self._imap_sync_lock = threading.Lock()
        self._batch_cache_ts: float = 0.0
        self._batch_cache_emails: List[bytes] = []

    def _is_valid_fampay_credit_email(
        self,
        raw_bytes: bytes,
        utr: str,
        expected_amount: float,
        order_created_at: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Validate a single RFC822 FamApp credit email against strict cryptographic and field checks."""
        msg = email.message_from_bytes(raw_bytes)

        _, sender_addr = parseaddr(msg.get("From", ""))
        sender_addr = sender_addr.lower().strip()
        if not sender_addr or sender_addr not in self.allowed_senders or "@" not in sender_addr:
            return False, "Untrusted email sender."
        sender_domain = sender_addr.split("@", 1)[1]

        if not _has_verified_dkim_and_auth(msg, sender_domain):
            return False, "Failed DKIM/SPF header authentication."

        order_dt = _parse_order_created_utc(order_created_at)
        if order_dt and msg.get("Date"):
            try:
                mail_dt = parsedate_to_datetime(msg.get("Date"))
                if mail_dt.tzinfo is None:
                    mail_dt = mail_dt.replace(tzinfo=timezone.utc)
                if mail_dt.astimezone(timezone.utc) < (order_dt - timedelta(minutes=2)):
                    return False, "Email predates order creation window."
            except Exception:
                return False, "Unparseable email timestamp."

        subject = _decode_header_str(msg.get("Subject", ""))
        body = _extract_text_body(msg)
        full_text = re.sub(r"\s+", " ", f"{subject} {body}").strip()
        low_text = full_text.lower()

        # Strictly reject outgoing payment notifications ("Your payment of ... is successful" / "successfully paid")
        if any(phrase in low_text for phrase in ("successfully paid", "your payment of", "you paid ")):
            return False, "Outgoing payment notification ignored."

        # Require explicit incoming credit phrasing
        if not any(phrase in low_text for phrase in ("you received", "successfully received", "credited")):
            return False, "Not an incoming credit notification."

        # Exact bounded 12-digit UTR match
        if not re.search(rf"(?<!\d){re.escape(utr)}(?!\d)", full_text):
            return False, "UTR mismatch in FamApp email."

        # Exact received amount match
        amt_match = re.search(
            r"(?:you\s+(?:have\s+successfully\s+)?received|credited(?:\s+with)?)\s*(?:₹|rs\.?|inr)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
            full_text,
            flags=re.IGNORECASE,
        )
        if not amt_match:
            return False, "Could not verify credited amount in email."

        try:
            found_amount = float(amt_match.group(1).replace(",", ""))
        except ValueError:
            return False, "Invalid amount format in email."

        if abs(found_amount - float(expected_amount)) >= 0.01:
            return False, f"Credited amount ₹{found_amount:.2f} does not match ₹{float(expected_amount):.2f}."

        return True, f"✅ Payment of ₹{float(expected_amount):.2f} verified via FamApp receipt!"

    def _fetch_recent_famapp_emails(
        self,
        force_after_ts: Optional[float] = None,
    ) -> Tuple[Optional[List[bytes]], Optional[str], float]:
        """Serialize IMAP logins and share a short-TTL INBOX snapshot across queued requests."""
        with self._imap_sync_lock:
            now = time.monotonic()
            cache_fresh = (
                self._batch_cache_ts > 0.0
                and (now - self._batch_cache_ts) < self.batch_cache_ttl
            )
            already_refreshed = (
                force_after_ts is not None and self._batch_cache_ts > force_after_ts
            )
            if (force_after_ts is None and cache_fresh) or already_refreshed:
                return list(self._batch_cache_emails), None, self._batch_cache_ts

            since_date = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%d-%b-%Y")
            sender_domains = sorted({s.split("@", 1)[1] for s in self.allowed_senders if "@" in s})
            if not sender_domains:
                return None, "No payment senders configured.", 0.0
            imap: Optional[imaplib.IMAP4_SSL] = None
            try:
                imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=10)
                imap.login(self.user, self.app_password)
                status, _ = imap.select("INBOX", readonly=True)
                if status != "OK":
                    return None, "Could not open Gmail INBOX for payment check.", 0.0

                ids = set()
                for sender_domain in sender_domains:
                    status, data = imap.search(None, "SINCE", since_date, "FROM", sender_domain)
                    if status != "OK":
                        return None, "Could not search Gmail INBOX for FamApp emails.", 0.0
                    if data and data[0]:
                        ids.update(data[0].split())

                fetched: List[bytes] = []
                if ids:
                    for msg_id in sorted(ids, key=int, reverse=True)[:30]:
                        f_status, msg_data = imap.fetch(msg_id, "(RFC822)")
                        if f_status != "OK" or not msg_data:
                            continue
                        for part in msg_data:
                            if (
                                isinstance(part, tuple)
                                and len(part) >= 2
                                and isinstance(part[1], (bytes, bytearray))
                            ):
                                fetched.append(bytes(part[1]))

                snapshot_ts = time.monotonic()
                self._batch_cache_emails = fetched
                self._batch_cache_ts = snapshot_ts
                return list(fetched), None, snapshot_ts
            except Exception as e:
                logger.warning(f"Gmail IMAP verification error: {e}")
                return None, "Could not check Gmail right now; awaiting admin review.", 0.0
            finally:
                if imap is not None:
                    try:
                        imap.close()
                    except Exception:
                        pass
                    try:
                        imap.logout()
                    except Exception:
                        pass

    def _sync_check_utr_with_ts(
        self,
        utr: str,
        expected_amount: float,
        order_created_at: Optional[str] = None,
        force_after_ts: Optional[float] = None,
    ) -> Tuple[bool, str, float]:
        """Validate pre-conditions, fetch/reuse queued INBOX snapshot, and match UTR + amount."""
        if not self.user or not self.app_password:
            return False, "Gmail credentials not configured.", 0.0

        utr_clean = (utr or "").strip()
        if not re.fullmatch(r"\d{12}", utr_clean):
            return False, f"Invalid UTR format: '{utr_clean}'. Expected exactly 12 numeric digits.", 0.0

        if not self.auto_verify:
            return False, "Manual payment review required; email auto-verification is disabled.", 0.0

        emails, err_msg, snapshot_ts = self._fetch_recent_famapp_emails(force_after_ts=force_after_ts)
        if emails is None:
            return False, err_msg or "Could not check Gmail right now; awaiting admin review.", snapshot_ts
        if not emails:
            return False, "FamApp payment email not received yet. Try Check Again in a few seconds.", snapshot_ts

        utr_mismatch_reason: Optional[str] = None
        for raw_email in emails:
            ok, reason = self._is_valid_fampay_credit_email(
                raw_email,
                utr=utr_clean,
                expected_amount=expected_amount,
                order_created_at=order_created_at,
            )
            if ok:
                return True, reason, snapshot_ts
            unrelated = {
                "UTR mismatch in FamApp email.", "Email predates order creation window.",
                "Outgoing payment notification ignored.", "Not an incoming credit notification.",
            }
            # Only a receipt mentioning this UTR can warrant manual review;
            # unrelated mail must not suppress the delayed inbox refresh.
            mentions_utr = utr_clean in _extract_text_body(email.message_from_bytes(raw_email))
            if mentions_utr and reason not in unrelated and utr_mismatch_reason is None:
                utr_mismatch_reason = reason

        if utr_mismatch_reason:
            return False, f"Manual review needed ({utr_mismatch_reason})", snapshot_ts
        return False, "FamApp payment email not received yet. Try Check Again in a few seconds.", snapshot_ts

    def _sync_check_utr(
        self,
        utr: str,
        expected_amount: float,
        order_created_at: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Connect read-only to Gmail IMAP and check recent FamApp credit alerts for exact UTR + amount."""
        ok, reason, _ = self._sync_check_utr_with_ts(utr, expected_amount, order_created_at)
        return ok, reason

    async def verify_utr_payment(
        self,
        utr: str,
        expected_amount: float,
        order_created_at: Optional[str] = None,
    ) -> Tuple[bool, str]:
        """Queue IMAP UTR verification with a shared short-TTL batch cache and automatic delayed retry."""
        ok, reason, snapshot_ts = await asyncio.to_thread(
            self._sync_check_utr_with_ts, utr, expected_amount, order_created_at, None
        )
        if ok or snapshot_ts == 0.0 or reason.startswith("Manual review needed"):
            return ok, reason

        if self.retry_delay > 0:
            await asyncio.sleep(self.retry_delay)
            ok, reason, _ = await asyncio.to_thread(
                self._sync_check_utr_with_ts,
                utr,
                expected_amount,
                order_created_at,
                snapshot_ts,
            )
        return ok, reason


gmail_service = GmailService()
