'use client';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useState } from 'react';
import { ApiShapeError } from '@/lib/validate';

export function Providers({ children }: { children: React.ReactNode }) {
  // Keep the last good data on screen while a poll fails; the status bar says so.
  const [client] = useState(() => new QueryClient({
    // A response with the wrong shape will not fix itself on an immediate retry.
    defaultOptions: { queries: { retry: (failures, error) => !(error instanceof ApiShapeError) && failures < 1,
                                 staleTime: 1000, refetchOnWindowFocus: true } },
  }));
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}
