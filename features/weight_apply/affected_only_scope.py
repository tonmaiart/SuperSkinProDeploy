
import bpy
from bpy.app.handlers import persistent

from ...core.facade import CoreFacade

_WATCH_INTERVAL = 0.2

_scope = None


def _signature(facade):
    obj = facade.get_obj()
    if obj is None or not CoreFacade.in_session(obj):
        return None
    return (obj.name, facade.get_active_layer_index(), facade.get_active_vg_name(),
            bool(facade.is_mask_context()))


def _prefs():
    try:
        return bpy.context.window_manager.superskin_weight_apply_prefs
    except AttributeError:
        return None


def begin(facade) -> bool:
    global _scope
    _scope = _signature(facade)
    if _scope is None:
        return False
    if not bpy.app.timers.is_registered(_watch):
        bpy.app.timers.register(_watch, first_interval=_WATCH_INTERVAL, persistent=True)
    return True


def clear() -> None:
    global _scope
    _scope = None


def disable() -> None:
    clear()
    p = _prefs()
    if p is not None and p.smooth_affected_only:
        p.smooth_affected_only = False


def active(facade) -> bool:
    p = _prefs()
    if p is None or not p.smooth_affected_only:
        return False
    if _scope is None or _signature(facade) != _scope:
        disable()
        return False
    return True


def _watch():
    if _scope is None:
        return None
    try:
        active(CoreFacade(bpy.context))
    except Exception:
        disable()
    return _WATCH_INTERVAL if _scope is not None else None


@persistent
def _on_load(*_args):
    disable()


def register():
    if _on_load not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_on_load)


def unregister():
    while _on_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load)
    if bpy.app.timers.is_registered(_watch):
        bpy.app.timers.unregister(_watch)
    clear()
