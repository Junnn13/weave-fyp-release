"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { applyTheme, DEFAULT_SETTINGS, readSettings, writeSettings, type WeaveSettings } from "@/lib/settings";

interface SettingsContextValue {
  settings: WeaveSettings;
  update: (change: Partial<WeaveSettings>) => void;
  resolvedTheme: "light" | "dark";
}

const SettingsContext = createContext<SettingsContextValue | null>(null);

export function SettingsProvider({ children }: { children: React.ReactNode }) {
  const [settings, setSettings] = useState<WeaveSettings>(DEFAULT_SETTINGS);
  const [resolvedTheme, setResolvedTheme] = useState<"light" | "dark">("light");

  useEffect(() => {
    let active = true;
    Promise.resolve().then(() => {
      if (!active) return;
      const loaded = readSettings();
      setSettings(loaded);
      setResolvedTheme(applyTheme(loaded.theme));
    });
    const media = typeof window.matchMedia === "function" ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    const onSystem = () => { if (readSettings().theme === "system") setResolvedTheme(applyTheme("system")); };
    const onStorage = (event: StorageEvent) => { if (event.key) { const next = readSettings(); setSettings(next); setResolvedTheme(applyTheme(next.theme)); } };
    media?.addEventListener("change", onSystem);
    window.addEventListener("storage", onStorage);
    return () => { active = false; media?.removeEventListener("change", onSystem); window.removeEventListener("storage", onStorage); };
  }, []);

  const update = useCallback((change: Partial<WeaveSettings>) => {
    setSettings((current) => {
      const next = { ...current, ...change };
      writeSettings(next);
      setResolvedTheme(applyTheme(next.theme));
      return next;
    });
  }, []);

  const value = useMemo(() => ({ settings, update, resolvedTheme }), [settings, update, resolvedTheme]);
  return <SettingsContext.Provider value={value}>{children}</SettingsContext.Provider>;
}

const FALLBACK: SettingsContextValue = { settings: DEFAULT_SETTINGS, update: () => undefined, resolvedTheme: "light" };

export function useSettings(): SettingsContextValue {
  return useContext(SettingsContext) ?? FALLBACK;
}
