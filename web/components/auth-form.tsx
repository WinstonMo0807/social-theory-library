"use client";

import Link from "next/link";
import { CheckCircle2, Eye, EyeOff, LoaderCircle, X } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { apiRequest, announceAuthenticatedSession, syncPendingLogout } from "@/lib/api";
import { AccountEmailLink, MailCodeField } from "./account-email-link";
import { useGuestTransfer } from "./auth-guest-records";
import { authPageHref, safeAuthDestination } from "@/lib/auth-navigation";
import { readerPassword } from "@/lib/continuity-login";

export type AuthMode = "login" | "register" | "reset";

type LoginEntry = {
  email_delivery_available: boolean;
  remember_days?: number;
  passkey_login?: boolean;
  passkey_enrollment?: boolean;
  password_login?: boolean;
  reader_password?: boolean;
};

async function passkey(action: "bind" | "login", remember: boolean, lifetime: AbortSignal) {
  const signal = AbortSignal.any([lifetime, AbortSignal.timeout(100000)]);
  const send = <T,>(step: string, value: unknown) => apiRequest<T>(`/auth/passkeys/${action}/${step}/`,
    { method: "POST", cache: "no-store", body: JSON.stringify(value), signal });
  const credential = action === "bind"
    ? await navigator.credentials.create({ publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(
      await send<PublicKeyCredentialCreationOptionsJSON>("options", {})), signal })
    : await navigator.credentials.get({ publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(
      await send<PublicKeyCredentialRequestOptionsJSON>("options", {})), signal });
  if (!(credential instanceof PublicKeyCredential)) throw new Error("通行密钥验证未完成。");
  return send<{ user?: { id: number; role: string }; registered?: boolean }>("finish",
    { credential: credential.toJSON(), remember_me: remember });
}

export function AuthForm({ mode, next, onModeChange, onSuccess, onGuardChange }: { mode: AuthMode; next?: string; onModeChange?: (mode: AuthMode) => void; onSuccess?: (destination: string) => void; onGuardChange?: (value: boolean) => void }) {
  const transfer = useGuestTransfer();
  const fieldId = useId();
  const [ready, setReady] = useState(false);
  const [confirmationTouched, setConfirmationTouched] = useState(false);
  const confirmationRef = useRef<HTMLInputElement>(null);
  const [loggedInDestination, setLoggedInDestination] = useState("");
  const [transferOwner, setTransferOwner] = useState("");
  const params = useSearchParams();
  const destination = safeAuthDestination(next || params.get("next"));
  const [showPassword, setShowPassword] = useState(false);
  const [pending, setPending] = useState(false);
  const setTransferLocked = transfer?.setLocked;
  useEffect(() => { setTransferLocked?.(pending); return () => setTransferLocked?.(false); }, [pending, setTransferLocked]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [resetStep, setResetStep] = useState<"request" | "sent" | "existing">("request");
  const resetRequested = resetStep !== "request";
  const [mailToken, setMailToken] = useState("");
  const [registered, setRegistered] = useState(false);
  const [verificationRequested, setVerificationRequested] = useState(false);
  const [useBackup, setUseBackup] = useState(false);
  const [backupToken, setBackupToken] = useState("");
  const [entryError, setEntryError] = useState(false);
  const [entryAttempt, setEntryAttempt] = useState(0);
  const [disconnected, setDisconnected] = useState(false);
  const [entry, setEntry] = useState<LoginEntry>();
  const byCode = mode === "reset" && (useBackup || entry?.email_delivery_available === false);
  const passkeyOnly = mode === "login" && entry?.passkey_login && entry.password_login === false;
  const supported = ready && typeof globalThis.PublicKeyCredential?.parseRequestOptionsFromJSON === "function"
    && typeof globalThis.PublicKeyCredential?.parseCreationOptionsFromJSON === "function";
  const [bindingWarning, setBindingWarning] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const retry = () => { setDisconnected(false); setEntryAttempt(value => value + 1); };
    const offline = () => setDisconnected(true);
    if (navigator.onLine === false) offline();
    globalThis.addEventListener?.("online", retry);
    globalThis.addEventListener?.("offline", offline);
    apiRequest<LoginEntry>("/auth/login/", { cache: "no-store", signal: AbortSignal.any([controller.signal, AbortSignal.timeout(12000)]) })
      .then(value => { if (!controller.signal.aborted) { setEntry(value); setEntryError(false); } })
      .catch(() => { if (!controller.signal.aborted) setEntryError(true); });
    return () => { controller.abort(); globalThis.removeEventListener?.("online", retry); globalThis.removeEventListener?.("offline", offline); };
  }, [entryAttempt]);
  const [cooldown, setCooldown] = useState(0);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation,setConfirmation]=useState(""),[username,setUsername]=useState("");
  const recoveryIdentity = () => email.includes("@") ? { email: email.trim() } : { username: email.trim() };
  const rememberChoice = <label><input type="checkbox" name="remember" disabled={!ready || pending} defaultChecked />{entry?.passkey_login ? "在本机保持登录（接管期间）" : `在本机保持登录（${entry?.remember_days ?? 30}天）`}</label>;
  const networkNote = disconnected ? <p className="form-message" role="status">设备已离线。联网后将自动核对登录状态，密码不会暂存或自动提交。</p> : null;
  const confirmationMismatch = mode === "register" && confirmationTouched && Boolean(confirmation) && confirmation !== password;
  const passwordScore=password.length>=10?Math.min(4,1+Number(/[a-z]/.test(password)&&/[A-Z]/.test(password))+Number(/\d/.test(password))+Number(/[^a-zA-Z0-9]/.test(password))):password?1:0;
  useEffect(() => { onGuardChange?.(pending || Boolean(password)); return () => onGuardChange?.(false); }, [pending, password, onGuardChange]);
  const request = useRef<AbortController | null>(null);
  const submitting = useRef(false);
  useEffect(() => { const controller = new AbortController(); request.current = controller; queueMicrotask(() => { if (!controller.signal.aborted) setReady(true); }); return () => controller.abort(); }, []);
  useEffect(() => { if (cooldown <= 0) return; const timer = setTimeout(() => setCooldown(value => value - 1), 1000); return () => clearTimeout(timer); }, [cooldown]);
  const navigate = (path: string) => { if (onSuccess) onSuccess(path); else window.location.assign(path); };
  const post = async (path: string, body: unknown) => {
    const signal = AbortSignal.any([request.current!.signal, AbortSignal.timeout(30000)]);
    const auth = await apiRequest<LoginEntry>("/auth/login/", { cache: "no-store", signal });
    if (auth.passkey_login && path !== "/auth/login/") {
      setEntry(auth);
      throw new Error("馆内设备暂时离线，请在服务恢复后重试。");
    }
    if (auth.reader_password && path === "/auth/login/") {
      setEntry(auth);
      const result = await readerPassword(email, password, (body as { remember_me: boolean }).remember_me,
        <T,>(step: string, data: object) => apiRequest<T>(`/auth/reader-login/${step}/`,
          { method: "POST", cache: "no-store", signal, body: JSON.stringify(data) }));
      return { ...result, offline: true, detail: undefined, notice: undefined, verification_requested: undefined };
    }
    if (auth?.password_login === false) {
      setEntry(auth);
      throw new Error("密码服务暂时离线。已绑定通行密钥的账号可继续登录。");
    }
    signal.throwIfAborted();
    return apiRequest<{ user?: { id: number; role: string }; notice?: string; detail?: string; token?: string; verification_requested?: boolean }>(path, { method: "POST", cache: "no-store", signal, body: JSON.stringify(body) });
  };

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready || submitting.current || !request.current || request.current.signal.aborted) return;
    const form = new FormData(event.currentTarget);
    if (disconnected) return;
    if (byCode) {
      const code = String(form.get("backup") ?? "").trim().replace(/[\s-]/g, "");
      if (!/^[0-9a-f]{32}$/i.test(code)) { setError("请填写完整的 32 位恢复码。"); return; }
      setBackupToken("backup:" + code);
      return;
    }
    if (!registered && mode === "register" && form.get("confirmPassword") !== password) { setConfirmationTouched(true); confirmationRef.current?.focus(); return; }
    submitting.current = true; setPending(true); setError(""); setMessage("");
    try {
      if (resetRequested || registered) {
        const result = await post("/auth/email/code/", {
          ...recoveryIdentity(), purpose: registered ? "verify" : "password", code: form.get("code"),
        });
        if (request.current?.signal.aborted) return;
        if (!("token" in result) || !result.token) throw new Error("暂时无法核对验证码，请稍后重试。");
        setMailToken(result.token);
      } else if (mode === "login") {
        await syncPendingLogout();
        if (request.current.signal.aborted) return;
        const remember = form.get("remember") === "on";
        const bind = entry?.passkey_enrollment && form.get("bindPasskey") === "on";
        const byKey = passkeyOnly || (entry?.passkey_login && (event.nativeEvent as SubmitEvent).submitter?.getAttribute("name")==="passkey");
        const result = byKey ? await passkey("login", remember, request.current.signal)
          : await post("/auth/login/", { email: email.trim(), password, remember_me: remember, ...(bind ? { bind_passkey: true } : {}) });
        if (request.current?.signal.aborted) return;
        setPassword("");
        announceAuthenticatedSession();
        setTransferOwner(String(result.user?.id ?? ""));
        const ordinaryTarget = next || params.get("next") ? destination
          : ["admin", "editor", "reviewer"].includes(result.user?.role || "") ? "/admin" : "/account";
        const offline = byKey || "offline" in result;
        const target = offline && !/^\/(?:|home|welcome|about|help|account(?:\/notes)?|admin\/library|library|theories|(?:works|topics|scholars|recommendations|theories\/reading-paths)(?:\/[\w.%~-]+)?|(?:account\/notes|reader|admin\/library\/works)\/[a-f0-9-]{36})(?:[?#]|$)/.test(ordinaryTarget)
          ? (ordinaryTarget==="/admin" && result.user?.role!=="reader" ? "/admin/library" : "/home") : ordinaryTarget;
        if (offline && transfer?.selected && transfer.snapshot.records.length) {
          setMessage("已登录。馆内设备恢复后可转存访客记录，原记录仍在本机。");
          setLoggedInDestination(target);
          return;
        }
        if (bind && !offline) {
          try {
            if (!(await passkey("bind", remember, request.current.signal)).registered) throw new Error();
          } catch {
            if (request.current?.signal.aborted) return;
            setBindingWarning(true);
          }
        }
        try {
          if (transfer?.selected && result.user?.id !== undefined) {
            const warning = await transfer.importForOwner(String(result.user.id), AbortSignal.any([request.current!.signal, AbortSignal.timeout(30000)]));
            if (warning) { setMessage(`登录成功。${warning}`); setPassword(""); setLoggedInDestination(target); return; }
          }
        } catch (reason) {
          if (request.current?.signal.aborted) return;
          setMessage(`登录成功，本机记录转存尚未完成。${reason instanceof Error ? reason.message : "请稍后重试，原记录保留。"}`);
          setPassword(""); setLoggedInDestination(target); return;
        }
        if (!request.current?.signal.aborted) {
          if (bind && !offline) setLoggedInDestination(target);
          else navigate(target);
        }
      } else if (mode === "register") {
        const result = await post("/auth/register/", { email: email.trim(), username: form.get("username"), display_name: form.get("username"), password, next: destination });
        if (request.current?.signal.aborted) return;
        setRegistered(true); setPassword(""); setCooldown(60);
        setVerificationRequested(result.verification_requested === true);
        setMessage(result.notice || "账户已创建，请登录继续。");
      } else {
        const result = await post("/auth/password/request/", { ...recoveryIdentity(), next: destination });
        if (request.current?.signal.aborted) return;
        setMessage(result.detail || "请查看注册邮箱中的六位验证码。"); setResetStep("sent"); setCooldown(60);
      }
    } catch (reason) { if (!request.current?.signal.aborted) setError(reason instanceof DOMException && passkeyOnly
      ? "通行密钥验证未完成，请确认所选账号后再试。" : reason instanceof Error ? reason.message : "请求未完成，请保留输入并重试。"); }
    finally { submitting.current = false; if (!request.current?.signal.aborted) setPending(false); }
  }
  async function retryTransfer() {
    if (pending || !transferOwner || !transfer) return;
    setPending(true);
    try {
      const warning = await transfer.importForOwner(transferOwner, AbortSignal.any([request.current!.signal, AbortSignal.timeout(30000)]));
      if (warning) setMessage(`登录成功。${warning}`);
      else navigate(loggedInDestination);
    } catch (reason) { if (!request.current?.signal.aborted) setMessage(reason instanceof Error ? reason.message : "转存尚未完成，原记录保留。"); }
    finally { if (!request.current?.signal.aborted) setPending(false); }
  }
  async function resend() {
    if (pending || cooldown > 0 || submitting.current) return;
    submitting.current = true; setPending(true); setError("");
    try { const result = await post(registered ? "/auth/email/request/" : "/auth/password/request/", { ...recoveryIdentity(), next: destination }); if (!request.current?.signal.aborted) { setCooldown(60); setMessage(result.detail || "请使用最新邮件中的验证码。"); } }
    catch (reason) { if (!request.current?.signal.aborted) setError(reason instanceof Error ? reason.message : "发送失败，请重试。"); }
    finally { submitting.current = false; if (!request.current?.signal.aborted) setPending(false); }
  }
  const tab = (value: AuthMode, title: string) => onModeChange ? <button type="button" disabled={pending} aria-pressed={mode === value} onClick={() => onModeChange(value)}>{title}</button> : <Link aria-current={mode === value ? "page" : undefined} href={authPageHref(value, destination)}>{title}</Link>;
  if (loggedInDestination && (!message || entry?.passkey_login)) return <div className="auth-form"><h2>已登录</h2>
    <p className="form-message" role="status">{message || (bindingWarning ? "通行密钥未绑定。下次可用密码登录后重试。" : "通行密钥已绑定。馆内设备离线时，可用它登录原账号。")}</p>
    <button className="button auth-submit" type="button" onClick={() => navigate(loggedInDestination)}>继续</button></div>;
  if (mailToken) return <AccountEmailLink purpose={registered ? "verify" : "password"} destination={destination}
    mailToken={mailToken} onGuardChange={onGuardChange} onBack={() => { setMailToken(""); setError(""); setMessage(""); setResetStep("request"); }} />;
  if (mode === "reset" && backupToken) return <AccountEmailLink purpose="password" destination={destination}
    backupToken={backupToken} onGuardChange={onGuardChange} onBack={() => { setBackupToken(""); setError(""); }} />;
  if (passkeyOnly) return <form className="auth-form" data-auth-mode="login" method="post" onSubmit={submit} aria-busy={pending}>
    <h2>登录书库</h2>
    <p className="field-help">{supported ? "馆内密码服务暂时离线。使用已绑定的通行密钥，继续访问原账号。" : "当前浏览器无法使用通行密钥。请更换浏览器，或等密码服务恢复后再登录。"}</p>
    {networkNote}<div className="auth-options">{rememberChoice}</div>
    {error ? <p className="form-message error" role="alert">{error}</p> : null}
    <button className="button auth-submit" type="submit" disabled={!supported || pending || disconnected}>{pending ? "正在核对…" : "使用通行密钥登录"}</button>
    <Link href="/home">返回首页</Link>
  </form>;
  if (loggedInDestination) return <div className="auth-form"><h2>已登录</h2><p className="form-message" role="status">{message}</p><p>未转存的记录仍保存在本设备，账户隐私设置保持不变。</p><div className="auth-links"><button type="button" disabled={pending} onClick={() => void retryTransfer()}>{pending ? "正在转存…" : "重试转存"}</button><button className="button auth-submit" type="button" disabled={pending} onClick={() => navigate(loggedInDestination)}>继续原来的阅读</button></div></div>;
  if (registered) return <div className="auth-form"><h2>账户已创建</h2>
    <p className="form-message" role="status">{message}</p>
    {verificationRequested ? <form method="post" onSubmit={submit} onChange={() => setError("")}>
      <p className="field-help">请查看 {email} 的收件箱，你也可以先登录。</p>
      <MailCodeField disabled={pending || disconnected} />
      <button className="button auth-submit" disabled={pending || disconnected}>{pending ? "正在核对…" : "核对验证码"}</button>
    </form> : null}
    {error ? <p className="form-message error" role="alert">{error}</p> : null}
    <div className="auth-links">{verificationRequested ? <button type="button" disabled={pending || cooldown > 0 || disconnected} onClick={() => void resend()}>{pending ? "正在申请…" : cooldown > 0 ? `${cooldown} 秒后重新发送` : "重新发送验证码"}</button> : null}
      <Link href={authPageHref("login", destination)}>登录并继续</Link><Link href="/help/account">账户帮助</Link></div></div>;
  if (mode === "reset") return <form className="auth-form recovery-request" data-auth-mode="reset" method="post" onSubmit={submit}
    onChange={() => setError("")} aria-busy={pending} onKeyDown={event => { if (event.nativeEvent.isComposing && event.key === "Enter") event.preventDefault(); }}>
    <noscript>请启用 JavaScript 后继续。</noscript>
    <nav className="auth-tabs" aria-label="账户入口">{tab("login", "登录")}{tab("register", "注册账户")}{tab("reset", "找回账户")}</nav>
    {networkNote}
    {entry?.passkey_login || entryError ? <div className="auth-form-intro">
      <h2>暂时无法找回账户</h2><p>{entry?.passkey_login ? "馆内设备离线，恢复后才能核对账户并重置密码。" : "未能连接账户服务，请检查网络。"}</p>
      <button className="button secondary" type="button" onClick={() => setEntryAttempt(value => value + 1)}>重新连接</button>
    </div> : <>
      <div className="auth-form-intro">
        <h2>{byCode ? "使用恢复码" : resetRequested ? "输入邮箱验证码" : "通过邮箱找回"}</h2>
        <p>{byCode ? "输入在「账户设置」保存的一次性恢复码，可查看用户名或重置密码。" : resetRequested ? "填写最新找回邮件中的六位数字，10 分钟内有效。请勿向他人透露验证码。" : "填写注册邮箱或用户名。验证后可查看用户名，也可以重置密码。"}</p>
      </div>
      {byCode ? <label><span>一次性恢复码</span><input key="backup" type="password" name="backup" autoComplete="one-time-code"
        disabled={!ready || pending} autoCapitalize="none" maxLength={64} required placeholder="32 位，可带分隔符" /></label>
        : <label><span>注册邮箱或用户名</span><input key="identity" name="email" type="text" required maxLength={254}
          disabled={!ready || pending} autoCapitalize="none" autoComplete="username" spellCheck={false} value={email}
          readOnly={resetStep === "sent"} onChange={event => setEmail(event.target.value)} /></label>}
      {error ? <p role="alert" className="form-message error">{error}</p> : null}
      {resetRequested && !byCode ? <>
        <MailCodeField disabled={pending || disconnected} />
        <button className="button auth-submit" type="submit" disabled={pending || disconnected}>{pending ? "正在核对…" : "核对验证码"}</button>
        {message ? <p role="status" className="field-help">{message}</p> : null}
        <div className="auth-links">{resetStep === "sent" ? <button type="button" disabled={pending || cooldown > 0 || disconnected} onClick={() => void resend()}>{cooldown > 0 ? cooldown + "秒后重新发送" : "重新发送"}</button> : null}
          <button type="button" disabled={pending} onClick={() => { setResetStep("request"); setMessage(""); setError(""); if (resetStep === "sent") setEmail(""); }}>{resetStep === "sent" ? "更换账号" : "返回申请验证码"}</button></div>
      </> : <button className="button auth-submit" type="submit" disabled={!ready || !entry || pending || disconnected}>{pending ? "正在提交…" : byCode ? "核对恢复码" : "发送验证码"}</button>}
      {entry?.email_delivery_available ? <div className="auth-links">
        {!byCode && !resetRequested ? <button type="button" disabled={pending} onClick={() => { setResetStep("existing"); setError(""); }}>已有验证码</button> : null}
        <button type="button" disabled={pending} onClick={() => { setUseBackup(!byCode); setError(""); }}>{byCode ? "改用注册邮箱" : "使用一次性恢复码"}</button>
      </div> : entry ? <p className="recovery-mail-note">邮件服务暂不可用。没有恢复码时，可申请人工找回。</p> : null}
    </>}
  </form>;
  return <form className="auth-form" data-auth-mode={mode} method="post" onSubmit={submit} onChange={() => { if (error) setError(""); }} aria-busy={pending} onKeyDown={event => { if (event.key === "Enter" && event.nativeEvent.isComposing) event.preventDefault(); }}>
    <noscript><p className="form-message">请启用 JavaScript 后登录或注册，账户输入暂不可用。</p></noscript>
    {networkNote}
    {entry?.reader_password ? <p className="field-help">馆内设备暂时离线。已开通离线阅读的读者可使用原账号登录，编辑请使用通行密钥。</p> :
      <nav className="auth-tabs" aria-label="账户入口">{mode!=="register"?tab("login", "登录"):null}{tab("register", "注册账户")}{tab("reset","找回账户")}</nav>}
    {mode === "login" && params.get("registered") === "1" ? <p role="status" className="form-message success">账户已创建，请登录继续。</p> : null}
    {mode === "login" && params.get("reset") === "1" ? <p role="status" className="form-message success">密码已重置，原登录凭据已失效，请重新登录。</p> : null}
    <label><span>{mode === "login" ? "邮箱或用户名" : "邮箱地址"}{mode==="register"?<em aria-hidden="true">*</em>:null}</span><div className="auth-clearable"><input type={mode === "login" ? "text" : "email"} name="email" disabled={!ready || pending} autoCapitalize="none" spellCheck={false} autoComplete={mode === "login" ? "username" : "email"} maxLength={254} required value={email} readOnly={pending} onChange={event => setEmail(event.target.value)} />{email?<button type="button" disabled={pending} onClick={()=>setEmail("")} aria-label="清除邮箱或用户名"><X size={16}/></button>:null}</div></label>
    {mode === "register" ? <><p className="field-help">注册后即可登录，无需邮件验证。</p><label><span>用户名<em aria-hidden="true">*</em></span><div className="auth-clearable"><input value={username} onChange={event=>setUsername(event.target.value)} name="username" disabled={!ready || pending} aria-describedby={`${fieldId}-username-help`} autoCapitalize="none" spellCheck={false} autoComplete="username" minLength={4} maxLength={20} pattern="[a-zA-Z0-9_\u4e00-\u9fff]{4,20}" required />{/^[a-zA-Z0-9_一-鿿]{4,20}$/.test(username)?<CheckCircle2 className="auth-valid" size={17} aria-label="用户名格式符合要求"/>:null}</div></label><p className="field-help" id={`${fieldId}-username-help`}>4 至 20 个字符，可用汉字、字母、数字和下划线。</p></> : null}
    <><label><span>密码{mode==="register"?<em aria-hidden="true">*</em>:null}</span><div className="password-input"><input type={showPassword ? "text" : "password"} name="password" disabled={!ready || pending} aria-describedby={mode === "register" ? `${fieldId}-password-help` : undefined} autoComplete={mode === "login" ? "current-password" : "new-password"} minLength={mode === "login" ? undefined : 10} maxLength={mode === "login" ? 4096 : 128} required value={password} onChange={event => setPassword(event.target.value)} /><button type="button" onClick={() => setShowPassword(value => !value)} aria-label={showPassword ? "隐藏密码" : "显示密码"} aria-pressed={showPassword}>{showPassword ? <EyeOff size={18} /> : <Eye size={18} />}</button></div></label>{mode !== "login" ? <><div className="auth-password-strength" data-level={passwordScore} aria-live="polite"><span>{[1,2,3,4].map(value=><i key={value} data-filled={value<=passwordScore}/>)}</span><small>{password?`密码强度：${passwordScore>=3?"较强":passwordScore===2?"一般":"较弱"}`:""}</small></div><p className="field-help" id={`${fieldId}-password-help`}>至少 10 位，避开常用密码和纯数字。</p><label><span>确认密码<em aria-hidden="true">*</em></span><div className="password-input"><input type={showPassword ? "text" : "password"} name="confirmPassword" ref={confirmationRef} disabled={!ready || pending} aria-invalid={confirmationMismatch || undefined} aria-describedby={confirmationTouched && confirmation ? `${fieldId}-confirmation-help` : undefined} onBlur={() => setConfirmationTouched(true)} autoComplete="new-password" minLength={10} maxLength={128} required value={confirmation} onChange={event=>setConfirmation(event.target.value)}/><button type="button" onClick={()=>setShowPassword(value=>!value)} aria-label={showPassword?"隐藏确认密码":"显示确认密码"}>{showPassword?<EyeOff size={18}/>:<Eye size={18}/>}</button></div></label>{confirmationTouched && confirmation?<p id={`${fieldId}-confirmation-help`} className="field-help" role="status" data-match={confirmation===password}>{confirmation===password?"两次输入的密码一致。":"两次输入的密码不一致。"}</p>:null}</> : null}</>
    {mode === "login" ? <div className="auth-options">{rememberChoice}{entry?.reader_password ? null : onModeChange ? <button type="button" disabled={pending} onClick={() => onModeChange("reset")}>忘记账号或密码？</button> : <Link href={authPageHref("reset", destination)}>忘记账号或密码？</Link>}</div> : null}
    {mode === "register" ? <label className="auth-consent"><input type="checkbox" required disabled={!ready || pending} />我已阅读并同意<Link href="/help/terms">《服务条款》</Link>与<Link href="/help/account#site-privacy">《隐私政策》</Link>。</label> : null}
    {mode === "login" && entry?.passkey_enrollment && supported ? <div className="auth-options"><label>
      <input type="checkbox" name="bindPasskey" disabled={pending} />登录后绑定通行密钥，馆内设备离线时可继续登录
    </label></div> : null}
    {error ? <p className="form-message error" role="alert">{error}</p> : null}{message ? <p className="form-message success" role="status">{message}</p> : null}
    <button className="button auth-submit" type="submit" disabled={!ready || pending || disconnected}>{pending ? <LoaderCircle className="spin" size={17} /> : null}{mode === "login" ? onModeChange?"登录并继续":"登录" : "创建账户"}</button>
    {mode === "login" && entry?.reader_password && supported ? <button type="submit" name="passkey" formNoValidate
      className="button auth-submit" disabled={pending || disconnected}>使用通行密钥登录</button> : null}
  </form>;
}
