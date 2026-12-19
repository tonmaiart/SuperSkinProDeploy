import bpy


class SuperSkinAdvancedSettings(bpy.types.PropertyGroup):
    bone_list_filter_mode: bpy.props.EnumProperty(
        name="Bone List Filter",
        description="Filter mode for the Deform Bones list — a single "
                    "cycle button steps through these two states",
        items=[
            ('NONE', "Show All", "Show every bone row, no filtering applied",
             'LONGDISPLAY', 0),
            ('INFLUENCE', "Influence",
             "Show only bones that possess weight inside this layer",
             'BONE_DATA', 1),
        ],
        default='NONE',
    )

class SuperSkinSelectionStorage(bpy.types.PropertyGroup):
    last_clicked_index: bpy.props.IntProperty(
        default=-1,
        description="Index of the active row in the Deform Bones list",
    )
    selection_history: bpy.props.StringProperty(default="")
    selected_names: bpy.props.StringProperty(default=",")
    active_bone_name: bpy.props.StringProperty(
        default="",
        description="Last real bone made active; kept while the Mask row is "
                    "active so leaving Mask mode returns to that bone. Shared "
                    "by every layer of the mesh.",
    )

    active_is_mask: bpy.props.BoolProperty(
        default=False,
        description="The Mask row is the active row in the Deform Bones list",
    )

    filter_name: bpy.props.StringProperty(
        name="Search", default="", options={'TEXTEDIT_UPDATE'}
    )

    layer_selected_indices: bpy.props.StringProperty(
        name="Layer Selected Indices",
        default="",
        description="Comma‑bounded string of selected layer slot indices, "
                    "e.g. \",2,4,5,\".",
    )
    layer_selection_history: bpy.props.StringProperty(
        name="Layer Selection History",
        default="",
        description="Selected layers in the order they were clicked",
    )
    layer_filter_name: bpy.props.StringProperty(
        name="Layer Search",
        default="",
        description="Filter the Layer list by name; * and ? match any text",
        options={'TEXTEDIT_UPDATE'},
    )


class SuperSkinLayerItem(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Layer Name")
    index: bpy.props.IntProperty(name="Layer Index")
    visible: bpy.props.BoolProperty(name="Layer Visible", default=True)
    is_group: bpy.props.BoolProperty(
        name="Is Group",
        default=False,
        description="This row is a group header: it holds a mask but no bone weight",
    )
    group_id: bpy.props.IntProperty(
        name="Group Index",
        default=-1,
        description="The group this layer belongs to, or -1 when it is in no group",
    )
    collapsed: bpy.props.BoolProperty(
        name="Group Collapsed",
        default=False,
        description="Hide this group's layers in the Layer list",
    )
    icon: bpy.props.StringProperty(
        name="Layer Icon Color",
        default="NONE",
        description="Color of the layer's icon in the Layer list",
    )


class SuperSkinBoneListItem(bpy.types.PropertyGroup):
    """Mirror row for the Deform Bones list (``sync_bones_to_ui_collection``), kept in
    hierarchy display order, plus the virtual Mask row."""
    name: bpy.props.StringProperty(name="Bone Name")
    vg_index: bpy.props.IntProperty(name="Vertex Group Index", default=-1)
    is_mask: bpy.props.BoolProperty(name="Is Mask", default=False)
    lock_weight: bpy.props.BoolProperty(name="Lock Weight", default=False)


classes = [
    SuperSkinAdvancedSettings,
    SuperSkinSelectionStorage,
    SuperSkinLayerItem,
    SuperSkinBoneListItem,
]


def register():
    for cls in classes:
        bpy.utils.register_class(cls)

    bpy.types.Scene.superskin_adv_settings = bpy.props.PointerProperty(type=SuperSkinAdvancedSettings)

    bpy.types.Scene.superskin_is_mask_mode = bpy.props.BoolProperty(default=False)
    bpy.types.Scene.superskin_internal_transaction = bpy.props.BoolProperty(default=False)

    bpy.types.Object.superskin_storage = bpy.props.PointerProperty(type=SuperSkinSelectionStorage)
    bpy.types.Object.superskin_layers_collection = bpy.props.CollectionProperty(type=SuperSkinLayerItem)
    bpy.types.Object.superskin_layers_idx = bpy.props.IntProperty(name="Layer List Index", default=0)
    bpy.types.Object.superskin_bones_collection = bpy.props.CollectionProperty(type=SuperSkinBoneListItem)
    bpy.types.Object.superskin_bones_idx = bpy.props.IntProperty(name="Bone List Index", default=0)


def unregister():
    del bpy.types.Object.superskin_bones_idx
    del bpy.types.Object.superskin_bones_collection
    del bpy.types.Object.superskin_layers_idx
    del bpy.types.Object.superskin_layers_collection
    del bpy.types.Object.superskin_storage
    del bpy.types.Scene.superskin_internal_transaction
    del bpy.types.Scene.superskin_is_mask_mode
    del bpy.types.Scene.superskin_adv_settings

    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
