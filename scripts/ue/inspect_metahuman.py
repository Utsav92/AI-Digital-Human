"""Editor Python: report what an imported MetaHuman assembly contains.

    UnrealEditor-Cmd DigitalHuman.uproject -run=pythonscript -script=scripts/ue/inspect_metahuman.py
"""
import unreal

ROOT = "/Game/MetaHumans"
reg = unreal.AssetRegistryHelpers.get_asset_registry()
assets = reg.get_assets_by_path(ROOT, recursive=True)
print(f"DH_INSPECT assets under {ROOT}: {len(assets)}")
by_class = {}
for a in assets:
    by_class.setdefault(str(a.asset_class_path.asset_name), []).append(str(a.package_name))
for cls, pkgs in sorted(by_class.items()):
    print(f"DH_INSPECT  {cls}: {len(pkgs)}  e.g. {pkgs[0]}")


def dump_blueprint(path):
    bp = unreal.load_asset(path)
    if not bp:
        print(f"DH_INSPECT missing {path}")
        return
    gen = unreal.BlueprintEditorLibrary.generated_class(bp)
    cdo = unreal.get_default_object(gen)
    print(f"DH_INSPECT == {path} ({gen.get_name()})")
    # SubobjectDataSubsystem lists the construction-script components
    sds = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    for h in sds.k2_gather_subobject_data_for_blueprint(bp):
        d = unreal.SubobjectDataBlueprintFunctionLibrary.get_data(h)
        obj = unreal.SubobjectDataBlueprintFunctionLibrary.get_object(d)
        if obj:
            extra = ""
            if isinstance(obj, unreal.SkeletalMeshComponent):
                mesh = obj.get_editor_property("skeletal_mesh_asset")
                ac = obj.get_editor_property("anim_class")
                extra = f" mesh={mesh.get_path_name() if mesh else None} anim={ac.get_name() if ac else None}"
            print(f"DH_INSPECT   component {obj.get_name()} : {obj.get_class().get_name()}{extra}")
    # blueprint variables (names are what we need to set, e.g. a Live Link subject)
    for prop in ["NewVariables"]:
        pass
    try:
        for v in bp.get_editor_property("new_variables"):
            print(f"DH_INSPECT   var {v.get_editor_property('var_name')} : {v.get_editor_property('var_type').get_editor_property('pin_category')}")
    except Exception as e:
        print(f"DH_INSPECT   (variables not readable: {e})")


for a in assets:
    n = str(a.asset_name)
    if str(a.asset_class_path.asset_name) in ("Blueprint", "AnimBlueprint") and (n.startswith("BP_") or "LiveLink" in n):
        dump_blueprint(str(a.package_name))
