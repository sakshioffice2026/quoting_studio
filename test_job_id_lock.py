"""Tests that Lead.job_id is locked once the lead is Qualified (PRD p10).

Creates two throwaway leads, checks the lock, then deletes both leads.
Existing leads are never touched.
"""
from run import app
from app.extensions import db
from app.models.lead import Lead, FollowUpStatus
from app.models.tenant import Tenant


def _new_lead(tenant_id, name):
    lead = Lead(tenant_id=tenant_id, customer_name=name, phone='9000000000')
    db.session.add(lead)
    db.session.commit()
    return lead


def run():
    results = []
    created_ids = []

    with app.app_context():
        tenant = Tenant.query.first()
        if tenant is None:
            print('FAIL: no tenant found in database')
            return

        try:
            # --- Lead A: will be Qualified -------------------------------
            lead_a = _new_lead(tenant.id, 'JOBID-LOCK-TEST-A')
            created_ids.append(lead_a.id)
            original_job_id = lead_a.job_id
            expected = f'JOB-LD{lead_a.id:04d}'
            results.append(('Job ID assigned on creation',
                            original_job_id == expected))

            lead_a.follow_up_status = FollowUpStatus.QUALIFIED
            db.session.commit()
            results.append(('Qualify keeps same Job ID',
                            lead_a.job_id == original_job_id))

            lead_a.job_id = 'JOB-LD9999'
            blocked = False
            message = ''
            try:
                db.session.commit()
            except Exception as exc:
                blocked = 'locked' in str(exc).lower()
                message = str(exc)
                db.session.rollback()
            results.append(('Change after Qualified is blocked', blocked))

            db.session.expire_all()
            reloaded = Lead.query.get(lead_a.id)
            results.append(('Job ID unchanged in database after block',
                            reloaded.job_id == original_job_id))

            # --- Lead B: not Qualified, change must be allowed -----------
            lead_b = _new_lead(tenant.id, 'JOBID-LOCK-TEST-B')
            created_ids.append(lead_b.id)
            lead_b.job_id = f'JOB-TEST-{lead_b.id}'
            allowed = True
            try:
                db.session.commit()
            except Exception as exc:
                allowed = False
                print('LEAD-B ERROR:', type(exc).__name__, exc)
                db.session.rollback()
            results.append(('Change before Qualified is allowed', allowed))

        finally:
            db.session.rollback()
            for lead_id in created_ids:
                lead = Lead.query.get(lead_id)
                if lead is not None:
                    db.session.delete(lead)
            db.session.commit()

    print()
    for label, ok in results:
        print(('PASS  ' if ok else 'FAIL  ') + label)
    print()
    print('ALL PASSED' if results and all(ok for _, ok in results)
          else 'SOME TESTS FAILED')


if __name__ == '__main__':
    run()
