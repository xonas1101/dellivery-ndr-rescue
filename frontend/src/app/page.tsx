import Link from "next/link";
import { AppHeader } from "@/components/AppHeader";
import { RescueExample } from "@/components/RescueExample";

const NEVER = [
  { title: "Book without a yes", text: "It reads back the exact date, address or return, then waits for the customer to agree." },
  { title: "Book twice", text: "Every retry reuses the same key. If an answer is lost, it checks the TMS before saying anything." },
  { title: "Promise money", text: "Its replies are fixed templates. Messages your desk types are checked for refund and discount offers." },
  { title: "Message after STOP", text: "The customer gets one acknowledgement and an opt-out in the TMS, then silence." },
];

const PLACES = [
  { href: "/console/", name: "Queue", text: "Conversations that need a person come first. Read any thread, check its write-backs, take over." },
  { href: "/metrics/", name: "Metrics", text: "Pilot targets next to what happened: returns, re-attempts, time to resolve, cost per rescue." },
  { href: "/chat/", name: "Customer chat", text: "When demo mode is on: create a sandbox shipment, play its customer, and watch the agent book the fix." },
];

export default function Home() {
  return (
    <div className="app app--page">
      <AppHeader current="home" />
      <main className="home">
        <div className="home__intro">
          <h1 className="home__title">Failed deliveries, rebooked in the customer’s own language</h1>
          <div className="home__lede">
            <p>
              When a cash-on-delivery order isn’t delivered, the agent chats with the customer, agrees a fix, and writes it
              to the TMS. Your desk takes the ones that need a person.
            </p>
            <div className="home__actions">
              <Link href="/console/" className="btn btn--primary home__btn">
                Open the queue
              </Link>
              <Link href="/metrics/" className="btn btn--secondary home__btn">
                See the metrics
              </Link>
            </div>
          </div>
        </div>

        <RescueExample />

        <section className="home__section" aria-labelledby="never-title">
          <h2 id="never-title" className="home__h2">
            What the agent will never do
          </h2>
          <ul className="never">
            {NEVER.map((n) => (
              <li key={n.title}>
                <h3>{n.title}</h3>
                <p>{n.text}</p>
              </li>
            ))}
          </ul>
        </section>

        <section className="home__section" aria-labelledby="places-title">
          <h2 id="places-title" className="home__h2">
            Where to work
          </h2>
          <ul className="places">
            {PLACES.map((p) => (
              <li key={p.href}>
                <Link href={p.href} className="places__link">
                  <span className="places__name">{p.name}</span>
                  <span className="places__text">{p.text}</span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      </main>
    </div>
  );
}
