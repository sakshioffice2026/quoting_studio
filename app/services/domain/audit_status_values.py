from run import app
from app.extensions import db
from sqlalchemy import text

COLUMNS = [
    ('leads', 'status'),
    ('leads', 'follow_up_status'),
    ('projects', 'status'),
    ('quotations', 'status'),
    ('surveys', 'status'),
    ('surveys', 'flag'),
    ('orders', 'status'),
    ('manufacturing_jobs', 'status'),
    ('manufacturing_jobs', 'production_stage'),
    ('installations', 'status'),
    ('installation_items', 'functional_test_result'),
    ('warranties', 'status'),
    ('amc_contracts', 'status'),
    ('service_tickets', 'status'),
]


def run():
    with app.app_context():
        for table, column in COLUMNS:
            rows = db.session.execute(text(
                f'SELECT {column}, COUNT(*) FROM {table} '
                f'GROUP BY {column} ORDER BY COUNT(*) DESC'
            )).fetchall()
            print(f'\n{table}.{column}')
            for value, count in rows:
                print(f'  {value!s:<40} {count}')


if __name__ == '__main__':
    run()