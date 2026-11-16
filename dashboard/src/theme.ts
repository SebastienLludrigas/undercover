/** The appearance a handler picks: light, dark, or the same as the computer. */
export type Theme = "light" | "dark" | "system";

const KEY = "theme";

/** The appearance this browser remembers, or the computer's. */
export function savedTheme(): Theme {
  const saved = localStorage.getItem(KEY);
  return saved === "light" || saved === "dark" ? saved : "system";
}

/** Show the pages in an appearance. The computer's sets no theme on the page, so
 * `color-scheme: light dark` follows it. */
export function applyTheme(theme: Theme): void {
  if (theme === "system") {
    delete document.documentElement.dataset.theme;
  } else {
    document.documentElement.dataset.theme = theme;
  }
}

/** Show an appearance and have this browser remember it, or forget it for the
 * computer's. */
export function saveTheme(theme: Theme): void {
  if (theme === "system") localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, theme);
  applyTheme(theme);
}
