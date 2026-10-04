import { router } from 'expo-router';
import { useState } from 'react';
import { Pressable, Text } from 'react-native';

import { Button, Card, colors, Field, Muted, Notice, Screen, Title } from '@/components/ui';
import { ApiError, DEFAULT_API_URL, type RegisterInput } from '@/lib/api';
import { useStore } from '@/lib/store';

const empty: RegisterInput = {
  school_name: '', school_code: '', full_name: '', email: '', phone: '', password: '', referral_code: '',
};

export default function Register() {
  const { signUp, online } = useStore();
  const [form, setForm] = useState(empty);
  const [confirmPassword, setConfirmPassword] = useState('');
  const [apiUrl, setApiUrl] = useState(DEFAULT_API_URL);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const set = (key: keyof RegisterInput) => (v: string) => setForm((f) => ({ ...f, [key]: v }));

  const submit = async () => {
    setError(null);
    setFields({});
    if (form.password !== confirmPassword) {
      setFields({ confirm: 'Passwords do not match.' });
      return;
    }
    setBusy(true);
    try {
      await signUp(apiUrl, { ...form, school_code: form.school_code.trim().toUpperCase() });
    } catch (e) {
      setError((e as Error).message);
      if (e instanceof ApiError && e.fields) setFields(e.fields);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Screen banner={false}>
      <Title>Register your school</Title>
      <Muted>Registration happens online. Your school is reviewed by the Mwalimu Ease team before you can start.</Muted>
      {!online && <Notice tone="warn">You are offline. Connect to the internet to register.</Notice>}
      <Card>
        <Field label="School name" value={form.school_name} onChangeText={set('school_name')} error={fields.school_name} />
        <Field label="School code (used to sign in)" value={form.school_code} onChangeText={set('school_code')} autoCapitalize="characters" autoCorrect={false} error={fields.school_code} placeholder="3-20 letters/numbers" />
        <Field label="Your full name" value={form.full_name} onChangeText={set('full_name')} />
        <Field label="Email (your username)" value={form.email} onChangeText={set('email')} autoCapitalize="none" keyboardType="email-address" error={fields.email} />
        <Field label="Phone" value={form.phone} onChangeText={set('phone')} keyboardType="phone-pad" error={fields.phone} />
        <Field label="Password" value={form.password} onChangeText={set('password')} secureTextEntry error={fields.password} />
        <Field label="Confirm password" value={confirmPassword} onChangeText={setConfirmPassword} secureTextEntry error={fields.confirm} />
        <Field label="Referral code (optional)" value={form.referral_code} onChangeText={set('referral_code')} autoCapitalize="characters" />
        <Field label="Server URL" value={apiUrl} onChangeText={setApiUrl} autoCapitalize="none" keyboardType="url" />
        {error && <Notice tone="error">{error}</Notice>}
        <Button title="Register school" onPress={submit} loading={busy} disabled={!online} />
      </Card>
      <Pressable onPress={() => (router.canGoBack() ? router.back() : router.replace('/login'))} style={{ alignItems: 'center', padding: 8 }}>
        <Text style={{ color: colors.primary, fontWeight: '600' }}>Already registered? Sign in</Text>
      </Pressable>
    </Screen>
  );
}
