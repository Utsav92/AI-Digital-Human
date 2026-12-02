// Persistent bidirectional connection to the Python backend (backend/websocket/protocol.py).
// Owns reconnection, heartbeat, session resume, sequence numbers and binary framing, and
// re-broadcasts every server message as a typed delegate (Blueprint-assignable where useful).
#pragma once

#include "CoreMinimal.h"
#include "Subsystems/GameInstanceSubsystem.h"
#include "Tickable.h"
#include "DHBackendSubsystem.generated.h"

class IWebSocket;

/** Interaction state shown in the UI (mirrors the backend's "state" message). */
UENUM(BlueprintType)
enum class EDHInteractionState : uint8
{
	Offline, Reconnecting, Idle, Listening, Processing, Thinking, Speaking, Interrupted
};

/** One utterance's ARKit-named facial curves, sampled at Fps, frame-major. */
struct FDHCurveTrack
{
	float Fps = 60.f;
	TArray<FName> Names;
	TArray<float> Values; // Frames * Names.Num()
	int32 NumFrames() const { return Names.Num() ? Values.Num() / Names.Num() : 0; }
};

DECLARE_DYNAMIC_MULTICAST_DELEGATE_TwoParams(FDHOnState, EDHInteractionState, State, const FString&, Reason);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_TwoParams(FDHOnTranscript, const FString&, Text, bool, bFinal);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(FDHOnSubtitle, const FString&, Text);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_ThreeParams(FDHOnExpression, FName, Expression, float, Intensity, float, BlendSeconds);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_ThreeParams(FDHOnBodyCommand, FName, Action, FName, Name, const FString&, ParamsJson);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_TwoParams(FDHOnError, const FString&, Code, const FString&, Message);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_TwoParams(FDHOnConnection, bool, bConnected, const FString&, Status);

DECLARE_MULTICAST_DELEGATE_FourParams(FDHOnTtsStart, int32 /*StreamId*/, int32 /*SampleRate*/, const FString& /*Text*/, float /*DurationS*/);
DECLARE_MULTICAST_DELEGATE_ThreeParams(FDHOnTtsAudio, int32 /*StreamId*/, TArrayView<const int16> /*Pcm*/, bool /*bLast*/);
DECLARE_MULTICAST_DELEGATE_TwoParams(FDHOnFaceCurves, int32 /*StreamId*/, TSharedRef<const FDHCurveTrack>);
DECLARE_MULTICAST_DELEGATE_OneParam(FDHOnStopStreams, const TArray<int32>& /*StreamIds*/);

UCLASS(Config = Game)
class DHWEBSOCKETCLIENT_API UDHBackendSubsystem : public UGameInstanceSubsystem, public FTickableGameObject
{
	GENERATED_BODY()

public:
	virtual void Initialize(FSubsystemCollectionBase& Collection) override;
	virtual void Deinitialize() override;

	// FTickableGameObject: heartbeat + reconnect timers
	virtual void Tick(float DeltaTime) override;
	virtual TStatId GetStatId() const override { RETURN_QUICK_DECLARE_CYCLE_STAT(UDHBackendSubsystem, STATGROUP_Tickables); }
	virtual bool IsTickable() const override { return !IsTemplate(); }
	virtual bool IsTickableInEditor() const override { return true; }

	/** Connect (or reconnect) to the backend. Url like ws://127.0.0.1:8765/ws. Token needed for remote hosts (use wss://). */
	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Backend")
	void Connect(const FString& InUrl, const FString& InAuthToken = TEXT(""));

	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Backend")
	void Disconnect();

	UFUNCTION(BlueprintPure, Category = "DigitalHuman|Backend")
	bool IsConnected() const;

	UFUNCTION(BlueprintPure, Category = "DigitalHuman|Backend")
	EDHInteractionState GetState() const { return State; }

	/** Typed text instead of speech. */
	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Backend")
	void SendTextInput(const FString& Text);

	/** Runtime settings: Persona, Mode ("continuous"|"ptt"), VoiceGender ("female"|"male"), bBargeIn, bMicEnabled. */
	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Backend")
	void SendConfig(const FString& Persona, const FString& Mode, const FString& VoiceGender, bool bBargeIn, bool bMicEnabled);

	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Backend")
	void PushToTalk(bool bPressed);

	/** Explicit "stop talking" button. */
	UFUNCTION(BlueprintCallable, Category = "DigitalHuman|Backend")
	void Interrupt();

	/** Tells the backend a TTS stream finished playing; AvOffsetMs = measured audio/face drift if known. */
	void SendPlaybackFinished(int32 StreamId, float AvOffsetMs = 0.f, bool bHasOffset = false);

	/** Outcome of an avatar command (tool call) executed in the engine. */
	void SendToolResult(FName Action, bool bOk, const FString& Detail);

	/** 16 kHz mono int16 microphone audio. Dropped (not queued) while disconnected. */
	void SendMicAudio(TArrayView<const int16> Pcm16k);

	FString GetSessionId() const { return SessionId; }

	UPROPERTY(BlueprintAssignable) FDHOnState OnStateChanged;
	UPROPERTY(BlueprintAssignable) FDHOnTranscript OnTranscript;
	UPROPERTY(BlueprintAssignable) FDHOnSubtitle OnSubtitle;
	UPROPERTY(BlueprintAssignable) FDHOnExpression OnExpression;
	UPROPERTY(BlueprintAssignable) FDHOnBodyCommand OnBodyCommand;
	UPROPERTY(BlueprintAssignable) FDHOnError OnError;
	UPROPERTY(BlueprintAssignable) FDHOnConnection OnConnection;

	FDHOnTtsStart OnTtsStart;
	FDHOnTtsAudio OnTtsAudio;
	FDHOnFaceCurves OnFaceCurves;
	FDHOnStopStreams OnStopStreams;

	/** Default URL used by Connect("") - overridable in DefaultGame.ini or with -DHBackend=ws://host:port/ws. */
	UPROPERTY(Config) FString DefaultUrl = TEXT("ws://127.0.0.1:8765/ws");

	// Counters for the developer dashboard.
	int64 BytesIn = 0, BytesOut = 0, MicFramesDropped = 0;
	double LastRttMs = -1.0;

private:
	void OpenSocket();
	void HandleText(const FString& Msg);
	void HandleBinary(const uint8* Data, int32 Size);
	void SendEnvelope(const FString& Type, const TSharedRef<class FJsonObject>& Data);
	void SetState(EDHInteractionState NewState, const FString& Reason);
	static EDHInteractionState ParseState(const FString& S);

	TSharedPtr<IWebSocket> Socket;
	FString Url, AuthToken, SessionId;
	uint8 SessionBytes[16] = {};
	uint32 Seq = 0;
	EDHInteractionState State = EDHInteractionState::Offline;
	bool bWantConnected = false;
	double NextReconnectTime = 0.0, ReconnectDelay = 0.5, NextHeartbeat = 0.0, LastHeard = 0.0;
	TArray<uint8> BinaryAccum;
	TSharedPtr<class FJsonObject> LastConfig;
};
