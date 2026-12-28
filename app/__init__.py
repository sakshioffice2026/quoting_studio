import os

from flask import Flask, jsonify, render_template, flash, redirect, request, url_for
from .extensions import db, login_manager, migrate, csrf
from config import config


def create_app(config_name=None):
    if config_name is None:
        config_name = os.environ.get('FLASK_ENV', 'default')

    app = Flask(__name__)
    app.config.from_object(config[config_name])
    app.config['MAX_CONTENT_LENGTH'] = max(
        app.config.get('MAX_CONTENT_LENGTH') or 0, 64 * 1024 * 1024
    )

    for sub in ('photos', 'renders', 'pdfs', 'logos'):
        os.makedirs(os.path.join(app.config['UPLOAD_FOLDER'], sub), exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)

    from .logging_config import setup_logging
    setup_logging(app)

    with app.app_context():
        from .models import (
            Tenant, User, Project, Window, Pane,
            Visualisation, VisualScene, VisualSceneOpening, Quotation, PricingRule,
            OpenerPricingRule, GlazingPricingRule,
            ExceptionLog,
            CadProfile,
            ProductSeries, WindowStyle,
            Customer, Lead, Interaction,
            PreliminarySelection, Survey, SurveyOpening,
            DesignApproval,
            Order,
            Payment,
            ManufacturingJob,
            Delivery, DeliveryItem,
            Installation, InstallationItem,
            Warranty, AmcContract, ServiceTicket,
            ProjectType, TemplateQuestion, TemplateResponse, TemplateUpload,
        )
    from .routes.customer_auth import customer_auth_bp
    from .routes.auth import auth_bp
    from .routes.customers import customers_bp
    from .routes.leads import leads_bp
    from .routes.preliminary_selection import presel_bp
    from .routes.survey import survey_bp
    from .routes.reports import reports_bp
    from .routes.model3d_route import model3d_bp
    from .routes.settings import settings_bp
    from .routes.dashboard import dashboard_bp
    from .routes.home import home_bp
    from .routes.projects import projects_bp
    from .routes.project_files import project_files_bp
    from .routes.editor import editor_bp
    from .routes.visualiser import visualiser_bp
    from .routes.visual_scene import visual_scene_bp
    from .routes.public_scene import public_scene_bp
    from .routes.quotation import quotation_bp
    from .routes.quotation_flow import quotation_flow_bp
    from .routes.proposal import proposal_bp
    from .routes.calendar_route import calendar_bp
    from .routes.order import order_bp
    from .routes.manufacturing import manufacturing_bp
    from .routes.installation import installation_bp
    from .routes.amc import amc_bp
    from .routes.payment import payment_bp
    from .routes.requirement_template import template_bp
    from .routes.share_link import share_link_bp
    from .routes.public_share import public_share_bp
    from .routes.config_rules import config_rules_bp
    from .routes.notification import notification_bp
    from .api.v1 import api_v1_bp

    app.register_blueprint(customer_auth_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(customers_bp)
    app.register_blueprint(leads_bp)
    app.register_blueprint(presel_bp)
    app.register_blueprint(survey_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(model3d_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(home_bp)
    app.register_blueprint(projects_bp)
    app.register_blueprint(project_files_bp)
    app.register_blueprint(editor_bp)
    app.register_blueprint(visualiser_bp)
    app.register_blueprint(visual_scene_bp)
    app.register_blueprint(quotation_bp)
    app.register_blueprint(quotation_flow_bp)
    app.register_blueprint(proposal_bp)
    app.register_blueprint(calendar_bp)
    app.register_blueprint(order_bp)
    app.register_blueprint(manufacturing_bp)
    app.register_blueprint(installation_bp)
    app.register_blueprint(amc_bp)
    app.register_blueprint(payment_bp)
    app.register_blueprint(template_bp)
    app.register_blueprint(share_link_bp)
    app.register_blueprint(public_share_bp)
    app.register_blueprint(config_rules_bp)
    app.register_blueprint(public_scene_bp)
    app.register_blueprint(api_v1_bp, url_prefix='/api/v1')
    app.register_blueprint(notification_bp)
    from .access import init_access
    init_access(app)
    csrf.exempt(template_bp)

    import os as _os
    from flask import send_from_directory

    @app.route('/uploads/<path:filename>')
    def uploaded_file(filename):
        import posixpath
        from flask_login import current_user
        from flask import abort
        from .models.user import UserRole
        from .models.installation import Installation

        if posixpath.normpath(filename) != filename:
            abort(403)
        if not filename.startswith('logos/'):
            if not current_user.is_authenticated:
                abort(403)
            if current_user.role == UserRole.CUSTOMER:
                from .routes.customer_auth import _customer_installations
                own = {p for i in _customer_installations()
                       for p in (i.photos_before_list + i.photos_after_list)}
                if filename not in own:
                    abort(403)
            elif current_user.role == UserRole.INSTALLER:
                own = set()
                for i in Installation.query.filter_by(
                        tenant_id=current_user.tenant_id,
                        assigned_to=current_user.id):
                    own.update(i.photos_before_list + i.photos_after_list)
                    own.add(i.handover_file_path)
                if filename not in own:
                    abort(403)
            elif current_user.is_admin:
                tenant_id = current_user.tenant_id
                parts = filename.split('/')
                import re
                if len(parts) > 1 and not re.fullmatch(r'[a-z0-9_-]+', parts[0]):
                    abort(403)
                if (parts[0] in ('projects', 'proposals')
                        and parts[1:2] != [str(tenant_id)]):
                    abort(403)
                if parts[0] == 'settings' and parts[-1] != f'tenant-{tenant_id}.json':
                    abort(403)
                if parts[0] == 'installation_photos':
                    ids = {str(i.id) for i in
                           Installation.query.filter_by(tenant_id=tenant_id)}
                    if len(parts) < 3 or parts[1] not in ids:
                        abort(403)
                if parts[0] == 'handover':
                    if not Installation.query.filter_by(
                            tenant_id=tenant_id,
                            handover_file_path=filename).first():
                        abort(403)
                if parts[0] == 'ticket_files':
                    from .models.amc import ServiceTicket
                    ids = {str(t.id) for t in
                           ServiceTicket.query.filter_by(tenant_id=tenant_id)}
                    if len(parts) < 3 or parts[1] not in ids:
                        abort(403)
                if parts[0] == 'survey_photos':
                    from .models.survey import SurveyOpening
                    rows = SurveyOpening.query.filter(
                        SurveyOpening.tenant_id == tenant_id,
                        SurveyOpening.photo_refs.contains(filename, autoescape=True))
                    if not any(filename in o.photo_ref_list for o in rows):
                        abort(403)
            else:
                abort(403)
        return send_from_directory(app.config['UPLOAD_FOLDER'], filename)
    _register_error_handlers(app)

    @app.after_request
    def _no_cache_dynamic(response):
        if response.mimetype == 'text/html':
            response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            response.headers['Pragma'] = 'no-cache'
            response.headers['Expires'] = '0'
        return response

    from .services.domain.scheduler_service import start_scheduler
    start_scheduler(app)

    return app


def _register_error_handlers(app: Flask) -> None:

    @app.errorhandler(413)
    def too_large(e):
        app.logger.warning('413 Request Entity Too Large — %s', _req_info())
        if _is_api_request():
            return jsonify(error='File too large'), 413
        flash('Upload is too large. Image max 5 MB, PDF max 25 MB.', 'error')
        return redirect(request.referrer or url_for('quotation.index'))
    from flask_wtf.csrf import CSRFError

    @app.errorhandler(CSRFError)
    def csrf_expired(e):
        from urllib.parse import urlparse
        app.logger.warning('CSRF error: %s — %s', e.description, _req_info())
        if _is_api_request():
            return jsonify(error='Bad request', detail=e.description), 400
        flash('Your form expired or could not be verified. Please try again.', 'error')
        ref = request.referrer
        return redirect(ref if ref and urlparse(ref).netloc == request.host else '/')
    @app.errorhandler(400)
    def bad_request(e):
        app.logger.warning('400 Bad Request: %s — %s', e, _req_info())
        if _is_api_request():
            return jsonify(error='Bad request', detail=str(e)), 400
        return render_template('errors/400.html'), 400

    @app.errorhandler(403)
    def forbidden(e):
        app.logger.warning('403 Forbidden: %s — %s', e, _req_info())
        if _is_api_request():
            return jsonify(error='Forbidden'), 403
        return render_template('errors/403.html'), 403

    @app.errorhandler(404)
    def not_found(e):
        app.logger.info('404 Not Found — %s', _req_info())
        if _is_api_request():
            return jsonify(error='Not found'), 404
        return render_template('errors/404.html'), 404

    @app.errorhandler(500)
    def internal_error(e):
        try:
            from .extensions import db as _db
            _db.session.rollback()
        except Exception:
            pass
        app.logger.exception('500 Internal Server Error — %s: %s', _req_info(), e)
        if _is_api_request():
            return jsonify(error='Internal server error'), 500
        return render_template('errors/500.html'), 500

    @app.errorhandler(Exception)
    def unhandled_exception(e):
        try:
            from .extensions import db as _db
            _db.session.rollback()
        except Exception:
            pass
        app.logger.exception('Unhandled exception — %s: %s', _req_info(), e)
        if _is_api_request():
            return jsonify(error='Unexpected server error'), 500
        return render_template('errors/500.html'), 500


def _req_info() -> str:
    try:
        from flask import request
        return f'{request.method} {request.path}'
    except Exception:
        return '(no request context)'


def _is_api_request() -> bool:
    try:
        from flask import request
        return request.path.startswith('/api/')
    except Exception:
        return False