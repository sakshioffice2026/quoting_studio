from flask import Blueprint, render_template, redirect, url_for, flash
from flask_login import login_required, current_user

from ..services.domain import notification_service

notification_bp = Blueprint('notification', __name__)


@notification_bp.route('/notifications')
@login_required
def index():
    return render_template(
        'notifications.html',
        notifications=notification_service.list_for_user(current_user.tenant_id, current_user.id),
        unread=notification_service.unread_count(current_user.tenant_id, current_user.id),
    )


@notification_bp.route('/notifications/<int:notification_id>/open', methods=['POST'])
@login_required
def open_item(notification_id):
    try:
        item = notification_service.mark_read(
            current_user.tenant_id, current_user.id, notification_id)
    except LookupError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('notification.index'))
    if item.survey_id:
        return redirect(url_for('survey.detail', survey_id=item.survey_id))
    return redirect(url_for('notification.index'))


@notification_bp.route('/notifications/read-all', methods=['POST'])
@login_required
def read_all():
    notification_service.mark_all_read(current_user.tenant_id, current_user.id)
    return redirect(url_for('notification.index'))


@notification_bp.app_context_processor
def inject_unread_notifications():
    def unread_notifications():
        if not current_user.is_authenticated:
            return 0
        tenant_id = getattr(current_user, 'tenant_id', None)
        if not tenant_id:
            return 0
        return notification_service.unread_count(tenant_id, current_user.id)
    return {'unread_notifications': unread_notifications}
