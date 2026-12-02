using UnrealBuildTool;

public class DigitalHumanTarget : TargetRules
{
	public DigitalHumanTarget(TargetInfo Target) : base(Target)
	{
		Type = TargetType.Game;
		DefaultBuildSettings = BuildSettingsVersion.V7;
		IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
		ExtraModuleNames.AddRange(new string[] { "DigitalHuman", "DHWebSocketClient", "DHAudioCapture", "DHFacialAnimation", "DHGestureController", "DHAvatarController" });
	}
}
