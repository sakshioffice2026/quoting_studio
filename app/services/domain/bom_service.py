"""
Bill of Materials (BOM) generation for window and door configurations.

The saved Window.design_json is the authoritative source for pane geometry.
Canonical geometry is used for frame members and pane dimensions.

Public API:
    generate_bom(window, tenant_id=None) -> dict
"""

import json
import logging
from decimal import Decimal, InvalidOperation

from ...services.cad.canonical_geometry import build_geometry

logger = logging.getLogger(__name__)


def _decimal(value, default="0"):
    """Convert a value to Decimal safely."""
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _round(value, places=2):
    """Return a rounded float suitable for JSON serialization."""
    return round(float(value), places)


def _parse_json_list(value):
    """Parse a JSON list, returning an empty list for invalid input."""
    if not value:
        return []

    if isinstance(value, list):
        return value

    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except (TypeError, ValueError):
        return []


def _parse_design(window):
    """Return the saved design as a dictionary."""
    raw = getattr(window, "design_json", None)

    if isinstance(raw, dict):
        return raw

    if not raw:
        return {}

    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        logger.warning(
            "Invalid design_json for window %s",
            getattr(window, "id", None),
        )
        return {}


def _add_item(items, code, description, category, quantity, unit, **details):
    """Append a normalized BOM line item."""
    quantity = _decimal(quantity)

    if quantity <= 0:
        return

    item = {
        "code": code,
        "description": description,
        "category": category,
        "quantity": _round(quantity, 3),
        "unit": unit,
    }

    item.update(details)
    items.append(item)


def _opening_hardware(opening):
    """Map pane opening types to indicative hardware requirements."""
    value = str(opening or "").strip().lower()

    if not value or value in ("fixed", "fixed light", "none"):
        return None

    if "tilt" in value and "turn" in value:
        return {
            "code": "HW-TILT-TURN",
            "description": "Tilt and turn hardware set",
        }

    if "tilt" in value:
        return {
            "code": "HW-TILT",
            "description": "Tilt opening hardware set",
        }

    if "slide" in value:
        return {
            "code": "HW-SLIDE",
            "description": "Sliding hardware set",
        }

    if "fold" in value or "bi-fold" in value or "bifold" in value:
        return {
            "code": "HW-FOLD",
            "description": "Folding hardware set",
        }

    if "hinge" in value or "casement" in value or "open" in value:
        return {
            "code": "HW-CASEMENT",
            "description": "Casement opening hardware set",
        }

    return {
        "code": "HW-GENERIC",
        "description": f"Hardware set for {opening}",
    }


def _build_frame_items(geometry, items):
    """Generate frame, mullion and transom profile requirements."""
    width_mm = _decimal(geometry.width_mm)
    height_mm = _decimal(geometry.height_mm)

    for member in geometry.members:
        if member.orientation == "horizontal":
            length_mm = width_mm * _decimal(member.length)
        else:
            length_mm = height_mm * _decimal(member.length)

        if length_mm <= 0:
            continue

        kind = str(member.kind).lower()

        if kind == "frame":
            code = "PROFILE-OUTER-FRAME"
            description = "Outer frame profile"
        elif kind == "mullion":
            code = "PROFILE-MULLION"
            description = "Mullion profile"
        elif kind == "transom":
            code = "PROFILE-TRANSOM"
            description = "Transom profile"
        else:
            code = "PROFILE-" + kind.upper()
            description = f"{kind.title()} profile"

        _add_item(
            items,
            code,
            description,
            "Frame Profiles",
            length_mm / Decimal("1000"),
            "metre",
            member_id=member.id,
            orientation=member.orientation,
            length_mm=_round(length_mm, 2),
            profile_name=geometry.profile.name,
            material=getattr(geometry, "material", None),
        )


def _build_glass_items(geometry, items):
    """Generate glass requirements from actual glass geometry."""
    width_mm = _decimal(geometry.width_mm)
    height_mm = _decimal(geometry.height_mm)

    for glass in geometry.glass:
        if str(glass.infill).lower() == "panel":
            continue

        glass_width = width_mm * _decimal(glass.w)
        glass_height = height_mm * _decimal(glass.h)

        if glass_width <= 0 or glass_height <= 0:
            continue

        area_m2 = (
            glass_width * glass_height
        ) / Decimal("1000000")

        _add_item(
            items,
            "GLASS-" + str(glass.glazing).upper().replace(" ", "-"),
            f"{glass.glazing} glazing",
            "Glazing",
            area_m2,
            "m2",
            pane_id=glass.id,
            glazing_type=glass.glazing,
            width_mm=_round(glass_width, 2),
            height_mm=_round(glass_height, 2),
        )


def _build_hardware_items(geometry, items):
    """Generate hardware requirements from opening types."""
    hardware = {}

    for pane in geometry.panes:
        requirement = _opening_hardware(pane.opening)

        if not requirement:
            continue

        code = requirement["code"]

        if code not in hardware:
            hardware[code] = {
                "description": requirement["description"],
                "quantity": 0,
                "pane_ids": [],
            }

        hardware[code]["quantity"] += 1
        hardware[code]["pane_ids"].append(pane.id)

    for code, data in hardware.items():
        _add_item(
            items,
            code,
            data["description"],
            "Hardware",
            data["quantity"],
            "set",
            pane_ids=data["pane_ids"],
        )


def _build_glazing_bar_items(design, items):
    """Generate glazing bar requirements from saved pane data."""
    total_bars = 0

    panes = design.get("panes") or design.get("cells") or []

    for pane in panes:
        if not isinstance(pane, dict):
            continue

        bars = pane.get("glazingBars") or []

        if isinstance(bars, list):
            total_bars += len(bars)

    _add_item(
        items,
        "GLAZING-BAR",
        "Glazing bar",
        "Glazing Accessories",
        total_bars,
        "piece",
    )


def _build_add_on_items(window, design, items):
    """Generate BOM entries for selected add-ons."""
    add_ons = getattr(window, "add_ons", None)

    if not add_ons:
        add_ons = design.get("add_ons", [])

    add_ons = _parse_json_list(add_ons)

    for index, add_on in enumerate(add_ons, start=1):
        if isinstance(add_on, str):
            name = add_on
            quantity = 1
            code = "ADDON-" + str(index).zfill(3)

        elif isinstance(add_on, dict):
            name = (
                add_on.get("name")
                or add_on.get("label")
                or add_on.get("code")
                or f"Add-on {index}"
            )
            quantity = add_on.get("quantity", add_on.get("qty", 1))
            code = add_on.get("code") or (
                "ADDON-" + str(index).zfill(3)
            )

        else:
            continue

        _add_item(
            items,
            str(code),
            str(name),
            "Add-ons",
            quantity,
            "piece",
        )


def generate_bom(window, tenant_id=None):
    """
    Generate a Bill of Materials for one saved window configuration.

    Args:
        window:
            Window SQLAlchemy model instance.

        tenant_id:
            Optional tenant ID passed to canonical geometry resolution.

    Returns:
        Dictionary containing configuration details and BOM line items.

    Raises:
        ValueError:
            If the saved window dimensions or canonical geometry are invalid.
    """
    if window is None:
        raise ValueError("A window configuration is required.")

    width_mm = _decimal(getattr(window, "width_mm", None))
    height_mm = _decimal(getattr(window, "height_mm", None))

    if width_mm <= 0 or height_mm <= 0:
        raise ValueError("Window width and height must be greater than zero.")

    design = _parse_design(window)

    try:
        geometry = build_geometry(
            window,
            panes=window.panes.all(),
            tenant_id=tenant_id or getattr(window, "tenant_id", None),
        )
    except Exception as exc:
        logger.exception(
            "BOM geometry generation failed for window %s",
            getattr(window, "id", None),
        )
        raise ValueError(
            f"Unable to generate BOM geometry: {exc}"
        ) from exc

    items = []

    _build_frame_items(geometry, items)
    _build_glass_items(geometry, items)
    _build_hardware_items(geometry, items)
    _build_glazing_bar_items(design, items)
    _build_add_on_items(window, design, items)

    configuration = {
        "window_id": window.id,
        "label": window.label,
        "product_type": design.get("product_type"),
        "product_subtype": design.get("product_subtype"),
        "width_mm": int(width_mm),
        "height_mm": int(height_mm),
        "depth_mm": getattr(window, "depth_mm", None),
        "material": window.material,
        "finish": getattr(window, "finish", None),
        "frame_colour": getattr(window, "frame_colour_hex", None),
        "frame_colour_name": getattr(window, "frame_colour_name", None),
        "glazing_type": getattr(window, "glazing_type", None),
        "security_rating": getattr(window, "security_rating", None),
        "fire_rating": getattr(window, "fire_rating", None),
        "compliance_notes": getattr(window, "compliance_notes", None),
    }

    result = {
        "window_id": window.id,
        "tenant_id": getattr(window, "tenant_id", None),
        "configuration": configuration,
        "bom": items,
        "item_count": len(items),
        "generated_from": "design_json",
    }

    logger.info(
        "BOM generated for window=%s items=%d",
        window.id,
        len(items),
    )

    return result


# Backwards-compatible alias for callers using the longer function name.
generate_bill_of_materials = generate_bom