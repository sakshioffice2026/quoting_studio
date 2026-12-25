"""
Survey Report PDF via ReportLab (PRD p.15, p.22).
Contents: company branding, Job ID, customer details, quoted vs actual
dimensions, site photos, surveyor notes, outcome flag and surveyor signature.
"""
import logging
from datetime import datetime
from pathlib import Path

from flask import current_app

from ...extensions import db
from ...models.lead import Lead
from ...models.survey import SurveyFlag
from ...models.tenant import Tenant
from . import survey_service

logger = logging.getLogger(__name__)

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

        from io import BytesIO
    from urllib.parse import urlparse
    from urllib.request import url2pathname
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    h1, h2 = styles['Heading1'], styles['Heading2']
    body = ParagraphStyle('body', parent=styles['Normal'], fontSize=9, leading=12)
    width = A4[0] - 28 * mm

    def val(v):
        return '—' if v is None or v == '' else v

    def para(v):
        return Paragraph(escape(str(val(v))).replace('\n', '<br/>'), body)

    def table(rows, widths, grid=True):
        t = Table([[para(c) for c in row] for row in rows],
                  colWidths=[width * w for w in widths], repeatRows=1 if grid else 0)
        style = [('VALIGN', (0, 0), (-1, -1), 'TOP')]
        if grid:
            style += [('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#bbbbbb')),
                      ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f0ece2'))]
        t.setStyle(TableStyle(style))
        return t

    def picture(source, max_w, max_h):
        try:
            if isinstance(source, str):
                source = url2pathname(urlparse(source).path)
            ImageReader(source).getSize()
            if hasattr(source, 'seek'):
                source.seek(0)
            return Image(source, width=max_w, height=max_h, kind='proportional')
        except Exception:
            logger.warning('Skipping unreadable image in survey %s report', survey.id)
            return None

    story = []
    logo_uri = _file_uri(getattr(tenant, 'logo_path', None))
    logo = picture(logo_uri, 55 * mm, 18 * mm) if logo_uri else None
    if logo:
        logo.hAlign = 'LEFT'
        story.append(logo)
    for line in (tenant.name if tenant and tenant.name else 'FenestraOne',
                 getattr(tenant, 'address', None),
                 getattr(tenant, 'phone', None),
                 tenant.contact_email if tenant else None):
        if line:
            story.append(para(line))

    generated = datetime.utcnow().strftime('%d %b %Y %H:%M UTC')
    story += [
        Paragraph('Survey Report', h1),
        para(f"Job {val(survey.job_id)} · Survey #{survey.id} · Generated {generated}"),
        Spacer(1, 4 * mm),
        table([
            ['Customer', lead.customer_name if lead else None],
            ['Phone', lead.phone if lead else None],
            ['Email', lead.email if lead else None],
            ['Site address', getattr(lead, 'project_address', None) if lead else None],
            ['Surveyor', survey.surveyor_name],
            ['Visit date', survey.scheduled_date.strftime('%d %b %Y %H:%M') if survey.scheduled_date else None],
            ['Report date', survey.completed_date.strftime('%d %b %Y') if survey.completed_date else None],
            ['Outcome', SurveyFlag.LABELS.get(survey.flag) if survey.flag else 'Not yet submitted'],
        ], [0.22, 0.78], grid=False),
    ]

    rows = [['Opening', 'Quoted W × H × D', 'Actual W × H × D', 'Width diff', 'Height diff', 'Depth diff']]
    for r in comparison:
        rows.append([
            f"{r['label']} ({r['unmatched']})" if r['unmatched'] else r['label'],
            ' × '.join(str(val(r[k])) for k in ('quoted_width', 'quoted_height', 'quoted_depth')),
            ' × '.join(str(val(r[k])) for k in ('actual_width', 'actual_height', 'actual_depth')),
            *[f'{r[k]:+g}' if r[k] is not None else None
              for k in ('delta_width', 'delta_height', 'delta_depth')],
        ])
    story += [Paragraph('Quoted vs actual dimensions (mm)', h2),
              table(rows, [0.25, 0.21, 0.21, 0.11, 0.11, 0.11])]

    rows = [['Opening', 'Room', 'Wall (mm)', 'Sill (mm)', 'Issues', 'Notes']]
    for o in openings:
        issues = ', '.join(o.site_issue_flag_list) or '—'
        if o.issues_accepted_at:
            issues += (f"\nAccepted, recorded by {val(o.issues_accepted_name)}, "
                       f"{o.issues_accepted_at.strftime('%d %b %Y')}")
        rows.append([o.opening_label, o.location_room, o.wall_thickness_mm,
                     o.sill_height_mm, issues, o.site_condition_notes])
    story += [Paragraph('Site conditions by opening', h2),
              table(rows, [0.18, 0.14, 0.11, 0.11, 0.22, 0.24])]

    notes = [['Site constraints', survey.site_constraints],
             ['Structural notes', survey.structural_notes],
             ['Installation notes', survey.installation_notes],
             ['Adjustment notes', survey.adjustment_notes]]
    if survey.notes:
        notes.append(['General notes', survey.notes])
    story += [Paragraph('Surveyor notes', h2), table(notes, [0.22, 0.78], grid=False)]

    images = [i for i in (picture(uri, 56 * mm, 42 * mm) for uri in photos) if i]
    if images:
        cells = [images[n:n + 3] for n in range(0, len(images), 3)]
        cells[-1] += [''] * (3 - len(cells[-1]))
        story += [Paragraph('Site photographs', h2), Table(cells, colWidths=[width / 3] * 3)]

    story.append(Spacer(1, 10 * mm))
    signature = None
    if survey.surveyor_signature:
        import base64
        try:
            data = base64.b64decode(survey.surveyor_signature.split(',', 1)[1])
            signature = picture(BytesIO(data), 70 * mm, 25 * mm)
        except (IndexError, ValueError):
            logger.warning('Invalid signature on survey %s', survey.id)
    if signature:
        signature.hAlign = 'LEFT'
        story.append(signature)
    else:
        story.append(Spacer(1, 14 * mm))
    caption = f"Surveyor signature — {survey.surveyor_name or ''}"
    if survey.signed_at:
        caption += f" · signed {survey.signed_at.strftime('%d %b %Y %H:%M')} UTC"
    story += [para('_' * 40), para(caption)]

    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
                      topMargin=14 * mm, bottomMargin=14 * mm).build(story)
    pdf_bytes = buffer.getvalue()
    ref = survey.job_id or f'survey_{survey.id}'
    return f'{ref}_survey_report.pdf', pdf_bytes
