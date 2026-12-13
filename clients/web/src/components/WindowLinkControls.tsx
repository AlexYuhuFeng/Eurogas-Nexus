import { useSyncExternalStore } from "react";
import {
  CONTEXT_CHANNELS,
  DEFAULT_CONTEXT_CHANNEL,
  UNLINKED_CHANNEL,
  getWindowChannel,
  isPopOutWindow,
  subscribeWindowChannel,
  type WindowChannel,
} from "@/app/host/multiWindow";
import { hostCapabilities } from "@/app/host/hostCapabilities";
import { linkWindowToChannel, popOutWorkspace, type ActionNotice } from "@/app/host/workstationActions";
import { Popover } from "@/components/ui/Popover";
import { Segmented, type SegmentedOption } from "@/components/ui/Segmented";
import { showToast } from "@/components/ui/toastStore";
import type { WorkspacePageId } from "@/workspaceNavigation";
import "./PwaWorkstation.css";

type Translate = (key: string, options?: Record<string, unknown>) => string;

interface WindowLinkControlsProps {
  activeWorkspace: WorkspacePageId;
  t: Translate;
  /** Phone-width bar: no Pop out button (a second window is not a phone's idea of a workspace). */
  compact?: boolean;
}

function sayNotice(t: Translate, notice: ActionNotice | null) {
  if (notice) showToast(t(notice.key, notice.options));
}

function channelLabel(t: Translate, channel: WindowChannel): string {
  return channel === UNLINKED_CHANNEL
    ? t("topbar.window_unlinked")
    : t("topbar.window_channel", { channel });
}

function useWindowChannel(): WindowChannel {
  return useSyncExternalStore(subscribeWindowChannel, getWindowChannel, () => DEFAULT_CONTEXT_CHANNEL);
}

/**
 * The link chip: the word "Link" and a neutral numeral mark ("Link 2"), or the one word
 * "Unlinked" in a dashed chip with no mark. No colour carries the channel: the numeral does.
 * It opens a popover with one Segmented row, `1 2 3 4 Unlinked`; choosing says so once in a
 * toast. Windows on the same channel follow each other's hub, gas day and product; an unlinked
 * window is independent.
 */
export function WindowChannelChip({ t }: { t: Translate }) {
  const channel = useWindowChannel();
  const current = channelLabel(t, channel);
  const options: SegmentedOption<WindowChannel>[] = [
    ...CONTEXT_CHANNELS.map((item) => ({
      value: item.id as WindowChannel,
      label: item.label,
      title: channelLabel(t, item.id),
      dataAttributes: {
        "data-window-channel-option": item.id,
        "aria-label": channelLabel(t, item.id),
      },
    })),
    {
      value: UNLINKED_CHANNEL,
      label: t("topbar.window_unlinked"),
      dataAttributes: { "data-window-channel-option": UNLINKED_CHANNEL },
    },
  ];
  return (
    <Popover
      label={t("topbar.window_link_menu")}
      width="sm"
      placement="bottom-end"
      className="window-channel-menu"
      trigger={(props) => (
        <button
          {...props}
          type="button"
          className="window-link-button window-link-state"
          title={t("topbar.window_link_title")}
          aria-label={t("topbar.window_link_aria", { state: current })}
          data-window-link={channel}
        >
          {channel === UNLINKED_CHANNEL ? (
            t("topbar.window_unlinked")
          ) : (
            <>
              {t("topbar.window_link_word")}
              <span className="window-channel-mark" aria-hidden="true">{channel}</span>
            </>
          )}
        </button>
      )}
    >
      {(close) => (
        <Segmented
          label={t("topbar.window_link_menu")}
          options={options}
          value={channel}
          onChange={(choice) => {
            sayNotice(t, linkWindowToChannel(choice));
            close();
          }}
        />
      )}
    </Popover>
  );
}

/**
 * Pop-out button and the link chip for the top bar. Additive and quiet. The chip shows in a
 * pop-out window and in any window that is not on the default channel; the same actions are in
 * the command palette. A panel window shows the chip in its own header, never this group.
 * At compact (phone) width the Pop out button is left out so the bar fits 390 px; a window that
 * is already linked or popped out keeps its chip, and the command palette keeps the action.
 */
export function WindowLinkControls({ activeWorkspace, t, compact = false }: WindowLinkControlsProps) {
  const channel = useWindowChannel();
  const capabilities = hostCapabilities();
  if (!capabilities.multiWindow) return null;
  const showState = channel !== DEFAULT_CONTEXT_CHANNEL || isPopOutWindow();
  if (compact && !showState) return null;
  return (
    <span className="window-link-controls" data-window-link-controls>
      {showState ? <WindowChannelChip t={t} /> : null}
      {compact ? null : (
        <button
          type="button"
          className="window-link-button"
          title={t("topbar.pop_out_title")}
          data-window-pop-out
          onClick={() => {
            void popOutWorkspace(activeWorkspace).then((notice) => sayNotice(t, notice));
          }}
        >
          {t("topbar.pop_out")}
        </button>
      )}
    </span>
  );
}
