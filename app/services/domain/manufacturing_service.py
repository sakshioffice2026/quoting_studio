import json
import csv
import io
from datetime import datetime, date

from ...extensions import db
from ...models import Project, Order
from ...models.order import OrderStatus
from ...models.manufacturing_job import (
    ManufacturingJob, JobStatus, ProductionStage, QcResult,
)



# ------------------------------------------------------------------ #
#  Read helpers
# ------------------------------------------------------------------ #

def get_job(tenant_id: int, job_id: int) -> ManufacturingJob | None:
    return ManufacturingJob.query.filter_by(id=job_id, tenant_id=tenant_id).first()


def list_for_order(tenant_id: int, order_id: int) -> list[ManufacturingJob]:
    from sqlalchemy import asc
    return (ManufacturingJob.query
            .filter_by(tenant_id=tenant_id, order_id=order_id)
            .order_by(asc(ManufacturingJob.created_at))
            .all())


def list_jobs(tenant_id: int, status: str | None = None) -> list[ManufacturingJob]:
    from sqlalchemy import desc
    q = ManufacturingJob.query.filter_by(tenant_id=tenant_id)
    if status:
        q = q.filter_by(status=status)
    return q.order_by(desc(ManufacturingJob.created_at)).all()


def is_order_fully_manufactured(tenant_id: int, order_id: int) -> bool:
    jobs = list_for_order(tenant_id, order_id)
    return bool(jobs) and all(j.status == JobStatus.COMPLETED for j in jobs)



# ------------------------------------------------------------------ #
#  Guard: order must be CONFIRMED
# ------------------------------------------------------------------ #

def _require_released_order(tenant_id: int, order_id: int) -> Order:
    order = Order.query.filter_by(id=order_id, tenant_id=tenant_id).first()
    if not order:
        raise LookupError('Order not found')
    if order.status != OrderStatus.CONFIRMED:
        raise ValueError(f'Order must be ORDER-CONFIRMED; status={order.status}')
    return order

# ------------------------------------------------------------------ #
#  Generate work orders — one job per opening (window) on the project
# ------------------------------------------------------------------ #

def generate_jobs_for_order(
    tenant_id:               int,
    order_id:                int,
    planned_completion_date: date | None = None,
) -> list[ManufacturingJob]:
    order = _require_released_order(tenant_id, order_id)

    existing = list_for_order(tenant_id, order_id)
    queued_ids = {j.opening_id for j in existing}

    project = Project.query.filter_by(id=order.project_id, tenant_id=tenant_id).first()
    if not project:
        raise LookupError('Project not found')

    all_windows = project.windows.all()
    if not all_windows:
        raise ValueError('Project has no openings to manufacture.')


    jobs = []
    windows = [w for w in all_windows if w.id not in queued_ids]
    for w in windows:
        profile_codes = []
        if getattr(w, 'profile_system', None):
            profile_codes.append({
                'profile_code': getattr(w.profile_system, 'system_code', None) or getattr(w.profile_system, 'name', None),
                'qty': 1,
                'length_mm': None,
            })

        job = ManufacturingJob(
            tenant_id                = tenant_id,
            order_id                 = order.id,
            opening_id               = w.id,
            job_number               = ManufacturingJob.generate_number(tenant_id),
            status                   = JobStatus.QUEUED,
            production_stage         = ProductionStage.CUTTING,
            profile_codes_json       = json.dumps(profile_codes),
            planned_completion_date  = planned_completion_date,
            created_at               = datetime.utcnow(),
            updated_at               = datetime.utcnow(),
        )
        db.session.add(job)
        jobs.append(job)

    db.session.commit()
    return jobs


# ------------------------------------------------------------------ #
#  Start job  →  MFG-IN_PROGRESS
# ------------------------------------------------------------------ #

def start_job(tenant_id: int, job_id: int, assigned_to: int | None = None) -> ManufacturingJob:
    job = get_job(tenant_id, job_id)
    if not job:
        raise LookupError('Manufacturing job not found')

    if job.status != JobStatus.QUEUED:
        raise ValueError(f'Job must be MFG-QUEUED to start; status={job.status}')

    job.status      = JobStatus.IN_PROGRESS
    job.started_at  = datetime.utcnow()
    if assigned_to is not None:
        job.assigned_to = assigned_to
    job.updated_at  = datetime.utcnow()
    db.session.commit()
    from flask import current_app
    try:
        already_started = ManufacturingJob.query.filter(
            ManufacturingJob.tenant_id == tenant_id,
            ManufacturingJob.order_id == job.order_id,
            ManufacturingJob.id != job.id,
            ManufacturingJob.status != JobStatus.QUEUED,
        ).count()
        if already_started == 0:
            from ...models.lead import Lead
            from ...models.tenant import Tenant
            from .email_service import send_email
            tenant = db.session.get(Tenant, tenant_id)
            order = db.session.get(Order, job.order_id)
            lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
            if lead and lead.email:
                send_email(
                    tenant,
                    lead.email.strip(),
                    'Your order is now in production',
                    f'<p>Production has started for your order {order.order_number}. '
                    f'We will update you when it is ready.</p>',
                    respect_preferences=True,
                )
    except Exception as exc:
        current_app.logger.warning('In production notification failed for job %s: %s', job.id, exc)
    return job


# ------------------------------------------------------------------ #
#  Advance production stage  (Cutting → Machining → ... → QC)
# ------------------------------------------------------------------ #

def advance_stage(
    tenant_id:          int,
    job_id:             int,
    material_batch_ref: str | None = None,
    target_stage:       str | None = None,
) -> ManufacturingJob:
    """
    Move the job forward to `target_stage` (or to the next stage when omitted).
    Stages can only move forward — never back to a previous or the current one.
    """
    job = get_job(tenant_id, job_id)
    if not job:
        raise LookupError('Manufacturing job not found')

    if job.status not in (JobStatus.IN_PROGRESS, JobStatus.QC_HOLD):
        raise ValueError(f'Job must be MFG-IN_PROGRESS or MFG-QC_HOLD to advance stage; status={job.status}')

    order_map   = {v: k for k, v in ProductionStage.ORDER.items()}
    current_idx = ProductionStage.ORDER.get(job.production_stage, 0)
    last_idx    = max(order_map.keys())

    if current_idx >= last_idx:
        raise ValueError('Job is already at the final stage. Record QC to finish.')

    if target_stage:
        if target_stage not in ProductionStage.ORDER:
            raise ValueError(f'Invalid production stage: {target_stage}')
        target_idx = ProductionStage.ORDER[target_stage]
        if target_idx <= current_idx:
            raise ValueError(
                f'Cannot move back to {ProductionStage.LABELS[target_stage]}; '
                f'job is already at {job.stage_label}.'
            )
    else:
        target_idx = current_idx + 1

    job.production_stage = order_map[target_idx]
    if material_batch_ref:
        job.material_batch_ref = material_batch_ref
    job.status      = JobStatus.IN_PROGRESS
    job.updated_at  = datetime.utcnow()
    db.session.commit()
    return job


# ------------------------------------------------------------------ #
#  Record QC result  →  MFG-QC_HOLD (Rework/Reject) or continue
# ------------------------------------------------------------------ #

def record_qc(
    tenant_id:      int,
    job_id:         int,
    qc_result:      str,
    qc_checked_by:  int,
    qc_notes:       str | None = None,
) -> ManufacturingJob:
    if qc_result not in QcResult.ALL:
        raise ValueError(f'Invalid QC result: {qc_result}')

    job = get_job(tenant_id, job_id)
    if not job:
        raise LookupError('Manufacturing job not found')

    if job.status not in (JobStatus.IN_PROGRESS, JobStatus.QC_HOLD):
        raise ValueError(f'Job must be MFG-IN_PROGRESS or MFG-QC_HOLD to record QC; status={job.status}')
    if job.production_stage != ProductionStage.QC:
        raise ValueError(
            f'QC can only be recorded at the {ProductionStage.LABELS[ProductionStage.QC]} stage; '
            f'current stage is {job.stage_label}.'
        )

    now = datetime.utcnow()
    job.qc_result     = qc_result
    job.qc_notes      = qc_notes
    job.qc_checked_by = qc_checked_by
    job.qc_checked_at = now
    job.updated_at    = now

    if qc_result == QcResult.PASS:
        job.status = JobStatus.IN_PROGRESS
    else:
        job.status = JobStatus.QC_HOLD

    db.session.commit()
    return job


# ------------------------------------------------------------------ #
#  Complete job  →  MFG-COMPLETED
# ------------------------------------------------------------------ #

def complete_job(tenant_id: int, job_id: int) -> ManufacturingJob:
    job = get_job(tenant_id, job_id)
    if not job:
        raise LookupError('Manufacturing job not found')
    if job.status != JobStatus.IN_PROGRESS:
        raise ValueError(f'Job must be MFG-IN_PROGRESS to complete; status={job.status}')

    today = date.today()
    job.status                 = JobStatus.COMPLETED
    job.actual_completion_date = today
    job.updated_at             = datetime.utcnow()
    db.session.commit()
    from flask import current_app
    _auto_create_installation(tenant_id, job.order_id)
    try:
        if is_order_fully_manufactured(tenant_id, job.order_id):
            from ...models.lead import Lead
            from ...models.tenant import Tenant
            from .email_service import send_email
            tenant = db.session.get(Tenant, tenant_id)
            order = db.session.get(Order, job.order_id)
            lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
            if lead and lead.email:
                send_email(
                    tenant,
                    lead.email.strip(),
                    'Your order is ready',
                    f'<p>Manufacturing is complete for your order {order.order_number}. '
                    f'We will contact you to schedule the installation.</p>',
                    respect_preferences=True,
                )
            if tenant and tenant.contact_email:
                send_email(
                    tenant,
                    tenant.contact_email,
                    f'Manufacturing completed for order {order.order_number}',
                    f'<p>All production jobs for order {order.order_number} are completed. '
                    f'The installation job is ready for a date and installer.</p>',
                )
    except Exception as exc:
        current_app.logger.warning('Manufacturing completed notification failed for job %s: %s', job.id, exc)
    return job


def _auto_create_installation(tenant_id: int, order_id: int) -> None:
    """PRD p.17: raise the Installation Job once manufacturing is Completed.
    Date and installer are set afterwards on the Installation page."""
    from flask import current_app
    try:
        if not is_order_fully_manufactured(tenant_id, order_id):
            return
        from ...models.lead import Lead
        from . import installation_service
        if not installation_service.pending_openings(tenant_id, order_id):
            return
        order = db.session.get(Order, order_id)
        lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
        installation_service.create_installation(
            tenant_id=tenant_id,
            order_id=order_id,
            created_by=order.created_by,
            installation_address=lead.project_address if lead else None,
            site_contact_name=lead.customer_name if lead else None,
            site_contact_phone=lead.phone if lead else None,
        )
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Auto-create installation failed for order %s', order_id)


def export_csv(tenant_id: int, order_id: int) -> tuple[str, str]:
    """Returns (filename, csv_text) for all manufacturing jobs of an order."""
    order = Order.query.filter_by(id=order_id, tenant_id=tenant_id).first()
    if not order:
        raise LookupError('Order not found.')
    jobs = list_for_order(tenant_id, order_id)
    if not jobs:
        raise ValueError('No manufacturing jobs exist for this order yet.')

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([
        'job_id', 'order_number', 'job_number', 'opening', 'width_mm', 'height_mm',
        'shape', 'material_and_finish', 'profile_codes', 'material_batch_ref',
        'status', 'production_stage', 'planned_completion_date',
        'glazing_type', 'finish', 'security_rating', 'fire_rating',
        'add_ons_hardware', 'compliance_notes', 'depth_mm',
    ])
    for j in jobs:
        o = j.opening
        extra = spec_extras(o)
        width, height, depth = final_dimensions(tenant_id, o)
        w.writerow([
            j.job_id or order.job_id if hasattr(order, 'job_id') else j.job_id,
            order.order_number,
            j.job_number,
            o.label if o else '',
            width,
            height,
            o.shape if o else '',
            o.material_spec if o else '',
            j.profile_codes_json or '',
            j.material_batch_ref or '',
            JobStatus.LABELS.get(j.status, j.status),
            j.production_stage,
            j.planned_completion_date.isoformat() if j.planned_completion_date else '',
            extra['glazing_type'],
            extra['finish'],
            extra['security_rating'],
            extra['fire_rating'],
            extra['add_ons'],
            extra['compliance_notes'],
            depth,
        ])
    return f'{order.order_number}_manufacturing.csv', buf.getvalue()


def final_dimensions(tenant_id: int, opening) -> tuple:
    """(width, height, depth) in mm: survey measurement where present,
    otherwise the configured size. The Window itself is not changed."""
    if opening is None:
        return '', '', ''
    measured = None
    if getattr(opening, 'survey_opening_id', None):
        from ...models.survey import SurveyOpening
        measured = SurveyOpening.query.filter_by(
            id=opening.survey_opening_id, tenant_id=tenant_id).first()

    def pick(survey_field, config_field):
        value = getattr(measured, survey_field, None) if measured else None
        return value or getattr(opening, config_field, None) or ''

    return (pick('measured_width_mm', 'width_mm'),
            pick('measured_height_mm', 'height_mm'),
            pick('measured_depth_mm', 'depth_mm'))


def spec_extras(opening) -> dict:
    """PRD p.16 export fields read from the saved configuration (shared by CSV and PDF)."""
    import json
    blank = {'glazing_type': '', 'finish': '', 'security_rating': '',
             'fire_rating': '', 'add_ons': '', 'compliance_notes': ''}
    if opening is None:
        return blank
    raw = getattr(opening, 'add_ons', None)
    try:
        parsed = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        parsed = raw
    add_ons = ', '.join(str(a) for a in parsed) if isinstance(parsed, list) else (parsed or '')
    try:
        frame = json.loads(getattr(opening, 'design_json', None) or '{}').get('frame') or {}
    except (TypeError, ValueError, AttributeError):
        frame = {}
    handle = ' '.join(str(v).title() for v in (frame.get('handleColor'), frame.get('handleType')) if v)
    if handle:
        add_ons = ', '.join(v for v in (f'Handle: {handle}', str(add_ons)) if v)
    return {
        'glazing_type':     getattr(opening, 'glazing_type', None) or '',
        'finish':           getattr(opening, 'finish', None) or '',
        'security_rating':  getattr(opening, 'security_rating', None) or '',
        'fire_rating':      getattr(opening, 'fire_rating', None) or '',
        'add_ons':          add_ons,
        'compliance_notes': (getattr(opening, 'compliance_notes', None) or '').replace('\n', ' '),
    }