import mimetypes
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

from flask import current_app


def _build_attachments(attachments):
    """Normalize supported attachment formats."""
    built = []

    for item in attachments or []:
        if isinstance(item, dict):
            filename = item.get('filename')
            content = item.get('content')
        else:
            filename, content = item

        if not filename or content is None:
            continue

        if isinstance(content, str):
            content = content.encode('utf-8')
        elif isinstance(content, bytearray):
            content = bytes(content)
        elif isinstance(content, list):
            content = bytes(content)

        if not isinstance(content, bytes):
            raise TypeError(
                f'Attachment content must be bytes: {filename}'
            )

        built.append((filename, content))

    return built


def _customer_opted_out(to_email: str) -> bool:
    """Check customer email preferences safely."""
    if not to_email:
        return False

    from sqlalchemy import func
    from ...models.user import User, UserRole

    if not hasattr(User, 'notify_email'):
        return False

    user = User.query.filter(
        func.lower(User.email) == to_email.strip().lower(),
        User.role == UserRole.CUSTOMER,
    ).first()

    if user is None or not hasattr(user, 'notify_email'):
        return False

    return user.notify_email is False or user.notify_email == 0


def _as_bool(value):
    if isinstance(value, bool):
        return value

    return str(value).strip().lower() in {
        '1', 'true', 'yes', 'on'
    }


def _mail_sender(tenant):
    """Choose an SMTP-compatible sender address."""
    default_sender = (
        current_app.config.get('MAIL_DEFAULT_SENDER')
        or current_app.config.get('MAIL_USERNAME')
    )

    tenant_sender = (
        getattr(tenant, 'mail_sender_email', None)
        if tenant else None
    )

    sender = default_sender or tenant_sender

    if not sender:
        raise ValueError('SMTP sender email is not configured')

    return sender, tenant_sender


def send_email(
    tenant,
    to_email: str,
    subject: str,
    html: str,
    attachments=None,
    respect_preferences: bool = False,
):
    """
    Send an HTML email using SMTP.

    Existing callers remain backward-compatible.
    Customer preference checks are optional so critical
    transactional emails and OTP messages remain unaffected.
    """

    if not to_email:
        raise ValueError('Recipient email is missing')

    if respect_preferences and _customer_opted_out(to_email):
        current_app.logger.info(
            'Email skipped (customer opted out): %s',
            subject,
        )
        return None

    mail_server = current_app.config.get('MAIL_SERVER')
    mail_port = int(current_app.config.get('MAIL_PORT', 587))
    mail_username = current_app.config.get('MAIL_USERNAME')
    mail_password = current_app.config.get('MAIL_PASSWORD')

    use_tls = _as_bool(
        current_app.config.get('MAIL_USE_TLS', True)
    )
    use_ssl = _as_bool(
        current_app.config.get('MAIL_USE_SSL', False)
    )
    suppress_send = _as_bool(
        current_app.config.get('MAIL_SUPPRESS_SEND', False)
    )

    if not mail_server:
        raise ValueError('SMTP server is not configured')

    if use_tls and use_ssl:
        raise ValueError(
            'MAIL_USE_TLS and MAIL_USE_SSL cannot both be enabled'
        )

    if bool(mail_username) != bool(mail_password):
        raise ValueError(
            'Both SMTP username and password must be configured'
        )

    sender, tenant_sender = _mail_sender(tenant)

    if suppress_send:
        names = [item.get('filename') if isinstance(item, dict) else item[0]
                 for item in attachments or []]
        current_app.logger.warning(
            'SMTP sending suppressed: %s | attachments: %s',
            subject,
            ', '.join(str(n) for n in names if n) or 'none',
        )
        return None

    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = sender
    message['To'] = to_email

    if tenant_sender and tenant_sender.lower() != sender.lower():
        message['Reply-To'] = tenant_sender

    message.set_content(
        'This email contains HTML content. Please use an HTML-compatible email client.'
    )
    message.add_alternative(html or '', subtype='html')

    for filename, content in _build_attachments(attachments):
        content_type, _ = mimetypes.guess_type(filename)

        if content_type:
            maintype, subtype = content_type.split('/', 1)
        else:
            maintype, subtype = 'application', 'octet-stream'

        message.add_attachment(
            content,
            maintype=maintype,
            subtype=subtype,
            filename=filename,
        )

    smtp_class = (
        smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
    )

    smtp_kwargs = {}

    if use_ssl:
        smtp_kwargs['context'] = __import__('ssl').create_default_context()

    with smtp_class(
        mail_server,
        mail_port,
        timeout=30,
        **smtp_kwargs,
    ) as smtp:

        if use_tls and not use_ssl:
            smtp.starttls(
                context=__import__('ssl').create_default_context()
            )

        if mail_username:
            smtp.login(mail_username, mail_password)

        refused = smtp.send_message(message)

        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)

    current_app.logger.info(
        'SMTP email sent successfully: %s',
        subject,
    )

    return {'status': 'sent'}


# Verification: python -m py_compile app/services/domain/email_service.py;
# repository-wide search must report zero Resend SDK/API/config references.