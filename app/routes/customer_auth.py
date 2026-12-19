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