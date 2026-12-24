"""
PDF quote generation via ReportLab.
Full A4 layout.
"""
import logging


logger = logging.getLogger(__name__)


def _load_visuals(window_lines):
    try:
        from ..quote_visuals import MAX_VISUALS, _data_uri, _jpeg_bytes, _safe_path
        from ...models import Visualisation

        visuals = []
        for line in window_lines or []:
            if len(visuals) >= MAX_VISUALS:
                break
            window = line.get('window') if isinstance(line, dict) else None
            if window is None:
                continue

            vis = (Visualisation.query.filter_by(window_id=window.id)
                   .filter(Visualisation.rendered_path.isnot(None))
                   .order_by(Visualisation.created_at.desc()).first())
            if vis is None:
                continue

            after_path = _safe_path(vis.rendered_path)
            after = _jpeg_bytes(after_path) if after_path else None
            if after is None:
                continue

            before = None
            before_path = _safe_path(vis.photo_path)
            if before_path:
                before = _jpeg_bytes(before_path)

            visuals.append({
                'label':      getattr(window, 'label', None) or 'Window',
                'after_uri':  _data_uri(after),
                'before_uri': _data_uri(before) if before else None,
            })
        return visuals
    except Exception as exc:
        logger.warning('Quote visuals skipped: %s', exc)
        return []


def _get(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def generate_quote_pdf(quote, project, tenant, window_lines, vat_amt) -> bytes:
    """
    Render the quote as PDF using ReportLab.
    Returns raw PDF bytes.
    Raises on failure (caller handles logging + fallback).
    """
    import base64
    from io import BytesIO
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Table, TableStyle

    try:
        font, bold = 'Helvetica', 'Helvetica-Bold'
        try:
            pdfmetrics.registerFont(TTFont('Arial', r'C:\Windows\Fonts\arial.ttf'))
            pdfmetrics.registerFont(TTFont('Arial-Bold', r'C:\Windows\Fonts\arialbd.ttf'))
            pdfmetrics.registerFontFamily('Arial', normal='Arial', bold='Arial-Bold')
            font, bold = 'Arial', 'Arial-Bold'
        except Exception:
            logger.warning('Arial not available; some currency symbols may not render')

        styles = getSampleStyleSheet()
        body = ParagraphStyle('body', parent=styles['Normal'], fontName=font, fontSize=9, leading=12)
        h1 = ParagraphStyle('h1', parent=styles['Heading1'], fontName=bold)
        h2 = ParagraphStyle('h2', parent=styles['Heading2'], fontName=bold, fontSize=11)
        width = A4[0] - 32 * mm
        currency = (tenant.currency_symbol if tenant is not None else '') or ''

        def para(value, style=body):
            text = '—' if value is None or value == '' else str(value)
            return Paragraph(escape(text).replace('\n', '<br/>'), style)

        def money(value):
            return f'{currency}{float(value or 0):,.2f}'

        def table(rows, widths, extra=()):
            result = Table([[para(c) for c in row] for row in rows],
                           colWidths=[width * w for w in widths], repeatRows=1)
            result.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LINEBELOW', (0, 0), (-1, -1), 0.5, colors.HexColor('#E2DDD0')),
                *extra,
            ]))
            return result

        story = [
            Paragraph(escape(_get(tenant, 'name') or 'FenestraOne'), h1),
            para(_get(tenant, 'contact_email')),
            para(f"{quote.quote_number} · {quote.issued_date.strftime('%d %B %Y')} · Valid for 30 days"),
            Paragraph('Prepared for', h2),
            para(_get(project, 'customer_name')),
        ]
        if _get(project, 'address'):
            story.append(para(_get(project, 'address')))

        rows = [['Item', 'Dimensions', 'Material', 'Glazing', 'Price']]
        materials, glazings = [], []
        for line in window_lines or []:
            window = _get(line, 'window')
            panes = _get(line, 'panes') or []
            openers = ', '.join(str(_get(p, 'opener_type')) for p in panes)
            label = str(_get(window, 'label') or '')
            rows.append([
                f'{label}\n{openers}' if openers else label,
                f"{_get(window, 'width_mm')} × {_get(window, 'height_mm')} mm",
                _get(window, 'material'),
                _get(panes[0], 'glazing_type') if panes else None,
                money(_get(_get(line, 'price'), 'total')),
            ])
            materials.append(_get(window, 'material'))
            glazings += [_get(p, 'glazing_type') for p in panes]

        story += [
            Paragraph('Specification', h2),
            table(rows, [0.30, 0.22, 0.18, 0.16, 0.14]),
            Paragraph('Totals', h2),
            table([['Subtotal', money(quote.subtotal)],
                   [f'VAT ({int(quote.vat_rate * 100)}%)', money(vat_amt)],
                   ['Total', money(quote.total)]], [0.75, 0.25]),
        ]

        def picture(uri):
            data = base64.b64decode(uri.split(',', 1)[1])
            return Image(BytesIO(data), width=width / 2 - 8, height=65 * mm, kind='proportional')

        visuals = _load_visuals(window_lines)
        if visuals:
            story.append(Paragraph('Your windows, visualised', h2))
        for visual in visuals:
            cells, captions = [], []
            if visual['before_uri']:
                cells.append(picture(visual['before_uri']))
                captions.append(para('Before'))
            cells.append(picture(visual['after_uri']))
            captions.append(para('With new windows'))
            story += [para(visual['label']),
                      Table([cells, captions], colWidths=[width / 2] * len(cells), hAlign='LEFT')]

        names = [str(n) for n in dict.fromkeys(materials + glazings) if n]
        story += [
            Paragraph('Materials specified', h2),
            para(' · '.join(names)),
            Paragraph('This quotation is valid for 30 days from the date of issue. Prices include '
                      'supply and installation unless otherwise stated. Generated by Quoting Studio.',
                      ParagraphStyle('foot', parent=body, spaceBefore=18, textColor=colors.grey)),
        ]

        buffer = BytesIO()
        SimpleDocTemplate(buffer, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm,
                          topMargin=16 * mm, bottomMargin=16 * mm).build(story)
        pdf_bytes = buffer.getvalue()
        logger.info('PDF rendered: quote=%s size=%d bytes', quote.quote_number, len(pdf_bytes))
        return pdf_bytes

    except Exception as exc:
        logger.exception('PDF generation error for quote %s: %s', quote.quote_number, exc)
        raise
