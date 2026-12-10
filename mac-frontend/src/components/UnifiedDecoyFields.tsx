import type { ServerItem, UnifiedDecoyMode } from "../types";

const INPUT_CLASS =
  "h-10 w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] px-3 text-sm text-[var(--text)] placeholder:text-[var(--text-muted)] transition-colors focus:border-[var(--accent)]";

export interface UnifiedDecoyPreset {
  id: string;
  title: string;
}

interface UnifiedDecoyFieldsProps {
  mode: UnifiedDecoyMode;
  sourceId: string;
  template: string;
  customHtml: string;
  hasStoredHtml: boolean;
  presets: UnifiedDecoyPreset[];
  servers: ServerItem[];
  onMode: (mode: UnifiedDecoyMode) => void;
  onSource: (serverId: string) => void;
  onTemplate: (template: string) => void;
  onCustomHtml: (html: string) => void;
}

export function UnifiedDecoyFields({
  mode,
  sourceId,
  template,
  customHtml,
  hasStoredHtml,
  presets,
  servers,
  onMode,
  onSource,
  onTemplate,
  onCustomHtml,
}: UnifiedDecoyFieldsProps) {
  return (
    <fieldset className="space-y-3 border-t border-[var(--border)] pt-3">
      <legend className="text-sm font-medium text-[var(--text)]">
        Заглушка единого домена
      </legend>
      <p className="text-xs text-[var(--text-muted)]">
        На общем адресе тоже открывается сайт-заглушка. Повторите её с уже
        настроенного сервера или задайте новую теми же шаблонами, что на сервере.
      </p>

      <div className="space-y-2">
        <label className="flex items-center gap-2 text-sm font-medium text-[var(--text)]">
          <input
            type="radio"
            name="unified-decoy-mode"
            checked={mode === "clone"}
            onChange={() => onMode("clone")}
          />
          Повторить заглушку с сервера
        </label>
        {mode === "clone" && (
          <select
            id="unified-decoy-source"
            aria-label="Повторить заглушку с сервера"
            value={sourceId}
            onChange={(e) => onSource(e.target.value)}
            className={INPUT_CLASS}
          >
            <option value="">Выберите сервер</option>
            {servers.map((srv) => {
              const online = srv.tunnel?.state === "connected";
              const host = srv.domain || srv.host || srv.ssh_alias;
              return (
                <option key={srv.id} value={srv.id}>
                  {srv.name}
                  {host ? ` · ${host}` : ""}
                  {online ? "" : " (не подключён)"}
                </option>
              );
            })}
          </select>
        )}
      </div>

      <label className="flex items-center gap-2 text-sm font-medium text-[var(--text)]">
        <input
          type="radio"
          name="unified-decoy-mode"
          checked={mode === "new"}
          onChange={() => onMode("new")}
        />
        Новая заглушка
      </label>

      {mode === "new" && (
        <div className="space-y-3 pl-6">
          <select
            aria-label="Шаблон новой заглушки"
            value={template}
            onChange={(e) => onTemplate(e.target.value)}
            className={INPUT_CLASS}
          >
            {presets.map((preset) => (
              <option key={preset.id} value={preset.id}>
                {preset.title}
              </option>
            ))}
          </select>

          {template === "custom" && (
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--text-muted)]">
                <span>
                  Вставьте HTML-код главной страницы или загрузите файл .html
                  {hasStoredHtml ? ". Пустое поле оставит уже сохранённый HTML." : "."}
                </span>
                <label className="cursor-pointer rounded-[var(--radius-sm)] border border-[var(--border-strong)] bg-[var(--surface-elevated)] px-2.5 py-1 text-xs font-medium text-[var(--text)] transition-colors hover:bg-[var(--surface-hover)]">
                  Загрузить .html
                  <input
                    type="file"
                    accept=".html,.htm,text/html"
                    className="hidden"
                    onChange={(e) => {
                      const file = e.target.files?.[0];
                      if (!file) return;
                      const reader = new FileReader();
                      reader.onload = () => {
                        onCustomHtml(String(reader.result ?? ""));
                      };
                      reader.readAsText(file);
                    }}
                  />
                </label>
              </div>
              <textarea
                rows={5}
                value={customHtml}
                onChange={(e) => onCustomHtml(e.target.value)}
                placeholder="<!doctype html><html><head><title>My Site</title></head><body><h1>Hello</h1></body></html>"
                className="w-full rounded-[var(--radius-md)] border border-[var(--border-strong)] bg-[var(--bg)] p-3 font-mono text-xs text-[var(--text)]"
              />
            </div>
          )}
        </div>
      )}
    </fieldset>
  );
}
