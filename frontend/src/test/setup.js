import '@testing-library/jest-dom/vitest'

// jsdom has no layout engine; Leaflet and Recharts need these to mount.
class ResizeObserverStub {
  observe() {} unobserve() {} disconnect() {}
}
globalThis.ResizeObserver = globalThis.ResizeObserver || ResizeObserverStub

globalThis.matchMedia = globalThis.matchMedia || ((q) => ({
  matches: false, media: q, onchange: null,
  addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent() {}
}))

if (!window.HTMLElement.prototype.scrollIntoView) {
  window.HTMLElement.prototype.scrollIntoView = () => {}
}
