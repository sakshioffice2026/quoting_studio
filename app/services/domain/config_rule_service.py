"""Configurator rule engine (PRD p.11-12, p.20).

Admin-defined IF/THEN compatibility rules are stored in ConfigRule and
evaluated against a configuration dict, e.g.::

    {
        'product_type': 'Door', 'product_subtype': 'Bi-fold',
        'width_mm': 3000, 'height_mm': 2100, 'depth_mm': 70,
        'material': 'Timber', 'glazing_type': 'Double',
        'finish': 'Paint', 'colour': 'RAL 9016',
        'security_rating': 'RC3', 'fire_rating': 'FD30',
        'add_ons': ['Automation'],
    }
"""
import json

from ...extensions import db
from ...models.config_rule import ConfigRule


# ------------------------------------------------------------------ #
#  Helpers
# ------------------------------------------------------------------ #

def _loads(raw):
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def _dumps(value) -> str:
    return json.dumps(value)


def _as_list(value) -> list:
    if value is None or value == '':
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _norm(value):
    text = str(value).strip().lower() if value is not None else ''
    # The editor and DB store 'PVCu'; the PRD and rules call it 'uPVC'
    return 'upvc' if text == 'pvcu' else text


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ #
#  Condition evaluation
# ------------------------------------------------------------------ #

def _if_matches(cfg_value, op: str, expected) -> bool:
    have = [_norm(v) for v in _as_list(cfg_value)]
    want = [_norm(v) for v in _as_list(expected)]
    if not have:
        return False
    if op == ConfigRule.OP_EQ:
        return any(h in want for h in have)
    if op == ConfigRule.OP_NEQ:
        return all(h not in want for h in have)
    if op == ConfigRule.OP_IN:
        return any(h in want for h in have)
    if op == ConfigRule.OP_NOT_IN:
        return all(h not in want for h in have)
    if op == ConfigRule.OP_CONTAINS:
        return any(w in have for w in want)
    return False


def _then_holds(cfg_value, op: str, expected) -> bool:
    """True when the THEN constraint is satisfied (or the field is unset)."""
    if cfg_value is None or cfg_value == '' or cfg_value == []:
        return True
    if op in (ConfigRule.OP_MIN, ConfigRule.OP_MAX):
        have, limit = _num(cfg_value), _num(expected)
        if have is None or limit is None:
            return True
        return have >= limit if op == ConfigRule.OP_MIN else have <= limit
    have = [_norm(v) for v in _as_list(cfg_value)]
    want = [_norm(v) for v in _as_list(expected)]
    if op == ConfigRule.OP_EQ:
        return all(h in want for h in have)
    if op == ConfigRule.OP_NEQ:
        return all(h not in want for h in have)
    if op == ConfigRule.OP_IN:
        return all(h in want for h in have)
    if op == ConfigRule.OP_NOT_IN:
        return all(h not in want for h in have)
    return True


def _default_message(rule: ConfigRule) -> str:
    return rule.message or (
        f'{rule.name}: {rule.then_field} is not compatible with '
        f'{rule.if_field} = {_loads(rule.if_value)}'
    )


# ------------------------------------------------------------------ #
#  Public evaluation API
# ------------------------------------------------------------------ #

def evaluate(tenant_id: int, config: dict) -> dict:
    """Return {'valid', 'violations', 'compliance_notes'} for a configuration."""
    violations, notes = [], []
    for rule in list_rules(tenant_id, active_only=True):
        if not _if_matches(config.get(rule.if_field), rule.if_op, _loads(rule.if_value)):
            continue
        if rule.compliance_note and rule.compliance_note not in notes:
            notes.append(rule.compliance_note)
        if not _then_holds(config.get(rule.then_field), rule.then_op, _loads(rule.then_value)):
            violations.append({
                'rule_id': rule.id,
                'field':   rule.then_field,
                'message': _default_message(rule),
            })
    return {'valid': not violations, 'violations': violations, 'compliance_notes': notes}


def allowed_options(tenant_id: int, config: dict, field: str, options: list) -> list:
    """Return [{'value', 'enabled', 'reason'}] so the UI can disable incompatible choices."""
    result = []
    for option in options:
        trial = dict(config)
        trial[field] = [option] if field == 'add_ons' else option
        check = evaluate(tenant_id, trial)
        reasons = [v['message'] for v in check['violations'] if v['field'] == field]
        result.append({'value': option, 'enabled': not reasons,
                       'reason': reasons[0] if reasons else None})
    return result


# ------------------------------------------------------------------ #
#  CRUD (Admin: add / edit / deactivate at any time — PRD p.12)
# ------------------------------------------------------------------ #

def list_rules(tenant_id: int, active_only: bool = False) -> list:
    q = ConfigRule.query.filter_by(tenant_id=tenant_id)
    if active_only:
        q = q.filter_by(is_active=True)
    return q.order_by(ConfigRule.id).all()


def get_rule(tenant_id: int, rule_id: int):
    return ConfigRule.query.filter_by(id=rule_id, tenant_id=tenant_id).first()


def _validate(data: dict) -> None:
    if not (data.get('name') or '').strip():
        raise ValueError('Rule name is required.')
    for key in ('if_field', 'then_field'):
        if data.get(key) not in ConfigRule.FIELDS:
            raise ValueError(f'Invalid {key}.')
    if data.get('if_op') not in ConfigRule.IF_OPS:
        raise ValueError('Invalid condition operator.')
    if data.get('then_op') not in ConfigRule.THEN_OPS:
        raise ValueError('Invalid constraint operator.')
    for key in ('if_value', 'then_value'):
        if data.get(key) in (None, '', []):
            raise ValueError(f'{key} is required.')
    if data['then_op'] in (ConfigRule.OP_MIN, ConfigRule.OP_MAX) \
            and _num(data['then_value']) is None:
        raise ValueError('Min / Max value must be a number.')


def _apply(rule: ConfigRule, data: dict) -> None:
    rule.name            = data['name'].strip()
    rule.if_field        = data['if_field']
    rule.if_op           = data['if_op']
    rule.if_value        = _dumps(data['if_value'])
    rule.then_field      = data['then_field']
    rule.then_op         = data['then_op']
    rule.then_value      = _dumps(data['then_value'])
    rule.message         = (data.get('message') or '').strip() or None
    rule.compliance_note = (data.get('compliance_note') or '').strip() or None


def create_rule(tenant_id: int, data: dict) -> ConfigRule:
    _validate(data)
    rule = ConfigRule(tenant_id=tenant_id, is_active=True)
    _apply(rule, data)
    db.session.add(rule)
    db.session.commit()
    return rule


def update_rule(tenant_id: int, rule_id: int, data: dict) -> ConfigRule:
    rule = get_rule(tenant_id, rule_id)
    if not rule:
        raise ValueError('Rule not found.')
    _validate(data)
    _apply(rule, data)
    db.session.commit()
    return rule


def set_active(tenant_id: int, rule_id: int, active: bool) -> ConfigRule:
    rule = get_rule(tenant_id, rule_id)
    if not rule:
        raise ValueError('Rule not found.')
    rule.is_active = bool(active)
    db.session.commit()
    return rule


def delete_rule(tenant_id: int, rule_id: int) -> None:
    rule = get_rule(tenant_id, rule_id)
    if not rule:
        raise ValueError('Rule not found.')
    db.session.delete(rule)
    db.session.commit()


# ------------------------------------------------------------------ #
#  Seed — PRD examples (p.11-12, p.20)
# ------------------------------------------------------------------ #

def seed_default_rules(tenant_id: int) -> int:
    """Insert PRD example rules once. FD30 follows p.11 (open decision FO-DEC-03)."""
    if ConfigRule.query.filter_by(tenant_id=tenant_id).count():
        return 0
    defaults = [
        dict(name='RC3+ requires Steel or Aluminium',
             if_field='security_rating', if_op='in', if_value=['RC3', 'RC4'],
             then_field='material', then_op='in', then_value=['Steel', 'Aluminium'],
             compliance_note='RC3 and above require Steel or Aluminium frames.'),
        dict(name='FD30 disables Timber and uPVC',
             if_field='fire_rating', if_op='eq', if_value='FD30',
             then_field='material', then_op='not_in', then_value=['Timber', 'uPVC'],
             compliance_note='FD30 fire-rated assembly: approved materials only.'),
        dict(name='Bi-fold minimum width',
             if_field='product_subtype', if_op='eq', if_value='Bi-fold',
             then_field='width_mm', then_op='min', then_value=1800),
        dict(name='Bi-fold maximum width',
             if_field='product_subtype', if_op='eq', if_value='Bi-fold',
             then_field='width_mm', then_op='max', then_value=4200),
        dict(name='Automation requires Aluminium or Steel',
             if_field='add_ons', if_op='contains', if_value='Automation',
             then_field='material', then_op='in', then_value=['Aluminium', 'Steel']),
    ]
    for item in defaults:
        rule = ConfigRule(tenant_id=tenant_id, is_active=True)
        _apply(rule, item)
        db.session.add(rule)
    db.session.commit()
    return len(defaults)


# ------------------------------------------------------------------ #
#  Suggestions — frame depth, finish and colour options (PRD p.10-11)
# ------------------------------------------------------------------ #

# Placeholder defaults; confirm values with Product Owner.
DEFAULT_DEPTH_MM = 70
_DEPTH_BY_MATERIAL = {
    'aluminium': 65,
    'steel': 60,
    'timber': 70,
    'upvc': 70,
}
_DEPTH_BY_MATERIAL_TYPE = {}  # e.g. {('aluminium', 'door'): 70}

ALL_FINISHES = ['Powder Coat', 'Anodised', 'Paint', 'Natural']
_FINISHES_BY_MATERIAL = {
    'aluminium': ['Powder Coat', 'Anodised', 'Paint'],
    'steel': ['Powder Coat', 'Paint'],
    'timber': ['Paint', 'Natural'],
    'upvc': ['Paint', 'Natural'],
}
_ANODISED_COLOURS = ['Natural Silver', 'Champagne', 'Bronze', 'Black']
_NATURAL_COLOURS = ['Golden Oak', 'Natural Oak', 'Light Oak', 'Dark Oak', 'Walnut']


def suggest_depth(material, product_type=None) -> int:
    """Auto-suggested frame depth (mm) from material / product type."""
    m, t = _norm(material), _norm(product_type)
    return (_DEPTH_BY_MATERIAL_TYPE.get((m, t))
            or _DEPTH_BY_MATERIAL.get(m, DEFAULT_DEPTH_MM))


def finishes_for_material(material) -> list:
    """Built-in finishes plus the tenant's custom ones for a frame material."""
    from flask_login import current_user
    from ...models.catalogue_option import CatalogueFinish

    finishes = list(_FINISHES_BY_MATERIAL.get(_norm(material), ALL_FINISHES))
    tenant_id = getattr(current_user, 'tenant_id', None) if current_user else None
    if tenant_id and material:
        finishes += [name for name in CatalogueFinish.names_for(tenant_id, material)
                     if name not in finishes]
    return finishes


def colours_for_finish(finish) -> dict:
    """Colour source for a finish: RAL entry, or a fixed named list."""
    key = _norm(finish)
    if key == 'anodised':
        return {'kind': 'list', 'options': list(_ANODISED_COLOURS)}
    if key == 'natural':
        return {'kind': 'list', 'options': list(_NATURAL_COLOURS)}
    return {'kind': 'ral', 'options': []}


def suggest(config: dict) -> dict:
    """Depth, finish and colour suggestions for the current configuration."""
    config = config or {}
    finishes = finishes_for_material(config.get('material'))
    finish = config.get('finish')
    if finish not in finishes:
        finish = finishes[0]
    return {
        'depth_mm': suggest_depth(config.get('material'),
                                  config.get('product_type')),
        'finishes': finishes,
        'colours': colours_for_finish(finish),
    }