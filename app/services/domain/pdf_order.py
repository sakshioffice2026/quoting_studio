"""
Sales Order Confirmation PDF via ReportLab (PRD p.15, p.22).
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

    from io import BytesIO
    from urllib.parse import urlparse
    from urllib.request import url2pathname
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    font, bold = 'Helvetica', 'Helvetica-Bold'
    try:
        pdfmetrics.registerFont(TTFont('Arial', r'C:\Windows\Fonts\arial.ttf'))
        pdfmetrics.registerFont(TTFont('Arial-Bold', r'C:\Windows\Fonts\arialbd.ttf'))
        pdfmetrics.registerFontFamily('Arial', normal='Arial', bold='Arial-Bold')
        font, bold = 'Arial', 'Arial-Bold'
    except Exception:
        logger.warning('Arial not available; some currency symbols may not render')

    styles = getSampleStyleSheet()
    body = ParagraphStyle('body', parent=styles['Normal'], fontName=font, fontSize=10, leading=14)
    h1 = ParagraphStyle('h1', parent=styles['Heading1'], fontName=bold)
    h2 = ParagraphStyle('h2', parent=styles['Heading2'], fontName=bold, fontSize=11)
    total = ParagraphStyle('total', parent=body, fontName=bold, fontSize=14, leading=18)
    width = A4[0] - 32 * mm

    def para(v, style=body):
        text = '—' if v is None or v == '' else str(v)
        return Paragraph(escape(text).replace('\n', '<br/>'), style)

    def kv(rows):
        t = Table([[para(k), para(v)] for k, v in rows], colWidths=[42 * mm, width - 42 * mm])
        t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                               ('LEFTPADDING', (0, 0), (-1, -1), 0)]))
        return t

    def box(v):
        t = Table([[para(v)]], colWidths=[width])
        t.setStyle(TableStyle([('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#bbbbbb'))]))
        return t

    story = []
    logo_uri = _file_uri(getattr(tenant, 'logo_path', None))
    if logo_uri:
        try:
            path = url2pathname(urlparse(logo_uri).path)
            ImageReader(path).getSize()
            logo = Image(path, width=55 * mm, height=18 * mm, kind='proportional')
            logo.hAlign = 'LEFT'
            story.append(logo)
        except Exception:
            logger.warning('Skipping unreadable logo for order %s', order.id)

    for line in (tenant.name if tenant and tenant.name else 'FenestraOne',
                 getattr(tenant, 'address', None),
                 getattr(tenant, 'phone', None),
                 tenant.contact_email if tenant else None):
        if line:
            story.append(para(line))

    generated = datetime.utcnow().strftime('%d %b %Y %H:%M UTC')
    story += [
        Paragraph('Sales Order Confirmation', h1),
        para(f"Order {order.order_number} · Job {order.job_id or '—'} · Generated {generated}"),
        Paragraph('Customer', h2),
        kv([('Name', lead.customer_name if lead else None),
            ('Phone', lead.phone if lead else None),
            ('Email', lead.email if lead else None),
            ('Site address', getattr(lead, 'project_address', None) if lead else None)]),
    ]

    details = [('Order reference', order.order_number)]
    if order.contract_ref:
        details.append(('Contract reference', order.contract_ref))
    details += [('Quotation', quotation.quotation_number if quotation else None),
                ('Status', order.status_label)]
    if order.order_confirmed_at:
        confirmed = _fmt_date(order.order_confirmed_at)
        if order.order_confirmed_by_name:
            confirmed += f' by {order.order_confirmed_by_name}'
        details.append(('Confirmed', confirmed))

    story += [
        Paragraph('Order details', h2),
        kv(details),
        Paragraph('Final price', h2),
        para(price, total),
        Paragraph('Payment terms', h2),
        box(order.payment_terms),
        Paragraph('Delivery &amp; installation timeline', h2),
        kv([('Delivery window', delivery_window),
            ('Promised delivery', _fmt_date(order.promised_delivery_date))]),
    ]
    if order.notes:
        story += [Paragraph('Notes', h2), box(order.notes)]
    story += [Spacer(1, 8 * mm),
              para('This document confirms the commercial terms of the order referenced above.')]

    buffer = BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                      topMargin=16 * mm, bottomMargin=16 * mm).build(story)
    pdf_bytes = buffer.getvalue()
    return f'{order.order_number}_order_confirmation.pdf', pdf_bytes
