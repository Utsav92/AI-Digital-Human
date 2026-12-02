// Minimal Live Link source publishing one Basic-role subject with float properties.
#pragma once

#include "CoreMinimal.h"
#include "ILiveLinkSource.h"

class ILiveLinkClient;

class FDHLiveLinkSource : public ILiveLinkSource
{
public:
	explicit FDHLiveLinkSource(FName InSubject) : Subject(InSubject) {}

	virtual void ReceiveClient(ILiveLinkClient* InClient, FGuid InSourceGuid) override { Client = InClient; SourceGuid = InSourceGuid; bStaticSent = false; }
	virtual bool IsSourceStillValid() const override { return Client != nullptr; }
	virtual bool RequestSourceShutdown() override { Client = nullptr; return true; }
	virtual FText GetSourceType() const override { return NSLOCTEXT("DH", "SrcType", "Digital Human"); }
	virtual FText GetSourceMachineName() const override { return NSLOCTEXT("DH", "SrcMachine", "local"); }
	virtual FText GetSourceStatus() const override { return NSLOCTEXT("DH", "SrcStatus", "Active"); }

	/** Names must stay stable after the first push (static data is sent once). */
	void Push(const TArray<FName>& Names, const TArray<float>& Values, double WorldTime);

	FGuid GetGuid() const { return SourceGuid; }

private:
	ILiveLinkClient* Client = nullptr;
	FGuid SourceGuid;
	FName Subject;
	bool bStaticSent = false;
};
