import type { Metadata } from "next";
import { Suspense } from "react";
import { DemoView } from "@/components/DemoView";

export const metadata: Metadata = { title: "Customer chat demo" };

export default function ChatPage() {
  return (
    <Suspense fallback={null}>
      <DemoView />
    </Suspense>
  );
}
