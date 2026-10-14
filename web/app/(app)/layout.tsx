import { AppShell } from "@/components/AppShell";

// Every signed-in page shares the header and the sign-in check; /login stands outside this group.
export default function SignedInLayout({ children }: LayoutProps<"/">) {
  return <AppShell>{children}</AppShell>;
}
