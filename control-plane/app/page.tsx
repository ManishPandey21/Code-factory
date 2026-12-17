import { redirect } from 'next/navigation';

// The Human Gate is the first view built; the Factory Floor becomes home when it ships.
export default function Home() {
  redirect('/gate');
}
