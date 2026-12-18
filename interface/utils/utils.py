
import bpy
import contextlib
import json
import time
import traceback

from ... import ADDON_NAME
from ...core.facade import CoreFacade
from ...core_subsystems.topology_cache_manager import TopologyCacheManager
from ...core.layer_storage.storage_service import LayerStorageService
from ...core_subsystems.rust_weight_engine import RustWeightEngine
from ...core_subsystems.debug_logging import DebugLogService
from ...core_subsystems.profiler import ProfilerService




def _is_valid_mesh(obj):
    return bool(obj) and obj.type == 'MESH'


def _has_layer_system(obj):
    return _is_valid_mesh(obj) and "ss_layers_meta" in obj.data


def layer_stack_is_empty(obj):
    if not _has_layer_system(obj):
        return False
    try:
        return not json.loads(obj.data.get("ss_layers_meta") or "[]")
    except ValueError:
        return False




def refuse_without_layers(op, obj):
    if not layer_stack_is_empty(obj):
        return False
    op.report({'WARNING'}, "No layer found")
    return True


def exit_mask_mode_if_active(context, obj):
    in_mask = context.scene.superskin_is_mask_mode
    if not in_mask:
        return False

    ctrl = CoreFacade(context)
    prev_mode = obj.mode if obj else 'OBJECT'
    was_suppressing = context.scene.superskin_internal_transaction
    context.scene.superskin_internal_transaction = True
    try:
        if prev_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        context.scene.superskin_is_mask_mode = False
        active_vg_idx = obj.vertex_groups.active_index
        if active_vg_idx >= 0:
            ctrl.exit_mask_editing_context(active_vg_idx)
        if prev_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode=prev_mode)
    finally:
        context.scene.superskin_internal_transaction = was_suppressing
    return True


@contextlib.contextmanager
def mask_editing_paused(context, obj):
    exit_mask_mode_if_active(context, obj)
    try:
        yield
    finally:
        if (_has_layer_system(obj) and obj.superskin_storage.active_is_mask
                and not context.scene.superskin_is_mask_mode):
            CoreFacade(context).apply_active_bone()


def _acting_view3d(context):
    area = getattr(context, "area", None)
    return area if area is not None and area.type == 'VIEW_3D' else None


def force_open_super_skin_tab(context=None):
    context = context or bpy.context
    area = _acting_view3d(context)
    if area is None:
        return

    if not area.spaces.active.show_region_ui:
        area.spaces.active.show_region_ui = True

    ui_region = next((r for r in area.regions if r.type == 'UI'), None)
    if ui_region:
        with context.temp_override(area=area, region=ui_region):
            ui_region.active_panel_category = ADDON_NAME
            ui_region.tag_redraw()


def force_close_tab(context=None):
    context = context or bpy.context
    area = _acting_view3d(context)
    if area is None:
        return
    ui_region = next((r for r in area.regions if r.type == 'UI'), None)
    if ui_region and ui_region.active_panel_category == ADDON_NAME:
        with context.temp_override(area=area):
            area.spaces.active.show_region_ui = False


def is_super_skin_tab_open(context=None):
    area = _acting_view3d(context or bpy.context)
    if not area or not area.spaces.active.show_region_ui:
        return False
    ui_region = next((r for r in area.regions if r.type == 'UI'), None)
    return bool(ui_region and ui_region.active_panel_category == ADDON_NAME)


def _run_in_object_context(context, callback, *args):
    obj = context.active_object
    prev_mode = obj.mode
    was_suppressing = context.scene.superskin_internal_transaction
    context.scene.superskin_internal_transaction = True
    try:
        if prev_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        result = callback(*args)
        if prev_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode=prev_mode)
        return result
    finally:
        context.scene.superskin_internal_transaction = was_suppressing


def _run_preserving_paint_session(context, callback, *args):
    obj = context.active_object
    if CoreFacade.in_session(obj):
        return callback(*args)
    return _run_in_object_context(context, callback, *args)



_display_order_cache = {}
_display_order_cache_key = None

_influence_visible_cache = {}
_influence_visible_cache_key = None

_influence_visible_last_recompute_wall = 0.0
_INFLUENCE_VISIBLE_DEBOUNCE_SECONDS = 0.2
_INFLUENCE_EPSILON = CoreFacade.WEIGHT_FLOOR

_live_layer_snapshot = {}


def note_live_layer_write(obj, layer_int, id_to_bone, _dirty_verts) -> None:
    from ...core.shaders.shader_manager import ShaderManager
    _live_layer_snapshot[obj.name] = (ShaderManager.get_deform_generation(), layer_int, id_to_bone)


def _get_cached_display_order(arm_obj, deform_bones):
    global _display_order_cache, _display_order_cache_key

    mesh_name = ""
    arm_name = ""
    if arm_obj:
        arm_name = arm_obj.name
        if arm_obj.data:
            mesh_name = getattr(arm_obj.data, 'name', '')

    cache_key = (mesh_name, arm_name, frozenset(deform_bones))

    if _display_order_cache_key == cache_key and _display_order_cache:
        return _display_order_cache

    try:
        _display_order_cache = TopologyCacheManager.compute_bone_display_order(arm_obj, deform_bones)
    except Exception as e:
        print(f"[SuperSkinPro Error] Failed computing display_order: {e}")
        _display_order_cache = list(deform_bones)

    _display_order_cache_key = cache_key
    return _display_order_cache


def _get_visible_influence_bones(context, data):
    global _influence_visible_cache, _influence_visible_cache_key
    global _influence_visible_last_recompute_wall

    from ...core.layer_storage.temp_vg_bridge import is_paint_session
    from ...core.shaders.shader_manager import ShaderManager

    mesh_data = data.data
    in_session = is_paint_session(data)

    if in_session:
        cache_key = (id(mesh_data), 'SESSION', ShaderManager.get_deform_generation())
    else:
        active_layer_idx = mesh_data.get("ss_active_layer", 0)
        raw_blob = mesh_data.get(f"ss_layer_{active_layer_idx}", "")
        cache_key = (id(mesh_data), active_layer_idx, hash(raw_blob))

    if _influence_visible_cache_key == cache_key:
        return set(_influence_visible_cache)

    now = time.monotonic()
    if in_session:
        if (CoreFacade.is_addon_stroke_active(data.name) and _influence_visible_cache_key is not None
                and _influence_visible_cache_key[:2] == cache_key[:2]):
            return set(_influence_visible_cache)

        live = _live_layer_snapshot.get(data.name)
        if live is not None and live[0] == cache_key[2]:
            _, layer_int, id_to_bone = live
            bones_above = getattr(layer_int, "bones_above", None)
            bone_ids = (bones_above(_INFLUENCE_EPSILON) if bones_above is not None else
                        {b for row in layer_int.values() for b, w in row.items() if w > _INFLUENCE_EPSILON})
            _influence_visible_cache = frozenset(id_to_bone[b] for b in bone_ids if b in id_to_bone)
            _influence_visible_cache_key = cache_key
            _influence_visible_last_recompute_wall = now
            return set(_influence_visible_cache)

        from ...core.layer_storage.temp_vg_bridge import loaded_influence, temp_layer_index
        seeded = loaded_influence(data, temp_layer_index(data), cache_key[2])
        if seeded is not None:
            bone_to_id, _ = LayerStorageService(mesh_data).get_local_mapping(data)
            _influence_visible_cache = frozenset(b for b in seeded if b in bone_to_id)
            _influence_visible_cache_key = cache_key
            _influence_visible_last_recompute_wall = now
            return set(_influence_visible_cache)

    storage = LayerStorageService(mesh_data)
    if in_session:
        from ...core.layer_storage.temp_vg_bridge import temp_layer_index
        layer_idx = temp_layer_index(data)
    else:
        layer_idx = mesh_data.get("ss_active_layer", 0)
    arrays = storage.read_layer_arrays(layer_idx)
    if arrays is not None:
        import numpy as np
        names, _verts, _lens, name_idx, weights = arrays
        bone_to_id, _ = storage.get_local_mapping(data)
        used = np.unique(np.asarray(name_idx)[np.asarray(weights) > _INFLUENCE_EPSILON]).tolist()
        _influence_visible_cache = frozenset(names[i] for i in used if names[i] in bone_to_id)
        _influence_visible_cache_key = cache_key
        _influence_visible_last_recompute_wall = now
        return set(_influence_visible_cache)

    if (now - _influence_visible_last_recompute_wall) < _INFLUENCE_VISIBLE_DEBOUNCE_SECONDS:
        return set(_influence_visible_cache)

    raw_layer_dict = storage.read_layer_dict(layer_idx)

    bone_to_id, id_to_bone = storage.get_local_mapping(data)

    layer_int: dict[int, dict[int, float]] = {}
    for v_idx, weights in raw_layer_dict.items():
        v_int = int(v_idx)
        inner = {}
        if isinstance(weights, dict):
            for b_name, w in weights.items():
                b_id = bone_to_id.get(b_name)
                if b_id is not None:
                    inner[b_id] = float(w)
        layer_int[v_int] = inner

    rust = RustWeightEngine("influence_scanner")
    rust_set = rust.call("rust_get_visible_influence_bones", layer_int)

    visible_bones = set()
    if rust_set:
        for b_id in rust_set:
            b_name = id_to_bone.get(b_id)
            if b_name:
                visible_bones.add(b_name)

    DebugLogService.log(
        "core_pipeline",
        f"_get_visible_influence_bones() recompute: obj={data.name!r} "
        f"in_session={in_session} raw_layer_dict verts={len(raw_layer_dict)} "
        f"rust_set={rust_set!r} visible_bones={sorted(visible_bones)!r} "
        f"obj.mode={getattr(data, 'mode', '?')}",
    )

    _influence_visible_cache = frozenset(visible_bones)
    _influence_visible_cache_key = cache_key
    _influence_visible_last_recompute_wall = now
    return set(visible_bones)


def _get_display_order_impl(context, data):
    items = data.vertex_groups
    arm_obj = next((m.object for m in data.modifiers
                    if m.type == 'ARMATURE' and m.object), None)
    deform_bones = set()
    if arm_obj:
        deform_bones = {b.name for b in arm_obj.data.bones if b.use_deform}

    if arm_obj and deform_bones:
        try:
            ordered_names = _get_cached_display_order(arm_obj, deform_bones)
        except Exception:
            traceback.print_exc()
            return [i for i, item in enumerate(items) if item.name in deform_bones]

        name_to_idx = {item.name: i for i, item in enumerate(items)}
        result = []
        for name in ordered_names:
            idx = name_to_idx.get(name)
            if idx is not None:
                result.append(idx)

        DebugLogService.log(
            "bone_id",
            f"_get_display_order_impl(): ordered_names_count={len(ordered_names)} "
            f"result_indices_count={len(result)} dropped={len(ordered_names) - len(result)}",
        )
        return result
    return []


def highlight_bone_row(obj, bone_name):
    row = obj.superskin_bones_collection.find(bone_name)
    if row >= 0 and obj.superskin_bones_idx != row:
        obj.superskin_bones_idx = row


def _follow_moved_groups(obj, old_rows, vg_list):
    storage = obj.superskin_storage
    name_at = {idx: name for name, idx, _lock in old_rows}
    last = storage.last_clicked_index
    if last < 0 or name_at.get(last) != storage.active_bone_name:
        return
    index_of = {vg.name: i for i, vg in enumerate(vg_list)}
    new_last = index_of.get(storage.active_bone_name, -1)
    if new_last in (last, -1):
        return
    storage.last_clicked_index = new_last
    names = (name_at.get(int(k)) for k in storage.selection_history.split(",") if k.strip().isdigit())
    storage.selection_history = ",".join(str(index_of[n]) for n in names if n in index_of)


def sync_bones_to_ui_collection(obj):
    if not obj or obj.type != 'MESH':
        return

    DebugLogService.log("bone_id", f"sync_bones_to_ui_collection() ENTRY: obj={obj.name!r}")

    with CoreFacade.profile_section("interface.sync_bones.order"):
        order = _get_display_order_impl(None, obj)
    vg_list = list(obj.vertex_groups)

    try:
        from ...core_subsystems.layer_compositor import LayerCompositor
        _sto = LayerStorageService(obj.data)
        with CoreFacade.profile_section("interface.sync_bones.locks"):
            locks = LayerCompositor.get_bone_locks(_sto.read_meta_list(), _sto.get_active_layer_index())
    except Exception:
        locks = {}

    col = obj.superskin_bones_collection
    wanted = [(vg_list[i].name, i, locks.get(vg_list[i].name, False)) for i in order if 0 <= i < len(vg_list)]
    current = [(item.name, item.vg_index, item.lock_weight) for item in col]
    if current != wanted:
        with CoreFacade.profile_section("interface.sync_bones.rebuild"):
            _follow_moved_groups(obj, current, vg_list)
            _rebuild_bone_rows(col, wanted)
    last = obj.superskin_storage.last_clicked_index
    if 0 <= last < len(vg_list):
        highlight_bone_row(obj, vg_list[last].name)

    DebugLogService.log(
        "bone_id",
        f"sync_bones_to_ui_collection() EXIT: {len(col)} bone rows, "
        f"superskin_bones_idx={obj.superskin_bones_idx}",
    )


def _rebuild_bone_rows(col, rows):
    col.clear()
    for name, vg_index, locked in rows:
        item = col.add()
        item.name = name
        item.vg_index = vg_index
        item.lock_weight = locked




def _resolve_layer_target(obj, layer_index_prop):
    if layer_index_prop >= 0:
        return layer_index_prop
    col = obj.superskin_layers_collection
    idx = obj.superskin_layers_idx
    if 0 <= idx < len(col):
        return col[idx].index
    return -1


def _select_only_layer(obj, slot_index: int):
    storage = obj.superskin_storage
    storage.layer_selected_indices = f",{slot_index}," if slot_index >= 0 else ""
    storage.layer_selection_history = str(slot_index) if slot_index >= 0 else ""


def selected_layer_slots(obj):
    raw = obj.superskin_storage.layer_selected_indices
    picked = {int(k) for k in raw.split(",") if k.lstrip("-").isdigit()} if raw else set()
    if not picked:
        return []
    try:
        meta = json.loads(obj.data.get("ss_layers_meta") or "[]")
    except ValueError:
        return []
    return sorted(picked & {entry.get("index") for entry in meta})


def _clear_layer_list(obj):
    if len(obj.superskin_layers_collection):
        obj.superskin_layers_collection.clear()
    storage = obj.superskin_storage
    if storage.layer_selected_indices or storage.layer_selection_history:
        storage.layer_selected_indices = ""
        storage.layer_selection_history = ""


def _enforce_visualizer_from_tab_state(context):
    CoreFacade.tag_redraw_areas(window_manager=context.window_manager)


_last_known_meta = {}

_last_known_vg_names = {}

_last_ui_mirror_sync_wall = {}
_UI_MIRROR_SYNC_DEBOUNCE_SECONDS = 0.2


def sync_layers_to_ui_collection(obj):
    meta_raw = obj.data.get("ss_layers_meta")
    if not meta_raw:
        _clear_layer_list(obj)
        return
    try:
        meta = json.loads(meta_raw)
    except Exception as e:
        print(f"Layer system synchronisation failed: {e}")
        return

    col = obj.superskin_layers_collection
    active_idx = obj.data.get("ss_active_layer", 0)

    col.clear()
    for display_pos, entry in enumerate(meta):
        slot_idx = entry.get("index", display_pos)
        item = col.add()
        item.name = entry.get("name", f"Layer {display_pos}")
        item.index = slot_idx
        item.visible = entry.get("visible", True)
        item.icon = entry.get("icon", "NONE")
        item.is_group = bool(entry.get("is_group", False))
        group_id = entry.get("group_id")
        item.group_id = group_id if group_id is not None else -1
        item.collapsed = bool(entry.get("collapsed", False))
        if slot_idx == active_idx:
            obj.superskin_layers_idx = display_pos

    global _last_known_meta
    _last_known_meta[obj.data.name] = meta_raw



def _reflatten_if_vg_names_changed(obj):
    from ...core.layer_storage.temp_vg_bridge import is_paint_session
    if is_paint_session(obj):
        return

    key = obj.data.name
    current_names = frozenset(
        vg.name for vg in obj.vertex_groups if not vg.name.startswith(CoreFacade.TEMP_VG_PREFIX)
    )
    previous_names = _last_known_vg_names.get(key)
    _last_known_vg_names[key] = current_names

    if previous_names is None:
        DebugLogService.log(
            "bone_id",
            f"_reflatten_if_vg_names_changed(): obj={obj.name!r} baseline "
            f"vg_names={sorted(current_names)!r} (first tick for this mesh, "
            f"no reflatten)",
        )
        return

    if previous_names == current_names:
        return

    added = current_names - previous_names
    removed = previous_names - current_names
    DebugLogService.log(
        "bone_id",
        f"_reflatten_if_vg_names_changed(): obj={obj.name!r} VG NAME CHANGE "
        f"detected -- added={sorted(added)!r} removed={sorted(removed)!r} -- "
        f"triggering flatten_visible_layers_to_mesh()",
    )

    from ...core.shaders.shader_manager import ShaderManager
    from ...core_subsystems.layer_compositor import LayerCompositor as _LC

    storage = LayerStorageService(obj.data)
    if removed:
        storage.drop_unmanaged_all_layers()
    diagnose = ProfilerService.is_enabled()

    if diagnose:
        for name in sorted(added):
            per_layer_counts = {}
            for layer_idx, raw in storage.harvest_layer_data_map().items():
                decoded = _LC.decode(raw)
                total = 0.0
                count = 0
                for v_weights in decoded.values():
                    w = v_weights.get(name)
                    if w:
                        total += w
                        count += 1
                if count:
                    per_layer_counts[layer_idx] = (count, round(total, 4))
            DebugLogService.log(
                "bone_id",
                f"_reflatten_if_vg_names_changed(): storage pre-flatten check "
                f"name={name!r} -- per_layer(vert_count, total_weight)="
                f"{per_layer_counts!r}",
            )

    storage.flatten_visible_layers_to_mesh(obj)
    obj.data.update()
    obj.update_tag()

    if diagnose:
        for name in sorted(added):
            vg = obj.vertex_groups.get(name)
            if vg is None:
                DebugLogService.log(
                    "bone_id",
                    f"_reflatten_if_vg_names_changed(): post-flatten check "
                    f"name={name!r} -- NO LIVE VG FOUND (unexpected, name was "
                    f"just added)",
                )
                continue
            storage_v_idxs = set()
            for layer_idx, raw in storage.harvest_layer_data_map().items():
                decoded = _LC.decode(raw)
                for v_idx, v_weights in decoded.items():
                    if v_weights.get(name):
                        storage_v_idxs.add(int(v_idx))
            if not storage_v_idxs:
                DebugLogService.log(
                    "bone_id",
                    f"_reflatten_if_vg_names_changed(): post-flatten check "
                    f"name={name!r} -- no weighted vertex found in storage "
                    f"to check",
                )
                continue
            nonzero = 0
            zero_sample = []
            for v_idx in storage_v_idxs:
                try:
                    real_w = next(
                        (g.weight for g in obj.data.vertices[v_idx].groups
                         if g.group == vg.index),
                        0.0,
                    )
                except Exception as e:
                    real_w = 0.0
                if real_w > _INFLUENCE_EPSILON:
                    nonzero += 1
                elif len(zero_sample) < 5:
                    zero_sample.append(v_idx)
            DebugLogService.log(
                "bone_id",
                f"_reflatten_if_vg_names_changed(): post-flatten check "
                f"name={name!r} vg_index={vg.index} -- {nonzero}/{len(storage_v_idxs)} "
                f"storage-weighted vertices came back nonzero on the real VG "
                f"(zero_sample verts={zero_sample!r})",
            )
    ShaderManager.bump_deform_generation()
    obj[CoreFacade.DEFORM_GEN_KEY] = obj.get(CoreFacade.DEFORM_GEN_KEY, 0) + 1
    ShaderManager().invalidate_and_redraw()

    DebugLogService.log(
        "bone_id",
        f"_reflatten_if_vg_names_changed(): obj={obj.name!r} flatten complete, "
        f"deform_gen={ShaderManager.get_deform_generation()}",
    )


_last_known_deform_names = {}


def _follow_bone_renames_if_names_changed(obj):
    names = tuple(sorted(CoreFacade.deform_bone_names(obj)))
    if _last_known_deform_names.get(obj.data.name) == names:
        return
    _last_known_deform_names[obj.data.name] = names
    if LayerStorageService(obj.data).follow_bone_renames():
        from ...core.shaders.shader_manager import ShaderManager
        ShaderManager().invalidate_and_redraw()


@bpy.app.handlers.persistent
def _superskin_layers_depsgraph_handler(scene, depsgraph):
    armature_touched = False
    for update in depsgraph.updates:
        obj = update.id
        if isinstance(obj, bpy.types.Object) and obj.type == 'MESH':
            try:
                if CoreFacade.is_addon_stroke_active(obj.name):
                    continue
                if "ss_layers_meta" in obj.data:
                    mesh_key = obj.data.name
                    now = time.monotonic()
                    if now - _last_ui_mirror_sync_wall.get(mesh_key, 0.0) >= _UI_MIRROR_SYNC_DEBOUNCE_SECONDS:
                        _last_ui_mirror_sync_wall[mesh_key] = now
                        with CoreFacade.profile_section("interface.depsgraph.sync_layers"):
                            sync_layers_to_ui_collection(obj)
                        with CoreFacade.profile_section("interface.depsgraph.sync_bones"):
                            sync_bones_to_ui_collection(obj)
                    with CoreFacade.profile_section("interface.depsgraph.reflatten_check"):
                        _reflatten_if_vg_names_changed(obj)
            except Exception as e:
                DebugLogService.log(
                    "bone_id",
                    f"_superskin_layers_depsgraph_handler() EXCEPTION on "
                    f"obj={getattr(obj, 'name', '?')!r}: {e!r}\n{traceback.format_exc()}",
                )
        elif (isinstance(obj, bpy.types.Object) and obj.type == 'ARMATURE') \
                or isinstance(obj, bpy.types.Armature):
            armature_touched = True

    if armature_touched:
        for mesh_obj in bpy.data.objects:
            if mesh_obj.type != 'MESH' or "ss_layers_meta" not in mesh_obj.data:
                continue
            if not any(m.type == 'ARMATURE' and m.object for m in mesh_obj.modifiers):
                continue
            try:
                _follow_bone_renames_if_names_changed(mesh_obj)
                sync_bones_to_ui_collection(mesh_obj)
            except Exception as e:
                DebugLogService.log(
                    "bone_id",
                    f"_superskin_layers_depsgraph_handler() ARMATURE-resync EXCEPTION on "
                    f"obj={mesh_obj.name!r}: {e!r}\n{traceback.format_exc()}",
                )


@bpy.app.handlers.persistent
def _superskin_layers_load_handler(dummy):
    for obj in bpy.data.objects:
        if obj.type == 'MESH' and "ss_layers_meta" in obj.data:
            try:
                sync_layers_to_ui_collection(obj)
                sync_bones_to_ui_collection(obj)
            except Exception as e:
                DebugLogService.log(
                    "bone_id",
                    f"_superskin_layers_load_handler() EXCEPTION on "
                    f"obj={obj.name!r}: {e!r}\n{traceback.format_exc()}",
                )



@bpy.app.handlers.persistent
def _superskin_influence_undo_handler(*_):
    from ...core.shaders.shader_manager import ShaderManager
    ShaderManager.bump_deform_generation()
    _live_layer_snapshot.clear()


def register():
    bpy.app.handlers.depsgraph_update_post.append(_superskin_layers_depsgraph_handler)
    bpy.app.handlers.load_post.append(_superskin_layers_load_handler)
    bpy.app.handlers.undo_post.append(_superskin_influence_undo_handler)
    bpy.app.handlers.redo_post.append(_superskin_influence_undo_handler)
    CoreFacade.debug_log("core_pipeline", "interface.utils.utils: depsgraph_update_post / load_post handlers registered")


def unregister():
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        while _superskin_influence_undo_handler in handlers:
            handlers.remove(_superskin_influence_undo_handler)
    try:
        bpy.app.handlers.load_post.remove(_superskin_layers_load_handler)
    except Exception:
        pass
    try:
        bpy.app.handlers.depsgraph_update_post.remove(_superskin_layers_depsgraph_handler)
    except Exception:
        pass