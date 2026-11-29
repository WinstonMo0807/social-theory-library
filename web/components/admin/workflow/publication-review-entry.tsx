"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { apiRequest, getServerSessionCredential } from "@/lib/api";
import { withPrivateOwner } from "@/lib/api/private-owner";
import { useAdminSession } from "@/lib/admin-session";
import { PublicationLedger } from "./publication-ledger";

type PublicationItem = {
  itemId: string;
  objectKind: string;
  backHref: string;
  view?: "desk" | "review";
};

export function PublicationReviewEntry(props: PublicationItem) {
  const user = useAdminSession();
  const owner = user ? String(user.id) : "";
  if (!owner) return <p role="status">正在确认登录身份…</p>;
  return <PublicationItemReview key={JSON.stringify([owner, props.objectKind, props.itemId])} {...props} owner={owner} />;
}

function PublicationItemReview({ itemId, objectKind, backHref, view = "review", owner }: PublicationItem & { owner: string }) {
  const valid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(itemId);
  const [edition, setEdition] = useState("");
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (objectKind !== "upload" || !valid) return;
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]);
    void withPrivateOwner(owner, () => apiRequest<{ context: { edition_id?: string | null } }>(
      `/catalog/admin/intake/${itemId}/`,
      { signal, headers: { "X-Editor-Owner": owner } },
      getServerSessionCredential(),
    ), signal).then(value => {
      if (controller.signal.aborted) return;
      const id = value.context.edition_id;
      if (id) setEdition(id);
      else setError("这份收件还没有出版版本。请返回收件页，先完成编目。");
    }).catch(() => {
      if (!controller.signal.aborted) setError("暂时读不到这份收件。请重试，或返回收件页查看。");
    });
    return () => controller.abort();
  }, [itemId, objectKind, owner, valid, attempt]);

  if (!valid || !["upload", "edition"].includes(objectKind)) {
    return <section className="admin-page" role="alert"><h1>找不到要发布的条目</h1><Link href={backHref}>返回原工作页</Link></section>;
  }
  const editionId = objectKind === "edition" ? itemId : edition;
  if (editionId) return <PublicationLedger editionId={editionId} backHref={backHref} view={view} />;
  return (
    <section className="admin-page">
      <h1>发布前检查</h1>
      <p role={error ? "alert" : "status"}>{error || "正在查找这份收件的出版版本…"}</p>
      {error && <button type="button" onClick={() => { setError(""); setAttempt(value => value + 1); }}>重试</button>}
      <Link href={`/admin/intake/${encodeURIComponent(itemId)}`}>返回收件编目</Link>
      <Link href={backHref}>返回原工作页</Link>
    </section>
  );
}
