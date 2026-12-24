from flask import current_app

from ...extensions import db
from ...models.notification import Notification
from ...models.user import User, UserRole


def notify(tenant_id: int, event_type: str, message: str, survey_id=None, user_ids=None):
    """Create in-app alerts. Without user_ids, every active Admin of the tenant
    is alerted. A failure is logged and never breaks the calling workflow.
    Call only after the caller has committed its own changes."""
    try:
        query = User.query.filter(User.tenant_id == tenant_id, User.is_active.is_(True))
        if user_ids is None:
            query = query.filter(User.role == UserRole.ADMIN)
        else:
            query = query.filter(User.id.in_([i for i in user_ids if i]))
        for user in query.all():
            db.session.add(Notification(
                tenant_id=tenant_id,
                user_id=user.id,
                survey_id=survey_id,
                event_type=event_type,
                message=message[:500],
            ))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning('In-app notification %s failed: %s', event_type, exc)


def list_for_user(tenant_id: int, user_id: int, limit: int = 100):
    return (Notification.query
            .filter_by(tenant_id=tenant_id, user_id=user_id)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit)
            .all())


def unread_count(tenant_id: int, user_id: int) -> int:
    return Notification.query.filter_by(
        tenant_id=tenant_id, user_id=user_id, is_read=False).count()


def mark_read(tenant_id: int, user_id: int, notification_id: int):
    item = Notification.query.filter_by(
        id=notification_id, tenant_id=tenant_id, user_id=user_id).first()
    if not item:
        raise LookupError('Notification not found')
    item.is_read = True
    db.session.commit()
    return item


def mark_all_read(tenant_id: int, user_id: int):
    Notification.query.filter_by(
        tenant_id=tenant_id, user_id=user_id, is_read=False
    ).update({'is_read': True}, synchronize_session=False)
    db.session.commit()
