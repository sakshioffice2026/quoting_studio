"""
PRD section 9 - Reporting & Analytics (Admin).
Seven reports built from live data. Read-only queries.
"""
from collections import defaultdict
from datetime import datetime, date, timedelta
from decimal import Decimal

from ...models import (
    Project, Lead, Quotation, Order, Survey, SurveyOpening, Window,
    Installation, ServiceTicket, User,
    LeadStatus, QuotationStatus, OrderStatus, InstallationStatus, TicketStatus,
)
from ...models.survey import SurveyFlag
from . import project_stage_service


def _since(days: int) -> datetime:
    return datetime.utcnow() - timedelta(days=days)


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
        Lead.tenant_id == tenant_id, Lead.created_at >= _since(days)
    ).all()
    by_source, by_status = defaultdict(int), defaultdict(int)
    for l in leads:
        by_source[l.source_channel or 'unknown'] += 1
        by_status[l.status] += 1
    total = len(leads)
    qualified = by_status.get(LeadStatus.QUALIFIED, 0)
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
        Quotation.tenant_id == tenant_id, Quotation.created_at >= _since(days)
    ).all()
    by_status = defaultdict(int)
    for q in quotes:
        by_status[q.status] += 1
    issued = [q for q in quotes if q.sent_at]
    accepted = by_status.get(QuotationStatus.ACCEPTED, 0)
    totals = [_f(q.grand_total) for q in quotes if q.grand_total]
    return {
        'total': len(quotes),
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
    counts = defaultdict(int)
    ages = defaultdict(list)
    for p in projects:
        info = stages.get(p.id)
        if not info:
            continue
        key = info['stage']
        counts[key] += 1
        if p.created_at:
            ages[key].append((now - p.created_at).days)

    overdue = []
    today = date.today()
    orders = Order.query.filter(
        Order.tenant_id == tenant_id,
        Order.status == OrderStatus.CONFIRMED,
        Order.promised_delivery_date.isnot(None),
        Order.promised_delivery_date < today,
    ).all()
    for o in orders:
        info = stages.get(o.project_id)
        if info and info['stage_key'] not in ('install', 'service'):
            overdue.append({
                'order_number': o.order_number,
                'promised': o.promised_delivery_date,
                'stage': info['stage'],
            })
    ordered = [label for _, label in project_stage_service.STAGES]
    return {
        'by_stage': [
            {'stage': s, 'count': counts.get(s, 0), 'avg_days_open': _avg(ages.get(s, []))}
            for s in ordered
        ],
        'overdue': overdue,
    }


# 4. Installer report ---------------------------------------------- #
def installer_report(tenant_id: int, days: int = 90) -> list:
    rows = Installation.query.filter(
        Installation.tenant_id == tenant_id, Installation.created_at >= _since(days)
    ).all()
    users = {u.id: u.full_name for u in User.query.filter_by(tenant_id=tenant_id).all()}
    grouped = defaultdict(list)
    for i in rows:
        grouped[i.assigned_to].append(i)
    out = []
    for uid, items in grouped.items():
        done = [i for i in items if i.status == InstallationStatus.COMPLETED]
        issues = [i for i in items if i.status == InstallationStatus.SNAG]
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
        Survey.tenant_id == tenant_id, Survey.created_at >= _since(days)
    ).all()
    flags = defaultdict(int)
    for s in surveys:
        if s.flag:
            flags[s.flag] += 1

    deltas_w, deltas_h = [], []
    rows = (Window.query
            .filter(Window.tenant_id == tenant_id, Window.survey_opening_id.isnot(None))
            .all())
    openings = {
        o.id: o for o in SurveyOpening.query.filter_by(tenant_id=tenant_id).all()
    }
    for w in rows:
        o = openings.get(w.survey_opening_id)
        if not o:
            continue
        if o.measured_width_mm is not None:
            deltas_w.append(abs(o.measured_width_mm - w.width_mm))
        if o.measured_height_mm is not None:
            deltas_h.append(abs(o.measured_height_mm - w.height_mm))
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
        ServiceTicket.tenant_id == tenant_id, ServiceTicket.opened_at >= _since(days)
    ).all()
    open_by_priority, by_type = defaultdict(int), defaultdict(int)
    for t in tickets:
        by_type[t.issue_type or t.service_type] += 1
        if t.status in (TicketStatus.OPEN, TicketStatus.IN_PROGRESS):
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
        Order.created_at >= _since(days),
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
        'by_month': dict(sorted(by_month.items())),
        'by_material': {k: round(v, 2) for k, v in sorted(by_material.items(), key=lambda x: -x[1])},
        'by_product_type': {k: round(v, 2) for k, v in
                            sorted(by_product_type.items(), key=lambda x: -x[1])},
    }


def all_reports(tenant_id: int, days: int = 90) -> dict:
    return {
        'days': days,
        'leads': lead_report(tenant_id, days),
        'quotes': quote_report(tenant_id, days),
        'pipeline': pipeline_report(tenant_id),
        'installers': installer_report(tenant_id, days),
        'surveys': survey_report(tenant_id, days),
        'service': service_report(tenant_id, days),
        'revenue': revenue_report(tenant_id, max(days, 365)),
    }
