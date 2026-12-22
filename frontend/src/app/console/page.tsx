import type { Metadata } from "next";
import { Suspense } from "react";
import { ConsoleShell } from "@/components/ConsoleShell";
import { LoadingRows } from "@/components/StateViews";

export const metadata: Metadata = { title: "Queue" };

// useSearchParams needs a Suspense boundary in a static export; the fallback is the
// pre-rendered HTML a visitor sees for a moment before the client reads `?c=`.
export default function ConsolePage() {
  return (
    <Suspense fallback={<LoadingRows label="Loading the console" />}>
      <ConsoleShell />
    </Suspense>
  );
}
