// Chooses and plays body gestures. Gesture names come from the backend (already allowlisted
// there) and are validated again here against the configured library. Variants are picked at
// random without repeating the last one, with a cooldown, and "beat" gestures are layered
// while the avatar speaks so long answers don't look frozen.
#pragma once

#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "DHGestureComponent.generated.h"

class UAnimMontage;
class USkeletalMeshComponent;

USTRUCT(BlueprintType)
struct FDHGestureSet
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, BlueprintReadWrite) TArray<TObjectPtr<UAnimMontage>> Variants;
	UPROPERTY(EditAnywhere, BlueprintReadWrite) float BlendIn = 0.25f;
	UPROPERTY(EditAnywhere, BlueprintReadWrite) float PlayRate = 1.f;
};

UCLASS(ClassGroup = (DigitalHuman), meta = (BlueprintSpawnableComponent))
class DHGESTURECONTROLLER_API UDHGestureComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	UDHGestureComponent();

	/** gesture name (wave, nod, point, explain, shrug, think, present, greet, shake_head) -> montages */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Gesture")
	TMap<FName, FDHGestureSet> Library;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Gesture")
	TObjectPtr<USkeletalMeshComponent> BodyMesh;

	/** Gesture used for speech beats (empty = none). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Gesture")
	FName BeatGesture = TEXT("explain");

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Gesture")
	FVector2D BeatIntervalS = FVector2D(3.0, 6.0);

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Gesture")
	float CooldownS = 1.2f;

	/** Returns false if the gesture is unknown or has no montage (caller may fall back). */
	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Gesture")
	bool PlayGesture(FName Gesture);

	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Gesture")
	void SetSpeaking(bool bInSpeaking);

	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Gesture")
	void StopAll(float BlendOut = 0.3f);

	/** Pure selection logic (random variant, never the same twice in a row), exposed for tests. */
	static int32 PickVariant(int32 Num, int32 Last, FRandomStream& Rng);

	virtual void TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction) override;

private:
	TMap<FName, int32> LastVariant;
	double LastPlayTime = -100.0;
	bool bSpeaking = false;
	float NextBeat = 0.f;
	FRandomStream Rng;
};
