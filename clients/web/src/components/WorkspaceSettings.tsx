import { useEffect, useMemo, useState } from "react";

import { api, type CurrentUserDTO, type OrganisationSettingsDTO, type WorkspaceDTO } from "@/api/client";
import { JOB_FUNCTION_COMPOSITION, JOB_FUNCTION_IDS, type JobFunctionId } from "@/app/experience/roleComposition";
import {
  ADMINISTRATION_PLACES,
  PLACE_CATALOGUE,
  addPlace,
  addablePlaces,
  draftFrom,
  draftProblem,
  draftsEqual,
  movePlace,
  offeredPlaces,
  placeInfo,
  removePlace,
  setStart,
  type PlaceInfo,
  type WorkspaceDraft,
} from "@/app/navigation/workspacePlaces";
import { Button } from "@/components/ui/Button";
import { PanelHelp } from "@/components/ui/PanelHelp";
import { useApiStore } from "@/stores/api";
import "./workspace-settings.css";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** "Book › Close the business day": the area, then the page. */
export function placeLabel(t: Translate, id: string): string {
  const place = placeInfo(id);
  if (!place) return id;
  return `${t(place.groupLabelKey)} › ${t(place.labelKey)}`;
}

interface WorkspaceListEditorProps {
  t: Translate;
  idPrefix: string;
  draft: WorkspaceDraft;
  offered: readonly PlaceInfo[];
  onChange: (draft: WorkspaceDraft) => void;
}

/**
 * The start page (chosen among the workspace's pages) and the workspace's pages in order, with
 * add, remove and move up / down. Shared by a person's own workspace and the job defaults.
 */
function WorkspaceListEditor({ t, idPrefix, draft, offered, onChange }: WorkspaceListEditorProps) {
  const addable = addablePlaces(draft, offered);
  const [toAdd, setToAdd] = useState<string>("");
  const problem = draftProblem(draft);
  const chosen = addable.some((place) => place.id === toAdd) ? toAdd : (addable[0]?.id ?? "");
  return (
    <div className="workspace-editor" data-workspace-editor={idPrefix}>
      <label className="settings-preference-row" data-preference="start_place">
        <span>{t("my_workspace.start_page")}</span>
        <select
          value={draft.start && draft.places.includes(draft.start) ? draft.start : ""}
          aria-invalid={problem === "start_missing" ? true : undefined}
          aria-describedby={problem ? `${idPrefix}-problem` : undefined}
          onChange={(event) => onChange(setStart(draft, event.target.value))}
        >
          {problem === "start_missing" && <option value="">{t("my_workspace.start_page_choose")}</option>}
          {draft.places.map((id) => (
            <option key={id} value={id}>
              {placeLabel(t, id)}
            </option>
          ))}
        </select>
      </label>
      <h3 className="settings-subheading" id={`${idPrefix}-pages`}>{t("my_workspace.pages")}</h3>
      <ol className="workspace-editor-list" aria-labelledby={`${idPrefix}-pages`}>
        {draft.places.map((id, index) => (
          <li key={id} className="workspace-editor-row" data-place={id}>
            <span className="workspace-editor-name">
              {placeLabel(t, id)}
              {id === draft.start && <small className="workspace-editor-start"> · {t("my_workspace.start_mark")}</small>}
            </span>
            <span className="workspace-editor-actions">
              <Button
                size="sm"
                variant="quiet"
                disabled={index === 0}
                aria-label={t("my_workspace.move_up", { page: placeLabel(t, id) })}
                onClick={() => onChange(movePlace(draft, id, -1))}
              >
                {t("my_workspace.up")}
              </Button>
              <Button
                size="sm"
                variant="quiet"
                disabled={index === draft.places.length - 1}
                aria-label={t("my_workspace.move_down", { page: placeLabel(t, id) })}
                onClick={() => onChange(movePlace(draft, id, 1))}
              >
                {t("my_workspace.down")}
              </Button>
              <Button
                size="sm"
                variant="quiet"
                aria-label={t("my_workspace.remove_page", { page: placeLabel(t, id) })}
                onClick={() => onChange(removePlace(draft, id))}
              >
                {t("my_workspace.remove")}
              </Button>
            </span>
          </li>
        ))}
      </ol>
      {addable.length > 0 && (
        <div className="workspace-editor-add">
          <label>
            <span>{t("my_workspace.add_page")}</span>
            <select value={chosen} onChange={(event) => setToAdd(event.target.value)}>
              {addable.map((place) => (
                <option key={place.id} value={place.id}>
                  {placeLabel(t, place.id)}
                </option>
              ))}
            </select>
          </label>
          <Button size="sm" disabled={!chosen} onClick={() => chosen && onChange(addPlace(draft, chosen))}>
            {t("my_workspace.add")}
          </Button>
        </div>
      )}
      {problem && (
        <p className="workspace-editor-problem" id={`${idPrefix}-problem`} role="alert">
          {t(problem === "empty" ? "workspace.problem_empty" : "workspace.problem_start_missing")}
        </p>
      )}
    </div>
  );
}

/** The signed-in person's identity with their new workspace, so the tabs follow at once. */
function applyWorkspace(workspace: WorkspaceDTO | undefined): void {
  if (!workspace) return;
  const user = useApiStore.getState().currentUser;
  if (!user) return;
  useApiStore.setState({ currentUser: { ...user, workspace } as CurrentUserDTO });
}

function sourceText(t: Translate, workspace: WorkspaceDTO): string {
  if (workspace.source === "personal") return t("my_workspace.source_personal");
  if (workspace.source === "job" && workspace.job_function) {
    return t("my_workspace.source_job", { job: t(`access.job_function.${workspace.job_function}`) });
  }
  return t("my_workspace.source_global");
}

/**
 * Settings › My workspace: the person's start page and the pages in their workspace, in order
 * (owner, 2026-12-04). Their choice wins over their job's default, which wins over the Board. A
 * page left out stays reachable from Ctrl K and from links; only pages their roles open are offered.
 */
export function MyWorkspacePanel({ t }: { t: Translate }) {
  const user = useApiStore((state) => state.currentUser);
  const [workspace, setWorkspace] = useState<WorkspaceDTO | null>(null);
  const [draft, setDraft] = useState<WorkspaceDraft>({ start: null, places: [] });
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    api
      .myPreferences()
      .then((response) => {
        if (!live || !response.data.workspace) return;
        setWorkspace(response.data.workspace);
        setDraft(draftFrom({ start: response.data.workspace.start_place, places: response.data.workspace.places }));
      })
      .catch(() => live && setMessage(t("preferences.unavailable")));
    return () => {
      live = false;
    };
  }, [t]);

  const offered = useMemo(() => offeredPlaces(user), [user]);
  const saved = workspace ? draftFrom({ start: workspace.start_place, places: workspace.places }) : null;
  const changed = saved !== null && !draftsEqual(draft, saved);

  const save = async (patch: { start_place: string | null; workspace_places: string[] | null }) => {
    setBusy(true);
    try {
      const response = await api.saveMyPreferences(patch);
      const next = response.data.workspace;
      if (next) {
        setWorkspace(next);
        setDraft(draftFrom({ start: next.start_place, places: next.places }));
        applyWorkspace(next);
      }
      setMessage(t(patch.start_place === null ? "workspace.reset_done" : "workspace.saved"));
    } catch {
      setMessage(t("preferences.save_failed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="workspace-panel settings-panel settings-my-workspace-panel" aria-labelledby="settings-my-workspace-title">
      <div className="settings-group-head">
        <h2 id="settings-my-workspace-title">{t("my_workspace.title")}</h2>
        <Button
          data-reset-workspace=""
          disabled={busy || workspace?.source !== "personal"}
          onClick={() => void save({ start_place: null, workspace_places: null })}
        >
          {t("my_workspace.reset_job")}
        </Button>
      </div>
      <PanelHelp text={t("my_workspace.help")} label={t("panel.how_to_read")} />
      {workspace && <p className="panel-copy" data-workspace-source={workspace.source}>{sourceText(t, workspace)}</p>}
      {workspace && (
        <WorkspaceListEditor t={t} idPrefix="my-workspace" draft={draft} offered={offered} onChange={setDraft} />
      )}
      {workspace && (
        <div className="workspace-editor-commit">
          <Button
            variant="primary"
            disabled={busy || !changed || draftProblem(draft) !== null}
            onClick={() => void save({ start_place: draft.start, workspace_places: [...draft.places] })}
          >
            {t("my_workspace.save")}
          </Button>
          {changed && (
            <Button variant="quiet" disabled={busy} onClick={() => saved && setDraft(saved)}>
              {t("my_workspace.discard")}
            </Button>
          )}
        </div>
      )}
      <small className="muted">{t("my_workspace.left_out")}</small>
      {message && <p className="settings-backend-message" role="status">{message}</p>}
    </section>
  );
}

/** Jobs without a commercial role start among the administration pages. */
function administrationJob(job: JobFunctionId): boolean {
  return JOB_FUNCTION_COMPOSITION[job] === "platform";
}

/**
 * Settings › Organisation: each job function's default start page and pages (administrators
 * edit them; the built-in table is the server's). A person's own choice still wins.
 */
export function JobWorkspaceDefaultsPanel({ t }: { t: Translate }) {
  const [settings, setSettings] = useState<OrganisationSettingsDTO | null>(null);
  const [job, setJob] = useState<JobFunctionId>("TRADER");
  const [draft, setDraft] = useState<WorkspaceDraft>({ start: null, places: [] });
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    api
      .organisationSettings()
      .then((response) => live && setSettings(response.data))
      .catch(() => live && setMessage(t("preferences.unavailable")));
    return () => {
      live = false;
    };
  }, [t]);

  const current = settings?.job_workspace_defaults?.[job] ?? null;
  const currentKey = current ? `${current.start_place}|${current.places.join(",")}` : "";
  // A new job, or a saved table: start again from what takes effect.
  useEffect(() => {
    setDraft(draftFrom(current));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job, currentKey]);

  const offered = useMemo(
    () =>
      administrationJob(job)
        ? PLACE_CATALOGUE.filter((place) => (ADMINISTRATION_PLACES as readonly string[]).includes(place.id))
        : PLACE_CATALOGUE,
    [job],
  );
  const overridden = Boolean(settings?.job_workspaces?.[job]);
  const changed = current !== null && !draftsEqual(draft, draftFrom(current));

  const save = async (value: { start_place: string; places: string[] } | null) => {
    setBusy(true);
    try {
      const response = await api.saveOrganisationSettings({ job_workspaces: { [job]: value } });
      setSettings(response.data);
      setMessage(t("preferences.organisation_saved"));
    } catch {
      setMessage(t("preferences.save_failed"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="workspace-panel settings-panel settings-job-workspaces-panel" aria-labelledby="settings-job-workspaces-title">
      <div className="settings-group-head">
        <h2 id="settings-job-workspaces-title">{t("my_workspace.job_title")}</h2>
        <Button data-reset-job-workspace="" disabled={busy || !overridden} onClick={() => void save(null)}>
          {t("my_workspace.job_built_in")}
        </Button>
      </div>
      <PanelHelp text={t("my_workspace.job_help")} label={t("panel.how_to_read")} />
      <label className="settings-preference-row" data-preference="job_function">
        <span>{t("access.job_functions")}</span>
        <select value={job} onChange={(event) => setJob(event.target.value as JobFunctionId)}>
          {JOB_FUNCTION_IDS.map((id) => (
            <option key={id} value={id}>
              {t(`access.job_function.${id}`)}
            </option>
          ))}
        </select>
      </label>
      {current && <WorkspaceListEditor t={t} idPrefix="job-workspace" draft={draft} offered={offered} onChange={setDraft} />}
      {current && (
        <div className="workspace-editor-commit">
          <Button
            variant="primary"
            disabled={busy || !changed || draftProblem(draft) !== null || !draft.start}
            onClick={() => draft.start && void save({ start_place: draft.start, places: [...draft.places] })}
          >
            {t("my_workspace.save")}
          </Button>
        </div>
      )}
      {message && <p className="settings-backend-message" role="status">{message}</p>}
    </section>
  );
}
