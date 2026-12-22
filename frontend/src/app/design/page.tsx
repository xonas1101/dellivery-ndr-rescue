import type { Metadata } from "next";
import { AppHeader } from "@/components/AppHeader";
import { DesignSystem } from "@/components/DesignSystem";

export const metadata: Metadata = { title: "Design system" };

export default function DesignPage() {
  return (
    <div className="app app--page">
      <AppHeader current="design" />
      <main className="page page--wide">
        <h1 className="page__title">Design system</h1>
        <DesignSystem />
      </main>
    </div>
  );
}
