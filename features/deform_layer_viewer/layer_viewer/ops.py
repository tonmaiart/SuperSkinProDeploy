
import bpy

from ....core.facade import CoreFacade
from ....interface.utils.utils import (
    _has_layer_system,
    _resolve_layer_target,
    _enforce_visualizer_from_tab_state,
    exit_mask_mode_if_active,
    layer_stack_is_empty,
    mask_editing_paused,
    sync_layers_to_ui_collection,
    _run_in_object_context,
    _run_preserving_paint_session,
    _select_only_layer,
    selected_layer_slots,
)
from ....interface.template_ui.select_ops import (
    get_adapter,
)
from . import object_selector
from .object_selector import _armature_for_mesh
from .ui import bone_follows_active_layer


def _run_layer_edit(context, obj, callback):
    def _edit():
        with bone_follows_active_layer(context, obj):
            return callback()
    return object_selector.run_with_object_active(context, obj, _edit)


def _selection_split_reason(obj, selected):
    stack = list(obj.superskin_layers_collection)
    positions = [i for i, item in enumerate(stack) if item.index in selected]
    if not positions:
        return None
    if positions[-1] - positions[0] + 1 != len(positions):
        return "Another layer lies between the selected layers"
    if len({stack[i].group_id for i in positions}) > 1:
        return "The selected layers are in different Groups"
    return None


def _poll_existing_layers(cls, context):
    obj = object_selector.get_effective_mesh(context)
    if obj is None or not _has_layer_system(obj):
        return False
    if layer_stack_is_empty(obj):
        cls.poll_message_set("Every layer was removed")
        return False
    return True




class SUPERSKIN_OT_layer_remove_selected_data(bpy.types.Operator):
    """Bake the layers of every selected mesh and remove their layer data"""
    bl_idname = "superskin.layer_remove_selected_data"
    bl_label = "Bake Selected Layer Data"
    bl_description = "Bake the layers into the vertex group weights of every selected mesh and remove their SuperSkinPro layer data"
    bl_options = {'REGISTER', 'UNDO'}

    @staticmethod
    def _targets(context):
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        effective = object_selector.get_effective_mesh(context)
        if effective is not None and effective not in meshes:
            meshes.append(effective)
        return [o for o in meshes if _has_layer_system(o)]

    @classmethod
    def poll(cls, context):
        return bool(cls._targets(context))

    def invoke(self, context, event):
        count = len(self._targets(context))
        return context.window_manager.invoke_confirm(
            self, event,
            title="Bake Layers?",
            message=f"Bakes weights to vertex groups and deletes layer data for {count} mesh(es).",
            confirm_text="Bake",
        )

    def execute(self, context):
        targets = self._targets(context)

        def _remove_one(obj):
            ctrl = CoreFacade(context)

            def _teardown():
                exit_mask_mode_if_active(context, obj)
                ctrl.remove_layer_system()

            _run_in_object_context(context, _teardown)
            sync_layers_to_ui_collection(obj)

        for obj in targets:
            object_selector.run_with_object_active(context, obj, lambda o=obj: _remove_one(o))

        _enforce_visualizer_from_tab_state(context)
        self.report({'INFO'}, f"Removed layer data from {len(targets)} mesh(es)")
        return {'FINISHED'}


class SUPERSKIN_OT_layer_remove_all_data(bpy.types.Operator):
    """Bake the layers of every mesh in the scene and remove their layer data"""
    bl_idname = "superskin.layer_remove_all_data"
    bl_label = "Remove All Layer Data"
    bl_description = "Bake the layers into the vertex group weights of every mesh in the scene and remove their SuperSkinPro layer data"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any(
            o.type == 'MESH' and "ss_layers_meta" in o.data
            for o in context.scene.objects
        )

    def invoke(self, context, event):
        count = sum(
            1 for o in context.scene.objects if o.type == 'MESH' and "ss_layers_meta" in o.data
        )
        return context.window_manager.invoke_confirm(
            self, event,
            title="Bake Layers?",
            message=f"Bakes weights to vertex groups and deletes layer data for {count} mesh(es).",
            confirm_text="Bake",
        )

    def execute(self, context):
        targets = [
            o for o in context.scene.objects
            if o.type == 'MESH' and "ss_layers_meta" in o.data
        ]

        def _remove_one(obj):
            ctrl = CoreFacade(context)

            def _teardown():
                exit_mask_mode_if_active(context, obj)
                ctrl.remove_layer_system()

            _run_in_object_context(context, _teardown)
            sync_layers_to_ui_collection(obj)

        for obj in targets:
            object_selector.run_with_object_active(context, obj, lambda o=obj: _remove_one(o))

        _enforce_visualizer_from_tab_state(context)
        self.report({'INFO'}, f"Removed layer data from {len(targets)} mesh(es)")
        return {'FINISHED'}



class SUPERSKIN_OT_layer_toggle_visible_by_item(bpy.types.Operator):
    """Show or hide this layer"""
    bl_idname = "superskin.layer_toggle_visible_by_item"
    bl_label = "Toggle Visibility from List"
    bl_options = {'INTERNAL', 'UNDO'}
    layer_index: bpy.props.IntProperty()

    @classmethod
    def poll(cls, context):
        return _poll_existing_layers(cls, context)

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return {'CANCELLED'}

        selected_indices = selected_layer_slots(obj)
        if len(selected_indices) >= 2 and self.layer_index in selected_indices:
            targets = selected_indices
        else:
            targets = [self.layer_index]

        def _do_toggle():
            ctrl = CoreFacade(context)
            clicked_item = next(
                (item for item in obj.superskin_layers_collection if item.index == self.layer_index),
                None,
            )
            new_visible = not clicked_item.visible if clicked_item is not None else None
            for idx in targets:
                if new_visible is not None:
                    item = next(
                        (it for it in obj.superskin_layers_collection if it.index == idx),
                        None,
                    )
                    if item is not None and item.visible == new_visible:
                        continue
                _run_preserving_paint_session(context, ctrl.toggle_visible, idx)
            sync_layers_to_ui_collection(obj)

        _run_layer_edit(context, obj, _do_toggle)
        CoreFacade.tag_redraw_areas(None, window_manager=context.window_manager)
        return {'FINISHED'}


class SUPERSKIN_OT_layer_toggle_group_collapsed(bpy.types.Operator):
    """Expand or collapse this group"""
    bl_idname = "superskin.layer_toggle_group_collapsed"
    bl_label = "Toggle Group Collapsed"
    bl_options = {'INTERNAL', 'UNDO'}
    group_index: bpy.props.IntProperty()

    @classmethod
    def poll(cls, context):
        return _poll_existing_layers(cls, context)

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return {'CANCELLED'}

        def _do():
            ctrl = CoreFacade(context)
            ctrl.toggle_group_collapsed(self.group_index)
            sync_layers_to_ui_collection(obj)

        _run_layer_edit(context, obj, _do)
        CoreFacade.tag_redraw_areas(None, window_manager=context.window_manager)
        return {'FINISHED'}



class SUPERSKIN_OT_layer_add(bpy.types.Operator):
    """Create a new layer with empty bone and mask weights"""
    bl_idname = "superskin.layer_add"
    bl_label = "New Layer"
    bl_options = {'UNDO'}
    new_name: bpy.props.StringProperty(name="Name", default="")

    @classmethod
    def poll(cls, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None:
            return False
        if not _has_layer_system(obj) and _armature_for_mesh(obj) is None:
            cls.poll_message_set("This mesh has no Armature Modifier assigned")
            return False
        return True

    def invoke(self, context, event):
        obj = object_selector.get_effective_mesh(context)
        if obj is None:
            return {'CANCELLED'}

        def _peek_default_name():
            if not _has_layer_system(obj):
                return "Layer 1"
            return f"Layer {len(CoreFacade(context).layer_meta_list())}"

        self.new_name = object_selector.run_with_object_active(context, obj, _peek_default_name)
        return context.window_manager.invoke_props_dialog(self, width=250)

    def draw(self, context):
        self.layout.activate_init = True
        self.layout.prop(self, "new_name", text="Name")

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None:
            return {'CANCELLED'}

        def _do_add():
            ctrl = CoreFacade(context)
            ctrl.init_layer_system()
            name = self.new_name.strip() or f"Layer {len(ctrl.layer_meta_list())}"

            new_idx = _run_preserving_paint_session(context, ctrl.create_layer, name)
            _select_only_layer(obj, new_idx)
            sync_layers_to_ui_collection(obj)
            _enforce_visualizer_from_tab_state(context)

        _run_layer_edit(context, obj, _do_add)
        return {'FINISHED'}


class SUPERSKIN_OT_layer_group_new(bpy.types.Operator):
    """Create a new empty group. Use Move to Group to add layers to it"""
    bl_idname = "superskin.layer_group_new"
    bl_label = "New Group"
    bl_options = {'REGISTER', 'UNDO'}
    new_name: bpy.props.StringProperty(name="Name", default="Group")

    @classmethod
    def poll(cls, context):
        obj = object_selector.get_effective_mesh(context)
        return obj is not None and _has_layer_system(obj)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=250)

    def draw(self, context):
        self.layout.activate_init = True
        self.layout.prop(self, "new_name", text="Name")

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return {'CANCELLED'}

        def _do_add():
            ctrl = CoreFacade(context)
            name = self.new_name.strip() or "Group"
            new_idx = _run_preserving_paint_session(context, ctrl.create_group, name)
            _select_only_layer(obj, new_idx)
            sync_layers_to_ui_collection(obj)
            _enforce_visualizer_from_tab_state(context)

        _run_layer_edit(context, obj, _do_add)
        return {'FINISHED'}


class SUPERSKIN_OT_layer_remove(bpy.types.Operator):
    """Remove the selected layer(s)"""
    bl_idname = "superskin.layer_remove"
    bl_label = "Remove Layer"
    bl_options = {'UNDO'}
    layer_index: bpy.props.IntProperty(default=-1)

    @classmethod
    def poll(cls, context):
        return _poll_existing_layers(cls, context)

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return {'CANCELLED'}

        selected_indices = selected_layer_slots(obj)

        if self.layer_index == -1 and len(selected_indices) >= 2:
            def _do_multi():
                ctrl = CoreFacade(context)

                def _remove_all():
                    removed = 0
                    with mask_editing_paused(context, obj):
                        for slot in selected_indices:
                            if any(m.get("index") == slot for m in ctrl.get_meta_list()):
                                ctrl.remove_layer(slot)
                                removed += 1
                    return removed

                removed = _run_preserving_paint_session(context, _remove_all)
                _select_only_layer(obj, ctrl.active_layer_index)
                sync_layers_to_ui_collection(obj)
                _enforce_visualizer_from_tab_state(context)
                return removed

            count = _run_layer_edit(context, obj, _do_multi)
            self.report({'INFO'}, f"Removed {count} layer(s)")
            return {'FINISHED'}

        def _do():
            target = _resolve_layer_target(obj, self.layer_index)
            ctrl = CoreFacade(context)
            resolved_target = target if target >= 0 else ctrl.active_layer_index

            def _remove():
                with mask_editing_paused(context, obj):
                    ctrl.remove_layer(resolved_target)

            _run_preserving_paint_session(context, _remove)
            _select_only_layer(obj, ctrl.active_layer_index)
            sync_layers_to_ui_collection(obj)
            _enforce_visualizer_from_tab_state(context)

        _run_layer_edit(context, obj, _do)
        return {'FINISHED'}


class SUPERSKIN_OT_layer_move(bpy.types.Operator):
    bl_idname = "superskin.layer_move"
    bl_label = "Move Layer"
    bl_options = {'INTERNAL', 'UNDO'}
    layer_index: bpy.props.IntProperty(default=-1)
    direction: bpy.props.IntProperty(default=-1)

    @classmethod
    def description(cls, context, properties):
        if properties.direction < 0:
            return "Move the selected layers up the stack"
        return "Move the selected layers down the stack"

    @classmethod
    def poll(cls, context):
        if not _poll_existing_layers(cls, context):
            return False
        obj = object_selector.get_effective_mesh(context)
        selected = set(selected_layer_slots(obj))
        if len(selected) < 2:
            return True
        if any(item.is_group for item in obj.superskin_layers_collection if item.index in selected):
            cls.poll_message_set("A Group moves alone, with its own layers")
            return False
        reason = _selection_split_reason(obj, selected)
        if reason:
            cls.poll_message_set(reason)
            return False
        return True

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return {'CANCELLED'}
        selected = selected_layer_slots(obj)
        if self.layer_index < 0 and len(selected) > 1:
            return self._move_selection(context, obj, selected)

        def _do():
            target = _resolve_layer_target(obj, self.layer_index)
            ctrl = CoreFacade(context)
            resolved_target = target if target >= 0 else ctrl.active_layer_index

            moved = _run_preserving_paint_session(context, ctrl.move_layer, resolved_target, self.direction)

            if moved:
                _select_only_layer(obj, resolved_target)
            sync_layers_to_ui_collection(obj)
            _enforce_visualizer_from_tab_state(context)
            return moved

        moved = _run_layer_edit(context, obj, _do)

        if not moved:
            self.report({'INFO'}, "Layer is at stack boundary — cannot move further")
        return {'FINISHED'}

    def _move_selection(self, context, obj, selected):
        stack = [item.index for item in obj.superskin_layers_collection]
        order = sorted(selected, key=stack.index, reverse=self.direction > 0)

        def _do():
            ctrl = CoreFacade(context)

            def _move_all():
                if not ctrl.move_layer(order[0], self.direction):
                    return False
                for slot in order[1:]:
                    ctrl.move_layer(slot, self.direction)
                return True

            moved = _run_preserving_paint_session(context, _move_all)
            sync_layers_to_ui_collection(obj)
            _enforce_visualizer_from_tab_state(context)
            return moved

        if not _run_layer_edit(context, obj, _do):
            self.report({'INFO'}, "Layer is at stack boundary — cannot move further")
        return {'FINISHED'}


class SUPERSKIN_OT_layer_duplicate(bpy.types.Operator):
    """Duplicate the selected layer(s)"""
    bl_idname = "superskin.layer_duplicate"
    bl_label = "Duplicate Layer"
    bl_options = {'INTERNAL', 'UNDO'}
    layer_index: bpy.props.IntProperty(default=-1)

    @classmethod
    def poll(cls, context):
        return _poll_existing_layers(cls, context)

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return {'CANCELLED'}

        selected_indices = selected_layer_slots(obj)
        group_indices = {item.index for item in obj.superskin_layers_collection if item.is_group}
        selected_indices = [i for i in selected_indices if i not in group_indices]

        if self.layer_index == -1 and len(selected_indices) >= 2:
            def _do_multi():
                ctrl = CoreFacade(context)
                new_indices = []
                for idx in sorted(selected_indices):
                    new_idx = _run_preserving_paint_session(context, ctrl.duplicate_layer, idx)
                    if new_idx is not None and new_idx >= 0:
                        new_indices.append(new_idx)

                if new_indices:
                    _select_only_layer(obj, new_indices[-1])
                    storage = obj.superskin_storage
                    storage.layer_selected_indices = (
                        "," + ",".join(str(i) for i in sorted(new_indices)) + ","
                    )
                    storage.layer_selection_history = ",".join(str(i) for i in new_indices)

                sync_layers_to_ui_collection(obj)
                _enforce_visualizer_from_tab_state(context)
                return len(new_indices)

            count = _run_layer_edit(context, obj, _do_multi)
            if not count:
                self.report({'WARNING'}, "Duplicate failed — selection invalid")
                return {'CANCELLED'}
            self.report({'INFO'}, f"Duplicated {count} layer(s)")
            return {'FINISHED'}

        def _do():
            target = _resolve_layer_target(obj, self.layer_index)
            ctrl = CoreFacade(context)
            resolved_target = target if target >= 0 else ctrl.active_layer_index
            if resolved_target in group_indices:
                return None

            new_idx = _run_preserving_paint_session(context, ctrl.duplicate_layer, resolved_target)
            if new_idx is not None and new_idx >= 0:
                _select_only_layer(obj, new_idx)
            sync_layers_to_ui_collection(obj)
            _enforce_visualizer_from_tab_state(context)
            return new_idx

        result = _run_layer_edit(context, obj, _do)
        if result is None:
            self.report({'WARNING'}, "A Group can't be duplicated")
            return {'CANCELLED'}
        return {'FINISHED'}


class SUPERSKIN_OT_layer_merge_selected(bpy.types.Operator):
    """Merge the selected layers into the active layer"""
    bl_idname = "superskin.layer_merge_selected"
    bl_label = "Merge Selected Layers"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return False
        selected_indices = set(selected_layer_slots(obj))
        if len(selected_indices) < 2:
            return False
        stack = list(obj.superskin_layers_collection)
        positions = [i for i, item in enumerate(stack) if item.index in selected_indices]
        rows = [stack[i] for i in positions]
        if any(item.is_group for item in rows):
            cls.poll_message_set("A Group has no weight data to merge")
            return False
        if not any(item.visible for item in rows):
            cls.poll_message_set("Every selected layer is hidden")
            return False
        reason = _selection_split_reason(obj, selected_indices)
        if reason:
            cls.poll_message_set(reason)
            return False
        return True

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None:
            return {'CANCELLED'}
        selected_indices = selected_layer_slots(obj)
        if len(selected_indices) < 2:
            self.report({'WARNING'}, "Select at least 2 layers to merge")
            return {'CANCELLED'}

        hidden = [
            item.index for item in obj.superskin_layers_collection
            if item.index in selected_indices and not item.visible
        ]
        compose_indices = [i for i in selected_indices if i not in hidden]
        if not compose_indices:
            self.report({'WARNING'}, "Every selected layer is hidden")
            return {'CANCELLED'}

        def _do():
            ctrl = CoreFacade(context)
            target = ctrl.active_layer_index
            if target not in compose_indices:
                target = max(compose_indices)

            def _do_merge():
                with mask_editing_paused(context, obj):
                    if len(compose_indices) >= 2 and not ctrl.merge_selected_layers(compose_indices, target):
                        return False
                    for slot in hidden:
                        ctrl.remove_layer(slot)
                    if ctrl.active_layer_index != target:
                        ctrl.switch_to_layer(target)
                sync_layers_to_ui_collection(obj)
                return True

            ok = _run_preserving_paint_session(context, _do_merge)
            if not ok:
                return False

            _select_only_layer(obj, target)
            sync_layers_to_ui_collection(obj)
            _enforce_visualizer_from_tab_state(context)
            return True

        ok = _run_layer_edit(context, obj, _do)
        if not ok:
            self.report({'WARNING'}, "Merge failed — selection invalid")
            return {'CANCELLED'}
        return {'FINISHED'}


class SUPERSKIN_OT_layer_move_to_group(bpy.types.Operator):
    """Move the selected layers into a group, or out of their group"""
    bl_idname = "superskin.layer_move_to_group"
    bl_label = "Move to Group"
    bl_options = {'REGISTER', 'UNDO'}
    target_group_index: bpy.props.IntProperty(
        default=-1,
        description="An existing Group's layer index, or -1 to ungroup",
    )

    @classmethod
    def poll(cls, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return False
        selected_indices = set(selected_layer_slots(obj))
        if not selected_indices:
            return False
        if any(
            item.index in selected_indices and item.is_group
            for item in obj.superskin_layers_collection
        ):
            cls.poll_message_set("A Group can't be moved into another Group")
            return False
        return True

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None:
            return {'CANCELLED'}
        selected_indices = selected_layer_slots(obj)
        if not selected_indices:
            return {'CANCELLED'}

        target = self.target_group_index if self.target_group_index >= 0 else None

        def _do():
            ctrl = CoreFacade(context)
            ok = _run_preserving_paint_session(
                context, ctrl.move_layers_to_group, selected_indices, target,
            )
            sync_layers_to_ui_collection(obj)
            _enforce_visualizer_from_tab_state(context)
            return ok

        ok = _run_layer_edit(context, obj, _do)
        if not ok:
            self.report({'WARNING'}, "Move to Group failed")
            return {'CANCELLED'}
        return {'FINISHED'}


class SUPERSKIN_OT_layer_group_new_from_selection(bpy.types.Operator):
    """Create a new group containing the selected layers"""
    bl_idname = "superskin.layer_group_new_from_selection"
    bl_label = "New Group"
    bl_options = {'REGISTER', 'UNDO'}
    new_name: bpy.props.StringProperty(name="Name", default="Group")

    @classmethod
    def poll(cls, context):
        return SUPERSKIN_OT_layer_move_to_group.poll(context)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=250)

    def draw(self, context):
        self.layout.activate_init = True
        self.layout.prop(self, "new_name", text="Name")

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None:
            return {'CANCELLED'}
        selected_indices = selected_layer_slots(obj)
        if not selected_indices:
            return {'CANCELLED'}

        def _do():
            ctrl = CoreFacade(context)
            name = self.new_name.strip() or "Group"

            def _create_and_move():
                new_idx = ctrl.create_group(name)
                ctrl.move_layers_to_group(selected_indices, new_idx)
                return new_idx

            new_idx = _run_preserving_paint_session(context, _create_and_move)
            _select_only_layer(obj, new_idx)
            sync_layers_to_ui_collection(obj)
            _enforce_visualizer_from_tab_state(context)

        _run_layer_edit(context, obj, _do)
        return {'FINISHED'}


class SUPERSKIN_OT_layer_icon_apply(bpy.types.Operator):
    """Set the layer's icon color"""
    bl_idname = "superskin.layer_icon_apply"
    bl_label = "Set Layer Icon Color"
    bl_options = {'INTERNAL', 'UNDO'}
    icon_name: bpy.props.StringProperty(default="white")

    @classmethod
    def poll(cls, context):
        return _poll_existing_layers(cls, context)

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return {'CANCELLED'}

        selected_indices = selected_layer_slots(obj)

        def _do():
            ctrl = CoreFacade(context)
            targets = selected_indices if len(selected_indices) >= 2 else [ctrl.active_layer_index]
            for idx in targets:
                _run_preserving_paint_session(context, ctrl.set_layer_icon, idx, self.icon_name)
            sync_layers_to_ui_collection(obj)
            return len(targets)

        count = _run_layer_edit(context, obj, _do)
        if count > 1:
            self.report({'INFO'}, f"Set icon for {count} layer(s)")
        CoreFacade.tag_redraw_areas(None, window_manager=context.window_manager)
        return {'FINISHED'}


class SUPERSKIN_OT_layer_rename_active(bpy.types.Operator):
    bl_idname = "superskin.layer_rename_active"
    bl_label = "Rename Active Layer"
    bl_options = {'UNDO'}
    new_name: bpy.props.StringProperty(name="Name", default="Layer")

    @classmethod
    def poll(cls, context):
        return _poll_existing_layers(cls, context)

    def execute(self, context):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return {'CANCELLED'}

        def _do_rename():
            ctrl = CoreFacade(context)
            ctrl.rename_layer(ctrl.active_layer_index, self.new_name)
            sync_layers_to_ui_collection(obj)

        _run_layer_edit(context, obj, _do_rename)
        return {'FINISHED'}

    def invoke(self, context, event):
        obj = object_selector.get_effective_mesh(context)
        if obj is None or not _has_layer_system(obj):
            return {'CANCELLED'}

        def _do_get_name():
            return CoreFacade(context).active_layer_name()

        self.new_name = _run_layer_edit(context, obj, _do_get_name)
        return context.window_manager.invoke_props_dialog(self, width=250)

    def draw(self, context):
        self.layout.activate_init = True
        self.layout.prop(self, "new_name", text="Name")



_classes = (
    SUPERSKIN_OT_layer_remove_selected_data,
    SUPERSKIN_OT_layer_remove_all_data,
    SUPERSKIN_OT_layer_toggle_visible_by_item,
    SUPERSKIN_OT_layer_toggle_group_collapsed,
    SUPERSKIN_OT_layer_add,
    SUPERSKIN_OT_layer_group_new,
    SUPERSKIN_OT_layer_remove,
    SUPERSKIN_OT_layer_move,
    SUPERSKIN_OT_layer_duplicate,
    SUPERSKIN_OT_layer_merge_selected,
    SUPERSKIN_OT_layer_move_to_group,
    SUPERSKIN_OT_layer_group_new_from_selection,
    SUPERSKIN_OT_layer_icon_apply,
    SUPERSKIN_OT_layer_rename_active,
)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)
