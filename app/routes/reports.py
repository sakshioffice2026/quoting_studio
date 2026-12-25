from datetime import date
from flask import Blueprint, Response, render_template, current_app, request, abort
from flask_login import login_required, current_user
from ..models import Project, Quotation, QuotationStatus, ProjectStatus, Order, ManufacturingJob
from ..models.order import OrderStatus
from ..models.manufacturing_job import JobStatus

reports_bp = Blueprint('reports', __name__)


def derive_project_status(project, project_quotes):
    """Project state from the live quotation workflow.
    Falls back to the legacy Project.status when a project has no quotations."""
    if not project_quotes:
        return project.status
    statuses = {q.status for q in project_quotes}
    if QuotationStatus.ACCEPTED in statuses:
        return ProjectStatus.WON
    if statuses & {QuotationStatus.SENT, QuotationStatus.NEGOTIATION}:
        return ProjectStatus.SENT
    if QuotationStatus.LOST in statuses:
        return ProjectStatus.LOST
    return ProjectStatus.DRAFT

@reports_bp.route('/reports')
@login_required
def index():
    try:
        tid      = current_user.tenant_id
        projects = Project.query.filter_by(tenant_id=tid).all()
        quotes   = Quotation.query.filter_by(tenant_id=tid).all()
        orders   = Order.query.filter_by(tenant_id=tid).all()
        jobs     = ManufacturingJob.query.filter_by(tenant_id=tid).all()

        quotes_by_project = {}
        for q in quotes:
            quotes_by_project.setdefault(q.project_id, []).append(q)

        derived = {p.id: derive_project_status(p, quotes_by_project.get(p.id, []))
                   for p in projects}

        total    = len(projects)
        draft    = sum(1 for s in derived.values() if s == ProjectStatus.DRAFT)
        sent     = sum(1 for s in derived.values() if s == ProjectStatus.SENT)
        won      = sum(1 for s in derived.values() if s == ProjectStatus.WON)
        lost     = sum(1 for s in derived.values() if s == ProjectStatus.LOST)
        win_rate = round(won / (sent + won + lost) * 100) if (sent + won + lost) else 0

        # Pipeline = latest quotation per open (not lost) project
        pipeline = 0.0
        for pid, pq in quotes_by_project.items():
            if derived.get(pid) == ProjectStatus.LOST:
                continue
            latest = max(pq, key=lambda x: x.created_at)
            pipeline += float(latest.grand_total or 0)

        won_value = sum(float(q.grand_total or 0) for q in quotes
                        if q.status == QuotationStatus.ACCEPTED)
        avg_quote= round(sum(float(q.grand_total or 0) for q in quotes) / len(quotes), 2) \
                   if quotes else 0

        # Orders
        orders_confirmed = sum(1 for o in orders if o.status == OrderStatus.CONFIRMED)
        orders_pending    = sum(1 for o in orders if o.status == OrderStatus.PENDING_SIGNATURE)
        order_value       = sum(float(o.total_amount or 0) for o in orders
                                 if o.status == OrderStatus.CONFIRMED)


        # Manufacturing
        jobs_queued      = sum(1 for j in jobs if j.status == JobStatus.QUEUED)
        jobs_in_progress = sum(1 for j in jobs if j.status == JobStatus.IN_PROGRESS)
        jobs_qc_hold     = sum(1 for j in jobs if j.status == JobStatus.QC_HOLD)
        jobs_completed   = sum(1 for j in jobs if j.status == JobStatus.COMPLETED)


        # recent quotes
        from sqlalchemy import desc
        recent_quotes = (Quotation.query
                         .filter_by(tenant_id=tid)
                         .order_by(desc(Quotation.created_at))
                         .limit(10).all())

        stats = dict(
            total=total, draft=draft, sent=sent,
            won=won, lost=lost, win_rate=win_rate,
            pipeline=pipeline, won_value=won_value,
            avg_quote=avg_quote, quote_count=len(quotes),
            orders_confirmed=orders_confirmed, orders_pending=orders_pending,
            order_value=order_value,
            jobs_queued=jobs_queued, jobs_in_progress=jobs_in_progress,
            jobs_qc_hold=jobs_qc_hold, jobs_completed=jobs_completed,
        )
        return render_template('reports.html',
                               stats=stats, recent_quotes=recent_quotes)
    except Exception as exc:
        current_app.logger.exception('Reports page error: %s', exc)
        return render_template('reports.html', stats={}, recent_quotes=[])


def _prd_data() -> dict:
    if not current_user.is_admin:
        abort(403)
    from ..services.domain import report_service
    days = request.args.get('days', 90, type=int)
    if days not in (30, 90, 180, 365):
        days = 90
    start = request.args.get('start', type=date.fromisoformat)
    end = request.args.get('end', type=date.fromisoformat)
    if start and end and start > end:
        start, end = end, start
    return report_service.all_reports(current_user.tenant_id, days, start, end)


@reports_bp.route('/reports/prd')
@login_required
def prd_reports():
    return render_template('reports_prd.html', data=_prd_data())


@reports_bp.route('/reports/prd/export.csv')
@login_required
def prd_export():
    data = _prd_data()
    from ..services.domain import report_service
    return Response(
        '\ufeff' + report_service.export_csv(data),
        mimetype='text/csv',
        headers={'Content-Disposition':
                 f'attachment; filename=prd_reports_{date.today():%Y%m%d}.csv'},
    )