// Headless MetaHuman package import (see .cpp).
#pragma once

#include "Commandlets/Commandlet.h"
#include "DHImportMetaHumanCommandlet.generated.h"

UCLASS()
class UDHImportMetaHumanCommandlet : public UCommandlet
{
	GENERATED_BODY()
public:
	UDHImportMetaHumanCommandlet() { IsClient = false; IsEditor = true; LogToConsole = true; }
	virtual int32 Main(const FString& Params) override;
};
