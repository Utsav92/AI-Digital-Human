// Plays streamed TTS audio through a procedural sound wave and exposes a playback clock
// derived from how many samples the audio renderer has actually consumed. That clock is what
// the face animator samples lip-sync curves against, so lips follow the audio that is heard,
// not the time it arrived.
#pragma once

#include "CoreMinimal.h"
#include "Components/SceneComponent.h"
#include "DHSpeechPlayerComponent.generated.h"

class UAudioComponent;
class USoundWaveProcedural;

UCLASS(ClassGroup = (DigitalHuman), meta = (BlueprintSpawnableComponent))
class DHFACIALANIMATION_API UDHSpeechPlayerComponent : public USceneComponent
{
	GENERATED_BODY()

public:
	UDHSpeechPlayerComponent();

	static constexpr int32 OutputRate = 48000;

	/** Register a stream before its audio arrives (from tts_start). */
	void BeginStream(int32 StreamId, int32 SampleRate, float DurationS);
	/** Queue PCM for a stream; resampled to OutputRate. */
	void QueueAudio(int32 StreamId, TArrayView<const int16> Pcm, bool bLast);
	/** Stop and discard the given streams (barge-in). Empty = stop everything. */
	void StopStreams(const TArray<int32>& StreamIds);

	/** Stream currently audible and seconds into it; false when nothing is playing. */
	bool GetPlayback(int32& OutStreamId, float& OutTimeS) const;

	UFUNCTION(BlueprintPure, Category = "DigitalHuman|Speech")
	bool IsSpeaking() const;

	/** Added to the clock to account for device output latency (CoreAudio is typically 10-30 ms). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "DigitalHuman|Speech")
	float OutputLatencyS = 0.02f;

	DECLARE_MULTICAST_DELEGATE_OneParam(FOnStreamFinished, int32);
	FOnStreamFinished OnStreamFinished;

	virtual void BeginPlay() override;
	virtual void TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction) override;

	/** Linear resampler used for incoming PCM (exposed for tests). */
	static void Resample(TArrayView<const int16> In, int32 InRate, TArray<int16>& Out);

private:
	struct FStream
	{
		int32 Id = 0;
		int32 SrcRate = 24000;
		int64 StartSample = -1; // in OutputRate samples, position in the global queue
		int64 EndSample = -1;
		bool bComplete = false;
		bool bFinishedReported = false;
	};
	int64 PlayedSamples() const;

	UPROPERTY() TObjectPtr<UAudioComponent> Audio;
	UPROPERTY() TObjectPtr<USoundWaveProcedural> Wave;
	TArray<FStream> Streams;
	int64 TotalQueued = 0;
	int64 SamplesAtReset = 0; // TotalQueued value when the wave was last reset
};
