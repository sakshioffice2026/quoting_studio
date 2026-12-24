from datetime import datetime

from ..extensions import db


class NotificationEvent:
    SURVEY_SCHEDULED = 'SURVEY_SCHEDULED'
    SURVEY_SUBMITTED = 'SURVEY_SUBMITTED'
    SURVEY_REQUOTE = 'SURVEY_REQUOTE'


class Notification(db.Model):
    __tablename__ = 'notifications'

    id         = db.Column(db.Integer, primary_key=True)
    tenant_id  = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False)
    user_id    = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    survey_id  = db.Column(db.Integer, db.ForeignKey('surveys.id', ondelete='CASCADE'), nullable=True)
    event_type = db.Column(db.String(30), nullable=False)
    message    = db.Column(db.String(500), nullable=False)
    is_read    = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.Index('ix_notifications_user_unread', 'tenant_id', 'user_id', 'is_read'),
    )

    def __repr__(self):
        return f'<Notification {self.event_type} user={self.user_id}>'
