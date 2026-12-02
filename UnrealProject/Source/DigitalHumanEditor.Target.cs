using UnrealBuildTool;

public class DigitalHumanEditorTarget : TargetRules
{
	public DigitalHumanEditorTarget(TargetInfo Target) : base(Target)
	{
		Type = TargetType.Editor;
		DefaultBuildSettings = BuildSettingsVersion.V7;
		IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
		ExtraModuleNames.AddRange(new string[] { "DigitalHuman", "DHWebSocketClient", "DHAudioCapture", "DHFacialAnimation", "DHGestureController", "DHAvatarController", "DHEditor" });
	}
}
