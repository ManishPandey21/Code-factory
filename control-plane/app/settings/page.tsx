import { StatusBar } from '@/components/shell/status-bar';
import { ModelLogins } from '@/features/settings/model-logins';

export const metadata = { title: 'Settings · Code Factory' };

export default function SettingsPage() {
  return (
    <>
      <StatusBar title="Settings" />
      <ModelLogins />
    </>
  );
}
