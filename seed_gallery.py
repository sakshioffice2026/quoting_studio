import os
from dotenv import load_dotenv

load_dotenv()

from app import create_app
from app.extensions import db
from app.models import Tenant
from app.models.product import ProductSeries, WindowStyle

app = create_app(os.environ.get('FLASK_ENV', 'development'))

SERIES_NAME = 'Origin Windows'
SERIES_DESC = 'Premium British-made aluminium windows'
SERIES_MATERIAL = 'Aluminium'

# name -> initial panel count
STYLES = [
    ('Casement window',   1),
    ('Bay window',        3),
    ('Gable window',      1),
    ('French window',     2),
    ('Bi-folding window', 4),
    ('Picture window',    1),
]


def seed_tenant(tenant):
    series = ProductSeries.query.filter_by(
        tenant_id=tenant.id, name=SERIES_NAME
    ).first()

    if not series:
        series = ProductSeries(
            tenant_id=tenant.id,
            name=SERIES_NAME,
            description=SERIES_DESC,
            material=SERIES_MATERIAL,
            is_active=True,
        )
        db.session.add(series)
        db.session.flush()
        print(f'  + series "{SERIES_NAME}" (tenant {tenant.id})')
    elif not series.is_active:
        series.is_active = True

    existing = {
        s.name for s in WindowStyle.query.filter_by(series_id=series.id).all()
    }

    for order, (name, panels) in enumerate(STYLES, start=1):
        if name in existing:
            continue
        db.session.add(WindowStyle(
            series_id=series.id,
            name=name,
            panels=panels,
            sort_order=order,
        ))
        print(f'  + style "{name}"')


with app.app_context():
    tenants = Tenant.query.filter_by(is_active=True).all()
    if not tenants:
        print('No active tenants found.')
    for t in tenants:
        print(f'Tenant {t.id}: {t.name}')
        seed_tenant(t)
    db.session.commit()
    print('Gallery seed complete.')
