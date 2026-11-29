import NextLink from "next/link";
import * as React from "react";

/** Shared navigation is rendered on every page. Load its destinations on demand. */
export function NavigationLink(props: React.ComponentProps<typeof NextLink>) {
  return <NextLink {...props} prefetch={false} />;
}
