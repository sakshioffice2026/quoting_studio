"""
PRD section 9 - Reporting & Analytics (Admin).
Seven reports built from live data. Read-only queries.
"""
import csv
import io
from collections import defaultdict
from datetime import datetime, date, time, timedelta
from decimal import Decimal
from flask import current_app
from sqlalchemy import func, or_

from ...models import (
    Project, Lead, Quotation, Order, Survey, SurveyOpening, Window,
    Installation, ServiceTicket, User,
    LeadStatus, QuotationStatus, OrderStatus, InstallationStatus, TicketStatus,
)
from ...models.exception_log import ExceptionLog
from ...models.lead import FollowUpStatus
from ...models.survey import SurveyFlag, SurveyStatus
from . import project_stage_service


def _since(days: int) -> datetime:
    return datetime.utcnow() - timedelta(days=days)


def _within(column, period):
    """period is a number of days, or a (start, end) datetime tuple."""
    if isinstance(period, tuple):
        return column.between(*period)
    return column >= _since(period)

def _f(value) -> float:
    return float(value) if isinstance(value, (Decimal, int, float)) else 0.0


def _hours(a, b):
    if not a or not b:
        return None
    return (b - a).total_seconds() / 3600.0


def _avg(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 1) if values else 0


# 1. Lead report ---------------------------------------------------- #
def lead_report(tenant_id: int, days: int = 90) -> dict:
    leads = Lead.query.filter(
        Lead.tenant_id == tenant_id, _within(Lead.created_at, days)
    ).all()
    by_source, by_status = defaultdict(int), defaultdict(int)
    for l in leads:
        by_source[l.source_channel or 'unknown'] += 1
        by_status[l.status] += 1
    total = len(leads)
    qualified = sum(1 for l in leads
                    if l.status == LeadStatus.QUALIFIED
                    or l.follow_up_status == FollowUpStatus.QUALIFIED)
    return {
        'total': total,
        'by_source': dict(sorted(by_source.items(), key=lambda x: -x[1])),
        'by_status': dict(by_status),
        'qualified': qualified,
        'conversion_pct': round(qualified * 100.0 / total, 1) if total else 0,
    }


# 2. Quote report --------------------------------------------------- #
def quote_report(tenant_id: int, days: int = 90) -> dict:
    quotes = Quotation.query.filter(
        Quotation.tenant_id == tenant_id, _within(Quotation.created_at, days)
    ).all()
    by_project = defaultdict(list)
    for q in quotes:
        by_project[q.project_id].append(q)

    def _superseded(q) -> bool:
        """Expired because a newer revision replaced it while still valid."""
        if q.status != QuotationStatus.EXPIRED:
            return False
        newer = [n for n in by_project[q.project_id] if n.id > q.id]
        if not newer:
            return False
        replaced_on = min(newer, key=lambda n: n.id).created_at.date()
        return not q.validity_date or q.validity_date >= replaced_on

    current = [q for q in quotes if not _superseded(q)]
    by_status = defaultdict(int)
    for q in current:
        by_status[q.status] += 1
    issued = [q for q in current
              if q.sent_at or q.status in (QuotationStatus.ACCEPTED, QuotationStatus.LOST)]
    accepted = by_status.get(QuotationStatus.ACCEPTED, 0)
    totals = [_f(q.grand_total) for q in issued if q.grand_total]
    return {
        'total': len(current),
        'issued': len(issued),
        'accepted': accepted,
        'rejected': by_status.get(QuotationStatus.LOST, 0),
        'expired': by_status.get(QuotationStatus.EXPIRED, 0),
        'avg_value': _avg(totals),
        'approval_pct': round(accepted * 100.0 / len(issued), 1) if issued else 0,
    }


# 3. Job pipeline report ------------------------------------------- #
def pipeline_report(tenant_id: int) -> dict:
    projects = Project.query.filter_by(tenant_id=tenant_id).all()
    stages = project_stage_service.resolve_stages(tenant_id, projects)
    now = datetime.utcnow()
    today = date.today()

    def _latest(rows):
        return {r.project_id: r for r in sorted(rows, key=lambda r: r.id)}

    all_orders = Order.query.filter_by(tenant_id=tenant_id).all()
    orders = {o.project_id: o for o in sorted(
        all_orders, key=lambda o: (o.status != OrderStatus.CANCELLED, o.id))}
    quotes = _latest(Quotation.query.filter_by(tenant_id=tenant_id).all())
    surveys = _latest(Survey.query.filter_by(tenant_id=tenant_id).all())
    order_project = {o.id: o.project_id for o in all_orders}
    installs = {}
    for i in (Installation.query.filter_by(tenant_id=tenant_id)
              .order_by(Installation.id).all()):
        installs[order_project.get(i.order_id)] = i

    closed = {
        QuotationStatus.LOST, OrderStatus.CANCELLED, FollowUpStatus.LOST,
        LeadStatus.DISQUALIFIED, LeadStatus.DUPLICATE, LeadStatus.INVALID,
    }
    counts, ages, overdue = defaultdict(int), defaultdict(list), []
    for p in projects:
        info = stages.get(p.id)
        if not info or info['stage_key'] == 'service' or info['code'] in closed:
            continue
        key = info['stage_key']
        q, s = quotes.get(p.id), surveys.get(p.id)
        o, inst = orders.get(p.id), installs.get(p.id)
        entered, ref, due = p.created_at, None, None

        if key == 'quotation' and q:
            entered = q.sent_at or q.created_at
            if q.status == QuotationStatus.SENT:
                ref, due = q.quotation_number, q.validity_date
        elif key == 'survey' and s:
            entered = s.created_at
            if s.status in (SurveyStatus.SCHEDULED, SurveyStatus.RESCHEDULED) and s.scheduled_date:
                ref, due = s.job_id or f'Survey #{s.id}', s.scheduled_date.date()
        elif key in ('order', 'mfg') and o:
            entered = (o.order_confirmed_at if key == 'mfg' else None) or o.created_at
            if o.status == OrderStatus.CONFIRMED:
                ref, due = o.order_number, o.promised_delivery_date
        elif key == 'install' and inst:
            entered = inst.created_at
            ref, due = inst.install_number, inst.scheduled_date

        counts[key] += 1
        if entered:
            ages[key].append((now - entered).days)
        if due and due < today:
            overdue.append({'order_number': ref, 'promised': due, 'stage': info['stage']})

    return {
        'by_stage': [
            {'stage': label, 'count': counts.get(k, 0), 'avg_days_open': _avg(ages.get(k, []))}
            for k, label in project_stage_service.STAGES if k != 'service'
        ],
        'overdue': overdue,
    }


# 4. Installer report ---------------------------------------------- #
def installer_report(tenant_id: int, days: int = 90) -> list:
    rows = Installation.query.filter(
        Installation.tenant_id == tenant_id,
        _within(func.coalesce(Installation.completed_at, Installation.created_at), days),
    ).all()
    users = {u.id: u.full_name for u in User.query.filter_by(tenant_id=tenant_id).all()}
    grouped = defaultdict(list)
    for i in rows:
        grouped[i.installer_user_id or i.assigned_to].append(i)
    out = []
    for uid, items in grouped.items():
        done = [i for i in items if i.status == InstallationStatus.COMPLETED]
        issues = [i for i in items
                  if i.status == InstallationStatus.SNAG
                  or any(x.has_open_snag or x.snag_list or x.snag_resolved for x in i.items)]
        out.append({
            'installer': users.get(uid, 'Unassigned'),
            'jobs': len(items),
            'completed': len(done),
            'avg_hours': _avg([_hours(i.started_at, i.completed_at) for i in done]),
            'issue_pct': round(len(issues) * 100.0 / len(items), 1) if items else 0,
        })
    return sorted(out, key=lambda r: -r['completed'])


# 5. Survey report -------------------------------------------------- #
def survey_report(tenant_id: int, days: int = 90) -> dict:
    surveys = Survey.query.filter(
        Survey.tenant_id == tenant_id, _within(Survey.created_at, days)
    ).all()
    flags = defaultdict(int)
    for s in surveys:
        if s.flag:
            flags[s.flag] += 1

    pids = [s.project_id for s in surveys]
    quotes, windows = defaultdict(list), defaultdict(list)
    if pids:
        for q in (Quotation.query
                  .filter(Quotation.tenant_id == tenant_id, Quotation.project_id.in_(pids))
                  .order_by(Quotation.id).all()):
            quotes[q.project_id].append(q)
        for w in Window.query.filter(Window.tenant_id == tenant_id,
                                     Window.project_id.in_(pids)).all():
            windows[w.project_id].append(w)

    deltas_w, deltas_h = [], []
    for s in surveys:
        # Quoted sizes come from the quote that existed before the survey,
        # because applying surveyed sizes overwrites the Window values.
        prior = [q for q in quotes[s.project_id] if q.created_at <= s.created_at]
        quoted = {i.get('window_id'): i for i in (prior[-1].line_items if prior else [])}
        openings = s.openings.all()
        by_id = {o.id: o for o in openings}
        by_label = {(o.opening_label or '').strip().lower(): o for o in openings}
        for w in windows[s.project_id]:
            o = by_id.get(w.survey_opening_id) or by_label.get((w.label or '').strip().lower())
            if not o:
                continue
            item = quoted.get(w.id) or {}
            width = item.get('width_mm') or w.width_mm
            height = item.get('height_mm') or w.height_mm
            if o.measured_width_mm is not None and width:
                deltas_w.append(abs(o.measured_width_mm - float(width)))
            if o.measured_height_mm is not None and height:
                deltas_h.append(abs(o.measured_height_mm - float(height)))
    return {
        'total': len(surveys),
        'no_change': flags.get(SurveyFlag.NO_CHANGE, 0),
        'minor_change': flags.get(SurveyFlag.MINOR_CHANGE, 0),
        'requote': flags.get(SurveyFlag.REQUOTE_REQUIRED, 0),
        'avg_width_delta_mm': _avg(deltas_w),
        'avg_height_delta_mm': _avg(deltas_h),
    }


# 6. Service report ------------------------------------------------- #
def service_report(tenant_id: int, days: int = 90) -> dict:
    tickets = ServiceTicket.query.filter(
         ServiceTicket.tenant_id == tenant_id, _within(ServiceTicket.opened_at, days)
    ).all()
    open_tickets = ServiceTicket.query.filter(
        ServiceTicket.tenant_id == tenant_id,
        ServiceTicket.status.in_([TicketStatus.OPEN, TicketStatus.IN_PROGRESS]),
    ).all()
    open_by_priority, by_type = defaultdict(int), defaultdict(int)
    for t in tickets:
        by_type[t.issue_type or t.service_type] += 1
    for t in open_tickets:
        open_by_priority[t.priority or 'Medium'] += 1
    return {
        'total': len(tickets),
        'open_by_priority': dict(open_by_priority),
        'by_type': dict(by_type),
        'avg_resolution_hours': _avg([_hours(t.opened_at, t.resolved_at) for t in tickets if t.resolved_at]),
    }


# 7. Revenue report ------------------------------------------------- #
def _product_type(window) -> str:
    """Product type saved by the configurator, else 'Unknown'."""
    import json
    try:
        design = json.loads(window.design_json or '{}')
        return (design.get('product_config') or {}).get('product_type') or 'Unknown'
    except (TypeError, ValueError, AttributeError):
        return 'Unknown'


def revenue_report(tenant_id: int, days: int = 365) -> dict:
    orders = Order.query.filter(
        Order.tenant_id == tenant_id,
        Order.status == OrderStatus.CONFIRMED,
        _within(func.coalesce(Order.order_confirmed_at, Order.created_at), days),
    ).all()
    by_month = defaultdict(float)
    by_material = defaultdict(float)
    by_product_type = defaultdict(float)
    total = 0.0
    for o in orders:
        amount = _f(o.total_amount)
        total += amount
        when = o.order_confirmed_at or o.created_at
        by_month[when.strftime('%Y-%m')] += amount
        wins = Window.query.filter_by(tenant_id=tenant_id, project_id=o.project_id).all()
        if wins:
            share = amount / len(wins)
            for w in wins:
                by_material[w.material or 'Unknown'] += share
                by_product_type[_product_type(w)] += share
    return {
        'total': round(total, 2),
        'orders': len(orders),
        'by_month': {k: round(v, 2) for k, v in sorted(by_month.items())},
        'by_material': {k: round(v, 2) for k, v in sorted(by_material.items(), key=lambda x: -x[1])},
        'by_product_type': {k: round(v, 2) for k, v in
                            sorted(by_product_type.items(), key=lambda x: -x[1])},
    }


def audit_report(tenant_id: int, days: int = 90) -> dict:
    skipped = (Installation.query
               .filter(Installation.tenant_id == tenant_id,
                       _within(Installation.customer_signoff_at, days),
                       Installation.handover_notes.like('%Signed off without OTP by admin #%'))
               .order_by(Installation.customer_signoff_at.desc())
               .all())
    logs = (ExceptionLog.query
            .filter(ExceptionLog.tenant_id == tenant_id,
                    _within(ExceptionLog.created_at, days),
                    or_(ExceptionLog.message.like('%SMTP sending suppressed%'),
                        ExceptionLog.message.like('%Manual sign-off OTP shown%')))
            .order_by(ExceptionLog.created_at.desc())
            .limit(100)
            .all())
    return {
        'mail_suppressed': bool(current_app.config.get('MAIL_SUPPRESS_SEND')),
        'skip_signoff_otp': bool(current_app.config.get('SKIP_SIGNOFF_OTP')),
        'otp_skipped': [{
            'install_number': i.install_number,
            'signed_by': i.signed_by,
            'signed_at': i.customer_signoff_at,
        } for i in skipped],
        'mail_events': [{
            'created_at': l.created_at,
            'message': l.message,
        } for l in logs],
    }


def all_reports(tenant_id: int, days: int = 90, start: date = None, end: date = None) -> dict:
    custom = bool(start and end)
    period = (datetime.combine(start, time.min), datetime.combine(end, time.max)) if custom else days
    return {
        'days': days,
        'start': start if custom else None,
        'end': end if custom else None,
        'leads': lead_report(tenant_id, period),
        'quotes': quote_report(tenant_id, period),
        'pipeline': pipeline_report(tenant_id),
        'installers': installer_report(tenant_id, period),
        'surveys': survey_report(tenant_id, period),
        'service': service_report(tenant_id, period),
        'revenue': revenue_report(tenant_id, period),
        'audit': audit_report(tenant_id, period),
    }


def export_csv(data: dict) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['Report', 'Field', 'Value'])

    def safe(value) -> str:
        """Stop spreadsheet apps reading user text as a formula."""
        text = '' if value is None else str(value)
        return "'" + text if text.startswith(('=', '+', '-', '@', '\t', '\r')) else text

    def walk(report, field, value):
        if isinstance(value, dict):
            for k, v in value.items():
                walk(report, f'{field}.{k}' if field else str(k), v)
        elif isinstance(value, list):
            for n, v in enumerate(value, 1):
                walk(report, f'{field}.{n}' if field else str(n), v)
        else:
            writer.writerow([report, safe(field), safe(value)])

    for name, value in data.items():
        walk(name, '', value)
    return buf.getvalue()
