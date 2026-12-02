#include "DHMicCaptureComponent.h"

#include "AudioCaptureCore.h"
#include "DHBackendSubsystem.h"
#include "Engine/GameInstance.h"
#include "Engine/World.h"
#include "Modules/ModuleManager.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, DHAudioCapture);

DEFINE_LOG_CATEGORY_STATIC(LogDHMic, Log, All);

static constexpr int32 TargetRate = 16000;
static constexpr int32 FrameSamples = 1600; // 100 ms

UDHMicCaptureComponent::UDHMicCaptureComponent()
{
	PrimaryComponentTick.bCanEverTick = true;
}

void UDHMicCaptureComponent::DownmixResample(const float* In, int32 NumFrames, int32 NumChannels, int32 InRate, double& Phase, TArray<int16>& Out)
{
	// Linear interpolation resampler with a running phase so chunk boundaries are seamless.
	// Input rates are 44.1/48 kHz in practice, a mild downsample; speech energy is < 8 kHz.
	const double Step = (double)InRate / TargetRate;
	auto Mono = [&](int32 i) -> float
	{
		float S = 0.f;
		for (int32 c = 0; c < NumChannels; ++c) S += In[i * NumChannels + c];
		return S / NumChannels;
	};
	while (Phase < NumFrames - 1)
	{
		const int32 i = (int32)Phase;
		const float Frac = (float)(Phase - i);
		const float V = FMath::Lerp(Mono(i), Mono(i + 1), Frac);
		Out.Add((int16)FMath::Clamp(FMath::RoundToInt(V * 32767.f), -32768, 32767));
		Phase += Step;
	}
	Phase -= NumFrames;
}

bool UDHMicCaptureComponent::StartCapture()
{
	if (bCapturing) return true;
	Capture = MakeUnique<Audio::FAudioCapture>();
	Audio::FCaptureDeviceInfo Info;
	if (!Capture->GetCaptureDeviceInfo(Info))
	{
		UE_LOG(LogDHMic, Warning, TEXT("no capture device (check System Settings > Privacy > Microphone)"));
		Capture.Reset();
		return false;
	}
	DeviceName = Info.DeviceName;
	bDeviceSupportsAEC = Info.bSupportsHardwareAEC;

	Audio::FAudioCaptureDeviceParams Params;
	Params.bUseHardwareAEC = bUseHardwareAEC && Info.bSupportsHardwareAEC;
	Params.PCMAudioEncoding = Audio::EPCMAudioEncoding::FLOATING_POINT_32;

	TWeakObjectPtr<UDHMicCaptureComponent> Weak(this);
	const bool bOpened = Capture->OpenAudioCaptureStream(Params,
		[this](const void* Audio, int32 NumFrames, int32 NumChannels, int32 SampleRate, double, bool)
		{
			// audio thread
			TArray<int16> Tmp;
			Tmp.Reserve(NumFrames * TargetRate / FMath::Max(SampleRate, 1) + 2);
			DownmixResample((const float*)Audio, NumFrames, NumChannels, SampleRate, ResamplePhase, Tmp);
			float Peak = 0.f;
			for (int16 S : Tmp) Peak = FMath::Max(Peak, FMath::Abs(S / 32768.f));
			FScopeLock L(&Lock);
			PeakSinceTick = FMath::Max(PeakSinceTick, Peak);
			if (Pending.Num() < TargetRate * 5) Pending.Append(Tmp); // cap 5 s if the game thread stalls
		}, 1024);
	if (!bOpened || !Capture->StartStream())
	{
		UE_LOG(LogDHMic, Warning, TEXT("failed to open microphone %s"), *DeviceName);
		Capture.Reset();
		return false;
	}
	bCapturing = true;
	UE_LOG(LogDHMic, Log, TEXT("mic capture started: %s (%d Hz, %d ch, AEC %s)"), *DeviceName, Info.PreferredSampleRate,
		Info.InputChannels, Params.bUseHardwareAEC ? TEXT("on") : TEXT("unsupported/off"));
	return true;
}

void UDHMicCaptureComponent::StopCapture()
{
	if (Capture)
	{
		Capture->StopStream();
		Capture->CloseStream();
		Capture.Reset();
	}
	bCapturing = false;
	FScopeLock L(&Lock);
	Pending.Reset();
}

void UDHMicCaptureComponent::EndPlay(const EEndPlayReason::Type Reason)
{
	StopCapture();
	Super::EndPlay(Reason);
}

void UDHMicCaptureComponent::TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction)
{
	Super::TickComponent(DeltaTime, TickType, ThisTickFunction);
	if (!bCapturing) return;
	TArray<int16> Ready;
	float Peak;
	{
		FScopeLock L(&Lock);
		Peak = PeakSinceTick;
		PeakSinceTick = 0.f;
		const int32 N = (Pending.Num() / FrameSamples) * FrameSamples;
		if (N > 0)
		{
			Ready.Append(Pending.GetData(), N);
			Pending.RemoveAt(0, N, EAllowShrinking::No);
		}
	}
	InputLevel = FMath::FInterpTo(InputLevel, Peak, DeltaTime, 12.f);
	if (Ready.Num() == 0) return;
	UGameInstance* GI = GetWorld() ? GetWorld()->GetGameInstance() : nullptr;
	UDHBackendSubsystem* Backend = GI ? GI->GetSubsystem<UDHBackendSubsystem>() : nullptr;
	if (!Backend) return;
	for (int32 i = 0; i < Ready.Num(); i += FrameSamples)
	{
		Backend->SendMicAudio(TArrayView<const int16>(Ready.GetData() + i, FrameSamples));
	}
}
