// Combines, every frame, into one set of ARKit-named curves:
//   lip-sync  (backend curves sampled on the speech player's audio clock, interpolated)
//   expression (named expression blended in/out with intensity and transition time)
//   life      (blinks, eye saccades, breathing, idle/listening/thinking head motion)
// The result is published as a Live Link subject (default "DigitalHumanFace", ARKit
// PascalCase names like the Live Link Face app) and is also readable from Blueprint.
#pragma once

#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "DHBackendSubsystem.h"
#include "DHFaceAnimComponent.generated.h"

class UDHSpeechPlayerComponent;
class FDHLiveLinkSource;

UCLASS(ClassGroup = (DigitalHuman), meta = (BlueprintSpawnableComponent))
class DHFACIALANIMATION_API UDHFaceAnimComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	UDHFaceAnimComponent();

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Face")
	FName LiveLinkSubject = TEXT("DigitalHumanFace");

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Face")
	bool bPublishLiveLink = true;

	/** Global multiplier on lip-sync curves (some faces need a little more or less mouth). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Face", meta = (ClampMin = 0, ClampMax = 2))
	float LipSyncGain = 1.7f; // tuned on the Vampire: 1.0 peaked at jawOpen 0.18, visibly under-articulated

	/** Seconds to blend lip-sync in/out at utterance boundaries. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Face")
	float LipBlendS = 0.08f;

	/** Head motion strength while speaking/listening (0 disables procedural head motion). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Face")
	float HeadMotionScale = 1.0f;

	/** Allow backend-driven expressions (user-controllable privacy/comfort setting). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Face")
	bool bAdaptiveExpressions = true;

	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Face")
	void SetExpression(FName Expression, float Intensity = 0.7f, float BlendSeconds = 0.4f, float HoldSeconds = 4.f);

	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Face")
	void SetInteractionState(EDHInteractionState NewState) { InteractionState = NewState; }

	/** Gaze target as yaw/pitch degrees relative to the face forward (e.g. toward the camera/user). */
	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Face")
	void SetGazeTarget(float YawDeg, float PitchDeg) { GazeYaw = YawDeg; GazePitch = PitchDeg; }

	/** Procedural head gestures: "nod" or "shake_head". Returns false for other names. */
	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Face")
	bool PlayHeadGesture(FName Gesture);

	UFUNCTION(BlueprintPure, Category = "DigitalHuman|Face")
	float GetCurve(FName Name) const;

	UFUNCTION(BlueprintPure, Category = "DigitalHuman|Face")
	const TMap<FName, float>& GetCurves() const { return Curves; }

	void SetSpeechPlayer(UDHSpeechPlayerComponent* InPlayer) { Player = InPlayer; }
	void AddTrack(int32 StreamId, TSharedRef<const FDHCurveTrack> Track);
	void RemoveTracks(const TArray<int32>& StreamIds);

	/** Every ARKit curve name this component can output (camelCase). */
	static const TArray<FName>& ArkitNames();

	virtual void BeginPlay() override;
	virtual void EndPlay(const EEndPlayReason::Type Reason) override;
	virtual void TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction) override;

	/** Sample a track at time T (seconds) with linear interpolation; public for tests. */
	static void SampleTrack(const FDHCurveTrack& Track, float T, TMap<FName, float>& Out, float Weight);

	// Last measured lip-sync/audio offset (ms) for the dashboard: frame time vs audio clock.
	float LastSampledStreamTime = -1.f;

private:
	void UpdateLife(float Dt);

	UPROPERTY() TObjectPtr<UDHSpeechPlayerComponent> Player;
	TMap<int32, TSharedRef<const FDHCurveTrack>> Tracks;
	TMap<FName, float> Curves;
	TSharedPtr<FDHLiveLinkSource> LiveLinkSource;

	EDHInteractionState InteractionState = EDHInteractionState::Idle;
	FName Expression = NAME_None;
	float ExprTarget = 0.f, ExprWeight = 0.f, ExprBlendRate = 2.5f, ExprHoldLeft = 0.f;
	float LipWeight = 0.f;
	double Time = 0.0;
	float NextBlink = 2.f, BlinkT = -1.f;
	float NextSaccade = 1.f, SaccadeYaw = 0.f, SaccadePitch = 0.f, EyeYaw = 0.f, EyePitch = 0.f;
	float GazeYaw = 0.f, GazePitch = 0.f;
	float HeadYaw = 0.f, HeadPitch = 0.f, HeadRoll = 0.f, NodPhase = -1.f, ShakePhase = -1.f;
	FRandomStream Rng;
	TMap<FName, float> ForcedCurves; // -DHForceCurves=jawOpen:1,eyeBlinkLeft:1 (debug/verification only)
};
