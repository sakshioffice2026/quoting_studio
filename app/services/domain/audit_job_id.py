from run import app
from app.extensions import db
from sqlalchemy import text

CHECKS = {
    'projects: job_id NULL':
        "SELECT COUNT(*) FROM projects WHERE job_id IS NULL",
    'leads: job_id != project.job_id':
        "SELECT COUNT(*) FROM leads l JOIN projects p ON p.id = l.project_id "
        "WHERE l.job_id IS NULL OR l.job_id <> p.job_id",
    'windows: job_id != project.job_id':
        "SELECT COUNT(*) FROM windows t JOIN projects p ON p.id = t.project_id "
        "WHERE t.job_id IS NULL OR t.job_id <> p.job_id",
    'quotations: job_id != project.job_id':
        "SELECT COUNT(*) FROM quotations t JOIN projects p ON p.id = t.project_id "
        "WHERE t.job_id IS NULL OR t.job_id <> p.job_id",
    'surveys: job_id != project.job_id':
        "SELECT COUNT(*) FROM surveys t JOIN projects p ON p.id = t.project_id "
        "WHERE t.job_id IS NULL OR t.job_id <> p.job_id",
    'orders: job_id != project.job_id':
        "SELECT COUNT(*) FROM orders t JOIN projects p ON p.id = t.project_id "
        "WHERE t.job_id IS NULL OR t.job_id <> p.job_id",
    'manufacturing_jobs: job_id != project.job_id':
        "SELECT COUNT(*) FROM manufacturing_jobs t JOIN orders o ON o.id = t.order_id "
        "JOIN projects p ON p.id = o.project_id "
        "WHERE t.job_id IS NULL OR t.job_id <> p.job_id",
    'installations: job_id != project.job_id':
        "SELECT COUNT(*) FROM installations t JOIN orders o ON o.id = t.order_id "
        "JOIN projects p ON p.id = o.project_id "
        "WHERE t.job_id IS NULL OR t.job_id <> p.job_id",
    'projects: duplicate job_id':
        "SELECT COUNT(*) FROM (SELECT job_id FROM projects WHERE job_id IS NOT NULL "
        "GROUP BY job_id HAVING COUNT(*) > 1) d",
}


def run():
    with app.app_context():
        for label, sql in CHECKS.items():
            count = db.session.execute(text(sql)).scalar()
            print(f'{label}: {count}')


if __name__ == '__main__':
    run()