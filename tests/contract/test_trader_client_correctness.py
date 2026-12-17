"""Trader-facing client correctness and UX boundary contracts."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tests.support.web_sources import read_store_source

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "clients" / "web" / "src"
APPLICATION_FILES = [
    WEB / "App.tsx",
    *sorted((WEB / "app" / "hooks").glob("*.ts")),
    *sorted((WEB / "app" / "model").glob("*.ts")),
    *sorted((WEB / "app" / "shell").glob("*.tsx")),
    *sorted((WEB / "app" / "workspaces").glob("*.tsx")),
]


def _read(path: Path) -> str:
    text = path.read_text(encoding="utf-8-sig")
    if path == WEB / "api" / "client.ts":
        # The client, its route-group modules (deskApi.ts, marketApi.ts, ...) and its DTO types.
        siblings = [p for p in sorted((WEB / "api").glob("*.ts")) if p.name != "client.ts"]
        type_files = sorted((WEB / "api" / "types").glob("*.ts"))
        return "\n".join(
            [text, *(p.read_text(encoding="utf-8-sig") for p in [*siblings, *type_files])]
        )
    if path == WEB / "styles" / "app.css":
        css_files = sorted((WEB / "styles" / "app").glob("*.css"))
        return "\n".join([text, *(p.read_text(encoding="utf-8-sig") for p in css_files)])
    if path == WEB / "components" / "GasNetworkMap.tsx":
        scene_files = sorted((WEB / "components" / "mapScene").glob("*.ts"))
        return "\n".join([text, *(p.read_text(encoding="utf-8-sig") for p in scene_files)])
    return text


def _read_application() -> str:
    return "\n".join(_read(path) for path in APPLICATION_FILES)


def test_market_prices_consume_backend_normalized_market_view() -> None:
    market_terminal = _read(WEB / "components" / "MarketTerminal.tsx")
    store = read_store_source()
    app = _read_application()

    # the client-side re-implementation of FX/tenor/hub normalization is gone
    assert not (WEB / "app" / "marketPriceNormalization.ts").exists()

    # the store consumes the backend-normalized view and backend spreads
    assert '["normalizedMarkets", api.normalizedMarketObservations]' in store
    assert '["marketSpreads", api.marketSpreads]' in store
    # Architecture V2 Wave 5: the periodic market lane reads the market-context
    # projection, which composes the same normalized view and spreads through the
    # same bounded loader instead of joining the low-level endpoints in the browser.
    # The read carries the query its pass was bound to - the published trading context - so
    # the payload declares the gas day, product and hub the caller selected instead of the
    # context the backend would derive from its own clock, and every retry attempt of that
    # pass asks the same question (authenticated HMI audit, 20 September).
    assert "const query = projectionRequestContext(get().tradingContext);" in store
    assert "api.marketContext(query, loaderOptions)" in store

    # the shadow-run presentation left with the Strategies page (CP-00)
    assert not (WEB / "app" / "model" / "shadowRunPresentation.ts").exists()

    # market terminal consumes backend hub/tenor and backend-owned spreads
    assert "row.tenor" in market_terminal
    assert "row.hub" in market_terminal
    assert "spreadToTtfFor" in market_terminal
    assert "latest.price - ttfLatest.price" not in market_terminal

    # no client-side FX conversion graph anywhere in the web client
    client_sources = "\n".join(_read(path) for path in sorted(WEB.rglob("*.ts*")))
    assert "buildLatestCurrencyGraph" not in client_sources
    assert "1 / rate" not in client_sources

    assert "api.normalizedMarkets.filter(" in app
    # FX rates are the store's (server-held) rates; the board reads them by selector and never
    # derives one. (They were read by the cockpit and passed down before the board owned its
    # subscriptions.)
    assert "state.fxRates" in market_terminal
    assert "useApiStore((state) => state.fxRates)" in market_terminal


def test_review_workspace_records_persisted_decisions_with_the_identity_as_actor() -> None:
    review_workspace = _read(WEB / "components" / "ReviewWorkspace.tsx")
    client = _read(WEB / "api" / "client.ts")
    store = read_store_source()

    assert "reviewDecisions: (params" in client
    assert 'get<ReviewDecisionDTO[]>("/review/decisions"' in client
    assert "recordReviewDecision: (body" in client
    assert 'post<ReviewDecisionDTO>("/review/decisions"' in client
    assert "reviewDecisions" in store
    assert "recordReviewDecision: async" in store
    # W0-03 C13: the platform records the authenticated identity as the actor, so this page
    # holds no actor at all - neither typed here nor persisted in the browser. The old pin
    # asserted a page-memory actor field; the stronger fact is that no actor is claimed.
    assert 'useState("operator")' not in review_workspace
    assert "setActor" not in review_workspace
    assert "review.actor_authenticated" in review_workspace
    assert "localStorage" not in review_workspace
    decision_workspace = _read(WEB / "components" / "DecisionWorkspace.tsx")
    assert "onRecordDecision={api.recordReviewDecision}" in decision_workspace
    assert "review.decision_recorder" in review_workspace
    assert "review.decision_history" in review_workspace


def test_runtime_workspace_shows_pipeline_health_and_stream_mode() -> None:
    runtime_workspace = _read(WEB / "components" / "RuntimeWorkspace.tsx")
    css = _read(WEB / "styles" / "app.css")
    # The stream mode is shown in the top bar's data-status panel.
    topbar = _read(WEB / "components" / "WorkspaceTopBar.tsx") + _read(
        WEB / "components" / "TopBarStatus.tsx"
    )
    shell = _read(WEB / "app" / "shell" / "AppShell.tsx")
    renderer = _read(WEB / "app" / "workspaces" / "WorkspaceRenderer.tsx")
    client = _read(WEB / "api" / "client.ts")
    store = read_store_source()
    en = json.loads(_read(WEB / "i18n" / "en.json"))
    zh = json.loads(_read(WEB / "i18n" / "zh.json"))

    assert 'get<PipelineHealthDTO>("/runtime/pipeline-health"' in client
    assert "loadWorkspaceEndpoint(api.pipelineHealth" in store
    assert "pipelineHealth" in runtime_workspace
    assert "quote_freshness" in runtime_workspace
    assert "consecutive_failures" in runtime_workspace
    assert "streamingActive" in topbar
    assert "stream.live" in topbar
    assert "streamingActive={api.streamingActive}" in shell
    assert "SourceSystemDTO" in runtime_workspace
    assert "sources: SourceSystemDTO[]" in runtime_workspace
    assert "streamingActive: boolean" in runtime_workspace
    assert "endpointErrors: Record<string, string>" in runtime_workspace
    assert "sources={api.sources}" in renderer
    assert "streamingActive={api.streamingActive}" in renderer
    assert "endpointErrors={api.endpointErrors}" in renderer
    assert 'onOpenSources={() => navigation.openWorkspace("sources")}' in renderer
    assert "releaseReadinessRows" in runtime_workspace
    assert 'sources.length === 0 || connectorGroups.connected.length === 0' in runtime_workspace
    assert 'endpointFailureCount > 0 || sourceAttentionCount > 0' in runtime_workspace
    assert "runtime-release-readiness" in runtime_workspace
    assert "runtime-readiness-row" in runtime_workspace
    assert "runtime-readiness-state" in runtime_workspace
    assert "runtime-commercial-sources" in runtime_workspace
    assert "commercialSourceRows" in runtime_workspace
    assert "commercialSourceRows.length === 0" in runtime_workspace
    assert "credentialBlockers" in runtime_workspace
    assert "certificationBlockers" in runtime_workspace
    assert 'key: "external_security_acceptance"' in runtime_workspace
    assert 'key: "no_execution_boundary"' in runtime_workspace
    assert 'streamingActive ? t("stream.live") : t("stream.polling_fallback")' in runtime_workspace
    assert (
        'const RUNTIME_VIEWS: RuntimeViewId[] = ["delivery", "readiness", "governance", "support"]'
        in runtime_workspace
    )
    assert 'useUrlView<RuntimeViewId>("runtime", "delivery")' in runtime_workspace
    assert 'role="tablist"' in runtime_workspace
    assert 'id="runtime-active-panel"' in runtime_workspace
    assert 'activeView === "readiness"' in runtime_workspace
    assert 'activeView === "delivery"' in runtime_workspace
    assert 'activeView === "governance"' in runtime_workspace
    assert "onOpenSources" in runtime_workspace
    assert ".runtime-release-readiness" in css
    assert ".runtime-readiness-row" in css
    assert ".runtime-readiness-state.blocked" in css
    assert ".runtime-commercial-sources" in css
    assert ".runtime-view-tabs" in css
    assert ".runtime-operations-strip" in css
    assert en["runtime.release_readiness"] == "Commercial release readiness"
    assert en["runtime.release_blockers"] == "Release blockers"
    assert en["runtime.security_acceptance"] == "Security acceptance"
    assert en["runtime.security_acceptance_detail"].startswith("External security acceptance")
    assert en["runtime.view.readiness"] == "Release checks"
    assert en["runtime.open_source_center"] == "Resolve in Data Sources"
    assert en["runtime.refresh_pipeline_health"] == "Refresh pipeline health"
    assert zh["runtime.release_readiness"] == "\u5546\u4e1a\u53d1\u5e03\u5c31\u7eea"
    assert zh["runtime.release_blockers"] == "\u53d1\u5e03\u963b\u65ad\u9879"
    assert zh["runtime.security_acceptance"] == "\u5b89\u5168\u9a8c\u6536"


def test_source_center_shows_certification_gate_status() -> None:
    client = _read(WEB / "api" / "client.ts")
    source_center = _read(WEB / "components" / "SourceCenter.tsx")
    derived = _read(WEB / "app" / "workspaceDerivedData.ts")

    assert "certification_stage" in client
    assert "certification_allows_live" in client
    assert "source-cert" in source_center
    assert "certification_stage" in source_center
    assert 'sources.action.certify' in derived
    assert 'operational_status === "active_uncertified"' in derived


def test_source_center_mounts_task_specific_operating_views() -> None:
    source_center = _read(WEB / "components" / "SourceCenter.tsx")
    css = _read(WEB / "styles" / "app.css")
    en = json.loads(_read(WEB / "i18n" / "en.json"))
    zh = json.loads(_read(WEB / "i18n" / "zh.json"))

    assert (
        'const SOURCE_VIEWS: SourceViewId[] = '
        '["attention", "catalog", "access", "infrastructure"]'
        in source_center
    )
    assert 'useUrlView<SourceViewId>("sources", "attention")' in source_center
    assert "attentionSources" in source_center
    assert "accessSources" in source_center
    assert "displayedSources" in source_center
    assert 'role="tablist"' in source_center
    assert 'activeView !== "infrastructure"' in source_center
    assert 'activeView === "access"' in source_center
    assert 'activeView === "infrastructure"' in source_center
    assert "source-open-access" in source_center
    assert ".source-view-tabs" in css
    assert ".source-readiness-strip" in css
    assert ".source-view-access .source-credential-panel" in css
    assert en["sources.view.attention"] == "Connectors"
    assert en["sources.view.access"] == "Access & certification"
    assert zh["sources.view.attention"] == "连接器"
    assert zh["sources.view.access"] == "接入与认证"


def test_frontend_runtime_business_data_is_api_owned() -> None:
    app = _read_application()
    store = read_store_source()
    network = _read(WEB / "components" / "NetworkWorkspace.tsx")

    # Business data is read from the API store, never held or invented by the client. The
    # application layer reads it through the two sliced hooks (shell slice, workspace slice);
    # an unselected whole-store subscription would put every live tick back on the root.
    assert "useShellApi()" in app
    assert "useWorkspaceApi()" in app
    assert "useApiStore()" not in app
    assert "resourcePoolOptions?.sale_options ?? []" in app
    assert "resourcePoolOptions?.portfolio_resources ?? []" in app
    trading_context = _read(WEB / "app" / "tradingContext.ts")
    assert "api.normalizedMarkets.filter(" in app
    assert "marketMatchesTradingContext" in trading_context
    assert "saleOptions = [" not in app
    assert "portfolioResources = [" not in app
    assert "marketObservations = [" not in app
    assert "fetchWorkspace" in store
    # The Network page reads the book view's relevance from the API (design basis 2, J.5).
    assert "book_relevance" in network
    assert not list(WEB.rglob("*fixture*.json"))
    assert not list(WEB.rglob("*mock*.json"))


def test_topbar_controls_and_source_credentials_have_accessible_names() -> None:
    topbar = _read(WEB / "components" / "WorkspaceTopBar.tsx")
    source_center = _read(WEB / "components" / "SourceCenter.tsx")
    settings = _read(WEB / "components" / "SettingsCenter.tsx")
    sign_in = _read(WEB / "components" / "SignInScreen.tsx")

    # The shell's global region owns context filters and runtime/data status, not
    # preferences (UI constitution §9/§13), so the language and appearance
    # controls live in the settings workspace - and on the sign-in screen, which
    # has to be readable before an identity exists (§21). Wherever they appear
    # they keep an accessible name.
    assert 'aria-label={t("settings.language")}' not in topbar
    assert 'aria-label={t("settings.appearance")}' not in topbar
    # The settings page labels both controls with a wrapping <label> (the personal
    # preferences panel); the sign-in screen has room only for an accessible name.
    panels = _read(WEB / "components" / "PreferencesPanels.tsx")
    assert "<PersonalPreferencesPanel" in settings
    assert 'language: "settings.language"' in panels
    assert 'theme: "settings.appearance"' in panels
    assert '<label key={key} className="settings-preference-row">' in panels
    assert 'aria-label={t("settings.language")}' in sign_in

    # The controls the header keeps are named; the trading context lives in the pages.
    assert 'label={t("topbar.primary_navigation")}' in topbar
    controls = _read(WEB / "components" / "TradingContextControls.tsx")
    assert 'aria-label={t("context.title")}' in controls

    assert 'aria-label={t("panel.credentials")}' in source_center
    assert 'aria-label={t("credentials.api_key")}' in source_center


def test_settings_distinguish_public_sources_from_missing_credentials() -> None:
    """A public source is never counted as a missing credential.

    Settings no longer counts credentials at all (#26: one place manages supplier
    credentials); the per-source wording ("not required") lives in Data Sources.
    """

    settings = _read(WEB / "components" / "SettingsCenter.tsx")
    sources = _read(WEB / "components" / "SourceCenter.tsx")

    assert "missingCredentials" not in settings
    assert 't("settings.service_access_moved")' in settings
    assert 't("credentials.not_required")' in sources


def test_visible_literal_translation_keys_exist_in_both_locales() -> None:
    component_text = "\n".join(_read(path) for path in WEB.rglob("*.tsx"))
    literal_keys = {
        match
        for match in re.findall(r'\bt\(["\']([^"\']+)["\']\)', component_text)
        if "${" not in match
    }
    for locale in ["en", "zh"]:
        translations = json.loads(_read(WEB / "i18n" / f"{locale}.json"))
        assert literal_keys <= translations.keys()
        assert not {
            key: value
            for key, value in translations.items()
            if isinstance(value, str) and ("?" in value or "\ufffd" in value)
        }


def test_network_geometry_does_not_overstate_route_corridor_coverage() -> None:
    api_client = _read(WEB / "api" / "client.ts")
    derived = _read(WEB / "app" / "workspaceDerivedData.ts")
    network_workspace = _read(WEB / "components" / "NetworkWorkspace.tsx")
    map_component = _read(WEB / "components" / "GasNetworkMap.tsx")
    map_labels = _read(WEB / "app" / "mapLabels.ts")
    line_model = _read(WEB / "app" / "networkMapLines.ts")
    resource_pool_paths = _read(WEB / "app" / "resourcePoolMapPaths.ts")

    # The initial topology read must include persisted VTPs and route endpoints,
    # which currently sit beyond the API's historical 500-row default.
    assert 'const REFERENCE_NETWORK_READ_LIMIT = "2000"' in api_client
    assert api_client.count("limit: REFERENCE_NETWORK_READ_LIMIT") >= 5

    # Verification gate stays strict and is the only path into the solid layer.
    assert '"corridors_only"' in derived
    assert 'edge.source_system === "route_candidate"' in derived
    assert 'metadata.materialization === "route_candidate_edge"' in derived
    assert 'metadata.verification_status !== "verified"' in derived
    assert "VERIFIED_GEOMETRY_AUTHORITIES" in derived
    assert "geometry_coordinates" in derived
    assert "verifiedEdgeGeometryCoordinates(edge)" in line_model
    assert 'displayKind: "verified_pipeline"' in line_model
    assert 'displayKind: "indicative_route"' in line_model
    assert "verifiedCoordinates" in line_model
    assert "isRouteCandidateEdge" in line_model
    assert "metadata.route_id && metadata.route_geometry_state" not in line_model
    assert "buildSchematicRouteCoordinates" in line_model
    assert "routeLegSequence" in line_model

    # The resource-path overlay must use the same verified gate as the map.
    assert "verifiedEdgeGeometryCoordinates(edge)" in resource_pool_paths
    assert (
        "routeEdges.some((edge) => verifiedEdgeGeometryCoordinates(edge) !== null)"
        in resource_pool_paths
    )
    assert '"LOCAL_MARKET_DISPOSITION"' in resource_pool_paths
    assert '"not_applicable_local_disposition"' in resource_pool_paths
    assert 'path.routeTopologyKind === "NETWORK_ROUTE"' in resource_pool_paths
    assert "edge.from_node_id === edge.to_node_id" in line_model

    # Unverified evidence must be rendered, but explicitly as schematic/indicative.
    assert "buildVisibleMapNetworkLines" in line_model
    assert "buildSyntheticSelectedRouteLine" in line_model
    assert '"schematic_endpoint_segment"' in line_model
    # A trading point is a market area: zone-membership links are never drawn, and an
    # unsurveyed connection is one straight segment per pair (no fan of offset arcs).
    assert "isZoneMembershipEdge(edge, from, to)" in line_model
    assert "collapseSchematicPairs(" in line_model
    assert "straightSegment(from, to)" in line_model
    assert 't("map.indicative_route_warning")' in map_component
    assert 'geometry_classification: "indicative_schematic_corridor"' in map_component
    assert 'geometry_verification: "unverified"' in map_component
    assert 'id: "verified-pipeline-lines"' in map_component
    assert 'id: "indicative-route-lines"' in map_component

    # The map must not be empty when backend route evidence exists.
    assert (
        "buildVisibleMapNetworkLines({ nodes, edges, activeLayers, searchTerm, highlightedRoute })"
        in map_component
    )
    assert "visibleLines.map((line)" in map_component
    assert "routeDrawingSuppressed" not in map_component
    assert "route_geometry_suppressed_body" not in map_component
    assert "fallback-flow endpoint-link" not in map_component
    assert "fallback-flow-path endpoint-link" not in map_component
    assert 't("map.route_corridors_only")' in network_workspace
    assert 't("map.visual_legend")' in network_workspace
    # The key names only the lines drawn: a dashed connection has no surveyed route.
    # The line rows live in app/mapLineKey.ts (one module for both views); the workspace
    # renders them, counting only the connections and indicative routes it actually draws.
    line_key = _read(WEB / "app" / "mapLineKey.ts")
    assert 'labelKey: "map.key.connection"' in line_key
    assert 'swatch: "link"' in line_key
    assert 'labelKey: "map.indicative_route_lines"' in line_key
    assert 'swatch: "indicative"' in line_key
    assert "if (input.connections > 0)" in line_key
    assert "if (input.indicativeRoutes > 0)" in line_key
    assert "lineKeyRows(" in network_workspace
    assert "data-line-key={row.id}" in network_workspace
    assert 'line.displayKind === "network_link"' in network_workspace
    assert 'line.displayKind === "indicative_route"' in network_workspace
    assert 't("map.suppressed_route_lines")' not in network_workspace
    assert "unmatchedRouteLegsWarning" in resource_pool_paths
    assert 't("map.unmatched_route_legs_warning", { count })' in resource_pool_paths
    assert 't("map.source_derived_leg_sequence_warning")' in resource_pool_paths
    # The network surface is composed by the market primary rather than mounted by the
    # shell (conflicting register C9): the Desk page shows the task's kept page.
    assert "<KeptSlot id={DESK_NETWORK_KEPT} />" in _read(WEB / "components" / "MarketCockpit.tsx")
    assert "<NetworkWorkspace" in _read(WEB / "components" / "DeskNetworkTask.tsx")
    assert "MAJOR_HUB_PRIORITY" in map_component
    # Names are one decluttered MapLibre symbol layer built by app/mapLabels.ts, not HTML
    # markers: only the nodes the active layers draw are named, a name that would overlap
    # another is dropped, and a zone-only node is never given a price.
    assert "const labels = mapLabels({" in map_component
    assert "nodes: filteredNodes" in map_component
    assert 'id: "map-labels"' in map_component
    assert 'type: "symbol"' in map_component
    assert '"text-allow-overlap": false' in map_component
    assert "export function mapLabels" in map_labels
    assert "export function labelFeatures" in map_labels
    assert "isZoneOnly(node)" in map_labels
    assert "never priced" in map_labels
    assert "cluster: true" in map_component
    assert 'id: "node-clusters"' in map_component


def test_app_no_longer_owns_duplicate_workspace_menu() -> None:
    app = _read_application()
    topbar = _read(WEB / "components" / "WorkspaceTopBar.tsx")

    assert "workspaceMenuOpen" not in app
    assert "const WORKSPACE_PAGES" not in app
    assert 'from "@/workspaceNavigation"' in app
    assert "groupedMenuOpen" not in topbar
    assert "workspace-primary-tabs" in topbar
    assert "[legacyProp: string]" not in topbar


def test_source_credentials_follow_selected_public_source() -> None:
    app = _read_application()

    assert "credentialProviderIdForSource(selectedSource, credentialProviders)" in app
    assert "provider.provider_id.toLocaleLowerCase() === sourceSystem" in app
    assert 'useState("")' in app


def test_network_workspace_is_extracted_from_app_shell() -> None:
    app = _read_application()
    market_cockpit = _read(WEB / "components" / "MarketCockpit.tsx")
    network_task = _read(WEB / "components" / "DeskNetworkTask.tsx")
    renderer = _read(WEB / "app" / "workspaces" / "WorkspaceRenderer.tsx")
    network_workspace = _read(WEB / "components" / "NetworkWorkspace.tsx")

    # The shell mounts no page of its own: the map-first network route is composed by the
    # market primary, which is one step further than extracting the component (C9). The task
    # is kept alive across pages (app/data/keepAlive.tsx): the workspace renderer renders it
    # once, the Desk page's slot shows it.
    assert "<NetworkWorkspace" not in app
    assert "<NetworkWorkspace" in network_task
    assert "<KeptSlot id={DESK_NETWORK_KEPT} />" in market_cockpit
    assert "<Kept id={DESK_NETWORK_KEPT}>" in renderer
    assert "<Kept" not in _read(WEB / "app" / "shell" / "AppShell.tsx")
    assert "scenario-rail" not in app
    assert "decision-rail" not in app
    # The rails left the Network page with the optimiser pages (design basis 2, CP-21).
    assert "scenario-rail" not in network_workspace
    assert "decision-rail" not in network_workspace
    assert len(_read(WEB / "App.tsx").splitlines()) <= 20


def test_secondary_workspaces_are_extracted_from_app_shell() -> None:
    app = _read_application()

    for component in [
        "ReviewWorkspace",
        "MarketPositioningWorkspace",
        "RuntimeWorkspace",
        "ManualWorkspace",
    ]:
        assert (WEB / "components" / f"{component}.tsx").is_file()
    portfolio_workspace = _read(WEB / "components" / "PortfolioWorkspace.tsx")
    decision_workspace = _read(WEB / "components" / "DecisionWorkspace.tsx")
    assert "<ReviewWorkspace" in decision_workspace
    # Scenario left with CP-00 (design basis 2, I.1).
    assert not (WEB / "components" / "ScenarioWorkspace.tsx").exists()
    assert "<MarketPositioningWorkspace" in portfolio_workspace
    assert "<RuntimeWorkspace" in app
    assert "<ManualWorkspace" in app

    for page_class in [
        "scenario-page",
        "review-page",
        "orders-page",
        "runtime-page",
        "manual-page",
    ]:
        assert page_class not in app


def test_client_backend_url_is_runtime_configurable_and_safe() -> None:
    api_client = _read(WEB / "api" / "client.ts")
    settings = _read(WEB / "components" / "SettingsCenter.tsx")

    assert "normalizeApiBaseUrl" in api_client
    assert 'parsed.protocol !== "https:"' in api_client
    assert 'parsed.hostname === "127.0.0.1"' in api_client
    assert 'parsed.hostname === "localhost"' in api_client
    assert "expected JSON but received" in api_client
    assert "invalid JSON response" in api_client
    assert "testApiBaseUrl(value)" in settings
    assert "const health = await testApiBaseUrl(value)" in settings
    assert "saveApiBaseUrl(value)" in settings
    assert "settings.backend_api_url" in settings
    assert "DATABASE_URL" not in settings
