import { expect, it } from "vitest";
import { cost, date, duration, label, money, percent } from "./format";

it("formats money in US dollars", () => {
  expect(money(1150)).toBe("$1,150.00");
  expect(money(0)).toBe("$0.00");
});

it("formats ISO dates", () => {
  expect(date("2026-06-24")).toBe("Jun 24, 2026");
});

it("turns codes into labels", () => {
  expect(label("trip_delay")).toBe("Trip delay");
});

it("formats a model cost to four decimal places", () => {
  expect(cost(0.0163)).toBe("$0.0163");
  expect(cost(1.5)).toBe("$1.5000");
  expect(cost(0)).toBe("$0.0000");
});

it("formats seconds as a time", () => {
  expect(duration(41.4)).toBe("41s");
  expect(duration(300)).toBe("5m 0s");
  expect(duration(152.6)).toBe("2m 33s");
});

it("formats a share as a percentage", () => {
  expect(percent(0.4)).toBe("40%");
  expect(percent(2 / 3)).toBe("67%");
  expect(percent(1)).toBe("100%");
});
