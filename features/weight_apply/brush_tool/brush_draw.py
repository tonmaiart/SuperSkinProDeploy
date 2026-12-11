
import math

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from ....interface.utils.gpu_utils import draws_in, region_id

_draw_handle_pixel = None
_draw_handle_view = None
_active = False
_mode = None

_center_2d = (0.0, 0.0)
_radius_px = 0.0
_screen_region_ptr = 0
_screen_view_matrix = None
_nav_cursor_shown = False
_NAV_CURSOR = 'PAINT_CROSS'

_center_world = None
_normal_world = None
_radius_world = 0.0

_label = ""
_label_color = (1.0, 0.1, 0.1, 1.0)
_color_projection = None

_SEGMENTS = 48
_TEXT_COLOR = (1.0, 0.1, 0.1, 1.0)
_LINE_STEP_PX = 18.0
_CENTER_DOT_RADIUS_PX = 2


def _cursor_color():
    from .brush_ops import get_brush_prefs, cursor_color_prop
    return tuple(getattr(get_brush_prefs(), cursor_color_prop(_color_projection or _mode)))


def _circle_points_2d(center, radius):
    cx, cy = center
    return [
        (
            cx + radius * math.cos(2.0 * math.pi * i / _SEGMENTS),
            cy + radius * math.sin(2.0 * math.pi * i / _SEGMENTS),
        )
        for i in range(_SEGMENTS + 1)
    ]


def _tangent_basis(normal):
    a = Vector((1.0, 0.0, 0.0)) if abs(normal.x) < 0.9 else Vector((0.0, 1.0, 0.0))
    t1 = normal.cross(a).normalized()
    t2 = normal.cross(t1).normalized()
    return t1, t2


def _ring_points_world(center, t1, t2, radius):
    return [
        center + radius * (math.cos(a) * t1 + math.sin(a) * t2)
        for a in (2.0 * math.pi * i / _SEGMENTS for i in range(_SEGMENTS + 1))
    ]


def _draw_center_dot(center):
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    shader.bind()
    gpu.state.blend_set('ALPHA')
    shader.uniform_float("color", (*_cursor_color()[:3], 1.0))
    batch_for_shader(
        shader, 'TRI_FAN', {"pos": [center] + _circle_points_2d(center, _CENTER_DOT_RADIUS_PX)},
    ).draw(shader)
    gpu.state.blend_set('NONE')


def _draw_text_below(cx, y, text, color):
    import blf
    font_id = 0
    blf.size(font_id, 14)
    text_w, _ = blf.dimensions(font_id, text)
    x = cx - text_w / 2.0
    blf.position(font_id, x + 1, y - 1, 0)
    blf.color(font_id, 0.0, 0.0, 0.0, 0.85)
    blf.draw(font_id, text)
    blf.position(font_id, x, y, 0)
    blf.color(font_id, *color)
    blf.draw(font_id, text)


def _project_surface_label_anchor(point):
    context = bpy.context
    region = context.region
    rv3d = context.region_data
    if region is None or rv3d is None or point is None:
        return None
    co2d = view3d_utils.location_3d_to_region_2d(region, rv3d, point)
    return (co2d.x, co2d.y) if co2d is not None else None


def _show_nav_cursor(window):
    global _nav_cursor_shown
    if _nav_cursor_shown or window is None:
        return
    _nav_cursor_shown = True
    window.cursor_set(_NAV_CURSOR)


def _draw_callback_pixel():
    if not _active:
        return

    if _mode == 'SCREEN':
        context = bpy.context
        region, rv3d = context.region, context.region_data
        if rv3d is None or not draws_in(region, _screen_region_ptr):
            return
        if _screen_view_matrix is None or rv3d.perspective_matrix != _screen_view_matrix:
            _show_nav_cursor(context.window)
            return
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        shader.bind()
        gpu.state.blend_set('ALPHA')
        gpu.state.line_width_set(1.5)

        shader.uniform_float("color", _cursor_color())
        batch_for_shader(
            shader, 'LINE_STRIP', {"pos": _circle_points_2d(_center_2d, _radius_px)},
        ).draw(shader)

        gpu.state.line_width_set(1.0)
        gpu.state.blend_set('NONE')
        cx, cy = _center_2d

        if _label:
            _draw_text_below(cx, cy - _radius_px - _LINE_STEP_PX, _label, _label_color)

    elif _mode == 'SURFACE':
        anchor = _project_surface_label_anchor(_center_world)
        if anchor is None:
            return
        _draw_center_dot(anchor)
        if not _label:
            return
        cx, cy = anchor
        _draw_text_below(cx, cy - 30.0, _label, _label_color)


def _draw_callback_view():
    if not _active or _mode != 'SURFACE' or _center_world is None or _normal_world is None:
        return
    ring = _ring_points_world(_center_world, *_tangent_basis(_normal_world), _radius_world)

    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    shader.bind()
    gpu.state.blend_set('ALPHA')
    gpu.state.depth_test_set('NONE')
    gpu.state.line_width_set(1.5)

    shader.uniform_float("color", _cursor_color())
    batch_for_shader(shader, 'LINE_STRIP', {"pos": ring}).draw(shader)

    gpu.state.line_width_set(1.0)
    gpu.state.blend_set('NONE')


def _ensure_handlers():
    global _draw_handle_pixel, _draw_handle_view
    if _draw_handle_pixel is None:
        _draw_handle_pixel = bpy.types.SpaceView3D.draw_handler_add(
            _draw_callback_pixel, (), 'WINDOW', 'POST_PIXEL',
        )
    if _draw_handle_view is None:
        _draw_handle_view = bpy.types.SpaceView3D.draw_handler_add(
            _draw_callback_view, (), 'WINDOW', 'POST_VIEW',
        )


def show_screen(center_2d, radius_px, label, label_color=_TEXT_COLOR, color_projection=None,
                redraw=True):
    global _mode, _center_2d, _radius_px, _label, _label_color, _active, _color_projection
    global _screen_region_ptr, _screen_view_matrix, _nav_cursor_shown
    _mode = 'SCREEN'
    _color_projection = color_projection
    region, rv3d = bpy.context.region, bpy.context.region_data
    _screen_region_ptr = region_id(region)
    _screen_view_matrix = rv3d.perspective_matrix.copy() if rv3d is not None else None
    _nav_cursor_shown = False
    _center_2d = center_2d
    _radius_px = radius_px
    _label = label
    _label_color = label_color
    _active = True
    _ensure_handlers()
    if redraw:
        _tag_redraw()


def show_surface(center_world, normal_world, radius_world, label, label_color=_TEXT_COLOR,
                 redraw=True):
    global _mode, _center_world, _normal_world, _radius_world, _label
    global _label_color, _active, _color_projection
    _mode = 'SURFACE'
    _color_projection = None
    _center_world = center_world
    _normal_world = normal_world
    _radius_world = radius_world
    _label = label
    _label_color = label_color
    _active = True
    _ensure_handlers()
    if redraw:
        _tag_redraw()


def hide():
    global _draw_handle_pixel, _draw_handle_view, _active, _mode
    if _draw_handle_pixel is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle_pixel, 'WINDOW')
        _draw_handle_pixel = None
    if _draw_handle_view is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_draw_handle_view, 'WINDOW')
        _draw_handle_view = None
    _active = False
    _mode = None
    _tag_redraw()


def cleanup():
    hide()


def _tag_redraw():
    from ....core.facade import CoreFacade
    CoreFacade.tag_redraw_areas()
