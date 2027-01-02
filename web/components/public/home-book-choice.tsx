"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, ChevronDown, Shuffle } from "lucide-react";
import { BookCover } from "@/components/ui";
import { usePublicSession } from "@/components/public-session-provider";
import { apiRequest, getServerSessionCredential, subscribeToSessionChanges } from "@/lib/api";
import { apiEndpoint } from "@/lib/runtime-api";
import { withPrivateOwner } from "@/lib/api/private-owner";
import type { Paginated } from "@/lib/api/pagination";
import type { HomeSection } from "@/lib/api/home.types";
import type { ApiWork } from "@/lib/api/public-catalog";
import type { Work } from "@/lib/data";
import { adaptApiWork } from "@/lib/public-data-adapters";
import { nextBookChoice, readingPreferences, workKey, type Preference } from "@/lib/book-choice";

async function publicPool(signal: AbortSignal) {
  const books: Work[] = [];
  // Fetch only on request. Keep ordinary homepage loads and the public cache unchanged.
  for (let page = 1; page <= 4; page++) {
    const response = await fetch(apiEndpoint(`/catalog/works/?ordering=-created_at%2Ctitle&page=${page}`),
      { signal, credentials: "omit" });
    if (!response.ok) throw new Error("catalog");
    const batch: Paginated<ApiWork> = await response.json();
    books.push(...batch.results.map(adaptApiWork));
    if (!batch.next || !batch.results.length || books.length >= batch.count) break;
  }
  return books.slice(0, 96);
}

async function recent(owner: string, signal: AbortSignal) {
  type Progress = { work: ApiWork | null; progress_ratio: number; updated_at: string };
  const page = await withPrivateOwner(owner, () => apiRequest<Paginated<Progress>>("/reading/progress/", {
    signal, cache: "no-store", headers: { "X-Reader-Owner": owner },
  }, getServerSessionCredential(), false), signal);
  return readingPreferences(page.results.flatMap(row => row.work ? [{
    book: adaptApiWork(row.work), ratio: Number(row.progress_ratio), time: Date.parse(row.updated_at),
  }] : []), Date.now());
}

type Props = { works: Work[]; section?: HomeSection; preview?: boolean };
export function HomeRandomBook(props: Props) {
  const { state } = usePublicSession();
  const owner = state.status === "authenticated" && state.user ? String(state.user.id) : "";
  // Remount on account or public selection changes. No history, feedback or scores are persisted.
  return <BookChoice key={owner + ":" + props.works.map(workKey).join(",")} {...props} owner={owner} />;
}

function BookChoice({ works, section, owner, preview }: Props & { owner: string }) {
  const [current, setCurrent] = useState(() => ({ book: works[0], reason: "" }));
  const [preferences, setPreferences] = useState<Preference[]>([]);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const pool = useRef<Work[]>([]);
  const seen = useRef(new Set<string>());
  const request = useRef<AbortController | null>(null);
  const work = current.book;

  const turn = useRef(0);
  const reset = useCallback(() => {
    turn.current = 0;
    request.current?.abort();
    request.current = null;
    pool.current = [];
    seen.current.clear();
    setPreferences([]);
    setCurrent({ book: works[0], reason: "" });
    setMessage("");
    setBusy(false);
  }, [works]);
  useEffect(() => {
    const unsubscribe = subscribeToSessionChanges(reset);
    return () => { unsubscribe(); request.current?.abort(); };
  }, [reset]);

  if (!work) return <section className="home-recommendation-empty"><h2>选一本书</h2>
    {section?.status === "unavailable" ? <p role="alert">{section.message} <Link href="/home">重新加载</Link></p> : <Link href="/library">浏览馆藏</Link>}
  </section>;

  async function choose(action: "next" | "like" | "less" | "reading") {
    if (request.current) return;
    setMessage("");
    const key = workKey(work);
    if (action === "next" && !preferences.length) {
      seen.current.add(key);
      let options = works.filter(row => !seen.current.has(workKey(row)));
      if (!options.length) {
        seen.current = new Set([key]);
        options = works.filter(row => workKey(row) !== key);
      }
      if (options.length) setCurrent({ book: options[Math.floor(Math.random() * options.length)], reason: "" });
      return;
    }
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(15000)]);
    request.current = controller;
    setBusy(true);
    try {
      const next = action === "reading" ? await recent(owner, signal)
        : action === "next" ? preferences
        : [...preferences.filter(p => workKey(p.book) !== key), { book: work, weight: action === "like" ? 2 : -2 }].slice(-12);
      signal.throwIfAborted();
      if (!next.length) { setMessage("还没有近期阅读记录。可以选一本书，再点“多看这类”。"); return; }
      const books = pool.current.length ? pool.current : await publicPool(signal);
      signal.throwIfAborted();
      pool.current = books;
      const visited = new Set(seen.current).add(key);
      const choice = nextBookChoice(books, next, visited, work, turn.current + 1);
      if (!choice) {
        setMessage(preferences.length ? "这批书已看完。清除偏好后可重新选书。" : "暂时没有其他合适的书。");
        return;
      }
      turn.current++;
      seen.current = visited;
      setPreferences(next);
      setCurrent(choice);
    } catch {
      if (!controller.signal.aborted) setMessage("未能更新书目，请稍后重试。");
    } finally {
      if (request.current === controller) { request.current = null; setBusy(false); }
    }
  }

  return <section className="home-recommendation-c" aria-labelledby="home-recommendation-title">
    <div className="home-recommendation-art"><span aria-hidden="true" />
      <Link key={work.id} href={`/works/${work.slug}`} aria-label={`查看《${work.title}》`}><BookCover work={work} size="large" /></Link>
    </div>
    <div className="home-recommendation-copy">
      <h2 id="home-recommendation-title">{preferences.length ? current.reason ? `相关 · ${current.reason}` : "换个方向" : "选一本书"}</h2>
      <div aria-live="polite" aria-atomic="true" aria-busy={busy}>
        <div className="home-recommendation-text" key={work.id}>
          <h3><Link href={`/works/${work.slug}`}>{work.title}</Link></h3>
          <p className="home-recommendation-author">{[work.author, work.year].filter(Boolean).join(" · ")}</p>
          {work.summary && work.summary !== "馆藏简介待补充。" ? <p className="home-recommendation-description">{work.summary}</p> : null}
        </div>
      </div>
      <div className="home-recommendation-actions">
        <Link href={`/works/${work.slug}`}>查看本书 <ArrowRight size={16}/></Link>
        <button type="button" disabled={busy || (!preferences.length && works.length < 2)} onClick={() => void choose("next")}><Shuffle size={16}/>换一本</button>
        {!preview && <button type="button" disabled={busy} onClick={() => void choose("like")}>多看这类</button>}
        {!preview && <details data-action-menu className="home-choice-menu" data-menu-width="188">
          <summary>选书偏好 <ChevronDown size={15} aria-hidden="true" /></summary>
          <div data-menu-panel>
            <button type="button" disabled={busy} onClick={() => void choose("less")}>少看这类</button>
            {owner && <button type="button" disabled={busy} onClick={() => void choose("reading")}>参考近期阅读</button>}
            {preferences.length > 0 && <button type="button" onClick={reset}>清除本页偏好</button>}
          </div>
        </details>}
        {busy && <button type="button" onClick={reset}>取消</button>}
      </div>
      {(busy || message) && <p role="status">{busy ? "正在选书…" : message}</p>}
    </div>
  </section>;
}
