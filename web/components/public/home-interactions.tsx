"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { ArrowRight, BookOpen, Shuffle } from "lucide-react";
import { usePublicSession } from "@/components/public-session-provider";
import { ScholarPortrait } from "@/components/ui";
import { apiRequest, getServerSessionCredential, normalizePublicResourceUrl, subscribeToSessionChanges } from "@/lib/api";
import type { Scholar } from "@/lib/data";
import type { ApiWork } from "@/lib/api/public-catalog";
import type { LibraryTopic } from "@/lib/api/topics.types";
import type { HomeSection, HomeSections } from "@/lib/api/home.types";
import type { HomeLayoutPreview } from "@/lib/api/home.types";
import { HomeCuratedSection } from "./home-curated-section";

function EmptyDiscovery({ section, children }: { section?: HomeSection; children: ReactNode }) {
  return <div className="stl4-home-state" role={section?.status === "unavailable" ? "alert" : "status"}><BookOpen size={24} strokeWidth={1} /><p>{section?.status === "unavailable" ? section.message : children}</p>{section?.status === "unavailable" ? <Link href="/home">重新加载首页 <ArrowRight size={14} /></Link> : null}</div>;
}

export function HomeDiscoveryCards({ scholars, topics, sections, homeLayout }: { scholars: Scholar[]; topics: LibraryTopic[]; sections?: HomeSections; homeLayout?: HomeLayoutPreview | null }) {
  const [scholarOffset, setScholarOffset] = useState(0);
  const [topicOffset, setTopicOffset] = useState(0);
  const shownScholars = scholars.slice(scholarOffset).concat(scholars.slice(0, scholarOffset)).slice(0, 5);
  const shownTopics = topics.slice(topicOffset).concat(topics.slice(0, topicOffset)).slice(0, 5);
  // Advance a full row, with as little overlap as the public pool permits.
  const rotate = (count: number, current: number) => (current + 5) % count;
  return <>
    {homeLayout?.scholars != null ? <HomeCuratedSection area="scholars" cards={homeLayout.scholars}/> : <section className="stl4-home-section" data-edit-section="scholars" aria-labelledby="home-scholars">
      <header className="stl4-home-heading"><h2 id="home-scholars">学者聚焦</h2><div>{scholars.length > 5 ? <button type="button" onClick={() => setScholarOffset(current => rotate(scholars.length, current))}><Shuffle size={15} />换一组<span className="sr-only">学者</span></button> : null}<Link href="/scholars">查看全部 <ArrowRight size={15} /></Link></div></header>
      {shownScholars.length ? <div className="stl4-scholar-grid" aria-live="polite">{shownScholars.map(scholar => <Link href={`/scholars/${scholar.slug}`} key={scholar.slug} className="stl4-scholar-card"><ScholarPortrait scholar={scholar} /><div><h3>{scholar.name}</h3><p>{scholar.years}</p><p>{scholar.concerns.join("、") || scholar.school}</p><ArrowRight size={16} aria-hidden="true" /></div></Link>)}</div> : <EmptyDiscovery section={sections?.scholars}>还没有公开的学者档案。</EmptyDiscovery>}
    </section>}
    {homeLayout?.topics != null ? <HomeCuratedSection area="topics" cards={homeLayout.topics}/> : <section className="stl4-home-section" data-edit-section="topics" aria-labelledby="home-topics">
      <header className="stl4-home-heading"><h2 id="home-topics">探索主题</h2><div>{topics.length > 5 ? <button type="button" onClick={() => setTopicOffset(current => rotate(topics.length, current))}><Shuffle size={15} />换一组<span className="sr-only">主题</span></button> : null}<Link href="/topics">查看全部 <ArrowRight size={15} /></Link></div></header>
      {shownTopics.length ? <div className="stl4-topic-grid" aria-live="polite">{shownTopics.map(topic => <Link className="stl4-topic-card" href={`/topics/${topic.slug}`} key={topic.slug}>{topic.heroImage ? <img src={topic.heroImage} alt="" loading="lazy" /> : <div className="stl4-image-missing" aria-label="尚未提供主题配图"><BookOpen size={30} strokeWidth={1} /></div>}<div><h3>{topic.name}</h3><p>{topic.description}</p><ArrowRight size={16} aria-hidden="true" /></div></Link>)}</div> : <EmptyDiscovery section={sections?.topics}>还没有公开主题。</EmptyDiscovery>}
    </section>}
  </>;
}

type ProgressRow = { id: string; asset: string; current_page: number; progress_ratio: number; updated_at?: string; work: ApiWork | null };
export function HomeContinueReading({ reserveSpace = false }: { reserveSpace?: boolean }) {
  const { state: session, retry: retrySession } = usePublicSession();
  const userId = session.status === "authenticated" ? session.user?.id : undefined;
  const [result, setResult] = useState<{ owner: number; row?: ProgressRow; error?: string } | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [failedCover, setFailedCover] = useState("");
  useEffect(() => {
    if (userId === undefined) return;
    const controller = new AbortController();
    const unsubscribe = subscribeToSessionChanges(() => { controller.abort(); setResult(null); });
    apiRequest<{ results: ProgressRow[] }>("/reading/progress/", { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]), cache: "no-store" }, getServerSessionCredential(), false)
      .then(data => { if (!controller.signal.aborted) setResult({ owner: userId, row: data.results[0] }); })
      .catch(() => { if (!controller.signal.aborted) setResult({ owner: userId, error: "阅读进度暂时无法加载。" }); });
    return () => { controller.abort(); unsubscribe(); };
  }, [userId, attempt]);
  // Do not show the previous account's private row while a new session loads.
  if (userId === undefined || result?.owner !== userId || (!result.row && !result.error)) {
    if (!reserveSpace && userId === undefined) return null;
    if (session.status === "temporary_error" || session.status === "forbidden") {
      return <aside className="stl4-continue" role="status"><p>{session.status === "temporary_error" ? "阅读位置暂时无法核对。" : session.message}</p><button type="button" onClick={retrySession}>重新核对</button></aside>;
    }
    const loading = session.status === "loading" || (userId !== undefined && result?.owner !== userId);
    return <aside className="stl4-continue" aria-busy={loading}>
      <span className="stl4-continue-cover"><BookOpen size={24} aria-hidden="true" /></span>
      <div><span>继续阅读</span><p role="status">{loading ? "正在读取阅读位置…" : userId === undefined ? "登录后继续上次阅读。" : "尚无阅读记录。"}</p></div>
      {loading ? <span className="stl4-continue-placeholder" aria-hidden="true" /> : <Link href={userId === undefined ? "/login?next=%2Fhome" : "/explore/original"}>{userId === undefined ? "登录" : "浏览馆藏"}<ArrowRight size={16} /></Link>}
    </aside>;
  }
  if (result.error) return <aside className="stl4-continue" role="status"><p>{result.error}</p><button type="button" onClick={() => setAttempt(value => value + 1)}>重试</button></aside>;
  const row = result.row!;
  if (!row.work) return <aside className="stl4-continue"><p>上次读的版本暂不可用，已保留页码。</p><Link href="/account">查看读者中心</Link></aside>;
  const cover = row.work.cover;
  return <aside className="stl4-continue"><span className="stl4-continue-cover">{cover && failedCover !== cover ? <img src={normalizePublicResourceUrl(cover)} alt={`${row.work.title}封面`} width={44} height={64} onError={() => setFailedCover(cover)} /> : <BookOpen size={24} aria-label={cover ? "封面暂不可用" : "尚未提供封面"} />}</span><div><span>上次读到</span><h2>{row.work.title}</h2><p>PDF 第 {row.current_page} 页 · 进度 {Math.round(Math.min(1, Math.max(0, row.progress_ratio)) * 100)}%{row.updated_at && Number.isFinite(Date.parse(row.updated_at)) ? <> · <time dateTime={row.updated_at}>{new Date(row.updated_at).toLocaleDateString("zh-CN")}</time></> : null}</p></div><Link href={`/reader/${encodeURIComponent(row.asset)}?page=${row.current_page}`}>继续阅读 <ArrowRight size={16} /></Link></aside>;
}
