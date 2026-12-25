import { useEffect, useState } from "react";

export type ThemePref = "system" | "light" | "dark";
const KEY = "nexus.thread.theme";
const media = () => window.matchMedia("(prefers-color-scheme: dark)");

export function themePref(): ThemePref {
  const v = localStorage.getItem(KEY);
  return v === "light" || v === "dark" || v === "system" ? v : "dark";
}

function apply(pref: ThemePref) {
  const dark = pref === "dark" || (pref === "system" && media().matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
}

/** The theme setting (System / Light / Dark), applied to <html data-theme>. */
export function useTheme() {
  const [pref, setPref] = useState<ThemePref>(themePref);
  useEffect(() => {
    apply(pref);
    localStorage.setItem(KEY, pref);
    if (pref !== "system") return;
    const mq = media();
    const onChange = () => apply("system");
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [pref]);
  return { pref, setPref: setPref as (pref: ThemePref) => void };
}
