import os
import io
import json
import mimetypes
from flask import (Blueprint, render_template, request, redirect, url_for, jsonify,
                    flash, send_file, current_app, abort)
from flask_login import login_required, current_user

from ..extensions import db
from ..models import Project
from ..models.quotation import QuotationStatus
from ..models.amc import AmcTier
from ..services import project_file_service
from ..services.domain import (quotation_service, master_sections_service,
                               quotation_attachment_service)
from ..services.domain.pdf_quotation import generate_quotation_pdf

quotation_bp = Blueprint('quotation', __name__)


# ------------------------------------------------------------------ #
#  GET /quotations  — list all quotations for tenant
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations')
@login_required
def index():
    status = request.args.get('status') or None
    quotation_service.expire_overdue(current_user.tenant_id)
    quotations = quotation_service.list_quotations(current_user.tenant_id, status=status)
    return render_template(
        'quotations.html',
        quotations=quotations,
        status_filter=status,
        QuotationStatus=QuotationStatus,
    )


# ------------------------------------------------------------------ #
#  GET /quotations/<id>  — detail view
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>')
@login_required
def detail(quotation_id):
    q = quotation_service.get_quotation(current_user.tenant_id, quotation_id)
    if not q:
        flash('Quotation not found.', 'error')
        return redirect(url_for('quotation.index'))
    if q.is_expired and q.status == QuotationStatus.SENT:
        quotation_service.expire_overdue(current_user.tenant_id)
        q = quotation_service.get_quotation(current_user.tenant_id, quotation_id)
    return render_template(
        'quotation_detail.html',
        quotation=q,
        QuotationStatus=QuotationStatus,
        master_sections=master_sections_service.form_rows(current_user.tenant_id, q.id),
        master_has_override=master_sections_service.has_override(current_user.tenant_id, q.id),
        margin=quotation_service.margin_summary(q) if current_user.is_admin else None,
    )


# ------------------------------------------------------------------ #
#  POST /quotations/<id>/master-sections  — choose Master Quotation sections
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/master-sections', methods=['POST'])
@login_required
def save_master_sections(quotation_id):
    selected = request.form.getlist('sections')
    action = request.form.get('action') or 'quotation'
    try:
        if action == 'reset':
            master_sections_service.reset_quotation(current_user.tenant_id, quotation_id)
            flash('Master Quotation now follows the default template.', 'success')
        elif action == 'default':
            master_sections_service.save_tenant_default(
                current_user.tenant_id, selected, current_user.id)
            master_sections_service.reset_quotation(current_user.tenant_id, quotation_id)
            flash('Saved as the default template for all quotations.', 'success')
        else:
            master_sections_service.save_for_quotation(
                current_user.tenant_id, quotation_id, selected, current_user.id)
            flash('Master Quotation sections saved for this quotation.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('quotation.detail', quotation_id=quotation_id))


# ------------------------------------------------------------------ #
#  POST /projects/<id>/quotations/generate
# ------------------------------------------------------------------ #
@quotation_bp.route('/projects/<int:project_id>/quotations/generate', methods=['POST'])
@login_required
def generate(project_id):
    discount_pct           = request.form.get('discount_pct',           type=float, default=0.0)
    validity_days          = request.form.get('validity_days',           type=int,   default=30)
    payment_terms_template = request.form.get('payment_terms_template') or None

    installation_charge = request.form.get('installation_charge', type=float, default=0.0)
    transport_charge    = request.form.get('transport_charge',    type=float, default=0.0)

    other_labels  = request.form.getlist('other_charge_label[]')
    other_amounts = request.form.getlist('other_charge_amount[]')
    other_charges = [
        {'label': label.strip(), 'amount': float(amount)}
        for label, amount in zip(other_labels, other_amounts)
        if label.strip() and amount
    ]

    amc_offered   = request.form.get('amc_offered') in ('1', 'true', 'on', 'yes')
    amc_offer_tier = request.form.get('amc_offer_tier') or None
    amc_price     = request.form.get('amc_price', type=float, default=0.0)
    if amc_offered and amc_offer_tier not in AmcTier.ALL:
        flash('AMC tier must be Basic, Standard or Premium.', 'error')
        return redirect(url_for('projects.detail', project_id=project_id))

    warranty_months     = request.form.get('warranty_months', type=int, default=12)
    warranty_terms_text = request.form.get('warranty_terms_text') or None

    try:
        q = quotation_service.create_quotation(
            tenant_id              = current_user.tenant_id,
            project_id             = project_id,
            prepared_by            = current_user.id,
            discount_pct           = discount_pct,
            validity_days          = validity_days,
            payment_terms_template = payment_terms_template,
            installation_charge    = installation_charge,
            transport_charge       = transport_charge,
            other_charges          = other_charges,
            amc_offered             = amc_offered,
            amc_offer_tier         = amc_offer_tier,
            amc_price              = amc_price,
            warranty_months        = warranty_months,
            warranty_terms_text    = warranty_terms_text,
        )
        if q.status == QuotationStatus.PENDING_DISCOUNT_APPROVAL:
            flash(
                f'Quotation {q.quotation_number} created — '
                f'discount >{int(discount_pct)}% requires manager approval before sending.',
                'warning',
            )
        else:
            flash(f'Quotation {q.quotation_number} (v{q.quotation_version}) created.', 'success')
        if not q.line_items:
            flash('No windows or doors on this project yet — add products to the quotation.', 'warning')
            return redirect(url_for('quotation_flow.builder', quotation_id=q.id))
        return redirect(url_for('quotation.detail', quotation_id=q.id))
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('projects.detail', project_id=project_id))


# ------------------------------------------------------------------ #
#  POST /quotations/<id>/approve-discount
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/approve-discount', methods=['POST'])
@login_required
def approve_discount(quotation_id):
    try:
        q = quotation_service.approve_discount(
            current_user.tenant_id, quotation_id, current_user.id
        )
        flash(f'Discount approved — {q.quotation_number} is now ready to send.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('quotation.detail', quotation_id=quotation_id))


# ------------------------------------------------------------------ #
#  POST /quotations/<id>/send
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/send', methods=['POST'])
@login_required
def send_to_customer(quotation_id):
    try:
        q = quotation_service.send_to_customer(
            current_user.tenant_id, quotation_id, current_user.id
        )
        valid_until = q.validity_date.strftime('%Y-%m-%d') if q.validity_date else 'N/A'
        if getattr(q, 'email_delivered', False):
            flash(
                f'Quotation {q.quotation_number} sent to customer — valid until {valid_until}.',
                'success',
            )
        else:
            flash(
                f'Quotation {q.quotation_number} marked as Sent, but no email was delivered. '
                f'Use "Copy to Send Customer" to share it. Valid until {valid_until}.',
                'warning',
            )
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('quotation.detail', quotation_id=quotation_id))


# ------------------------------------------------------------------ #
#  POST /quotations/<id>/negotiation
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/negotiation', methods=['POST'])
@login_required
def mark_negotiation(quotation_id):
    notes = request.form.get('notes') or None
    try:
        quotation_service.mark_negotiation(current_user.tenant_id, quotation_id, notes=notes)
        flash('Quotation moved to negotiation.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('quotation.detail', quotation_id=quotation_id))


# ------------------------------------------------------------------ #
#  POST /quotations/<id>/accept
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/accept', methods=['POST'])
@login_required
def accept(quotation_id):
    acceptance_method = request.form.get('acceptance_method', 'email')
    try:
        q = quotation_service.accept_quotation(
            tenant_id         = current_user.tenant_id,
            quotation_id      = quotation_id,
            acceptance_method = acceptance_method,
        )
        flash(f'Quotation {q.quotation_number} accepted — proceed to Survey.', 'success')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))


# ------------------------------------------------------------------ #
#  GET /quotations/<id>/pdf
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/pdf')
@login_required
def download_pdf(quotation_id):
    q = quotation_service.get_quotation(current_user.tenant_id, quotation_id)
    if not q:
        abort(404)

    if q.pdf_path:
        full_path = os.path.join(current_app.config['UPLOAD_FOLDER'], q.pdf_path)
        if os.path.exists(full_path):
            return send_file(
                full_path,
                mimetype='application/pdf',
                as_attachment=True,
                download_name=f'{q.quotation_number}.pdf',
            )

    try:
        pdf_bytes = generate_quotation_pdf(
            quotation = q,
            project   = q.project,
            tenant    = current_user.tenant,
        )

        pdf_dir  = os.path.join(current_app.config['UPLOAD_FOLDER'], 'pdfs')
        os.makedirs(pdf_dir, exist_ok=True)
        pdf_filename = f'quotation-{q.id}-{q.quotation_number}.pdf'
        full_path    = os.path.join(pdf_dir, pdf_filename)
        with open(full_path, 'wb') as f:
            f.write(pdf_bytes)
        q.pdf_path = f'pdfs/{pdf_filename}'
        from ..extensions import db
        db.session.commit()

        return send_file(
            io.BytesIO(pdf_bytes),
            mimetype='application/pdf',
            as_attachment=True,
            download_name=f'{q.quotation_number}.pdf',
        )
    except Exception as exc:
        current_app.logger.exception('download_pdf error quotation=%d: %s', quotation_id, exc)
        flash('PDF generation failed. Please try again.', 'error')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))


# ------------------------------------------------------------------ #
#  POST /quotations/<id>/lost
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/lost', methods=['POST'])
@login_required
def mark_lost(quotation_id):
    lost_reason = request.form.get('lost_reason', '').strip()
    if not lost_reason:
        flash('A lost reason is required.', 'error')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))
    try:
        q = quotation_service.mark_lost(
            current_user.tenant_id, quotation_id, lost_reason
        )
        flash(f'Quotation {q.quotation_number} marked as lost.', 'warning')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('quotation.detail', quotation_id=quotation_id))

# ------------------------------------------------------------------ #
#  POST /quotations/<id>/requote  (Accepted -> new Draft version)
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/requote', methods=['POST'])
@login_required
def requote(quotation_id):
    back = redirect(url_for('quotation.detail', quotation_id=quotation_id))
    if not current_user.is_admin:
        flash('Only an Admin can requote.', 'error')
        return back
    q = quotation_service.get_quotation(current_user.tenant_id, quotation_id)
    if not q:
        flash('Quotation not found.', 'error')
        return redirect(url_for('quotation.index'))
    if q.active_order:
        flash('A sales order already exists for this quotation, so it cannot be requoted.', 'error')
        return back
    notes = (request.form.get('notes') or '').strip() or None
    try:
        new = quotation_service.reopen_for_requote(current_user.tenant_id, quotation_id, notes)
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return back
    flash(f'Quotation {new.quotation_number} created as v{new.quotation_version} (Draft).', 'success')
    return redirect(url_for('quotation.detail', quotation_id=new.id))
# ------------------------------------------------------------------ #
#  POST /quotations/<id>/reissue  (Expired -> Draft, new version)
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/reissue', methods=['POST'])
@login_required
def reissue(quotation_id):
    notes = request.form.get('notes') or None
    try:
        q = quotation_service.reissue_expired(
            current_user.tenant_id, quotation_id, notes=notes
        )
        flash(f'Quotation {q.quotation_number} re-issued as v{q.quotation_version} (Draft).', 'success')
        return redirect(url_for('quotation.detail', quotation_id=q.id))
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('quotation.detail', quotation_id=quotation_id))

# ------------------------------------------------------------------ #
#  POST /quotations/<id>/edit
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/edit', methods=['POST'])
@login_required
def edit(quotation_id):
    other_labels  = request.form.getlist('other_charge_label[]')
    other_amounts = request.form.getlist('other_charge_amount[]')
    other_charges = []
    try:
        for label, amount in zip(other_labels, other_amounts):
            if label.strip() and amount.strip():
                other_charges.append({'label': label.strip(), 'amount': float(amount)})
    except ValueError:
        flash('Other charge amounts must be numbers.', 'error')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))

    amc_offered    = request.form.get('amc_offered') in ('1', 'true', 'on', 'yes')
    amc_offer_tier = request.form.get('amc_offer_tier') or None
    if amc_offered and amc_offer_tier not in AmcTier.ALL:
        flash('AMC tier must be Basic, Standard or Premium.', 'error')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))

    try:
        q = quotation_service.update_quotation(
            tenant_id              = current_user.tenant_id,
            quotation_id           = quotation_id,
            discount_pct           = request.form.get('discount_pct',        type=float, default=0.0),
            validity_days          = request.form.get('validity_days',       type=int,   default=30),
            payment_terms_template = request.form.get('payment_terms_template') or None,
            installation_charge    = request.form.get('installation_charge', type=float, default=0.0),
            transport_charge       = request.form.get('transport_charge',    type=float, default=0.0),
            other_charges          = other_charges,
            amc_offered            = amc_offered,
            amc_offer_tier         = amc_offer_tier,
            amc_price              = request.form.get('amc_price',           type=float, default=0.0),
            warranty_months        = request.form.get('warranty_months',     type=int,   default=12),
            warranty_terms_text    = request.form.get('warranty_terms_text') or None,
        )
        if q.status == QuotationStatus.PENDING_DISCOUNT_APPROVAL:
            flash(
                f'Quotation {q.quotation_number} updated — discount requires manager approval before sending.',
                'warning',
            )
        else:
            flash(f'Quotation {q.quotation_number} updated.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('quotation.detail', quotation_id=quotation_id))


# ------------------------------------------------------------------ #
#  POST /quotations/<id>/delete
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/delete', methods=['POST'])
@login_required
def delete(quotation_id):
    try:
        number = quotation_service.delete_quotation(current_user.tenant_id, quotation_id)
        flash(f'Quotation {number} deleted.', 'success')
        return redirect(url_for('quotation.index'))
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))


# ================================================================== #
#  MERGE DRAFT QUOTATIONS
# ================================================================== #
def _merge_int_list(raw):
    out = []
    for part in (raw or '').split(','):
        part = part.strip()
        if part.isdigit():
            out.append(int(part))
    return out


@quotation_bp.route('/quotations/merge/candidates')
@login_required
def merge_candidates():
    rows = quotation_service.list_merge_candidates(
        current_user.tenant_id,
        term=(request.args.get('q') or '').strip() or None,
        customer_id=request.args.get('customer_id', type=int),
        include_ids=_merge_int_list(request.args.get('include')),
        exclude_ids=_merge_int_list(request.args.get('exclude')),
    )
    return jsonify(rows)


@quotation_bp.route('/quotations/merge/suggest/<int:quotation_id>')
@login_required
def merge_suggest(quotation_id):
    return jsonify(quotation_service.suggest_merge_for(current_user.tenant_id, quotation_id))


@quotation_bp.route('/quotations/merge/preview', methods=['POST'])
@login_required
def merge_preview():
    data = request.get_json(silent=True) or {}
    try:
        result = quotation_service.preview_merge(
            current_user.tenant_id,
            data.get('ids') or [],
            dedupe=bool(data.get('dedupe', True)),
            target_id=data.get('target_id') or None,
        )
    except LookupError as exc:
        return jsonify({'error': str(exc)}), 404
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify(result)


@quotation_bp.route('/quotations/merge/run', methods=['POST'])
@login_required
def merge_run():
    data = request.get_json(silent=True) or {}
    try:
        q = quotation_service.merge_quotations(
            tenant_id=current_user.tenant_id,
            user_id=current_user.id,
            ids=data.get('ids') or [],
            target_id=data.get('target_id') or None,
            dedupe=bool(data.get('dedupe', True)),
            source_action=data.get('source_action') or quotation_service.MERGE_ARCHIVE,
        )
    except LookupError as exc:
        return jsonify({'error': str(exc)}), 404
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    return jsonify({
        'id':               q.id,
        'quotation_number': q.quotation_number,
        'status':           q.status,
        'url':              url_for('quotation.detail', quotation_id=q.id),
    })


# ================================================================== #
#  QUOTATION ATTACHMENTS
# ================================================================== #
def _can_edit_attachments() -> bool:
    return current_user.is_admin


def _attachment_quotation(quotation_id):
    q = quotation_service.get_quotation(current_user.tenant_id, quotation_id)
    if not q:
        raise LookupError('Quotation not found')
    return q


def _attachment_payload() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _attachment_dict(a) -> dict:
    return {
        'id':              a.id,
        'project_file_id': a.project_file_id,
        'name':            a.name,
        'ext':             a.ext,
        'filename':        f'{a.name}.{a.ext}',
        'category':        a.category,
        'mode':            a.mode,
        'caption':         a.caption,
        'sort_order':      a.sort_order,
        'size_bytes':      a.size_bytes,
        'is_image':        a.is_image,
        'preview_url':     url_for('quotation.attachment_preview',
                                   quotation_id=a.quotation_id, attachment_id=a.id),
    }


def _attachment_state(q) -> dict:
    items = quotation_attachment_service.list_attachments(current_user.tenant_id, q.id)
    attached = {a.project_file_id: a.id for a in items}
    editable = bool(q.is_editable and _can_edit_attachments())

    files = []
    if editable:
        files = quotation_attachment_service.attachable_files(current_user.tenant_id, q.project_id)
        for f in files:
            f['attached'] = f['id'] in attached
            f['attachment_id'] = attached.get(f['id'])
            f['preview_url'] = url_for('quotation.attachment_file_preview',
                                       quotation_id=q.id, file_id=f['id'])

    return {
        'editable':    editable,
        'max':         quotation_attachment_service.MAX_ATTACHMENTS,
        'attachments': [_attachment_dict(a) for a in items],
        'files':       files,
    }


def _attachment_change(quotation_id, action):
    """Run one change with the shared role / ownership / status checks."""
    if not _can_edit_attachments():
        return jsonify({'error': 'You do not have permission to change attachments.'}), 403
    try:
        q = _attachment_quotation(quotation_id)
        if not q.is_editable:
            return jsonify({'error': 'Attachments can only be changed while the quotation is a draft. '
                                     'Create a new version to change it.'}), 409
        action(q)
        return jsonify(_attachment_state(q))
    except LookupError as exc:
        return jsonify({'error': str(exc)}), 404
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception('attachment change failed quotation=%s', quotation_id)
        return jsonify({'error': 'Could not update the attachments. Please try again.'}), 500


def _send_attachment_file(path, ext, filename):
    if not path or not os.path.isfile(path):
        abort(404)
    mime = mimetypes.guess_type(f'x.{ext}')[0] or 'application/octet-stream'
    return send_file(path, mimetype=mime, as_attachment=False, download_name=filename)


@quotation_bp.route('/quotations/<int:quotation_id>/attachments')
@login_required
def attachments_list(quotation_id):
    try:
        return jsonify(_attachment_state(_attachment_quotation(quotation_id)))
    except LookupError as exc:
        return jsonify({'error': str(exc)}), 404


@quotation_bp.route('/quotations/<int:quotation_id>/attachments/add', methods=['POST'])
@login_required
def attachment_add(quotation_id):
    def action(q):
        data = _attachment_payload()
        try:
            file_id = int(data.get('project_file_id'))
        except (TypeError, ValueError):
            raise ValueError('Select a file to attach.')
        quotation_attachment_service.attach(
            current_user.tenant_id, q.id, file_id,
            user_id=current_user.id, caption=str(data.get('caption') or ''))
    return _attachment_change(quotation_id, action)


@quotation_bp.route('/quotations/<int:quotation_id>/attachments/<int:attachment_id>/remove',
                    methods=['POST'])
@login_required
def attachment_remove(quotation_id, attachment_id):
    def action(q):
        quotation_attachment_service.remove(current_user.tenant_id, q.id, attachment_id)
    return _attachment_change(quotation_id, action)


@quotation_bp.route('/quotations/<int:quotation_id>/attachments/reorder', methods=['POST'])
@login_required
def attachment_reorder(quotation_id):
    def action(q):
        ids = _attachment_payload().get('ids')
        if not isinstance(ids, list):
            raise ValueError('A list of attachment ids is required.')
        quotation_attachment_service.reorder(current_user.tenant_id, q.id, ids)
    return _attachment_change(quotation_id, action)


@quotation_bp.route('/quotations/<int:quotation_id>/attachments/<int:attachment_id>/caption',
                    methods=['POST'])
@login_required
def attachment_caption(quotation_id, attachment_id):
    def action(q):
        quotation_attachment_service.set_caption(
            current_user.tenant_id, q.id, attachment_id,
            str(_attachment_payload().get('caption') or ''))
    return _attachment_change(quotation_id, action)


@quotation_bp.route('/quotations/<int:quotation_id>/attachments/<int:attachment_id>/preview')
@login_required
def attachment_preview(quotation_id, attachment_id):
    try:
        a = quotation_attachment_service.get_attachment(
            current_user.tenant_id, quotation_id, attachment_id)
    except LookupError:
        abort(404)
    return _send_attachment_file(
        quotation_attachment_service.frozen_abs_path(a), a.ext, f'{a.name}.{a.ext}')


@quotation_bp.route('/quotations/<int:quotation_id>/attachments/files/<int:file_id>/preview')
@login_required
def attachment_file_preview(quotation_id, file_id):
    if not _can_edit_attachments():
        abort(403)
    q = quotation_service.get_quotation(current_user.tenant_id, quotation_id)
    if not q:
        abort(404)
    pf = project_file_service.get_file(current_user.tenant_id, q.project_id, file_id)
    if pf is None or not project_file_service.is_attachable(pf):
        abort(404)
    return _send_attachment_file(
        project_file_service.file_abs_path(pf), pf.ext, f'{pf.name}.{pf.ext}')


# ------------------------------------------------------------------ #
#  POST /quotations/<id>/lines/<index>/override  (PRD F-066)
# ------------------------------------------------------------------ #
@quotation_bp.route('/quotations/<int:quotation_id>/lines/<int:index>/override', methods=['POST'])
@login_required
def override_line(quotation_id, index):
    if not current_user.is_admin:
        flash('Admin access required.', 'error')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))
    try:
        quotation_service.override_line_item(
            tenant_id    = current_user.tenant_id,
            quotation_id = quotation_id,
            index        = index,
            unit_total   = (request.form.get('unit_total') or '').strip(),
            qty          = (request.form.get('qty') or '').strip(),
        )
        flash('Line item updated.', 'success')
    except (ValueError, LookupError) as exc:
        db.session.rollback()
        flash(str(exc), 'error')
    return redirect(url_for('quotation.detail', quotation_id=quotation_id))