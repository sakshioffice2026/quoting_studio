"""
Service Ticket Summary PDF via WeasyPrint (PRD p.18, p.22) - Admin internal use.
Contents: company branding, Job ID, customer details, ticket details,
resolution notes and communication log.
"""
from datetime import datetime

from flask import render_template_string

from ...extensions import db
from ...models.amc import ServiceTicket, TicketMessage
from ...models.lead import Lead
from ...models.order import Order
from ...models.tenant import Tenant
from .pdf_order import _file_uri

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
  td, th { padding: 3px 6px 3px 0; vertical-align: top; text-align: left; }
  td.k { color: #666; width: 42mm; }
  .box { border: 1px solid #bbb; padding: 8px 10px; white-space: pre-wrap; }
  .log td, .log th { border-bottom: 1px solid #ddd; }
  .msg { white-space: pre-wrap; }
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

  <h1>Service Ticket Summary</h1>
  <div class="sub">Ticket {{ t.ticket_number }} · Job {{ t.job_id or '—' }} · Generated {{ generated }} · Internal use</div>

  <h2>Customer</h2>
  <table>
    <tr><td class="k">Name</td><td>{{ lead.customer_name if lead else '—' }}</td></tr>
    <tr><td class="k">Phone</td><td>{{ (lead.phone if lead else None) or '—' }}</td></tr>
    <tr><td class="k">Email</td><td>{{ (lead.email if lead else None) or '—' }}</td></tr>
    <tr><td class="k">Site address</td><td>{{ (lead.project_address if lead else None) or '—' }}</td></tr>
  </table>

  <h2>Ticket details</h2>
  <table>
    <tr><td class="k">Order</td><td>{{ order_number or '—' }}</td></tr>
    <tr><td class="k">Title</td><td>{{ t.title }}</td></tr>
    <tr><td class="k">Issue type</td><td>{{ t.issue_type or t.service_type }}</td></tr>
    <tr><td class="k">Priority</td><td>{{ t.priority }}</td></tr>
    <tr><td class="k">Status</td><td>{{ t.status_label }}</td></tr>
    <tr><td class="k">Coverage</td><td>{{ t.coverage }}</td></tr>
    <tr><td class="k">Raised by</td><td>{{ t.reported_by or '—' }}</td></tr>
    <tr><td class="k">Opened</td><td>{{ fmt(t.opened_at) }}</td></tr>
    <tr><td class="k">Technician</td><td>{{ t.technician_name or '—' }}</td></tr>
    <tr><td class="k">Scheduled</td><td>{{ t.scheduled_date.strftime('%d %b %Y') if t.scheduled_date else '—' }}</td></tr>
    <tr><td class="k">Resolved</td><td>{{ fmt(t.resolved_at) }}{% if t.resolved_by %} by {{ t.resolved_by }}{% endif %}</td></tr>
  </table>

  <h2>Description</h2>
  <div class="box">{{ t.description or '—' }}</div>

  <h2>Resolution notes</h2>
  <div class="box">{{ t.resolution_notes or '—' }}</div>

  <h2>Communication log</h2>
  {% if messages %}
  <table class="log">
    <tr><th>Date (UTC)</th><th>From</th><th>Message</th></tr>
    {% for m in messages %}
    <tr>
      <td>{{ fmt(m.created_at) }}</td>
      <td>{{ m.sender_name or m.sender_type }}</td>
      <td class="msg">{{ m.message }}{% if m.attachment_path %} [attachment]{% endif %}</td>
    </tr>
    {% endfor %}
  </table>
  {% else %}
  <div class="box">No messages.</div>
  {% endif %}
</body>
</html>"""


def _fmt(value):
    return value.strftime('%d %b %Y %H:%M') if value else '—'


def build_service_ticket_pdf(tenant_id: int, ticket_id: int) -> tuple[str, bytes]:
    ticket = ServiceTicket.query.filter_by(id=ticket_id, tenant_id=tenant_id).first()
    if not ticket:
        raise LookupError('Service ticket not found.')

    tenant = db.session.get(Tenant, tenant_id)
    order = Order.query.filter_by(id=ticket.order_id, tenant_id=tenant_id).first()
    lead = (Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
            if order else None)
    messages = (TicketMessage.query
                .filter_by(tenant_id=tenant_id, ticket_id=ticket.id)
                .order_by(TicketMessage.created_at, TicketMessage.id)
                .all())

    html_str = render_template_string(
        _HTML,
        tenant_name=(tenant.name if tenant and tenant.name else 'FenestraOne'),
        tenant_address=getattr(tenant, 'address', None),
        tenant_phone=getattr(tenant, 'phone', None),
        tenant_email=((tenant.contact_email or '') if tenant else ''),
        logo_uri=_file_uri(getattr(tenant, 'logo_path', None)),
        t=ticket,
        order_number=(order.order_number if order else None),
        lead=lead,
        messages=messages,
        fmt=_fmt,
        generated=datetime.utcnow().strftime('%d %b %Y %H:%M UTC'),
    )

    from weasyprint import HTML
    pdf_bytes = HTML(string=html_str).write_pdf()
    return f'{ticket.ticket_number}_summary.pdf', pdf_bytes
