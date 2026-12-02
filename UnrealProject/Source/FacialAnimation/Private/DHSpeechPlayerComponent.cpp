#include "DHSpeechPlayerComponent.h"

#include "Components/AudioComponent.h"
#include "Sound/SoundWaveProcedural.h"

UDHSpeechPlayerComponent::UDHSpeechPlayerComponent()
{
	PrimaryComponentTick.bCanEverTick = true;
}

void UDHSpeechPlayerComponent::BeginPlay()
{
	Super::BeginPlay();
	Wave = NewObject<USoundWaveProcedural>(this);
	Wave->SetSampleRate(OutputRate);
	Wave->NumChannels = 1;
	Wave->Duration = INDEFINITELY_LOOPING_DURATION;
	Wave->SoundGroup = SOUNDGROUP_Voice;
	Wave->bLooping = false;
	Audio = NewObject<UAudioComponent>(GetOwner());
	Audio->bAutoActivate = false;
	Audio->bAllowSpatialization = false; // the avatar speaks to the viewer; keep it centred
	Audio->SetupAttachment(this);
	Audio->RegisterComponent();
	Audio->SetSound(Wave);
	Audio->Play();
}

void UDHSpeechPlayerComponent::Resample(TArrayView<const int16> In, int32 InRate, TArray<int16>& Out)
{
	if (InRate == OutputRate)
	{
		Out.Append(In.GetData(), In.Num());
		return;
	}
	const double Step = (double)InRate / OutputRate;
	const int32 N = (int32)(In.Num() / Step);
	Out.Reserve(Out.Num() + N);
	for (int32 k = 0; k < N; ++k)
	{
		const double P = k * Step;
		const int32 i = (int32)P;
		const float F = (float)(P - i);
		const int16 A = In[FMath::Min(i, In.Num() - 1)], B = In[FMath::Min(i + 1, In.Num() - 1)];
		Out.Add((int16)FMath::RoundToInt(FMath::Lerp((float)A, (float)B, F)));
	}
}

int64 UDHSpeechPlayerComponent::PlayedSamples() const
{
	if (!Wave) return 0;
	const int64 Pending = Wave->GetAvailableAudioByteCount() / (int64)sizeof(int16);
	return TotalQueued - Pending;
}

void UDHSpeechPlayerComponent::BeginStream(int32 StreamId, int32 SampleRate, float)
{
	FStream S;
	S.Id = StreamId;
	S.SrcRate = SampleRate;
	Streams.Add(S);
}

void UDHSpeechPlayerComponent::QueueAudio(int32 StreamId, TArrayView<const int16> Pcm, bool bLast)
{
	FStream* S = Streams.FindByPredicate([&](const FStream& X) { return X.Id == StreamId; });
	if (!S || !Wave) return; // stream was stopped: drop late audio
	if (S->StartSample < 0)
	{
		// If the queue ran dry, the new stream starts "now" from the renderer's point of view.
		S->StartSample = FMath::Max(TotalQueued, PlayedSamples());
		if (PlayedSamples() >= TotalQueued) TotalQueued = PlayedSamples();
	}
	TArray<int16> Out;
	Resample(Pcm, S->SrcRate, Out);
	Wave->QueueAudio((const uint8*)Out.GetData(), Out.Num() * sizeof(int16));
	TotalQueued += Out.Num();
	S->EndSample = TotalQueued;
	S->bComplete |= bLast;
	if (Audio && !Audio->IsPlaying()) Audio->Play();
}

void UDHSpeechPlayerComponent::StopStreams(const TArray<int32>& StreamIds)
{
	const int64 Played = PlayedSamples(); // must be read before the pending bytes are discarded
	if (Wave) Wave->ResetAudio();
	TotalQueued = Played; // nothing pending any more
	if (StreamIds.Num() == 0)
	{
		Streams.Reset();
	}
	else
	{
		Streams.RemoveAll([&](const FStream& S) { return StreamIds.Contains(S.Id); });
		// Remaining (not yet heard) streams lost their audio too; drop them.
		Streams.RemoveAll([&](const FStream& S) { return S.StartSample >= 0 && S.EndSample > TotalQueued; });
	}
}

bool UDHSpeechPlayerComponent::GetPlayback(int32& OutStreamId, float& OutTimeS) const
{
	const double Pos = PlayedSamples() - OutputLatencyS * OutputRate;
	for (const FStream& S : Streams)
	{
		if (S.StartSample >= 0 && Pos >= S.StartSample && Pos < S.EndSample)
		{
			OutStreamId = S.Id;
			OutTimeS = (float)((Pos - S.StartSample) / OutputRate);
			return true;
		}
	}
	return false;
}

bool UDHSpeechPlayerComponent::IsSpeaking() const
{
	int32 Id;
	float T;
	return GetPlayback(Id, T);
}

void UDHSpeechPlayerComponent::TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction)
{
	Super::TickComponent(DeltaTime, TickType, ThisTickFunction);
	const int64 Played = PlayedSamples();
	for (FStream& S : Streams)
	{
		if (S.bComplete && !S.bFinishedReported && S.EndSample >= 0 && Played >= S.EndSample)
		{
			S.bFinishedReported = true;
			OnStreamFinished.Broadcast(S.Id);
		}
	}
	Streams.RemoveAll([](const FStream& S) { return S.bFinishedReported; });
}
