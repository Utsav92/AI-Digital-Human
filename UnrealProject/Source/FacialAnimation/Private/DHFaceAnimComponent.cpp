#include "DHFaceAnimComponent.h"

#include "DHLiveLinkSource.h"
#include "DHSpeechPlayerComponent.h"
#include "Features/IModularFeatures.h"
#include "ILiveLinkClient.h"
#include "LiveLinkTypes.h"
#include "Misc/CommandLine.h"
#include "Modules/ModuleManager.h"
#include "Roles/LiveLinkBasicRole.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, DHFacialAnimation);

// ------------------------------------------------------------------ Live Link source
void FDHLiveLinkSource::Push(const TArray<FName>& Names, const TArray<float>& Values, double WorldTime)
{
	if (!Client) return;
	const FLiveLinkSubjectKey Key(SourceGuid, Subject);
	if (!bStaticSent)
	{
		FLiveLinkStaticDataStruct Static(FLiveLinkBaseStaticData::StaticStruct());
		Static.Cast<FLiveLinkBaseStaticData>()->PropertyNames = Names;
		Client->PushSubjectStaticData_AnyThread(Key, ULiveLinkBasicRole::StaticClass(), MoveTemp(Static));
		bStaticSent = true;
	}
	FLiveLinkFrameDataStruct Frame(FLiveLinkBaseFrameData::StaticStruct());
	FLiveLinkBaseFrameData* F = Frame.Cast<FLiveLinkBaseFrameData>();
	F->PropertyValues = Values;
	F->WorldTime = FLiveLinkWorldTime(WorldTime);
	Client->PushSubjectFrameData_AnyThread(Key, MoveTemp(Frame));
}

// ------------------------------------------------------------------ expressions
namespace
{
	struct FExprPose { const TCHAR* Curve; float W; };
	// Expression poses on ARKit curves. Deliberately moderate: intensity scales them further.
	const TMap<FName, TArray<FExprPose>>& ExpressionPoses()
	{
		static const TMap<FName, TArray<FExprPose>> P = {
			{TEXT("neutral"), {}},
			{TEXT("friendly"), {{TEXT("mouthSmileLeft"), .45f}, {TEXT("mouthSmileRight"), .45f}, {TEXT("cheekSquintLeft"), .25f}, {TEXT("cheekSquintRight"), .25f}, {TEXT("eyeSquintLeft"), .1f}, {TEXT("eyeSquintRight"), .1f}}},
			{TEXT("curious"), {{TEXT("browInnerUp"), .4f}, {TEXT("browOuterUpLeft"), .3f}, {TEXT("browOuterUpRight"), .15f}, {TEXT("eyeWideLeft"), .15f}, {TEXT("eyeWideRight"), .15f}}},
			{TEXT("excited"), {{TEXT("mouthSmileLeft"), .7f}, {TEXT("mouthSmileRight"), .7f}, {TEXT("browOuterUpLeft"), .4f}, {TEXT("browOuterUpRight"), .4f}, {TEXT("eyeWideLeft"), .3f}, {TEXT("eyeWideRight"), .3f}, {TEXT("cheekSquintLeft"), .3f}, {TEXT("cheekSquintRight"), .3f}}},
			{TEXT("thoughtful"), {{TEXT("browDownLeft"), .25f}, {TEXT("browDownRight"), .2f}, {TEXT("mouthPressLeft"), .2f}, {TEXT("mouthPressRight"), .2f}, {TEXT("eyeSquintLeft"), .15f}, {TEXT("eyeSquintRight"), .15f}}},
			{TEXT("concerned"), {{TEXT("browInnerUp"), .5f}, {TEXT("browDownLeft"), .15f}, {TEXT("browDownRight"), .15f}, {TEXT("mouthFrownLeft"), .25f}, {TEXT("mouthFrownRight"), .25f}}},
			{TEXT("confused"), {{TEXT("browDownLeft"), .4f}, {TEXT("browOuterUpRight"), .35f}, {TEXT("mouthLeft"), .15f}, {TEXT("eyeSquintLeft"), .2f}}},
			{TEXT("surprised"), {{TEXT("browInnerUp"), .6f}, {TEXT("browOuterUpLeft"), .6f}, {TEXT("browOuterUpRight"), .6f}, {TEXT("eyeWideLeft"), .5f}, {TEXT("eyeWideRight"), .5f}, {TEXT("jawOpen"), .15f}}},
			{TEXT("empathetic"), {{TEXT("browInnerUp"), .35f}, {TEXT("mouthSmileLeft"), .2f}, {TEXT("mouthSmileRight"), .2f}, {TEXT("eyeSquintLeft"), .1f}, {TEXT("eyeSquintRight"), .1f}}},
		};
		return P;
	}

	FName Pascal(FName N)
	{
		FString S = N.ToString();
		if (S.Len()) S[0] = FChar::ToUpper(S[0]);
		return FName(*S);
	}
}

const TArray<FName>& UDHFaceAnimComponent::ArkitNames()
{
	static const TArray<FName> Names = {
		"eyeBlinkLeft", "eyeLookDownLeft", "eyeLookInLeft", "eyeLookOutLeft", "eyeLookUpLeft", "eyeSquintLeft", "eyeWideLeft",
		"eyeBlinkRight", "eyeLookDownRight", "eyeLookInRight", "eyeLookOutRight", "eyeLookUpRight", "eyeSquintRight", "eyeWideRight",
		"jawForward", "jawLeft", "jawRight", "jawOpen", "mouthClose", "mouthFunnel", "mouthPucker", "mouthLeft", "mouthRight",
		"mouthSmileLeft", "mouthSmileRight", "mouthFrownLeft", "mouthFrownRight", "mouthDimpleLeft", "mouthDimpleRight",
		"mouthStretchLeft", "mouthStretchRight", "mouthRollLower", "mouthRollUpper", "mouthShrugLower", "mouthShrugUpper",
		"mouthPressLeft", "mouthPressRight", "mouthLowerDownLeft", "mouthLowerDownRight", "mouthUpperUpLeft", "mouthUpperUpRight",
		"browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight", "cheekPuff", "cheekSquintLeft",
		"cheekSquintRight", "noseSneerLeft", "noseSneerRight", "tongueOut",
		// head / eye rotation, normalised -1..1 like the Live Link Face app
		"headYaw", "headPitch", "headRoll", "leftEyeYaw", "leftEyePitch", "rightEyeYaw", "rightEyePitch"};
	return Names;
}

UDHFaceAnimComponent::UDHFaceAnimComponent()
{
	PrimaryComponentTick.bCanEverTick = true;
	PrimaryComponentTick.TickGroup = TG_PrePhysics; // before animation evaluates
	Rng.Initialize(0x5EED);
	for (const FName& N : ArkitNames()) Curves.Add(N, 0.f);
}

void UDHFaceAnimComponent::BeginPlay()
{
	Super::BeginPlay();
	Rng.GenerateNewSeed();
	FString Force;
	if (FParse::Value(FCommandLine::Get(), TEXT("DHForceCurves="), Force, false))
	{
		TArray<FString> Pairs;
		Force.ParseIntoArray(Pairs, TEXT(","));
		for (const FString& P : Pairs)
		{
			FString K, V;
			if (P.Split(TEXT(":"), &K, &V)) ForcedCurves.Add(FName(*K), FCString::Atof(*V));
		}
		UE_LOG(LogTemp, Display, TEXT("DH face: forcing %d curves (verification mode)"), ForcedCurves.Num());
	}
	if (bPublishLiveLink && IModularFeatures::Get().IsModularFeatureAvailable(ILiveLinkClient::ModularFeatureName))
	{
		ILiveLinkClient& Client = IModularFeatures::Get().GetModularFeature<ILiveLinkClient>(ILiveLinkClient::ModularFeatureName);
		LiveLinkSource = MakeShared<FDHLiveLinkSource>(LiveLinkSubject);
		Client.AddSource(LiveLinkSource);
	}
}

void UDHFaceAnimComponent::EndPlay(const EEndPlayReason::Type Reason)
{
	if (LiveLinkSource && IModularFeatures::Get().IsModularFeatureAvailable(ILiveLinkClient::ModularFeatureName))
	{
		IModularFeatures::Get().GetModularFeature<ILiveLinkClient>(ILiveLinkClient::ModularFeatureName).RemoveSource(LiveLinkSource);
	}
	LiveLinkSource.Reset();
	Super::EndPlay(Reason);
}

void UDHFaceAnimComponent::SetExpression(FName InExpression, float Intensity, float BlendSeconds, float HoldSeconds)
{
	if (!ExpressionPoses().Contains(InExpression)) return; // unknown names are ignored, never trusted
	if (InExpression != Expression)
	{
		Expression = InExpression;
		ExprWeight = 0.f;
	}
	ExprTarget = FMath::Clamp(Intensity, 0.f, 1.f);
	ExprBlendRate = 1.f / FMath::Max(BlendSeconds, 0.05f);
	ExprHoldLeft = HoldSeconds;
}

bool UDHFaceAnimComponent::PlayHeadGesture(FName Gesture)
{
	if (Gesture == TEXT("nod")) { NodPhase = 0.f; return true; }
	if (Gesture == TEXT("shake_head")) { ShakePhase = 0.f; return true; }
	return false;
}

float UDHFaceAnimComponent::GetCurve(FName Name) const
{
	const float* V = Curves.Find(Name);
	return V ? *V : 0.f;
}

void UDHFaceAnimComponent::AddTrack(int32 StreamId, TSharedRef<const FDHCurveTrack> Track)
{
	Tracks.Add(StreamId, Track);
}

void UDHFaceAnimComponent::RemoveTracks(const TArray<int32>& StreamIds)
{
	if (StreamIds.Num() == 0) Tracks.Reset();
	for (int32 Id : StreamIds) Tracks.Remove(Id);
}

void UDHFaceAnimComponent::SampleTrack(const FDHCurveTrack& Track, float T, TMap<FName, float>& Out, float Weight)
{
	const int32 NF = Track.NumFrames(), NC = Track.Names.Num();
	if (NF == 0) return;
	const float FT = FMath::Clamp(T * Track.Fps, 0.f, (float)(NF - 1));
	const int32 F0 = (int32)FT, F1 = FMath::Min(F0 + 1, NF - 1);
	const float A = FT - F0;
	for (int32 c = 0; c < NC; ++c)
	{
		const float V = FMath::Lerp(Track.Values[F0 * NC + c], Track.Values[F1 * NC + c], A);
		if (float* Dst = Out.Find(Track.Names[c])) *Dst = FMath::Max(*Dst, V * Weight);
	}
}

void UDHFaceAnimComponent::UpdateLife(float Dt)
{
	// Blinks: 2-6 s apart, ~150 ms, occasional double blink.
	NextBlink -= Dt;
	if (NextBlink <= 0.f && BlinkT < 0.f)
	{
		BlinkT = 0.f;
		NextBlink = Rng.FRandRange(2.f, 6.f) * (InteractionState == EDHInteractionState::Thinking ? 0.7f : 1.f);
		if (Rng.FRand() < 0.12f) NextBlink = 0.35f;
	}
	float Blink = 0.f;
	if (BlinkT >= 0.f)
	{
		BlinkT += Dt;
		const float D = 0.16f;
		Blink = FMath::Sin(FMath::Clamp(BlinkT / D, 0.f, 1.f) * PI);
		if (BlinkT > D) BlinkT = -1.f;
	}
	Curves["eyeBlinkLeft"] = Curves["eyeBlinkRight"] = Blink;

	// Saccades around the gaze target; thinking looks up and to the side.
	NextSaccade -= Dt;
	if (NextSaccade <= 0.f)
	{
		NextSaccade = Rng.FRandRange(0.4f, 2.2f);
		const float Amp = InteractionState == EDHInteractionState::Listening ? 2.f : 5.f;
		SaccadeYaw = Rng.FRandRange(-Amp, Amp);
		SaccadePitch = Rng.FRandRange(-Amp, Amp) * 0.5f;
		if (InteractionState == EDHInteractionState::Thinking)
		{
			SaccadeYaw = 12.f + Rng.FRandRange(-3.f, 3.f);
			SaccadePitch = 10.f;
		}
	}
	EyeYaw = FMath::FInterpTo(EyeYaw, GazeYaw + SaccadeYaw, Dt, 25.f);
	EyePitch = FMath::FInterpTo(EyePitch, GazePitch + SaccadePitch, Dt, 25.f);
	const float Y = FMath::Clamp(EyeYaw / 30.f, -1.f, 1.f), P = FMath::Clamp(EyePitch / 25.f, -1.f, 1.f);
	Curves["leftEyeYaw"] = Curves["rightEyeYaw"] = Y;
	Curves["leftEyePitch"] = Curves["rightEyePitch"] = P;
	Curves["eyeLookOutLeft"] = FMath::Max(-Y, 0.f);  Curves["eyeLookInRight"] = FMath::Max(-Y, 0.f);
	Curves["eyeLookInLeft"] = FMath::Max(Y, 0.f);    Curves["eyeLookOutRight"] = FMath::Max(Y, 0.f);
	Curves["eyeLookUpLeft"] = Curves["eyeLookUpRight"] = FMath::Max(P, 0.f);
	Curves["eyeLookDownLeft"] = Curves["eyeLookDownRight"] = FMath::Max(-P, 0.f) + Blink * 0.1f;

	// Head: slow drift + breathing; speech-energy-driven motion while speaking; nods while listening.
	const float Breath = FMath::Sin(Time * 2.0 * PI / 4.2) * 0.012f;
	const float Jaw = Curves["jawOpen"];
	float TY = FMath::PerlinNoise1D(Time * 0.15f) * 0.05f + GazeYaw / 90.f;
	float TP = Breath + FMath::PerlinNoise1D(Time * 0.11f + 17.f) * 0.03f + GazePitch / 90.f;
	float TR = FMath::PerlinNoise1D(Time * 0.09f + 41.f) * 0.03f;
	if (InteractionState == EDHInteractionState::Speaking)
	{
		TP += Jaw * 0.05f * FMath::Sin(Time * 3.1f);
		TY += FMath::PerlinNoise1D(Time * 0.6f + 5.f) * 0.06f;
	}
	if (InteractionState == EDHInteractionState::Listening)
	{
		TR += 0.03f; // slight attentive tilt
		if (NodPhase < 0.f && Rng.FRand() < Dt * 0.15f) NodPhase = 0.f;
	}
	if (InteractionState == EDHInteractionState::Thinking) { TY += 0.06f; TP += 0.05f; }
	if (NodPhase >= 0.f)
	{
		NodPhase += Dt;
		TP += FMath::Sin(NodPhase / 0.6f * 2.f * PI) * 0.06f * (1.f - NodPhase / 0.6f);
		if (NodPhase > 0.6f) NodPhase = -1.f;
	}
	if (ShakePhase >= 0.f)
	{
		ShakePhase += Dt;
		TY += FMath::Sin(ShakePhase / 0.9f * 4.f * PI) * 0.08f * (1.f - ShakePhase / 0.9f);
		if (ShakePhase > 0.9f) ShakePhase = -1.f;
	}
	HeadYaw = FMath::FInterpTo(HeadYaw, TY * HeadMotionScale, Dt, 4.f);
	HeadPitch = FMath::FInterpTo(HeadPitch, TP * HeadMotionScale, Dt, 4.f);
	HeadRoll = FMath::FInterpTo(HeadRoll, TR * HeadMotionScale, Dt, 3.f);
	Curves["headYaw"] = HeadYaw;
	Curves["headPitch"] = HeadPitch;
	Curves["headRoll"] = HeadRoll;
}

void UDHFaceAnimComponent::TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction)
{
	Super::TickComponent(DeltaTime, TickType, ThisTickFunction);
	const float Dt = FMath::Min(DeltaTime, 0.1f);
	Time += Dt;
	for (TPair<FName, float>& KV : Curves) KV.Value = 0.f;

	// 1) lip-sync from the audio clock
	int32 StreamId = -1;
	float T = 0.f;
	const bool bPlaying = Player && Player->GetPlayback(StreamId, T);
	const TSharedRef<const FDHCurveTrack>* Track = bPlaying ? Tracks.Find(StreamId) : nullptr;
	LipWeight = FMath::FInterpConstantTo(LipWeight, Track ? 1.f : 0.f, Dt, 1.f / FMath::Max(LipBlendS, 0.01f));
	if (Track)
	{
		SampleTrack(**Track, T, Curves, LipSyncGain * LipWeight);
		LastSampledStreamTime = T;
	}

	// 2) expression layer
	if (ExprHoldLeft > 0.f) { ExprHoldLeft -= Dt; if (ExprHoldLeft <= 0.f) ExprTarget = 0.f; }
	ExprWeight = FMath::FInterpConstantTo(ExprWeight, bAdaptiveExpressions ? ExprTarget : 0.f, Dt, ExprBlendRate);
	if (const TArray<FExprPose>* Pose = ExpressionPoses().Find(Expression))
	{
		for (const FExprPose& E : *Pose)
		{
			float& Dst = Curves.FindOrAdd(E.Curve);
			// mouth shapes from speech win over expression mouth shapes
			Dst = FMath::Clamp(Dst + E.W * ExprWeight * (Track && FString(E.Curve).StartsWith(TEXT("mouth")) ? 0.5f : 1.f), 0.f, 1.f);
		}
	}
	// faint resting smile when idle/listening keeps the face from looking blank
	if (InteractionState == EDHInteractionState::Listening || InteractionState == EDHInteractionState::Idle)
	{
		Curves["mouthSmileLeft"] = FMath::Max(Curves["mouthSmileLeft"], 0.08f);
		Curves["mouthSmileRight"] = FMath::Max(Curves["mouthSmileRight"], 0.08f);
	}

	// 3) life: blinks, gaze, head
	UpdateLife(Dt);

	for (const TPair<FName, float>& F : ForcedCurves) Curves.FindOrAdd(F.Key) = F.Value;

	if (LiveLinkSource)
	{
		TArray<FName> Names;
		TArray<float> Values;
		for (const FName& N : ArkitNames())
		{
			Names.Add(Pascal(N));
			Values.Add(Curves.FindRef(N));
		}
		LiveLinkSource->Push(Names, Values, FPlatformTime::Seconds());
	}
}
