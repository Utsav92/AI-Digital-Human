#pragma once

#include "CoreMinimal.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/Pawn.h"
#include "DHGameMode.generated.h"

class UCameraComponent;
class ADHAvatar;
class UDHHudWidget;

UENUM(BlueprintType)
enum class EDHCameraMode : uint8 { ThirdPerson, FirstPerson, Cinematic };

/** The user's viewpoint. ThirdPerson orbits the avatar, FirstPerson stands face-to-face at
 *  conversational distance, Cinematic is a slow-drifting close-up for full-screen conversation. */
UCLASS()
class DIGITALHUMAN_API ADHViewerPawn : public APawn
{
	GENERATED_BODY()
public:
	ADHViewerPawn();
	UPROPERTY(VisibleAnywhere) TObjectPtr<UCameraComponent> Camera;
	UPROPERTY(EditAnywhere, BlueprintReadWrite) EDHCameraMode Mode = EDHCameraMode::FirstPerson;
	UPROPERTY(EditAnywhere, BlueprintReadWrite) float FirstPersonDistance = 140.f;
	UPROPERTY(EditAnywhere, BlueprintReadWrite) float OrbitDistance = 320.f;

	UFUNCTION(BlueprintCallable) void CycleMode();
	virtual void Tick(float Dt) override;
	virtual void SetupPlayerInputComponent(UInputComponent* Input) override;

private:
	ADHAvatar* FindAvatar() const;
	void ToggleMic();
	void PttDown();
	void PttUp();
	void StopSpeaking();
	void ToggleDash();
	void Orbit(float V) { OrbitYaw += V * 2.f; }
	float OrbitYaw = 0.f;
	double T = 0.0;
	bool bMicOn = false;
};

UCLASS()
class DIGITALHUMAN_API ADHGameMode : public AGameModeBase
{
	GENERATED_BODY()
public:
	ADHGameMode();
	virtual void BeginPlay() override;
	virtual void Tick(float Dt) override;

	UPROPERTY() TObjectPtr<UDHHudWidget> Hud;

	/** -DHSelfTest: send a text turn, verify audio + lip-sync curves reach the face, then quit. */
	bool bSelfTest = false;

private:
	void RunSelfTest(float Dt);
	double SelfTestStart = -1.0;
	int32 SelfTestStage = 0;
	float MaxJaw = 0.f, MaxBlink = 0.f;
	int32 AudioChunks = 0, CurveTracks = 0, FinishedStreams = 0;
	double FirstAudioAt = -1.0, SentAt = -1.0, FpsStart = -1.0;
	int32 FpsFrames = 0;
	float WorstFrameMs = 0.f;
	FString ShotPath; // -DHShot=<png>: capture a frame mid-speech (self-test) or after 12 s
	bool bShotTaken = false;
	int32 ShotsWanted = 1, ShotsTaken = 0;
	double NextShotAt = 0.0;
};
