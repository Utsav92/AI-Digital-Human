#include "DHHudWidget.h"

#include "Blueprint/WidgetTree.h"
#include "Components/CanvasPanel.h"
#include "Components/CanvasPanelSlot.h"
#include "Components/TextBlock.h"
#include "Engine/GameInstance.h"
#include "HAL/PlatformMemory.h"

static UTextBlock* MakeText(UWidgetTree* Tree, UCanvasPanel* Root, FVector2D Anchor, FVector2D Pos, FVector2D Align, int32 Size, FLinearColor Color, bool bAutoSize = true, float Width = 0)
{
	UTextBlock* T = Tree->ConstructWidget<UTextBlock>(UTextBlock::StaticClass());
	FSlateFontInfo F = T->GetFont();
	F.Size = Size;
	T->SetFont(F);
	T->SetColorAndOpacity(FSlateColor(Color));
	T->SetShadowOffset(FVector2D(1, 1));
	T->SetShadowColorAndOpacity(FLinearColor(0, 0, 0, 0.8f));
	UCanvasPanelSlot* S = Root->AddChildToCanvas(T);
	S->SetAnchors(FAnchors(Anchor.X, Anchor.Y));
	S->SetAlignment(Align);
	S->SetPosition(Pos);
	S->SetAutoSize(bAutoSize);
	if (!bAutoSize) { S->SetSize(FVector2D(Width, 120)); T->SetAutoWrapText(true); T->SetJustification(ETextJustify::Center); }
	return T;
}

TSharedRef<SWidget> UDHHudWidget::RebuildWidget()
{
	if (WidgetTree && !WidgetTree->RootWidget)
	{
		UCanvasPanel* Root = WidgetTree->ConstructWidget<UCanvasPanel>(UCanvasPanel::StaticClass(), TEXT("Root"));
		WidgetTree->RootWidget = Root;
		StateText = MakeText(WidgetTree, Root, {0, 0}, {24, 20}, {0, 0}, 18, FLinearColor(0.75f, 0.85f, 1.f));
		RecText = MakeText(WidgetTree, Root, {1, 0}, {-24, 20}, {1, 0}, 16, FLinearColor(1.f, 0.3f, 0.3f));
		MakeText(WidgetTree, Root, {1, 1}, {-24, -16}, {1, 1}, 11, FLinearColor(1, 1, 1, 0.55f))
			->SetText(NSLOCTEXT("DH", "Disclosure", "AI-generated character  ·  M mic  ·  Space push-to-talk  ·  C camera  ·  Esc stop  ·  F1 stats"));
		TranscriptText = MakeText(WidgetTree, Root, {0.5f, 1}, {0, -150}, {0.5f, 1}, 15, FLinearColor(0.6f, 0.8f, 1.f), false, 1100);
		SubtitleText = MakeText(WidgetTree, Root, {0.5f, 1}, {0, -40}, {0.5f, 1}, 22, FLinearColor::White, false, 1300);
		DashText = MakeText(WidgetTree, Root, {0, 0}, {24, 60}, {0, 0}, 11, FLinearColor(0.7f, 1.f, 0.7f));
	}
	return Super::RebuildWidget();
}

void UDHHudWidget::NativeConstruct()
{
	Super::NativeConstruct();
	if (UDHBackendSubsystem* B = GetGameInstance() ? GetGameInstance()->GetSubsystem<UDHBackendSubsystem>() : nullptr)
	{
		B->OnStateChanged.AddDynamic(this, &UDHHudWidget::OnState);
		B->OnTranscript.AddDynamic(this, &UDHHudWidget::OnTranscript);
		B->OnSubtitle.AddDynamic(this, &UDHHudWidget::OnSubtitle);
		B->OnError.AddDynamic(this, &UDHHudWidget::OnError);
		OnState(B->GetState(), TEXT(""));
	}
}

void UDHHudWidget::OnState(EDHInteractionState S, const FString& Reason)
{
	const UEnum* E = StaticEnum<EDHInteractionState>();
	FString Name = E->GetNameStringByValue((int64)S);
	if (!Reason.IsEmpty() && (S == EDHInteractionState::Interrupted || S == EDHInteractionState::Reconnecting)) Name += TEXT(" (") + Reason + TEXT(")");
	if (StateText) StateText->SetText(FText::FromString(TEXT("● ") + Name));
	if (S == EDHInteractionState::Listening && SubtitleText) SubtitleText->SetText(FText::GetEmpty());
}

void UDHHudWidget::OnTranscript(const FString& Text, bool bFinal)
{
	if (TranscriptText) TranscriptText->SetText(FText::FromString((bFinal ? TEXT("You: ") : TEXT("… ")) + Text));
}

void UDHHudWidget::OnSubtitle(const FString& Text)
{
	if (SubtitleText) SubtitleText->SetText(FText::FromString(Text.Right(220)));
}

void UDHHudWidget::OnError(const FString& Code, const FString& Message)
{
	if (TranscriptText) TranscriptText->SetText(FText::FromString(TEXT("⚠ ") + Message));
}

void UDHHudWidget::NativeTick(const FGeometry& G, float Dt)
{
	Super::NativeTick(G, Dt);
	Fps = FMath::Lerp(Fps, Dt > 0 ? 1.f / Dt : 0.f, 0.05f);
	if (RecText) RecText->SetText(bMic ? NSLOCTEXT("DH", "Rec", "● MIC LIVE") : FText::GetEmpty());
	if (DashText)
	{
		if (!bDashboard) { DashText->SetText(FText::GetEmpty()); return; }
		UDHBackendSubsystem* B = GetGameInstance() ? GetGameInstance()->GetSubsystem<UDHBackendSubsystem>() : nullptr;
		const FPlatformMemoryStats M = FPlatformMemory::GetStats();
		DashText->SetText(FText::FromString(FString::Printf(
			TEXT("FPS %.0f  |  frame %.1f ms\nRAM used %.2f GB\nRTT %.0f ms  in %.1f MB  out %.1f MB  mic dropped %lld\n(backend latency percentiles: http://127.0.0.1:8765/metrics)"),
			Fps, Fps > 0 ? 1000.f / Fps : 0.f, M.UsedPhysical / 1073741824.0,
			B ? B->LastRttMs : -1.0, B ? B->BytesIn / 1048576.0 : 0.0, B ? B->BytesOut / 1048576.0 : 0.0, B ? B->MicFramesDropped : 0)));
	}
}
