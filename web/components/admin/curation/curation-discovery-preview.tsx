"use client";

import styles from "@/app/explore/opinions/viewpoint-search.module.css";

/** Preview only the public editorial field. Private notes are never accepted. */
export function CurationDiscoveryPreview({ sourceTitle, subjectTitle, reason }: {
  sourceTitle: string; subjectTitle?: string; reason: string;
}) {
  return <section data-content-section className="curation-discovery-preview">
    <header data-section-heading>观点检索中的策展卡片</header>
    <p className={styles.help}>写清这本书适合讨论什么问题。发布后可按推荐文字检索，编辑备注仅后台可见。</p>
    {reason.trim() ? <article className={styles.curationCard}>
      <span className={styles.sourceTag}>策展推荐 · 当前输入预览</span>
      <h3>{subjectTitle || sourceTitle || "尚未填写标题"}</h3>
      <p>{reason}</p>
      <small>来源：{sourceTitle || "尚未选择阅读路径"}</small>
      <small>仅预览本次输入。发布和索引状态请另行核对。</small>
    </article> : <p className={styles.help}>填写推荐理由后即可预览。</p>}
  </section>;
}
