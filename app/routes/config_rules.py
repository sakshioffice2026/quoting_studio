import json
from functools import wraps

from flask import (Blueprint, render_template, redirect, url_for,
                   flash, request, jsonify)
from flask_login import login_required, current_user

from ..models.config_rule import ConfigRule
from ..services.domain import config_rule_service as svc

config_rules_bp = Blueprint('config_rules', __name__)


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_admin:
            flash('Admin access required.', 'error')
            return redirect(url_for('dashboard.index'))
        return f(*args, **kwargs)
    return decorated


def _fmt(raw) -> str:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return raw or ''
    if isinstance(value, list):
        return ', '.join(str(v) for v in value)
    return str(value)


def _parse_value(raw: str, op: str):
    raw = (raw or '').strip()
    if op in (ConfigRule.OP_IN, ConfigRule.OP_NOT_IN):
        return [p.strip() for p in raw.split(',') if p.strip()]
    if op in (ConfigRule.OP_MIN, ConfigRule.OP_MAX):
        try:
            number = float(raw)
        except ValueError:
            raise ValueError('Min / Max value must be a number.')
        return int(number) if number.is_integer() else number
    return raw


# ------------------------------------------------------------------ #
#  Admin UI — Product Catalogue > Rule Management (PRD p.20)
# ------------------------------------------------------------------ #

@config_rules_bp.route('/settings/rules')
@login_required
@admin_required
def index():
    rules = svc.list_rules(current_user.tenant_id)
    return render_template(
        'settings/config_rules.html',
        rules=rules,
        fields=ConfigRule.FIELDS,
        if_ops=ConfigRule.IF_OPS,
        then_ops=ConfigRule.THEN_OPS,
        fmt=_fmt,
    )


@config_rules_bp.route('/settings/rules/save', methods=['POST'])
@login_required
@admin_required
def save():
    rule_id = request.form.get('rule_id', type=int)
    try:
        if_op = request.form.get('if_op', '')
        then_op = request.form.get('then_op', '')
        data = {
            'name':            request.form.get('name', ''),
            'if_field':        request.form.get('if_field', ''),
            'if_op':           if_op,
            'if_value':        _parse_value(request.form.get('if_value'), if_op),
            'then_field':      request.form.get('then_field', ''),
            'then_op':         then_op,
            'then_value':      _parse_value(request.form.get('then_value'), then_op),
            'message':         request.form.get('message', ''),
            'compliance_note': request.form.get('compliance_note', ''),
        }
        if rule_id:
            svc.update_rule(current_user.tenant_id, rule_id, data)
            flash('Rule updated.', 'success')
        else:
            svc.create_rule(current_user.tenant_id, data)
            flash('Rule added.', 'success')
    except ValueError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('config_rules.index'))


@config_rules_bp.route('/settings/rules/<int:rule_id>/toggle', methods=['POST'])
@login_required
@admin_required
def toggle(rule_id):
    try:
        rule = svc.get_rule(current_user.tenant_id, rule_id)
        if not rule:
            raise ValueError('Rule not found.')
        svc.set_active(current_user.tenant_id, rule_id, not rule.is_active)
        flash('Rule activated.' if rule.is_active else 'Rule deactivated.', 'success')
    except ValueError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('config_rules.index'))


@config_rules_bp.route('/settings/rules/<int:rule_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete(rule_id):
    try:
        svc.delete_rule(current_user.tenant_id, rule_id)
        flash('Rule deleted.', 'success')
    except ValueError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('config_rules.index'))


@config_rules_bp.route('/settings/rules/seed', methods=['POST'])
@login_required
@admin_required
def seed():
    count = svc.seed_default_rules(current_user.tenant_id)
    flash(f'{count} default rules added.' if count else
          'Rules already exist; nothing added.', 'success' if count else 'error')
    return redirect(url_for('config_rules.index'))


# ------------------------------------------------------------------ #
#  Configurator API
# ------------------------------------------------------------------ #

@config_rules_bp.route('/config/validate', methods=['POST'])
@login_required
def validate():
    """Body: {config: {...}} -> {valid, violations, compliance_notes}"""
    payload = request.get_json(silent=True) or {}
    config = payload.get('config')
    if not isinstance(config, dict):
        return jsonify(error='config object required'), 400
    return jsonify(svc.evaluate(current_user.tenant_id, config))


@config_rules_bp.route('/config/options', methods=['POST'])
@login_required
def options():
    """Body: {config: {...}, field: 'material', options: [...]} -> enabled flags"""
    payload = request.get_json(silent=True) or {}
    config = payload.get('config')
    field = payload.get('field')
    opts = payload.get('options')
    if (not isinstance(config, dict) or field not in ConfigRule.FIELDS
            or not isinstance(opts, list)):
        return jsonify(error='config, field and options required'), 400
    return jsonify(options=svc.allowed_options(
        current_user.tenant_id, config, field, opts))


@config_rules_bp.route('/config/suggest', methods=['POST'])
@login_required
def suggest():
    """Body: {config: {...}} -> {depth_mm, finishes, colours}"""
    payload = request.get_json(silent=True) or {}
    config = payload.get('config')
    if not isinstance(config, dict):
        return jsonify(error='config object required'), 400
    return jsonify(svc.suggest(config))