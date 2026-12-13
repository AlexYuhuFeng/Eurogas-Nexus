import { useTranslation } from "react-i18next";
import { useWorkspaceApi, type WorkspaceApiState } from "@/app/hooks/apiSlices";
import type { AppController } from "@/app/hooks/useAppController";
import { usePortfolioDecisionModel } from "@/app/model/usePortfolioDecisionModel";
import { useGlossaryExplorer } from "@/app/hooks/useGlossaryExplorer";
import { useSourceCenterController } from "@/app/hooks/useSourceCenterController";
import { glossaryMapPlace, isEntityTerm } from "@/app/model/glossaryEntry";
import type { WorkspacePageId } from "@/workspaceNavigation";

/** Pages that show the resource pool's optimised result (Position, Deals, Review). */
const POOL_RESULT_PAGES: ReadonlySet<WorkspacePageId> = new Set(["contracts", "scenario", "review"]);

/**
 * What a workspace receives: the root controller's parts, the store without its per-tick keys,
 * and the models that read that wider store (portfolio, glossary, source centre).
 *
 * These models used to be built in the root controller from the whole store, so every read the
 * workspaces make re-rendered the shell. They are built here, at the workspace boundary
 * (`WorkspaceRenderer`), which is the one component that subscribes to the wider store.
 */
export type WorkspaceController = Omit<AppController, "api"> & {
  api: WorkspaceApiState;
  portfolio: ReturnType<typeof usePortfolioDecisionModel>;
  glossary: ReturnType<typeof useGlossaryExplorer>;
  sources: ReturnType<typeof useSourceCenterController>;
};

export function useWorkspaceController(controller: AppController): WorkspaceController {
  const { t, i18n } = useTranslation();
  const api = useWorkspaceApi();
  const { navigation, traderContext: trader, selection, contractEditor } = controller;

  const portfolio = usePortfolioDecisionModel({
    api,
    contract: contractEditor.contract,
    gasDay: trader.gasDay,
    deliveryProduct: trader.deliveryProduct,
    hubId: trader.hubId,
    selectedResourceId: selection.resourceId,
    selectedRouteId: selection.routeId,
    t,
    autoOptimize: POOL_RESULT_PAGES.has(navigation.activeWorkspace),
  });
  const glossary = useGlossaryExplorer({
    glossaryTerms: api.glossaryTerms,
    fetchGlossaryContext: api.fetchGlossaryContext,
    language: i18n.language,
    active: navigation.activeWorkspace === "glossary",
    locationRevision: navigation.locationRevision,
    // Only an entry that names an object (a hub, a venue, a point) reads figures.
    needsContext: (term) => isEntityTerm(term, glossaryMapPlace(term, api.nodes)),
  });
  const sources = useSourceCenterController({
    sources: api.sources,
    credentialProviders: api.credentialProviders,
    sourcePostureCategories: api.endpointMeta.sources?.source_posture_summary?.categories,
    saveProviderCredential: api.saveProviderCredential,
    testProviderConnection: api.testProviderConnection,
    credentialConnection: api.credentialConnection,
    // The Source Center's own read state: the batch's failure record for the sources endpoint,
    // whether a pass has committed this session, and the bounded retry's bookkeeping. The surface
    // renders a count only for a committed reading.
    registryRead: {
      loading: api.workspaceLoading,
      committedPasses: api.workspaceLoadsCommitted,
      error: api.endpointErrors.sources,
      errorCode: api.endpointErrorCodes.sources,
      retryBusy: api.endpointRetryBusy,
      retryAttempts: api.endpointRetryAttempts,
      retryLastAttemptAtUtc: api.endpointRetryLastAttemptAtUtc,
    },
    retryFailedWorkspaceEndpoints: api.retryFailedWorkspaceEndpoints,
    language: i18n.language,
    t,
  });

  return { ...controller, api, portfolio, glossary, sources };
}
