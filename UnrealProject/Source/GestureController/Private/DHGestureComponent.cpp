#include "DHGestureComponent.h"

#include "Animation/AnimInstance.h"
#include "Animation/AnimMontage.h"
#include "Components/SkeletalMeshComponent.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, DHGestureController);

UDHGestureComponent::UDHGestureComponent()
{
	PrimaryComponentTick.bCanEverTick = true;
	Rng.GenerateNewSeed();
}

int32 UDHGestureComponent::PickVariant(int32 Num, int32 Last, FRandomStream& InRng)
{
	if (Num <= 0) return INDEX_NONE;
	if (Num == 1) return 0;
	int32 I = InRng.RandRange(0, Num - 2);
	if (I >= Last && Last >= 0) ++I; // skip the last one
	return I;
}

bool UDHGestureComponent::PlayGesture(FName Gesture)
{
	const FDHGestureSet* Set = Library.Find(Gesture);
	if (!Set || Set->Variants.Num() == 0 || !BodyMesh) return false;
	const double Now = GetWorld() ? GetWorld()->GetTimeSeconds() : 0.0;
	if (Now - LastPlayTime < CooldownS) return true; // accepted but throttled
	UAnimInstance* Anim = BodyMesh->GetAnimInstance();
	if (!Anim) return false;
	int32& Last = LastVariant.FindOrAdd(Gesture, INDEX_NONE);
	const int32 I = PickVariant(Set->Variants.Num(), Last, Rng);
	UAnimMontage* M = Set->Variants[I];
	if (!M) return false;
	Last = I;
	LastPlayTime = Now;
	return Anim->Montage_Play(M, Set->PlayRate) > 0.f;
}

void UDHGestureComponent::SetSpeaking(bool bInSpeaking)
{
	if (bInSpeaking && !bSpeaking) NextBeat = Rng.FRandRange(0.6f, 1.5f); // first beat soon after speech starts
	bSpeaking = bInSpeaking;
}

void UDHGestureComponent::StopAll(float BlendOut)
{
	if (BodyMesh && BodyMesh->GetAnimInstance()) BodyMesh->GetAnimInstance()->Montage_Stop(BlendOut);
}

void UDHGestureComponent::TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction)
{
	Super::TickComponent(DeltaTime, TickType, ThisTickFunction);
	if (!bSpeaking || BeatGesture.IsNone()) return;
	NextBeat -= DeltaTime;
	if (NextBeat <= 0.f)
	{
		NextBeat = Rng.FRandRange(BeatIntervalS.X, BeatIntervalS.Y);
		UAnimInstance* Anim = BodyMesh ? BodyMesh->GetAnimInstance() : nullptr;
		if (Anim && !Anim->IsAnyMontagePlaying()) PlayGesture(BeatGesture);
	}
}
