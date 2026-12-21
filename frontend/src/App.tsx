import { useLayoutEffect, useRef } from "react";
import { Link, Route, Routes, useLocation, useNavigationType } from "react-router";

import { NotFound } from "./components";
import { JobPage } from "./pages/JobPage";
import { JobsPage } from "./pages/JobsPage";
import { RunPage } from "./pages/RunPage";

/**
 * A browser starts each page at the top with nothing focused. Without a page
 * load that is up to us, except on the first page, on Back and Forward, where
 * the browser restores the position, and for links into a page.
 */
function useNewPage() {
  const main = useRef<HTMLElement>(null);
  const { pathname, hash } = useLocation();
  const type = useNavigationType();
  const shown = useRef(pathname);
  useLayoutEffect(() => {
    if (shown.current === pathname) return;
    shown.current = pathname;
    if (hash) return;
    if (type !== "POP") window.scrollTo(0, 0);
    main.current?.focus({ preventScroll: true });
  }, [pathname, hash, type]);
  return main;
}

export function App() {
  const main = useNewPage();
  return (
    <>
      <header>
        <Link to="/">Automation Run Monitor</Link>
      </header>
      <main ref={main} tabIndex={-1}>
        <Routes>
          <Route path="/" element={<JobsPage />} />
          <Route path="/jobs/:jobKey" element={<JobPage />} />
          <Route path="/runs/:runId" element={<RunPage />} />
          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
    </>
  );
}
