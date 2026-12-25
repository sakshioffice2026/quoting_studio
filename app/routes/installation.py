import os
import uuid
from datetime import datetime

from flask import (
       Blueprint, render_template, request, redirect, url_for, flash, current_app, abort,
)
from flask_login import login_required, current_user
from werkzeug.utils import secure_filename

from ..models.installation import Installation, InstallationStatus, TestResult
from ..models.user import User, UserRole
from ..services.domain import installation_service

installation_bp = Blueprint('installation', __name__)

_ALLOWED_HANDOVER_EXT = {'.jpg', '.jpeg', '.png', '.pdf'}


@installation_bp.app_template_global('installation_summary')
def _installation_summary(order_id):
    """Order-level installation progress for use in any template."""
    return installation_service.order_summary(current_user.tenant_id, order_id)

@installation_bp.app_template_global('opening_spec')
def _opening_spec(opening):
    """PRD p.17: full product specification for the installer (no pricing)."""
    if opening is None:
        return []
    from ..services.domain.manufacturing_service import final_dimensions, spec_extras
    extra = spec_extras(opening)
    size = final_dimensions(current_user.tenant_id, opening)
    rows = [
        ('Dimensions W × H × D (mm)', ' × '.join(str(v) for v in size if v)),
        ('Shape', opening.shape),
        ('Material', 'uPVC' if opening.material == 'PVCu' else opening.material),
        ('Colour', opening.frame_colour_name),
        ('Finish', extra['finish']),
        ('Glazing', extra['glazing_type']),
        ('Security / Fire', ' / '.join(
            v for v in (extra['security_rating'], extra['fire_rating']) if v)),
        ('Hardware / Add-ons', extra['add_ons']),
        ('Compliance', extra['compliance_notes']),
    ]
    return [(k, v or '—') for k, v in rows]


def _installer_only():
    return current_user.role == UserRole.INSTALLER


def _installer_may_view(installation):
    return not _installer_only() or installation.assigned_to == current_user.id


@installation_bp.before_request
def _installer_scope_guard():
    if not current_user.is_authenticated or not _installer_only():
        return None
    if request.endpoint in ('installation.create', 'installation.reschedule'):
        abort(403)
    installation_id = (request.view_args or {}).get('installation_id')
    if installation_id is None:
        return None
    installation = Installation.query.filter_by(
        id=installation_id,
        tenant_id=current_user.tenant_id,
    ).first()
    if installation is not None and not _installer_may_view(installation):
        abort(403)
    return None
def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except ValueError:
        return None


def _save_handover(file_storage):
    if not file_storage or not file_storage.filename:
        return None

    ext = os.path.splitext(secure_filename(file_storage.filename))[1].lower()

    if ext not in _ALLOWED_HANDOVER_EXT:
        raise ValueError('Signed handover certificate must be a JPG, PNG or PDF file.')

    folder = os.path.join(current_app.config['UPLOAD_FOLDER'], 'handover')
    os.makedirs(folder, exist_ok=True)

    name = f'{uuid.uuid4().hex}{ext}'
    file_storage.save(os.path.join(folder, name))

    return f'handover/{name}'


# ------------------------------------------------------------------ #
#  GET /installations
# ------------------------------------------------------------------ #
@installation_bp.route('/installations')
@login_required
def index():
    status = request.args.get('status') or None
    installer_only = _installer_only()
    installations = installation_service.list_installations(
        current_user.tenant_id,
        status=status,
        assigned_to=current_user.id if installer_only else None,
    )
    ready_orders = [] if installer_only else installation_service.orders_ready_for_installation(
        current_user.tenant_id
    )

    return render_template(
        'installations.html',
        installations=installations,
        ready_orders=ready_orders,
        installers=[] if installer_only else User.query.filter_by(
            tenant_id=current_user.tenant_id,
            role=UserRole.INSTALLER,
            is_active=True,
        ).order_by(User.full_name).all(),
        status_filter=status,
        InstallationStatus=InstallationStatus,
    )


# ------------------------------------------------------------------ #
#  GET /installations/<id>
# ------------------------------------------------------------------ #
@installation_bp.route('/installations/<int:installation_id>')
@login_required
def detail(installation_id):
    installation = installation_service.get_installation(
        current_user.tenant_id,
        installation_id,
    )

    if not installation or not _installer_may_view(installation):
        flash('Installation not found.', 'error')
        return redirect(url_for('installation.index'))

    return render_template(
       'installation_detail.html',
        installation=installation,
        InstallationStatus=InstallationStatus,
        TestResult=TestResult,
        installers=[] if _installer_only() else User.query.filter_by(
            tenant_id=current_user.tenant_id,
            role=UserRole.INSTALLER,
            is_active=True,
        ).order_by(User.full_name).all(),
    )


# ------------------------------------------------------------------ #
#  GET /installations/<id>/certificate
# ------------------------------------------------------------------ #
@installation_bp.route('/installations/<int:installation_id>/certificate')
@login_required
def certificate(installation_id):
    installation = installation_service.get_installation(
        current_user.tenant_id,
        installation_id,
    )

    if not installation or not _installer_may_view(installation):
        flash('Installation not found.', 'error')
        return redirect(url_for('installation.index'))

    return render_template(
        'installation_certificate.html',
        installation=installation,
    )


# ------------------------------------------------------------------ #
#  GET /installations/<id>/report.pdf
# ------------------------------------------------------------------ #
@installation_bp.route('/installations/<int:installation_id>/report.pdf')
@login_required
def report_pdf(installation_id):
    from ..services.domain.pdf_installation import build_installation_pdf

    installation = installation_service.get_installation(
        current_user.tenant_id,
        installation_id,
    )

    if not installation or not _installer_may_view(installation):
        flash('Installation not found.', 'error')
        return redirect(url_for('installation.index'))

    try:
        filename, pdf_bytes = build_installation_pdf(current_user.tenant_id, installation_id)
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('installation.detail', installation_id=installation_id))
    except Exception:
        current_app.logger.exception('Completion report failed for installation %s', installation_id)
        flash('The report could not be generated.', 'error')
        return redirect(url_for('installation.detail', installation_id=installation_id))

    response = current_app.response_class(pdf_bytes, mimetype='application/pdf')
    response.headers.set('Content-Disposition', 'attachment', filename=filename)
    return response


# ------------------------------------------------------------------ #
#  POST /orders/<id>/installations/create
# ------------------------------------------------------------------ #
@installation_bp.route(
    '/orders/<int:order_id>/installations/create',
    methods=['POST'],
)
@login_required
def create(order_id):
    opening_ids = [
        int(x)
        for x in request.form.getlist('opening_ids')
        if x.isdigit()
    ]

    try:
        installation = installation_service.create_installation(
            tenant_id=current_user.tenant_id,
            order_id=order_id,
            created_by=current_user.id,
            opening_ids=opening_ids or None,
            scheduled_date=_parse_date(
                request.form.get('scheduled_date')
            ),
            team_lead_name=(
                request.form.get('team_lead_name') or ''
            ).strip() or None,
            installer_user_id=(
                int(request.form['installer_user_id'])
                if (request.form.get('installer_user_id') or '').isdigit()
                else None
            ),
            installer_name=(
                request.form.get('installer_name') or ''
            ).strip() or None,
            installation_address=(
                request.form.get('installation_address') or None
            ),
            site_contact_name=(
                request.form.get('site_contact_name') or None
            ),
            site_contact_phone=(
                request.form.get('site_contact_phone') or None
            ),
        )

        flash(
            f'Installation {installation.install_number} scheduled.',
            'success',
        )

        return redirect(
            url_for(
                'installation.detail',
                installation_id=installation.id,
            )
        )

    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('installation.index'))


# ------------------------------------------------------------------ #
#  POST /installations/<id>/reschedule
# ------------------------------------------------------------------ #
@installation_bp.route(
    '/installations/<int:installation_id>/reschedule',
    methods=['POST'],
)
@login_required
def reschedule(installation_id):
    try:
        installation = installation_service.reschedule_installation(
            tenant_id=current_user.tenant_id,
            installation_id=installation_id,
            scheduled_date=_parse_date(
                request.form.get('scheduled_date')
            ),
            team_lead_name=(
                request.form.get('team_lead_name') or ''
            ).strip() or None,
            installer_user_id=(
                None if _installer_only()
                else request.form.get('installer_user_id', type=int)
            ),
        )

        flash(
            f'Installation {installation.install_number} scheduled.',
            'success',
        )

    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')

    return redirect(
        url_for(
            'installation.detail',
            installation_id=installation_id,
        )
    )


# ------------------------------------------------------------------ #
#  POST /installations/<id>/start
# ------------------------------------------------------------------ #
@installation_bp.route(
    '/installations/<int:installation_id>/start',
    methods=['POST'],
)
@login_required
def start(installation_id):
    try:
        installation = installation_service.start_installation(
            tenant_id=current_user.tenant_id,
            installation_id=installation_id,
            team_lead_name=(
                request.form.get('team_lead_name') or ''
            ).strip() or None,
        )

        flash(
            f'Installation {installation.install_number} started.',
            'success',
        )

    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')

    return redirect(
        url_for(
            'installation.detail',
            installation_id=installation_id,
        )
    )


# ------------------------------------------------------------------ #
#  POST /installations/<id>/items/<item_id>/record
# ------------------------------------------------------------------ #
@installation_bp.route(
    '/installations/<int:installation_id>/items/<int:item_id>/record',
    methods=['POST'],
)
@login_required
def record_item(installation_id, item_id):
    try:
        installation = installation_service.record_opening(
            tenant_id=current_user.tenant_id,
            installation_id=installation_id,
            item_id=item_id,
            installed_by=(
                request.form.get('installed_by') or ''
            ).strip(),
            result=request.form.get('functional_test_result') or '',
            fitted=request.form.get('fitted') == 'on',
            hardware_adjusted=request.form.get('hardware_adjusted') == 'on',
            joints_sealed=request.form.get('joints_sealed') == 'on',
            site_cleaned=request.form.get('site_cleaned') == 'on',
            snag_list=(
                request.form.get('snag_list') or ''
            ).strip() or None,
        )

        if installation.status == InstallationStatus.SNAG:
            flash(
                'Opening recorded — installation has open snags.',
                'warning',
            )
        else:
            flash('Opening recorded.', 'success')

    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')

    return redirect(
        url_for(
            'installation.detail',
            installation_id=installation_id,
        )
    )


# ------------------------------------------------------------------ #
#  POST /installations/<id>/items/<item_id>/resolve
# ------------------------------------------------------------------ #
@installation_bp.route(
    '/installations/<int:installation_id>/items/<int:item_id>/resolve',
    methods=['POST'],
)
@login_required
def resolve_item(installation_id, item_id):
    try:
        installation_service.resolve_snag(
            current_user.tenant_id,
            installation_id,
            item_id,
            resolution_notes=request.form.get('resolution_notes') or None,
        )

        flash(
            'Snag marked as resolved — re-test the opening.',
            'success',
        )

    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')

    return redirect(
        url_for(
            'installation.detail',
            installation_id=installation_id,
        )
    )


# ------------------------------------------------------------------ #
#  POST /installations/<id>/resolve-all
# ------------------------------------------------------------------ #
@installation_bp.route(
    '/installations/<int:installation_id>/resolve-all',
    methods=['POST'],
)
@login_required
def resolve_all(installation_id):
    try:
        installation = installation_service.resolve_all_snags(
            current_user.tenant_id,
            installation_id,
            resolution_notes=request.form.get('resolution_notes') or None,
        )

        flash(
            f'All snags resolved on {installation.install_number} — re-test the openings.',
            'success',
        )

    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')

    return redirect(
        url_for(
            'installation.detail',
            installation_id=installation_id,
        )
    )

# ------------------------------------------------------------------ #
#  POST /installations/<id>/photos   (before / after site photos)
# ------------------------------------------------------------------ #
_ALLOWED_PHOTO_EXT = {'.jpg', '.jpeg', '.png', '.webp'}


@installation_bp.route(
    '/installations/<int:installation_id>/photos',
    methods=['POST'],
)
@login_required
def upload_photos(installation_id):
    kind = (request.form.get('kind') or '').strip().lower()
    try:
        saved = []
        folder = os.path.join(
            current_app.config['UPLOAD_FOLDER'],
            'installation_photos', str(installation_id),
        )
        for f in request.files.getlist('photos')[:10]:
            if not f or not f.filename:
                continue
            ext = os.path.splitext(secure_filename(f.filename))[1].lower()
            if ext not in _ALLOWED_PHOTO_EXT:
                raise ValueError('Photos must be JPG, PNG or WEBP files.')
            os.makedirs(folder, exist_ok=True)
            name = f'{uuid.uuid4().hex}{ext}'
            f.save(os.path.join(folder, name))
            saved.append(f'installation_photos/{installation_id}/{name}')
        if not saved:
            raise ValueError('Select at least one photo to upload.')
        installation_service.add_photos(
            current_user.tenant_id, installation_id, kind, saved,
        )
        flash(f'{len(saved)} {kind} photo(s) uploaded.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')

    return redirect(url_for('installation.detail', installation_id=installation_id))


# ------------------------------------------------------------------ #
#  GET /installations/<id>/photos/<filename>
# ------------------------------------------------------------------ #
@installation_bp.route('/installations/<int:installation_id>/photos/<path:filename>')
@login_required
def photo_file(installation_id, filename):
    from flask import send_from_directory

    installation = installation_service.get_installation(
        current_user.tenant_id, installation_id,
    )
    if not installation or not _installer_may_view(installation):
        abort(404)
    stored = f'installation_photos/{installation_id}/{filename}'
    if stored not in (list(installation.photos_before_list)
                      + list(installation.photos_after_list)):
        abort(404)
    folder = os.path.join(
        current_app.config['UPLOAD_FOLDER'],
        'installation_photos', str(installation_id),
    )
    return send_from_directory(folder, filename)


# ------------------------------------------------------------------ #
#  POST /installations/<id>/notes   (installer site notes)
# ------------------------------------------------------------------ #
@installation_bp.route(
    '/installations/<int:installation_id>/notes',
    methods=['POST'],
)
@login_required
def save_notes(installation_id):
    try:
        installation_service.save_installer_notes(
            current_user.tenant_id,
            installation_id,
            request.form.get('installer_notes'),
        )
        flash('Site notes saved.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')

    return redirect(url_for('installation.detail', installation_id=installation_id))


# ------------------------------------------------------------------ #
#  POST /installations/<id>/signoff-otp
# ------------------------------------------------------------------ #
@installation_bp.route(
    '/installations/<int:installation_id>/signoff-otp',
    methods=['POST'],
)
@login_required
def signoff_otp(installation_id):
    try:
        email, delivered, code = installation_service.request_signoff_otp(
            current_user.tenant_id,
            installation_id,
        )
        if delivered:
            flash(f'Sign-off OTP sent to {email}.', 'success')
        elif current_user.role == UserRole.ADMIN:
            current_app.logger.warning(
                'Manual sign-off OTP shown to admin %s for installation %s',
                current_user.id, installation_id,
            )
            flash(
                f'OTP was not emailed. Give this code to the customer by phone: {code}',
                'warning',
            )
        else:
            flash(
                'OTP was not emailed. Ask your Admin to click "Send OTP to customer" '
                'and give the code to the customer.',
                'warning',
            )
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    except Exception:
        flash('Could not send the OTP email. Check email settings and try again.', 'error')

    return redirect(
        url_for(
            'installation.detail',
            installation_id=installation_id,
        )
    )
# ------------------------------------------------------------------ #
#  POST /installations/<id>/signoff
# ------------------------------------------------------------------ #
@installation_bp.route(
    '/installations/<int:installation_id>/signoff',
    methods=['POST'],
)
@login_required
def signoff(installation_id):
    _inst = Installation.query.filter_by(
        id=installation_id,
        tenant_id=current_user.tenant_id,
    ).first()

    _customer = (
        _inst.order.project.customer_name
        if _inst is not None
        and _inst.order is not None
        and _inst.order.project is not None
        else None
    )

    try:
        file_path = _save_handover(
            request.files.get('handover_file')
        )

        installation = installation_service.sign_off(
            tenant_id=current_user.tenant_id,
            installation_id=installation_id,
            signed_by=(
                _customer
                or (request.form.get('signed_by') or '').strip()
            ),
            handover_notes=request.form.get('handover_notes') or None,
            handover_file_path=file_path,
            otp_code=(request.form.get('otp_code') or '').strip() or None,
            skip_otp=request.form.get('skip_otp') == '1',
        )

        flash(
            f'Installation {installation.install_number} signed off and handed over.',
            'success',
        )

    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')

    return redirect(
        url_for(
            'installation.detail',
            installation_id=installation_id,
        )
    )