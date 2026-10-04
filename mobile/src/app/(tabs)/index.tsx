import { router } from 'expo-router';
import { Text, View } from 'react-native';

import { Button, Card, colors, confirm, Heading, Muted, Notice, Screen, Title } from '@/components/ui';
import { localISODate, timeAgo } from '@/lib/data';
import { useStore } from '@/lib/store';

function Stat({ label, value }: { label: string; value: string | number }) {
  return (
    <View style={{ flex: 1, minWidth: 140, backgroundColor: colors.primarySoft, borderRadius: 12, padding: 14 }}>
      <Text style={{ fontSize: 22, fontWeight: '700', color: colors.primary }}>{value}</Text>
      <Muted>{label}</Muted>
    </View>
  );
}

export default function Home() {
  const {
    session, snapshot, outbox, failed, notices, online, syncing, lastSyncedAt, syncError,
    syncNow, signOut, dismissFailed, clearNotices,
  } = useStore();
  const today = localISODate();
  const markedToday = snapshot ? new Set(snapshot.attendance.filter((a) => a[1] === today).map((a) => a[0])).size : 0;
  const balance = snapshot?.fees.reduce((sum, f) => sum + Math.max(0, f.due - f.paid), 0) ?? 0;

  const logout = async () => {
    const msg = outbox.length
      ? `${outbox.length} change(s) have NOT been uploaded yet and will be lost. Sync first if you can.`
      : 'Saved data will be removed from this phone.';
    if (await confirm('Sign out?', msg)) signOut();
  };

  return (
    <Screen>
      <View style={{ gap: 4 }}>
        <Muted>{session?.school.name}</Muted>
        <Title>Hello, {session?.user.name.split(' ')[0]}</Title>
        <Muted>
          {snapshot?.active_term ? `${snapshot.active_term.name} ${snapshot.active_term.year}` : 'No active term'}
          {' · '}{session?.user.is_admin ? 'Admin' : 'Teacher'}
        </Muted>
      </View>

      {!snapshot && (
        <Notice tone="info">
          {online ? 'Downloading your school data…' : 'Connect once to download your school data for offline use.'}
        </Notice>
      )}

      {snapshot && (
        <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 10 }}>
          <Stat label="Learners" value={snapshot.students.length} />
          <Stat label="Marked present/absent today" value={markedToday} />
          <Stat label="Assessments this term" value={snapshot.assessments.length} />
          {snapshot.fees.length > 0 && <Stat label="Fee balance (your learners)" value={`KSH ${Math.round(balance).toLocaleString()}`} />}
        </View>
      )}

      {snapshot && (
        <Card>
          <Heading>{snapshot.admin ? 'Manage' : 'Reports'}</Heading>
          {snapshot.admin && (
            <>
              <Button title="Teachers" variant="secondary" icon="people-outline" onPress={() => router.push('/manage/teachers')} />
              <Button title="Assessments" variant="secondary" icon="clipboard-outline" onPress={() => router.push('/manage/assessments')} />
            </>
          )}
          <Button title="Report cards" variant="secondary" icon="document-text-outline" onPress={() => router.push('/reports')} />
        </Card>
      )}

      <Card>
        <Heading>Sync</Heading>
        <Muted>{online ? 'Online' : 'Offline'} · last synced {timeAgo(lastSyncedAt)}</Muted>
        <Muted>
          {outbox.length
            ? `${outbox.length} change(s) saved on this phone, waiting to upload.`
            : 'Everything you recorded has been uploaded.'}
        </Muted>
        {syncError && <Notice tone="warn">{syncError}</Notice>}
        {outbox.slice(0, 5).map((op) => (
          <Text key={op.id} style={{ color: colors.text, fontSize: 14 }}>• {op.label}</Text>
        ))}
        {outbox.length > 5 && <Muted>…and {outbox.length - 5} more</Muted>}
        <Button title="Sync now" onPress={syncNow} loading={syncing} disabled={!online} icon="sync" />
      </Card>

      {failed.length > 0 && (
        <Card>
          <Heading>Not accepted by the server</Heading>
          {failed.map((op) => (
            <View key={op.id} style={{ gap: 6 }}>
              <Notice tone="error">{op.label}: {op.error}</Notice>
              <Button title="Dismiss" variant="secondary" onPress={() => dismissFailed(op.id)} />
            </View>
          ))}
        </Card>
      )}

      {notices.length > 0 && (
        <Card>
          <Heading>Sync notes</Heading>
          {notices.map((n, i) => <Notice key={i} tone="warn">{n}</Notice>)}
          <Button title="Clear" variant="secondary" onPress={clearNotices} />
        </Card>
      )}

      <Button title="Sign out" variant="danger" onPress={logout} icon="log-out-outline" />
    </Screen>
  );
}
