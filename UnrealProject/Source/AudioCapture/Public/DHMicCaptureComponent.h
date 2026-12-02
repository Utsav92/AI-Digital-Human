// Captures the default microphone with Audio::FAudioCapture (CoreAudio AudioUnit on macOS),
// down-mixes and resamples to 16 kHz int16 and streams 100 ms frames to the backend.
// Capture only runs while explicitly started (privacy); IsCapturing() drives the on-screen
// recording indicator.
#pragma once

#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "HAL/CriticalSection.h"
#include "AudioCaptureCore.h"
#include "DHMicCaptureComponent.generated.h"

UCLASS(ClassGroup = (DigitalHuman), meta = (BlueprintSpawnableComponent))
class DHAUDIOCAPTURE_API UDHMicCaptureComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	UDHMicCaptureComponent();

	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Mic")
	bool StartCapture();

	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Mic")
	void StopCapture();

	UFUNCTION(BlueprintPure, Category = "DigitalHuman|Mic")
	bool IsCapturing() const { return bCapturing; }

	/** Smoothed input level 0..1 for a UI meter. */
	UFUNCTION(BlueprintPure, Category = "DigitalHuman|Mic")
	float GetInputLevel() const { return InputLevel; }

	/** Ask the OS for voice-processing (echo cancellation) where the device supports it. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Mic")
	bool bUseHardwareAEC = true;

	UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category = "DigitalHuman|Mic")
	FString DeviceName;

	UPROPERTY(VisibleAnywhere, BlueprintReadOnly, Category = "DigitalHuman|Mic")
	bool bDeviceSupportsAEC = false;

	virtual void TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction) override;
	virtual void EndPlay(const EEndPlayReason::Type Reason) override;

	/** Pure resampler, exposed for automation tests: interleaved float -> 16 kHz mono int16. */
	static void DownmixResample(const float* In, int32 NumFrames, int32 NumChannels, int32 InRate, double& Phase, TArray<int16>& Out);

private:
	TUniquePtr<Audio::FAudioCapture> Capture;
	FCriticalSection Lock;
	TArray<int16> Pending; // filled on the audio thread, drained on the game thread
	double ResamplePhase = 0.0;
	bool bCapturing = false;
	float InputLevel = 0.f;
	float PeakSinceTick = 0.f;
};
