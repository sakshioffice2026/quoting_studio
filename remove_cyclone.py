import os
from dotenv import load_dotenv

load_dotenv()

from app import create_app
from app.extensions import db
from app.models import ProjectType, TemplateQuestion, TemplateResponse, Lead

app = create_app(os.environ.get('FLASK_ENV', 'development'))


def remove_cyclone():
    with app.app_context():
        cyclone_types = ProjectType.query.filter(
            db.or_(
                ProjectType.tag == 'cyclone',
                ProjectType.name.ilike('%cyclone%'),
            )
        ).all()

        if not cyclone_types:
            print('No cyclone ProjectType rows found.')
            return

        print(f'Found {len(cyclone_types)} cyclone ProjectType row(s):')
        for pt in cyclone_types:
            print(f'  id={pt.id} tenant_id={pt.tenant_id} name="{pt.name}" tag="{pt.tag}"')

        for pt in cyclone_types:
            responses = TemplateResponse.query.filter_by(project_type_id=pt.id).all()
            for r in responses:
                print(f'[tenant={pt.tenant_id}] Removing TemplateResponse id={r.id} (lead_id={r.lead_id})')
                db.session.delete(r)

            leads = Lead.query.filter_by(project_type_id=pt.id).all()
            for lead in leads:
                lead.project_type_id = None

            questions = TemplateQuestion.query.filter_by(project_type_id=pt.id).all()
            for q in questions:
                print(f'[tenant={pt.tenant_id}] Removing TemplateQuestion "{q.question_key}"')
                db.session.delete(q)

            print(f'[tenant={pt.tenant_id}] Removing ProjectType "{pt.name}" (id={pt.id})')
            db.session.delete(pt)

        db.session.commit()

        remaining = ProjectType.query.filter(
            db.or_(
                ProjectType.tag == 'cyclone',
                ProjectType.name.ilike('%cyclone%'),
            )
        ).count()
        print(f'Cyclone project type removed. Remaining cyclone rows: {remaining}')


if __name__ == '__main__':
    remove_cyclone()