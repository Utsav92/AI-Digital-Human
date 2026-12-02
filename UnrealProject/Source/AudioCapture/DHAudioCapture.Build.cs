using UnrealBuildTool;

public class DHAudioCapture : ModuleRules
{
	public DHAudioCapture(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine", "AudioCaptureCore", "DHWebSocketClient" });
		PrivateDependencyModuleNames.AddRange(new string[] { "Json", "JsonUtilities", "AudioCapture" });
	}
}
