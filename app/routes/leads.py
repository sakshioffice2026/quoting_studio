from flask import Blueprint, render_template, current_app, request, redirect, url_for, flash, jsonify
from flask_login import login_required, current_user

from ..extensions import db
from ..models import User
from ..models.lead import LeadStatus, FollowUpStatus, SourceChannel
from ..services.domain import lead_service, interaction_service, preliminary_selection_service, survey_service
leads_bp = Blueprint('leads', __name__)


@leads_bp.route('/leads')
@login_required
def index():
    status = request.args.get('status') or None
    source = request.args.get('source') or None
    try:
        leads = lead_service.list_leads(current_user.tenant_id, status=status)
        if source:
            leads = [l for l in leads if l.source_channel == source]
    except Exception as exc:
        current_app.logger.exception('Leads index error: %s', exc)
        leads = []
    return render_template('leads.html', leads=leads, status_filter=status,
                           source_filter=source, LeadStatus=LeadStatus, SourceChannel=SourceChannel)


@leads_bp.route('/leads/pipeline')
@login_required
def pipeline():
    try:
        leads = lead_service.list_leads(current_user.tenant_id)
    except Exception as exc:
        current_app.logger.exception('Leads pipeline error: %s', exc)
        leads = []
    bucket = {
        LeadStatus.NEW:          LeadStatus.NEW,
        LeadStatus.ASSIGNED:     LeadStatus.NEW,
        LeadStatus.DUPLICATE:    LeadStatus.NEW,
        LeadStatus.CONTACTED:    LeadStatus.CONTACTED,
        LeadStatus.QUALIFIED:    LeadStatus.QUALIFIED,
        LeadStatus.DISQUALIFIED: LeadStatus.DISQUALIFIED,
        LeadStatus.INVALID:      LeadStatus.DISQUALIFIED,
    }
    order = [LeadStatus.NEW, LeadStatus.CONTACTED, LeadStatus.QUALIFIED, LeadStatus.DISQUALIFIED]
    columns = [
        {
            'key':   s,
            'label': LeadStatus.LABELS[s],
            'leads': [l for l in leads if bucket.get(l.status, LeadStatus.NEW) == s],
        }
        for s in order
    ]
    return render_template('leads_pipeline.html', columns=columns, total=len(leads))

TIMELINE_STAGES = [
    ('lead',          'Lead'),
    ('config',        'Configuration'),
    ('quotation',     'Quote'),
    ('survey',        'Survey'),
    ('order',         'Sales Order'),
    ('manufacturing', 'Manufacturing'),
    ('installation',  'Installation'),
    ('service',       'Service'),
]
TIMELINE_STAGE_LABELS = dict(TIMELINE_STAGES)
TIMELINE_STAGE_ORDER = {key: i for i, (key, _) in enumerate(TIMELINE_STAGES)}
TIMELINE_PAGE_SIZE = 20


def _lead_stages(leads) -> dict:
    """Furthest PRD stage reached per lead (batched, no per-lead queries)."""
    from ..models import (PreliminarySelection, Survey, Quotation, QuotationStatus,
                          Order, ManufacturingJob, Installation, InstallationStatus)

    lead_ids = [l.id for l in leads]
    project_ids = list({l.project_id for l in leads if l.project_id})
    if not lead_ids:
        return {}

    presel_leads = {r[0] for r in db.session.query(PreliminarySelection.lead_id)
                    .filter(PreliminarySelection.lead_id.in_(lead_ids)).all()}
    survey_leads = {r[0] for r in db.session.query(Survey.lead_id)
                    .filter(Survey.lead_id.in_(lead_ids)).all()}

    quoted_projects, accepted_projects, orders_by_project = set(), set(), {}
    mfg_orders, installed_orders, open_install_orders = set(), set(), set()
    if project_ids:
        for pid, status in (db.session.query(Quotation.project_id, Quotation.status)
                            .filter(Quotation.project_id.in_(project_ids)).all()):
            quoted_projects.add(pid)
            if status == QuotationStatus.ACCEPTED:
                accepted_projects.add(pid)
        for oid, pid in (db.session.query(Order.id, Order.project_id)
                         .filter(Order.project_id.in_(project_ids)).all()):
            orders_by_project.setdefault(pid, []).append(oid)
        all_order_ids = [oid for ids in orders_by_project.values() for oid in ids]
        if all_order_ids:
            mfg_orders = {r[0] for r in db.session.query(ManufacturingJob.order_id)
                          .filter(ManufacturingJob.order_id.in_(all_order_ids)).all()}
            for oid, status in (db.session.query(Installation.order_id, Installation.status)
                                .filter(Installation.order_id.in_(all_order_ids)).all()):
                installed_orders.add(oid)
                if status != InstallationStatus.COMPLETED:
                    open_install_orders.add(oid)

    stages = {}
    for l in leads:
        stage = 'lead'
        if l.id in presel_leads or l.project_id:
            stage = 'config'
        quoted = bool(l.project_id) and l.project_id in quoted_projects
        if quoted:
            stage = 'quotation'
        if l.id in survey_leads and (not quoted or l.project_id in accepted_projects):
            stage = 'survey'
        order_ids = orders_by_project.get(l.project_id, []) if l.project_id else []
        if order_ids:
            stage = 'order'
            if any(o in mfg_orders for o in order_ids):
                stage = 'manufacturing'
            if any(o in installed_orders for o in order_ids):
                stage = 'installation'
                if not any(o in open_install_orders for o in order_ids):
                    stage = 'service'
        stages[l.id] = stage
    return stages


def _timeline_all(tenant_id: int, q: str = '') -> list:
    leads = lead_service.list_leads(tenant_id)
    term = (q or '').strip().lower()
    if term:
        def hit(l):
            hay = ' '.join(filter(None, [
                l.customer_name, l.project_name, l.phone, l.email, l.project_city,
            ])).lower()
            return term in hay
        leads = [l for l in leads if hit(l)]

    stages = _lead_stages(leads)
    rows = []
    for l in leads:
        key = stages.get(l.id, 'lead')
        rows.append({
            'id':           l.id,
            'name':         l.display_name,
            'customer':     l.customer_name,
            'phone':        l.phone or '',
            'city':         l.project_city or '',
            'status_label': l.status_label,
            'stage':        key,
            'stage_label':  TIMELINE_STAGE_LABELS[key],
            'stage_index':  TIMELINE_STAGE_ORDER[key],
            'url':          url_for('leads.flow', lead_id=l.id),
        })
    return rows


@leads_bp.route('/timeline')
@login_required
def timeline_index():
    """Sidebar shortcut — search projects, filter by stage, open a timeline."""
    q = (request.args.get('q') or '').strip()
    stage = request.args.get('stage') or None
    if stage not in TIMELINE_STAGE_LABELS:
        stage = None
    page = max(request.args.get('page', 1, type=int) or 1, 1)

    try:
        rows = _timeline_all(current_user.tenant_id, q)
    except Exception as exc:
        current_app.logger.exception('Timeline index error: %s', exc)
        rows = []

    stage_counts = {key: 0 for key, _ in TIMELINE_STAGES}
    for r in rows:
        stage_counts[r['stage']] += 1

    filtered = [r for r in rows if r['stage'] == stage] if stage else rows
    total = len(filtered)
    pages = max((total + TIMELINE_PAGE_SIZE - 1) // TIMELINE_PAGE_SIZE, 1)
    page = min(page, pages)
    start = (page - 1) * TIMELINE_PAGE_SIZE

    return render_template(
        'timeline_index.html',
        rows=filtered[start:start + TIMELINE_PAGE_SIZE],
        total=total,
        all_total=len(rows),
        page=page,
        pages=pages,
        q=q,
        stage_filter=stage,
        stages=TIMELINE_STAGES,
        stage_counts=stage_counts,
    )


@leads_bp.route('/timeline/search')
@login_required
def timeline_search():
    """Live search feed for the timeline page (top 8 matches)."""
    q = (request.args.get('q') or '').strip()
    stage = request.args.get('stage') or None
    try:
        rows = _timeline_all(current_user.tenant_id, q)
    except Exception as exc:
        current_app.logger.exception('Timeline search error: %s', exc)
        rows = []
    if stage in TIMELINE_STAGE_LABELS:
        rows = [r for r in rows if r['stage'] == stage]
    return jsonify(rows[:8])


@leads_bp.route('/leads/new', methods=['GET', 'POST'])
@login_required
def new():
    if request.method == 'POST':
        try:
            lead = lead_service.create_lead(
                tenant_id=current_user.tenant_id,
                customer_name=request.form.get('customer_name', ''),
                project_name=(request.form.get('project_name') or '').strip() or None,
                phone=request.form.get('phone') or None,
                email=request.form.get('email') or None,
                source_channel=request.form.get('source_channel') or 'website',
                project_city=request.form.get('project_city') or None,
                product_interest=request.form.get('product_interest') or None,
                property_type=request.form.get('property_type') or None,
                project_address=(request.form.get('project_address') or '').strip() or None,
                estimated_dimensions=(request.form.get('estimated_dimensions') or '').strip() or None,
                budget_band=(request.form.get('budget_band') or '').strip() or None,
            )
            if lead.duplicate_of_lead_id:
                        note_text = (request.form.get('notes') or '').strip()
            if note_text:
                from ..repositories import interaction_repo
                interaction_repo.create(
                    tenant_id=current_user.tenant_id,
                    lead_id=lead.id,
                    created_by=current_user.id,
                    interaction_type='note',
                    notes=note_text,
                )
                db.session.commit()
                flash('Duplicate alert: a lead with the same phone or email already exists.', 'error')
            flash(f'Lead captured ({lead.status_label}).', 'success')
            return redirect(url_for('leads.detail', lead_id=lead.id))
        except ValueError as exc:
            flash(str(exc), 'error')
    return render_template('lead_new.html')


@leads_bp.route('/leads/<int:lead_id>')
@login_required
def detail(lead_id):
    lead = lead_service.get_lead(current_user.tenant_id, lead_id)
    if not lead:
        flash('Lead not found.', 'error')
        return redirect(url_for('leads.index'))
    interactions = interaction_service.list_interactions(current_user.tenant_id, lead_id)
    team = User.query.filter_by(tenant_id=current_user.tenant_id, is_active=True).all()
    presel = preliminary_selection_service.get_by_lead(current_user.tenant_id, lead_id)

    from ..repositories import requirement_template_repo
    from ..services.domain import requirement_template_service
    template_response = requirement_template_repo.get_response_by_lead(current_user.tenant_id, lead_id)
    template_summary = (
        requirement_template_service.get_summary(template_response)
        if template_response and template_response.is_submitted else None
    )
    template_uploads = (
        requirement_template_repo.list_uploads(template_response.id)
        if template_response else []
    )

    return render_template(
        'lead_detail.html', lead=lead, interactions=interactions, team=team, presel=presel,
        template_response=template_response, template_summary=template_summary,
        template_uploads=template_uploads,
    )


@leads_bp.route('/leads/<int:lead_id>/assign', methods=['POST'])
@login_required
def assign(lead_id):
    try:
        user_id = int(request.form.get('assigned_to'))
        lead_service.assign_lead(current_user.tenant_id, lead_id, user_id)
        flash('Lead assigned.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('leads.detail', lead_id=lead_id))


@leads_bp.route('/leads/<int:lead_id>/follow-up', methods=['POST'])
@login_required
def follow_up(lead_id):
    try:
        lead_service.set_follow_up_status(current_user.tenant_id, lead_id, FollowUpStatus.IN_PROGRESS)
        flash('Follow-up started.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('leads.detail', lead_id=lead_id))


@leads_bp.route('/leads/<int:lead_id>/qualify', methods=['POST'])
@login_required
def qualify(lead_id):
    try:
        lead_service.qualify_lead(current_user.tenant_id, lead_id)
        flash('Lead marked as qualified.', 'success')
    except LookupError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('leads.detail', lead_id=lead_id))


@leads_bp.route('/leads/<int:lead_id>/nurture', methods=['POST'])
@login_required
def nurture(lead_id):
    try:
        lead_service.set_follow_up_status(current_user.tenant_id, lead_id, FollowUpStatus.NURTURE)
        flash('Lead moved to nurture.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('leads.detail', lead_id=lead_id))


@leads_bp.route('/leads/<int:lead_id>/lost', methods=['POST'])
@login_required
def lost(lead_id):
    try:
        reason = request.form.get('lost_reason') or ''
        lead_service.set_follow_up_status(current_user.tenant_id, lead_id, FollowUpStatus.LOST, reason)
        flash('Lead closed as lost.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('leads.detail', lead_id=lead_id))


@leads_bp.route('/leads/<int:lead_id>/contacted', methods=['POST'])
@login_required
def contacted(lead_id):
    try:
        lead_service.mark_contacted(current_user.tenant_id, lead_id)
        flash('Lead marked as contacted.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('leads.detail', lead_id=lead_id))

@leads_bp.route('/leads/<int:lead_id>/interactions', methods=['POST'])
@login_required
def add_interaction(lead_id):
    try:
        interaction_service.log_interaction(
            tenant_id=current_user.tenant_id,
            lead_id=lead_id,
            interaction_type=request.form.get('interaction_type'),
            created_by=current_user.id,
            outcome=request.form.get('outcome') or None,
            notes=request.form.get('notes') or None,
            next_action_date=request.form.get('next_action_date') or None,
            qualification_score=request.form.get('qualification_score') or None,
            lost_reason=request.form.get('lost_reason') or None,
        )
        flash('Interaction logged.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('leads.detail', lead_id=lead_id))


@leads_bp.route('/leads/<int:lead_id>/flow')
@login_required
def flow(lead_id):
    tenant_id = current_user.tenant_id
    lead = lead_service.get_lead(tenant_id, lead_id)
    if not lead:
        flash('Lead not found.', 'error')
        return redirect(url_for('leads.index'))

    from ..models.window import Window
    from ..services.domain import flow_service

    survey = survey_service.get_by_lead(tenant_id, lead_id)
    down = flow_service.build_downstream(tenant_id, lead.project_id)
    has_config = bool(
        lead.project_id
        and Window.query.filter_by(tenant_id=tenant_id, project_id=lead.project_id).first()
    )

    def _fmt(value):
        return value.strftime('%d %b %Y') if value else None

    def _pending():
        return {'implemented': False, 'status_label': 'Not started', 'url': None,
                'date_label': None, 'date': None, 'tip': []}

    def _from_down(key):
        d = down.get(key)
        if not d:
            return _pending()
        return {
            'implemented':  True,
            'status_label': d.get('status_label') or '—',
            'url':          d.get('url'),
            'date_label':   d.get('date_label'),
            'date':         d.get('date'),
            'tip':          [(k, v) for k, v in (d.get('tip') or []) if v not in (None, '')],
        }

    lead_stage = {
        'implemented':  True,
        'status_label': lead.status_label,
        'url':          url_for('leads.detail', lead_id=lead.id),
        'date_label':   'Created',
        'date':         _fmt(getattr(lead, 'created_at', None)),
        'tip':          [('Current status', lead.status_label)],
    }

    if has_config:
        config_stage = {
            'implemented':  True,
            'status_label': 'Saved',
            'url':          url_for('projects.detail', project_id=lead.project_id),
            'date_label':   None,
            'date':         None,
            'tip':          [],
        }
    else:
        config_stage = _pending()

    if survey:
        survey_tip = [('Current status', survey.status_label)]
        if survey.flag_label:
            survey_tip.append(('Outcome', survey.flag_label))
        if survey.surveyor_name:
            survey_tip.append(('Surveyor', survey.surveyor_name))
        survey_tip.append(('Openings', str(survey.opening_count)))
        survey_stage = {
            'implemented':  True,
            'status_label': survey.status_label,
            'url':          url_for('survey.detail', survey_id=survey.id),
            'date_label':   'Scheduled',
            'date':         _fmt(survey.scheduled_date),
            'tip':          survey_tip,
        }
    else:
        survey_stage = _pending()

    meta = [
        ('lead',          'Lead',          'New Enquiry Captured',     'Customer Info, Source, Requirement',         'lead',          lead_stage),
        ('config',        'Configuration', 'Product Specification',    'Product, Dimensions, Material, Finish',      'presel',        config_stage),
        ('quotation',     'Quote',         'Pricing & Proposal',       'Quote, Customer Approval',                   'presel',        _from_down('quotation')),
        ('survey',        'Survey',        'On-site Validation',       'Measurements, Outcome Flag, Approval',       'design',        survey_stage),
        ('order',         'Sales Order',   'Commercial Confirmation',  'Final Price, Terms, Delivery Timeline',      'payment',       _from_down('order')),
        ('manufacturing', 'Manufacturing', 'Production Handoff',       'Production Jobs, QC, Completion',            'manufacturing', _from_down('manufacturing')),
        ('installation',  'Installation',  'On-site Execution',        'Checklist, Photos, Customer Sign-off',       'amc',           _from_down('installation')),
        ('service',       'Service',       'Post-install Support',     'Service and Warranty Tickets',               'lead',          _from_down('service')),
    ]

    stages = []
    for number, (key, label, title, subtitle, group, data) in enumerate(meta, start=1):
        stages.append({
            'number':   number,
            'key':      key,
            'group':    group,
            'label':    label,
            'title':    title,
            'subtitle': subtitle,
            **data,
        })

    return render_template('project_timeline.html', lead=lead, stages=stages)

TIMELINE_STAGES = [
    ('lead',          'Lead'),
    ('config',        'Configuration'),
    ('quotation',     'Quote'),
    ('survey',        'Survey'),
    ('order',         'Sales Order'),
    ('manufacturing', 'Manufacturing'),
    ('installation',  'Installation'),
    ('service',       'Service'),
]
TIMELINE_STAGE_LABELS = dict(TIMELINE_STAGES)
TIMELINE_STAGE_ORDER = {key: i for i, (key, _) in enumerate(TIMELINE_STAGES)}
TIMELINE_PAGE_SIZE = 20


def _lead_stages(leads) -> dict:
    """Furthest PRD stage reached per lead (batched, no per-lead queries)."""
    from ..models import (PreliminarySelection, Survey, Quotation, QuotationStatus,
                          Order, ManufacturingJob, Installation, InstallationStatus)

    lead_ids = [l.id for l in leads]
    project_ids = list({l.project_id for l in leads if l.project_id})
    if not lead_ids:
        return {}

    presel_leads = {r[0] for r in db.session.query(PreliminarySelection.lead_id)
                    .filter(PreliminarySelection.lead_id.in_(lead_ids)).all()}
    survey_leads = {r[0] for r in db.session.query(Survey.lead_id)
                    .filter(Survey.lead_id.in_(lead_ids)).all()}

    quoted_projects, accepted_projects, orders_by_project = set(), set(), {}
    mfg_orders, installed_orders, open_install_orders = set(), set(), set()
    if project_ids:
        for pid, status in (db.session.query(Quotation.project_id, Quotation.status)
                            .filter(Quotation.project_id.in_(project_ids)).all()):
            quoted_projects.add(pid)
            if status == QuotationStatus.ACCEPTED:
                accepted_projects.add(pid)
        for oid, pid in (db.session.query(Order.id, Order.project_id)
                         .filter(Order.project_id.in_(project_ids)).all()):
            orders_by_project.setdefault(pid, []).append(oid)
        all_order_ids = [oid for ids in orders_by_project.values() for oid in ids]
        if all_order_ids:
            mfg_orders = {r[0] for r in db.session.query(ManufacturingJob.order_id)
                          .filter(ManufacturingJob.order_id.in_(all_order_ids)).all()}
            for oid, status in (db.session.query(Installation.order_id, Installation.status)
                                .filter(Installation.order_id.in_(all_order_ids)).all()):
                installed_orders.add(oid)
                if status != InstallationStatus.COMPLETED:
                    open_install_orders.add(oid)

    stages = {}
    for l in leads:
        stage = 'lead'
        if l.id in presel_leads or l.project_id:
            stage = 'config'
        quoted = bool(l.project_id) and l.project_id in quoted_projects
        if quoted:
            stage = 'quotation'
        if l.id in survey_leads and (not quoted or l.project_id in accepted_projects):
            stage = 'survey'
        order_ids = orders_by_project.get(l.project_id, []) if l.project_id else []
        if order_ids:
            stage = 'order'
            if any(o in mfg_orders for o in order_ids):
                stage = 'manufacturing'
            if any(o in installed_orders for o in order_ids):
                stage = 'installation'
                if not any(o in open_install_orders for o in order_ids):
                    stage = 'service'
        stages[l.id] = stage
    return stages