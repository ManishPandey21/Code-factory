import type { Metadata } from 'next';
import './globals.css';
import { Providers } from '@/components/shell/providers';
import { Sidebar } from '@/components/shell/sidebar';

export const metadata: Metadata = {
  title: 'Code Factory · Control plane',
  description: 'Read-only operator console for the Code Factory ledger.',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="antialiased">
        <Providers>
          <div className="flex h-dvh overflow-hidden">
            <Sidebar />
            <div className="flex min-w-0 flex-1 flex-col">{children}</div>
          </div>
        </Providers>
      </body>
    </html>
  );
}
