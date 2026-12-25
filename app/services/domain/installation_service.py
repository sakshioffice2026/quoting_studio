from datetime import datetime, date

from ...extensions import db
from ...models.order import Order, OrderStatus
from ...models.manufacturing_job import ManufacturingJob, JobStatus
from ...models.installation import (
    Installation, InstallationItem, InstallationStatus, TestResult,
)


# ------------------------------------------------------------------ #
#  Read helpers
# ------------------------------------------------------------------ #

def get_installation(tenant_id: int, installation_id: int) -> Installation | None:
    return Installation.query.filter_by(id=installation_id, tenant_id=tenant_id).first()


def list_for_order(tenant_id: int, order_id: int) -> list[Installation]:
    from sqlalchemy import asc
    return (Installation.query
            .filter_by(tenant_id=tenant_id, order_id=order_id)
            .order_by(asc(Installation.created_at))
            .all())


def list_installations(tenant_id: int, status: str | None = None,
                       assigned_to: int | None = None) -> list[Installation]:
    from sqlalchemy import desc
    q = Installation.query.filter_by(tenant_id=tenant_id)
    if status:
        q = q.filter_by(status=status)
    if assigned_to:
        q = q.filter_by(assigned_to=assigned_to)
    return q.order_by(desc(Installation.created_at)).all()


def installed_opening_ids(tenant_id: int, order_id: int) -> set[int]:
    """Openings already assigned to any installation of this order."""
    rows = (InstallationItem.query
            .join(Installation, Installation.id == InstallationItem.installation_id)
            .filter(
                InstallationItem.tenant_id == tenant_id,
                Installation.tenant_id == tenant_id,
                Installation.order_id == order_id,
            )
            .with_entities(InstallationItem.opening_id)
            .all())
    return {r[0] for r in rows}


def pending_openings(tenant_id: int, order_id: int) -> list:
    """Openings ready to install: every manufacturing job on the order is
    Completed and the opening is not yet assigned to an installation."""
    from types import SimpleNamespace
    from ...models.window import Window

    order = Order.query.filter_by(id=order_id, tenant_id=tenant_id).first()
    if not order:
        return []
    jobs = ManufacturingJob.query.filter_by(tenant_id=tenant_id, order_id=order_id).all()
    if not jobs or any(j.status != JobStatus.COMPLETED for j in jobs):
        return []
    taken = installed_opening_ids(tenant_id, order_id)
    done = {j.opening_id for j in jobs}
    windows = Window.query.filter_by(project_id=order.project_id).order_by(Window.id).all()
    return [SimpleNamespace(id=None, opening_id=w.id, opening=w)
            for w in windows if w.id in done and w.id not in taken]


def orders_ready_for_installation(tenant_id: int) -> list[dict]:
    """Confirmed orders whose manufactured openings are still waiting to be scheduled."""
    from sqlalchemy import desc
    orders = (Order.query
              .filter_by(tenant_id=tenant_id, status=OrderStatus.CONFIRMED)
              .order_by(desc(Order.created_at))
              .all())
    rows = []
    for order in orders:
        pending = pending_openings(tenant_id, order.id)
        if pending:
            rows.append({'order': order, 'pending': pending})
    return rows


def completed_opening_ids(tenant_id: int, order_id: int) -> set[int]:
    rows = (InstallationItem.query
            .join(Installation, Installation.id == InstallationItem.installation_id)
            .filter(
                InstallationItem.tenant_id == tenant_id,
                Installation.tenant_id == tenant_id,
                Installation.order_id == order_id,
                Installation.status == InstallationStatus.COMPLETED,
            )
            .with_entities(InstallationItem.opening_id)
            .all())
    return {r[0] for r in rows}


def is_order_fully_installed(tenant_id: int, order_id: int) -> bool:
    """INSTALL-COMPLETED for every manufactured opening."""
    jobs = ManufacturingJob.query.filter_by(tenant_id=tenant_id, order_id=order_id).all()
    if not jobs:
        return False
    done = completed_opening_ids(tenant_id, order_id)
    return all(j.opening_id in done for j in jobs)


def order_summary(tenant_id: int, order_id: int) -> dict:
    """Order-level installation progress across every installation visit."""
    jobs = ManufacturingJob.query.filter_by(tenant_id=tenant_id, order_id=order_id).all()
    total = len(jobs)

    manufactured = {j.opening_id for j in jobs if j.status == JobStatus.COMPLETED}
    items = (InstallationItem.query
             .join(Installation, Installation.id == InstallationItem.installation_id)
             .filter(
                 InstallationItem.tenant_id == tenant_id,
                 Installation.tenant_id == tenant_id,
                 Installation.order_id == order_id,
             )
             .all())

    completed = completed_opening_ids(tenant_id, order_id)
    open_snags = sum(1 for i in items if i.has_open_snag)
    scheduled = {i.opening_id for i in items}

    summary = {
        'total':       total,
        'delivered':   len(manufactured),
        'scheduled':   len(scheduled),
        'installed':   len(completed),
        'open_snags':  open_snags,
        'unscheduled': len(manufactured - scheduled),
    }
    summary['pending'] = total - summary['installed']
    return summary


def flow_snapshot(tenant_id: int, project_id: int | None) -> dict | None:
    """
    Project-level Installation snapshot for the /leads/<id>/flow timeline.
    Returns None when nothing has reached the Installation stage yet.
    """
    if not project_id:
        return None

    orders = Order.query.filter_by(
        tenant_id=tenant_id,
        project_id=project_id,
    ).all()
    if not orders:
        return None

    order_ids = [o.id for o in orders]

    installations = (Installation.query
                     .filter(
                         Installation.tenant_id == tenant_id,
                         Installation.order_id.in_(order_ids),
                     )
                     .order_by(Installation.created_at)
                     .all())

    ready = sum(len(pending_openings(tenant_id, oid)) for oid in order_ids)

    if not installations:
        if not ready:
            return None
        return {
            'installations':     [],
            'status':            None,
            'fully_installed':   False,
            'ready_to_schedule': ready,
            'openings':          0,
            'passed':            0,
            'open_snags':        0,
        }

    statuses = {i.status for i in installations}
    job_order_ids = {
        j.order_id for j in
        ManufacturingJob.query.filter(
            ManufacturingJob.tenant_id == tenant_id,
            ManufacturingJob.order_id.in_(order_ids),
        ).all()
    }

    fully = bool(job_order_ids) and all(
        is_order_fully_installed(tenant_id, oid)
        for oid in job_order_ids
    )

    if InstallationStatus.SNAG in statuses:
        status = InstallationStatus.SNAG
    elif InstallationStatus.IN_PROGRESS in statuses:
        status = InstallationStatus.IN_PROGRESS
    elif InstallationStatus.SCHEDULED in statuses:
        status = InstallationStatus.SCHEDULED
    else:
        status = InstallationStatus.COMPLETED

    return {
        'installations':     installations,
        'status':            status,
        'fully_installed':   fully,
        'ready_to_schedule': ready,
        'openings':          sum(len(i.items) for i in installations),
        'passed':            sum(i.passed_count for i in installations),
        'open_snags':        sum(i.open_snag_count for i in installations),
    }


# ------------------------------------------------------------------ #
#  Guards
# ------------------------------------------------------------------ #

def _require_order(tenant_id: int, order_id: int) -> Order:
    order = Order.query.filter_by(id=order_id, tenant_id=tenant_id).first()
    if not order:
        raise LookupError('Order not found')
    if order.status != OrderStatus.CONFIRMED:
        raise ValueError(f'Order must be ORDER-CONFIRMED; status={order.status}')
    return order


def _get_or_raise(tenant_id: int, installation_id: int) -> Installation:
    installation = get_installation(tenant_id, installation_id)
    if not installation:
        raise LookupError('Installation not found')
    return installation


def _get_item(installation: Installation, item_id: int) -> InstallationItem:
    item = next((i for i in installation.items if i.id == item_id), None)
    if not item:
        raise LookupError('Installation item not found')
    return item


def _refresh_status(installation: Installation) -> None:
    """IN_PROGRESS <-> SNAG depending on whether any opening has an open snag."""
    if installation.status not in InstallationStatus.ACTIVE:
        return

    if installation.open_snag_count:
        installation.status = InstallationStatus.SNAG
    else:
        installation.status = InstallationStatus.IN_PROGRESS


def _alert_admin_issue(tenant_id: int, installation: Installation, item, snag_text) -> None:
    """Issue Reported: immediately escalate to Admin by email (PRD p.17)."""
    from flask import current_app
    try:
        from ...models.tenant import Tenant
        from .email_service import send_email
        tenant = db.session.get(Tenant, tenant_id)
        if tenant and tenant.contact_email:
            send_email(
                tenant,
                tenant.contact_email,
                f'Issue reported on installation {installation.install_number}',
                f'<p>An issue was reported on installation {installation.install_number}.</p>'
                f'<p>{snag_text or ""}</p>',
            )
    except Exception as exc:
        current_app.logger.warning('Installation issue alert failed for installation %s: %s',
                                   installation.id, exc)


# ------------------------------------------------------------------ #
#  Schedule  ->  INSTALL-SCHEDULED
# ------------------------------------------------------------------ #

def create_installation(
    tenant_id:             int,
    order_id:              int,
    created_by:            int,
    opening_ids:           list[int] | None = None,
    scheduled_date:        date | None = None,
    team_lead_name:        str | None = None,
    installer_name:        str | None = None,
    installation_address:  str | None = None,
    site_contact_name:     str | None = None,
    site_contact_phone:    str | None = None,
    installer_user_id:     int | None = None,
) -> Installation:
    order = _require_order(tenant_id, order_id)
    if installer_user_id:
        from ...models.user import User, UserRole
        installer = User.query.filter_by(
            id=installer_user_id, tenant_id=tenant_id,
            role=UserRole.INSTALLER, is_active=True,
        ).first()
        if not installer:
            raise ValueError('Selected installer was not found or is not an active installer.')
        if not installer_name:
            installer_name = installer.full_name
    available = pending_openings(tenant_id, order_id)
    if not available:
        raise ValueError(
            'No openings are pending installation. Manufacturing must be Completed '
            'before an Installation Job is created.'
        )

    available_map = {i.opening_id: i for i in available}

    if opening_ids:
        invalid = [oid for oid in opening_ids if oid not in available_map]
        if invalid:
            raise ValueError(
                'Openings not ready for installation '
                f'(Manufacturing not Completed or already scheduled): {invalid}'
            )
        selected = [available_map[oid] for oid in opening_ids]
    else:
        selected = available

    now = datetime.utcnow()

    installation = Installation(
        tenant_id            = tenant_id,
        order_id             = order.id,
        install_number       = Installation.generate_number(tenant_id),
        status               = InstallationStatus.SCHEDULED,
        installation_address = installation_address,
        site_contact_name    = site_contact_name,
        site_contact_phone   = site_contact_phone,
        team_lead_name       = team_lead_name,
        installer_name       = installer_name,
        scheduled_date       = scheduled_date,
        assigned_to          = installer_user_id,
        installer_user_id    = installer_user_id,
        created_by           = created_by,
        created_at           = now,
        updated_at           = now,
    )

    db.session.add(installation)
    db.session.flush()

    for d_item in selected:
        db.session.add(InstallationItem(
            tenant_id              = tenant_id,
            installation_id        = installation.id,
            opening_id             = d_item.opening_id,
            functional_test_result = TestResult.PENDING,
            created_at             = now,
            updated_at             = now,
        ))

    db.session.commit()
    from flask import current_app
    try:
        from ...models.lead import Lead
        from ...models.tenant import Tenant
        from .email_service import send_email
        tenant = db.session.get(Tenant, tenant_id)
        lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
        if lead and lead.email and installation.scheduled_date:
            visit = (installation.scheduled_date.strftime('%d %b %Y')
                     if hasattr(installation.scheduled_date, 'strftime')
                     else str(installation.scheduled_date))
            send_email(
                tenant,
                lead.email.strip(),
                'Your installation is scheduled',
                f'<p>Your installation for order {order.order_number} is scheduled for {visit}.</p>',
                respect_preferences=True,
            )
    except Exception as exc:
        current_app.logger.warning('Installation scheduled notification failed for installation %s: %s',
                                   installation.id, exc)
    if installer_user_id:
        try:
            from ...models.user import User
            from ...models.tenant import Tenant
            from .email_service import send_email
            installer_user = db.session.get(User, installer_user_id)
            tenant = db.session.get(Tenant, tenant_id)
            if installer_user and installer_user.email:
                visit = (installation.scheduled_date.strftime('%d %b %Y')
                         if installation.scheduled_date else 'a date to be confirmed')
                send_email(
                    tenant,
                    installer_user.email.strip(),
                    f'New installation assigned: {installation.install_number}',
                    f'<p>Installation {installation.install_number} for order {order.order_number} '
                    f'has been assigned to you for {visit}.</p>',
                )
        except Exception as exc:
            current_app.logger.warning('Installer assignment notification failed for installation %s: %s',
                                       installation.id, exc)
    return installation


def reschedule_installation(
    tenant_id:       int,
    installation_id: int,
    scheduled_date:  date | None,
    team_lead_name:  str | None = None,
    installer_user_id: int | None = None,
) -> Installation:
    installation = _get_or_raise(tenant_id, installation_id)
    installer = None
    if installer_user_id:
        from ...models.user import User, UserRole
        installer = User.query.filter_by(
            id=installer_user_id, tenant_id=tenant_id,
            role=UserRole.INSTALLER, is_active=True,
        ).first()
        if not installer:
            raise ValueError('Selected installer was not found or is not an active installer.')

    if installation.status == InstallationStatus.COMPLETED:
        raise ValueError('A completed installation cannot be changed.')

    is_scheduled = installation.status == InstallationStatus.SCHEDULED
    if is_scheduled:
        if not scheduled_date:
            raise ValueError('A valid scheduled date is required.')
    else:
        if scheduled_date and scheduled_date != installation.scheduled_date:
            raise ValueError('The date can only be changed while the installation is Scheduled.')
        if not installer:
            raise ValueError('Select an installer.')

    date_changed = is_scheduled and installation.scheduled_date != scheduled_date
    if is_scheduled:
        installation.scheduled_date = scheduled_date

    if team_lead_name:
        installation.team_lead_name = team_lead_name

    new_installer = bool(installer and installation.assigned_to != installer.id)
    if installer:
        installation.assigned_to = installer.id
        installation.installer_user_id = installer.id
        installation.installer_name = installer.full_name

    installation.updated_at = datetime.utcnow()
    db.session.commit()

    from flask import current_app
    try:
        from ...models.lead import Lead
        from ...models.tenant import Tenant
        from ...models.user import User
        from .email_service import send_email
        tenant = db.session.get(Tenant, tenant_id)
        order = db.session.get(Order, installation.order_id)
        visit = (installation.scheduled_date.strftime('%d %b %Y')
                 if installation.scheduled_date else 'a date to be confirmed')
        lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
        if date_changed and lead and lead.email:
            send_email(tenant, lead.email.strip(), 'Your installation is scheduled',
                       f'<p>Your installation for order {order.order_number} '
                       f'is scheduled for {visit}.</p>',
                       respect_preferences=True)
        assignee = db.session.get(User, installation.assigned_to) if installation.assigned_to else None
        if (new_installer or date_changed) and assignee and assignee.email:
            send_email(tenant, assignee.email.strip(),
                       f'Installation {installation.install_number} scheduled',
                       f'<p>Installation {installation.install_number} for order '
                       f'{order.order_number} is assigned to you for {visit}.</p>')
    except Exception as exc:
        current_app.logger.warning('Installation schedule notification failed for %s: %s',
                                   installation.id, exc)

    return installation


# ------------------------------------------------------------------ #
#  Start  ->  INSTALL-IN_PROGRESS
# ------------------------------------------------------------------ #

def start_installation(
    tenant_id:       int,
    installation_id: int,
    team_lead_name:  str | None = None,
) -> Installation:
    installation = _get_or_raise(tenant_id, installation_id)

    if installation.status != InstallationStatus.SCHEDULED:
        raise ValueError(
            f'Installation must be INSTALL-SCHEDULED to start; status={installation.status}'
        )

    if not installation.items:
        raise ValueError('Installation has no items.')

    now = datetime.utcnow()

    installation.status = InstallationStatus.IN_PROGRESS
    installation.started_at = now

    if team_lead_name:
        installation.team_lead_name = team_lead_name

    installation.updated_at = now
    db.session.commit()

    return installation


# ------------------------------------------------------------------ #
#  Record opening  ->  IN_PROGRESS / SNAG
# ------------------------------------------------------------------ #

def record_opening(
    tenant_id:         int,
    installation_id:   int,
    item_id:           int,
    installed_by:      str,
    result:            str,
    fitted:            bool = False,
    hardware_adjusted: bool = False,
    joints_sealed:     bool = False,
    site_cleaned:      bool = False,
    snag_list:         str | None = None,
) -> Installation:
    installation = _get_or_raise(tenant_id, installation_id)

    if installation.status not in InstallationStatus.ACTIVE:
        raise ValueError(
            'Installation must be INSTALL-IN_PROGRESS or INSTALL-SNAG to record results; '
            f'status={installation.status}'
        )

    if result not in (TestResult.PASS, TestResult.SNAG):
        raise ValueError('Functional test result must be Pass or Snag.')

    if not installed_by:
        raise ValueError('Installed-by name is required.')

    item = _get_item(installation, item_id)

    if result == TestResult.PASS:
        if not (fitted and hardware_adjusted and joints_sealed and site_cleaned):
            raise ValueError(
                'Every checklist step must be ticked before an opening can pass.'
            )
        snag_list = None
    else:
        if not snag_list:
            raise ValueError(
                'Describe the snag when the functional test result is Snag.'
            )

    now = datetime.utcnow()

    item.installed_by = installed_by
    item.install_date = now
    item.fitted = bool(fitted)
    item.hardware_adjusted = bool(hardware_adjusted)
    item.joints_sealed = bool(joints_sealed)
    item.site_cleaned = bool(site_cleaned)
    item.functional_test_result = result

    if result == TestResult.SNAG:
        item.snag_list = snag_list
        item.snag_resolved = False

    item.updated_at = now

    _refresh_status(installation)

    installation.updated_at = now
    db.session.commit()

    if result == TestResult.SNAG:
        _alert_admin_issue(tenant_id, installation, item, snag_list)

    return installation


# ------------------------------------------------------------------ #
#  Resolve snags  ->  back to IN_PROGRESS (opening must be re-tested)
# ------------------------------------------------------------------ #

def resolve_snag(
    tenant_id:        int,
    installation_id:  int,
    item_id:          int,
    resolution_notes: str | None = None,
) -> Installation:
    installation = _get_or_raise(tenant_id, installation_id)

    if installation.status != InstallationStatus.SNAG:
        raise ValueError(
            f'Installation must be INSTALL-SNAG to resolve snags; status={installation.status}'
        )

    item = _get_item(installation, item_id)

    if not item.has_open_snag:
        raise ValueError('Item has no open snag.')

    now = datetime.utcnow()

    item.snag_resolved = True
    item.functional_test_result = TestResult.PENDING

    if resolution_notes:
        item.snag_list = f'{item.snag_list or ""}\nResolved: {resolution_notes}'.strip()

    item.updated_at = now

    _refresh_status(installation)

    installation.updated_at = now
    db.session.commit()

    return installation


def resolve_all_snags(
    tenant_id:        int,
    installation_id:  int,
    resolution_notes: str | None = None,
) -> Installation:
    installation = _get_or_raise(tenant_id, installation_id)

    if installation.status != InstallationStatus.SNAG:
        raise ValueError(
            f'Installation must be INSTALL-SNAG to resolve snags; status={installation.status}'
        )

    now = datetime.utcnow()

    for item in installation.items:
        if item.has_open_snag:
            item.snag_resolved = True
            item.functional_test_result = TestResult.PENDING

            if resolution_notes:
                item.snag_list = f'{item.snag_list or ""}\nResolved: {resolution_notes}'.strip()

            item.updated_at = now

    _refresh_status(installation)

    installation.updated_at = now
    db.session.commit()

    return installation

# ------------------------------------------------------------------ #
#  Before / after photos and installer notes (PRD p.17)
# ------------------------------------------------------------------ #

PHOTO_KINDS = ('before', 'after')


def add_photos(tenant_id: int, installation_id: int, kind: str, photo_paths) -> Installation:
    import json
    installation = _get_or_raise(tenant_id, installation_id)
    if kind not in PHOTO_KINDS:
        raise ValueError('Photo type must be before or after.')
    if installation.status == InstallationStatus.COMPLETED:
        raise ValueError('Photos cannot be added after the installation is completed.')
    new_paths = [p for p in (photo_paths or []) if p]
    if not new_paths:
        return installation
    current = list(installation.photos_before_list if kind == 'before' else installation.photos_after_list)
    for path in new_paths:
        if path not in current:
            current.append(path)
    if kind == 'before':
        installation.photos_before = json.dumps(current)
    else:
        installation.photos_after = json.dumps(current)
    installation.updated_at = datetime.utcnow()
    db.session.commit()
    return installation


def save_installer_notes(tenant_id: int, installation_id: int, notes: str | None) -> Installation:
    installation = _get_or_raise(tenant_id, installation_id)
    if installation.status == InstallationStatus.COMPLETED:
        raise ValueError('Notes cannot be changed after the installation is completed.')
    installation.installer_notes = (notes or '').strip() or None
    installation.updated_at = datetime.utcnow()
    db.session.commit()
    return installation


# ------------------------------------------------------------------ #
#  Customer sign-off OTP
# ------------------------------------------------------------------ #

SIGNOFF_OTP_VALID_MINUTES = 30


def request_signoff_otp(tenant_id: int, installation_id: int) -> tuple[str, bool, str]:
    """Returns (email, delivered, code). delivered is False when mail sending is suppressed."""
    import secrets
    from datetime import timedelta
    from flask import current_app
    from werkzeug.security import generate_password_hash
    from ...models.lead import Lead
    from ...models.tenant import Tenant
    from .email_service import send_email

    installation = _get_or_raise(tenant_id, installation_id)
    if installation.status != InstallationStatus.IN_PROGRESS:
        raise ValueError('OTP can only be requested while the installation is In Progress.')

    order = db.session.get(Order, installation.order_id)
    lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
    if not lead or not (lead.email or '').strip():
        raise ValueError('Customer email not found; cannot send OTP.')

    email = lead.email.strip()
    code = f'{secrets.randbelow(1000000):06d}'
    installation.signoff_otp_hash = generate_password_hash(code)
    installation.signoff_otp_expires_at = datetime.utcnow() + timedelta(minutes=SIGNOFF_OTP_VALID_MINUTES)
    installation.signoff_otp_attempts = 0

    delivered = not current_app.config.get('MAIL_SUPPRESS_SEND')
    if delivered:
        try:
            send_email(
                db.session.get(Tenant, tenant_id),
                email,
                f'Your installation sign-off code ({installation.install_number})',
                f'<p>Your sign-off code is <strong>{code}</strong>.</p>'
                f'<p>Share it with the installer only if the installation is complete. '
                f'Valid for {SIGNOFF_OTP_VALID_MINUTES} minutes.</p>',
            )
        except Exception as exc:
            delivered = False
            current_app.logger.warning(
                'Sign-off OTP email failed for installation %s: %s', installation.id, exc
            )
    db.session.commit()
    return email, delivered, code
# ------------------------------------------------------------------ #
#  Customer sign-off / handover  ->  INSTALL-COMPLETED
# ------------------------------------------------------------------ #

def sign_off(
    tenant_id:          int,
    installation_id:    int,
    signed_by:          str,
    handover_notes:     str | None = None,
    handover_file_path: str | None = None,
    otp_code:           str | None = None,
    skip_otp:           bool = False,
) -> Installation:
    installation = _get_or_raise(tenant_id, installation_id)

    if installation.status != InstallationStatus.IN_PROGRESS:
        raise ValueError(
            f'Installation must be INSTALL-IN_PROGRESS (no open snags) to sign off; '
            f'status={installation.status}'
        )

    if not signed_by:
        raise ValueError('Customer signatory name is required.')

    if not installation.all_passed:
        raise ValueError(
            'Every opening must pass its functional test before customer sign-off.'
        )

    from flask import current_app
    from flask_login import current_user
    from ...models.user import UserRole

    if skip_otp and not (
        current_app.config.get('SKIP_SIGNOFF_OTP')
        and current_user.is_authenticated
        and current_user.role == UserRole.ADMIN
    ):
        raise ValueError('Skipping the OTP is not allowed.')

    if skip_otp:
        note = f'[Signed off without OTP by admin #{current_user.id}]'
        handover_notes = f'{handover_notes}\n{note}' if handover_notes else note
        current_app.logger.warning(
            'Sign-off OTP skipped by admin %s for installation %s',
            current_user.id, installation_id,
        )
    else:
        if not otp_code:
            raise ValueError('Customer OTP is required for sign-off.')
        if not installation.signoff_otp_hash or not installation.signoff_otp_expires_at:
            raise ValueError('No OTP has been sent. Request a sign-off OTP first.')
        if installation.signoff_otp_expires_at < datetime.utcnow():
            raise ValueError('OTP has expired. Request a new one.')
        if (installation.signoff_otp_attempts or 0) >= 3:
            raise ValueError('Too many wrong attempts. Request a new OTP.')

        from werkzeug.security import check_password_hash
        if not check_password_hash(installation.signoff_otp_hash, otp_code.strip()):
            installation.signoff_otp_attempts = (installation.signoff_otp_attempts or 0) + 1
            db.session.commit()
            raise ValueError('Incorrect OTP.')

    installation.signoff_otp_hash = None
    installation.signoff_otp_expires_at = None
    installation.signoff_otp_attempts = 0
    now = datetime.utcnow()

    installation.status = InstallationStatus.COMPLETED
    installation.signed_by = signed_by
    installation.customer_signoff_at = now
    installation.completed_at = now
    installation.handover_notes = handover_notes

    if handover_file_path:
        installation.handover_file_path = handover_file_path

    installation.updated_at = now
    db.session.commit()
    from flask import current_app
    # Service module activates once every opening is installed and signed off.
    try:
        if is_order_fully_installed(tenant_id, installation.order_id):
            from . import amc_service
            if not amc_service.get_warranty_for_order(tenant_id, installation.order_id):
                amc_service.register_warranty(
                    tenant_id  = tenant_id,
                    order_id   = installation.order_id,
                    created_by = installation.created_by,
                )
    except Exception as exc:
        db.session.rollback()
        current_app.logger.warning('Warranty auto-registration failed for installation %s: %s',
                                   installation.id, exc)
    try:
        from ...models.lead import Lead
        from ...models.tenant import Tenant
        from .email_service import send_email
        tenant = db.session.get(Tenant, tenant_id)
        order = db.session.get(Order, installation.order_id)
        lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
        if lead and lead.email:
            send_email(
                tenant,
                lead.email.strip(),
                'Your installation is complete',
                f'<p>Installation {installation.install_number} for order {order.order_number} '
                f'is complete. Your warranty starts on {now.strftime("%d %b %Y")}; '
                f'full warranty details will be shared with you.</p>',
                respect_preferences=True,
            )
        if tenant and tenant.contact_email:
            send_email(
                tenant,
                tenant.contact_email,
                f'Installation {installation.install_number} completed',
                f'<p>Installation {installation.install_number} for order {order.order_number} '
                f'was signed off by {signed_by}.</p>',
            )
    except Exception as exc:
        current_app.logger.warning('Installation completed notification failed for installation %s: %s',
                                   installation.id, exc)
    return installation