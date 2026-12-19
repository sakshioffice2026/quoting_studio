"""
Timeline (/leads/<id>/flow) data, built from live project data.

build_downstream(tenant_id, project_id) returns a dict keyed by stage key:
    quotation, order, manufacturing, installation, service

Each value: {'status_label', 'url', 'date_label', 'date', 'tip': [(label, value), ...]}
Stages with no data yet are omitted (they stay "Not started" on the timeline).
"""
from flask import current_app, url_for
from sqlalchemy import desc

from ...models.quotation import Quotation, QuotationStatus
from ...models.order import Order, OrderStatus
from ...models.manufacturing_job import ManufacturingJob, JobStatus


# ------------------------------------------------------------------ #
#  Formatting helpers
# ------------------------------------------------------------------ #

def _d(value):
    return value.strftime('%d %b %Y') if value else None


def _dt(value):
    return value.strftime('%d %b %Y, %H:%M') if value else None


def _money(value):
    if value is None:
        return None
    try:
        return '{:,.2f}'.format(float(value))
    except (TypeError, ValueError):
        return None


def _status(code, labels):
        return labels.get(code, code)


def _s(value):
    return None if value is None else str(value)


# ------------------------------------------------------------------ #
#  Section 7 — Quotation
# ------------------------------------------------------------------ #

def _quotation(tenant_id, project_id):
    quotes = (Quotation.query
              .filter_by(tenant_id=tenant_id, project_id=project_id)
              .order_by(desc(Quotation.created_at))
              .all())
    if not quotes:
        return None

    q = next((x for x in quotes if x.status == QuotationStatus.ACCEPTED), quotes[0])

    if q.accepted_at:
        date_label, date_value = 'Accepted', q.accepted_at
    elif q.sent_at:
        date_label, date_value = 'Sent', q.sent_at
    else:
        date_label, date_value = 'Created', q.created_at

    return {
        'status_label': QuotationStatus.LABELS.get(q.status, q.status),
        'url':          url_for('quotation.detail', quotation_id=q.id),
        'date_label':   date_label,
        'date':         _d(date_value),
        'tip': [
            ('Current status', _status(q.status, QuotationStatus.LABELS)),
            ('Quotation', '%s (v%s)' % (q.quotation_number, q.quotation_version)),
            ('Quotations on project', str(len(quotes))),
            ('Grand total', _money(q.grand_total)),
            ('Discount', '%s%%' % q.discount_pct if q.discount_pct else None),
            ('Valid until', _d(q.validity_date)),
            ('Sent', _dt(q.sent_at)),
            ('Accepted', _dt(q.accepted_at)),
            ('Accepted by', q.accepted_by_name),
            ('Lost reason', q.lost_reason),
        ],
    }


# ------------------------------------------------------------------ #
#  Section 8 — Order
# ------------------------------------------------------------------ #

def _order(orders):
    if not orders:
        return None

    active = [o for o in orders if o.status != OrderStatus.CANCELLED]
    o = active[-1] if active else orders[-1]

    if o.order_confirmed_at:
        date_label, date_value = 'Confirmed', o.order_confirmed_at
    else:
        date_label, date_value = 'Created', o.created_at

    return {
        'status_label': OrderStatus.LABELS.get(o.status, o.status),
        'url':          url_for('order.detail', order_id=o.id),
        'date_label':   date_label,
        'date':         _d(date_value),
        'tip': [
            ('Current status', _status(o.status, OrderStatus.LABELS)),
            ('Order', o.order_number),
            ('Contract ref', o.contract_ref),
            ('Order value', _money(o.total_amount)),
            ('Confirmed', _dt(o.order_confirmed_at)),
            ('Confirmed by', o.order_confirmed_by_name),
            ('Promised delivery', _d(o.promised_delivery_date)),
            ('Cancelled reason', o.cancelled_reason),
        ],
    }


# ------------------------------------------------------------------ #
#  Section 11 — Manufacturing
# ------------------------------------------------------------------ #

def _manufacturing(tenant_id, order_ids):
    if not order_ids:
        return None
    jobs = (ManufacturingJob.query
            .filter(ManufacturingJob.tenant_id == tenant_id,
                    ManufacturingJob.order_id.in_(order_ids))
            .order_by(ManufacturingJob.created_at)
            .all())
    if not jobs:
        return None

    completed   = [j for j in jobs if j.status == JobStatus.COMPLETED]
    in_progress = [j for j in jobs if j.status == JobStatus.IN_PROGRESS]
    qc_hold     = [j for j in jobs if j.status == JobStatus.QC_HOLD]
    queued      = [j for j in jobs if j.status == JobStatus.QUEUED]

    if len(completed) == len(jobs):
        status = JobStatus.COMPLETED
    elif qc_hold:
        status = JobStatus.QC_HOLD
    elif in_progress or completed:
        status = JobStatus.IN_PROGRESS
    else:
        status = JobStatus.QUEUED

    if status == JobStatus.COMPLETED:
        finished = [j.actual_completion_date or j.updated_at for j in jobs]
        finished = [f.date() if hasattr(f, 'date') else f for f in finished if f]
        date_label = 'Completed'
        date_value = max(finished) if finished else None
    else:
        date_label, date_value = 'Work orders raised', jobs[0].created_at

    planned = [j.planned_completion_date for j in jobs if j.planned_completion_date]

    if len(jobs) == 1:
        url = url_for('manufacturing.detail', job_id=jobs[0].id)
    else:
        url = url_for('manufacturing.index')

    return {
        'status_label': JobStatus.LABELS.get(status, status),
        'url':          url,
        'date_label':   date_label,
        'date':         _d(date_value),
        'tip': [
            ('Current status', _status(status, JobStatus.LABELS)),
            ('Work orders', str(len(jobs))),
            ('Completed', str(len(completed))),
            ('In progress', str(len(in_progress)) if in_progress else None),
            ('QC hold', str(len(qc_hold)) if qc_hold else None),
            ('Queued', str(len(queued)) if queued else None),
            ('Planned completion', _d(max(planned)) if planned else None),
        ],
    }


# ------------------------------------------------------------------ #
#  Section 13 — Installation
# ------------------------------------------------------------------ #

def _installation(tenant_id, project_id):
    from . import installation_service
    from ...models.installation import InstallationStatus

    snap = installation_service.flow_snapshot(tenant_id, project_id)
    if not snap:
        return None

    insts = snap['installations']

    if not insts:
        return {
            'status_label': 'Ready to schedule',
            'url':          url_for('installation.index'),
            'date_label':   None,
            'date':         None,
            'tip': [
                ('Current status', 'Ready to schedule'),
                ('Openings ready to install', str(snap['ready_to_schedule'])),
            ],
        }

    status = snap['status']
    first  = insts[0]
    last   = insts[-1]

    if status == InstallationStatus.COMPLETED and snap['fully_installed']:
        completed = [i.completed_at for i in insts if i.completed_at]
        date_label = 'Completed'
        date_value = max(completed) if completed else None
    else:
        date_label = 'Scheduled' if first.scheduled_date else 'Created'
        date_value = first.scheduled_date or first.created_at

    started  = [i.started_at for i in insts if i.started_at]
    signoffs = [i.customer_signoff_at for i in insts if i.customer_signoff_at]

    if len(insts) == 1:
        url = url_for('installation.detail', installation_id=first.id)
    else:
        url = url_for('installation.index')

    return {
        'status_label': InstallationStatus.LABELS.get(status, status),
        'url':          url,
        'date_label':   date_label,
        'date':         _d(date_value),
        'tip': [
            ('Current status', _status(status, InstallationStatus.LABELS)),
            ('Installations', str(len(insts))),
            ('Openings passed', '%s of %s' % (snap['passed'], snap['openings'])),
            ('Open snags', str(snap['open_snags']) if snap['open_snags'] else None),
            ('Scheduled', _d(first.scheduled_date)),
            ('Started', _dt(min(started)) if started else None),
            ('Team lead', last.team_lead_name),
            ('Customer sign-off', _dt(max(signoffs)) if signoffs else None),
            ('Signed by', last.signed_by if last.signed_by else None),
            ('Order fully installed', 'Yes' if snap['fully_installed'] else 'No'),
        ],
    }




# ------------------------------------------------------------------ #
#  Service (activated after signed-off installation)
# ------------------------------------------------------------------ #

def _service(tenant_id, project_id):
    from . import amc_service, installation_service

    inst = installation_service.flow_snapshot(tenant_id, project_id)
    if not inst or not inst.get('fully_installed'):
        return None

    completed = [i.completed_at for i in inst['installations'] if i.completed_at]
    date_value = max(completed) if completed else None

    tip = [('Current status', 'Active')]
    snap = amc_service.flow_snapshot(tenant_id, project_id)
    if snap and snap.get('warranties'):
        warranty = snap['warranties'][0]
        tip += [
            ('Warranty', warranty.warranty_number),
            ('Warranty period', '%s → %s' % (_d(warranty.warranty_start_date),
                                             _d(warranty.warranty_end_date))),
            ('Warranty days left',
             str(warranty.days_remaining) if warranty.in_period else 'Ended'),
        ]
        if snap['tickets_total']:
            tip.append(('Service tickets', '%s open · %s resolved · %s total' % (
                snap['tickets_open'], snap['tickets_resolved'], snap['tickets_total'])))

    return {
        'status_label': 'Active',
        'url':          url_for('amc.tickets'),
        'date_label':   'Activated',
        'date':         _d(date_value),
        'tip':          tip,
    }

# ------------------------------------------------------------------ #
#  Public entry point
# ------------------------------------------------------------------ #

def build_downstream(tenant_id: int, project_id: int | None) -> dict:
    """Stage data for Quotation → Installation. One failing stage never blanks the rest."""
    if not project_id:
        return {}

    orders = (Order.query
              .filter_by(tenant_id=tenant_id, project_id=project_id)
              .order_by(Order.created_at)
              .all())
    order_ids = [o.id for o in orders]

    builders = [
        ('quotation',     lambda: _quotation(tenant_id, project_id)),
        ('order',         lambda: _order(orders)),
        ('manufacturing', lambda: _manufacturing(tenant_id, order_ids)),
        ('installation',  lambda: _installation(tenant_id, project_id)),
        ('service',       lambda: _service(tenant_id, project_id)),
    ]

    result = {}
    for key, build in builders:
        try:
            data = build()
        except Exception as exc:  # noqa: BLE001
            current_app.logger.exception('Flow stage "%s" error: %s', key, exc)
            continue
        if data:
            result[key] = data
    return result