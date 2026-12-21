from datetime import datetime, date

from ...extensions import db
from ...models import Project, Quotation
from ...models.quotation import QuotationStatus
from ...models.order import Order, OrderStatus


def get_order(tenant_id: int, order_id: int) -> Order | None:
    return Order.query.filter_by(id=order_id, tenant_id=tenant_id).first()


def get_for_quotation(tenant_id: int, quotation_id: int) -> Order | None:
    return (Order.query
            .filter(Order.tenant_id == tenant_id,
                    Order.quotation_id == quotation_id,
                    Order.status != OrderStatus.CANCELLED)
            .first())


def list_for_project(tenant_id: int, project_id: int) -> list[Order]:
    from sqlalchemy import desc
    return (Order.query
            .filter_by(tenant_id=tenant_id, project_id=project_id)
            .order_by(desc(Order.created_at))
            .all())


def list_orders(tenant_id: int, status: str | None = None) -> list[Order]:
    from sqlalchemy import desc
    q = Order.query.filter_by(tenant_id=tenant_id)
    if status:
        q = q.filter_by(status=status)
    return q.order_by(desc(Order.created_at)).all()


def _require_accepted_quotation(tenant_id: int, quotation_id: int) -> Quotation:
    q = Quotation.query.filter_by(id=quotation_id, tenant_id=tenant_id).first()
    if not q:
        raise LookupError('Quotation not found')
    if q.status != QuotationStatus.ACCEPTED:
        raise ValueError(
            f'Quotation must be QUOTE-ACCEPTED before raising an order; status={q.status}'
        )
    return q


def create_order(
    tenant_id: int,
    quotation_id: int,
    created_by: int,
    contract_ref: str | None = None,
    promised_delivery_date: date | None = None,
    payment_terms: str | None = None,
    delivery_start: date | None = None,
    delivery_end: date | None = None,
    notes: str | None = None,
    final_price=None,
) -> Order:
    from decimal import Decimal, InvalidOperation
    quotation = _require_accepted_quotation(tenant_id, quotation_id)

    existing = get_for_quotation(tenant_id, quotation_id)
    if existing:
        raise ValueError(f'An order already exists for this quotation: {existing.order_number}')

    project = Project.query.filter_by(id=quotation.project_id, tenant_id=tenant_id).first()
    if not project:
        raise LookupError('Project not found')

    from . import survey_service
    if not survey_service.has_approved_survey(tenant_id, project.id):
        raise ValueError('Survey must be Approved by Admin before a Sales Order can be created.')
    if delivery_start and delivery_end and delivery_end < delivery_start:
        raise ValueError('Delivery end date cannot be before the start date.')

    total_amount = quotation.grand_total
    if final_price not in (None, ''):
        from ...models.survey import SurveyFlag
        survey = survey_service.survey_repo.get_by_project(tenant_id, project.id)
        if not survey or survey.flag != SurveyFlag.MINOR_CHANGE:
            raise ValueError('The price can only be adjusted after a Minor Change survey.')
        try:
            total_amount = Decimal(str(final_price))
        except InvalidOperation:
            raise ValueError('Final price must be a number.')
        if not total_amount.is_finite() or total_amount <= 0:
            raise ValueError('Final price must be greater than zero.')

    order = Order(
        tenant_id              = tenant_id,
        project_id             = quotation.project_id,
        quotation_id           = quotation.id,
        order_number           = Order.generate_number(tenant_id),
        contract_ref           = contract_ref,
        status                 = OrderStatus.PENDING_SIGNATURE,
        promised_delivery_date = promised_delivery_date or delivery_end,
        payment_terms          = payment_terms or quotation.payment_terms_template,
        delivery_start         = delivery_start,
        delivery_end           = delivery_end,
        notes                  = notes,
        currency_code          = quotation.currency_code or 'INR',
        total_amount           = total_amount,
        created_by             = created_by,
        created_at             = datetime.utcnow(),
        updated_at             = datetime.utcnow(),
    )
    db.session.add(order)
    db.session.commit()
    return order


def confirm_order(
    tenant_id: int,
    order_id: int,
    order_confirmed_by_name: str,
    confirmation_method: str = 'email',
    assigned_project_manager: int | None = None,
) -> Order:
    if not order_confirmed_by_name or not order_confirmed_by_name.strip():
        raise ValueError('Customer confirmation name is required.')

    order = get_order(tenant_id, order_id)
    if not order:
        raise LookupError('Order not found')
    if order.status != OrderStatus.PENDING_SIGNATURE:
        raise ValueError(
            f'Order must be ORDER-PENDING_SIGNATURE to confirm; status={order.status}'
        )

    now = datetime.utcnow()
    order.status = OrderStatus.CONFIRMED
    order.order_confirmed_by_name = order_confirmed_by_name.strip()
    order.order_confirmed_at = now
    order.confirmation_method = confirmation_method
    if assigned_project_manager:
        order.assigned_project_manager = assigned_project_manager
    db.session.flush()

    from . import manufacturing_service
    try:
        manufacturing_service.generate_jobs_for_order(tenant_id, order.id)
    except Exception:
        db.session.rollback()
        raise
    from flask import current_app
    try:
        from ...models.lead import Lead
        from ...models.tenant import Tenant
        from .email_service import send_email
        tenant = db.session.get(Tenant, tenant_id)
        lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
        if lead and lead.email:
            attachments = None
            try:
                from .pdf_order import build_order_pdf
                pdf_name, pdf_bytes = build_order_pdf(tenant_id, order.id)
                attachments = [(pdf_name, pdf_bytes)]
            except Exception as pdf_exc:
                current_app.logger.warning(
                    'Order confirmation PDF failed for order %s: %s', order.id, pdf_exc)
            send_email(
                tenant,
                lead.email.strip(),
                'Your order is confirmed',
                f'<p>Your sales order {order.order_number} is confirmed. '
                f'We will keep you updated as production progresses.</p>'
                + ('<p>Your order confirmation is attached.</p>' if attachments else ''),
                attachments=attachments,
            )
        if tenant and tenant.contact_email:
            send_email(
                tenant,
                tenant.contact_email,
                f'Sales order {order.order_number} confirmed',
                f'<p>Sales order {order.order_number} was confirmed. Production jobs have been generated.</p>',
            )
    except Exception as exc:
        current_app.logger.warning('Order confirmed notification failed for order %s: %s', order.id, exc)
    return order
    


def cancel_order(tenant_id: int, order_id: int, cancelled_reason: str) -> Order:
    if not cancelled_reason or not cancelled_reason.strip():
        raise ValueError('A cancellation reason is required.')

    order = get_order(tenant_id, order_id)
    if not order:
        raise LookupError('Order not found')
    if order.status != OrderStatus.PENDING_SIGNATURE:
        raise ValueError(
            f'Only an ORDER-PENDING_SIGNATURE order can be cancelled; status={order.status}'
        )

    now = datetime.utcnow()
    order.status = OrderStatus.CANCELLED
    order.cancelled_reason = cancelled_reason.strip()
    order.cancelled_at = now
    order.updated_at = now
    db.session.commit()
    return order
