"""
Installation Completion Report PDF via WeasyPrint (PRD p.17, p.22).
Contents: branding, Job ID, customer details, checklist, before/after photos,
customer sign-off confirmation and warranty start date.
"""
from datetime import datetime

from flask import render_template_string

from ...extensions import db
from ...models.installation import Installation, InstallationStatus
from ...models.lead import Lead
from ...models.tenant import Tenant
from .amc_service import get_warranty_for_order
from .pdf_order import _file_uri, _fmt_date

_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  @page { size: A4; margin: 16mm; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 10pt; color: #222; }
  .logo { max-height: 18mm; max-width: 55mm; }
  h1 { font-size: 17pt; margin: 10px 0 2px 0; }
  h2 { font-size: 11pt; margin: 18px 0 6px 0; border-bottom: 1px solid #bbb; padding-bottom: 3px; }
  .sub { color: #666; }
  table { width: 100%; border-collapse: collapse; }
  .grid th, .grid td { border: 1px solid #bbb; padding: 4px 6px; text-align: left; }
  .kv td { padding: 3px 6px 3px 0; vertical-align: top; }
  .kv td.k { color: #666; width: 42mm; }
  .photo { width: 55mm; max-height: 55mm; margin: 0 3mm 3mm 0; }
  .box { border: 1px solid #bbb; padding: 8px 10px; white-space: pre-wrap; }
</style>
</head>
<body>
  {% if logo_uri %}<img class="logo" src="{{ logo_uri }}"><br>{% endif %}
  <strong>{{ tenant_name }}</strong><br>
  <span class="sub">{{ tenant_contact }}</span>

  <h1>Installation Completion Report</h1>
  <div class="sub">{{ inst.install_number }} · Order {{ order.order_number }} · Job {{ order.job_id or '—' }} · Generated {{ generated }}</div>

  <h2>Customer</h2>
  <table class="kv">
    <tr><td class="k">Name</td><td>{{ lead.customer_name if lead else '—' }}</td></tr>
    <tr><td class="k">Phone</td><td>{{ (lead.phone if lead else None) or '—' }}</td></tr>
    <tr><td class="k">Email</td><td>{{ (lead.email if lead else None) or '—' }}</td></tr>
    <tr><td class="k">Site address</td><td>{{ inst.installation_address or '—' }}</td></tr>
    <tr><td class="k">Installer</td><td>{{ inst.installer_name or inst.team_lead_name or '—' }}</td></tr>
    <tr><td class="k">Completed</td><td>{{ completed or '—' }}</td></tr>
  </table>

  <h2>Checklist</h2>
  <table class="grid">
    <tr><th>Opening</th><th>Fitted</th><th>Hardware</th><th>Joints sealed</th><th>Site cleaned</th><th>Test</th></tr>
    {% for i in inst.items %}
    <tr>
      <td>{{ i.opening.label if i.opening else i.opening_id }}</td>
      <td>{{ 'Yes' if i.fitted else 'No' }}</td>
      <td>{{ 'Yes' if i.hardware_adjusted else 'No' }}</td>
      <td>{{ 'Yes' if i.joints_sealed else 'No' }}</td>
      <td>{{ 'Yes' if i.site_cleaned else 'No' }}</td>
      <td>{{ 'Passed' if i.is_passed else 'Not passed' }}</td>
    </tr>
    {% endfor %}
  </table>

  {% for title, photos in photo_groups %}
  <h2>{{ title }}</h2>
  {% for uri in photos %}<img class="photo" src="{{ uri }}">{% else %}<div>No photos uploaded.</div>{% endfor %}
  {% endfor %}

  {% if inst.handover_notes %}
  <h2>Handover notes</h2>
  <div class="box">{{ inst.handover_notes }}</div>
  {% endif %}

  <h2>Customer sign-off</h2>
  <table class="kv">
    <tr><td class="k">Signed by</td><td>{{ inst.signed_by or '—' }}</td></tr>
    <tr><td class="k">Verified</td><td>{{ signed_at or '—' }}</td></tr>
    <tr><td class="k">Warranty start</td><td>{{ warranty_start or 'Not yet registered' }}</td></tr>
  </table>
</body>
</html>"""


def build_installation_pdf(tenant_id: int, installation_id: int) -> tuple[str, bytes]:
    inst = Installation.query.filter_by(id=installation_id, tenant_id=tenant_id).first()
    if not inst:
        raise LookupError('Installation not found.')
    if inst.status != InstallationStatus.COMPLETED:
        raise ValueError('The completion report is available after sign-off.')

    order = inst.order
    tenant = db.session.get(Tenant, tenant_id)
    lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
    warranty = get_warranty_for_order(tenant_id, order.id)

    photo_groups = [
        (title, [u for u in (_file_uri(p) for p in paths) if u])
        for title, paths in (('Before installation', inst.photos_before_list),
                             ('After installation', inst.photos_after_list))
    ]
    contact = [getattr(tenant, a, None) for a in ('address', 'phone', 'contact_email')]

    html_str = render_template_string(
        _HTML,
        tenant_name=(tenant.name if tenant and tenant.name else 'FenestraOne'),
        tenant_contact=' · '.join(c for c in contact if c),
        logo_uri=_file_uri(getattr(tenant, 'logo_path', None)),
        inst=inst,
        order=order,
        lead=lead,
        photo_groups=photo_groups,
        completed=_fmt_date(inst.completed_at),
        signed_at=_fmt_date(inst.customer_signoff_at),
        warranty_start=_fmt_date(warranty.warranty_start_date) if warranty else None,
        generated=datetime.utcnow().strftime('%d %b %Y %H:%M UTC'),
    )

    from weasyprint import HTML
    pdf_bytes = HTML(string=html_str).write_pdf()
    return f'{inst.install_number}_completion_report.pdf', pdf_bytes
