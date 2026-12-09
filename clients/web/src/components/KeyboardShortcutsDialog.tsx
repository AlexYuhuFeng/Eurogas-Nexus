import { usesMacShortcuts } from "@/app/host/platform";
import { shortcutListRows } from "@/app/host/workstation";
import { Dialog } from "@/components/ui";

type Translate = (key: string) => string;

/** Show Cmd for Ctrl on macOS, so the table matches the keyboard in front of the user. */
export function displayBinding(binding: string, mac = usesMacShortcuts()): string {
  return mac ? binding.replace(/Ctrl\+/g, "⌘").replace(/Alt\+/g, "⌥").replace(/Shift\+/g, "⇧") : binding;
}

interface KeyboardShortcutsDialogProps {
  open: boolean;
  onClose: () => void;
  t: Translate;
}

/** The shortcut list, in the one Dialog (native modal: Escape, backdrop, focus kept inside). */
export function KeyboardShortcutsDialog({ open, onClose, t }: KeyboardShortcutsDialogProps) {
  const rows = shortcutListRows();
  return (
    <Dialog open={open} onClose={onClose} title={t("shortcuts.title")} closeLabel={t("shortcuts.close")} size="sm" id="shortcuts">
      <table className="shortcuts-table">
        <tbody>
          {rows.map((row) => (
            <tr key={row.id}>
              <th scope="row">{t(`shortcuts.${row.id}`)}</th>
              <td><kbd>{displayBinding(row.binding)}</kbd>{row.also ? <> {t("shortcuts.or")} <kbd>{row.also}</kbd></> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Dialog>
  );
}

/** "?" opens the shortcut list unless the user is typing. */
export function isShortcutHelpKey(event: KeyboardEvent): boolean {
  const target = event.target as HTMLElement | null;
  const typing = Boolean(target?.closest("input, textarea, select, [contenteditable='true']"));
  return !typing && !event.ctrlKey && !event.metaKey && !event.altKey && event.key === "?";
}
