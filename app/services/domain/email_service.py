import resend
from flask import current_app


def _build_attachments(attachments):
    """Normalise attachments to Resend's format.

    Accepts an iterable of (filename, bytes) tuples or
    {'filename': str, 'content': bytes} dicts. Returns None when empty.
    """
    built = []
    for item in attachments or []:
        if isinstance(item, dict):
            filename, content = item.get('filename'), item.get('content')
        else:
            filename, content = item
        if not filename or content is None:
            continue
        if isinstance(content, (bytes, bytearray)):
            content = list(content)
        built.append({'filename': filename, 'content': content})
    return built or None


def send_email(tenant, to_email: str, subject: str, html: str, attachments=None):
    api_key = current_app.config.get('RESEND_API_KEY')
    if not api_key:
        raise ValueError('Resend API key is not set')
    if not tenant or not tenant.mail_sender_email:
        raise ValueError('Sender email is not set in company settings')
    if not to_email:
        raise ValueError('Recipient email is missing')

    resend.api_key = api_key
    params: resend.Emails.SendParams = {
        'from': tenant.mail_sender_email,
        'to': [to_email],
        'subject': subject,
        'html': html,
    }
    built = _build_attachments(attachments)
    if built:
        params['attachments'] = built
    return resend.Emails.send(params)
