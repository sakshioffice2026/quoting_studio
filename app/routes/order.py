from flask import Blueprint, render_template, request, redirect, url_for, flash, Response, current_app
from flask_login import login_required, current_user

from ..models.order import Order, OrderStatus
from ..models.manufacturing_job import JobStatus
from ..models.installation import InstallationStatus
from ..services.domain import order_service

order_bp = Blueprint('order', __name__)


# ------------------------------------------------------------------ #
#  GET /orders  — list all orders for tenant
# ------------------------------------------------------------------ #
@order_bp.route('/orders')
@login_required
def index():
    status = request.args.get('status') or None
    orders = order_service.list_orders(current_user.tenant_id, status=status)
    return render_template(
        'orders.html',
        orders=orders,
        status_filter=status,
        OrderStatus=OrderStatus,
    )


# ------------------------------------------------------------------ #
#  GET /orders/<id>  — detail view
# ------------------------------------------------------------------ #
@order_bp.route('/orders/<int:order_id>')
@login_required
def detail(order_id):
    o = order_service.get_order(current_user.tenant_id, order_id)
    if not o:
        flash('Order not found.', 'error')
        return redirect(url_for('order.index'))
    return render_template(
        'order_detail.html',
        order=o,
        OrderStatus=OrderStatus,
        JobStatus=JobStatus,
        InstallationStatus=InstallationStatus,
    )


# ------------------------------------------------------------------ #
#  POST /quotations/<id>/orders/create
# ------------------------------------------------------------------ #
@order_bp.route('/quotations/<int:quotation_id>/orders/create', methods=['POST'])
@login_required
def create(quotation_id):
    contract_ref = request.form.get('contract_ref') or None
    promised_delivery_date = request.form.get('promised_delivery_date') or None
    if promised_delivery_date:
        from datetime import datetime
        promised_delivery_date = datetime.strptime(promised_delivery_date, '%Y-%m-%d').date()

    from datetime import datetime as _dt

    def _form_date(name):
        raw = (request.form.get(name) or '').strip()
        return _dt.strptime(raw, '%Y-%m-%d').date() if raw else None

    try:
        delivery_start = _form_date('delivery_start')
        delivery_end   = _form_date('delivery_end')
    except ValueError:
        flash('Delivery dates must be valid dates.', 'error')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))
    try:
        o = order_service.create_order(
            tenant_id              = current_user.tenant_id,
            quotation_id           = quotation_id,
            created_by             = current_user.id,
            contract_ref           = contract_ref,
            promised_delivery_date = promised_delivery_date,
            payment_terms          = (request.form.get('payment_terms') or '').strip() or None,
            delivery_start         = delivery_start,
            delivery_end           = delivery_end,
            notes                  = (request.form.get('order_notes') or '').strip() or None,
            final_price            = (request.form.get('final_price') or '').strip() or None,
        )
        flash(f'Order {o.order_number} created — awaiting customer signature.', 'success')
        return redirect(url_for('order.detail', order_id=o.id))
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('quotation.detail', quotation_id=quotation_id))


# ------------------------------------------------------------------ #
#  POST /orders/<id>/confirm
# ------------------------------------------------------------------ #
@order_bp.route('/orders/<int:order_id>/confirm', methods=['POST'])
@login_required
def confirm(order_id):
    order = Order.query.filter_by(id=order_id, tenant_id=current_user.tenant_id).first()
    if order is not None and order.project is not None:
        order_confirmed_by_name = order.project.customer_name
    else:
        order_confirmed_by_name = request.form.get('order_confirmed_by_name', '').strip()
    confirmation_method      = request.form.get('confirmation_method', 'email')
    assigned_project_manager = request.form.get('assigned_project_manager', type=int)
    if not order_confirmed_by_name:
        flash('Customer name is missing on this project.', 'error')
        return redirect(url_for('order.detail', order_id=order_id))
    try:
        o = order_service.confirm_order(
            tenant_id                = current_user.tenant_id,
            order_id                 = order_id,
            order_confirmed_by_name  = order_confirmed_by_name,
            confirmation_method      = confirmation_method,
            assigned_project_manager = assigned_project_manager,
        )
        flash(f'Order {o.order_number} confirmed.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('order.detail', order_id=order_id))


# ------------------------------------------------------------------ #
#  POST /orders/<id>/cancel
# ------------------------------------------------------------------ #
@order_bp.route('/orders/<int:order_id>/cancel', methods=['POST'])
@login_required
def cancel(order_id):
    cancelled_reason = request.form.get('cancelled_reason', '').strip()
    if not cancelled_reason:
        flash('A cancellation reason is required.', 'error')
        return redirect(url_for('order.detail', order_id=order_id))
    try:
        o = order_service.cancel_order(
            current_user.tenant_id, order_id, cancelled_reason
        )
        flash(f'Order {o.order_number} confirmed — manufacturing jobs generated.', 'success')
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
    return redirect(url_for('order.detail', order_id=order_id))


# ------------------------------------------------------------------ #
#  GET /orders/<id>/confirmation.pdf  — Sales Order Confirmation PDF
# ------------------------------------------------------------------ #
@order_bp.route('/orders/<int:order_id>/confirmation.pdf')
@login_required
def confirmation_pdf(order_id):
    from ..services.domain.pdf_order import build_order_pdf
    try:
        filename, pdf_bytes = build_order_pdf(current_user.tenant_id, order_id)
    except (ValueError, LookupError) as exc:
        flash(str(exc), 'error')
        return redirect(url_for('order.detail', order_id=order_id))
    except Exception:
        current_app.logger.exception('Order confirmation PDF failed for order %s', order_id)
        flash('Could not generate the order confirmation PDF.', 'error')
        return redirect(url_for('order.detail', order_id=order_id))
    return Response(
        pdf_bytes,
        mimetype='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
