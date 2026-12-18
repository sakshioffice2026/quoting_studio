"""PRD p.19 / FO-F-012 (FO-WF-038..045): the 8 customer-facing job milestones.

Each milestone has a state (done = green, current = amber, future = grey) and a
date. date_kind is 'reached' (date the stage was reached) or 'planned'
(survey visit date, installation scheduled date).
Old rows without a stored date return date = None.
"""
from sqlalchemy import func

from ...extensions import db
from ...models.installation import Installation, InstallationStatus
from ...models.lead import Lead
from ...models.manufacturing_job import JobStatus, ManufacturingJob
from ...models.order import Order, OrderStatus
from ...models.quotation import Quotation, QuotationStatus
from ...models.survey import Survey
from ...models.window import Window

MILESTONE_LABELS = [
    'Enquiry Received', 'Configuration', 'Quote Sent', 'Survey Booked',
    'Order Confirmed', 'In Production', 'Installation', 'Completed',
]

_QUOTE_SENT_STATES = (
    QuotationStatus.SENT, QuotationStatus.NEGOTIATION, QuotationStatus.ACCEPTED,
    QuotationStatus.LOST, QuotationStatus.EXPIRED,
)
_MFG_STARTED_STATES = (JobStatus.IN_PROGRESS, JobStatus.QC_HOLD, JobStatus.COMPLETED)
_INSTALL_STARTED_STATES = (
    InstallationStatus.IN_PROGRESS, InstallationStatus.SNAG, InstallationStatus.COMPLETED,
)


def _row(label, done, date, kind):
    return {'label': label, 'done': bool(done), 'date': date, 'date_kind': kind}


def get_job_milestones(project) -> list[dict]:
    tid, pid = project.tenant_id, project.id

    lead = Lead.query.filter_by(tenant_id=tid, project_id=pid).first()
    enquiry_date = lead.created_at if lead else project.created_at

    config_date = (db.session.query(func.min(Window.created_at))
                   .filter(Window.tenant_id == tid, Window.project_id == pid).scalar())
    config_done = Window.query.filter_by(tenant_id=tid, project_id=pid).count() > 0

    quotes = Quotation.query.filter(
        Quotation.tenant_id == tid, Quotation.project_id == pid,
        Quotation.status.in_(_QUOTE_SENT_STATES)).all()
    sent_dates = [q.sent_at for q in quotes if q.sent_at]
    quote_date = min(sent_dates) if sent_dates else None

    survey = (Survey.query.filter_by(tenant_id=tid, project_id=pid)
              .order_by(Survey.id.desc()).first())
    survey_done = bool(survey and survey.scheduled_date)

    order = (Order.query.filter_by(tenant_id=tid, project_id=pid,
                                   status=OrderStatus.CONFIRMED)
             .order_by(Order.id.desc()).first())

    jobs = (ManufacturingJob.query
            .join(Order, ManufacturingJob.order_id == Order.id)
            .filter(ManufacturingJob.tenant_id == tid, Order.project_id == pid,
                    ManufacturingJob.status.in_(_MFG_STARTED_STATES)).all())
    started = [j.started_at for j in jobs if j.started_at]
    mfg_date = min(started) if started else None

    inst = (Installation.query
            .join(Order, Installation.order_id == Order.id)
            .filter(Installation.tenant_id == tid, Order.project_id == pid)
            .order_by(Installation.id.desc()).first())
    inst_started = bool(inst and inst.status in _INSTALL_STARTED_STATES)
    if inst_started:
        inst_date, inst_kind = inst.started_at, 'reached'
    else:
        inst_date, inst_kind = (inst.scheduled_date if inst else None), 'planned'
    completed = bool(inst and inst.status == InstallationStatus.COMPLETED
                     and inst.customer_signoff_at)

    rows = [
        _row('Enquiry Received', True, enquiry_date, 'reached'),
        _row('Configuration', config_done, config_date, 'reached'),
        _row('Quote Sent', bool(quotes), quote_date, 'reached'),
        _row('Survey Booked', survey_done, survey.scheduled_date if survey else None, 'planned'),
        _row('Order Confirmed', bool(order), order.order_confirmed_at if order else None, 'reached'),
        _row('In Production', bool(jobs), mfg_date, 'reached'),
        _row('Installation', inst_started, inst_date, inst_kind),
        _row('Completed', completed, inst.customer_signoff_at if completed else None, 'reached'),
    ]

    current_set = False
    for r in rows:
        if r['done']:
            r['state'], r['colour'] = 'done', 'green'
        elif not current_set:
            r['state'], r['colour'] = 'current', 'amber'
            current_set = True
        else:
            r['state'], r['colour'] = 'future', 'grey'
    return rows


def get_current_stage_label(project) -> str:
    """Label of the current (amber) milestone; 'Completed' when all are done."""
    for r in get_job_milestones(project):
        if r['state'] == 'current':
            return r['label']
    return 'Completed'
