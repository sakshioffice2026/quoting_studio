from datetime import timedelta

from flask import (Blueprint, render_template, redirect, url_for,
                   flash, request, session, current_app)
from flask_login import login_user, logout_user, login_required, current_user

from ..models.user import UserRole
from ..services.domain import customer_otp_service
from ..validators import check_email

customer_auth_bp = Blueprint('customer_auth', __name__, url_prefix='/portal')

REMEMBER_DAYS = 30


def _send_code(email: str) -> bool:
    try:
        result = customer_otp_service.request_otp(email)
    except Exception as exc:
        current_app.logger.exception('Customer OTP email failed for %s: %s', email, exc)
        flash('Could not send the code. Please try again.', 'error')
        return False
    if result == 'limit':
        flash('Too many code requests. Please try again later.', 'error')
        return False
    flash('If this email has an account, a login code has been sent.', 'success')
    return True


# ------------------------------------------------------------------ #
#  Login: enter email, receive OTP
# ------------------------------------------------------------------ #
@customer_auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        if current_user.role == UserRole.CUSTOMER:
            return redirect(url_for('customer_auth.home'))
        return redirect(url_for('home.index'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        error = check_email(email, 'Email address', required=True)
        if error:
            flash(error, 'error')
            return render_template('portal/login.html'), 400
        if _send_code(email):
            session['portal_email'] = email
            return redirect(url_for('customer_auth.verify'))

    return render_template('portal/login.html')


# ------------------------------------------------------------------ #
#  Verify: enter OTP
# ------------------------------------------------------------------ #
@customer_auth_bp.route('/verify', methods=['GET', 'POST'])
def verify():
    email = session.get('portal_email')
    if not email:
        return redirect(url_for('customer_auth.login'))

    if request.method == 'POST':
        code = request.form.get('code', '').strip()
        user, status = customer_otp_service.verify_otp(email, code)
        if status == 'ok':
            session.pop('portal_email', None)
            login_user(user, remember=True, duration=timedelta(days=REMEMBER_DAYS))
            current_app.logger.info('Customer login success: %s', email)
            return redirect(url_for('customer_auth.home'))
        if status == 'locked':
            flash('Too many wrong attempts. Please request a new code.', 'error')
        elif status == 'expired':
            flash('This code has expired or was already used. Please request a new code.', 'error')
        else:
            flash('Incorrect code.', 'error')

    return render_template('portal/verify.html', email=email)


# ------------------------------------------------------------------ #
#  Resend OTP
# ------------------------------------------------------------------ #
@customer_auth_bp.route('/resend', methods=['POST'])
def resend():
    email = session.get('portal_email')
    if not email:
        return redirect(url_for('customer_auth.login'))
    _send_code(email)
    return redirect(url_for('customer_auth.verify'))


# ------------------------------------------------------------------ #
#  Logout (clears the 30-day cookie)
# ------------------------------------------------------------------ #
@customer_auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    return redirect(url_for('customer_auth.login'))


# ------------------------------------------------------------------ #
#  Placeholder landing page (portal pages are task 16)
# ------------------------------------------------------------------ #
PORTAL_MILESTONES = [
    'Enquiry Received', 'Configuration', 'Quote Sent', 'Survey Booked',
    'Order Confirmed', 'In Production', 'Installation', 'Completed',
]
_PORTAL_STAGE_KEYS = ['lead', 'config', 'quotation', 'survey',
                      'order', 'manufacturing', 'installation', 'service']


@customer_auth_bp.route('/')
@login_required
def home():
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))

    from ..extensions import db
    from ..models import Lead
    from ..models.customer import Customer
    from .leads import _lead_stages

    email = (current_user.email or '').strip().lower()
    leads = (Lead.query
             .outerjoin(Customer, Lead.customer_id == Customer.id)
             .filter(Lead.tenant_id == current_user.tenant_id,
                     db.or_(db.func.lower(Lead.email) == email,
                            db.func.lower(Customer.email) == email))
             .order_by(Lead.created_at.desc())
             .all())

    stages = _lead_stages(leads)
    last = len(_PORTAL_STAGE_KEYS) - 1
    jobs = []
    for lead in leads:
        idx = _PORTAL_STAGE_KEYS.index(stages.get(lead.id, 'lead'))
        steps = []
        for i, label in enumerate(PORTAL_MILESTONES):
            if idx == last or i < idx:
                state = 'done'
            elif i == idx:
                state = 'current'
            else:
                state = 'todo'
            steps.append({'label': label, 'state': state})
        jobs.append({'lead': lead, 'steps': steps, 'completed': idx == last})

    return render_template('portal/home.html', jobs=jobs)



@customer_auth_bp.route('/request', methods=['GET', 'POST'])
@login_required
def quote_request():
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))

    from ..models.lead import SourceChannel
    from ..services.domain import lead_service

    if request.method == 'POST':
        def _f(name):
            return (request.form.get(name) or '').strip() or None

        try:
            lead_service.create_lead(
                tenant_id=current_user.tenant_id,
                customer_name=current_user.full_name,
                phone=_f('phone'),
                email=current_user.email,
                source_channel=SourceChannel.CUSTOMER_PORTAL,
                property_type=_f('property_type'),
                product_interest=_f('product_interest'),
                project_name=_f('project_name'),
                project_city=_f('project_city'),
                project_address=_f('project_address'),
                estimated_dimensions=_f('estimated_dimensions'),
                budget_band=_f('budget_band'),
            )
            flash('Your quote request has been received. We will contact you shortly.', 'success')
            return redirect(url_for('customer_auth.home'))
        except ValueError as exc:
            flash(str(exc), 'error')

    return render_template('portal/request_quote.html')
def _customer_quotations():
    from ..extensions import db
    from ..models import Lead
    from ..models.customer import Customer
    from ..models.quotation import Quotation, QuotationStatus

    email = (current_user.email or '').strip().lower()
    project_ids = [r[0] for r in (
        db.session.query(Lead.project_id)
        .outerjoin(Customer, Lead.customer_id == Customer.id)
        .filter(Lead.tenant_id == current_user.tenant_id,
                Lead.project_id.isnot(None),
                db.or_(db.func.lower(Lead.email) == email,
                       db.func.lower(Customer.email) == email))
        .all())]
    if not project_ids:
        return []
    visible = (QuotationStatus.SENT, QuotationStatus.NEGOTIATION,
               QuotationStatus.ACCEPTED, QuotationStatus.LOST,
               QuotationStatus.EXPIRED)
    return (Quotation.query
            .filter(Quotation.tenant_id == current_user.tenant_id,
                    Quotation.project_id.in_(project_ids),
                    Quotation.status.in_(visible))
            .order_by(Quotation.created_at.desc())
            .all())


def _own_quotation(quotation_id):
    return next((q for q in _customer_quotations() if q.id == quotation_id), None)


@customer_auth_bp.route('/quotes')
@login_required
def quotes():
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    return render_template('portal/quotes.html', quotations=_customer_quotations())


@customer_auth_bp.route('/quotes/<int:quotation_id>/approve', methods=['POST'])
@login_required
def quote_approve(quotation_id):
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    from ..services.domain import quotation_service

    q = _own_quotation(quotation_id)
    if not q:
        flash('Quotation not found.', 'error')
        return redirect(url_for('customer_auth.quotes'))
    if q.is_expired:
        flash('This quotation has expired. Please contact us for a new one.', 'error')
        return redirect(url_for('customer_auth.quotes'))
    try:
        quotation_service.accept_quotation(
            q.tenant_id, q.id,
            acceptance_method='portal',
            accepted_by_name=current_user.full_name,
        )
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('customer_auth.quotes'))
    flash('Quotation approved. Your survey will be scheduled shortly.', 'success')
    return redirect(url_for('customer_auth.quotes'))


@customer_auth_bp.route('/quotes/<int:quotation_id>/reject', methods=['POST'])
@login_required
def quote_reject(quotation_id):
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    from ..services.domain import quotation_service

    q = _own_quotation(quotation_id)
    if not q:
        flash('Quotation not found.', 'error')
        return redirect(url_for('customer_auth.quotes'))
    reason = (request.form.get('comment') or '').strip() or 'Rejected by customer via portal'
    try:
        quotation_service.mark_lost(q.tenant_id, q.id, reason)
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('customer_auth.quotes'))
    try:
        from ..models.tenant import Tenant
        from ..extensions import db
        from ..services.domain.email_service import send_email
        tenant = db.session.get(Tenant, q.tenant_id)
        if tenant and tenant.contact_email:
            send_email(
                tenant,
                tenant.contact_email,
                f'Quotation {q.quotation_number} rejected',
                f'<p>The customer rejected quotation {q.quotation_number}.</p>'
                f'<p>Reason: {reason}</p>',
            )
    except Exception as exc:
        current_app.logger.warning('Quote rejection alert failed for quotation %s: %s', q.id, exc)
    flash('Quotation rejected.', 'info')
    return redirect(url_for('customer_auth.quotes'))


_TICKET_ISSUE_TYPES = ['Service', 'Warranty', 'Damage', 'Billing', 'Other']


def _customer_project_ids():
    from ..extensions import db
    from ..models import Lead
    from ..models.customer import Customer

    email = (current_user.email or '').strip().lower()
    return [r[0] for r in (
        db.session.query(Lead.project_id)
        .outerjoin(Customer, Lead.customer_id == Customer.id)
        .filter(Lead.tenant_id == current_user.tenant_id,
                Lead.project_id.isnot(None),
                db.or_(db.func.lower(Lead.email) == email,
                       db.func.lower(Customer.email) == email))
        .all())]


def _customer_orders():
    from ..models.order import Order, OrderStatus

    project_ids = _customer_project_ids()
    if not project_ids:
        return []
    return (Order.query
            .filter(Order.tenant_id == current_user.tenant_id,
                    Order.project_id.in_(project_ids),
                    Order.status != OrderStatus.CANCELLED)
            .order_by(Order.created_at.desc())
            .all())


def _customer_tickets():
    from ..models.amc import ServiceTicket

    order_ids = [o.id for o in _customer_orders()]
    if not order_ids:
        return []
    return (ServiceTicket.query
            .filter(ServiceTicket.tenant_id == current_user.tenant_id,
                    ServiceTicket.order_id.in_(order_ids))
            .order_by(ServiceTicket.opened_at.desc())
            .all())


@customer_auth_bp.route('/tickets')
@login_required
def tickets():
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    return render_template('portal/tickets.html', tickets=_customer_tickets())


@customer_auth_bp.route('/tickets/new', methods=['GET', 'POST'])
@login_required
def ticket_new():
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    from ..models.amc import ServiceType
    from ..services.domain import amc_service

    orders = [o for o in _customer_orders()
              if amc_service.get_warranty_for_order(o.tenant_id, o.id)]

    if request.method == 'POST':
        order_id    = request.form.get('order_id', type=int)
        issue_type  = (request.form.get('issue_type') or '').strip()
        title       = (request.form.get('title') or '').strip()
        description = (request.form.get('description') or '').strip()
        order = next((o for o in orders if o.id == order_id), None)

        if not order:
            flash('Please select a valid job.', 'error')
        elif issue_type not in _TICKET_ISSUE_TYPES:
            flash('Please select an issue type.', 'error')
        elif not description:
            flash('Please describe the problem.', 'error')
        else:
            try:
                                ticket = amc_service.open_ticket(
                    order.tenant_id, order.id, current_user.id,
                    ServiceType.COMPLAINT,
                    f'[{issue_type}] {(title or description)[:150]}',
                    description=description,
                    reported_by=current_user.full_name,
                )
            except (ValueError, LookupError) as exc:
                flash(str(exc), 'error')
            else:
                import os
                from werkzeug.utils import secure_filename
                allowed = {'.jpg', '.jpeg', '.png', '.webp', '.pdf'}
                folder = os.path.join(current_app.config['UPLOAD_FOLDER'],
                                      'ticket_files', str(ticket.id))
                for f in request.files.getlist('attachments')[:5]:
                    name = secure_filename(f.filename or '')
                    if not name or os.path.splitext(name)[1].lower() not in allowed:
                        continue
                    os.makedirs(folder, exist_ok=True)
                    f.save(os.path.join(folder, name))
                flash('Your ticket has been submitted.', 'success')
                return redirect(url_for('customer_auth.tickets'))
               

    return render_template('portal/ticket_new.html', orders=orders,
                           issue_types=_TICKET_ISSUE_TYPES, form=request.form)




@customer_auth_bp.route('/tickets/<int:ticket_id>/files/<path:filename>')
@login_required
def ticket_file(ticket_id, filename):
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    import os
    from flask import send_from_directory
    from werkzeug.utils import secure_filename

    ticket = next((t for t in _customer_tickets() if t.id == ticket_id), None)
    if not ticket or secure_filename(filename) != filename:
        flash('File not found.', 'error')
        return redirect(url_for('customer_auth.tickets'))
    folder = os.path.join(current_app.config['UPLOAD_FOLDER'], 'ticket_files', str(ticket.id))
    return send_from_directory(folder, filename)
@customer_auth_bp.route('/tickets/<int:ticket_id>')
@login_required
def ticket_detail(ticket_id):
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))

    ticket = next((t for t in _customer_tickets() if t.id == ticket_id), None)
    if not ticket:
        flash('Ticket not found.', 'error')
        return redirect(url_for('customer_auth.tickets'))
    import os
    folder = os.path.join(current_app.config['UPLOAD_FOLDER'], 'ticket_files', str(ticket.id))
    files = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    return render_template('portal/ticket_detail.html', ticket=ticket, files=files) 


@customer_auth_bp.route('/quotes/<int:quotation_id>/pdf')
@login_required
def quote_pdf(quotation_id):
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    import io
    from flask import send_file
    from ..services.domain.pdf_quotation import generate_quotation_pdf

    q = _own_quotation(quotation_id)
    if not q:
        flash('Quotation not found.', 'error')
        return redirect(url_for('customer_auth.quotes'))
    try:
        pdf_bytes = generate_quotation_pdf(
            quotation=q,
            project=q.project,
            tenant=current_user.tenant,
        )
    except Exception as exc:
        current_app.logger.exception('Portal quote PDF failed for %s: %s', q.id, exc)
        flash('Could not generate the PDF. Please try again.', 'error')
        return redirect(url_for('customer_auth.quotes'))
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype='application/pdf',
        as_attachment=True,
        download_name=f'{q.quotation_number}.pdf',
    )


@customer_auth_bp.route('/account')
@login_required
def account():
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    from ..extensions import db
    from ..models import Lead
    from ..models.customer import Customer

    email = (current_user.email or '').strip().lower()
    leads = (Lead.query
             .outerjoin(Customer, Lead.customer_id == Customer.id)
             .filter(Lead.tenant_id == current_user.tenant_id,
                     db.or_(db.func.lower(Lead.email) == email,
                            db.func.lower(Customer.email) == email))
             .order_by(Lead.created_at.desc())
             .all())
    phone = next((l.phone for l in leads if l.phone), None)
    addresses = []
    for l in leads:
        if l.project_address and l.project_address not in addresses:
            addresses.append(l.project_address)
    return render_template('portal/account.html', phone=phone, addresses=addresses)


def _customer_payments():
    from ..models.payment import Payment

    order_ids = [o.id for o in _customer_orders()]
    if not order_ids:
        return []
    return (Payment.query
            .filter(Payment.tenant_id == current_user.tenant_id,
                    Payment.order_id.in_(order_ids))
            .order_by(Payment.created_at.desc())
            .all())


@customer_auth_bp.route('/invoices')
@login_required
def invoices():
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    return render_template('portal/invoices.html', payments=_customer_payments())


@customer_auth_bp.route('/invoices/<int:payment_id>/download')
@login_required
def invoice_download(payment_id):
    if current_user.role != UserRole.CUSTOMER:
        return redirect(url_for('home.index'))
    import os
    from flask import send_file

    p = next((x for x in _customer_payments() if x.id == payment_id), None)
    full_path = (os.path.join(current_app.config['UPLOAD_FOLDER'], p.invoice_file_path)
                 if p and p.invoice_file_path else None)
    if not full_path or not os.path.exists(full_path):
        flash('Invoice file not available.', 'error')
        return redirect(url_for('customer_auth.invoices'))
    return send_file(full_path, as_attachment=True,
                     download_name=f'{p.payment_number}.pdf')