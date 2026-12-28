import json
from datetime import datetime

from ...extensions import db
from ...repositories import survey_repo, preliminary_selection_repo
from ...models.survey import SurveyStatus, SurveyFlag
from ...models.preliminary_selection import PreselStatus


_DIMENSIONS = ('measured_width_mm', 'measured_height_mm', 'measured_depth_mm')


def _ensure_editable(survey):
    if survey and survey.status in (SurveyStatus.APPROVED, SurveyStatus.REQUOTE):
        raise ValueError('This survey has already been decided and can no longer be changed')


def _ensure_future(scheduled_date):
    if scheduled_date and scheduled_date < datetime.now():
        raise ValueError('Visit date and time cannot be in the past')


def get_survey(tenant_id: int, survey_id: int):
    return survey_repo.get_by_id(tenant_id, survey_id)


def get_by_lead(tenant_id: int, lead_id: int):
    return survey_repo.get_by_lead(tenant_id, lead_id)


def get_by_presel(tenant_id: int, presel_id: int):
    return survey_repo.get_by_presel(tenant_id, presel_id)


def list_surveys(tenant_id: int, status: str | None = None, surveyor_user_id: int | None = None):
    return survey_repo.list_all(tenant_id, status=status, surveyor_user_id=surveyor_user_id)


def schedule_survey(tenant_id: int, presel_id: int, created_by: int,
                     scheduled_date=None, surveyor_name=None, notes=None):
    """Approval gate from Phase 2: customer agrees to a paid/scheduled site
    survey -> creates the Survey record (Phase 3). Requires PRESEL-SHORTLISTED
    and survey_required=True."""
    presel = preliminary_selection_repo.get_by_id(tenant_id, presel_id)
    if not presel:
        raise LookupError('Preliminary selection not found')
    from ...models.project import Project
    from ...models.quotation import Quotation, QuotationStatus
    project = Project.query.filter_by(id=presel.project_id, tenant_id=tenant_id).first()
    if not project:
        raise LookupError('Project not found')
    approved = Quotation.query.filter_by(
        tenant_id=tenant_id, project_id=project.id, status=QuotationStatus.ACCEPTED
    ).first()
    if not approved:
        raise ValueError('Quote must be Approved by the Customer before a survey is scheduled.')
    if presel.status != PreselStatus.SHORTLISTED:
        raise ValueError('Preliminary selection must be PRESEL-SHORTLISTED before survey can be scheduled')
    if not presel.survey_required:
        raise ValueError('This preliminary selection does not require a survey')

    existing = survey_repo.get_by_presel(tenant_id, presel_id)
    if existing:
        return existing
    _ensure_future(scheduled_date)
    survey = survey_repo.create(
        tenant_id=tenant_id,
        lead_id=presel.lead_id,
        project_id=presel.project_id,
        presel_id=presel.id,
        created_by=created_by,
        scheduled_date=scheduled_date,
        surveyor_name=surveyor_name,
        notes=notes,
        status=SurveyStatus.SCHEDULED,
    )
    db.session.commit()
    if survey.scheduled_date:
        from . import notification_service
        notification_service.notify(
            tenant_id, 'SURVEY_SCHEDULED',
            f'Survey #{survey.id} scheduled for {survey.scheduled_date:%d %b %Y %H:%M}.',
            survey_id=survey.id)
    return survey


def create_for_accepted_quotation(tenant_id: int, quotation, created_by=None):
    """Quote -> Survey: a Survey record is created automatically when the
    customer approves a quote. Returns None if the project has no lead."""
    from ...models.lead import Lead
    existing = survey_repo.get_by_project(tenant_id, quotation.project_id)
    if existing and existing.status != SurveyStatus.REQUOTE:
        return existing
    lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=quotation.project_id).first()
    if not lead:
        return None
    project = quotation.project
    survey = survey_repo.create(
        tenant_id=tenant_id,
        lead_id=lead.id,
        project_id=quotation.project_id,
        job_id=project.job_id if project else None,
        created_by=created_by,
        status=SurveyStatus.SCHEDULED,
    )
    db.session.commit()
    return survey


def assign_and_schedule(tenant_id: int, survey_id: int, surveyor_name, scheduled_date, notes=None, surveyor_user_id=None):
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    if survey.status in (SurveyStatus.COMPLETED, SurveyStatus.APPROVED, SurveyStatus.REQUOTE):
        raise ValueError('This survey can no longer be rescheduled')
    if not (surveyor_name or surveyor_user_id) or not scheduled_date:
        raise ValueError('Surveyor and visit date are required')
    _ensure_future(scheduled_date)
    fields = {
        'surveyor_name': surveyor_name,
        'scheduled_date': scheduled_date,
        'status': SurveyStatus.SCHEDULED,
    }
    if surveyor_user_id:
        from ...models.user import User, UserRole
        surveyor = User.query.filter(
            User.id == surveyor_user_id,
            User.tenant_id == tenant_id,
            User.is_active.is_(True),
            User.role == UserRole.ADMIN,
        ).first()
        if not surveyor:
            raise ValueError('Selected surveyor was not found or is not an active Admin.')
        fields['surveyor_user_id'] = surveyor.id
        fields['surveyor_name'] = surveyor.full_name
    if notes:
        fields['notes'] = notes
    survey_repo.update(survey, **fields)
    db.session.commit()
    from flask import current_app
    try:
        from ...models.lead import Lead
        from ...models.tenant import Tenant
        from .email_service import send_email
        tenant = db.session.get(Tenant, tenant_id)
        lead = None
        if survey.lead_id:
            lead = Lead.query.filter_by(tenant_id=tenant_id, id=survey.lead_id).first()
        if not lead and survey.project_id:
            lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=survey.project_id).first()
        visit = (survey.scheduled_date.strftime('%d %b %Y %H:%M')
                 if hasattr(survey.scheduled_date, 'strftime') else str(survey.scheduled_date))
        if lead and lead.email:
            send_email(
                tenant,
                lead.email.strip(),
                'Your site survey is scheduled',
                f'<p>Your site survey is scheduled for {visit}.</p>'
                f'<p>Surveyor: {survey.surveyor_name}</p>',
                respect_preferences=True,
            )
        if tenant and tenant.contact_email:
            send_email(
                tenant,
                tenant.contact_email,
                f'Survey scheduled for {visit}',
                f'<p>Survey #{survey.id} is scheduled for {visit}. Surveyor: {survey.surveyor_name}.</p>',
            )
        if survey.surveyor_user_id:
            from ...models.user import User
            assigned = User.query.filter_by(
                id=survey.surveyor_user_id, tenant_id=tenant_id).first()
            if assigned and assigned.email and assigned.notify_email:
                send_email(
                    tenant,
                    assigned.email,
                    f'Survey #{survey.id} assigned to you for {visit}',
                    f'<p>You are assigned to survey #{survey.id} on {visit}. '
                    f'Find it under My surveys.</p>',
                )
    except Exception as exc:
        current_app.logger.warning('Survey scheduled notification failed for survey %s: %s', survey.id, exc)
    from . import notification_service
    notification_service.notify(
        tenant_id, 'SURVEY_SCHEDULED',
        f'Survey #{survey.id} scheduled for {survey.scheduled_date:%d %b %Y %H:%M}. '
        f'Surveyor: {survey.surveyor_name}.',
        survey_id=survey.id)
    return survey


def reschedule(tenant_id: int, survey_id: int, scheduled_date=None, notes=None):
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    if survey.status in (SurveyStatus.COMPLETED, SurveyStatus.APPROVED, SurveyStatus.REQUOTE):
        raise ValueError(
            f'A survey in status {SurveyStatus.LABELS.get(survey.status)} cannot be rescheduled')
    _ensure_future(scheduled_date)
    fields = {'status': SurveyStatus.RESCHEDULED}
    if scheduled_date:
        fields['scheduled_date'] = scheduled_date
    if notes:
        fields['notes'] = notes
    survey_repo.update(survey, **fields)
    db.session.commit()
    if scheduled_date:
        from . import notification_service
        notification_service.notify(
            tenant_id, 'SURVEY_SCHEDULED',
            f'Survey #{survey.id} rescheduled to {survey.scheduled_date:%d %b %Y %H:%M}.',
            survey_id=survey.id)
    return survey


def add_opening(tenant_id: int, survey_id: int, opening_label: str, location_room=None,
                 measured_width_mm=None, measured_height_mm=None, wall_thickness_mm=None,
                 sill_height_mm=None, site_condition_notes=None, photo_refs=None,
                 site_issue_flags=None, measured_depth_mm=None, measured_by=None):
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    _ensure_editable(survey)
    if not opening_label:
        raise ValueError('Opening label is required')

    opening = survey_repo.create_opening(
        tenant_id=tenant_id,
        survey_id=survey.id,
        opening_label=opening_label,
        location_room=location_room,
        measured_width_mm=measured_width_mm,
        measured_height_mm=measured_height_mm,
        wall_thickness_mm=wall_thickness_mm,
        sill_height_mm=sill_height_mm,
        measured_depth_mm=measured_depth_mm,
        site_condition_notes=site_condition_notes,
        photo_refs=json.dumps(photo_refs) if photo_refs else None,
        site_issue_flags=json.dumps(site_issue_flags) if site_issue_flags else None,
    )
    if any(v is not None for v in (measured_width_mm, measured_height_mm, measured_depth_mm)):
        survey_repo.update_opening(opening, measured_by_name=measured_by, measured_at=datetime.utcnow())

    if site_issue_flags:
        survey_repo.update(survey, status=SurveyStatus.ISSUES_FOUND)

    db.session.commit()
    return opening


def update_opening(tenant_id: int, opening_id: int, **fields):
    opening = survey_repo.get_opening_by_id(tenant_id, opening_id)
    if not opening:
        raise LookupError('Survey opening not found')
    _ensure_editable(survey_repo.get_by_id(tenant_id, opening.survey_id))
    if 'photo_refs' in fields and fields['photo_refs'] is not None and not isinstance(fields['photo_refs'], str):
        fields['photo_refs'] = json.dumps(fields['photo_refs'])
    if 'site_issue_flags' in fields and fields['site_issue_flags'] is not None and not isinstance(fields['site_issue_flags'], str):
        fields['site_issue_flags'] = json.dumps(fields['site_issue_flags'])

    measured_by = fields.pop('measured_by', None)
    if any(k in fields and fields[k] != getattr(opening, k) for k in _DIMENSIONS):
        fields['measured_by_name'] = measured_by
        fields['measured_at'] = datetime.utcnow()

    survey_repo.update_opening(opening, **fields)

    if fields.get('site_issue_flags'):
        survey = survey_repo.get_by_id(tenant_id, opening.survey_id)
        if survey and survey.status == SurveyStatus.COMPLETED:
            survey_repo.update(survey, status=SurveyStatus.ISSUES_FOUND)

    db.session.commit()
    return opening


def save_measurements(tenant_id: int, survey_id: int, values: dict, measured_by=None) -> int:
    """Save sizes for several openings in one step. `values` maps an opening id
    to {field: int or None}. Returns the number of openings changed. Nothing is
    saved if any value is invalid."""
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    _ensure_editable(survey)

    now = datetime.utcnow()
    changed = 0
    for opening in survey_repo.list_openings(tenant_id, survey_id):
        submitted = values.get(opening.id) or {}
        fields = {k: v for k, v in submitted.items() if v != getattr(opening, k)}
        if not fields:
            continue
        for key, value in fields.items():
            if value is not None and value < (1 if key in _DIMENSIONS else 0):
                db.session.rollback()
                raise ValueError(f'{opening.opening_label}: sizes cannot be zero or negative')
        if any(k in fields for k in _DIMENSIONS):
            fields['measured_by_name'] = measured_by
            fields['measured_at'] = now
        survey_repo.update_opening(opening, **fields)
        changed += 1

    if changed:
        db.session.commit()
    return changed


def add_opening_photos(tenant_id: int, opening_id: int, photo_paths):
    """Append uploaded site photo paths to an opening (PRD p.14: multiple files)."""
    opening = survey_repo.get_opening_by_id(tenant_id, opening_id)
    if not opening:
        raise LookupError('Survey opening not found')
    _ensure_editable(survey_repo.get_by_id(tenant_id, opening.survey_id))
    new_paths = [p for p in (photo_paths or []) if p]
    if not new_paths:
        return opening
    merged = list(opening.photo_ref_list)
    for path in new_paths:
        if path not in merged:
            merged.append(path)
    survey_repo.update_opening(opening, photo_refs=json.dumps(merged))
    db.session.commit()
    return opening


def save_survey_details(tenant_id: int, survey_id: int, site_constraints=None,
                        structural_notes=None, installation_notes=None):
    """Store survey-level site constraints, structural and installation notes
    (PRD p.14). Only the values supplied (not None) are written."""
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    _ensure_editable(survey)
    fields = {}
    if site_constraints is not None:
        fields['site_constraints'] = site_constraints.strip() or None
    if structural_notes is not None:
        fields['structural_notes'] = structural_notes.strip() or None
    if installation_notes is not None:
        fields['installation_notes'] = installation_notes.strip() or None
    if fields:
        survey_repo.update(survey, **fields)
        db.session.commit()
    return survey


def delete_opening(tenant_id: int, opening_id: int):
    opening = survey_repo.get_opening_by_id(tenant_id, opening_id)
    if not opening:
        raise LookupError('Survey opening not found')
    _ensure_editable(survey_repo.get_by_id(tenant_id, opening.survey_id))
    survey_repo.delete_opening(opening)
    db.session.commit()


def complete_survey(tenant_id: int, survey_id: int, flag=None, adjustment_notes=None,
                    site_constraints=None, structural_notes=None, installation_notes=None,
                    signature=None):
    """Surveyor submits the report with an outcome flag (No Change / Minor
    Change / Requote Required). Admin then approves or returns to Quote."""
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    if survey.status in (SurveyStatus.APPROVED, SurveyStatus.REQUOTE):
        raise ValueError('This survey has already been decided')
    if flag not in SurveyFlag.ALL:
        raise ValueError('Select an outcome: No Change, Minor Change or Requote Required')
    adjustment_notes = (adjustment_notes or '').strip()
    if flag != SurveyFlag.NO_CHANGE and not adjustment_notes:
        raise ValueError('Adjustment notes are required for Minor Change or Requote Required')
    if survey.opening_count == 0:
        raise ValueError('At least one opening must be measured before submitting the survey report')
    signature = (signature or '').strip()
    if not signature:
        raise ValueError('Surveyor signature is required')
    if not signature.startswith('data:image/png;base64,') or len(signature) > 2_000_000:
        raise ValueError('The signature could not be read. Please sign again')
    from ...models.window import Window
    openings = survey_repo.list_openings(tenant_id, survey_id)
    by_id = {o.id: o for o in openings}
    by_label = {(o.opening_label or '').strip().lower(): o for o in openings}
    windows = Window.query.filter_by(tenant_id=tenant_id, project_id=survey.project_id).all()
    pairs = [
        (w, by_id.get(w.survey_opening_id) or by_label.get((w.label or '').strip().lower()))
        for w in windows
    ]
    incomplete = [
        w.label or f'Unit {w.id}'
        for w, o in pairs
        if not o or not all((v or 0) > 0 for v in (
            o.measured_width_mm, o.measured_height_mm, o.measured_depth_mm))
    ]
    if incomplete:
        raise ValueError(
            'Enter measured W, H and D for every quoted unit: ' + ', '.join(incomplete))
    if flag != SurveyFlag.REQUOTE_REQUIRED and survey.has_blocking_issues:
        raise ValueError('Resolve or accept flagged site issues before submitting the survey report')
    if flag == SurveyFlag.NO_CHANGE:
        matched = {o.id for _, o in pairs}
        differs = any(
            (o.measured_width_mm, o.measured_height_mm) != (w.width_mm, w.height_mm)
            or (w.depth_mm is not None and o.measured_depth_mm != w.depth_mm)
            for w, o in pairs)
        if differs or any(o.id not in matched for o in openings):
            raise ValueError(
                'No Change is not allowed: dimensions differ or an opening has no quoted unit')

    detail_fields = {}
    if site_constraints is not None:
        detail_fields['site_constraints'] = site_constraints.strip() or None
    if structural_notes is not None:
        detail_fields['structural_notes'] = structural_notes.strip() or None
    if installation_notes is not None:
        detail_fields['installation_notes'] = installation_notes.strip() or None
    survey_repo.update(
        survey,
        status=SurveyStatus.COMPLETED,
        flag=flag,
        adjustment_notes=adjustment_notes or None,
        completed_date=datetime.utcnow().date(),
        surveyor_signature=signature,
        signed_at=datetime.utcnow(),
        **detail_fields,
    )
    db.session.commit()
    from flask import current_app
    try:
        from ...models.lead import Lead
        from ...models.tenant import Tenant
        from .email_service import send_email
        from markupsafe import escape
        tenant = db.session.get(Tenant, tenant_id)
        if tenant and tenant.contact_email:
            send_email(
                tenant,
                tenant.contact_email,
                f'Survey #{survey.id} report submitted',
                f'<p>Survey #{survey.id} report was submitted with outcome: {SurveyFlag.LABELS.get(flag, flag)}.</p>'
                + (f'<p>Adjustment notes: {escape(adjustment_notes)}</p>' if adjustment_notes else ''),
            )
        if flag == SurveyFlag.REQUOTE_REQUIRED:
            lead = None
            if survey.lead_id:
                lead = Lead.query.filter_by(tenant_id=tenant_id, id=survey.lead_id).first()
            if not lead and survey.project_id:
                lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=survey.project_id).first()
            if lead and lead.email:
                send_email(
                    tenant,
                    lead.email.strip(),
                    'Your quotation needs to be revised',
                    '<p>The site survey found differences from the approved quotation. '
                    'We will send you a revised quotation for your approval shortly.</p>',
                )
    except Exception as exc:
        current_app.logger.warning('Survey report notification failed for survey %s: %s', survey.id, exc)
    from . import notification_service
    notification_service.notify(
        tenant_id, 'SURVEY_SUBMITTED',
        f'Survey #{survey.id} report submitted: {SurveyFlag.LABELS.get(flag, flag)}.',
        survey_id=survey.id)
    return survey


def approve_survey(tenant_id: int, survey_id: int, price_adjustment_note=None, created_by=None):
    """Admin approves a submitted report (No Change or Minor Change) so a
    Sales Order can be created. For Minor Change, an optional price
    adjustment note records whether the quote still applies (PRD p.14-15)."""
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    if survey.status != SurveyStatus.COMPLETED:
        raise ValueError('Survey report must be submitted before it can be approved')
    if survey.flag == SurveyFlag.REQUOTE_REQUIRED:
        raise ValueError('Requote Required cannot be approved. Return the job to Quote.')
    if survey.flag not in (SurveyFlag.NO_CHANGE, SurveyFlag.MINOR_CHANGE):
        raise ValueError('Survey has no outcome flag')
    fields = {'status': SurveyStatus.APPROVED}
    note = (price_adjustment_note or '').strip()
    if survey.flag == SurveyFlag.MINOR_CHANGE:
        if not note:
            raise ValueError('A price decision note is required to approve a Minor Change')
        existing = (survey.adjustment_notes or '').strip()
        entry = f'Admin price decision: {note}'
        fields['adjustment_notes'] = f'{existing}\n{entry}' if existing else entry
    survey_repo.update(survey, **fields)
    db.session.commit()

    # PRD p.15: an approved survey creates the Sales Order automatically.
    # Minor Change is left manual so Admin can confirm any price adjustment.
    order_error = None
    if created_by and survey.flag == SurveyFlag.NO_CHANGE:
        try:
            from ...models.quotation import Quotation, QuotationStatus
            from . import order_service
            accepted = (Quotation.query
                        .filter_by(tenant_id=tenant_id, project_id=survey.project_id,
                                   status=QuotationStatus.ACCEPTED)
                        .order_by(Quotation.id.desc()).first())
            if not accepted:
                order_error = 'No accepted quotation was found for this project'
            elif not order_service.get_for_quotation(tenant_id, accepted.id):
                order_service.create_order(
                    tenant_id=tenant_id, quotation_id=accepted.id, created_by=created_by)
        except Exception as exc:
            db.session.rollback()
            from flask import current_app
            current_app.logger.warning(
                'Auto Sales Order failed for survey %s: %s', survey_id, exc)
            order_error = str(exc)
    survey.order_error = order_error
    return survey


def request_requote(tenant_id: int, survey_id: int):
    """Requote Required: invalidates the accepted quote and returns the job
    to the Quote stage."""
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    if survey.status != SurveyStatus.COMPLETED or survey.flag != SurveyFlag.REQUOTE_REQUIRED:
        raise ValueError('Only a submitted survey flagged Requote Required can return to Quote')
    from ...models.quotation import Quotation, QuotationStatus
    from . import quotation_service
    q = (Quotation.query
         .filter_by(tenant_id=tenant_id, project_id=survey.project_id,
                    status=QuotationStatus.ACCEPTED)
         .order_by(Quotation.id.desc())
         .first())
    if q:
        quotation_service.reopen_for_requote(tenant_id, q.id, survey.adjustment_notes)
    survey_repo.update(survey, status=SurveyStatus.REQUOTE)
    db.session.commit()
    from . import notification_service
    notification_service.notify(
        tenant_id, 'SURVEY_REQUOTE',
        f'Survey #{survey.id}: job returned to Quote for a revised quotation.',
        survey_id=survey.id)
    return survey
def apply_surveyed_dimensions(tenant_id: int, survey_id: int) -> int:
    """Admin confirms: copy surveyed sizes into the units of the revised draft
    quote and reprice them. Returns the number of units changed."""
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    if survey.status != SurveyStatus.REQUOTE:
        raise ValueError('Surveyed sizes can only be applied after the job is returned to Quote')

    from ...models.window import Window
    from ...models.quotation import QuotationStatus
    from . import quotation_service
    from .pricing import calculate_price

    q = quotation_service.get_latest_for_project(tenant_id, survey.project_id)
    if not q or q.status not in QuotationStatus.EDITABLE:
        raise ValueError('There is no draft revised quotation to update')

    openings = survey_repo.list_openings(tenant_id, survey_id)
    by_id = {o.id: o for o in openings}
    by_label = {(o.opening_label or '').strip().lower(): o for o in openings}

    changed = {}
    for w in Window.query.filter_by(tenant_id=tenant_id, project_id=survey.project_id).all():
        o = by_id.get(w.survey_opening_id) or by_label.get((w.label or '').strip().lower())
        if not o or not (o.measured_width_mm and o.measured_height_mm):
            continue
        new_size = (o.measured_width_mm, o.measured_height_mm, o.measured_depth_mm or w.depth_mm)
        if new_size == (w.width_mm, w.height_mm, w.depth_mm):
            continue
        w.width_mm, w.height_mm, w.depth_mm = new_size
        w.design_revision = (w.design_revision or 0) + 1
        changed[w.id] = w

    if not changed:
        raise ValueError('The units already match the surveyed sizes')

    items = q.line_items
    for item in items:
        w = changed.get(item.get('window_id'))
        if not w:
            continue
        try:
            design = json.loads(w.design_json) if w.design_json else None
        except (ValueError, TypeError):
            design = None
        price = calculate_price(w, w.panes.all(), tenant_id, design=design)
        if not price['total']:
            db.session.rollback()
            raise ValueError(f'Could not reprice {w.label}; nothing was changed')
        qty = int(item.get('qty') or 1)
        item.update(
            width_mm=w.width_mm, height_mm=w.height_mm,
            frame=price['frame'], hardware=price['hardware'],
            extras=price['extras'], fitting=price['fitting'],
            unit_total=price['total'], amount=round(float(price['total']) * qty, 2),
        )
        item.pop('override', None)
        item.pop('calculated_unit_total', None)

    q.line_items_json = json.dumps(items)
    quotation_service._recompute_totals(q)
    db.session.commit()
    return len(changed)

def has_approved_survey(tenant_id: int, project_id: int) -> bool:
    survey = survey_repo.get_by_project(tenant_id, project_id)
    return bool(survey and survey.status == SurveyStatus.APPROVED)


def dimension_comparison(tenant_id: int, survey_id: int):
    """Quoted vs actual dimensions per quoted unit, with deltas in mm.
    Units and openings without a counterpart are flagged as unmatched."""
    from ...models.window import Window
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    openings = survey_repo.list_openings(tenant_id, survey_id)
    by_id = {o.id: o for o in openings}
    by_label = {(o.opening_label or '').strip().lower(): o for o in openings}
    pairs = []
    matched = set()
    for w in (Window.query
              .filter_by(tenant_id=tenant_id, project_id=survey.project_id)
              .order_by(Window.sequence_order, Window.id).all()):
        o = by_id.get(w.survey_opening_id) or by_label.get((w.label or '').strip().lower())
        if o:
            matched.add(o.id)
        pairs.append((w, o))
    pairs += [(None, o) for o in openings if o.id not in matched]

    def delta(actual, quoted):
        return actual - quoted if actual is not None and quoted is not None else None

    rows = []
    for w, o in pairs:
        qw = w.width_mm if w else None
        qh = w.height_mm if w else None
        qd = w.depth_mm if w else None
        aw = o.measured_width_mm if o else None
        ah = o.measured_height_mm if o else None
        ad = o.measured_depth_mm if o else None
        dw, dh, dd = delta(aw, qw), delta(ah, qh), delta(ad, qd)
        unmatched = 'No quoted unit' if not w else 'Not measured' if not o else None
        rows.append({
            'label':         o.opening_label if o else w.label,
            'quoted_width':  qw,
            'quoted_height': qh,
            'quoted_depth':  qd,
            'actual_width':  aw,
            'actual_height': ah,
            'actual_depth':  ad,
            'delta_width':   dw,
            'delta_height':  dh,
            'delta_depth':   dd,
            'unmatched':     unmatched,
            'changed':       bool(unmatched) or any(d not in (None, 0) for d in (dw, dh, dd)),
        })
    return rows


def mark_issues_found(tenant_id: int, survey_id: int, notes=None):
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    _ensure_editable(survey)
    fields = {'status': SurveyStatus.ISSUES_FOUND}
    if notes:
        fields['notes'] = notes
    survey_repo.update(survey, **fields)
    db.session.commit()
    return survey


def accept_issues(tenant_id: int, survey_id: int, accepted_by=None, accepted_name=None):
    """Customer accepts flagged issues as-is -> flags are kept, the block is
    cleared and the person recording the acceptance is stored."""
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    _ensure_editable(survey)
    now = datetime.utcnow()
    for opening in survey_repo.list_openings(tenant_id, survey_id):
        if opening.site_issue_flags and not opening.issues_accepted_at:
            survey_repo.update_opening(
                opening,
                issues_accepted_by=accepted_by,
                issues_accepted_name=accepted_name,
                issues_accepted_at=now,
            )
    db.session.commit()
    return survey


def delete_survey(tenant_id: int, survey_id: int):
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found')
    survey_repo.delete(survey)
    db.session.commit()


def sync_openings_from_quote(tenant_id: int, survey_id: int) -> int:
    """Create a survey opening for every quoted unit that has none, with blank
    measured dimensions for the surveyor to enter. Returns the number of openings created."""
    from ...models.window import Window
    survey = survey_repo.get_by_id(tenant_id, survey_id)
    if not survey or not survey.project_id:
        return 0
    if survey.status in (SurveyStatus.APPROVED, SurveyStatus.REQUOTE):
        return 0

    openings = survey_repo.list_openings(tenant_id, survey_id)
    by_id = {o.id: o for o in openings}
    by_label = {(o.opening_label or '').strip().lower(): o for o in openings}
    windows = (Window.query
               .filter_by(tenant_id=tenant_id, project_id=survey.project_id)
               .order_by(Window.sequence_order, Window.id).all())

    created = 0
    for w in windows:
        if by_id.get(w.survey_opening_id) or by_label.get((w.label or '').strip().lower()):
            continue
        opening = survey_repo.create_opening(
            tenant_id=tenant_id,
            survey_id=survey.id,
            opening_label=(w.label or f'Unit {w.id}')[:100],
        )
        w.survey_opening_id = opening.id
        created += 1

    if created:
        db.session.commit()
    return created