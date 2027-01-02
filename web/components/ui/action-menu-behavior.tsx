"use client";

import { useEffect } from "react";

/** Opt in action menus only. Reading disclosures and editing forms stay open. */
export function ActionMenuBehavior() {
  useEffect(() => {
    const openMenus = () => Array.from(document.querySelectorAll<HTMLDetailsElement>('details[data-action-menu][open]'));
    const close = (menu: HTMLDetailsElement, restore = false) => {
      menu.open = false;
      if (restore) menu.querySelector<HTMLElement>("summary")?.focus({ preventScroll: true });
    };
    const outside = (event: PointerEvent) => {
      if (!(event.target instanceof Node)) return;
      openMenus().forEach(menu => { if (!menu.contains(event.target as Node)) close(menu); });
    };
    const keys = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return;
      if (event.key !== "Escape") {
        if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key) || !(event.target instanceof Element)) return;
        const menu = event.target.closest<HTMLDetailsElement>("details[data-action-menu]");
        if (!menu || !event.target.closest("summary,button,a[href]") ||
            menu.querySelector("input,textarea,select,[contenteditable=true],[role=listbox]")) return;
        if (!menu.open && (event.key === "Home" || event.key === "End")) return;
        const items = Array.from(menu.querySelectorAll<HTMLElement>('a[href],button:enabled'))
          .filter(item => item.closest("details") === menu && item.getAttribute("aria-disabled") !== "true");
        if (!items.length) return;
        menu.open = true;
        position(menu);
        const visible = items.filter(item => item.getClientRects().length);
        if (!visible.length) return;
        event.preventDefault();
        const i = visible.indexOf(document.activeElement as HTMLElement);
        const last = visible.length - 1;
        const next = event.key === "Home" ? 0 : event.key === "End" ? last :
          event.key === "ArrowDown" ? (i + 1) % visible.length : i <= 0 ? last : i - 1;
        visible[next].focus();
        return;
      }
      const menus = openMenus();
      if (menus.length) { event.preventDefault(); event.stopPropagation(); }
      menus.forEach(menu => { close(menu, menu.contains(document.activeElement)); });
    };
    const focus = (event: FocusEvent) => {
      if (event.target instanceof Node) openMenus().forEach(menu => { if (!menu.contains(event.target as Node)) close(menu); });
    };
    const position = (menu: HTMLDetailsElement) => {
      const panel = menu.querySelector<HTMLElement>(":scope > [data-menu-panel]");
      if (!panel) return;
      const anchor = (menu.querySelector("summary") ?? menu).getBoundingClientRect();
      const width = Math.min(Number(menu.dataset.menuWidth) || 224, window.innerWidth - 32);
      panel.style.width = `${width}px`;
      panel.style.left = `${Math.max(16, Math.min(anchor.right - width, window.innerWidth - width - 16))}px`;
      const below = window.innerHeight - anchor.bottom - 24;
      const above = anchor.top - 24;
      const upwards = panel.scrollHeight > below && above > below;
      panel.style.maxHeight = `${Math.max(0, upwards ? above : below)}px`;
      panel.style.top = `${upwards ? anchor.top - panel.offsetHeight - 8 : anchor.bottom + 8}px`;
    };
    const toggle = (event: Event) => {
      const menu = event.target;
      if (!(menu instanceof HTMLDetailsElement) || !menu.hasAttribute("data-action-menu")) return;
      menu.querySelector("summary")?.setAttribute("aria-expanded", String(menu.open));
      if (!menu.open) return;
      openMenus().forEach(other => { if (other !== menu && !other.contains(menu)) close(other); });
      position(menu);
    };
    const activate = (event: MouseEvent) => {
      const target = event.target instanceof Element ? event.target.closest("button,a[href]") : null;
      const menu = target?.closest<HTMLDetailsElement>('details[data-action-menu][open]');
      if (menu && !target?.closest("form,[data-menu-stay-open]")) {
        close(menu, target?.tagName === "BUTTON" && menu.contains(document.activeElement));
      }
    };
    const reposition = () => openMenus().forEach(position);
    document.addEventListener("pointerdown", outside, true);
    document.addEventListener("keydown", keys, true);
    document.addEventListener("focusin", focus);
    document.addEventListener("toggle", toggle, true);
    document.addEventListener("click", activate);
    window.addEventListener("resize", reposition);
    document.addEventListener("scroll", reposition, true);
    return () => {
      document.removeEventListener("pointerdown", outside, true);
      document.removeEventListener("keydown", keys, true);
      document.removeEventListener("focusin", focus);
      document.removeEventListener("toggle", toggle, true);
      document.removeEventListener("click", activate);
      window.removeEventListener("resize", reposition);
      document.removeEventListener("scroll", reposition, true);
    };
  }, []);
  return null;
}
