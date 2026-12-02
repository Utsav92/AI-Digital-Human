using UnrealBuildTool;

public class DHEditor : ModuleRules
{
	public DHEditor(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine" });
		PrivateDependencyModuleNames.AddRange(new string[] { "UnrealEd", "MetaHumanSDKEditor", "AssetRegistry" });
	}
}
