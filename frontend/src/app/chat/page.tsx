import type { Metadata } from "next";
import { Suspense } from "react";
import { AppHeader } from "@/components/AppHeader";
import { ChatView } from "@/components/ChatView";

export const metadata: Metadata = { title: "Customer chat" };

export default function ChatPage() {
  return (
    <div className="app app--page">
      <AppHeader current="chat" />
      <main className="page page--chat">
        <Suspense fallback={null}>
          <ChatView />
        </Suspense>
      </main>
    </div>
  );
}
