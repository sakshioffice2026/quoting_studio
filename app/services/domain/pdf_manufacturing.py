"""
Manufacturing Export PDF via ReportLab.
Final production specification for all manufacturing jobs of one order.
"""
import logging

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
    from io import BytesIO
    from urllib.parse import urlparse
    from urllib.request import url2pathname
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Table, TableStyle

    styles = getSampleStyleSheet()
    body = ParagraphStyle('body', parent=styles['Normal'], fontSize=9, leading=12)
    cell = ParagraphStyle('cell', parent=body, fontSize=7, leading=9)
    head = ParagraphStyle('head', parent=cell, fontName='Helvetica-Bold')
    width = landscape(A4)[0] - 20 * mm

    def para(v, style=body):
        text = '' if v is None else str(v)
        return Paragraph(escape(text).replace('\n', '<br/>'), style)

    story = []
    logo_uri = _logo_uri(tenant)
    if logo_uri:
        try:
            path = url2pathname(urlparse(logo_uri).path)
            ImageReader(path).getSize()
            logo = Image(path, width=50 * mm, height=16 * mm, kind='proportional')
            logo.hAlign = 'LEFT'
            story.append(logo)
        except Exception:
            logger.warning('Skipping unreadable logo for order %s', order.id)

    for line in (tenant.name if tenant and getattr(tenant, 'name', None) else 'FenestraOne',
                 getattr(tenant, 'address', None),
                 getattr(tenant, 'phone', None),
                 getattr(tenant, 'contact_email', None)):
        if line:
            story.append(para(line))

    customer = [lead.customer_name if lead else None,
                lead.phone if lead else None,
                lead.email if lead else None,
                getattr(lead, 'project_address', None) if lead else None]
    reference = f'Order {order.order_number}'
    if jobs[0].job_id:
        reference += f' · Job {jobs[0].job_id}'
    reference += f" · Generated {datetime.utcnow().strftime('%d %b %Y %H:%M UTC')}"

    story += [
        Paragraph('Manufacturing Export', styles['Heading1']),
        para('Customer: ' + (' · '.join(v for v in customer if v) or '—')),
        para(reference),
    ]

    columns = [
        ('Job No.', 'job_number', 8), ('Opening', 'opening', 8),
        ('W × H × D (mm)', 'size', 8), ('Shape', 'shape', 6),
        ('Material / Finish', 'material', 8), ('Profile codes', 'profiles', 8),
        ('Batch ref', 'batch', 6), ('Status', 'status', 7),
        ('Planned', 'planned', 7), ('Glazing', 'glazing', 7),
        ('Finish', 'finish', 6), ('Security / Fire', 'ratings', 6),
        ('Add-ons / Hardware', 'add_ons', 8), ('Compliance', 'compliance', 7),
    ]
    data = [[para(title, head) for title, _, _ in columns]]
    data += [[para(r[key], cell) for _, key, _ in columns] for r in rows]
    table = Table(data, colWidths=[width * w / 100 for _, _, w in columns],
                  repeatRows=1, spaceBefore=4 * mm)
    table.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#bbbbbb')),
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f0ece2')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 3),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
    ]))
    story.append(table)

    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
                      topMargin=14 * mm, bottomMargin=14 * mm).build(story)
    pdf_bytes = buffer.getvalue()
    return f'{order.order_number}_manufacturing.pdf', pdf_bytes
