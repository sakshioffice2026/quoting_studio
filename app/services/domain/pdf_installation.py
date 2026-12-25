"""
Installation Completion Report PDF via ReportLab (PRD p.17, p.22).
Contents: branding, Job ID, customer details, checklist, before/after photos,
customer sign-off confirmation and warranty start date.
Pure Python: no GTK/Pango libraries required.
"""
import io
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from flask import current_app

from ...extensions import db
from ...models.installation import Installation, InstallationStatus
from ...models.lead import Lead
from ...models.tenant import Tenant
from .amc_service import get_warranty_for_order


def _fmt_date(value):
    return value.strftime('%d %b %Y') if value else None


def _upload_path(relative_path):
    """Absolute path of a file inside UPLOAD_FOLDER, or None."""
    if not relative_path:
        return None
    root = Path(current_app.config['UPLOAD_FOLDER']).resolve()
    full = (root / relative_path).resolve()
    try:
        full.relative_to(root)
    except ValueError:
        return None
    return full if full.is_file() else None


def _image(path, max_width, max_height):
    """Upright, size-reduced flowable that keeps the aspect ratio, or None."""
    if not path:
        return None
    from PIL import Image as PILImage, ImageOps
    from reportlab.platypus import Image
    try:
        with PILImage.open(path) as source:
            picture = ImageOps.exif_transpose(source).convert('RGBA')
        picture.thumbnail((1200, 1200))
        flat = PILImage.new('RGB', picture.size, 'white')
        flat.paste(picture, mask=picture.getchannel('A'))
        buf = io.BytesIO()
        flat.save(buf, format='JPEG', quality=85)
        buf.seek(0)
    except Exception as exc:
        current_app.logger.warning('Report image skipped (%s): %s', path, exc)
        return None
    scale = min(max_width / flat.width, max_height / flat.height)
    return Image(buf, width=flat.width * scale, height=flat.height * scale)


def build_installation_pdf(tenant_id: int, installation_id: int) -> tuple[str, bytes]:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    inst = Installation.query.filter_by(id=installation_id, tenant_id=tenant_id).first()
    if not inst:
        raise LookupError('Installation not found.')
    if inst.status != InstallationStatus.COMPLETED:
        raise ValueError('The completion report is available after sign-off.')

    order = inst.order
    tenant = db.session.get(Tenant, tenant_id)
    lead = Lead.query.filter_by(tenant_id=tenant_id, project_id=order.project_id).first()
    warranty = get_warranty_for_order(tenant_id, order.id)

    styles = getSampleStyleSheet()
    normal = ParagraphStyle('body', parent=styles['Normal'], fontSize=9.5, leading=12)
    muted = ParagraphStyle('muted', parent=normal, textColor=colors.HexColor('#666666'))
    title = ParagraphStyle('title', parent=styles['Heading1'], fontSize=16, spaceAfter=2)
    heading = ParagraphStyle('heading', parent=styles['Heading2'], fontSize=11,
                             spaceBefore=12, spaceAfter=6)

    def text(value, style=normal):
        safe = escape(str(value if value not in (None, '') else '—'))
        return Paragraph(safe.replace('\n', '<br/>'), style)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, title=f'Installation Completion Report {inst.install_number}',
        leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
    )

    def key_values(rows):
        table = Table([[text(k, muted), text(v)] for k, v in rows],
                      colWidths=[42 * mm, doc.width - 42 * mm], hAlign='LEFT')
        table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ]))
        return table

    story = []
    logo = _image(_upload_path(getattr(tenant, 'logo_path', None)), 55 * mm, 18 * mm)
    if logo:
        logo.hAlign = 'LEFT'
        story.append(logo)
    contact = [getattr(tenant, a, None) for a in ('address', 'phone', 'contact_email')]
    story += [
        text(tenant.name if tenant and tenant.name else 'FenestraOne'),
        text(' · '.join(c for c in contact if c), muted),
        Paragraph('Installation Completion Report', title),
        text(f'{inst.install_number} · Order {order.order_number} · '
             f'Job {inst.job_id or order.job_id or "—"} · '
             f'Generated {datetime.utcnow().strftime("%d %b %Y %H:%M UTC")}', muted),
        Paragraph('Customer', heading),
        key_values([
            ('Name', lead.customer_name if lead else None),
            ('Phone', lead.phone if lead else None),
            ('Email', lead.email if lead else None),
            ('Site address', inst.installation_address),
            ('Installer', inst.installer_name or inst.team_lead_name),
            ('Completed', _fmt_date(inst.completed_at)),
        ]),
        Paragraph('Checklist', heading),
    ]

    def yes_no(flag):
        return 'Yes' if flag else 'No'

    rows = [['Opening', 'Fitted', 'Hardware', 'Joints sealed', 'Site cleaned', 'Test']]
    for item in inst.items:
        rows.append([
            text(item.opening.label if item.opening else item.opening_id),
            yes_no(item.fitted), yes_no(item.hardware_adjusted),
            yes_no(item.joints_sealed), yes_no(item.site_cleaned),
            'Passed' if item.is_passed else 'Not passed',
        ])
    checklist = Table(rows, repeatRows=1, hAlign='LEFT',
                      colWidths=[doc.width - 115 * mm] + [23 * mm] * 5)
    checklist.setStyle(TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#BBBBBB')),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    story.append(checklist)

    cell = doc.width / 3
    for label, paths in (('Before installation', inst.photos_before_list),
                         ('After installation', inst.photos_after_list)):
        story.append(Paragraph(label, heading))
        images = [img for img in (_image(_upload_path(p), cell - 4 * mm, 55 * mm)
                                  for p in paths) if img]
        if not images:
            story.append(text('No photos uploaded.'))
            continue
        grid = [images[i:i + 3] for i in range(0, len(images), 3)]
        grid[-1] += [''] * (3 - len(grid[-1]))
        photos = Table(grid, colWidths=[cell] * 3, hAlign='LEFT')
        photos.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP')]))
        story.append(photos)

    if inst.handover_notes:
        story += [Paragraph('Handover notes', heading), text(inst.handover_notes)]

    story += [
        Paragraph('Customer sign-off', heading),
        key_values([
            ('Signed by', inst.signed_by),
            ('Admin override (no OTP)'
             if 'Signed off without OTP by admin #' in (inst.handover_notes or '')
             else 'Verified', _fmt_date(inst.customer_signoff_at)),
            ('Warranty start', _fmt_date(warranty.warranty_start_date)
             if warranty else 'Not yet registered'),
        ]),
        Spacer(1, 4 * mm),
    ]

    doc.build(story)
    return f'{inst.install_number}_completion_report.pdf', buf.getvalue()
