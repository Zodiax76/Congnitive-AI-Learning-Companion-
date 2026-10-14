import { redirect } from "next/navigation";

// /app opens the library; the shell sends anyone not signed in to /login.
export default function Home() {
  redirect("/library");
}
