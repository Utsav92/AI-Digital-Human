#include "DHGameMode.h"

#include "Camera/CameraComponent.h"
#include "Components/InputComponent.h"
#include "DHAvatar.h"
#include "DHBackendSubsystem.h"
#include "DHFaceAnimComponent.h"
#include "DHHudWidget.h"
#include "DHMicCaptureComponent.h"
#include "DHSpeechPlayerComponent.h"
#include "Engine/Engine.h"
#include "Engine/GameInstance.h"
#include "EngineUtils.h"
#include "GameFramework/PlayerController.h"
#include "InputCoreTypes.h"
#include "Misc/CommandLine.h"
#include "UnrealClient.h"
#include "ShaderCompiler.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_PRIMARY_GAME_MODULE(FDefaultGameModuleImpl, DigitalHuman, "DigitalHuman");

DEFINE_LOG_CATEGORY_STATIC(LogDHGame, Log, All);

// ------------------------------------------------------------------ viewer pawn
ADHViewerPawn::ADHViewerPawn()
{
	PrimaryActorTick.bCanEverTick = true;
	Camera = CreateDefaultSubobject<UCameraComponent>(TEXT("Camera"));
	RootComponent = Camera;
	Camera->SetFieldOfView(40.f); // portrait-lens look for faces
	AutoPossessPlayer = EAutoReceiveInput::Player0;
}

ADHAvatar* ADHViewerPawn::FindAvatar() const
{
	TActorIterator<ADHAvatar> It(GetWorld());
	return It ? *It : nullptr;
}

void ADHViewerPawn::CycleMode()
{
	Mode = (EDHCameraMode)(((uint8)Mode + 1) % 3);
}

void ADHViewerPawn::Tick(float Dt)
{
	Super::Tick(Dt);
	T += Dt;
	ADHAvatar* A = FindAvatar();
	if (!A) return;
	const FVector Base = A->GetActorLocation();
	const FVector Fwd = A->GetFacingDirection();
	const FVector Right = FVector::CrossProduct(FVector::UpVector, Fwd);
	const FVector Eye = Base + FVector(0, 0, 165); // MetaHuman eye height is ~160-170 cm
	FVector Loc;
	switch (Mode)
	{
	case EDHCameraMode::FirstPerson:
		Loc = Eye + Fwd * FirstPersonDistance;
		break;
	case EDHCameraMode::ThirdPerson:
		Loc = Base + FRotator(0, Fwd.Rotation().Yaw + OrbitYaw, 0).RotateVector(FVector(OrbitDistance, 0, 0)) + FVector(0, 0, 150);
		break;
	case EDHCameraMode::Cinematic:
		Loc = Eye + Fwd * 75.f + Right * (18.f * FMath::Sin(T * 0.12)) + FVector(0, 0, -4 + 3 * FMath::Sin(T * 0.09));
		break;
	}
	const FVector Look = Mode == EDHCameraMode::ThirdPerson ? Base + FVector(0, 0, 120) : Eye - FVector(0, 0, 4);
	SetActorLocation(FMath::VInterpTo(GetActorLocation(), Loc, Dt, 3.f));
	SetActorRotation(FMath::RInterpTo(GetActorRotation(), (Look - GetActorLocation()).Rotation(), Dt, 5.f));
	Camera->SetFieldOfView(Mode == EDHCameraMode::Cinematic ? 30.f : (Mode == EDHCameraMode::FirstPerson ? 40.f : 55.f));
}

void ADHViewerPawn::SetupPlayerInputComponent(UInputComponent* Input)
{
	Super::SetupPlayerInputComponent(Input);
	Input->BindKey(EKeys::M, IE_Pressed, this, &ADHViewerPawn::ToggleMic);
	Input->BindKey(EKeys::SpaceBar, IE_Pressed, this, &ADHViewerPawn::PttDown);
	Input->BindKey(EKeys::SpaceBar, IE_Released, this, &ADHViewerPawn::PttUp);
	Input->BindKey(EKeys::C, IE_Pressed, this, &ADHViewerPawn::CycleMode);
	Input->BindKey(EKeys::Escape, IE_Pressed, this, &ADHViewerPawn::StopSpeaking);
	Input->BindKey(EKeys::F1, IE_Pressed, this, &ADHViewerPawn::ToggleDash);
	Input->BindAxisKey(EKeys::MouseX, this, &ADHViewerPawn::Orbit);
}

void ADHViewerPawn::ToggleDash()
{
	if (ADHGameMode* GM = GetWorld()->GetAuthGameMode<ADHGameMode>()) if (GM->Hud) GM->Hud->ToggleDashboard();
}

void ADHViewerPawn::ToggleMic()
{
	ADHAvatar* A = FindAvatar();
	if (!A) return;
	bMicOn = !bMicOn;
	A->SetMicEnabled(bMicOn);
	bMicOn = A->Mic->IsCapturing();
	if (ADHGameMode* GM = GetWorld()->GetAuthGameMode<ADHGameMode>()) if (GM->Hud) GM->Hud->SetMicActive(bMicOn);
}

void ADHViewerPawn::PttDown()
{
	if (ADHAvatar* A = FindAvatar()) if (UDHBackendSubsystem* B = A->GetBackend()) B->PushToTalk(true);
}

void ADHViewerPawn::PttUp()
{
	if (ADHAvatar* A = FindAvatar()) if (UDHBackendSubsystem* B = A->GetBackend()) B->PushToTalk(false);
}

void ADHViewerPawn::StopSpeaking()
{
	if (ADHAvatar* A = FindAvatar()) if (UDHBackendSubsystem* B = A->GetBackend()) B->Interrupt();
}

// ------------------------------------------------------------------ game mode
ADHGameMode::ADHGameMode()
{
	DefaultPawnClass = ADHViewerPawn::StaticClass();
	PrimaryActorTick.bCanEverTick = true;
}

void ADHGameMode::BeginPlay()
{
	Super::BeginPlay();
	bSelfTest = FParse::Param(FCommandLine::Get(), TEXT("DHSelfTest"));
	bool bHasAvatar = false;
	for (TActorIterator<ADHAvatar> It(GetWorld()); It; ++It) bHasAvatar = true;
	if (!bHasAvatar)
	{
		// A level without an avatar still gets one, so the pipeline works on an empty map.
		GetWorld()->SpawnActor<ADHAvatar>(FVector::ZeroVector, FRotator::ZeroRotator);
		UE_LOG(LogDHGame, Log, TEXT("no ADHAvatar in level - spawned a bare one (no mesh)"));
	}
	if (APlayerController* PC = GetWorld()->GetFirstPlayerController())
	{
		// -DHNoHud: the browser page (/avatar) draws subtitles and state itself when Pixel Streaming.
		if (!IsRunningDedicatedServer() && GEngine && GEngine->GameViewport && !FParse::Param(FCommandLine::Get(), TEXT("DHNoHud")))
		{
			Hud = CreateWidget<UDHHudWidget>(PC, UDHHudWidget::StaticClass());
			Hud->AddToViewport();
		}
	}
	if (bSelfTest) SelfTestStart = FPlatformTime::Seconds();
	FParse::Value(FCommandLine::Get(), TEXT("DHShot="), ShotPath);
	FParse::Value(FCommandLine::Get(), TEXT("DHShots="), ShotsWanted);
	NextShotAt = FPlatformTime::Seconds() + 12.0;
}

void ADHGameMode::Tick(float Dt)
{
	Super::Tick(Dt);
	if (bSelfTest) RunSelfTest(Dt);
	if (!ShotPath.IsEmpty() && ShotsTaken < ShotsWanted)
	{
		TActorIterator<ADHAvatar> It(GetWorld());
		const bool bMidSpeech = It && It->Face->GetCurve(TEXT("jawOpen")) > 0.22f;
		const double Now = FPlatformTime::Seconds();
		if ((bSelfTest && bMidSpeech && Now >= NextShotAt - 12.0 + 0.4 * ShotsTaken) || (!bSelfTest && Now >= NextShotAt))
		{
			FString P = ShotsWanted > 1 ? FPaths::GetBaseFilename(ShotPath, false) + FString::Printf(TEXT("_%d.png"), ShotsTaken) : ShotPath;
			FScreenshotRequest::RequestScreenshot(P, false, false);
			UE_LOG(LogDHGame, Display, TEXT("DH_SHOT requested %s (jawOpen=%.2f)"), *P, It ? It->Face->GetCurve(TEXT("jawOpen")) : -1.f);
			++ShotsTaken;
			NextShotAt = Now + 0.4;
		}
	}
}

void ADHGameMode::RunSelfTest(float Dt)
{
	TActorIterator<ADHAvatar> It(GetWorld());
	ADHAvatar* A = It ? *It : nullptr;
	UDHBackendSubsystem* B = GetGameInstance()->GetSubsystem<UDHBackendSubsystem>();
	if (!A || !B) return;
	const double Now = FPlatformTime::Seconds();
	auto Finish = [&](bool bPass, const FString& Why)
	{
		UE_LOG(LogDHGame, Display, TEXT("DH_SELFTEST %s: %s | audio_chunks=%d curve_tracks=%d finished_streams=%d max_jawOpen=%.3f max_blink=%.3f first_audio_after_send_ms=%.0f avg_fps=%.1f worst_frame_ms=%.1f frames=%d"),
			bPass ? TEXT("PASS") : TEXT("FAIL"), *Why, AudioChunks, CurveTracks, FinishedStreams, MaxJaw, MaxBlink,
			FirstAudioAt > 0 ? (FirstAudioAt - SentAt) * 1000.0 : -1.0,
			FpsFrames > 0 ? FpsFrames / (Now - FpsStart) : 0.0, WorstFrameMs, FpsFrames);
		bSelfTest = false;
		FGenericPlatformMisc::RequestExit(false);
	};
	if (SelfTestStage == 0)
	{
		B->OnTtsAudio.AddLambda([this](int32, TArrayView<const int16>, bool) { if (FirstAudioAt < 0) FirstAudioAt = FPlatformTime::Seconds(); ++AudioChunks; });
		B->OnFaceCurves.AddLambda([this](int32, TSharedRef<const FDHCurveTrack>) { ++CurveTracks; });
		A->Speech->OnStreamFinished.AddLambda([this](int32) { ++FinishedStreams; });
		SelfTestStage = 1;
	}
	// Wait for shader compilation so the capture shows final materials, not placeholders.
	const int32 ShaderJobs = GShaderCompilingManager ? GShaderCompilingManager->GetNumRemainingJobs() : 0;
	if (SelfTestStage == 1 && ShaderJobs > 0)
	{
		static double LastLog = 0;
		if (Now - LastLog > 10.0) { LastLog = Now; UE_LOG(LogDHGame, Display, TEXT("DH_SELFTEST waiting for %d shader jobs"), ShaderJobs); }
		SelfTestStart = Now; // timeout counts from when shaders are done
		return;
	}
	if (SelfTestStage == 1 && B->IsConnected() && !B->GetSessionId().IsEmpty())
	{
		B->SendTextInput(TEXT("Please greet me in one short sentence."));
		SentAt = Now;
		SelfTestStage = 2;
	}
	if (SelfTestStage >= 2)
	{
		if (FpsStart < 0) FpsStart = Now;
		++FpsFrames;
		WorstFrameMs = FMath::Max(WorstFrameMs, Dt * 1000.f);
	}
	MaxJaw = FMath::Max(MaxJaw, A->Face->GetCurve(TEXT("jawOpen")));
	MaxBlink = FMath::Max(MaxBlink, A->Face->GetCurve(TEXT("eyeBlinkLeft")));
	if (SelfTestStage == 2 && FinishedStreams > 0 && !A->Speech->IsSpeaking())
	{
		const bool bOk = AudioChunks > 0 && CurveTracks > 0 && MaxJaw > 0.1f;
		Finish(bOk, bOk ? TEXT("audio played and lip-sync drove jawOpen") : TEXT("audio or lip-sync missing"));
	}
	else if (Now - SelfTestStart > 120.0)
	{
		Finish(false, SelfTestStage < 2 ? TEXT("could not connect to backend") : TEXT("timeout waiting for speech"));
	}
}
