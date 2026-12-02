using UnrealBuildTool;

public class DHFacialAnimation : ModuleRules
{
	public DHFacialAnimation(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine", "DHWebSocketClient", "LiveLinkInterface", "AudioMixer" });
		PrivateDependencyModuleNames.AddRange(new string[] { "Json", "JsonUtilities", "LiveLink" });
	}
}
