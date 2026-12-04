"use client";

import { useCallback, useEffect, useState } from "react";

type PagePosition = {
  scrollable: boolean;
  atTop: boolean;
  atBottom: boolean;
  bottom: number;
};

const EDGE_TOLERANCE = 2;

function readPosition(): PagePosition {
  const root = document.scrollingElement ?? document.documentElement;
  const viewport = window.innerHeight || root.clientHeight || 0;
  const pageHeight = Math.max(
    root.scrollHeight || 0,
    document.body?.scrollHeight || 0,
  );
  const scrollTop = Math.max(0, window.scrollY || root.scrollTop || 0);
  const bottom = Math.max(0, pageHeight - viewport);
  return {
    scrollable: bottom > EDGE_TOLERANCE,
    atTop: scrollTop <= EDGE_TOLERANCE,
    atBottom: bottom - scrollTop <= EDGE_TOLERANCE,
    bottom,
  };
}

function scrollPageTo(top: number) {
  // The workspace scrolls the document while the sidebar and top bar remain
  // sticky. Temporarily disable CSS smooth scrolling so these are jumps, not
  // animations, and restore the authored behaviour immediately afterwards.
  const root = document.documentElement;
  const previous = root.style.scrollBehavior;
  root.style.scrollBehavior = "auto";
  try {
    window.scrollTo({ top, left: 0, behavior: "auto" });
  } finally {
    if (previous) root.style.scrollBehavior = previous;
    else root.style.removeProperty("scroll-behavior");
  }
}

export function PageNavigation({ view, hidden = false }: { view?: string; hidden?: boolean }) {
  const [position, setPosition] = useState<PagePosition>({
    scrollable: false,
    atTop: true,
    atBottom: false,
    bottom: 0,
  });

  const update = useCallback(() => {
    const next = readPosition();
    setPosition((current) =>
      current.scrollable === next.scrollable &&
      current.atTop === next.atTop &&
      current.atBottom === next.atBottom &&
      current.bottom === next.bottom
        ? current
        : next,
    );
  }, []);

  useEffect(() => {
    let frame = 0;
    const schedule = () => {
      if (frame) return;
      frame = window.requestAnimationFrame(() => {
        frame = 0;
        update();
      });
    };
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    const observer =
      typeof ResizeObserver === "undefined"
        ? null
        : new ResizeObserver(schedule);
    observer?.observe(document.documentElement);
    if (document.body) observer?.observe(document.body);
    // Content height changes when a view or a saved task finishes loading.
    schedule();
    return () => {
      if (frame) window.cancelAnimationFrame(frame);
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
      observer?.disconnect();
    };
  }, [update, view]);

  if (hidden || !position.scrollable) return null;

  return (
    <nav className="page-jump" aria-label="Page position">
      <button
        type="button"
        className="page-jump-button"
        aria-label="Back to top"
        title="Back to top"
        disabled={position.atTop}
        onClick={() => scrollPageTo(0)}
      >
        <svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M10 16V4M5.5 8.5 10 4l4.5 4.5" />
        </svg>
      </button>
      <button
        type="button"
        className="page-jump-button"
        aria-label="Jump to bottom"
        title="Jump to bottom"
        disabled={position.atBottom}
        onClick={() => scrollPageTo(position.bottom)}
      >
        <svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M10 4v12M5.5 11.5 10 16l4.5-4.5" />
        </svg>
      </button>
    </nav>
  );
}
