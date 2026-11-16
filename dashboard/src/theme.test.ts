import { afterEach, expect, it } from "vitest";
import { applyTheme, savedTheme } from "./theme";

afterEach(() => {
  localStorage.clear();
  delete document.documentElement.dataset.theme;
});

it("opens every page in the saved appearance", () => {
  localStorage.setItem("theme", "dark");
  applyTheme(savedTheme());
  expect(document.documentElement.dataset.theme).toBe("dark");
});

it("follows the computer when nothing is saved", () => {
  expect(savedTheme()).toBe("system");
  applyTheme(savedTheme());
  expect(document.documentElement.dataset.theme).toBeUndefined();
});
