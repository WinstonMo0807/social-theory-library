import Link from "next/link";
import { ArrowRight, Search } from "lucide-react";

const entries = [
  {
    href: "/explore/original",
    title: "原文检索",
    description: "查书名、作者，或在原文里找一句话。",
    imageClass: "book",
  },
  {
    href: "/explore/opinions",
    title: "观点检索",
    description: "输入问题，比较不同著作中的论述。",
    imageClass: "shelves",
  },
  {
    href: "/explore/ask",
    title: "向书库提问",
    description: "围绕馆藏提问，逐条核对回答的出处。",
    imageClass: "desk",
  },
] as const;

export function ExploreLanding() {
  return (
    <>
      <div className="stl4-explore-page">
        <section className="stl4-explore-hero" aria-labelledby="explore-title">
          <div className="stl4-explore-hero-media" aria-hidden="true" />
          <div className="stl4-explore-hero-copy">
            <h1 id="explore-title">书库检索</h1>

            <form className="stl4-explore-search" action="/explore/original" method="get">
              <Search size={23} strokeWidth={1.7} aria-hidden="true" />
              <label className="sr-only" htmlFor="explore-query">搜索书名、作者、概念或主题</label>
              <input id="explore-query" name="q" type="search" placeholder="书名、作者、概念或原文" />
              <button type="submit">搜索</button>
            </form>
          </div>
        </section>

        <section className="stl4-explore-entries" aria-labelledby="explore-entries-title">
          <div className="stl4-explore-section-heading">
            <h2 id="explore-entries-title">检索入口</h2>
          </div>
          <div className="stl4-explore-entry-grid">
            {entries.map((entry) => (
              <Link href={entry.href} className="stl4-explore-entry" key={entry.href}>
                <span className={`stl4-explore-entry-image ${entry.imageClass}`} aria-hidden="true" />
                <span className="stl4-explore-entry-body">
                  <strong>{entry.title}</strong>
                  <span>{entry.description}</span>
                  <ArrowRight size={25} strokeWidth={1.5} aria-hidden="true" />
                </span>
              </Link>
            ))}
          </div>
        </section>
      </div>
    </>
  );
}
