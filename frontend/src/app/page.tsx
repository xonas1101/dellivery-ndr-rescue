import Link from "next/link";
import { AppHeader } from "@/components/AppHeader";

export default function Home() {
  return (
    <div className="app app--page">
      <AppHeader current="home" />
      <main className="page">
        <h1 className="page__title">NDR desk</h1>
        <p className="page__lede">
          The agent messages every customer whose COD delivery failed, books the fix in the TMS once they confirm, and hands
          the rest to the desk.
        </p>
        <ul className="entry">
          <li>
            <Link href="/console/" className="entry__link">
              Queue
            </Link>
            <span>Work the conversations that need a person, read any thread, and check each write-back.</span>
          </li>
          <li>
            <Link href="/metrics/" className="entry__link">
              Metrics
            </Link>
            <span>The pilot targets against what happened: RTO, re-attempt success, time to resolve and cost per rescue.</span>
          </li>
          <li>
            <Link href="/chat/" className="entry__link">
              Customer chat
            </Link>
            <span>Play the customer on a fresh sandbox NDR, in English, Hindi, Hinglish or Tamil, and watch the agent book the fix.</span>
          </li>
          <li>
            <Link href="/design/" className="entry__link">
              Design system
            </Link>
            <span>Tokens and components for the console, in light and dark.</span>
          </li>
        </ul>
      </main>
    </div>
  );
}
