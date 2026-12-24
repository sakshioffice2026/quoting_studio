"""Role-based route guard.

One global before_request hook checks the blueprint of every request against
the logged-in user's role (UserRole.ACCESS in models/user.py).

Rules
  * Not logged in            -> pass (login_required / public links decide).
  * PASS blueprints          -> pass (auth, public links, settings own checks).
  * Mapped blueprint         -> user must hold ANY listed section.
  * OPS blueprints           -> Admin and Sales only (order, payment, ...).
  * Any other blueprint      -> Admin only (fail-closed).
"""
from flask import request, redirect, url_for, flash, jsonify
from flask_login import current_user
from .models.user import UserRole
# Blueprints that must never be blocked here.
PASS = {
    'auth', 'public_share', 'public_scene', 'share',
    'settings',          # routes carry their own @admin_required
    'static',
    'customer_auth',     # routes check the role themselves
    'config_rules',      # routes carry their own @admin_required
}

# Blueprint -> sections (user needs ANY one of them).
SECTIONS = {
    'home':               ('dashboard',),

    'dashboard':          ('projects',),
    'projects':           ('projects',),
    'editor':             ('projects',),
    'quote':              ('projects', 'quotations'),
    'visualiser':         ('projects',),
    'visual_scene':       ('projects',),
    'model3d':            ('projects',),
    'design_approval':    ('projects', 'quotations'),
    'design_approval_api': ('projects', 'quotations'),

    'api_v1':             ('projects',),
    'api_v1_btl':         ('projects',),
    'api_v1_btl_compose': ('projects',),
    'api_v1_cad':         ('projects',),
    'api_v1_scene':       ('projects',),
    'api_v1_vis':         ('projects',),
    'api_v1_windows':     ('projects',),

    'leads':              ('leads',),
    'leads_api':          ('leads',),
    'presel':             ('leads',),
    'presel_api':         ('leads',),
    'customers':          ('customers',),

    'quotation':          ('quotations',),
    'quotation_flow':     ('quotations',),
    'proposal':           ('quotations',),
    'share_link':         ('quotations',),
    'project_link':       ('projects', 'quotations'),
    'template':           ('projects', 'quotations'),

    'survey':             ('surveys',),
    'installation':       ('installations',),
    'calendar':           ('calendar',),

    'project_files':      ('projects',),
}

# Hidden in Week 1: Admin and Sales only.
OPS = {'order', 'payment', 'manufacturing', 'delivery', 'amc', 'reports'}
HIDDEN_BLUEPRINTS = {'delivery', 'design_approval', 'design_approval_api', 'presel'}
HIDDEN_ENDPOINTS = {'survey.schedule', 'amc.index', 'amc.offer', 'amc.detail', 'amc.activate', 'amc.renew'}

# PRD p.6 / p.8: these modules and approvals are Admin only.
ADMIN_ONLY_BLUEPRINTS = {'order', 'manufacturing', 'reports'}
ADMIN_ONLY_ENDPOINTS = {'survey.approve', 'survey.requote', 'survey.apply_dimensions'}


def _blueprint_name():
    bp = request.blueprint or ''
    return bp.split('.')[-1]


def _wants_json():
    return request.path.startswith('/api/') or request.is_json


def _deny():
    if _wants_json():
        return jsonify({'error': 'You do not have access to this section.'}), 403
    if current_user.is_authenticated and current_user.role == UserRole.CUSTOMER:
        return redirect(url_for('customer_auth.home'))
    flash('You do not have access to that section.', 'error')
    return redirect(url_for('home.index'))


def enforce_role_access():
    if not current_user.is_authenticated:
        return None

    if (_blueprint_name() in HIDDEN_BLUEPRINTS
            or (request.endpoint or '') in HIDDEN_ENDPOINTS):
        return _deny()

    bp = _blueprint_name()
    if not bp or bp in PASS:
        return None

    if current_user.role == UserRole.CUSTOMER and bp != 'customer_auth':
        return _deny()
    if (not current_user.is_admin
            and (bp in ADMIN_ONLY_BLUEPRINTS
                 or (request.endpoint or '') in ADMIN_ONLY_ENDPOINTS)):
        return _deny()
    sections = SECTIONS.get(bp)
    if sections is not None:
        if any(current_user.can(s) for s in sections):
            return None
        return _deny()
    if (current_user.role == UserRole.INSTALLER
            and request.method == 'GET'
            and (request.endpoint or '') in {'amc.tickets', 'amc.ticket_detail'}):
        return None
    if bp in OPS:
        if current_user.is_admin or current_user.can('quotations'):
            return None
        return _deny()

    # Unmapped blueprints are denied to everyone except Admin.
    if current_user.is_admin:
        return None
    return _deny()


def init_access(app):
    app.before_request(enforce_role_access)
