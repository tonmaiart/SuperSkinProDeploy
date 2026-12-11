
import bpy

from ....interface.utils.op_exec import run_domain_via_unified
from ...weight_apply.public_api import show_selection_tool


class MESH_OT_ssp_limit_total_select_exceeded(bpy.types.Operator):
    """Select vertices influenced by more bones than Max Influences"""
    bl_idname = "mesh.ssp_limit_total_select_exceeded"
    bl_label = "Select Exceeded Vertices"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return (context.active_object is not None and
                context.active_object.type == 'MESH')

    def execute(self, context):
        result = run_domain_via_unified(context, "weight_toolkit", "select_exceeded")
        if 'FINISHED' in result:
            show_selection_tool(context)
        return result


class MESH_OT_ssp_limit_total_apply(bpy.types.Operator):
    """Limit the selected vertices (or the whole mesh if none are selected) to Max Influences bones"""
    bl_idname = "mesh.ssp_limit_total_apply"
    bl_label = "Limit Total"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return (context.active_object is not None and
                context.active_object.type == 'MESH')

    def execute(self, context):
        return run_domain_via_unified(context, "weight_toolkit", "limit_total")


class MESH_OT_ssp_normalize_layer(bpy.types.Operator):
    """Normalize the active layer's weights on the selected vertices (or the whole mesh if none are selected) so each sums to 1.0; locked bones are kept"""
    bl_idname = "mesh.ssp_normalize_layer"
    bl_label = "Normalize"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return (context.active_object is not None and
                context.active_object.type == 'MESH')

    def execute(self, context):
        return run_domain_via_unified(context, "weight_toolkit", "normalize")


def register():
    bpy.utils.register_class(MESH_OT_ssp_limit_total_select_exceeded)
    bpy.utils.register_class(MESH_OT_ssp_limit_total_apply)
    bpy.utils.register_class(MESH_OT_ssp_normalize_layer)
    bpy.types.Scene.superskin_limit_total_max_influences = bpy.props.IntProperty(
        name="Max Influences", description="Bones kept per vertex when clamping",
        default=4, min=1, max=32,
    )


def unregister():
    try:
        del bpy.types.Scene.superskin_limit_total_max_influences
    except Exception:
        pass
    bpy.utils.unregister_class(MESH_OT_ssp_normalize_layer)
    bpy.utils.unregister_class(MESH_OT_ssp_limit_total_apply)
    bpy.utils.unregister_class(MESH_OT_ssp_limit_total_select_exceeded)
