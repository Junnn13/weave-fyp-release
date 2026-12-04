// jsdom implements scrollTo as an unimplemented stub that logs to the console.
// The workspace now resets scroll on view changes; keep that a no-op in unit tests.
Object.defineProperty(window, "scrollTo", {
  configurable: true,
  writable: true,
  value: () => undefined,
});
