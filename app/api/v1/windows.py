import json

from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user

from ...extensions import db
from ...models import Pane
from ...services.domain.pricing import calculate_price
from ...services.domain import project_lock
from ...services.domain.bom_service import generate_bom
from ...services.cad.canonical_geometry import (
    assert_legacy_panes_match,
    sync_legacy_panes,
)
from ._helpers import _own_window

windows_bp = Blueprint('api_v1_windows', __name__)


# GET /api/v1/windows/<id>
@windows_bp.route('/windows/<int:window_id>', methods=['GET'])
@login_required
def get_window(window_id):
    try:
        window = _own_window(window_id)
        current_app.logger.debug('API get_window: id=%d', window_id)
        return jsonify(window.to_dict())
    except Exception as exc:
        current_app.logger.exception(
            'API get_window error id=%d: %s',
            window_id,
            exc,
        )
        return jsonify({'error': 'Failed to load window'}), 500


# POST /api/v1/windows/<id>/panes
@windows_bp.route('/windows/<int:window_id>/panes', methods=['POST'])
@login_required
def save_panes(window_id):
    try:
        window = _own_window(window_id)

        lock_reason = project_lock.get_lock_reason(
            current_user.tenant_id,
            window.project_id,
        )
        if lock_reason:
            return jsonify({'error': lock_reason, 'locked': True}), 409

        data = request.get_json(force=True)

        if not data:
            current_app.logger.warning(
                'save_panes: empty payload window_id=%d',
                window_id,
            )
            return jsonify({'error': 'Empty request body'}), 400

        if 'width' in data:
            window.width_mm = int(data['width'])

        if 'height' in data:
            window.height_mm = int(data['height'])

        if 'shape' in data:
            window.shape = data['shape']

        if 'material' in data:
            window.material = data['material']

        if 'frameColor' in data:
            window.frame_colour_hex = data['frameColor']

        if 'frameColorName' in data:
            window.frame_colour_name = data['frameColorName']

        cells = data.get('cells', [])

        if not isinstance(cells, list):
            return jsonify({'error': 'cells must be an array'}), 400

        design = data.get('design_json')

        if design is None:
            design = json.dumps({'panes': cells})
        elif isinstance(design, dict):
            design = json.dumps(design)

        window.design_json = design
        sync_legacy_panes(window, Pane, db)

        db.session.commit()

        current_app.logger.info(
            'save_panes: window=%d cells=%d',
            window_id,
            len(cells),
        )

        return jsonify({
            'status': 'ok',
            'cells_saved': len(cells),
        })

    except ValueError as exc:
        db.session.rollback()
        current_app.logger.warning(
            'save_panes bad data window=%d: %s',
            window_id,
            exc,
        )
        return jsonify({'error': f'Invalid data: {exc}'}), 400

    except Exception as exc:
        db.session.rollback()
        current_app.logger.exception(
            'save_panes error window=%d: %s',
            window_id,
            exc,
        )
        return jsonify({'error': 'Failed to save panes'}), 500


# POST /api/v1/windows/<id>/price
@windows_bp.route('/windows/<int:window_id>/price', methods=['POST'])
@login_required
def get_price(window_id):
    try:
        window = _own_window(window_id)
        data = request.get_json(force=True) or {}

        class _P:
            def __init__(self, opener, glazing, w=1.0, h=1.0):
                self.opener_type = opener
                self.glazing_type = glazing
                self.w_norm = w
                self.h_norm = h

        cells = data.get('cells', None)

        if cells is not None:
            panes = [
                _P(
                    c.get('opener', 'Fixed light'),
                    c.get('glazing', 'Double, Low-E'),
                    float(c.get('w', 1.0)),
                    float(c.get('h', 1.0)),
                )
                for c in cells
            ]
        else:
            panes = window.panes.all()

        if 'material' in data:
            window.material = data['material']

        if 'width' in data:
            window.width_mm = int(data['width'])

        if 'height' in data:
            window.height_mm = int(data['height'])

        design = data.get('design') or None

        if design is None and (
            data.get('hardware')
            or data.get('extras')
            or data.get('glazingBars') is not None
        ):
            design = {
                'hardware': data.get('hardware', {}),
                'extras': data.get('extras', {}),
                'panes': [
                    {'glazingBars': c.get('glazingBars', [])}
                    for c in (cells or [])
                ],
            }

        result = calculate_price(
            window,
            panes,
            current_user.tenant_id,
            design=design,
        )

        current_app.logger.debug(
            'price: window=%d total=%.2f',
            window_id,
            result['total'],
        )

        return jsonify(result)

    except Exception as exc:
        current_app.logger.exception(
            'get_price error window=%d: %s',
            window_id,
            exc,
        )
        return jsonify({'error': 'Pricing calculation failed'}), 500


# GET /api/v1/windows/<id>/bom
@windows_bp.route('/windows/<int:window_id>/bom', methods=['GET'])
@login_required
def get_bom(window_id):
    try:
        window = _own_window(window_id)

        result = generate_bom(
            window,
            tenant_id=current_user.tenant_id,
        )

        current_app.logger.info(
            'BOM generated: window=%d items=%d',
            window_id,
            result.get('item_count', 0),
        )

        return jsonify(result)

    except ValueError as exc:
        current_app.logger.warning(
            'get_bom invalid configuration window=%d: %s',
            window_id,
            exc,
        )
        return jsonify({'error': str(exc)}), 400

    except Exception as exc:
        current_app.logger.exception(
            'get_bom error window=%d: %s',
            window_id,
            exc,
        )
        return jsonify({'error': 'BOM generation failed'}), 500


# POST /api/v1/windows/<id>/design
@windows_bp.route('/windows/<int:window_id>/design', methods=['POST'])
@login_required
def save_design(window_id):
    try:
        window = _own_window(window_id)

        lock_reason = project_lock.get_lock_reason(
            current_user.tenant_id,
            window.project_id,
        )
        if lock_reason:
            return jsonify({'error': lock_reason, 'locked': True}), 409

        data = request.get_json(force=True) or {}

        design = data.get('design_json')

        if isinstance(design, str):
            try:
                design_obj = json.loads(design)
            except ValueError as exc:
                return jsonify({
                    'error': f'Invalid design_json: {exc}'
                }), 400

        elif isinstance(design, dict):
            design_obj = dict(design)

        else:
            design_obj = {}

        if 'cells' in data:
            design_obj['panes'] = data['cells']
        # Validate Product Configuration on the server
        config = design_obj.get('product_config') or {}
        if not isinstance(config, dict):
            return jsonify({
                'error': 'Invalid Product Configuration.',
                'validation_errors': [
                    'Product Configuration must be a JSON object.'
                ]
            }), 400
        if config:
            errors = []
                        # Validate product dimensions
            for field in ('width', 'height', 'depth'):
                value = config.get(field)

                if value is None:
                    errors.append(f'{field.capitalize()} is required.')
                    continue

                if isinstance(value, bool):
                    errors.append(f'{field.capitalize()} must be a positive number.')
                    continue

                try:
                    numeric_value = float(value)
                    if not numeric_value.is_integer() or numeric_value <= 0:
                        errors.append(
                            f'{field.capitalize()} must be a positive whole number.'
                        )
                except (TypeError, ValueError):
                    errors.append(
                        f'{field.capitalize()} must be a valid number.'
                    ) 
                        # Validate allowed configuration values
            material = config.get('material') or data.get('material') or window.material
            security = config.get('security_rating') or 'None'
            fire = config.get('fire_rating') or 'None'
            addons = config.get('add_ons') or []
            subtype = config.get('product_subtype')
            width = config.get('width', data.get('width'))

            allowed_types = {'Window', 'Door', 'Roof', 'Garage', 'Grill'}
            allowed_subtypes = {
                'standard', 'sliding', 'casement', 'bi-fold', 'tilt-turn',
                'entrance', 'french'
            }
            allowed_materials = {'Steel', 'Aluminium', 'Timber', 'PVCu'}
            allowed_glazing = {'Single', 'Double', 'Triple', 'Frosted', 'None'}
            allowed_finishes = {'Powder Coat', 'Anodised', 'Paint', 'Natural'}
            allowed_security = {'None', 'RC2', 'RC3', 'RC4'}
            allowed_fire = {'None', 'FD30', 'FD60'}
            allowed_addons = {
                'Automation', 'Insulation', 'Letter Plate',
                'Spy Hole', 'Threshold Bar', 'Multi-point Lock'
            }

            if config.get('product_type') not in allowed_types:
                errors.append('Invalid product category.')

            if subtype not in allowed_subtypes:
                errors.append('Invalid product subtype.')
            elif (subtype in ('entrance', 'french')
                    and config.get('product_type') != 'Door'):
                errors.append('Entrance and French subtypes apply to Doors only.')

            if material not in allowed_materials:
                errors.append('Invalid frame material.')

            if config.get('glazing_type') not in allowed_glazing:
                errors.append('Invalid glazing type.')

            if config.get('finish') not in allowed_finishes:
                errors.append('Invalid surface finish.')

            if security not in allowed_security:
                errors.append('Invalid security rating.')

            if fire not in allowed_fire:
                errors.append('Invalid fire rating.')

            if (
                not isinstance(addons, list)
                or any(
                    not isinstance(addon, str) or addon not in allowed_addons
                    for addon in addons
                )
                or len(addons) != len(set(addons))
            ):
                errors.append('Invalid or duplicate add-on selection.')
                addons = []

            # Configuration requires a Qualified lead (projects without a lead are unaffected)
            from ...models.lead import Lead, LeadStatus, FollowUpStatus
            leads = Lead.query.filter_by(
                tenant_id=current_user.tenant_id,
                project_id=window.project_id,
            ).all()
            if leads and not any(
                lead.status == LeadStatus.QUALIFIED
                or lead.follow_up_status == FollowUpStatus.QUALIFIED
                for lead in leads
            ):
                errors.append('The lead must be Qualified before configuration.')

            # Admin rules replace the built-in defaults once any rule exists
            from ...services.domain import config_rule_service
            rule_notes = []
            if config_rule_service.list_rules(current_user.tenant_id):
                result = config_rule_service.evaluate(current_user.tenant_id, {
                    **config,
                    'width_mm': width,
                    'height_mm': config.get('height', data.get('height')),
                    'depth_mm': config.get('depth'),
                    'material': material,
                    'security_rating': security,
                    'fire_rating': fire,
                    'add_ons': addons,
                })
                errors.extend(v['message'] for v in result['violations'])
                rule_notes = result['compliance_notes']
            else:
                if security in ('RC3', 'RC4') and material not in ('Steel', 'Aluminium'):
                    errors.append('RC3 and above require Steel or Aluminium.')

                if fire == 'FD30' and material in ('Timber', 'PVCu'):
                    errors.append('The selected fire rating is not available for Timber or uPVC.')

                if 'Automation' in addons and material not in ('Steel', 'Aluminium'):
                    errors.append('Automation requires Steel or Aluminium.')

                if subtype == 'bi-fold' and width is not None:
                    try:
                        if not 1800 <= int(width) <= 4200:
                            errors.append('Bi-fold width must be between 1800 and 4200 mm.')
                    except (TypeError, ValueError):
                        errors.append('Bi-fold width must be a valid number.')

            if errors:
                return jsonify({
                    'error': 'Product Configuration validation failed.',
                    'validation_errors': errors
                }), 400
        window.design_json = json.dumps(design_obj)

        if config:
            window.security_rating = security
            window.fire_rating = fire
            window.glazing_type = config.get('glazing_type')
            window.finish = config.get('finish')
            window.depth_mm = int(float(config['depth']))
            window.add_ons = json.dumps(addons)
            notes = rule_notes or config.get('compliance_notes')
            if isinstance(notes, list):
                notes = '\n'.join(str(n) for n in notes)
            window.compliance_notes = str(notes) if notes else None

        if 'width' in data:
            window.width_mm = int(data['width'])

        if 'height' in data:
            window.height_mm = int(data['height'])

        if 'material' in data:
            window.material = data['material']

        if 'security_rating' in data:
            window.security_rating = data['security_rating']

        if 'fire_rating' in data:
            window.fire_rating = data['fire_rating']

        if 'glazing_type' in data:
            window.glazing_type = data['glazing_type']

        if 'finish' in data:
            window.finish = data['finish']

        if 'depth_mm' in data:
            window.depth_mm = int(data['depth_mm'])

        if 'add_ons' in data:
            add_ons = data['add_ons']
            window.add_ons = (
                json.dumps(add_ons)
                if isinstance(add_ons, (list, dict))
                else add_ons
            )

        if 'compliance_notes' in data:
            window.compliance_notes = data['compliance_notes']

        shape_val = design_obj.get('shape')

        if shape_val:
            window.shape = str(shape_val)

        if 'frameColor' in data:
            window.frame_colour_hex = data['frameColor']

        if 'frameColorName' in data:
            window.frame_colour_name = data['frameColorName']

        if 'profileSystemId' in data:
            val = data['profileSystemId']
            window.profile_system_id = int(val) if val else None

        sync_legacy_panes(window, Pane, db)
        try:
            db.session.flush()
            design_obj['bom'] = generate_bom(window, tenant_id=current_user.tenant_id)['bom']
            window.design_json = json.dumps(design_obj, default=str)
        except ValueError as exc:
            current_app.logger.warning('BOM not saved for window %d: %s', window_id, exc)
        db.session.commit()

        current_app.logger.info(
            'Design saved: window=%d panes=%d',
            window_id,
            len(design_obj.get('panes') or []),
        )

        return jsonify({
            'ok': True,
            'window_id': window_id,
        })

    except ValueError as exc:
        db.session.rollback()
        current_app.logger.warning(
            'save_design invalid data window=%d: %s',
            window_id,
            exc,
        )
        return jsonify({'error': f'Invalid data: {exc}'}), 400

    except Exception as exc:
        db.session.rollback()
        current_app.logger.exception(
            'save_design error window=%d: %s',
            window_id,
            exc,
        )
        return jsonify({'error': 'Design save failed'}), 500