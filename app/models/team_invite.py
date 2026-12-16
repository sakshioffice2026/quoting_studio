import secrets
from datetime import datetime, timedelta

from ..extensions import db


class TeamInvite(db.Model):
    """Single-use, expiring, revocable link an Admin sends to a staff member.
    The token is the only thing in the URL; company and role come from this row."""

    __tablename__ = 'team_invites'

    id         = db.Column(db.Integer, primary_key=True)
    tenant_id  = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    role       = db.Column(db.String(20), nullable=False)
    token      = db.Column(db.String(64), nullable=False, unique=True, index=True)

    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)

    used_at    = db.Column(db.DateTime, nullable=True)
    used_by    = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    revoked_at = db.Column(db.DateTime, nullable=True)

    DEFAULT_TTL_DAYS = 7

    @staticmethod
    def new_token() -> str:
        return secrets.token_urlsafe(32)

    @staticmethod
    def default_expiry(days: int | None = None) -> datetime:
        return datetime.utcnow() + timedelta(days=days or TeamInvite.DEFAULT_TTL_DAYS)

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None

    @property
    def is_used(self) -> bool:
        return self.used_at is not None

    @property
    def is_expired(self) -> bool:
        return datetime.utcnow() > self.expires_at

    @property
    def is_active(self) -> bool:
        return not (self.is_revoked or self.is_used or self.is_expired)

    @property
    def status_label(self) -> str:
        if self.is_revoked:
            return 'Revoked'
        if self.is_used:
            return 'Used'
        if self.is_expired:
            return 'Expired'
        return 'Active'

    def __repr__(self):
        return f'<TeamInvite {self.id} role={self.role} {self.status_label}>'
