from ...extensions import db
from ...repositories import lead_repo, customer_repo
from ...models.lead import LeadStatus, FollowUpStatus, PropertyType
from . import customer_service


def get_lead(tenant_id: int, lead_id: int):
    return lead_repo.get_by_id(tenant_id, lead_id)


def list_leads(tenant_id: int, status: str | None = None, assigned_to: int | None = None):
    return lead_repo.list_all(tenant_id, status=status, assigned_to=assigned_to)


def create_lead(tenant_id: int, customer_name: str, phone=None, email=None, **fields):
    """Capture a new enquiry. De-dupes against existing open leads by phone/email."""
    if not customer_name or not customer_name.strip():
        raise ValueError('Customer name is required')
    if not phone and not email:
        raise ValueError('At least one of phone or email is required')
    if fields.get('property_type') not in PropertyType.ALL:
        raise ValueError('Property type is required: residential or commercial')
    # Only the SAME enquiry (same contact + product interest + project) is a
    # duplicate. A returning customer with a new project becomes a normal lead
    # attached to their existing customer record.
    duplicate = lead_repo.find_open_duplicate(
        tenant_id, phone, email,
        product_interest=fields.get('product_interest'),
        project_name=fields.get('project_name'),
    )

    customer_id = None
    if duplicate:
        customer_id = duplicate.customer_id
    else:
        existing_customer = customer_repo.find_by_phone_or_email(tenant_id, phone, email)
        if existing_customer:
            customer_id = existing_customer.id

    lead = lead_repo.create(
        tenant_id=tenant_id,
        customer_name=customer_name.strip(),
        phone=phone,
        email=email,
        status=LeadStatus.NEW,
        duplicate_of_lead_id=duplicate.id if duplicate else None,
        customer_id=customer_id,
        **fields,
    )
    db.session.commit()
    from flask import current_app
    try:
        from ...models.tenant import Tenant
        from .email_service import send_email
        tenant = db.session.get(Tenant, tenant_id)
        if tenant and tenant.contact_email:
            send_email(
                tenant,
                tenant.contact_email,
                f'New lead: {lead.customer_name}',
                f'<p>New lead {lead.job_id} was created for {lead.customer_name}.</p>',
            )
    except Exception as exc:
        current_app.logger.warning('New lead notification failed for lead %s: %s', lead.id, exc)
    return lead


def assign_lead(tenant_id: int, lead_id: int, user_id: int):
    """Approval gate: valid phone/email before an owner can be assigned."""
    lead = lead_repo.get_by_id(tenant_id, lead_id)
    if not lead:
        raise LookupError('Lead not found')
    if lead.status in (LeadStatus.DUPLICATE, LeadStatus.INVALID, LeadStatus.DISQUALIFIED):
        raise ValueError(f'Cannot assign a lead in status {lead.status}')
    if not lead.phone and not lead.email:
        raise ValueError('Lead must have a valid phone or email before assignment')

    from ...models.user import User, UserRole
    assignee = User.query.filter_by(
        id=user_id, tenant_id=tenant_id, role=UserRole.ADMIN, is_active=True
    ).first()
    if not assignee:
        raise ValueError('Lead can only be assigned to an active Admin.')

    fields = {'assigned_to': user_id}
    if lead.follow_up_status != FollowUpStatus.QUALIFIED:
        fields['follow_up_status'] = FollowUpStatus.IN_PROGRESS
    lead_repo.update(lead, **fields)
    db.session.commit()
    return lead


def mark_invalid(tenant_id: int, lead_id: int, reason: str | None = None):
    lead = lead_repo.get_by_id(tenant_id, lead_id)
    if not lead:
        raise LookupError('Lead not found')
    lead_repo.update(lead, status=LeadStatus.DISQUALIFIED, lost_reason=reason)
    db.session.commit()
    return lead


def mark_duplicate(tenant_id: int, lead_id: int, duplicate_of_lead_id: int):
    lead = lead_repo.get_by_id(tenant_id, lead_id)
    target = lead_repo.get_by_id(tenant_id, duplicate_of_lead_id)
    if not lead or not target:
        raise LookupError('Lead not found')
    lead_repo.update(lead, duplicate_of_lead_id=target.id, customer_id=target.customer_id)
    db.session.commit()
    return lead

def mark_contacted(tenant_id: int, lead_id: int):
    """PRD p10: Admin has reached out to the customer at least once."""
    lead = lead_repo.get_by_id(tenant_id, lead_id)
    if not lead:
        raise LookupError('Lead not found')
    if (lead.status not in (LeadStatus.NEW, LeadStatus.ASSIGNED, LeadStatus.CONTACTED)
            or lead.follow_up_status in (FollowUpStatus.QUALIFIED, FollowUpStatus.LOST)):
        raise ValueError(f'Cannot mark a lead in status {lead.status} as Contacted')
    lead_repo.update(lead, status=LeadStatus.CONTACTED)
    db.session.commit()
    return lead
def qualify_lead(tenant_id: int, lead_id: int):
    """Approval gate: FUP-QUALIFIED -> deduped/created Customer record."""
    lead = lead_repo.get_by_id(tenant_id, lead_id)
    if not lead:
        raise LookupError('Lead not found')
    if lead.status not in (LeadStatus.NEW, LeadStatus.ASSIGNED,
                           LeadStatus.CONTACTED, LeadStatus.QUALIFIED):
        raise ValueError(f'Cannot qualify a lead in status {lead.status_label}')
    customer = customer_service.find_or_create_from_lead(tenant_id, lead)
    lead_repo.update(lead, status=LeadStatus.QUALIFIED,
                      follow_up_status=FollowUpStatus.QUALIFIED, customer_id=customer.id)
    db.session.commit()
    if not lead.project_id:
        try:
            from flask_login import current_user
            from . import project_link_service
            creator_id = (
                current_user.id
                if getattr(current_user, 'is_authenticated', False)
                else lead.assigned_to
            )
            if creator_id:
                project_link_service.attach_lead_to_project(tenant_id, lead_id, creator_id)
        except Exception as exc:
            db.session.rollback()
            from flask import current_app
            current_app.logger.exception('Auto-create configuration failed for lead %s', lead_id)
            raise ValueError('Lead is Qualified, but the configuration could not be created. '
                             'Mark it Qualified again to retry.') from exc
            db.session.rollback()
            from flask import current_app
            current_app.logger.warning('Auto-create configuration failed for lead %s: %s', lead_id, exc)
    from flask import current_app
    try:
        from ...models.tenant import Tenant
        from .email_service import send_email
        tenant = db.session.get(Tenant, tenant_id)
        if tenant and tenant.contact_email:
            send_email(
                tenant,
                tenant.contact_email,
                f'Lead qualified: {lead.customer_name}',
                f'<p>Lead {lead.job_id} ({lead.customer_name}) was marked Qualified. '
                f'Configuration can now begin.</p>',
            )
    except Exception as exc:
        current_app.logger.warning('Lead qualified notification failed for lead %s: %s', lead.id, exc)
    return lead


def set_follow_up_status(tenant_id: int, lead_id: int, follow_up_status: str, lost_reason: str | None = None):
    if follow_up_status not in FollowUpStatus.ALL:
        raise ValueError(f'Invalid follow-up status: {follow_up_status}')
    lead = lead_repo.get_by_id(tenant_id, lead_id)
    if not lead:
        raise LookupError('Lead not found')
    if follow_up_status == FollowUpStatus.QUALIFIED:
        return qualify_lead(tenant_id, lead_id)
    if follow_up_status == FollowUpStatus.LOST and not lost_reason:
        raise ValueError('lost_reason is required when closing a lead as FUP-LOST')

    fields = {'follow_up_status': follow_up_status}
    if follow_up_status == FollowUpStatus.LOST:
        fields['status'] = LeadStatus.DISQUALIFIED
    if lost_reason:
        fields['lost_reason'] = lost_reason
    lead_repo.update(lead, **fields)
    db.session.commit()
    return lead


def update_lead(tenant_id: int, lead_id: int, **fields):
    lead = lead_repo.get_by_id(tenant_id, lead_id)
    if not lead:
        raise LookupError('Lead not found')
    lead_repo.update(lead, **fields)
    db.session.commit()
    return lead


def delete_lead(tenant_id: int, lead_id: int):
    lead = lead_repo.get_by_id(tenant_id, lead_id)
    if not lead:
        raise LookupError('Lead not found')
    lead_repo.delete(lead)
    db.session.commit()
