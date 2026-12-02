// The digital human actor. Put it in a level, point BodyMesh/FaceMesh at the MetaHuman's
// meshes (or add it as a parent of the MetaHuman blueprint) and it wires:
//   backend audio -> speech player, backend curves -> face animator -> Live Link subject,
//   expressions / gestures / body commands -> face + gesture components,
// and executes only allow-listed avatar commands (never console commands).
#pragma once

#include "CoreMinimal.h"
#include "DHBackendSubsystem.h"
#include "GameFramework/Actor.h"
#include "DHAvatar.generated.h"

class UDHSpeechPlayerComponent;
class UDHFaceAnimComponent;
class UDHGestureComponent;
class UDHMicCaptureComponent;
class USkeletalMeshComponent;

DECLARE_DYNAMIC_MULTICAST_DELEGATE_TwoParams(FDHOnDisplayInformation, const FString&, Title, const FString&, Body);

UCLASS()
class DHAVATARCONTROLLER_API ADHAvatar : public AActor
{
	GENERATED_BODY()

public:
	ADHAvatar();

	UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category = "DigitalHuman") TObjectPtr<UDHSpeechPlayerComponent> Speech;
	UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category = "DigitalHuman") TObjectPtr<UDHFaceAnimComponent> Face;
	UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category = "DigitalHuman") TObjectPtr<UDHGestureComponent> Gestures;
	UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category = "DigitalHuman") TObjectPtr<UDHMicCaptureComponent> Mic;

	/** The visible character (e.g. a placed BP_Vampire MetaHuman). Its "Body" component is used for
	 *  montages and the head position; the avatar follows its transform. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman") TObjectPtr<AActor> CharacterActor;

	/** Yaw (deg) from the actor's +X to where the character's face points. MetaHuman meshes face +Y, so 90. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman") float FacingYawOffset = 90.f;

	/** World direction the character's face points (camera placement, gaze). */
	UFUNCTION(BlueprintPure, Category = "DigitalHuman") FVector GetFacingDirection() const
	{
		return FRotator(0.f, GetActorRotation().Yaw + FacingYawOffset, 0.f).Vector();
	}

	/** Body skeletal mesh used for montages and for "turn toward" logic. Auto-found ("Body") if unset. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman") TObjectPtr<USkeletalMeshComponent> BodyMesh;

	/** Connect to the backend automatically at BeginPlay. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman") bool bAutoConnect = true;
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman") FString BackendUrl;

	/** Actors with these tags may be looked at / pointed at / walked to by name (the tag). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Commands") TArray<FName> InterestTags;
	/** Levels the agent may switch to via ChangeEnvironment. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Commands") TArray<FName> AllowedEnvironments;
	/** Fired for DisplayInformation commands; bind your holographic panel here. */
	UPROPERTY(BlueprintAssignable, Category = "DigitalHuman|Commands") FDHOnDisplayInformation OnDisplayInformation;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Commands") float WalkSpeed = 120.f; // cm/s

	UFUNCTION(BlueprintCallable, Category = "DigitalHuman") void SetMicEnabled(bool bEnabled);

	/** Execute one validated command. Returns false (and reports to the backend) when rejected. */
	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Commands")
	bool ExecuteCommand(FName Action, FName Name, const FString& ParamsJson);

	/** Commands the backend's tool-calling layer may send. Anything else is rejected. */
	static const TSet<FName>& AllowedActions();

	virtual void BeginPlay() override;
	virtual void Tick(float DeltaSeconds) override;

	UDHBackendSubsystem* GetBackend() const;

private:
	UFUNCTION() void HandleState(EDHInteractionState State, const FString& Reason);
	UFUNCTION() void HandleExpression(FName Expression, float Intensity, float BlendSeconds);
	UFUNCTION() void HandleBodyCommand(FName Action, FName Name, const FString& ParamsJson);
	AActor* FindInterest(FName Tag) const;

	void LogDiagnostics();
	/** Point every MetaHuman Live Link anim instance on the character at our face subject.
	 *  Returns how many instances were updated (0 until the anim instances exist). */
	int32 ApplyLiveLinkSubject();
	bool bSubjectApplied = false;
	double DiagnosticsAt = -1.0;
	TWeakObjectPtr<AActor> LookTarget;
	TOptional<FVector> MoveTarget;
};
