import { Suspense } from "react";
import { ChatScreen } from "@/components/ChatScreen";

export default function Home() {
  // `useSearchParams` needs a Suspense boundary under static export: the page is built without
  // the query string and the browser fills it in.
  return (
    <Suspense fallback={null}>
      <ChatScreen />
    </Suspense>
  );
}
