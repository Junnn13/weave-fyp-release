// jsdom implements scrollTo as an unimplemented stub that logs to the console.
// Unit tests use a no-op for workspace scroll resets.
Object.defineProperty(window, "scrollTo", {
  configurable: true,
  writable: true,
  value: () => undefined,
});
