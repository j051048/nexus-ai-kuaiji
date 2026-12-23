/**
 * CSS zoom (used by layout-zoom previews) scales fixed elements without
 * shrinking window.innerHeight.  Keep the finance rail's fixed viewport
 * height in real screen pixels so its menu remains scrollable and reachable.
 */
export function installLayoutZoomViewport() {
  const root = document.documentElement;
  const prop = '--layout-viewport-height';
  const sync = () => {
    const zoom = Number(getComputedStyle(root).zoom);
    if (Number.isFinite(zoom) && zoom > 0 && zoom !== 1) {
      const value = `${window.innerHeight / zoom}px`;
      if (root.style.getPropertyValue(prop) !== value) root.style.setProperty(prop, value);
    } else if (root.style.getPropertyValue(prop)) {
      root.style.removeProperty(prop);
    }
  };
  sync();
  window.addEventListener('resize', sync);
  document.addEventListener('DOMContentLoaded', sync);
  new MutationObserver(sync).observe(root, { attributes: true, attributeFilter: ['style'] });
  return () => {
    window.removeEventListener('resize', sync);
    document.removeEventListener('DOMContentLoaded', sync);
  };
}
