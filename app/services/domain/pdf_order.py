"""
Sales Order Confirmation PDF via WeasyPrint (PRD p.15, p.22).
Contents: company branding, Job ID, customer details, final price, payment
terms, delivery timeline and order reference.
"""
import logging
from datetime import datetime
from pathlib import Path

from flask import current_app, render_template_string

from ...extensions import db
from ...models.lead import Lead
from ...models.order import Order
from ...models.tenant import Tenant

logger = logging.getLogger(__name__)

_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  @page { size: A4; margin: 16mm; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 10pt; color: #222; }
  .head { display: table; width: 100%; margin-bottom: 10px; }
  .head .l, .head .r { display: table-cell; vertical-align: top; }
  .head .r { text-align: right; color: #555; font-size: 9pt; }
  .logo { max-height: 18mm; max-width: 55mm; }
  h1 { font-size: 17pt; margin: 8px 0 2px 0; }
  h2 { font-size: 11pt; margin: 18px 0 6px 0; border-bottom: 1px solid #bbb; padding-bottom: 3px; }
  .sub { color: #666; margin-bottom: 8px; }
  table { width: 100%; border-collapse: collapse; }
  .kv td { padding: 3px 6px 3px 0; vertical-align: top; }
  .kv td.k { color: #666; width: 42mm; }
  .total { margin-top: 10px; font-size: 14pt; font-weight: bold; }
  .box { border: 1px solid #bbb; padding: 8px 10px; white-space: pre-wrap; }
  .foot { margin-top: 24px; color: #777; font-size: 8.5pt; }
</style>
</head>
<body>
  <div class="head">
    <div class="l">
      {% if logo_uri %}<img class="logo" src="{{ logo_uri }}"><br>{% endif %}
      <strong>{{ tenant_name }}</strong>
    </div>
    <div class="r">
      {% if tenant_address %}{{ tenant_address }}<br>{% endif %}
      {% if tenant_phone %}{{ tenant_phone }}<br>{% endif %}
      {{ tenant_email }}
    </div>
  </div>

  <h1>Sales Order Confirmation</h1>
  <div class="sub">Order {{ order.order_number }} · Job {{ order.job_id or '—' }} · Generated {{ generated }}</div>

  <h2>Customer</h2>
  <table class="kv">
    <tr><td class="k">Name</td><td>{{ customer_name or '—' }}</td></tr>
    <tr><td class="k">Phone</td><td>{{ customer_phone or '—' }}</td></tr>
    <tr><td class="k">Email</td><td>{{ customer_email or '—' }}</td></tr>
    <tr><td class="k">Site address</td><td>{{ site_address or '—' }}</td></tr>
  </table>

  <h2>Order details</h2>
  <table class="kv">
    <tr><td class="k">Order reference</td><td>{{ order.order_number }}</td></tr>
    {% if order.contract_ref %}<tr><td class="k">Contract reference</td><td>{{ order.contract_ref }}</td></tr>{% endif %}
    <tr><td class="k">Quotation</td><td>{{ quotation_number or '—' }}</td></tr>
    <tr><td class="k">Status</td><td>{{ order.status_label }}</td></tr>
    {% if order.order_confirmed_at %}
    <tr><td class="k">Confirmed</td><td>{{ order.order_confirmed_at.strftime('%d %b %Y') }}{% if order.order_confirmed_by_name %} by {{ order.order_confirmed_by_name }}{% endif %}</td></tr>
    {% endif %}
  </table>

  <h2>Final price</h2>
  <div class="total">{{ price }}</div>

  <h2>Payment terms</h2>
  <div class="box">{{ order.payment_terms or '—' }}</div>

  <h2>Delivery &amp; installation timeline</h2>
  <table class="kv">
    <tr><td class="k">Delivery window</td><td>{{ delivery_window }}</td></tr>
    <tr><td class="k">Promised delivery</td><td>{{ promised or '—' }}</td></tr>
  </table>

  {% if order.notes %}
  <h2>Notes</h2>
  <div class="box">{{ order.notes }}</div>
  {% endif %}

  <div class="foot">This document confirms the commercial terms of the order referenced above.</div>
</body>
</html>"""


def _file_uri(relative_path):
    if not relative_path:
        return None
    root = Path(current_app.config['UPLOAD_FOLDER']).resolve()
    full = (root / relative_path).resolve()
    try:
        full.relative_to(root)
    except ValueError:
        return None
    return full.as_uri() if full.is_file() else None


def _fmt_date(value):
    return value.strftime('%d %b %Y') if value else None


def build_order_pdf(tenant_id: int, order_id: int) -> tuple[str, bytes]:
    order = Order.query.filter_by(id=order_id, tenant_id=tenant_id).first()
    if not order:
        raise LookupError('Order not found.')

    tenant = db.session.get(Tenant, tenant_id)
    lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
    quotation = order.quotation

    currency = order.currency
    places = currency.get('decimal_places', 2)
    amount = order.total_amount if order.total_amount is not None else 0
    price = f"{currency.get('symbol', '')}{float(amount):,.{places}f}"

    start, end = _fmt_date(order.delivery_start), _fmt_date(order.delivery_end)
    if start and end:
        delivery_window = f'{start} to {end}'
    else:
        delivery_window = start or end or '—'

    html_str = render_template_string(
        _HTML,
        tenant_name=(tenant.name if tenant and tenant.name else 'FenestraOne'),
        tenant_address=getattr(tenant, 'address', None),
        tenant_phone=getattr(tenant, 'phone', None),
        tenant_email=(tenant.contact_email if tenant else ''),
        logo_uri=_file_uri(getattr(tenant, 'logo_path', None)),
        order=order,
        customer_name=(lead.customer_name if lead else None),
        customer_phone=(lead.phone if lead else None),
        customer_email=(lead.email if lead else None),
        site_address=(getattr(lead, 'project_address', None) if lead else None),
        quotation_number=(quotation.quotation_number if quotation else None),
        price=price,
        delivery_window=delivery_window,
        promised=_fmt_date(order.promised_delivery_date),
        generated=datetime.utcnow().strftime('%d %b %Y %H:%M UTC'),
    )

    from weasyprint import HTML
    pdf_bytes = HTML(string=html_str).write_pdf()
    return f'{order.order_number}_order_confirmation.pdf', pdf_bytes
