using UnrealBuildTool;

public class DHAvatarController : ModuleRules
{
	public DHAvatarController(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine", "DHWebSocketClient", "DHFacialAnimation", "DHGestureController", "DHAudioCapture", "LiveLinkInterface" });
		PrivateDependencyModuleNames.AddRange(new string[] { "Json", "JsonUtilities" });
	}
}
