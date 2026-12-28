import os
import uuid

from flask import Blueprint, render_template, request, redirect, url_for, flash, Response, current_app
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename

from ..services.domain import survey_service, preliminary_selection_service, lead_service
from ..models.survey import SurveyStatus, SurveyFlag
from ..models.user import User, UserRole
survey_bp = Blueprint('survey', __name__)


def _parse_date(value):
    """Parse a datetime-local value (visit date and time)."""
    if not value:
        return None
    from datetime import datetime
    try:
        return datetime.strptime(value, '%Y-%m-%dT%H:%M')
    except ValueError:
        return None


def _parse_flags(raw):
    if not raw:
        return None
    return [f.strip() for f in raw.split(',') if f.strip()]


_PHOTO_EXT = {'.jpg', '.jpeg', '.png', '.webp'}
_MAX_PHOTOS_PER_REQUEST = 10


def _save_site_photos(file_list):
    """Save uploaded site photos under uploads/survey_photos and return the
    relative paths (served via /uploads/<path>). Skipped files are reported."""
    saved = []
    skipped = []
    files = [f for f in (file_list or []) if f and f.filename]
    folder = os.path.join(current_app.config['UPLOAD_FOLDER'], 'survey_photos')
    for f in files[:_MAX_PHOTOS_PER_REQUEST]:
        ext = os.path.splitext(secure_filename(f.filename))[1].lower()
        if ext not in _PHOTO_EXT:
            skipped.append(f.filename)
            continue
        os.makedirs(folder, exist_ok=True)
        name = f'{uuid.uuid4().hex}{ext}'
        f.save(os.path.join(folder, name))
        saved.append(f'survey_photos/{name}')
    if skipped:
        flash(f'Skipped, only JPG, PNG or WEBP allowed: {", ".join(skipped)}', 'error')
    over_limit = files[_MAX_PHOTOS_PER_REQUEST:]
    if over_limit:
        flash(f'{len(over_limit)} photo(s) not uploaded: the limit is '
              f'{_MAX_PHOTOS_PER_REQUEST} per upload.', 'error')
    return saved


def _optional_text(name):
    """Return the stripped form value only when the field was submitted."""
    if name not in request.form:
        return None
    return request.form.get(name) or ''


@survey_bp.route('/preliminary-selections/<int:presel_id>/survey/schedule', methods=['POST'])
@login_required
def schedule(presel_id):
    try:
        survey = survey_service.schedule_survey(
            tenant_id=current_user.tenant_id,
            presel_id=presel_id,
            created_by=current_user.id,
            scheduled_date=_parse_date(request.form.get('scheduled_date')),
            surveyor_name=request.form.get('surveyor_name') or None,
            notes=request.form.get('notes') or None,
        )
        flash('Survey scheduled.', 'success')
        return redirect(url_for('survey.detail', survey_id=survey.id))
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('presel.detail', presel_id=presel_id))


@survey_bp.route('/surveys')
@login_required
def index():
    status = request.args.get('status') or None
    mine = request.args.get('mine') == '1'
    surveys = survey_service.list_surveys(
        current_user.tenant_id, status=status,
        surveyor_user_id=current_user.id if mine else None)
    return render_template(
        'surveys.html',
        surveys=surveys,
        status_filter=status,
        mine=mine,
        SurveyStatus=SurveyStatus,
    )
    


@survey_bp.route('/surveys/<int:survey_id>')
@login_required
def detail(survey_id):
    survey = survey_service.get_survey(current_user.tenant_id, survey_id)
    if not survey:
        flash('Survey not found.', 'error')
        return redirect(url_for('leads.index'))
    lead = lead_service.get_lead(current_user.tenant_id, survey.lead_id)
    survey_service.sync_openings_from_quote(current_user.tenant_id, survey_id)
    openings = survey.openings.all()
    comparison = survey_service.dimension_comparison(current_user.tenant_id, survey_id)
    accepted_quotation = None
    existing_order = None
    if survey.project_id:
        from ..models.quotation import Quotation, QuotationStatus
        accepted_quotation = (Quotation.query
                              .filter_by(tenant_id=current_user.tenant_id,
                                         project_id=survey.project_id,
                                         status=QuotationStatus.ACCEPTED)
                              .order_by(Quotation.id.desc())
                              .first())
    if accepted_quotation:
        from ..services.domain import order_service
        existing_order = order_service.get_for_quotation(current_user.tenant_id, accepted_quotation.id)
    return render_template('survey_detail.html', survey=survey, lead=lead, openings=openings,
                           comparison=comparison, accepted_quotation=accepted_quotation, existing_order=existing_order,
                           SurveyStatus=SurveyStatus, SurveyFlag=SurveyFlag,
                           surveyors=User.query.filter(
                               User.tenant_id == current_user.tenant_id,
                               User.is_active.is_(True),
                               User.role == UserRole.ADMIN,
                           ).order_by(User.full_name).all())
@survey_bp.route('/surveys/<int:survey_id>/reschedule', methods=['POST'])
@login_required
def reschedule(survey_id):
    try:
        survey_service.reschedule(
            current_user.tenant_id, survey_id,
            scheduled_date=_parse_date(request.form.get('scheduled_date')),
            notes=request.form.get('notes') or None,
        )
        flash('Survey rescheduled.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))


@survey_bp.route('/surveys/<int:survey_id>/openings', methods=['POST'])
@login_required
def add_opening(survey_id):
    try:
        opening = survey_service.add_opening(
            tenant_id=current_user.tenant_id,
            survey_id=survey_id,
            opening_label=request.form.get('opening_label'),
            location_room=request.form.get('location_room') or None,
            measured_width_mm=request.form.get('measured_width_mm', type=int),
            measured_height_mm=request.form.get('measured_height_mm', type=int),
            wall_thickness_mm=request.form.get('wall_thickness_mm', type=int),
            sill_height_mm=request.form.get('sill_height_mm', type=int),
            site_condition_notes=request.form.get('site_condition_notes') or None,
            site_issue_flags=_parse_flags(request.form.get('site_issue_flags')),
            measured_depth_mm=request.form.get('measured_depth_mm', type=int),
            measured_by=current_user.full_name,
        )
        photos = _save_site_photos(request.files.getlist('photos'))
        if photos:
            survey_service.add_opening_photos(current_user.tenant_id, opening.id, photos)
        flash('Opening added.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))

@survey_bp.route('/surveys/<int:survey_id>/openings/<int:opening_id>/edit', methods=['POST'])
@login_required
def edit_opening(survey_id, opening_id):
    try:
        survey_service.update_opening(
            current_user.tenant_id, opening_id,
            location_room=request.form.get('location_room') or None,
            measured_width_mm=request.form.get('measured_width_mm', type=int),
            measured_height_mm=request.form.get('measured_height_mm', type=int),
            measured_depth_mm=request.form.get('measured_depth_mm', type=int),
            wall_thickness_mm=request.form.get('wall_thickness_mm', type=int),
            sill_height_mm=request.form.get('sill_height_mm', type=int),
            site_condition_notes=request.form.get('site_condition_notes') or None,
            measured_by=current_user.full_name,
        )
        flash('Opening updated.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))


@survey_bp.route('/surveys/<int:survey_id>/measurements', methods=['POST'])
@login_required
def save_measurements(survey_id):
    names = ('measured_width_mm', 'measured_height_mm', 'measured_depth_mm',
             'wall_thickness_mm', 'sill_height_mm')
    values = {
        opening_id: {
            name: request.form.get(f'o{opening_id}_{name}', type=int)
            for name in names if f'o{opening_id}_{name}' in request.form
        }
        for opening_id in request.form.getlist('opening_id', type=int)
    }
    try:
        count = survey_service.save_measurements(
            current_user.tenant_id, survey_id, values, measured_by=current_user.full_name)
        flash(f'Measurements saved for {count} opening(s).' if count else 'No changes to save.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))

@survey_bp.route('/surveys/<int:survey_id>/openings/<int:opening_id>/photos', methods=['POST'])
@login_required
def upload_opening_photos(survey_id, opening_id):
    try:
        photos = _save_site_photos(request.files.getlist('photos'))
        if not photos:
            flash('Select at least one JPG, PNG or WEBP photo.', 'error')
        else:
            survey_service.add_opening_photos(current_user.tenant_id, opening_id, photos)
            flash(f'{len(photos)} photo(s) uploaded.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))


@survey_bp.route('/surveys/<int:survey_id>/details', methods=['POST'])
@login_required
def save_details(survey_id):
    try:
        survey_service.save_survey_details(
            current_user.tenant_id, survey_id,
            site_constraints=_optional_text('site_constraints'),
            structural_notes=_optional_text('structural_notes'),
            installation_notes=_optional_text('installation_notes'),
        )
        flash('Survey details saved.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))


@survey_bp.route('/surveys/<int:survey_id>/openings/<int:opening_id>/delete', methods=['POST'])
@login_required
def delete_opening(survey_id, opening_id):
    try:
        survey_service.delete_opening(current_user.tenant_id, opening_id)
        flash('Opening removed.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))


@survey_bp.route('/surveys/<int:survey_id>/accept-issues', methods=['POST'])
@login_required
def accept_issues(survey_id):
    try:
        survey_service.accept_issues(
            current_user.tenant_id, survey_id,
            accepted_by=current_user.id,
            accepted_name=current_user.full_name,
        )
        flash('Site issues accepted by customer.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))


@survey_bp.route('/surveys/<int:survey_id>/apply-dimensions', methods=['POST'])
@login_required
def apply_dimensions(survey_id):
    try:
        count = survey_service.apply_surveyed_dimensions(current_user.tenant_id, survey_id)
        flash(f'Surveyed sizes applied to {count} unit(s) and the draft quote repriced. '
              'Review it before sending.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))

@survey_bp.route('/surveys/<int:survey_id>/assign', methods=['POST'])
@login_required
def assign(survey_id):
    try:
        survey_service.assign_and_schedule(
            current_user.tenant_id, survey_id,
            surveyor_name=request.form.get('surveyor_name') or None,
            surveyor_user_id=request.form.get('surveyor_user_id', type=int),
            scheduled_date=_parse_date(request.form.get('scheduled_date')),
            notes=request.form.get('notes') or None,
        )
        flash('Surveyor assigned and visit scheduled.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))


@survey_bp.route('/surveys/<int:survey_id>/complete', methods=['POST'])
@login_required
def complete(survey_id):
    try:
        survey_service.complete_survey(
            current_user.tenant_id, survey_id,
            flag=request.form.get('flag') or None,
            adjustment_notes=request.form.get('adjustment_notes') or None,
            site_constraints=_optional_text('site_constraints'),
            structural_notes=_optional_text('structural_notes'),
            installation_notes=_optional_text('installation_notes'),
            signature=request.form.get('surveyor_signature') or None,
        )
        flash('Survey report submitted for Admin review.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))


@survey_bp.route('/surveys/<int:survey_id>/approve', methods=['POST'])
@login_required
def approve(survey_id):
    try:
        survey = survey_service.approve_survey(
            current_user.tenant_id, survey_id,
            price_adjustment_note=request.form.get('price_adjustment_note') or None,
            created_by=current_user.id,
        )
        if survey.order_error:
            flash(f'Survey approved, but the Sales Order was not created: {survey.order_error}', 'error')
        else:
            flash('Survey approved. The Sales Order is created automatically for a No Change survey; '
                  'for a Minor Change create it from this page.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))


@survey_bp.route('/surveys/<int:survey_id>/requote', methods=['POST'])
@login_required
def requote(survey_id):
    try:
        survey = survey_service.request_requote(current_user.tenant_id, survey_id)
        flash('Job returned to Quote. Revise the quotation and send it for customer approval.', 'success')
        if survey.project_id:
            return redirect(url_for('projects.detail', project_id=survey.project_id))
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('survey.detail', survey_id=survey_id))

@survey_bp.route('/surveys/<int:survey_id>/print')
@login_required
def print_form(survey_id):
    survey = survey_service.get_survey(current_user.tenant_id, survey_id)
    if not survey:
        flash('Survey not found.', 'error')
        return redirect(url_for('leads.index'))
    lead = lead_service.get_lead(current_user.tenant_id, survey.lead_id)
    survey_service.sync_openings_from_quote(current_user.tenant_id, survey_id)
    return render_template('survey_print.html', survey=survey, lead=lead,
                           openings=survey.openings.all())
@survey_bp.route('/surveys/<int:survey_id>/report.pdf')
@login_required
def report_pdf(survey_id):
    from ..services.domain.pdf_survey import build_survey_pdf
    try:
        filename, pdf_bytes = build_survey_pdf(current_user.tenant_id, survey_id)
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('survey.detail', survey_id=survey_id))
    except Exception:
        current_app.logger.exception('Survey report PDF failed for survey %s', survey_id)
        flash('Could not generate the survey report PDF.', 'error')
        return redirect(url_for('survey.detail', survey_id=survey_id))
    return Response(
        pdf_bytes,
        mimetype='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
