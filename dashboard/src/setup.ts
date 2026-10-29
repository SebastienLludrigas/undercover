/** jsdom has no matchMedia: in tests the system setting is light. */
window.matchMedia = (media) => ({ media, matches: false }) as MediaQueryList;
