"""Editor Python: build /Game/Environments/L_Studio with the Vampire MetaHuman.

    UnrealEditor-Cmd DigitalHuman.uproject -run=pythonscript -script=scripts/ue/build_studio.py

Creates: a surface material, floor + curved backdrop, portrait lighting (key/fill rect lights,
rim, sky light), an unbound post-process volume with fixed exposure, BP_Vampire configured for
Live Link ARKit (subject "DigitalHumanFace"), and an ADHAvatar driving it.
"""
import unreal

LEVEL = "/Game/Environments/L_Studio"
MAT = "/Game/Environments/M_StudioSurface"
CHAR = "/Game/CharacterAssemblies/Vampire/Vampire/BP_Vampire"
SUBJECT = "DigitalHumanFace"

eal = unreal.EditorAssetLibrary
mel = unreal.MaterialEditingLibrary
ats = unreal.AssetToolsHelpers.get_asset_tools()


def log(msg):
    print(f"DH_STUDIO {msg}")


# ---------------------------------------------------------------- material
if not eal.does_asset_exist(MAT):
    m = ats.create_asset("M_StudioSurface", "/Game/Environments", unreal.Material, unreal.MaterialFactoryNew())
    col = mel.create_material_expression(m, unreal.MaterialExpressionVectorParameter, -400, 0)
    col.set_editor_property("parameter_name", "Color")
    col.set_editor_property("default_value", unreal.LinearColor(0.05, 0.055, 0.065, 1))
    rough = mel.create_material_expression(m, unreal.MaterialExpressionScalarParameter, -400, 200)
    rough.set_editor_property("parameter_name", "Roughness")
    rough.set_editor_property("default_value", 0.55)
    mel.connect_material_property(col, "", unreal.MaterialProperty.MP_BASE_COLOR)
    mel.connect_material_property(rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
    mel.recompile_material(m)
    eal.save_asset(MAT)
    log("material created")
surface = unreal.load_asset(MAT)


def mi(name, color, rough):
    path = f"/Game/Environments/{name}"
    if eal.does_asset_exist(path):
        return unreal.load_asset(path)
    inst = ats.create_asset(name, "/Game/Environments", unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    mel.set_material_instance_parent(inst, surface)
    mel.set_material_instance_vector_parameter_value(inst, "Color", color)
    mel.set_material_instance_scalar_parameter_value(inst, "Roughness", rough)
    eal.save_asset(path)
    return inst


floor_mat = mi("MI_StudioFloor", unreal.LinearColor(0.035, 0.037, 0.042, 1), 0.35)
wall_mat = mi("MI_StudioWall", unreal.LinearColor(0.055, 0.065, 0.085, 1), 0.8)

# ---------------------------------------------------------------- level
# The runner (scripts/ue/build_studio.sh) deletes the old .umap first; NewLevel can't overwrite.
world = unreal.EditorLoadingAndSavingUtils.new_blank_map(False)
eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def spawn(cls, loc=(0, 0, 0), rot=(0, 0, 0), label=None):
    a = eas.spawn_actor_from_class(cls, unreal.Vector(*loc), unreal.Rotator(*rot))
    if label:
        a.set_actor_label(label)
    return a


def mesh(path, loc, scale, mat, label, rot=(0, 0, 0)):
    a = spawn(unreal.StaticMeshActor, loc, rot, label)
    c = a.static_mesh_component
    c.set_static_mesh(unreal.load_asset(path))
    c.set_world_scale3d(unreal.Vector(*scale))
    c.set_material(0, mat)
    return a


# Character faces +X toward the viewer camera (DHViewerPawn sits on +X of the avatar).
mesh("/Engine/BasicShapes/Plane", (0, 0, 0), (40, 40, 1), floor_mat, "Floor")
# curved backdrop: a big cylinder segment behind the character
mesh("/Engine/BasicShapes/Cylinder", (-900, 0, 0), (14, 30, 12), wall_mat, "Backdrop")

# rotator = (roll, pitch, yaw) in unreal.Rotator(*) order
key = spawn(unreal.RectLight, (230, 160, 230), (0, -25, -145), "KeyLight")
key.rect_light_component.set_editor_property("intensity", 22.0)
key.rect_light_component.set_editor_property("source_width", 120.0)
key.rect_light_component.set_editor_property("source_height", 120.0)
key.rect_light_component.set_editor_property("light_color", unreal.Color(255, 236, 214, 255))
fill = spawn(unreal.RectLight, (220, -220, 170), (0, -10, 135), "FillLight")
fill.rect_light_component.set_editor_property("intensity", 6.0)
fill.rect_light_component.set_editor_property("source_width", 160.0)
fill.rect_light_component.set_editor_property("source_height", 160.0)
fill.rect_light_component.set_editor_property("light_color", unreal.Color(200, 220, 255, 255))
rim = spawn(unreal.SpotLight, (-160, -120, 240), (0, -35, 35), "RimLight")
rim.spot_light_component.set_editor_property("intensity", 9000.0)
rim.spot_light_component.set_editor_property("outer_cone_angle", 30.0)
rim.spot_light_component.set_editor_property("light_color", unreal.Color(150, 190, 255, 255))
sky = spawn(unreal.SkyLight, (0, 0, 400), label="SkyLight")
sky.light_component.set_editor_property("intensity", 0.35)
sky.light_component.set_editor_property("source_type", unreal.SkyLightSourceType.SLS_SPECIFIED_CUBEMAP)
sky.light_component.set_editor_property("cubemap", unreal.load_asset("/Engine/MapTemplates/Sky/DaylightAmbientCubemap"))

pp = spawn(unreal.PostProcessVolume, label="PostProcess")
pp.set_editor_property("unbound", True)
s = pp.get_editor_property("settings")
s.set_editor_property("override_auto_exposure_method", True)
s.set_editor_property("auto_exposure_method", unreal.AutoExposureMethod.AEM_MANUAL)
s.set_editor_property("override_auto_exposure_bias", True)
s.set_editor_property("auto_exposure_bias", 11.0)
s.set_editor_property("override_vignette_intensity", True)
s.set_editor_property("vignette_intensity", 0.35)
s.set_editor_property("override_bloom_intensity", True)
s.set_editor_property("bloom_intensity", 0.25)
pp.set_editor_property("settings", s)

# ---------------------------------------------------------------- character
bp = unreal.load_asset(CHAR)
vamp_cls = unreal.BlueprintEditorLibrary.generated_class(bp)
# MetaHuman meshes face the actor's +Y; yaw -90 turns the face toward +X (camera + lights side).
vamp = eas.spawn_actor_from_class(vamp_cls, unreal.Vector(0, 0, 0), unreal.Rotator(0, 0, -90))
if vamp is None:
    raise RuntimeError(f"could not spawn {vamp_cls}")
vamp.set_actor_label("Vampire")
set_ok = []
for prop, val in [("UseLiveLink", True), ("UseARKit", True),
                  ("LiveLinkSubject", unreal.LiveLinkSubjectName(name=SUBJECT))]:
    for name in (prop,):
        try:
            vamp.set_editor_property(name, val)
            set_ok.append(f"{name}={vamp.get_editor_property(name)}")
        except Exception as e:
            set_ok.append(f"{name} FAILED ({e})")
log("character props: " + "; ".join(set_ok))

avatar = spawn(unreal.load_class(None, "/Script/DHAvatarController.DHAvatar"), (0, 0, 0), label="DigitalHuman")
avatar.set_editor_property("character_actor", vamp)
log(f"avatar -> {avatar.get_editor_property('character_actor').get_actor_label()}")

import os
if os.environ.get("DH_DEBUG_SPHERES") == "1":
    # Diagnostic: the character's own materials on plain spheres beside it.
    for i, mp in enumerate(["/Game/CharacterAssemblies/Vampire/Face/Materials/MI_Vampire_Face_Skin",
                            "/Game/CharacterAssemblies/Vampire/Face/Materials/MI_Eye_Vampire",
                            "/Game/CharacterAssemblies/Vampire/Clothing/Materials/MI_VampireCloth_Cape"]):
        mat = unreal.load_asset(mp)
        if mat is None:
            log(f"debug sphere: missing {mp}")
            continue
        mesh("/Engine/BasicShapes/Sphere", [(40, -42, 168), (40, 42, 168), (55, 0, 120)][i], (0.22, 0.22, 0.22), mat, f"Debug_{mp.split('/')[-1]}")
        log(f"debug sphere {mp}")

ok = unreal.EditorLoadingAndSavingUtils.save_map(world, LEVEL)
log(f"saved {LEVEL}: {ok}, actors={len(eas.get_all_level_actors())}")
