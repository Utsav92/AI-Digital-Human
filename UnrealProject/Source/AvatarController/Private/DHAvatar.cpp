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
#include "Features/IModularFeatures.h"
#include "ILiveLinkClient.h"
#include "LiveLinkTypes.h"
#include "Animation/AnimInstance.h"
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
		if (CharacterActor) CharacterActor->GetComponents(Meshes); else GetComponents(Meshes);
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
	DiagnosticsAt = FPlatformTime::Seconds() + 3.0;
}

int32 ADHAvatar::ApplyLiveLinkSubject()
{
	if (!CharacterActor) return 0;
	int32 N = 0;
	TArray<USkeletalMeshComponent*> Meshes;
	CharacterActor->GetComponents(Meshes);
	for (USkeletalMeshComponent* M : Meshes)
	{
		UAnimInstance* AI = M->GetAnimInstance();
		if (!AI) continue;
		for (TFieldIterator<FStructProperty> It(AI->GetClass()); It; ++It)
		{
			// MetaHuman ABP_MH_LiveLink exposes the face subject as LLink_Face_Subj (FLiveLinkSubjectName).
			if (It->Struct == FLiveLinkSubjectName::StaticStruct() && It->GetName().Contains(TEXT("Face_Subj")))
			{
				FLiveLinkSubjectName* V = It->ContainerPtrToValuePtr<FLiveLinkSubjectName>(AI);
				UE_LOG(LogDHAvatar, Display, TEXT("DH_DIAG set %s.%s: '%s' -> '%s'"), *M->GetName(), *It->GetName(), *V->Name.ToString(), *Face->LiveLinkSubject.ToString());
				V->Name = Face->LiveLinkSubject;
				++N;
			}
		}
	}
	return N;
}

void ADHAvatar::LogDiagnostics()
{
	if (CharacterActor)
	{
		TArray<USkeletalMeshComponent*> Meshes;
		CharacterActor->GetComponents(Meshes);
		for (USkeletalMeshComponent* M : Meshes)
		{
			UAnimInstance* AI = M->GetAnimInstance();
			UE_LOG(LogDHAvatar, Display, TEXT("DH_DIAG mesh %s anim_mode=%d anim_instance=%s leader=%s"), *M->GetName(), (int32)M->GetAnimationMode(),
				AI ? *AI->GetClass()->GetName() : TEXT("none"), M->LeaderPoseComponent.IsValid() ? *M->LeaderPoseComponent->GetName() : TEXT("-"));
			UE_LOG(LogDHAvatar, Display, TEXT("DH_DIAG   mesh_asset=%s postprocess=%s"), *GetNameSafe(M->GetSkeletalMeshAsset()),
				M->GetPostProcessInstance() ? *M->GetPostProcessInstance()->GetClass()->GetName() : TEXT("none"));
			if (AI && AI->GetClass()->ClassGeneratedBy)
			{
				for (TFieldIterator<FProperty> It(AI->GetClass(), EFieldIteratorFlags::ExcludeSuper); It; ++It)
				{
					FString V;
					It->ExportTextItem_Direct(V, It->ContainerPtrToValuePtr<void>(AI), nullptr, nullptr, PPF_None);
					if (!It->GetName().StartsWith(TEXT("AnimGraphNode_")) && !It->GetName().StartsWith(TEXT("__")))
						UE_LOG(LogDHAvatar, Display, TEXT("DH_DIAG   prop %s : %s = %s"), *It->GetName(), *It->GetCPPType(), *V.Left(120));
				}
			}
		}
	}
	if (IModularFeatures::Get().IsModularFeatureAvailable(ILiveLinkClient::ModularFeatureName))
	{
		ILiveLinkClient& C = IModularFeatures::Get().GetModularFeature<ILiveLinkClient>(ILiveLinkClient::ModularFeatureName);
		for (const FLiveLinkSubjectKey& K : C.GetSubjects(true, true))
		{
			UE_LOG(LogDHAvatar, Display, TEXT("DH_DIAG livelink subject %s role=%s enabled=%d"), *K.SubjectName.ToString(),
				*GetNameSafe(C.GetSubjectRole_AnyThread(K.SubjectName).Get()), C.IsSubjectEnabled(K, true));
		}
	}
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
	if (!bSubjectApplied) bSubjectApplied = ApplyLiveLinkSubject() > 0;
	if (DiagnosticsAt > 0 && FPlatformTime::Seconds() > DiagnosticsAt) { DiagnosticsAt = -1; LogDiagnostics(); }
	if (CharacterActor && !MoveTarget) SetActorTransform(CharacterActor->GetActorTransform());
	// keep the face state in sync with what is actually audible
	if (Speech->IsSpeaking()) Face->SetInteractionState(EDHInteractionState::Speaking);
	else if (UDHBackendSubsystem* B = GetBackend()) Face->SetInteractionState(B->GetState());

	// gaze: toward a target object, otherwise toward the active camera (the user)
	FVector Target;
	if (LookTarget.IsValid()) Target = LookTarget->GetActorLocation();
	else if (APlayerCameraManager* Cam = UGameplayStatics::GetPlayerCameraManager(this, 0)) Target = Cam->GetCameraLocation();
	else Target = GetActorLocation() + GetActorForwardVector() * 200.f;
	const FVector Head = BodyMesh && BodyMesh->DoesSocketExist(TEXT("head")) ? BodyMesh->GetSocketLocation(TEXT("head")) : GetActorLocation() + FVector(0, 0, 160);
	// gaze angles relative to the face direction, not the actor's +X
	const FTransform FaceFrame(FRotator(0.f, GetActorRotation().Yaw + FacingYawOffset, 0.f), GetActorLocation());
	const FRotator R = FaceFrame.InverseTransformVectorNoScale((Target - Head).GetSafeNormal()).Rotation();
	Face->SetGazeTarget(FMath::Clamp(R.Yaw, -35.f, 35.f), FMath::Clamp(R.Pitch, -25.f, 25.f));

	// simple walk-to (navigation/motion matching come with the locomotion phase)
	if (MoveTarget)
	{
		FVector To = *MoveTarget - GetActorLocation();
		To.Z = 0;
		if (To.Size() < 60.f) MoveTarget.Reset();
		else
		{
			AActor* Mover = CharacterActor ? CharacterActor.Get() : this;
			Mover->SetActorRotation(FMath::RInterpTo(Mover->GetActorRotation(), To.Rotation(), DeltaSeconds, 4.f));
			Mover->AddActorWorldOffset(To.GetSafeNormal() * WalkSpeed * DeltaSeconds);
			SetActorTransform(Mover->GetActorTransform());
		}
	}
}
