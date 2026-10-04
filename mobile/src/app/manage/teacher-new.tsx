import { randomUUID } from 'expo-crypto';
import { router } from 'expo-router';
import { useRef, useState } from 'react';
import { Share, Text } from 'react-native';

import { Button, Card, Chips, colors, Field, Heading, Muted, Notice, Screen } from '@/components/ui';
import * as api from '@/lib/api';
import { useStore } from '@/lib/store';

const ROLES = [
  { value: 'TEACHER', label: 'Teacher' },
  { value: 'ADMIN', label: 'Admin' },
];

function nameError(value: string) {
  if (!value.trim()) return 'Required.';
  if (/\s/.test(value.trim())) return 'Only a single name is allowed (no spaces).';
  return undefined;
}

export default function NewTeacher() {
  const { online, session, runOnline } = useStore();
  const [first, setFirst] = useState('');
  const [last, setLast] = useState('');
  const [role, setRole] = useState('TEACHER');
  const [fields, setFields] = useState<Record<string, string | undefined>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<api.CreatedTeacher | null>(null);
  const requestId = useRef(randomUUID());

  const submit = async () => {
    const errs = { first_name: nameError(first), last_name: nameError(last) };
    setFields(errs);
    if (errs.first_name || errs.last_name) return;
    setBusy(true);
    setError(null);
    try {
      const result = await runOnline((url, token) =>
        api.createTeacher(url, token, { first_name: first.trim(), last_name: last.trim(), role }, requestId.current));
      setCreated(result);
      requestId.current = randomUUID();
    } catch (e) {
      if (e instanceof api.ApiError && e.fields) setFields(e.fields);
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const reset = () => {
    setCreated(null);
    setFirst('');
    setLast('');
    setRole('TEACHER');
    setFields({});
  };

  if (created) {
    const details = `Mwalimu Ease login for ${created.teacher.first_name} ${created.teacher.last_name}\n`
      + `School code: ${session?.school.code}\nUsername: ${created.username}\nPassword: ${created.password}\n`
      + 'Please change the password after your first sign-in.';
    return (
      <Screen>
        <Notice tone="success">{created.teacher.first_name} has been added.</Notice>
        <Card>
          <Heading>Login details</Heading>
          <Muted>Share these with the teacher now. The password is the school default.</Muted>
          <Text selectable style={{ fontSize: 16, color: colors.text }}>School code: {session?.school.code}</Text>
          <Text selectable style={{ fontSize: 16, color: colors.text }}>Username: {created.username}</Text>
          <Text selectable style={{ fontSize: 16, color: colors.text }}>Password: {created.password}</Text>
          <Button title="Share login details" icon="share-social-outline" onPress={() => Share.share({ message: details })} />
        </Card>
        <Button title="Assign subjects / class" variant="secondary"
          onPress={() => router.replace({ pathname: '/manage/teacher/[id]', params: { id: String(created.teacher.id) } })} />
        <Button title="Add another teacher" variant="secondary" onPress={reset} />
      </Screen>
    );
  }

  return (
    <Screen>
      <Muted>Same rules as the website: one first name and one last name. The username and default password are created for you.</Muted>
      <Field label="First name" value={first} onChangeText={setFirst} error={fields.first_name} autoCapitalize="words" />
      <Field label="Last name" value={last} onChangeText={setLast} error={fields.last_name} autoCapitalize="words" />
      <Muted>Role</Muted>
      <Chips options={ROLES} value={role} onChange={setRole} />
      {fields.role && <Notice tone="error">{fields.role}</Notice>}
      {!online && <Notice tone="warn">You are offline. Adding a teacher needs internet.</Notice>}
      {error && <Notice tone="error">{error}</Notice>}
      <Button title="Add teacher" icon="person-add-outline" onPress={submit} loading={busy} disabled={!online} />
    </Screen>
  );
}
