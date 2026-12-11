
import bpy
from ...core.facade import CoreFacade
from ...interface.utils.op_exec import run_domain_via_unified
from ...interface.utils.session_shortcuts import ToolScopedShortcut, blocked


class SUPERSKIN_OT_toggle_multi_color(ToolScopedShortcut, bpy.types.Operator):
    """Show each bone's weight in its own color"""
    bl_idname = "superskin.toggle_multi_color"
    bl_label = "Multi Color Preview (Toggle)"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return CoreFacade.is_skinning_session(context)

    def execute(self, context):
        return run_domain_via_unified(context, "overlay_color", "toggle_multi_color")

    def invoke(self, context, event):
        if blocked(self, context):
            return {'PASS_THROUGH'}
        return self.execute(context)


class SUPERSKIN_OT_toggle_in_front(ToolScopedShortcut, bpy.types.Operator):
    """Draw the mesh over every other object, or let objects in front of it hide it"""
    bl_idname = "superskin.toggle_in_front"
    bl_label = "Always In Front (Toggle)"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return CoreFacade.is_skinning_session(context)

    def execute(self, context):
        return run_domain_via_unified(context, "overlay_color", "toggle_in_front")

    def invoke(self, context, event):
        if blocked(self, context):
            return {'PASS_THROUGH'}
        return self.execute(context)


RAMP_ITEMS = (
    ('influence', "Influence", "Colors of the active bone's weight, from no influence to full"),
    ('mask', "Mask", "Colors of the active layer's mask, from none to full"),
    ('wire', "Wireframe", "Wireframe color over the shown weight or mask"),
    ('multi_wire', "Multi Color Wireframe", "Wireframe color over the Multi Color display"),
    ('shade', "Shading", "How much the lighting darkens the mesh to show its shape"),
)


class SUPERSKIN_OT_reset_color_ramp(bpy.types.Operator):
    """Put this color ramp back to its default colors"""
    bl_idname = "superskin.reset_color_ramp"
    bl_label = "Reset Colors"
    bl_options = {'INTERNAL'}

    ramp: bpy.props.EnumProperty(items=RAMP_ITEMS)

    def execute(self, context):
        from . import ramps
        ramps.reset_ramp(self.ramp)
        return {'FINISHED'}


_classes = (
    SUPERSKIN_OT_toggle_multi_color,
    SUPERSKIN_OT_toggle_in_front,
    SUPERSKIN_OT_reset_color_ramp,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
