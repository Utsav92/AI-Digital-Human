#include "DHBackendSubsystem.h"

#include "Dom/JsonObject.h"
#include "IWebSocket.h"
#include "Misc/CommandLine.h"
#include "Misc/Guid.h"
#include "Modules/ModuleManager.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "WebSocketsModule.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, DHWebSocketClient);

DEFINE_LOG_CATEGORY_STATIC(LogDHBackend, Log, All);

namespace DHProto
{
	static constexpr uint8 Magic[4] = {'A', 'D', 'H', '1'};
	static constexpr int32 HeaderSize = 36;
	enum : uint8 { MicAudio = 1, TtsAudio = 2, VideoJpeg = 3 };

	template <typename T> static T ReadLE(const uint8* P) { T V; FMemory::Memcpy(&V, P, sizeof(T)); return V; } // Apple Silicon / x64 are little-endian
	template <typename T> static void WriteLE(uint8* P, T V) { FMemory::Memcpy(P, &V, sizeof(T)); }

	static bool UuidToBytes(const FString& S, uint8 Out[16])
	{
		FString Hex = S.Replace(TEXT("-"), TEXT(""));
		if (Hex.Len() != 32) return false;
		for (int32 i = 0; i < 16; ++i)
		{
			Out[i] = (uint8)FParse::HexNumber(*Hex.Mid(i * 2, 2));
		}
		return true;
	}
}

void UDHBackendSubsystem::Initialize(FSubsystemCollectionBase& Collection)
{
	Super::Initialize(Collection);
	FModuleManager::LoadModuleChecked<FWebSocketsModule>(TEXT("WebSockets"));
	FString CmdUrl;
	if (FParse::Value(FCommandLine::Get(), TEXT("DHBackend="), CmdUrl))
	{
		DefaultUrl = CmdUrl;
	}
}

void UDHBackendSubsystem::Deinitialize()
{
	Disconnect();
	Super::Deinitialize();
}

void UDHBackendSubsystem::Connect(const FString& InUrl, const FString& InAuthToken)
{
	Url = !InUrl.IsEmpty() ? InUrl : (!DefaultUrl.IsEmpty() ? DefaultUrl : FString(TEXT("ws://127.0.0.1:8765/ws")));
	UE_LOG(LogDHBackend, Log, TEXT("connecting to '%s' (arg '%s', config '%s')"), *Url, *InUrl, *DefaultUrl);
	AuthToken = InAuthToken;
	bWantConnected = true;
	ReconnectDelay = 0.5;
	OpenSocket();
}

void UDHBackendSubsystem::Disconnect()
{
	bWantConnected = false;
	if (Socket)
	{
		Socket->OnConnected().Clear();
		Socket->OnConnectionError().Clear();
		Socket->OnClosed().Clear();
		Socket->OnMessage().Clear();
		Socket->OnBinaryMessage().Clear();
		if (Socket->IsConnected()) Socket->Close();
		Socket.Reset();
	}
	SetState(EDHInteractionState::Offline, TEXT("disconnected"));
}

bool UDHBackendSubsystem::IsConnected() const { return Socket.IsValid() && Socket->IsConnected(); }

void UDHBackendSubsystem::OpenSocket()
{
	if (Socket)
	{
		Socket->OnClosed().Clear();
		Socket->OnConnectionError().Clear();
		if (Socket->IsConnected()) Socket->Close();
		Socket.Reset();
	}
	TMap<FString, FString> Headers;
	if (!AuthToken.IsEmpty())
	{
		Headers.Add(TEXT("Authorization"), TEXT("Bearer ") + AuthToken);
	}
	Socket = FWebSocketsModule::Get().CreateWebSocket(Url, TArray<FString>(), Headers);
	TWeakObjectPtr<UDHBackendSubsystem> Weak(this);

	Socket->OnConnected().AddLambda([Weak]()
	{
		if (!Weak.IsValid()) return;
		UDHBackendSubsystem* S = Weak.Get();
		UE_LOG(LogDHBackend, Log, TEXT("connected to %s"), *S->Url);
		S->ReconnectDelay = 0.5;
		S->LastHeard = FPlatformTime::Seconds();
		TSharedRef<FJsonObject> D = MakeShared<FJsonObject>();
		if (!S->SessionId.IsEmpty()) D->SetStringField(TEXT("resume_session_id"), S->SessionId);
		if (S->LastConfig) D->SetObjectField(TEXT("config"), S->LastConfig);
		D->SetStringField(TEXT("client"), TEXT("unreal"));
		S->SendEnvelope(TEXT("session_init"), D);
		S->OnConnection.Broadcast(true, TEXT("connected"));
	});
	Socket->OnConnectionError().AddLambda([Weak](const FString& Err)
	{
		if (!Weak.IsValid()) return;
		UE_LOG(LogDHBackend, Warning, TEXT("connection error: %s"), *Err);
		Weak->OnConnection.Broadcast(false, Err);
		Weak->SetState(EDHInteractionState::Reconnecting, Err);
		Weak->NextReconnectTime = FPlatformTime::Seconds() + Weak->ReconnectDelay;
	});
	Socket->OnClosed().AddLambda([Weak](int32 Code, const FString& Reason, bool bClean)
	{
		if (!Weak.IsValid()) return;
		UE_LOG(LogDHBackend, Log, TEXT("closed %d %s"), Code, *Reason);
		Weak->OnConnection.Broadcast(false, Reason);
		if (Weak->bWantConnected)
		{
			Weak->SetState(EDHInteractionState::Reconnecting, Reason);
			Weak->NextReconnectTime = FPlatformTime::Seconds() + Weak->ReconnectDelay;
		}
	});
	Socket->OnMessage().AddLambda([Weak](const FString& Msg)
	{
		if (Weak.IsValid()) Weak->HandleText(Msg);
	});
	Socket->OnBinaryMessage().AddLambda([Weak](const void* Data, SIZE_T Size, bool bLast)
	{
		if (!Weak.IsValid()) return;
		UDHBackendSubsystem* S = Weak.Get();
		S->BinaryAccum.Append((const uint8*)Data, (int32)Size);
		if (bLast)
		{
			S->HandleBinary(S->BinaryAccum.GetData(), S->BinaryAccum.Num());
			S->BinaryAccum.Reset();
		}
	});
	SetState(EDHInteractionState::Reconnecting, TEXT("connecting"));
	Socket->Connect();
}

void UDHBackendSubsystem::Tick(float DeltaTime)
{
	const double Now = FPlatformTime::Seconds();
	if (bWantConnected && !IsConnected() && NextReconnectTime > 0.0 && Now >= NextReconnectTime)
	{
		NextReconnectTime = 0.0;
		ReconnectDelay = FMath::Min(ReconnectDelay * 2.0, 10.0); // exponential backoff
		OpenSocket();
	}
	if (IsConnected() && Now >= NextHeartbeat)
	{
		NextHeartbeat = Now + 4.0;
		SendEnvelope(TEXT("heartbeat"), MakeShared<FJsonObject>());
		if (LastHeard > 0.0 && Now - LastHeard > 20.0)
		{
			UE_LOG(LogDHBackend, Warning, TEXT("no data for 20 s, reconnecting"));
			NextReconnectTime = Now;
			Socket->Close();
		}
	}
}

void UDHBackendSubsystem::SendEnvelope(const FString& Type, const TSharedRef<FJsonObject>& Data)
{
	if (!IsConnected()) return;
	TSharedRef<FJsonObject> Env = MakeShared<FJsonObject>();
	Env->SetStringField(TEXT("type"), Type);
	Env->SetStringField(TEXT("session_id"), SessionId);
	Env->SetNumberField(TEXT("seq"), ++Seq);
	Env->SetNumberField(TEXT("ts"), (double)(FDateTime::UtcNow() - FDateTime(1970, 1, 1)).GetTotalMilliseconds());
	Env->SetObjectField(TEXT("data"), Data);
	FString Out;
	TSharedRef<TJsonWriter<>> W = TJsonWriterFactory<>::Create(&Out);
	FJsonSerializer::Serialize(Env, W);
	BytesOut += Out.Len();
	Socket->Send(Out);
}

void UDHBackendSubsystem::SendTextInput(const FString& Text)
{
	TSharedRef<FJsonObject> D = MakeShared<FJsonObject>();
	D->SetStringField(TEXT("text"), Text);
	SendEnvelope(TEXT("text_input"), D);
}

void UDHBackendSubsystem::SendConfig(const FString& Persona, const FString& Mode, const FString& VoiceGender, bool bBargeIn, bool bMicEnabled)
{
	TSharedRef<FJsonObject> D = MakeShared<FJsonObject>();
	D->SetStringField(TEXT("persona"), Persona);
	D->SetStringField(TEXT("mode"), Mode);
	D->SetStringField(TEXT("voice_gender"), VoiceGender);
	D->SetBoolField(TEXT("barge_in"), bBargeIn);
	D->SetBoolField(TEXT("mic_enabled"), bMicEnabled);
	LastConfig = D;
	SendEnvelope(TEXT("config"), D);
}

void UDHBackendSubsystem::PushToTalk(bool bPressed)
{
	SendEnvelope(bPressed ? TEXT("ptt_start") : TEXT("ptt_end"), MakeShared<FJsonObject>());
}

void UDHBackendSubsystem::Interrupt()
{
	SendEnvelope(TEXT("interrupt"), MakeShared<FJsonObject>());
}

void UDHBackendSubsystem::SendPlaybackFinished(int32 StreamId, float AvOffsetMs, bool bHasOffset)
{
	TSharedRef<FJsonObject> D = MakeShared<FJsonObject>();
	D->SetNumberField(TEXT("stream_id"), StreamId);
	D->SetStringField(TEXT("status"), TEXT("finished"));
	if (bHasOffset) D->SetNumberField(TEXT("av_offset_ms"), AvOffsetMs);
	SendEnvelope(TEXT("playback_status"), D);
}

void UDHBackendSubsystem::SendToolResult(FName Action, bool bOk, const FString& Detail)
{
	TSharedRef<FJsonObject> D = MakeShared<FJsonObject>();
	D->SetStringField(TEXT("action"), Action.ToString());
	D->SetBoolField(TEXT("ok"), bOk);
	D->SetStringField(TEXT("detail"), Detail);
	SendEnvelope(TEXT("tool_result"), D);
}

void UDHBackendSubsystem::SendMicAudio(TArrayView<const int16> Pcm)
{
	if (!IsConnected() || SessionId.IsEmpty())
	{
		++MicFramesDropped;
		return;
	}
	TArray<uint8> Buf;
	Buf.SetNumUninitialized(DHProto::HeaderSize + Pcm.Num() * sizeof(int16));
	uint8* P = Buf.GetData();
	FMemory::Memcpy(P, DHProto::Magic, 4);
	P[4] = DHProto::MicAudio;
	P[5] = 0;
	DHProto::WriteLE<uint16>(P + 6, 0);
	DHProto::WriteLE<uint32>(P + 8, ++Seq);
	DHProto::WriteLE<uint64>(P + 12, (uint64)(FDateTime::UtcNow() - FDateTime(1970, 1, 1)).GetTotalMilliseconds());
	FMemory::Memcpy(P + 20, SessionBytes, 16);
	FMemory::Memcpy(P + 36, Pcm.GetData(), Pcm.Num() * sizeof(int16));
	BytesOut += Buf.Num();
	Socket->Send(Buf.GetData(), Buf.Num(), true);
}

EDHInteractionState UDHBackendSubsystem::ParseState(const FString& S)
{
	if (S == TEXT("idle")) return EDHInteractionState::Idle;
	if (S == TEXT("listening")) return EDHInteractionState::Listening;
	if (S == TEXT("processing")) return EDHInteractionState::Processing;
	if (S == TEXT("thinking")) return EDHInteractionState::Thinking;
	if (S == TEXT("speaking")) return EDHInteractionState::Speaking;
	if (S == TEXT("interrupted")) return EDHInteractionState::Interrupted;
	return EDHInteractionState::Idle;
}

void UDHBackendSubsystem::SetState(EDHInteractionState NewState, const FString& Reason)
{
	if (NewState == State) return;
	State = NewState;
	OnStateChanged.Broadcast(State, Reason);
}

void UDHBackendSubsystem::HandleText(const FString& Msg)
{
	BytesIn += Msg.Len();
	LastHeard = FPlatformTime::Seconds();
	TSharedPtr<FJsonObject> Env;
	if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Msg), Env) || !Env) return;
	const FString Type = Env->GetStringField(TEXT("type"));
	const TSharedPtr<FJsonObject>* DataPtr = nullptr;
	if (!Env->TryGetObjectField(TEXT("data"), DataPtr)) return;
	const FJsonObject& D = **DataPtr;

	if (Type == TEXT("session_ready"))
	{
		FString Sid;
		if (D.TryGetStringField(TEXT("session_id"), Sid) && DHProto::UuidToBytes(Sid, SessionBytes))
		{
			SessionId = Sid;
		}
		UE_LOG(LogDHBackend, Log, TEXT("session ready %s"), *SessionId);
	}
	else if (Type == TEXT("state"))
	{
		const FString S = D.GetStringField(TEXT("state"));
		FString Reason;
		D.TryGetStringField(TEXT("reason"), Reason);
		if (S == TEXT("interrupted"))
		{
			TArray<int32> Ids;
			const TArray<TSharedPtr<FJsonValue>>* Arr = nullptr;
			if (D.TryGetArrayField(TEXT("stop_stream_ids"), Arr))
			{
				for (const TSharedPtr<FJsonValue>& V : *Arr) Ids.Add((int32)V->AsNumber());
			}
			OnStopStreams.Broadcast(Ids);
		}
		SetState(ParseState(S), Reason);
	}
	else if (Type == TEXT("transcript_partial") || Type == TEXT("transcript_final"))
	{
		OnTranscript.Broadcast(D.GetStringField(TEXT("text")), Type == TEXT("transcript_final"));
	}
	else if (Type == TEXT("llm_token"))
	{
		OnSubtitle.Broadcast(D.GetStringField(TEXT("text_so_far")));
	}
	else if (Type == TEXT("tts_start"))
	{
		OnTtsStart.Broadcast((int32)D.GetNumberField(TEXT("stream_id")), (int32)D.GetNumberField(TEXT("sample_rate")),
			D.GetStringField(TEXT("text")), (float)D.GetNumberField(TEXT("duration_s")));
	}
	else if (Type == TEXT("face_curves"))
	{
		TSharedRef<FDHCurveTrack> Track = MakeShared<FDHCurveTrack>();
		Track->Fps = (float)D.GetNumberField(TEXT("fps"));
		for (const TSharedPtr<FJsonValue>& N : D.GetArrayField(TEXT("names"))) Track->Names.Add(FName(*N->AsString()));
		const TArray<TSharedPtr<FJsonValue>>& Frames = D.GetArrayField(TEXT("frames"));
		Track->Values.Reserve(Frames.Num() * Track->Names.Num());
		for (const TSharedPtr<FJsonValue>& F : Frames)
		{
			for (const TSharedPtr<FJsonValue>& V : F->AsArray()) Track->Values.Add((float)V->AsNumber());
		}
		OnFaceCurves.Broadcast((int32)D.GetNumberField(TEXT("stream_id")), Track);
	}
	else if (Type == TEXT("expression"))
	{
		OnExpression.Broadcast(FName(*D.GetStringField(TEXT("name"))), (float)D.GetNumberField(TEXT("intensity")),
			(float)D.GetNumberField(TEXT("blend_s")));
	}
	else if (Type == TEXT("body_command"))
	{
		FString ParamsJson;
		TSharedRef<TJsonWriter<>> W = TJsonWriterFactory<>::Create(&ParamsJson);
		FJsonSerializer::Serialize(DataPtr->ToSharedRef(), W);
		FString Name;
		D.TryGetStringField(TEXT("name"), Name);
		OnBodyCommand.Broadcast(FName(*D.GetStringField(TEXT("action"))), FName(*Name), ParamsJson);
	}
	else if (Type == TEXT("error"))
	{
		FString Code, Message;
		D.TryGetStringField(TEXT("code"), Code);
		D.TryGetStringField(TEXT("message"), Message);
		UE_LOG(LogDHBackend, Warning, TEXT("backend error %s: %s"), *Code, *Message);
		OnError.Broadcast(Code, Message);
	}
	else if (Type == TEXT("heartbeat_ack"))
	{
		double ClientTs = 0;
		if (D.TryGetNumberField(TEXT("client_ts"), ClientTs) && ClientTs > 0)
		{
			LastRttMs = (FDateTime::UtcNow() - FDateTime(1970, 1, 1)).GetTotalMilliseconds() - ClientTs;
		}
	}
}

void UDHBackendSubsystem::HandleBinary(const uint8* Data, int32 Size)
{
	BytesIn += Size;
	LastHeard = FPlatformTime::Seconds();
	if (Size < DHProto::HeaderSize || FMemory::Memcmp(Data, DHProto::Magic, 4) != 0) return;
	const uint8 Kind = Data[4];
	const bool bLast = (Data[5] & 1) != 0;
	const int32 StreamId = DHProto::ReadLE<uint16>(Data + 6);
	if (Kind == DHProto::TtsAudio)
	{
		const int32 N = (Size - DHProto::HeaderSize) / (int32)sizeof(int16);
		OnTtsAudio.Broadcast(StreamId, TArrayView<const int16>((const int16*)(Data + DHProto::HeaderSize), N), bLast);
	}
}
