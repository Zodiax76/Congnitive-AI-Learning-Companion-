import type { AnchorHTMLAttributes } from "react";

/** A link into the classic interface (served at /, outside this app's /app base path) for the pages that haven't
 *  moved yet. next/link would prefix /app, so it has to be a plain <a>. */
export function ClassicLink(props: AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) {
  return <a {...props} />;
}
