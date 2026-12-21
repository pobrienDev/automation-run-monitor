import { Link, Route, Routes } from "react-router";

import { NotFound } from "./components";
import { JobPage } from "./pages/JobPage";
import { JobsPage } from "./pages/JobsPage";
import { RunPage } from "./pages/RunPage";

export function App() {
  return (
    <>
      <header>
        <Link to="/">Automation Run Monitor</Link>
      </header>
      <main>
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
