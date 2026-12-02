#include "DHAvatar.h"

#include "Camera/PlayerCameraManager.h"
#include "Components/SkeletalMeshComponent.h"
#include "DHFaceAnimComponent.h"
#include "DHGestureComponent.h"
#include "DHMicCaptureComponent.h"
#include "DHSpeechPlayerComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/GameInstance.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "Kismet/GameplayStatics.h"
#include "Modules/ModuleManager.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, DHAvatarController);

DEFINE_LOG_CATEGORY_STATIC(LogDHAvatar, Log, All);

ADHAvatar::ADHAvatar()
{
	PrimaryActorTick.bCanEverTick = true;
	RootComponent = CreateDefaultSubobject<USceneComponent>(TEXT("Root"));
	Speech = CreateDefaultSubobject<UDHSpeechPlayerComponent>(TEXT("Speech"));
	Speech->SetupAttachment(RootComponent);
	Face = CreateDefaultSubobject<UDHFaceAnimComponent>(TEXT("Face"));
	Gestures = CreateDefaultSubobject<UDHGestureComponent>(TEXT("Gestures"));
	Mic = CreateDefaultSubobject<UDHMicCaptureComponent>(TEXT("Mic"));
}

const TSet<FName>& ADHAvatar::AllowedActions()
{
	static const TSet<FName> A = {TEXT("PlayGesture"), TEXT("PlayAnimation"), TEXT("SetFacialExpression"), TEXT("LookAtObject"),
		TEXT("LookAtUser"), TEXT("PointAtObject"), TEXT("MoveToLocation"), TEXT("DisplayInformation"), TEXT("ChangeEnvironment")};
	return A;
}

UDHBackendSubsystem* ADHAvatar::GetBackend() const
{
	UGameInstance* GI = GetGameInstance();
	return GI ? GI->GetSubsystem<UDHBackendSubsystem>() : nullptr;
}

void ADHAvatar::BeginPlay()
{
	Super::BeginPlay();
	if (!BodyMesh)
	{
		TArray<USkeletalMeshComponent*> Meshes;
		GetComponents(Meshes);
		for (USkeletalMeshComponent* M : Meshes)
		{
			if (M->ComponentHasTag(TEXT("Body")) || M->GetFName() == TEXT("Body")) { BodyMesh = M; break; }
		}
	}
	Gestures->BodyMesh = BodyMesh;
	Face->SetSpeechPlayer(Speech);

	UDHBackendSubsystem* B = GetBackend();
	if (!B) return;
	B->OnStateChanged.AddDynamic(this, &ADHAvatar::HandleState);
	B->OnExpression.AddDynamic(this, &ADHAvatar::HandleExpression);
	B->OnBodyCommand.AddDynamic(this, &ADHAvatar::HandleBodyCommand);
	TWeakObjectPtr<ADHAvatar> Weak(this);
	B->OnTtsStart.AddLambda([Weak](int32 Id, int32 Rate, const FString&, float Dur)
	{
		if (Weak.IsValid()) Weak->Speech->BeginStream(Id, Rate, Dur);
	});
	B->OnTtsAudio.AddLambda([Weak](int32 Id, TArrayView<const int16> Pcm, bool bLast)
	{
		if (Weak.IsValid()) Weak->Speech->QueueAudio(Id, Pcm, bLast);
	});
	B->OnFaceCurves.AddLambda([Weak](int32 Id, TSharedRef<const FDHCurveTrack> Track)
	{
		if (Weak.IsValid()) Weak->Face->AddTrack(Id, Track);
	});
	B->OnStopStreams.AddLambda([Weak](const TArray<int32>& Ids)
	{
		if (!Weak.IsValid()) return;
		Weak->Speech->StopStreams(Ids);
		Weak->Face->RemoveTracks(Ids);
		Weak->Gestures->StopAll(0.25f);
	});
	Speech->OnStreamFinished.AddLambda([Weak](int32 Id)
	{
		if (!Weak.IsValid()) return;
		Weak->Face->RemoveTracks({Id});
		if (UDHBackendSubsystem* BB = Weak->GetBackend()) BB->SendPlaybackFinished(Id);
	});
	if (bAutoConnect && !B->IsConnected()) B->Connect(BackendUrl);
}

void ADHAvatar::SetMicEnabled(bool bEnabled)
{
	if (bEnabled) Mic->StartCapture(); else Mic->StopCapture();
}

void ADHAvatar::HandleState(EDHInteractionState State, const FString& Reason)
{
	Face->SetInteractionState(Speech->IsSpeaking() ? EDHInteractionState::Speaking : State);
	Gestures->SetSpeaking(State == EDHInteractionState::Speaking);
	if (State == EDHInteractionState::Thinking) Face->SetExpression(TEXT("thoughtful"), 0.4f, 0.5f, 2.f);
}

void ADHAvatar::HandleExpression(FName Expression, float Intensity, float BlendSeconds)
{
	Face->SetExpression(Expression, Intensity, BlendSeconds);
}

void ADHAvatar::HandleBodyCommand(FName Action, FName Name, const FString& ParamsJson)
{
	ExecuteCommand(Action, Name, ParamsJson);
}

AActor* ADHAvatar::FindInterest(FName Tag) const
{
	if (!InterestTags.Contains(Tag)) return nullptr; // only pre-approved targets
	for (TActorIterator<AActor> It(GetWorld()); It; ++It)
	{
		if (It->ActorHasTag(Tag)) return *It;
	}
	return nullptr;
}

bool ADHAvatar::ExecuteCommand(FName Action, FName Name, const FString& ParamsJson)
{
	UDHBackendSubsystem* B = GetBackend();
	auto Report = [&](bool bOk, const FString& Detail)
	{
		UE_LOG(LogDHAvatar, Log, TEXT("command %s(%s): %s %s"), *Action.ToString(), *Name.ToString(), bOk ? TEXT("ok") : TEXT("rejected"), *Detail);
		if (B) B->SendToolResult(Action, bOk, Detail);
		return bOk;
	};
	if (!AllowedActions().Contains(Action)) return Report(false, TEXT("action not allowed"));
	TSharedPtr<FJsonObject> P;
	FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(ParamsJson), P);

	if (Action == TEXT("PlayGesture") || Action == TEXT("PlayAnimation"))
	{
		if (Gestures->PlayGesture(Name)) return Report(true, TEXT("montage"));
		if (Face->PlayHeadGesture(Name)) return Report(true, TEXT("procedural head gesture"));
		return Report(false, TEXT("no animation assigned for this gesture"));
	}
	if (Action == TEXT("SetFacialExpression"))
	{
		Face->SetExpression(Name, P ? (float)P->GetNumberField(TEXT("intensity")) : 0.7f);
		return Report(true, TEXT(""));
	}
	if (Action == TEXT("LookAtUser"))
	{
		LookTarget.Reset();
		Face->SetGazeTarget(0.f, 0.f);
		return Report(true, TEXT(""));
	}
	if (Action == TEXT("LookAtObject") || Action == TEXT("PointAtObject") || Action == TEXT("MoveToLocation"))
	{
		AActor* T = FindInterest(Name);
		if (!T) return Report(false, TEXT("unknown or unapproved target"));
		if (Action == TEXT("MoveToLocation"))
		{
			MoveTarget = T->GetActorLocation();
			return Report(true, TEXT("walking"));
		}
		LookTarget = T;
		if (Action == TEXT("PointAtObject") && !Gestures->PlayGesture(TEXT("point"))) return Report(true, TEXT("looking (no point montage)"));
		return Report(true, TEXT(""));
	}
	if (Action == TEXT("DisplayInformation"))
	{
		FString Title, Body;
		if (P) { P->TryGetStringField(TEXT("title"), Title); P->TryGetStringField(TEXT("body"), Body); }
		OnDisplayInformation.Broadcast(Title.Left(120), Body.Left(2000));
		return Report(true, TEXT(""));
	}
	if (Action == TEXT("ChangeEnvironment"))
	{
		if (!AllowedEnvironments.Contains(Name)) return Report(false, TEXT("environment not allowed"));
		UGameplayStatics::OpenLevel(this, Name);
		return Report(true, TEXT(""));
	}
	return Report(false, TEXT("unhandled"));
}

void ADHAvatar::Tick(float DeltaSeconds)
{
	Super::Tick(DeltaSeconds);
	// keep the face state in sync with what is actually audible
	if (Speech->IsSpeaking()) Face->SetInteractionState(EDHInteractionState::Speaking);
	else if (UDHBackendSubsystem* B = GetBackend()) Face->SetInteractionState(B->GetState());

	// gaze: toward a target object, otherwise toward the active camera (the user)
	FVector Target;
	if (LookTarget.IsValid()) Target = LookTarget->GetActorLocation();
	else if (APlayerCameraManager* Cam = UGameplayStatics::GetPlayerCameraManager(this, 0)) Target = Cam->GetCameraLocation();
	else Target = GetActorLocation() + GetActorForwardVector() * 200.f;
	const FVector Head = BodyMesh && BodyMesh->DoesSocketExist(TEXT("head")) ? BodyMesh->GetSocketLocation(TEXT("head")) : GetActorLocation() + FVector(0, 0, 160);
	const FVector Local = GetActorTransform().InverseTransformVectorNoScale((Target - Head).GetSafeNormal());
	const FRotator R = Local.Rotation();
	Face->SetGazeTarget(FMath::Clamp(R.Yaw, -35.f, 35.f), FMath::Clamp(R.Pitch, -25.f, 25.f));

	// simple walk-to (navigation/motion matching come with the locomotion phase)
	if (MoveTarget)
	{
		FVector To = *MoveTarget - GetActorLocation();
		To.Z = 0;
		if (To.Size() < 60.f) MoveTarget.Reset();
		else
		{
			SetActorRotation(FMath::RInterpTo(GetActorRotation(), To.Rotation(), DeltaSeconds, 4.f));
			AddActorWorldOffset(To.GetSafeNormal() * WalkSpeed * DeltaSeconds);
		}
	}
}
