import { Link } from 'expo-router';
import { useState } from 'react';
import { Pressable, Text, View } from 'react-native';

import { Button, Card, colors, Field, Muted, Notice, Screen, Title } from '@/components/ui';
import { DEFAULT_API_URL } from '@/lib/api';
import { useStore } from '@/lib/store';

export default function Login() {
  const { signIn, online, session, outbox } = useStore();
  const [apiUrl, setApiUrl] = useState(session?.apiUrl ?? DEFAULT_API_URL);
  const [schoolCode, setSchoolCode] = useState(session?.school.code ?? '');
  const [username, setUsername] = useState(session?.user.username ?? '');
  const [password, setPassword] = useState('');
  const [showServer, setShowServer] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setError(null);
    if (!schoolCode || !username || !password) {
      setError('Enter your school code, username and password.');
      return;
    }
    setBusy(true);
    try {
      await signIn(apiUrl, username.trim(), password, schoolCode.trim().toUpperCase());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen banner={false}>
      <View style={{ gap: 6, marginTop: 24 }}>
        <Title>Mwalimu Ease</Title>
        <Muted>Sign in once with internet. After that, attendance, marks and fees work even with no signal.</Muted>
      </View>
      {session && !session.token && (
        <Notice tone="warn">
          Your session expired. Sign in again to continue{outbox.length ? ` — ${outbox.length} offline change(s) are kept and will upload after you sign in` : ''}.
        </Notice>
      )}
      {!online && <Notice tone="warn">You are offline. Signing in needs an internet connection.</Notice>}
      <Card>
        <Field label="School code" value={schoolCode} onChangeText={setSchoolCode} autoCapitalize="characters" autoCorrect={false} placeholder="e.g. KIBOWEN" />
        <Field label="Username / email" value={username} onChangeText={setUsername} autoCapitalize="none" autoCorrect={false} keyboardType="email-address" />
        <Field label="Password" value={password} onChangeText={setPassword} secureTextEntry onSubmitEditing={submit} />
        {error && <Notice tone="error">{error}</Notice>}
        <Button title="Sign in" onPress={submit} loading={busy} disabled={!online} />
      </Card>
      <Link href="/register" asChild>
        <Pressable style={{ alignItems: 'center', padding: 8 }}>
          <Text style={{ color: colors.primary, fontWeight: '600' }}>New school? Register online</Text>
        </Pressable>
      </Link>
      <Pressable onPress={() => setShowServer((v) => !v)} style={{ alignItems: 'center' }}>
        <Muted>Server settings</Muted>
      </Pressable>
      {showServer && (
        <Card>
          <Field label="Server URL" value={apiUrl} onChangeText={setApiUrl} autoCapitalize="none" autoCorrect={false} keyboardType="url" />
        </Card>
      )}
    </Screen>
  );
}
