import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ThemeToggle } from "./ThemeToggle";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.restoreAllMocks();
});

function theme() {
  return document.documentElement.dataset.theme;
}

it("starts from the system setting", () => {
  vi.spyOn(window, "matchMedia").mockReturnValue({
    matches: true,
  } as MediaQueryList);
  render(<ThemeToggle />);
  expect(theme()).toBe("dark");
  expect(screen.getByRole("button", { name: "Light mode" })).toBeDefined();
});

it("switches the theme and remembers the choice", () => {
  render(<ThemeToggle />);
  expect(theme()).toBe("light");
  fireEvent.click(screen.getByRole("button", { name: "Dark mode" }));
  expect(theme()).toBe("dark");
  expect(localStorage.getItem("theme")).toBe("dark");
  fireEvent.click(screen.getByRole("button", { name: "Light mode" }));
  expect(theme()).toBe("light");
  expect(localStorage.getItem("theme")).toBe("light");
});

it("keeps the handler's choice over the system setting", () => {
  localStorage.setItem("theme", "dark");
  render(<ThemeToggle />);
  expect(theme()).toBe("dark");
});
