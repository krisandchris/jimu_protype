import { useEffect, useState } from 'react';

export function usePreviewRead<T>(key: string, load: (signal: AbortSignal) => Promise<T>, delay = 0) {
  const [reply, setReply] = useState<{ key: string; data?: T; error?: string }>();
  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void load(controller.signal)
        .then((data) => { if (!controller.signal.aborted) setReply({ key, data }); })
        .catch((error: unknown) => { if (!controller.signal.aborted) setReply({ key, error: String(error) }); });
    }, delay);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
    // The key includes every request input. Ignore callback identity across renders.
  }, [key, delay]);
  return reply?.key === key ? reply : undefined;
}
