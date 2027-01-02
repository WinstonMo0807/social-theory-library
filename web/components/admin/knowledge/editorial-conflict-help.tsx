"use client";

import Link from "next/link";

/** Keep both editors open; never silently replace a form with a newer token. */
export function EditorialConflictHelp({ href, visible }: { href: string; visible: boolean }) {
  if (!visible) return null;
  return <div className="form-message" role="status">
    <p>已保留输入。请在新页面核对并保存。</p>
    <Link className="button secondary" href={href} target="_blank" rel="noopener noreferrer">在新标签页查看最新内容</Link>
  </div>;
}
