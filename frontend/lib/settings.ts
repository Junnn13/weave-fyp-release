export type ThemePreference = "light" | "dark" | "system";
export type ExportPreference = "docx" | "pdf" | "xlsx" | "pptx" | "email";
export type RecentCount = 5 | 10 | 15;

export interface WeaveSettings {
  theme: ThemePreference;
  defaultExport: ExportPreference;
  recentCount: RecentCount;
}

export const SETTINGS_KEY = "weave-settings-v1";
export const DEFAULT_SETTINGS: WeaveSettings = { theme: "system", defaultExport: "docx", recentCount: 10 };
export const THEME_OPTIONS: { value: ThemePreference; label: string }[] = [
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
  { value: "system", label: "System" },
];
export const EXPORT_OPTIONS: { value: ExportPreference; label: string }[] = [
  { value: "docx", label: "DOCX" },
  { value: "pdf", label: "PDF" },
  { value: "xlsx", label: "XLSX" },
  { value: "pptx", label: "PPTX" },
  { value: "email", label: "Email draft" },
];
export const RECENT_OPTIONS: RecentCount[] = [5, 10, 15];

export function readSettings(): WeaveSettings {
  if (typeof window === "undefined") return DEFAULT_SETTINGS;
  try {
    const parsed = JSON.parse(window.localStorage.getItem(SETTINGS_KEY) ?? "{}") as Partial<WeaveSettings>;
    return {
      theme: THEME_OPTIONS.some((item) => item.value === parsed.theme) ? parsed.theme as ThemePreference : DEFAULT_SETTINGS.theme,
      defaultExport: EXPORT_OPTIONS.some((item) => item.value === parsed.defaultExport) ? parsed.defaultExport as ExportPreference : DEFAULT_SETTINGS.defaultExport,
      recentCount: RECENT_OPTIONS.includes(parsed.recentCount as RecentCount) ? parsed.recentCount as RecentCount : DEFAULT_SETTINGS.recentCount,
    };
  } catch { return DEFAULT_SETTINGS; }
}

export function writeSettings(settings: WeaveSettings): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
  window.dispatchEvent(new CustomEvent("weave-settings-updated", { detail: settings }));
}

export function resolveTheme(theme: ThemePreference): "light" | "dark" {
  if (theme !== "system") return theme;
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme(theme: ThemePreference): "light" | "dark" {
  const resolved = resolveTheme(theme);
  if (typeof document !== "undefined") document.documentElement.dataset.theme = resolved;
  return resolved;
}

export const THEME_BOOTSTRAP_SCRIPT = `(function(){try{var s=JSON.parse(localStorage.getItem('${SETTINGS_KEY}')||'{}');var t=s.theme||'system';var d=t==='dark'||(t==='system'&&window.matchMedia('(prefers-color-scheme: dark)').matches);document.documentElement.dataset.theme=d?'dark':'light';}catch(e){document.documentElement.dataset.theme='light';}})();`;
