"""
Survey Report PDF via WeasyPrint (PRD p.15, p.22).
Contents: company branding, Job ID, customer details, quoted vs actual
dimensions, site photos, surveyor notes, outcome flag and surveyor signature.
"""
import logging
from datetime import datetime
from pathlib import Path

from flask import current_app, render_template_string

from ...extensions import db
from ...models.lead import Lead
from ...models.survey import SurveyFlag
from ...models.tenant import Tenant
from . import survey_service

logger = logging.getLogger(__name__)

_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  @page { size: A4; margin: 14mm; }
  body { font-family: Arial, Helvetica, sans-serif; font-size: 10pt; color: #222; }
  .head { display: table; width: 100%; margin-bottom: 10px; }
  .head .l, .head .r { display: table-cell; vertical-align: top; }
  .head .r { text-align: right; color: #555; font-size: 9pt; }
  .logo { max-height: 18mm; max-width: 55mm; }
  h1 { font-size: 16pt; margin: 6px 0 2px 0; }
  h2 { font-size: 11pt; margin: 16px 0 6px 0; border-bottom: 1px solid #bbb; padding-bottom: 3px; }
  .sub { color: #666; margin-bottom: 8px; }
  table { width: 100%; border-collapse: collapse; }
  th, td { border: 1px solid #bbb; padding: 4px 6px; text-align: left; vertical-align: top; font-size: 9pt; }
  th { background: #f0ece2; }
  .kv td { border: none; padding: 2px 6px 2px 0; }
  .kv td.k { color: #666; width: 32mm; }
  .flag { display: inline-block; padding: 2px 8px; border: 1px solid #999; font-weight: bold; }
  .delta { color: #b00020; font-weight: bold; }
  .notes { white-space: pre-wrap; }
  .photos img { max-width: 56mm; max-height: 42mm; margin: 0 6px 6px 0; border: 1px solid #ccc; }
  .sign { margin-top: 28px; }
  .sign .line { border-bottom: 1px solid #444; width: 70mm; height: 14mm; }
  .sign .cap { color: #666; font-size: 9pt; margin-top: 3px; }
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

  <h1>Survey Report</h1>
  <div class="sub">Job {{ job_ref or '—' }} · Survey #{{ survey.id }} · Generated {{ generated }}</div>

  <table class="kv">
    <tr><td class="k">Customer</td><td>{{ customer_name or '—' }}</td></tr>
    <tr><td class="k">Site address</td><td>{{ site_address or '—' }}</td></tr>
    <tr><td class="k">Surveyor</td><td>{{ survey.surveyor_name or '—' }}</td></tr>
    <tr><td class="k">Visit date</td><td>{{ scheduled or '—' }}</td></tr>
    <tr><td class="k">Report date</td><td>{{ completed or '—' }}</td></tr>
    <tr><td class="k">Outcome</td><td><span class="flag">{{ flag_label or 'Not yet submitted' }}</span></td></tr>
  </table>

  <h2>Quoted vs actual dimensions (mm)</h2>
  <table>
      <tr>
      <th>Opening</th><th>Quoted W × H × D</th><th>Actual W × H × D</th>
      <th>Δ Width</th><th>Δ Height</th><th>Δ Depth</th>
    </tr>
    {% for r in comparison %}
    <tr>
      <td>{{ r.label }}{% if r.unmatched %} <span class="delta">({{ r.unmatched }})</span>{% endif %}</td>
      <td>{{ r.quoted_width if r.quoted_width is not none else '—' }} × {{ r.quoted_height if r.quoted_height is not none else '—' }} × {{ r.quoted_depth if r.quoted_depth is not none else '—' }}</td>
      <td>{{ r.actual_width if r.actual_width is not none else '—' }} × {{ r.actual_height if r.actual_height is not none else '—' }} × {{ r.actual_depth if r.actual_depth is not none else '—' }}</td>
      {% for d in (r.delta_width, r.delta_height, r.delta_depth) %}
      <td class="{{ 'delta' if d not in (none, 0) }}">{{ ('%+d' % d) if d is not none else '—' }}</td>
      {% endfor %}
    </tr>
    {% endfor %}
  </table>

  <h2>Site conditions by opening</h2>
  <table>
    <tr>
      <th>Opening</th><th>Room</th><th>Wall (mm)</th><th>Sill (mm)</th><th>Issues</th><th>Notes</th>
    </tr>
    {% for o in openings %}
    <tr>
      <td>{{ o.opening_label }}</td>
      <td>{{ o.location_room or '—' }}</td>
      <td>{{ o.wall_thickness_mm if o.wall_thickness_mm is not none else '—' }}</td>
      <td>{{ o.sill_height_mm if o.sill_height_mm is not none else '—' }}</td>
      <td>{{ o.site_issue_flag_list | join(', ') or '—' }}{% if o.issues_accepted_at %}<br><em>Accepted, recorded by {{ o.issues_accepted_name or '—' }}, {{ o.issues_accepted_at.strftime('%d %b %Y') }}</em>{% endif %}</td>
      <td class="notes">{{ o.site_condition_notes or '' }}</td>
    </tr>
    {% endfor %}
  </table>

  <h2>Surveyor notes</h2>
  <table class="kv">
    <tr><td class="k">Site constraints</td><td class="notes">{{ survey.site_constraints or '—' }}</td></tr>
    <tr><td class="k">Structural notes</td><td class="notes">{{ survey.structural_notes or '—' }}</td></tr>
    <tr><td class="k">Installation notes</td><td class="notes">{{ survey.installation_notes or '—' }}</td></tr>
    <tr><td class="k">Adjustment notes</td><td class="notes">{{ survey.adjustment_notes or '—' }}</td></tr>
    {% if survey.notes %}<tr><td class="k">General notes</td><td class="notes">{{ survey.notes }}</td></tr>{% endif %}
  </table>

  {% if photos %}
  <h2>Site photographs</h2>
  <div class="photos">
    {% for p in photos %}<img src="{{ p }}">{% endfor %}
  </div>
  {% endif %}

   <div class="sign">
    {% if survey.surveyor_signature %}
    <img src="{{ survey.surveyor_signature }}" style="display:block; width:70mm; border-bottom:1px solid #444;">
    {% else %}
    <div class="line"></div>
    {% endif %}
    <div class="cap">Surveyor signature — {{ survey.surveyor_name or '' }}{% if survey.signed_at %} · signed {{ survey.signed_at.strftime('%d %b %Y %H:%M') }} UTC{% endif %}</div>
  </div>
</body>
</html>"""


def _upload_root() -> Path:
    return Path(current_app.config['UPLOAD_FOLDER']).resolve()


def _file_uri(relative_path):
    """Return a file:// URI for a path stored relative to UPLOAD_FOLDER, or None
    if it is missing or resolves outside the uploads directory."""
    if not relative_path:
        return None
    root = _upload_root()
    full = (root / relative_path).resolve()
    try:
        full.relative_to(root)
    except ValueError:
        return None
    if not full.is_file():
        return None
    return full.as_uri()


def build_survey_pdf(tenant_id: int, survey_id: int) -> tuple[str, bytes]:
    survey = survey_service.get_survey(tenant_id, survey_id)
    if not survey:
        raise LookupError('Survey not found.')
    openings = survey.openings.all()
    if not openings:
        raise ValueError('Add at least one measured opening before generating the survey report.')

    comparison = survey_service.dimension_comparison(tenant_id, survey_id)
    tenant = db.session.get(Tenant, tenant_id)
    lead = None
    if survey.lead_id:
        lead = Lead.query.filter_by(tenant_id=tenant_id, id=survey.lead_id).first()

    photos = []
    for o in openings:
        for ref in o.photo_ref_list:
            uri = _file_uri(ref)
            if uri:
                photos.append(uri)

    html_str = render_template_string(
        _HTML,
        tenant_name=(tenant.name if tenant and tenant.name else 'FenestraOne'),
        tenant_address=getattr(tenant, 'address', None),
        tenant_phone=getattr(tenant, 'phone', None),
        tenant_email=(tenant.contact_email if tenant else ''),
        logo_uri=_file_uri(getattr(tenant, 'logo_path', None)),
        survey=survey,
        job_ref=survey.job_id,
        customer_name=(lead.customer_name if lead else None),
        site_address=(getattr(lead, 'project_address', None) if lead else None),
        scheduled=survey.scheduled_date.strftime('%d %b %Y %H:%M') if survey.scheduled_date else None,
        completed=survey.completed_date.strftime('%d %b %Y') if survey.completed_date else None,
        flag_label=SurveyFlag.LABELS.get(survey.flag, '') if survey.flag else '',
        comparison=comparison,
        openings=openings,
        photos=photos,
        generated=datetime.utcnow().strftime('%d %b %Y %H:%M UTC'),
    )

    from weasyprint import HTML
    pdf_bytes = HTML(string=html_str).write_pdf()
    ref = survey.job_id or f'survey_{survey.id}'
    return f'{ref}_survey_report.pdf', pdf_bytes
