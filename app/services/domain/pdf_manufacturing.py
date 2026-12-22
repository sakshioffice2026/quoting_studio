"""
Manufacturing Export PDF via WeasyPrint.
Final production specification for all manufacturing jobs of one order.
"""
import logging

from flask import render_template_string

from ...extensions import db
from ...models import Order
from ...models.manufacturing_job import JobStatus
from ...models.tenant import Tenant
from . import manufacturing_service

logger = logging.getLogger(__name__)


def _logo_uri(tenant):
    """file:// URI for the tenant logo inside UPLOAD_FOLDER, else None."""
    rel = getattr(tenant, 'logo_path', None) if tenant is not None else None
    if not rel:
        return None
    from pathlib import Path
    from flask import current_app
    root = Path(current_app.config['UPLOAD_FOLDER']).resolve()
    full = (root / rel).resolve()
    try:
        full.relative_to(root)
    except ValueError:
        return None
    return full.as_uri() if full.is_file() else None
_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  @page { size: A4 landscape; margin: 14mm; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 10pt; color: #222; }
  h1 { font-size: 16pt; margin: 0 0 2px 0; }
  .sub { color: #666; margin-bottom: 12px; }
  table { width: 100%; border-collapse: collapse; }
  th, td { border: 1px solid #bbb; padding: 5px 6px; text-align: left; vertical-align: top; }
  th { background: #f0ece2; }
</style>
</head>
<body>
   <div style="display:table;width:100%;margin-bottom:6px;">
    <div style="display:table-cell;vertical-align:top;">
      {% if logo_uri %}<img src="{{ logo_uri }}" style="max-height:16mm;max-width:50mm;display:block;margin-bottom:3px;">{% endif %}
      <strong>{{ tenant_name }}</strong>
    </div>
    <div style="display:table-cell;vertical-align:top;text-align:right;color:#555;font-size:9pt;">
      {% if tenant_address %}{{ tenant_address }}<br>{% endif %}
      {% if tenant_phone %}{{ tenant_phone }}<br>{% endif %}
      {{ tenant_email }}
    </div>
  </div>
  <h1>Manufacturing Export</h1>
  <div class="sub">
    Customer: {{ customer_name or '—' }}{% if customer_phone %} · {{ customer_phone }}{% endif %}{% if site_address %} · {{ site_address }}{% endif %}
  </div>
  <div class="sub">
    Order {{ order.order_number }}{% if job_ref %} · Job {{ job_ref }}{% endif %}
    · Generated {{ generated }}
  </div>
  <table>
    <tr>
      <th>Job No.</th><th>Opening</th><th>W × H × D (mm)</th><th>Shape</th>
      <th>Material / Finish</th><th>Profile codes</th><th>Batch ref</th>
      <th>Status</th><th>Planned</th>
      <th>Glazing</th><th>Finish</th><th>Security / Fire</th>
      <th>Add-ons / Hardware</th><th>Compliance</th>
    </tr>
    {% for r in rows %}
    <tr>
      <td>{{ r.job_number }}</td>
      <td>{{ r.opening }}</td>
      <td>{{ r.size }}</td>
      <td>{{ r.shape }}</td>
      <td>{{ r.material }}</td>
      <td>{{ r.profiles }}</td>
      <td>{{ r.batch }}</td>
      <td>{{ r.status }}</td>
      <td>{{ r.planned }}</td>
      <td>{{ r.glazing }}</td>
      <td>{{ r.finish }}</td>
      <td>{{ r.ratings }}</td>
      <td>{{ r.add_ons }}</td>
      <td>{{ r.compliance }}</td>
    </tr>
    {% endfor %}
  </table>
</body>
</html>"""


def build_manufacturing_pdf(tenant_id: int, order_id: int) -> tuple[str, bytes]:
    order = Order.query.filter_by(id=order_id, tenant_id=tenant_id).first()
    if not order:
        raise LookupError('Order not found.')
    jobs = manufacturing_service.list_for_order(tenant_id, order_id)
    if not jobs:
        raise ValueError('No manufacturing jobs exist for this order yet.')

    rows = []
    for j in jobs:
        o = j.opening
        extra = manufacturing_service.spec_extras(o)
        rows.append({
            'glazing':    extra['glazing_type'],
            'finish':     extra['finish'],
            'ratings':    ' / '.join(v for v in (extra['security_rating'], extra['fire_rating']) if v),
            'add_ons':    extra['add_ons'],
            'compliance': extra['compliance_notes'],
            'job_number': j.job_number,
            'opening':    o.label if o else '',
            'size':       ' × '.join(str(v) for v in manufacturing_service.final_dimensions(tenant_id, o) if v) if o else '',
            'shape':      o.shape if o else '',
            'material':   o.material_spec if o else '',
            'profiles':   j.profile_codes_json or '',
            'batch':      j.material_batch_ref or '',
            'status':     JobStatus.LABELS.get(j.status, j.status),
            'planned':    j.planned_completion_date.strftime('%d %b %Y')
                          if j.planned_completion_date else '',
        })

    tenant = db.session.get(Tenant, tenant_id)
    from ...models.lead import Lead
    lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
    from datetime import datetime
    html_str = render_template_string(
        _HTML,
        tenant_name=(tenant.name if tenant and getattr(tenant, 'name', None) else 'FenestraOne'),
        order=order,
        job_ref=jobs[0].job_id,
        tenant_address=getattr(tenant, 'address', None),
        tenant_phone=getattr(tenant, 'phone', None),
        tenant_email=(getattr(tenant, 'contact_email', None) or ''),
        logo_uri=_logo_uri(tenant),
        customer_name=(lead.customer_name if lead else None),
        customer_phone=(lead.phone if lead else None),
        site_address=(getattr(lead, 'project_address', None) if lead else None),
        rows=rows,
        generated=datetime.utcnow().strftime('%d %b %Y %H:%M UTC'),
    )

    from weasyprint import HTML
    pdf_bytes = HTML(string=html_str).write_pdf()
    return f'{order.order_number}_manufacturing.pdf', pdf_bytes
