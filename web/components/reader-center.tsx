"use client";
import { SourceText } from "@/components/source-text";


import { confirmAction } from "@/lib/ui-dialog";


import { LoadingState } from "@/components/ui/loading-state";
import Link from "next/link";
import { ReaderBooklists } from "./research/reader-booklists";
import { CollectionLink } from "@/components/collection-link";
import {
  ArrowRight,
  Bookmark,
  BookOpen,
  CalendarDays,
  ChevronRight,
  Clock3,
  Download,
  FileText,
  FolderClosed,
  Heart,
  Highlighter,
  List,
  LogOut,
  LockKeyhole,
  Mail,
  Plus,
  RefreshCw,
  Settings,
  StickyNote,
} from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  apiRequest,
  subscribeToSessionChanges,
  classifyClientError,
  clearStoredSession,
  getServerSessionCredential,
  isUnauthenticatedError,
  logoutCurrentSession,
  type ClientErrorCategory,
} from "@/lib/api";
import { adaptApiWork as adaptWork } from "@/lib/public-data-adapters";
import type { ApiWork } from "@/lib/api/public-catalog";
import { readAllPages } from "@/lib/api/read-all-pages";
import { withPrivateOwner } from "@/lib/api/private-owner";
import { useSessionBootstrap } from "@/lib/use-session-bootstrap";
import { useActionGuard } from "@/lib/use-action-guard";
import { ActionButton, AsyncStatus, type ActionState } from "./action-feedback";
import { BookCard, BookCover, SectionHeading } from "./ui";
import { DisplayPreferences } from "./display-preferences";
import { ReaderOverview } from "./research/reader-overview";
import { ResearchCenterNav } from "./research/research-center-nav";
import { SaveTopicButton, useTopicSaveCommands } from "./save-topic-button";
import { ProfileAvatarEditor } from "./profile-avatar-editor";

const tabs = [
  [BookOpen, "概览"],
  [Heart, "收藏"],
  [Bookmark, "书签"],
  [Highlighter, "高亮与划线"],
  [StickyNote, "笔记"],
  [List, "书单"],
  [Clock3, "阅读历史"],
  [Mail, "荐书投稿"],
  [Settings, "账户设置"],
] as const;

type ProgressSnapshot = {
  id: string;
  asset: string;
  current_page: number;
  progress_ratio: number;
  updated_at: string;
};
type ProgressRow = ProgressSnapshot & { work: ApiWork };
type SavedRow = {
  id: string;
  work_data: ApiWork | null;
  reading_progress: ProgressSnapshot | null;
  created_at: string;
};
type SavedTopicRow = {
  id: string;
  topic: string;
  name: string;
  slug: string;
  description: string;
  created_at: string;
};
type AnnotationRow = {
  id: string;
  asset: string;
  work: ApiWork | null;
  kind: string;
  quote: string;
  body_text: string;
  selector: { page_index?: number };
  created_at: string;
};
type BookmarkRow = {
  id: string;
  asset: string;
  work: ApiWork | null;
  label: string;
  page: string;
  page_index: number;
  created_at: string;
};
type ReadingListRow = {
  id: string;
  title: string;
  description: string;
  items: { id: string; work: string; title: string }[];
};
type HistoryRow = {
  id: string;
  asset: string | null;
  issue?: string | null;
  article?: { id: string; title: string; href: string } | null;
  work: ApiWork | null;
  page_index: number;
  session_seconds: number;
  created_at: string;
};
type NoteGroupRow = {
  asset: string;
  work: ApiWork | null;
  note_count: number;
  latest_at: string;
  previews: AnnotationRow[];
};
type PlanItem = {
  id?: string;
  title?: string;
  status?: string;
  note?: string;
  reader_url?: string | null;
  available?: boolean;
};
type PlanRow = {
  id: string;
  status?: string;
  data?: { goal?: string; items?: PlanItem[]; generation_status?: string };
  updated_at: string;
};

type ReaderData = {
  progress: ProgressRow[];
  saved: SavedRow[];
  savedTopics: SavedTopicRow[];
  annotations: AnnotationRow[];
  bookmarks: BookmarkRow[];
  lists: ReadingListRow[];
  history: HistoryRow[];
  plans: PlanRow[];
};

type ReaderResourceKey = keyof ReaderData | "noteGroups";
type ReaderResourceError = {
  label: string;
  message: string;
  category: ClientErrorCategory;
};

const emptyData: ReaderData = {
  progress: [],
  saved: [],
  savedTopics: [],
  annotations: [],
  bookmarks: [],
  lists: [],
  history: [],
  plans: [],
};

export function ReaderCenter() {
  const bootstrap = useSessionBootstrap();
  const params = useSearchParams();
  const key = bootstrap.state.status === "authenticated" ? String(bootstrap.state.user?.id) : bootstrap.state.status;
  return params.get("section") === "lists" && !bootstrap.state.user?.library_offline ? <ReaderBooklists /> : <ReaderCenterWorkspace key={key} bootstrap={bootstrap} />;
}

function ReaderCenterWorkspace({ bootstrap }: { bootstrap: ReturnType<typeof useSessionBootstrap> }) {
  const searchParams = useSearchParams();
  const router = useRouter();
  const { state: session, retry: retrySession } = bootstrap;
  const requests = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    requests.current = controller;
    const unsubscribe = subscribeToSessionChanges(() => controller.abort());
    return () => { controller.abort(); unsubscribe(); };
  }, []);
  async function privateRequest<T>(path: string, options: RequestInit = {}, credential?: string | null): Promise<T> {
    const owner = session.user?.id;
    const controller = requests.current;
    if (session.status !== "authenticated" || owner === undefined || !controller || controller.signal.aborted) throw new Error("登录账户需要重新确认。");
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(30000), ...(options.signal ? [options.signal] : [])]);
    const headers = new Headers(options.headers);
    headers.set("X-Reader-Owner", String(owner));
    return withPrivateOwner(String(owner), () => apiRequest<T>(path, { ...options, headers, signal, cache: "no-store" }, credential), signal);
  }
  const topicCommands = useTopicSaveCommands(session.status === "authenticated" && session.user ? String(session.user.id) : null);
  const section = searchParams.get("section");
  const offline = Boolean(session.user?.library_offline);
  const archiveView = !offline && searchParams.get("view") === "archive" && !section;
  const [selectedTab, selectTab] = useState<{ section: string | null; label: string } | null>(null);
  const active = selectedTab?.section === section ? selectedTab.label : offline ? (section === "saved" ? "收藏" : section === "notes" ? "笔记" : "阅读历史") : section === "lists" ? "书单" : section === "settings" ? "账户设置" : section === "history" ? "阅读历史" : section === "saved" ? "收藏" : section === "submissions" ? "荐书投稿" : "概览";
  const setActive = (label: string) => { if (offline) selectTab({section,label}); else if (label === "书单") router.push("/account/collections"); else if (["笔记", "书签", "高亮与划线"].includes(label)) router.push(`/account/notes?kind=${label === "书签" ? "bookmark" : label === "高亮与划线" ? "excerpt" : "note"}`); else selectTab({ section, label }); };
  const [profile, setProfile] = useState<{ display_name: string; email: string } | null>(null);
  const [readerData, setReaderData] = useState<ReaderData>(emptyData);
  const [noteGroups, setNoteGroups] = useState<NoteGroupRow[]>([]);
  const [resourcesLoading, setResourcesLoading] = useState(true);
  const [dataOwnerId, setDataOwnerId] = useState<number | null>(null);
  const [resourceErrors, setResourceErrors] = useState<Partial<Record<ReaderResourceKey, ReaderResourceError>>>({});
  const [resourceAttempt, setResourceAttempt] = useState(0);
  const [submissionTitle, setSubmissionTitle] = useState("");
  const [submissionNote, setSubmissionNote] = useState("");
  const [message, setMessage] = useState("");
  const [messageState, setMessageState] = useState<ActionState>("idle");
  const [profileName, setProfileName] = useState("");
  const { pendingAction, startAction, finishAction } = useActionGuard();

  function beginReaderAction(key: string, pendingMessage: string) {
    if (!startAction(key)) return false;
    setMessage(pendingMessage);
    setMessageState("pending");
    return true;
  }

  function finishReaderAction(key: string, state: Exclude<ActionState, "idle" | "pending">, nextMessage: string) {
    setMessage(nextMessage);
    setMessageState(state);
    finishAction(key);
  }

  useEffect(() => {
    if (session.status === "unauthenticated") {
      window.location.replace("/login?next=/account");
    }
  }, [session.status]);

  useEffect(() => {
    let mounted = true;
    Promise.resolve().then(() => {
      if (!mounted) return;
      if (session.status !== "authenticated" || !session.user) {
        setProfile(null);
        return;
      }
      setProfile({
        display_name: session.user.display_name,
        email: session.user.email,
      });
      setProfileName(session.user.display_name);
    });
    return () => {
      mounted = false;
    };
  }, [session.status, session.user]);

  useEffect(() => {
    if (active === "概览" || session.status !== "authenticated" || !session.user) return;
    const credential = getServerSessionCredential();
    if (!credential) return;
    const owner = String(session.user.id);
    const controller = new AbortController();
    let mounted = true;
    Promise.resolve().then(() => {
      if (!mounted) return;
      setResourcesLoading(true);
      setResourceErrors({});
    });

    const requests: Promise<{ key: ReaderResourceKey; label: string; results: unknown[] }>[] = [
      readAllPages<ProgressRow>("/reading/progress/", credential, controller.signal, owner)
        .then((results) => ({ key: "progress", label: "阅读进度", results })),
      readAllPages<SavedRow>("/reading/saved/", credential, controller.signal, owner)
        .then((results) => ({ key: "saved", label: "文献收藏", results })),
      (offline ? Promise.resolve([]) : readAllPages<SavedTopicRow>("/reading/saved-topics/", credential, controller.signal, owner))
        .then((results) => ({ key: "savedTopics", label: "主题收藏", results })),
      readAllPages<AnnotationRow>("/reading/annotations/", credential, controller.signal, owner)
        .then((results) => ({ key: "annotations", label: "高亮与笔记", results })),
      readAllPages<NoteGroupRow>("/reading/annotations/note-groups/", credential, controller.signal, owner)
        .then((results) => ({ key: "noteGroups", label: "作品笔记", results })),
      readAllPages<BookmarkRow>("/reading/bookmarks/", credential, controller.signal, owner)
        .then((results) => ({ key: "bookmarks", label: "书签", results })),
      (offline ? Promise.resolve([]) : readAllPages<ReadingListRow>("/reading/lists/", credential, controller.signal, owner))
        .then((results) => ({ key: "lists", label: "书单", results })),
      readAllPages<HistoryRow>("/reading/history/", credential, controller.signal, owner)
        .then((results) => ({ key: "history", label: "阅读历史", results })),
      (offline ? Promise.resolve([]) : readAllPages<PlanRow>("/reading/reading-plans/", credential, controller.signal, owner))
        .then((results) => ({ key: "plans", label: "阅读计划", results })),
    ];

    Promise.allSettled(requests).then((results) => {
      if (!mounted) return;
      const nextData: ReaderData = {
        progress: [],
        saved: [],
        savedTopics: [],
        annotations: [],
        bookmarks: [],
        lists: [],
        history: [],
        plans: [],
      };
      let nextNoteGroups: NoteGroupRow[] = [];
      const nextErrors: Partial<Record<ReaderResourceKey, ReaderResourceError>> = {};
      let sessionExpired = false;

      results.forEach((result, index) => {
        if (result.status === "fulfilled") {
          const { key, results: rows } = result.value;
          switch (key) {
            case "progress": nextData.progress = rows as ProgressRow[]; break;
            case "saved": nextData.saved = rows as SavedRow[]; break;
            case "savedTopics": nextData.savedTopics = rows as SavedTopicRow[]; break;
            case "annotations": nextData.annotations = rows as AnnotationRow[]; break;
            case "noteGroups": nextNoteGroups = rows as NoteGroupRow[]; break;
            case "bookmarks": nextData.bookmarks = rows as BookmarkRow[]; break;
            case "lists": nextData.lists = rows as ReadingListRow[]; break;
            case "history": nextData.history = rows as HistoryRow[]; break;
            case "plans": nextData.plans = rows as PlanRow[]; break;
          }
          return;
        }
        if (isUnauthenticatedError(result.reason)) {
          sessionExpired = true;
          return;
        }
        const key = ["progress", "saved", "savedTopics", "annotations", "noteGroups", "bookmarks", "lists", "history", "plans"][index] as ReaderResourceKey;
        const labels = ["阅读进度", "文献收藏", "主题收藏", "高亮与笔记", "作品笔记", "书签", "书单", "阅读历史", "阅读计划"];
        nextErrors[key] = {
          label: labels[index],
          message: result.reason instanceof Error ? result.reason.message : "内容暂时无法读取。",
          category: classifyClientError(result.reason, "resource"),
        };
      });

      if (sessionExpired) {
        clearStoredSession();
        window.location.replace("/login?next=/account");
        return;
      }
      setReaderData(nextData);
      setDataOwnerId(session.user?.id ?? null);
      setNoteGroups(nextNoteGroups);
      setResourceErrors(nextErrors);
    }).finally(() => {
      if (mounted) setResourcesLoading(false);
    });

    return () => {
      mounted = false;
      controller.abort();
    };
  }, [active, offline, resourceAttempt, session.status, session.user]);


  async function logout() {
    const actionKey = "logout";
    if (!beginReaderAction(actionKey, "正在退出登录……")) return;
    try {
      await logoutCurrentSession(session.user ? String(session.user.id) : undefined);
      finishReaderAction(actionKey, "success", "已退出登录，正在返回书库首页……");
      router.push("/home");
    } catch (error) {
      finishReaderAction(actionKey, "error", error instanceof Error ? error.message : "退出登录失败。");
    }
  }

  async function submitRecommendation(event: FormEvent) {
    event.preventDefault();
    const token = getServerSessionCredential();
    if (!token) return;
    const actionKey = "submit-recommendation";
    if (!beginReaderAction(actionKey, "正在准备投稿邮件……")) return;
    try {
      const result = await privateRequest<{ detail: string; mailto: string; email: string }>(
        "/reading/submit/",
        {
          method: "POST",
          body: JSON.stringify({ title: submissionTitle, note: submissionNote }),
        },
        token,
      );
      finishReaderAction(actionKey, "success", result.detail);
      if (!result.mailto.startsWith("mailto:")) throw new Error("投稿邮件链接无效，请稍后重试。");
      window.location.assign(result.mailto);
    } catch (error) {
      finishReaderAction(actionKey, "error", error instanceof Error ? error.message : "投稿邮件发送失败。");
    }
  }

  async function exportReaderData() {
    const token = getServerSessionCredential();
    if (!token || session.status !== "authenticated" || !session.user) return;
    const actionKey = "export-reader-data";
    if (!beginReaderAction(actionKey, "正在导出个人数据……")) return;
    try {
      const payload = await privateRequest<Record<string, unknown>>("/reading/export/", { cache: "no-store" }, token);
      const blob = new Blob([JSON.stringify(payload, null, 2)], {
        type: "application/json;charset=utf-8",
      });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `社会理论书库-个人数据-${new Date().toISOString().slice(0, 10)}.json`;
      link.click();
      URL.revokeObjectURL(url);
      finishReaderAction(actionKey, "success", "个人数据文件已准备，已开始下载。");
    } catch (error) {
      finishReaderAction(actionKey, "error", error instanceof Error ? error.message : "个人数据导出失败。");
    }
  }

  async function deleteRecord(kind: "saved" | "annotations" | "bookmarks", id: string) {
    const token = getServerSessionCredential();
    const owner = session.user?.id;
    if (!token || owner === undefined) return;
    if (!(await confirmAction("确定删除这条个人阅读记录吗？"))) return;
    const actionKey = `delete-record:${kind}:${id}`;
    if (!beginReaderAction(actionKey, "正在删除个人阅读记录……")) return;
    try {
      await privateRequest(`/reading/${kind}/${id}/`, { method: "DELETE" }, token);
      setReaderData((current) => ({
        ...current,
        saved: kind === "saved" ? current.saved.filter((item) => item.id !== id) : current.saved,
        annotations: kind === "annotations" ? current.annotations.filter((item) => item.id !== id) : current.annotations,
        bookmarks: kind === "bookmarks" ? current.bookmarks.filter((item) => item.id !== id) : current.bookmarks,
      }));
      if (kind === "annotations") {
        const groups = await readAllPages<NoteGroupRow>(
          "/reading/annotations/note-groups/",
          token,
          requests.current?.signal,
          String(owner),
        );
        setNoteGroups(groups);
      }
      finishReaderAction(actionKey, "success", "个人阅读记录已删除。");
    } catch (error) {
      finishReaderAction(actionKey, "error", error instanceof Error ? error.message : "删除失败。");
    }
  }

  async function updateProfile(event: FormEvent) {
    event.preventDefault();
    const token = getServerSessionCredential();
    if (!token) return;
    const actionKey = "update-profile";
    if (!beginReaderAction(actionKey, "正在保存显示名称……")) return;
    try {
      const updated = await privateRequest<{ display_name: string; email: string }>(
        "/auth/me/",
        { method: "PATCH", body: JSON.stringify({ display_name: profileName }) },
        token,
      );
      setProfile(updated);
      finishReaderAction(actionKey, "success", "显示名称已更新。");
    } catch (error) {
      finishReaderAction(actionKey, "error", error instanceof Error ? error.message : "账户更新失败。");
    }
  }

  if (["unknown", "loading", "unauthenticated"].includes(session.status)) {
    return (
      <div className="account-loading">
        <LoadingState variant="screen">{session.status === "unauthenticated" ? "登录已过期，正在转到登录页…" : "正在核对登录状态…"}</LoadingState>
      </div>
    );
  }

  if (session.status === "forbidden") {
    return (
      <div className="account-loading" data-error-category={session.errorCategory}>
        <strong>当前账户不能访问读者中心</strong>
        <p>{session.message}</p>
        <Link href="/home">返回书库首页</Link>
      </div>
    );
  }

  if (session.status === "temporary_error") {
    return (
      <div className="account-loading" data-error-category={session.errorCategory}>
        <strong>认证服务暂时不可用</strong>
        <p>{session.message}</p>
        <button type="button" onClick={retrySession}><RefreshCw size={15} />重试登录状态</button>
      </div>
    );
  }

  if (!profile || (active !== "概览" && dataOwnerId !== session.user?.id)) {
    return <div className="account-loading"><LoadingState variant="screen">正在读取账户资料…</LoadingState></div>;
  }

  const user = profile;

  return (
    <div className="reader-center" data-archive={archiveView||undefined}>{archiveView?<aside className="reader-archive-nav"><h2>我的资料</h2><nav aria-label="研究档案导航">{[["/account?view=archive","研究档案"],["/account/notes","我的笔记"],["/account/collections","阅读书单"],["/account/plans","研究计划"],["/account/research","问题列表"],["/account?section=history","最近浏览"]].map(([href,label])=><Link key={href} href={href} aria-current={label==="研究档案"?"page":undefined}>{label==="研究档案"?<FolderClosed size={16}/>:label==="我的笔记"?<StickyNote size={16}/>:label==="阅读书单"?<BookOpen size={16}/>:label==="研究计划"?<CalendarDays size={16}/>:label==="最近浏览"?<Clock3 size={16}/>:<FileText size={16}/>}<span>{label}</span></Link>)}</nav><h2>账号与设置</h2><nav aria-label="账户与资料"><Link href="/account?section=settings"><Settings size={16}/>个人资料</Link><Link href="/account/settings/privacy"><LockKeyhole size={16}/>数据管理</Link></nav></aside>:null}
      <div className="account-content">
        <nav className="reader-center-breadcrumb" aria-label="面包屑"><Link href="/home">首页</Link><ChevronRight size={12} /><span>{archiveView?"我的资料与研究档案":"读者中心"}</span></nav>
        <header className="reader-center-heading">
          <div><h1>{archiveView?"我的资料":active === "概览" ? "继续你的阅读与研究" : active} {!archiveView?<small className="reader-center-private"><LockKeyhole size={15} />仅本人可见</small>:null}</h1>{active === "概览" ? <p>{archiveView?"回到保存的问题、材料和笔记。":"从上次停下的地方继续。"}</p> : null}</div>
          {!archiveView && !offline?<div className="reader-center-heading-actions">
            <details data-action-menu className="reader-center-mobile-create"><summary><Plus size={17}/>新建研究 <ChevronRight size={15}/></summary><div data-menu-panel><Link href="/explore/opinions">新建研究</Link><Link href="/explore/original">新建笔记</Link><Link href="/account/plans">新建计划</Link></div></details>
            <div className="reader-center-create-links" aria-label="创建资料">
              <Link href="/explore/opinions"><Plus size={18} />新建研究</Link>
              <Link href="/explore/original"><FileText size={18} />新建笔记</Link>
              <Link href="/account/plans"><CalendarDays size={18} />新建计划</Link>
            </div>
          </div>:null}
        </header>
        {offline && session.user?.capabilities?.includes("can_edit_metadata") && <Link href="/admin/library">编辑馆藏书目 <ArrowRight size={14} /></Link>}
        {offline ? <p className="form-message" role="status">馆内设备暂时离线。这里显示已同步的文献和阅读记录，新增和修改会在设备恢复后回传。</p> : active !== "概览" ? <ResearchCenterNav active={active === "书单" ? "lists" : undefined} counts={{ notes: resourceErrors.noteGroups ? undefined : noteGroups.length, plans: resourceErrors.plans ? undefined : readerData.plans.length, lists: resourceErrors.lists ? undefined : readerData.lists.length }} /> : null}
        <section data-content-section className="reader-account-navigation" aria-label="阅读资料与账户"><header data-section-heading>阅读资料</header><nav aria-label="阅读资料">{tabs.filter(([, label]) => offline ? ["收藏","笔记","书签","高亮与划线","阅读历史"].includes(label) : !["笔记", "书单", "账户设置"].includes(label)).map(([Icon, label]) => <button className={active === label ? "active" : ""} type="button" key={label} onClick={() => setActive(label)}><Icon size={15} />{label}</button>)}</nav><div className="reader-center-user">{!offline && <button type="button" onClick={() => setActive("账户设置")} aria-current={active === "账户设置" ? "page" : undefined}><Settings size={15} />账户设置</button>}<span>{user.display_name}</span><small>{user.email}</small><ActionButton type="button" state={pendingAction === "logout" ? "pending" : "idle"} pendingLabel="正在退出" disabled={Boolean(pendingAction) && pendingAction !== "logout"} onClick={() => void logout()}><LogOut size={14} /> 退出</ActionButton></div></section>
        {Array.from(topicCommands.memory.current.entries()).filter(([id, operation]) => operation.owner === String(session.user?.id) && (active !== "收藏" || !readerData.savedTopics.some(row => row.topic === id))).map(([id]) => <section key={id} className="form-message"><p>上次收藏尚未确认，请查看处理结果。</p><SaveTopicButton topicId={id} commands={topicCommands} onChange={() => setResourceAttempt(value => value + 1)} /></section>)}

        {active !== "概览" && resourcesLoading ? <LoadingState className="form-message" role="status">正在读取个人阅读资料……</LoadingState> : null}
        {active !== "概览" && Object.keys(resourceErrors).length ? (
          <section className="form-message error" role="status" data-error-category="resource_error">
            <strong>部分内容暂时无法加载</strong>
            <ul>
              {Object.entries(resourceErrors).map(([key, error]) => (
                <li key={key} data-error-category={error?.category}>{error?.label}：{error?.message}</li>
              ))}
            </ul>
            <button type="button" onClick={() => setResourceAttempt((value) => value + 1)}>
              <RefreshCw size={15} />重试未完成的内容
            </button>
          </section>
        ) : null}

        {active === "概览" ? <ReaderOverview ownerId={String(session.user!.id)} archive={archiveView} /> : null}

        {active === "收藏" ? (
          <DataPanel title="收藏">
            {readerData.saved.map((saved) => {
              const work = saved.work_data ? adaptWork(saved.work_data) : null;
              const progress = work ? saved.reading_progress : null;
              return (
                <div className="reader-saved-row" key={saved.id}>
                  {work ? <BookCard work={work} dense /> : <p>来源暂不可用。收藏记录保留，可由你移除。</p>}
                  <span className="reader-saved-actions">
                    {progress ? (
                      <CollectionLink href={`/reader/${progress.asset}?page=${progress.current_page}`}>
                        第 {progress.current_page} 页继续 <ArrowRight size={14} />
                      </CollectionLink>
                    ) : null}
                    <ActionButton type="button" state={pendingAction === `delete-record:saved:${saved.id}` ? "pending" : "idle"} pendingLabel="移除中" disabled={Boolean(pendingAction) && pendingAction !== `delete-record:saved:${saved.id}`} onClick={() => void deleteRecord("saved", saved.id)}>移除收藏</ActionButton>
                  </span>
                </div>
              );
            })}
            {readerData.savedTopics.map((topic) => (
              <article className="reader-data-row" key={topic.id}>
                <Bookmark size={17} />
                <div><strong>{topic.name}</strong><p>{topic.description || "馆藏主题"}</p></div>
                <span className="reader-data-actions">
                  {topic.slug ? <Link href={`/topics/${topic.slug}`}>打开 <ArrowRight size={14} /></Link> : <span>来源当前不可用</span>}
                  <SaveTopicButton topicId={topic.topic} commands={topicCommands} onChange={saved => { if (!saved) setReaderData(current => ({ ...current, savedTopics: current.savedTopics.filter(item => item.id !== topic.id) })); }} />
                </span>
              </article>
            ))}
            {!readerData.saved.length && !readerData.savedTopics.length ? <p className="empty-state">{offline ? "已同步的文献中暂无收藏。" : "你还没有收藏文献或主题。"}</p> : null}
          </DataPanel>
        ) : null}

        {active === "书签" ? (
          <DataPanel title="书签">
            {readerData.bookmarks.map((item) => (
              <article className="reader-data-row" key={item.id}>
                <Bookmark size={17} />
                <div><strong>{(item.work ? adaptWork(item.work).title : "来源当前不可用")}</strong><p>{item.label || "页面书签"}</p></div>
                <span className="reader-data-actions"><CollectionLink href={`/reader/${item.asset}?page=${item.page_index}`}>打开 <ArrowRight size={14} /></CollectionLink><ActionButton type="button" state={pendingAction === `delete-record:bookmarks:${item.id}` ? "pending" : "idle"} pendingLabel="删除中" disabled={Boolean(pendingAction) && pendingAction !== `delete-record:bookmarks:${item.id}`} onClick={() => void deleteRecord("bookmarks", item.id)}>删除</ActionButton></span>
              </article>
            ))}
            {!readerData.bookmarks.length ? <p className="empty-state">你还没有保存书签。</p> : null}
          </DataPanel>
        ) : null}

        {active === "高亮与划线" ? (
          <DataPanel title="高亮与划线">
            {readerData.annotations
              .filter((item) => item.kind !== "note")
              .map((item) => (
                <article className="reader-data-row" key={item.id}>
                  <Highlighter size={17} />
                  <div><strong>{(item.work ? adaptWork(item.work).title : "来源当前不可用")}</strong><blockquote><SourceText text={(item.quote || "未保存引文") || ""} /></blockquote>{item.body_text ? <p>{item.body_text}</p> : null}</div>
                  <span className="reader-data-actions"><CollectionLink href={`/reader/${item.asset}?page=${item.selector.page_index ?? 1}&focus=${item.id}`}>打开 <ArrowRight size={14} /></CollectionLink><ActionButton type="button" state={pendingAction === `delete-record:annotations:${item.id}` ? "pending" : "idle"} pendingLabel="删除中" disabled={Boolean(pendingAction) && pendingAction !== `delete-record:annotations:${item.id}`} onClick={() => void deleteRecord("annotations", item.id)}>删除</ActionButton></span>
                </article>
              ))}
          </DataPanel>
        ) : null}

        {active === "笔记" ? (
          <DataPanel title="笔记">
            {offline && <Link href="/account/notes">检索与编辑笔记、摘录和书签 <ArrowRight size={14} /></Link>}
            {noteGroups.map((group) => {
              const work = group.work ? adaptWork(group.work) : null;
              return (
                <article className="reader-note-book" key={group.asset}>
                  <header>
                    {work ? <BookCover work={work} size="small" /> : null}
                    <div>
                      <strong>{work?.title || "来源当前不可用"}</strong>
                      <p>{work?.author || "作者待核对"} · {group.note_count} 条笔记</p>
                      <small>最近记录于 {new Date(group.latest_at).toLocaleString("zh-CN", { timeZone: "Asia/Hong_Kong" })}</small>
                    </div>
                    <Link href={`/account/notes/${group.asset}`}>查看全部 <ArrowRight size={14} /></Link>
                  </header>
                  <div className="reader-note-previews">
                    {group.previews.map((item) => (
                      <article key={item.id}>
                        <small>第 {item.selector.page_index ?? 1} 页 · {new Date(item.created_at).toLocaleString("zh-CN", { timeZone: "Asia/Hong_Kong" })}</small>
                        <blockquote><SourceText text={(item.quote || "未保存所选原文") || ""} /></blockquote>
                        <p>{item.body_text || "这条笔记没有补充文字。"}</p>
                        <span className="reader-data-actions">
                          <CollectionLink href={`/reader/${item.asset}?page=${item.selector.page_index ?? 1}&focus=${item.id}`}>打开原页 <ArrowRight size={13} /></CollectionLink>
                          <ActionButton type="button" state={pendingAction === `delete-record:annotations:${item.id}` ? "pending" : "idle"} pendingLabel="删除中" disabled={Boolean(pendingAction) && pendingAction !== `delete-record:annotations:${item.id}`} onClick={() => void deleteRecord("annotations", item.id)}>删除</ActionButton>
                        </span>
                      </article>
                    ))}
                  </div>
                </article>
              );
            })}
            {!noteGroups.length ? <p className="empty-state">你还没有保存笔记。</p> : null}
          </DataPanel>
        ) : null}

        {active === "阅读历史" ? (
          <DataPanel title="阅读历史">
            {readerData.history.map((item) => (
              <article className="reader-data-row" key={item.id}>
                <Clock3 size={17} />
                <div><strong>{item.article?.title || (item.work ? adaptWork(item.work).title : "来源当前不可用")}</strong><p>{item.issue ? "专题文章" : `读到第 ${item.page_index} 页`}</p><small>{new Date(item.created_at).toLocaleString("zh-CN", { timeZone: "Asia/Hong_Kong" })}</small></div>
                {item.article ? <Link href={item.article.href}>继续 <ArrowRight size={14} /></Link> : item.asset && item.work ? <CollectionLink href={`/reader/${item.asset}?page=${item.page_index}`}>继续 <ArrowRight size={14} /></CollectionLink> : null}
              </article>
            ))}
            {!readerData.history.length ? <p className="empty-state">暂无阅读历史。</p> : null}
          </DataPanel>
        ) : null}

        {active === "荐书投稿" ? (
          <form className="submission-panel panel" onSubmit={submitRecommendation}>
            <SectionHeading title="通过邮箱荐书" />
            <p>这里不直接上传 PDF。填写信息后会打开你的邮件应用，由你确认后发送给管理员。</p>
            <label><span>文献题名</span><input value={submissionTitle} onChange={(event) => setSubmissionTitle(event.target.value)} required /></label>
            <label><span>推荐说明与合法来源</span><textarea rows={7} value={submissionNote} onChange={(event) => setSubmissionNote(event.target.value)} /></label>
            <ActionButton className="button" type="submit" state={pendingAction === "submit-recommendation" ? "pending" : "idle"} pendingLabel="正在准备邮件" disabled={Boolean(pendingAction) && pendingAction !== "submit-recommendation"}><Mail size={16} /> 发送投稿邮件</ActionButton>
          </form>
        ) : null}

        {active === "账户设置" ? (
          <DataPanel title="账户与数据">
            <article className="reader-data-row"><Settings size={17} /><div><strong>{user.display_name}</strong><p>{user.email}</p></div></article>
            <ProfileAvatarEditor owner={String(session.user!.id)} name={user.display_name} />
            <form className="profile-name-form" onSubmit={updateProfile}><label><span>显示名称</span><input value={profileName} onChange={(event) => setProfileName(event.target.value)} required /></label><ActionButton className="button secondary" type="submit" state={pendingAction === "update-profile" ? "pending" : "idle"} pendingLabel="正在保存" disabled={Boolean(pendingAction) && pendingAction !== "update-profile"}>保存名称</ActionButton></form>
            <DisplayPreferences />
            <p>邮箱验证：{session.user?.email_verified_at ? "已验证" : "尚未验证"}。邮箱用于账户恢复，验证不会改变私人资料的访问范围。</p>
            {!session.user?.email_verified_at ? <Link className="button secondary" href="/verify-email?next=%2Faccount%3Fsection%3Dsettings">验证邮箱</Link> : null}
            <Link className="button secondary" href="/reset-password">重置密码</Link>
            <Link className="button secondary" href="/account/settings/privacy"><Settings size={16} /> 隐私与资料</Link>
            <Link className="button secondary" href="/account/settings/privacy/export"><Download size={16} /> 按类别导出与删除资料</Link>
            <Link className="button secondary" href="/account/source-updates"><RefreshCw size={16} /> 来源更新</Link>
            <Link className="button secondary" href="/explore?mode=ask"><Settings size={16} /> 个人模型服务与书库问答</Link>
            <ActionButton className="button secondary" type="button" state={pendingAction === "export-reader-data" ? "pending" : "idle"} pendingLabel="正在导出" disabled={Boolean(pendingAction) && pendingAction !== "export-reader-data"} onClick={() => void exportReaderData()}><Download size={16} /> 导出个人数据</ActionButton>
          </DataPanel>
        ) : null}
        {message ? <AsyncStatus className="reader-center-message" state={messageState} message={message} /> : null}
      </div>
    </div>
  );
}

function DataPanel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="account-empty account-data-panel panel">
      <FileText size={22} />
      <h2>{title}</h2>
      <div>{children}</div>
    </section>
  );
}
