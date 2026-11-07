"use client";

import { RequireAuth } from "@/components/require-auth";
import { RunsPage } from "@/components/runs/runs-page";

export default function Runs() {
  return (
    <RequireAuth>
      <RunsPage />
    </RequireAuth>
  );
}
