import type { ReactNode } from "react";

import { LessonProvider } from "@/components/LessonProvider";

export default function LessonLayout({ children }: { children: ReactNode }) {
  return <LessonProvider>{children}</LessonProvider>;
}
