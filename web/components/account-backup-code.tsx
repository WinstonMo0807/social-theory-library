"use client";

import { KeyRound } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { apiRequest, getServerSessionCredential, subscribeToSessionChanges } from "@/lib/api";
import type { components } from "@/lib/api/generated/schema";
import { useUnsavedForm } from "@/lib/use-unsaved-form";

type Receipt = components["schemas"]["BackupCodeOutput"];

export function AccountRecoverySettings({ owner, verified }: { owner: string; verified: boolean }) {
  const [mail, setMail] = useState<boolean | null>(null);
  useEffect(() => {
    const request = new AbortController();
    apiRequest<components["schemas"]["AuthEntryOutput"]>("/auth/login/", {
      cache: "no-store", signal: AbortSignal.any([request.signal, AbortSignal.timeout(12000)]),
    }).then(entry => { if (!request.signal.aborted) setMail(entry.email_delivery_available === true); })
      .catch(() => { /* Keep the recovery code available when the mail status is unknown. */ });
    return () => request.abort();
  }, []);
  return <section className="account-backup" aria-labelledby="recovery-heading">
    <div>
      <h3 id="recovery-heading"><KeyRound aria-hidden="true" size={19} />账号找回</h3>
      <p>{verified ? "邮箱已验证。" : "邮箱尚未验证。"}{mail ? "可用注册邮箱接收六位验证码，10 分钟内有效。查看用户名不会更改密码。" : mail === false ? "邮件服务暂不可用，请提前保存一次性恢复码。" : null}</p>
      {mail && !verified ? <Link href="/verify-email?next=%2Faccount%3Fsection%3Dsettings">验证邮箱</Link> : null}
      <Link href="/reset-password?next=%2Faccount%3Fsection%3Dsettings">找回账号或密码</Link>
    </div>
    <div><h4>一次性恢复码</h4><AccountBackupCode owner={owner} /></div>
  </section>;
}

function AccountBackupCode({ owner }: { owner: string }) {
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const current = useRef<AbortController | null>(null);
  const form = useRef<HTMLFormElement>(null);
  useUnsavedForm(Boolean(receipt || busy), false);
  useEffect(() => {
    const clear = () => {
      current.current?.abort();
      current.current = null;
      form.current?.reset();
      setReceipt(null);
      setBusy(false);
      setError("");
    };
    const unsubscribe = subscribeToSessionChanges(clear);
    window.addEventListener("pagehide", clear);
    return () => { unsubscribe(); current.current?.abort(); window.removeEventListener("pagehide", clear); };
  }, [owner]);
  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (current.current) return;
    const password = new FormData(event.currentTarget).get("password");
    event.currentTarget.reset();
    const request = new AbortController();
    current.current = request;
    setError(""); setBusy(true);
    try {
      const value = await apiRequest<Receipt>("/auth/recovery/code/", {
        method: "POST", signal: AbortSignal.any([request.signal, AbortSignal.timeout(30000)]),
        cache: "no-store", headers: { "X-Reader-Owner": owner }, body: JSON.stringify({ password }),
      }, getServerSessionCredential());
      if (!request.signal.aborted) setReceipt(value);
    } catch (reason) {
      if (!request.signal.aborted) setError(reason instanceof Error ? reason.message : "生成结果未确认，请重新生成并保存最新的恢复码。");
    } finally {
      if (current.current === request) { current.current = null; setBusy(false); }
    }
  }
  return receipt ? <>
      <p role="status">请保存在密码管理器或安全的纸质记录中。此码只显示一次，有效至 {new Date(receipt.expires_at).toLocaleDateString("zh-CN")}。</p>
      <code dir="ltr">{receipt.code}</code>
      <button className="button secondary" type="button" onClick={() => setReceipt(null)}>已保存，隐藏恢复码</button>
    </> : <form ref={form} method="post" onSubmit={generate} aria-busy={busy}>
      <p>凭此码可查看用户名或重置密码。有效期一年，重新生成后旧码立即失效。</p>
      <label>当前密码<input name="password" type="password" autoComplete="current-password" required maxLength={4096} disabled={busy} /></label>
      <button type="submit" className="button secondary" disabled={busy}>{busy ? "正在生成…" : "生成新恢复码"}</button>
      {error ? <p className="form-message error" role="alert">{error}</p> : null}
    </form>;
}
