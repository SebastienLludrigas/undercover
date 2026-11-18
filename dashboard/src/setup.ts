import { afterEach, beforeEach, vi } from "vitest";
import { stubSession } from "./fixtures";

/** jsdom has no matchMedia: in tests the system setting is light. */
window.matchMedia = (media) => ({ media, matches: false }) as MediaQueryList;

/** jsdom has no modal dialogs: showModal opens one and close closes it. */
HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
  this.open = true;
};
HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
  this.open = false;
  this.dispatchEvent(new Event("close"));
};

/** jsdom has no Web Animations: an element has no animations to time. */
Element.prototype.getAnimations = () => [];

/** Every test starts signed in as Dana Whitfield, unless it signs out. */
beforeEach(() => {
  stubSession();
});

afterEach(() => {
  vi.restoreAllMocks();
});
