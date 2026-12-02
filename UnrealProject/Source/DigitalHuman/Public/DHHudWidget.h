// HUD built entirely in C++ (no binary widget asset required): interaction state, live
// subtitles, the last transcript, a recording indicator, AI disclosure and a compact
// developer dashboard (toggle with F1). A designer-made CommonUI/UMG layout can replace it.
#pragma once

#include "CoreMinimal.h"
#include "Blueprint/UserWidget.h"
#include "DHBackendSubsystem.h"
#include "DHHudWidget.generated.h"

class UTextBlock;

UCLASS()
class DIGITALHUMAN_API UDHHudWidget : public UUserWidget
{
	GENERATED_BODY()
public:
	virtual TSharedRef<SWidget> RebuildWidget() override;
	virtual void NativeConstruct() override;
	virtual void NativeTick(const FGeometry& G, float Dt) override;

	void SetMicActive(bool bOn) { bMic = bOn; }
	void ToggleDashboard() { bDashboard = !bDashboard; }

private:
	UFUNCTION() void OnState(EDHInteractionState S, const FString& Reason);
	UFUNCTION() void OnTranscript(const FString& Text, bool bFinal);
	UFUNCTION() void OnSubtitle(const FString& Text);
	UFUNCTION() void OnError(const FString& Code, const FString& Message);

	UPROPERTY() TObjectPtr<UTextBlock> StateText;
	UPROPERTY() TObjectPtr<UTextBlock> SubtitleText;
	UPROPERTY() TObjectPtr<UTextBlock> TranscriptText;
	UPROPERTY() TObjectPtr<UTextBlock> RecText;
	UPROPERTY() TObjectPtr<UTextBlock> DashText;
	bool bMic = false, bDashboard = false;
	float Fps = 0.f;
};
