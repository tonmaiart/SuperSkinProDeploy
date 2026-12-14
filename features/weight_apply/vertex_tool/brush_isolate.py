
from functools import partial

import bpy
import numpy as np
from bpy.app.handlers import persistent

from ....core.facade import CoreFacade
from .. import mesh_flags

_brush_was_active = {}


def _brush_active(context):
    from ..brush_tool.brush_tool import _WEIGHT_BRUSH_TOOL_IDNAME, _get_active_tool_idname
    return _get_active_tool_idname(context) == _WEIGHT_BRUSH_TOOL_IDNAME


def touching_face_vertices(mesh, selected, hidden):
    keep = np.zeros(len(selected), dtype=bool)
    if not len(mesh.polygons):
        return keep
    loop_verts = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loop_verts)
    starts = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    counts = np.diff(np.append(starts, len(loop_verts)))
    visible = ~np.logical_or.reduceat(hidden[loop_verts], starts)
    whole = np.logical_and.reduceat(selected[loop_verts], starts) & visible
    keep[loop_verts[np.repeat(whole, counts)]] = True
    stray = selected & ~keep
    touched = np.logical_or.reduceat(stray[loop_verts], starts) & visible
    keep[loop_verts[np.repeat(touched, counts)]] = True
    return keep


def isolate(mesh):
    from .select_ops import _set_hidden
    hidden = mesh_flags.vertex_hide(mesh)
    selected = mesh_flags.vertex_select(mesh) & ~hidden
    if not selected.any():
        return False
    keep = touching_face_vertices(mesh, selected, hidden)
    if not keep.any():
        return False
    newly = ~keep & ~hidden
    if not newly.any():
        return False
    mesh_flags.write_brush_isolated(mesh, mesh_flags.brush_isolated(mesh) | newly)
    _set_hidden(mesh, hidden | newly)
    return True


def reveal(mesh):
    from .select_ops import _set_hidden
    mask = mesh_flags.brush_isolated(mesh)
    if not mask.any():
        return False
    mesh_flags.write_brush_isolated(mesh, np.zeros_like(mask))
    hidden = mesh_flags.vertex_hide(mesh)
    if not (hidden & mask).any():
        return False
    _set_hidden(mesh, hidden & ~mask)
    return True


def reveal_all():
    for mesh in list(bpy.data.meshes):
        if mesh.attributes.get(mesh_flags.BRUSH_ISOLATED) is None:
            continue
        try:
            reveal(mesh)
        except Exception:
            pass
    _brush_was_active.clear()


def _match_tool(context, obj):
    active = _brush_active(context)
    _brush_was_active[obj.name] = active
    if not active:
        return reveal(obj.data)
    if mesh_flags.brush_isolated(obj.data).any():
        return False
    return isolate(obj.data)


@persistent
def _on_undo_redo(*_args):
    context = bpy.context
    obj = getattr(context, "active_object", None)
    if not CoreFacade.in_session(obj):
        return
    try:
        _match_tool(context, obj)
    except Exception as exc:
        print(f"[SuperSkinPro] matching the brush's hidden vertices to the tool after an undo failed: {exc!r}")


def _apply(obj_name, entering):
    obj = bpy.data.objects.get(obj_name)
    if not CoreFacade.in_session(obj):
        return None
    try:
        if entering:
            isolate(obj.data)
        else:
            reveal(obj.data)
    except Exception:
        pass
    return None


def sync(context, obj):
    active = _brush_active(context)
    if _brush_was_active.get(obj.name) == active:
        return
    _brush_was_active[obj.name] = active
    bpy.app.timers.register(partial(_apply, obj.name, active), first_interval=0.0)


_HANDLERS = (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post)


def register():
    for handlers in _HANDLERS:
        if _on_undo_redo not in handlers:
            handlers.append(_on_undo_redo)


def unregister():
    for handlers in _HANDLERS:
        while _on_undo_redo in handlers:
            handlers.remove(_on_undo_redo)
