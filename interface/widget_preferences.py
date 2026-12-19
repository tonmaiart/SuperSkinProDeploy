
import bpy

from .. import ADDON_VERSION
from .utils import icons as _icons

_LINK_BUTTONS_ENABLED = False
_QUICK_START_BUTTONS_ENABLED = False

_DOCS_URL = "https://docs.superskinpro.com/"
_DISCORD_URL = "https://discord.gg/BCEJZBnTfM"
_TUTORIALS_URL = None

SPLASH_UNITS = 9.5
_HOME_SPLIT = 0.36



def draw_collapsible_box_ext(layout, context, ext, tab_key, force_locked_expanded=False, draw_body=None):
    body_fn = draw_body if draw_body is not None else (
        lambda body_layout, body_context: ext.draw_section_for_tab(body_layout, body_context, tab_key)
    )

    if force_locked_expanded or ext.is_locked_expanded():
        if ext.is_section_label_shown():
            _draw_section_header(layout, ext, suffix=":")
        body_fn(layout, context)
        return

    domain_id = ext.get_id()
    panel_id = f"superskin_{domain_id}_section"
    header, body = layout.panel(panel_id, default_closed=not ext.is_expanded_by_default())
    if ext.is_section_label_shown():
        _draw_section_header(header, ext, right_align=True)
    if body is not None:
        body_fn(body, context)


def _draw_section_header(container, ext, *, suffix="", right_align=False):
    if right_align:
        container.label(text=f"{ext.get_section_title()}{suffix}")
        _draw_link_button(container, ext)
        return

    if not (_LINK_BUTTONS_ENABLED and ext.get_link()):
        title_row = container.row(align=True)
        title_row.alignment = 'LEFT'
        title_row.label(text=f"{ext.get_section_title()}{suffix}")
        return

    split = container.split(factor=0.85)
    title_zone = split.row(align=True)
    title_zone.alignment = 'LEFT'
    title_zone.label(text=f"{ext.get_section_title()}{suffix}")
    link_zone = split.row(align=True)
    link_zone.alignment = 'RIGHT'
    _draw_link_button(link_zone, ext)


def _draw_link_button(layout, ext):
    if not _LINK_BUTTONS_ENABLED:
        return
    link = ext.get_link()
    if not link:
        return
    icon_id = _icons.get_help_icon_id()
    op_layout = layout.operator(
        "wm.url_open", text="",
        **({"icon_value": icon_id} if icon_id else {"icon": 'INFO'}),
    )
    op_layout.url = link



def draw_settings_toggle_row(layout, context):
    toggle_col = layout.column(align=True)
    toggle_col.operator("superskin.open_settings", text="", icon='PREFERENCES').tab = 'HOME'


def _draw_how_to_use_body(layout, context):
    if _QUICK_START_BUTTONS_ENABLED:
        tutorials_row = layout.row()
        tutorials_row.enabled = _TUTORIALS_URL is not None
        tutorials_row.operator(
            "wm.url_open",
            text="Quick Start Tutorials" if _TUTORIALS_URL else "Quick Start Tutorials (Coming Soon)",
            icon='PLAY',
        ).url = _TUTORIALS_URL or ""
    layout.operator("wm.url_open", text="Read Documentation", icon='URL').url = _DOCS_URL
    layout.operator("wm.url_open", text="Join Discord Server", icon='URL').url = _DISCORD_URL



def draw_home_body(layout, context):
    from .registry.register_api import UnifiedRegistry
    from .utils.icons import get_splash_icon_id

    split = layout.split(factor=_HOME_SPLIT)
    wallpaper = split.column()
    icon_id = get_splash_icon_id()
    if icon_id:
        wallpaper.ui_units_x = SPLASH_UNITS
        wallpaper.template_icon(icon_value=icon_id, scale=SPLASH_UNITS)

    col = split.column()
    col.use_property_decorate = False
    _draw_how_to_use_body(col, context)
    support_report_ext = UnifiedRegistry.get_by_id("support_report")
    if support_report_ext is not None:
        support_report_ext.draw_section(col, context)
    if hasattr(bpy.types.WindowManager, "superskin_show_dev_debugger"):
        col.prop(context.window_manager, "superskin_show_dev_debugger")
    if any(ext.supports_developer_override() for ext in UnifiedRegistry.get_all()):
        col.operator("superskin.override_dev_defaults", text="Save As Default", icon='FILE_TICK')

    col.separator()
    footer = col.column(align=True)
    footer.enabled = False
    footer.label(text=f"Super Skin Pro v{ADDON_VERSION}")
    _draw_build_versions(footer)
    footer.label(text="Created by TomaTactics")
    footer.label(text="© 2026 TomaTactics. All rights reserved.")


def home_line_count() -> int:
    from .. import ADDON_NAME
    from .registry.register_api import UnifiedRegistry

    lines = 5
    if UnifiedRegistry.get_by_id("support_report") is not None:
        lines += 1
    if hasattr(bpy.types.WindowManager, "superskin_show_dev_debugger"):
        lines += 1
    if any(ext.supports_developer_override() for ext in UnifiedRegistry.get_all()):
        lines += 1
    if "Dev" in ADDON_NAME:
        lines += 3
    return lines




_SECTION_ROWS = {"display": 3.0, "weight_apply": 2.0, "overlay_color": 10.5, "bone_picker": 4.0}
_DEFAULT_SECTION_ROWS = 3.0


def _interface_sections(context):
    if getattr(context.window_manager, "superskin_controller_prefs", None) is None:
        return []
    return [("display", "Display", _draw_display_section)]


def _theme_sections(context):
    from .registry.register_api import UnifiedRegistry

    sections = []
    for ext in UnifiedRegistry.get_by_tab('PREFERENCE'):
        if ext.get_theme() is None:
            continue
        title = getattr(ext, "preference_title", None) or ext.get_section_title() or ext.get_id()
        sections.append((ext.get_id(), title,
                         lambda body, ctx, ext=ext: ext.draw_section_for_tab(body, ctx, 'PREFERENCE')))
    return sections


def _draw_display_section(body, context):
    from .registry.register_api import UnifiedRegistry

    col = body.column()
    col.use_property_split = True
    col.use_property_decorate = False
    col.prop(context.window_manager.superskin_controller_prefs, "show_shortcut_hint")
    for ext in UnifiedRegistry.get_all():
        ext.draw_display_rows(body, context)


def _draw_sections(layout, context, sections):
    from .template_ui import SECTION_GAP, settings_section

    layout.use_property_decorate = False
    drawn = []
    for index, (section_id, title, draw) in enumerate(sections):
        if index:
            layout.separator(factor=SECTION_GAP)
        body = settings_section(layout, title, f"superskin_settings_{section_id}")
        if body is not None:
            draw(body, context)
        drawn.append((_SECTION_ROWS.get(section_id, _DEFAULT_SECTION_ROWS), body is not None))
    return drawn


def draw_interface_body(layout, context):
    return _draw_sections(layout, context, _interface_sections(context))


def draw_themes_body(layout, context):
    from .ops_themes import draw_themes_header

    draw_themes_header(layout, context)
    layout.separator(factor=0.4)
    return _draw_sections(layout, context, _theme_sections(context))


def interface_section_rows(context):
    return [(_SECTION_ROWS.get(section_id, _DEFAULT_SECTION_ROWS), True)
            for section_id, _title, _draw in _interface_sections(context)]


def theme_section_rows(context):
    return [(_SECTION_ROWS.get(section_id, _DEFAULT_SECTION_ROWS), True)
            for section_id, _title, _draw in _theme_sections(context)]


def _draw_build_versions(layout):
    from .. import ADDON_NAME
    from .utils.build_version import addon_version
    from ..core_subsystems.rust_weight_engine import RustWeightEngine

    if "Dev" not in ADDON_NAME:
        return
    col = layout.column(align=True)
    col.enabled = False
    col.label(text=f"Dev Build {addon_version()}")
    try:
        state, rust_version = RustWeightEngine.build_version()
    except Exception:
        state, rust_version = "unavailable", None
    if state == "ok":
        col.label(text=f"Rust {rust_version}")
    elif state == "unknown":
        col.label(text="Rust unknown (old binary)")
    else:
        col.label(text="Rust unavailable")



def draw_dev_debugger_body(layout, context):
    from .registry.register_api import UnifiedRegistry

    layout.use_property_decorate = False

    extensions = UnifiedRegistry.get_by_tab('DEV_DEBUG')
    for i, ext in enumerate(extensions):
        if i > 0:
            layout.separator(factor=0.2)
        draw_collapsible_box_ext(layout, context, ext, 'DEV_DEBUG')
