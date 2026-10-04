import { useState } from 'react';

import { Button, Card, confirm, Muted, Notice, Screen, Title } from '@/components/ui';
import { useStore } from '@/lib/store';

export default function Pending() {
  const { session, refreshStatus, signOut, online } = useStore();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rejected = session?.school.approval_status === 'REJECTED';

  const check = async () => {
    setBusy(true);
    setError(null);
    try {
      await refreshStatus();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen banner={false}>
      <Title>{rejected ? 'Registration not approved' : 'Awaiting approval'}</Title>
      <Card>
        <Muted>
          {session?.school.name} ({session?.school.code})
        </Muted>
        <Muted>
          {rejected
            ? 'Your school registration was not approved. Please contact Mwalimu Ease support.'
            : 'Your school has been registered and is being reviewed. Once approved you can sign in and use everything offline.'}
        </Muted>
        {!online && <Notice tone="warn">You are offline. Connect to check your status.</Notice>}
        {error && <Notice tone="error">{error}</Notice>}
        <Button title="Check status" onPress={check} loading={busy} disabled={!online} icon="refresh" />
        <Button
          title="Sign out"
          variant="secondary"
          onPress={async () => {
            if (await confirm('Sign out?', 'You can sign in again any time.')) signOut();
          }}
        />
      </Card>
    </Screen>
  );
}
