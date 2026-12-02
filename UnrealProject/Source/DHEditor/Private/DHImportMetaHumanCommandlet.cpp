// WARNING: do not use for real imports. Run headless, the engine importer re-saves every asset to
// remap paths and that STRIPPED all material node graphs (flat grey skin, black eyes).
// Use scripts/ue/install_metahuman.sh instead. Kept only to reproduce the problem.
//
// Headless MetaHuman package import:
//   UnrealEditor-Cmd DigitalHuman.uproject -run=DHImportMetaHuman -Package=/path/to/vampire.mhpkg [-Force]
// Uses the engine's own importer (UMetaHumanAssetManager::ImportArchive), the same code path as
// dragging a .mhpkg into the Content Browser, and ticks its queue until the import finishes.
#include "DHImportMetaHumanCommandlet.h"
#include "Containers/Ticker.h"
#include "HAL/PlatformProcess.h"
#include "MetaHumanAssetReport.h"
#include "Misc/Paths.h"
#include "Modules/ModuleManager.h"
#include "ProjectUtilities/MetaHumanAssetManager.h"
#include "Tickable.h"
#include "TickableEditorObject.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, DHEditor);

DEFINE_LOG_CATEGORY_STATIC(LogDHImport, Log, All);

int32 UDHImportMetaHumanCommandlet::Main(const FString& Params)
{
	FString Package;
	if (!FParse::Value(*Params, TEXT("Package="), Package) || !FPaths::FileExists(Package))
	{
		UE_LOG(LogDHImport, Error, TEXT("pass -Package=<existing .mhpkg>, got '%s'"), *Package);
		return 1;
	}
	FMetaHumanImportOptions Options;
	Options.bVerbose = true;
	Options.bForceUpdate = FParse::Param(*Params, TEXT("Force"));
	UMetaHumanAssetReport* Report = NewObject<UMetaHumanAssetReport>();
	Report->AddToRoot();

	UE_LOG(LogDHImport, Display, TEXT("importing %s"), *Package);
	const double T0 = FPlatformTime::Seconds();
	TFuture<bool> Done = UMetaHumanAssetManager::ImportArchive(Package, Options, Report);
	double Last = FPlatformTime::Seconds();
	while (!Done.IsReady())
	{
		const double Now = FPlatformTime::Seconds();
		const float Dt = (float)(Now - Last);
		Last = Now;
		FTSTicker::GetCoreTicker().Tick(Dt);
		FTickableGameObject::TickObjects(nullptr, LEVELTICK_All, false, Dt);
		FTickableEditorObject::TickObjects(Dt); // the MetaHuman import queue is an editor tickable
		FPlatformProcess::Sleep(0.01f);
		if (Now - T0 > 1800.0)
		{
			UE_LOG(LogDHImport, Error, TEXT("timed out after 30 min"));
			return 2;
		}
	}
	const bool bOk = Done.Get();
	UE_LOG(LogDHImport, Display, TEXT("DH_IMPORT %s in %.1f s"), bOk ? TEXT("OK") : TEXT("FAILED"), FPlatformTime::Seconds() - T0);
	UE_LOG(LogDHImport, Display, TEXT("report:\n%s"), *Report->GenerateRawReport());
	Report->RemoveFromRoot();
	return bOk ? 0 : 3;
}
