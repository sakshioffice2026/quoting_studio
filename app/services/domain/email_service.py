import resend
from flask import current_app


def send_email(tenant, to_email: str, subject: str, html: str):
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
    return resend.Emails.send(params)
