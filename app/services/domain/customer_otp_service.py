import secrets
from datetime import datetime, timedelta

from werkzeug.security import generate_password_hash, check_password_hash

from ...extensions import db
from ...models.user import User, UserRole
from ...models.customer_login_otp import CustomerLoginOtp
from .email_service import send_email

OTP_VALID_MINUTES    = 30
MAX_WRONG_ATTEMPTS   = 3
MAX_REQUESTS_PER_DAY = 3


def _customer_by_email(email: str):
    email = (email or '').strip().lower()
    if not email:
        return None
    return User.query.filter(
        db.func.lower(User.email) == email,
        User.role == UserRole.CUSTOMER,
        User.is_active.is_(True),
    ).first()


def request_otp(email: str) -> str:
    """Returns 'sent', 'limit' or 'not_found'. Raises if the email cannot be sent."""
    user = _customer_by_email(email)
    if not user:
        return 'not_found'

    now = datetime.utcnow()
    count = CustomerLoginOtp.query.filter(
        CustomerLoginOtp.user_id == user.id,
        CustomerLoginOtp.created_at >= now - timedelta(hours=24),
    ).count()
    if count >= MAX_REQUESTS_PER_DAY:
        return 'limit'

    code = f'{secrets.randbelow(1000000):06d}'
    db.session.add(CustomerLoginOtp(
        user_id=user.id,
        code_hash=generate_password_hash(code),
        expires_at=now + timedelta(minutes=OTP_VALID_MINUTES),
        attempts=0,
    ))
    try:
        db.session.flush()
        send_email(
            user.tenant,
            user.email,
            'Your FenestraOne login code',
            f'<p>Your login code is <strong>{code}</strong>.</p>'
            f'<p>It is valid for {OTP_VALID_MINUTES} minutes.</p>',
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return 'sent'


def verify_otp(email: str, code: str):
    """Returns (user, 'ok') or (None, 'invalid' | 'expired' | 'locked')."""
    user = _customer_by_email(email)
    if not user:
        return None, 'invalid'

    otp = (CustomerLoginOtp.query
           .filter_by(user_id=user.id)
           .order_by(CustomerLoginOtp.id.desc())
           .first())
    now = datetime.utcnow()
    if not otp or otp.used_at is not None or otp.expires_at < now:
        return None, 'expired'
    if otp.attempts >= MAX_WRONG_ATTEMPTS:
        return None, 'locked'

    if not check_password_hash(otp.code_hash, (code or '').strip()):
        otp.attempts += 1
        db.session.commit()
        return None, 'invalid'

    otp.used_at = now
    user.last_login = now
    db.session.commit()
    return user, 'ok'
