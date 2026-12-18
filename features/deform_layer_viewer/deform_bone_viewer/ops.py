
import bpy
import numpy as np
import traceback

from ....core.facade import CoreFacade
from ...weight_apply.public_api import mirror_bone_names, show_selection_tool, write_vertex_select
from ....interface.utils.session_shortcuts import ToolScopedShortcut
from ....interface.utils.utils import (
    _is_valid_mesh, exit_mask_mode_if_active, highlight_bone_row, layer_stack_is_empty,
)
from ....interface.template_ui.select_ops import (
    get_adapter,
)
from .ui import visible_bone_names



class SUPERSKIN_OT_toggle_vg_lock(bpy.types.Operator):
    bl_idname = "superskin.toggle_vg_lock"
    bl_label = "Toggle Vertex Group Lock"
    bl_options = {'INTERNAL', 'UNDO'}

    index: bpy.props.IntProperty()
    vg_name: bpy.props.StringProperty()

    def execute(self, context):
        obj = context.active_object
        if not obj:
            return {'CANCELLED'}

        clicked_name = self.vg_name
        if not clicked_name:
            return {'CANCELLED'}

        ctrl = CoreFacade(context)

        current_locks = ctrl.get_bone_locks()
        new_lock_state = not current_locks.get(clicked_name, False)

        pool = ctrl.get_selected_bones_pool() & visible_bone_names(context, obj)
        targets = mirror_bone_names(ctrl, pool if clicked_name in pool else (clicked_name,))
        new_locks = dict(current_locks)
        for item in obj.superskin_bones_collection:
            if item.name in targets and not item.is_mask:
                new_locks[item.name] = new_lock_state
        new_locks[clicked_name] = new_lock_state

        ctrl.set_bone_locks(new_locks)

        for item in obj.superskin_bones_collection:
            item.lock_weight = new_locks.get(item.name, False)

        if context.area:
            context.area.tag_redraw()
        return {'FINISHED'}


_LOCK_ACTION_ITEMS = (
    ('LOCK_ALL', "Lock All", "Lock every bone"),
    ('LOCK_SELECTED', "Lock Selected", "Lock the selected bones"),
    ('LOCK_UNSELECTED', "Lock Unselected", "Lock the unselected bones"),
    ('UNLOCK_ALL', "Unlock All", "Unlock every bone"),
    ('UNLOCK_SELECTED', "Unlock Selected", "Unlock the selected bones"),
    ('UNLOCK_UNSELECTED', "Unlock Unselected", "Unlock the unselected bones"),
    ('INVERT', "Invert Locks", "Invert the lock state of every bone"),
)


class SUPERSKIN_OT_bone_list_set_locks(bpy.types.Operator):
    """Lock, unlock or invert bone weight locks by selection"""

    bl_idname = "superskin.bone_list_set_locks"
    bl_label = "Set Bone Locks"
    bl_options = {'INTERNAL', 'UNDO'}

    action: bpy.props.EnumProperty(items=_LOCK_ACTION_ITEMS)

    @classmethod
    def description(cls, context, properties):
        for ident, _name, desc in _LOCK_ACTION_ITEMS:
            if ident == properties.action:
                return desc
        return cls.__doc__

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        return (obj is not None and obj.type == 'MESH'
                and hasattr(obj, "superskin_bones_collection")
                and "ss_layers_meta" in obj.data)

    def execute(self, context):
        obj = context.active_object
        ctrl = CoreFacade(context)
        current_locks = ctrl.get_bone_locks()
        visible = visible_bone_names(context, obj)
        pool = mirror_bone_names(ctrl, ctrl.get_selected_bones_pool() & visible)
        reach = mirror_bone_names(ctrl, visible)
        action = self.action

        new_locks = dict(current_locks)
        for item in obj.superskin_bones_collection:
            if item.is_mask or item.name not in reach:
                continue
            name = item.name
            selected = name in pool
            locked = current_locks.get(name, False)
            if action == 'LOCK_ALL':
                locked = True
            elif action == 'LOCK_SELECTED':
                locked = locked or selected
            elif action == 'LOCK_UNSELECTED':
                locked = locked or not selected
            elif action == 'UNLOCK_ALL':
                locked = False
            elif action == 'UNLOCK_SELECTED':
                locked = locked and not selected
            elif action == 'UNLOCK_UNSELECTED':
                locked = locked and selected
            elif action == 'INVERT':
                locked = not locked
            new_locks[name] = locked

        ctrl.set_bone_locks(new_locks)

        for item in obj.superskin_bones_collection:
            item.lock_weight = new_locks.get(item.name, False)

        if context.area:
            context.area.tag_redraw()
        return {'FINISHED'}


_SELECT_BY_LOCK_ITEMS = (
    ('ALL', "Select All", "Select every bone"),
    ('LOCKED', "Select Locked", "Select the locked bones"),
    ('UNLOCKED', "Select Unlocked", "Select the unlocked bones"),
    ('INVERT', "Invert Selection", "Invert the bone selection"),
)

_EMPTY_SELECT_REPORTS = {
    'LOCKED': "No locked bones",
    'UNLOCKED': "No unlocked bones",
}


class SUPERSKIN_OT_bone_list_select_by_lock(bpy.types.Operator):
    """Select bones by lock state, or invert the bone selection"""

    bl_idname = "superskin.bone_list_select_by_lock"
    bl_label = "Select Bones"
    bl_options = {'INTERNAL', 'UNDO'}

    action: bpy.props.EnumProperty(items=_SELECT_BY_LOCK_ITEMS)

    @classmethod
    def description(cls, context, properties):
        for ident, _name, desc in _SELECT_BY_LOCK_ITEMS:
            if ident == properties.action:
                return desc
        return cls.__doc__

    @classmethod
    def poll(cls, context):
        return SUPERSKIN_OT_bone_list_set_locks.poll(context)

    def execute(self, context):
        obj = context.active_object
        ctrl = CoreFacade(context)
        locks = ctrl.get_bone_locks()
        adapter = get_adapter('BONES')
        pool, active_key, _history = adapter.read_selection(context, obj)
        if active_key is not None:
            pool = pool | {active_key}
        action = self.action

        names = set()
        for item in obj.superskin_bones_collection:
            if item.is_mask:
                continue
            name = item.name
            locked = locks.get(name, False)
            if action == 'ALL':
                keep = True
            elif action == 'LOCKED':
                keep = locked
            elif action == 'UNLOCKED':
                keep = not locked
            else:
                keep = name not in pool
            if keep:
                names.add(name)

        if not names and action in _EMPTY_SELECT_REPORTS:
            ctrl.show_report(_EMPTY_SELECT_REPORTS[action], hold=0.8, fade=0.4)
            return {'CANCELLED'}

        if not names or active_key in names or obj.superskin_storage.active_is_mask:
            ctrl.set_selected_bones_pool(names)
        else:
            visual_order = adapter.get_keys_in_visual_order(context, obj)
            history = [k for k in visual_order if k in names]
            new_active = history[0] if history else min(names)
            was_suppressing = context.scene.superskin_internal_transaction
            context.scene.superskin_internal_transaction = True
            try:
                adapter.write_selection(context, obj, names, new_active, history or [new_active])
                adapter.on_single_select(context, obj, new_active)
            finally:
                context.scene.superskin_internal_transaction = was_suppressing
            highlight_bone_row(obj, new_active)

        if context.area:
            context.area.tag_redraw()
        return {'FINISHED'}


class SUPERSKIN_OT_bone_list_invert_selection_hover(bpy.types.Operator):
    """Invert the bone selection while the mouse is over the Deform Bones list"""

    bl_idname = "superskin.bone_list_invert_selection_hover"
    bl_label = "Invert Bone Selection"
    bl_options = {'INTERNAL', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ui_list = getattr(context, "ui_list", None)
        return (ui_list is not None
                and ui_list.bl_idname == "MESH_UL_influence_list_view"
                and SUPERSKIN_OT_bone_list_select_by_lock.poll(context))

    def execute(self, context):
        return bpy.ops.superskin.bone_list_select_by_lock(action='INVERT')


_HOVER_LIST_DOMAINS = {
    "MESH_UL_influence_list_view": 'BONES',
    "SUPERSKIN_UL_layer_list_view": 'LAYERS',
}


class SUPERSKIN_OT_cycle_bone_list_filter(bpy.types.Operator):
    """Toggle displaying only bones that influence the mesh"""

    bl_idname = "superskin.cycle_bone_list_filter"
    bl_label = "Toggle Influence Bones"
    bl_description = "Toggle displaying only bones that influence the mesh"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        wm = context.window_manager
        wm.superskin_bone_list_filter_mode = (
            'NONE' if wm.superskin_bone_list_filter_mode == 'INFLUENCE' else 'INFLUENCE'
        )
        context.area.tag_redraw()
        return {'FINISHED'}



_WEIGHT_EPSILON = CoreFacade.WEIGHT_FLOOR


def _set_vertex_selection(obj, selected_indices) -> None:
    mesh = obj.data
    flags = np.zeros(len(mesh.vertices), dtype=np.bool_)
    flags[list(selected_indices)] = True
    write_vertex_select(mesh, flags)
    mesh.update()


class OBJECT_OT_mw_select_affect_vertices(bpy.types.Operator):
    bl_idname = "object.mw_select_affect_vertices"
    bl_label = "Select Affect Vertices"
    bl_description = (
        "Select the vertices influenced by the active bone, or by the active layer's mask"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        obj = context.active_object
        if not _is_valid_mesh(obj):
            return {'CANCELLED'}

        try:
            ctrl = CoreFacade(context)
            data_ops = CoreFacade.get_clipboard_data_ops()
            if ctrl.is_mask_context():
                mask_dict = ctrl.get_active_mask_dict()
                affected_indices = data_ops.vertices_with_mask_override(mask_dict)
            else:
                active_id = ctrl.get_active_vg_id()
                if active_id is None:
                    raise ValueError("No active Vertex Group selected")
                active_name = obj.vertex_groups[active_id].name
                layer_dict = ctrl.read_active_layer()
                affected_indices = data_ops.vertices_with_weight(layer_dict, active_name)
        except ValueError as e:
            self.report({'WARNING'}, str(e))
            return {'CANCELLED'}

        _set_vertex_selection(obj, affected_indices)
        show_selection_tool(context)

        return {'FINISHED'}



class OBJECT_OT_mw_select_affect_boundary(bpy.types.Operator):
    """Select the weighted vertices along the edge of the active bone's or mask's area"""
    bl_idname = "object.mw_select_affect_boundary"
    bl_label = "Select Affect Boundary Vertices"
    bl_description = (
        "Select the weighted vertices along the edge of the active bone's or mask's area"
    )
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        obj = context.active_object
        if not _is_valid_mesh(obj):
            return {'CANCELLED'}

        try:
            ctrl = CoreFacade(context)
            if ctrl.is_mask_context():
                mask_dict = ctrl.get_active_mask_dict()
                weight_of = lambda v_idx: mask_dict.get(v_idx, 0.0)
            else:
                active_id = ctrl.get_active_vg_id()
                if active_id is None:
                    raise ValueError("No active Vertex Group selected")
                active_name = obj.vertex_groups[active_id].name
                layer_dict = ctrl.read_active_layer()
                weight_of = lambda v_idx: layer_dict.get(v_idx, {}).get(active_name, 0.0)
            neighbors = ctrl.get_cached_mesh_neighbors()
        except ValueError as e:
            self.report({'WARNING'}, str(e))
            return {'CANCELLED'}

        num_verts = len(obj.data.vertices)
        has_weight = {i: weight_of(i) > _WEIGHT_EPSILON for i in range(num_verts)}
        boundary_indices = set()
        for v_idx in range(num_verts):
            if not has_weight[v_idx]:
                continue
            for n_idx in neighbors.get(v_idx, ()):
                if not has_weight.get(n_idx, False):
                    boundary_indices.add(v_idx)
                    break

        _set_vertex_selection(obj, boundary_indices)
        show_selection_tool(context)

        return {'FINISHED'}






class OBJECT_OT_mw_select_specific_vertex_group(bpy.types.Operator):
    bl_idname = "object.mw_select_specific_vertex_group"
    bl_label = "Select Vertex Group"
    bl_options = {'INTERNAL'}

    group_name: bpy.props.StringProperty()

    def execute(self, context):
        obj = context.active_object
        if obj and self.group_name in obj.vertex_groups:
            vg = obj.vertex_groups[self.group_name]
            storage = obj.superskin_storage
            ctrl = CoreFacade(context)
            ctrl.clear_all_selected(obj)
            ctrl.add_vg_selected(obj, self.group_name)
            storage.selection_history = str(vg.index)
            storage.last_clicked_index = vg.index
            try:
                ctrl.set_active_bone_name(self.group_name)
            except Exception:
                pass
        return {'FINISHED'}





class SUPERSKIN_OT_toggle_mask_mode(bpy.types.Operator):
    """Switch between editing bone weights and the layer mask"""

    bl_idname = "superskin.toggle_mask_mode"
    bl_label = "Toggle Mask Edit"
    bl_options = {'INTERNAL'}

    enter_edit_idname: bpy.props.StringProperty(
        name="Enter Edit Operator",
        description="bl_idname to dispatch first if not already editing",
        default="",
    )
    target: bpy.props.EnumProperty(
        name="Target Sub-Mode",
        description=(
            "Edit bone weights or the layer mask"
        ),
        items=(
            ('TOGGLE', "Toggle", "Switch to the other one"),
            ('WEIGHT', "Bone Weight", "Edit bone weights"),
            ('MASK', "Mask", "Edit the layer mask"),
        ),
        default='TOGGLE',
    )

    @classmethod
    def poll(cls, context):
        obj = context.active_object
        if obj is not None and layer_stack_is_empty(obj):
            cls.poll_message_set("Every layer was removed")
            return False
        return obj is not None

    def execute(self, context):
        if self.enter_edit_idname and not CoreFacade.is_editing_weights():
            mod_name, op_name = self.enter_edit_idname.split(".", 1)
            try:
                result = getattr(getattr(bpy.ops, mod_name), op_name)()
            except RuntimeError as e:
                self.report({'WARNING'}, str(e))
                return {'CANCELLED'}
            if 'FINISHED' not in result:
                return result
            if self.target == 'TOGGLE':
                return {'FINISHED'}

        obj = context.active_object
        if not obj or obj.type != 'MESH':
            return {'CANCELLED'}

        storage = obj.superskin_storage
        ctrl = CoreFacade(context)

        is_explicit = self.target != 'TOGGLE'
        want_mask = (self.target == 'MASK') if is_explicit else (not storage.active_is_mask)

        from ....core.layer_storage.temp_vg_bridge import is_group_layer
        if is_group_layer(ctrl.storage, ctrl.active_layer_index):
            want_mask = True
        if is_explicit and storage.active_is_mask == want_mask:
            return {'FINISHED'}

        if want_mask:
            storage.active_is_mask = True
            try:
                ctrl.apply_active_bone()
                ctrl.finish()
            except Exception:
                traceback.print_exc()
        else:
            exit_mask_mode_if_active(context, obj)
            storage.active_is_mask = False
            try:
                vg_list = obj.vertex_groups
                if 0 <= storage.last_clicked_index < len(vg_list):
                    ctrl.set_active_bone_name(vg_list[storage.last_clicked_index].name)
                ctrl.apply_active_bone()
                ctrl.finish()
            except Exception:
                traceback.print_exc()

        if context.area is not None:
            context.area.tag_redraw()
        return {'FINISHED'}


class SUPERSKIN_OT_toggle_mask_mode_shortcut(ToolScopedShortcut, bpy.types.Operator):
    """Switch between editing bone weights and the layer mask"""

    bl_idname = "superskin.toggle_mask_mode_shortcut"
    bl_label = "Toggle Mask Edit"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return CoreFacade.is_skinning_session(context)

    def execute(self, context):
        return bpy.ops.superskin.toggle_mask_mode(target='TOGGLE')





_classes = (
    SUPERSKIN_OT_toggle_vg_lock,
    SUPERSKIN_OT_bone_list_set_locks,
    SUPERSKIN_OT_bone_list_select_by_lock,
    SUPERSKIN_OT_bone_list_invert_selection_hover,
    SUPERSKIN_OT_cycle_bone_list_filter,
    OBJECT_OT_mw_select_affect_vertices,
    OBJECT_OT_mw_select_affect_boundary,
    OBJECT_OT_mw_select_specific_vertex_group,
    SUPERSKIN_OT_toggle_mask_mode,
    SUPERSKIN_OT_toggle_mask_mode_shortcut,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
