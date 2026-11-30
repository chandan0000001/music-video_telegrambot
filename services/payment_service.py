"""
Payment Service for UPI Dynamic QR Generation and Auto-Verification
Generates branded QR images with pre-filled GPay UPI parameters and verifies transactions.
"""
import io
import logging
import re
from typing import Optional, Tuple
import qrcode
from PIL import Image

from config import (
    PAYMENT_UPI_ID,
    PAYMENT_MERCHANT_NAME,
    SUBSCRIPTION_PLANS,
)
from database import db
from services.gmail_service import gmail_service
from utils.rate_limiter import payment_abuse_guard

logger = logging.getLogger(__name__)


class PaymentService:
    """Handles UPI payment flow, QR generation, and automated verification."""

    @staticmethod
    def get_price(order_type: str, quality: Optional[str] = None) -> float:
        """Get price in INR for given plan key or target resolution."""
        if order_type == "single":
            if quality in ("1440p", "2160p"):
                return float(SUBSCRIPTION_PLANS["pro"]["price"])
            if quality == "1080p":
                return float(SUBSCRIPTION_PLANS["go"]["price"])
            return 0.0

        plan_key = order_type.replace("sub_", "").lower()
        if plan_key == "light":
            plan_key = "go"

        if plan_key in SUBSCRIPTION_PLANS:
            return float(SUBSCRIPTION_PLANS[plan_key]["price"])

        return float(SUBSCRIPTION_PLANS["go"]["price"])

    @staticmethod
    def generate_upi_uri(amount: float, order_id: str, note: str = "HD Video Download") -> str:
        """Construct standard NPCI UPI URI scheme for FamPay / GPay / all UPI apps (INR only)."""
        from urllib.parse import quote
        if not PAYMENT_UPI_ID or "@" not in PAYMENT_UPI_ID:
            raise ValueError("Payment UPI ID is not configured")
        clean_note = quote(note, safe="")
        clean_name = quote(PAYMENT_MERCHANT_NAME, safe="")
        return (
            f"upi://pay?pa={quote(PAYMENT_UPI_ID, safe='@')}"
            f"&pn={clean_name}"
            f"&am={amount:.2f}"
            f"&tr={order_id}"
            f"&tn={clean_note}"
            f"&cu=INR"
        )

    def generate_qr_bytes(self, amount: float, order_id: str, note: str = "HD Video Download") -> Tuple[bytes, str]:
        """
        Generate PNG QR code bytes and UPI URI for immediate display.
        Returns (png_bytes, upi_uri).
        """
        upi_uri = self.generate_upi_uri(amount, order_id, note)
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=10,
            border=2,
        )
        qr.add_data(upi_uri)
        qr.make(fit=True)

        img = qr.make_image(fill_color="black", back_color="white")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), upi_uri

    async def verify_order_utr(self, order_id: str, utr_number: str, *, user_submission: bool = True) -> Tuple[bool, str]:
        """
        Automated verification of submitted 12-digit UTR.
        1. Validates format (12 digits).
        2. Validates uniqueness (anti-replay fraud protection).
        3. Checks Gmail IMAP for confirmation.
        4. If verified, marks order paid and activates entitlement.
        """
        utr_clean = utr_number.strip()
        if not re.fullmatch(r"[0-9]{12}", utr_clean):
            return False, "❌ Invalid format: UTR must be exactly 12 numeric digits."

        order = await db.get_order(order_id)
        if not order:
            return False, "❌ Order not found."

        if order["status"] == "paid":
            return True, "✅ Order has already been paid and activated."

        if db.is_order_expired(order):
            return False, "❌ Order Expired: The 10-minute validity period has elapsed. Please start a new request to get a fresh QR."

        if order["status"] != "pending":
            return False, "This order is no longer pending."

        user_id = int(order.get("telegram_id") or 0)
        is_blocked, block_msg = await payment_abuse_guard.check_payment_allowed(user_id)
        if is_blocked:
            return False, block_msg

        if user_submission and await db.increment_order_attempts(order_id) > 5:
            await db.mark_order_expired(order_id)
            await payment_abuse_guard.record_failed_attempt(user_id, weight=2)
            return False, "Verification attempt limit reached. Create a new order."

        # Pre-check: Has this UTR been used in another order?
        if await db.is_utr_already_used(utr_clean, exclude_order_id=order_id):
            await payment_abuse_guard.record_failed_attempt(user_id, weight=3)
            return False, "❌ Fraud Alert: This UTR has already been claimed by another transaction."

        # Record UTR against order
        await db.record_order_utr(order_id, utr_clean)

        expected_amount = float(order["amount_inr"])
        verified, msg = await gmail_service.verify_utr_payment(
            utr_clean, expected_amount, order_created_at=order.get("created_at")
        )

        if verified:
            # CRIT-2: Atomic claim inside exclusive transaction to prevent double-spending race conditions
            success, paid_order, claim_msg = await db.atomic_claim_and_mark_paid(order_id, utr_clean)
            if success:
                await payment_abuse_guard.clear_user(user_id)
                return True, f"✅ Payment of ₹{expected_amount:.2f} successfully verified!"
            return False, claim_msg

        # An absent/delayed receipt or disabled automation is not evidence of abuse.
        return False, msg


payment_service = PaymentService()
