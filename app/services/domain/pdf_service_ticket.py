"""
Service Ticket Summary PDF via ReportLab (PRD p.18, p.22) - Admin internal use.
Contents: company branding, Job ID, customer details, ticket details,
resolution notes, communication log and attachments.
"""
import logging
import os
from datetime import datetime
from io import BytesIO
from urllib.parse import urlparse
from urllib.request import url2pathname
from xml.sax.saxutils import escape

from flask import current_app

from ...extensions import db
from ...models.amc import ServiceTicket, TicketMessage
from ...models.lead import Lead
from ...models.order import Order
from ...models.tenant import Tenant
from .pdf_order import _file_uri

logger = logging.getLogger(__name__)

_IMAGE_TYPES = {'.jpg', '.jpeg', '.png', '.webp'}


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

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Table, TableStyle

    font, bold = 'Helvetica', 'Helvetica-Bold'
    try:
        pdfmetrics.registerFont(TTFont('Arial', r'C:\Windows\Fonts\arial.ttf'))
        pdfmetrics.registerFont(TTFont('Arial-Bold', r'C:\Windows\Fonts\arialbd.ttf'))
        pdfmetrics.registerFontFamily('Arial', normal='Arial', bold='Arial-Bold')
        font, bold = 'Arial', 'Arial-Bold'
    except Exception:
        logger.warning('Arial not available; using Helvetica')

    styles = getSampleStyleSheet()
    body = ParagraphStyle('body', parent=styles['Normal'], fontName=font, fontSize=10, leading=14)
    h1 = ParagraphStyle('h1', parent=styles['Heading1'], fontName=bold)
    h2 = ParagraphStyle('h2', parent=styles['Heading2'], fontName=bold, fontSize=11)
    boxed = ParagraphStyle('boxed', parent=body, borderWidth=0.5, borderPadding=6,
                           borderColor=colors.HexColor('#bbbbbb'),
                           leftIndent=6, rightIndent=6, spaceBefore=6, spaceAfter=6)
    width = A4[0] - 32 * mm

    def para(value, style=body):
        text = '—' if value is None or value == '' else str(value)
        return Paragraph(escape(text).replace('\n', '<br/>'), style)

    def kv(rows):
        table = Table([[para(k), para(v)] for k, v in rows], colWidths=[42 * mm, width - 42 * mm])
        table.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                   ('LEFTPADDING', (0, 0), (-1, -1), 0)]))
        return table

    def picture(path, max_width, max_height):
        try:
            ImageReader(path).getSize()
            image = Image(path, width=max_width, height=max_height, kind='proportional')
            image.hAlign = 'LEFT'
            return image
        except Exception:
            logger.warning('Skipping unreadable image %s for ticket %s', path, ticket.id)
            return None

    story = []

    logo_uri = _file_uri(getattr(tenant, 'logo_path', None))
    if logo_uri:
        logo = picture(url2pathname(urlparse(logo_uri).path), 55 * mm, 18 * mm)
        if logo:
            story.append(logo)

    for line in (tenant.name if tenant and tenant.name else 'FenestraOne',
                 getattr(tenant, 'address', None),
                 getattr(tenant, 'phone', None),
                 tenant.contact_email if tenant else None):
        if line:
            story.append(para(line))

    generated = datetime.utcnow().strftime('%d %b %Y %H:%M UTC')
    scheduled = ticket.scheduled_date.strftime('%d %b %Y') if ticket.scheduled_date else None
    resolved = _fmt(ticket.resolved_at)
    if ticket.resolved_by:
        resolved = f'{resolved} by {ticket.resolved_by}'

    story += [
        para('Service Ticket Summary', h1),
        para(f"Ticket {ticket.ticket_number} · Job {ticket.job_id or '—'} · "
             f'Generated {generated} · Internal use'),
        para('Customer', h2),
        kv([('Name', lead.customer_name if lead else None),
            ('Phone', lead.phone if lead else None),
            ('Email', lead.email if lead else None),
            ('Site address', getattr(lead, 'project_address', None))]),
        para('Ticket details', h2),
        kv([('Order', order.order_number if order else None),
            ('Title', ticket.title),
            ('Issue type', ticket.issue_type or ticket.service_type),
            ('Priority', ticket.priority),
            ('Status', ticket.status_label),
            ('Coverage', ticket.coverage),
            ('Raised by', ticket.reported_by),
            ('Opened', _fmt(ticket.opened_at)),
            ('Technician', ticket.technician_name),
            ('Scheduled', scheduled),
            ('Resolved', resolved)]),
        para('Description', h2),
        para(ticket.description, boxed),
        para('Resolution notes', h2),
        para(ticket.resolution_notes, boxed),
        para('Communication log', h2),
    ]

    for message in messages:
        note = f' [attachment: {message.attachment_path}]' if message.attachment_path else ''
        sender = message.sender_name or message.sender_type
        story.append(para(f'{_fmt(message.created_at)} (UTC) · {sender}', h2))
        story.append(para(f"{message.message or ''}{note}"))
    if not messages:
        story.append(para('No messages.'))

    folder = os.path.join(current_app.config['UPLOAD_FOLDER'], 'ticket_files', str(ticket.id))
    files = sorted(os.listdir(folder)) if os.path.isdir(folder) else []
    if files:
        story.append(para('Attachments', h2))
    for name in files:
        story.append(para(name))
        if os.path.splitext(name)[1].lower() in _IMAGE_TYPES:
            image = picture(os.path.join(folder, name), width, 110 * mm)
            if image:
                story.append(image)

    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                      topMargin=16 * mm, bottomMargin=16 * mm).build(story)
    return f'{ticket.ticket_number}_summary.pdf', buffer.getvalue()