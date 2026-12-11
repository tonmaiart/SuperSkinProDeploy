
from importlib import import_module, reload

import bpy

from ...interface.utils import session_shortcuts
from . import affected_only_scope
from . import live_feed
from . import session_display
from . import stroke_commit
from . import logic
from . import draw
from . import ops
from . import stop_values
from . import weight_apply_feature
from . import keymap
from . import tool_visibility
brush = import_module(f"{__name__}.brush_tool")
from .brush_tool import (
    brush_surface, brush_gather, brush_welds, brush_carry,
    brush_logic, brush_draw, brush_prep, brush_stamps, brush_prefs,
    brush_stroke_lookups, brush_stroke_apply, brush_stroke_gather, brush_stroke_layers,
    brush_ops, brush_hover, brush_radius_adjust, brush_tool, brush_ui,
)
from .brush_tool import keymap as brush_keymap
from .vertex_tool import (
    common as vertex_common, brush_isolate, select_tool, loop_select, lasso_ops,
    grow_shrink_ops, pick, select_draw, select_ops, lasso_select, circle_select,
    keymap as vertex_keymap,
)
from . import mirror_apply
from . import public_api

for mod in (affected_only_scope, live_feed, session_display, stroke_commit, stop_values, vertex_common, pick, logic, draw, ops,
            weight_apply_feature, keymap,
            brush, brush_surface, brush_gather, brush_welds, brush_carry, brush_logic, brush_draw, brush_ui, brush_prep,
            brush_stamps, brush_prefs, brush_stroke_lookups, brush_stroke_apply,
            brush_stroke_gather, brush_stroke_layers, brush_ops, brush_hover,
            brush_radius_adjust, brush_tool, brush_keymap,
            brush_isolate, select_tool, loop_select, lasso_ops, grow_shrink_ops, select_draw, select_ops, lasso_select, circle_select,
            vertex_keymap, tool_visibility, mirror_apply, public_api):
    try:
        reload(mod)
    except Exception:
        pass

_NATIVE_KEY_BLOCKER = "superskin.block_native_key"


def _block_native_keys():
    try:
        session_shortcuts.block_native(_NATIVE_KEY_BLOCKER)
    except Exception as exc:
        print(f"[SuperSkinPro] blocking native keys failed: {exc}")
    return None


def register():
    session_display.register()
    affected_only_scope.register()
    weight_apply_feature.register()
    ops.register()
    stop_values.register()
    keymap.register()
    draw.register()
    lasso_ops.register()
    loop_select.register()
    grow_shrink_ops.register()
    select_draw.register()
    select_ops.register()
    lasso_select.register()
    circle_select.register()
    vertex_keymap.register()
    if brush.BRUSH_ENABLED:
        brush_prep.register()
        brush_ops.register()
        brush_hover.register()
        brush_keymap.register()
        brush_radius_adjust.register()
        brush_tool.register()
    brush_isolate.register()
    tool_visibility.register()
    bpy.app.timers.register(_block_native_keys, first_interval=0.0)


def unregister():
    if bpy.app.timers.is_registered(_block_native_keys):
        bpy.app.timers.unregister(_block_native_keys)
    session_shortcuts.unblock_native()
    tool_visibility.unregister()
    affected_only_scope.unregister()
    brush_isolate.unregister()
    if brush.BRUSH_ENABLED:
        brush_tool.unregister()
        brush_radius_adjust.unregister()
        brush_keymap.unregister()
        brush_hover.unregister()
        brush_ops.unregister()
        brush_prep.unregister()
        brush_draw.cleanup()
    vertex_keymap.unregister()
    circle_select.unregister()
    lasso_select.unregister()
    select_ops.unregister()
    select_draw.unregister()
    grow_shrink_ops.unregister()
    loop_select.unregister()
    lasso_ops.unregister()
    keymap.unregister()
    stop_values.unregister()
    ops.unregister()
    weight_apply_feature.unregister()
    draw.cleanup()
    session_display.unregister()
