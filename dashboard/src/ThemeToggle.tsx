import { useLayoutEffect, useState } from "react";

type Theme = "light" | "dark";

const KEY = "theme";

/** The theme the handler chose last, or the system setting. */
function startingTheme(): Theme {
  const saved = localStorage.getItem(KEY);
  if (saved === "light" || saved === "dark") return saved;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/** A button that switches between light and dark mode and remembers the choice. */
export function ThemeToggle() {
  const [theme, setTheme] = useState(startingTheme);

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    localStorage.setItem(KEY, next);
    setTheme(next);
  }

  return (
    <button type="button" className="theme-toggle" onClick={toggle}>
      {theme === "dark" ? "Light mode" : "Dark mode"}
    </button>
  );
}
