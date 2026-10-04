import { useState } from 'react';
import { Pressable, Text, View } from 'react-native';

import { Button, Card, Chips, colors, confirm, Empty, Field, Heading, Muted, Notice, Screen, styles } from '@/components/ui';
import * as api from '@/lib/api';
import { useStore } from '@/lib/store';
import type { Assessment } from '@/lib/types';

const TYPES = [
  { value: 'ALL' as const, label: 'All classes' },
  { value: 'SPECIFIC' as const, label: 'Specific grades' },
];
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

function DeadlineEditor({ assessment, onDone }: { assessment: Assessment; onDone: (msg: string) => void }) {
  const { enqueue, online } = useStore();
  const [value, setValue] = useState(assessment.deadline ?? '');
  const [error, setError] = useState<string | undefined>();
  const save = async () => {
    const deadline = value.trim();
    if (deadline && !DATE_RE.test(deadline)) {
      setError('Use the format YYYY-MM-DD, or leave empty for no deadline.');
      return;
    }
    await enqueue(
      { type: 'assessment_update', data: { assessment_id: assessment.id, deadline: deadline || null } },
      `Deadline for ${assessment.name}: ${deadline || 'none'}`,
    );
    onDone(online ? 'Deadline updated.' : 'Deadline saved on this phone. It will upload when you are online.');
  };
  return (
    <View style={{ gap: 8 }}>
      <Field label="Marks entry deadline (YYYY-MM-DD)" value={value} onChangeText={setValue} error={error}
        placeholder="2026-03-31" autoCapitalize="none" />
      <Button title="Save deadline" onPress={save} />
    </View>
  );
}

export default function Assessments() {
  const { snapshot, online, enqueue, runOnline } = useStore();
  const [name, setName] = useState('');
  const [type, setType] = useState<'ALL' | 'SPECIFIC'>('ALL');
  const [grades, setGrades] = useState<number[]>([]);
  const [deadline, setDeadline] = useState('');
  const [errors, setErrors] = useState<Record<string, string | undefined>>({});
  const [message, setMessage] = useState<{ tone: 'success' | 'error'; text: string } | null>(null);
  const [editing, setEditing] = useState<number | null>(null);
  const [busy, setBusy] = useState<number | null>(null);

  if (!snapshot?.admin) return <Screen><Empty>Only administrators can manage assessments.</Empty></Screen>;
  const counts = snapshot.admin.mark_counts;
  const term = snapshot.active_term;

  const toggleGrade = (id: number) =>
    setGrades((g) => (g.includes(id) ? g.filter((x) => x !== id) : [...g, id]));

  const create = async () => {
    const errs: Record<string, string | undefined> = {};
    if (!name.trim()) errs.name = 'Required.';
    if (deadline.trim() && !DATE_RE.test(deadline.trim())) errs.deadline = 'Use the format YYYY-MM-DD.';
    if (type === 'SPECIFIC' && !grades.length) errs.grades = 'Pick at least one grade.';
    setErrors(errs);
    if (Object.values(errs).some(Boolean)) return;
    await enqueue(
      {
        type: 'assessment_create',
        data: { temp_id: -Date.now(), name: name.trim(), type, grade_ids: type === 'SPECIFIC' ? grades : [], deadline: deadline.trim() || null },
      },
      `New assessment: ${name.trim()}`,
    );
    setName('');
    setGrades([]);
    setDeadline('');
    setMessage({
      tone: 'success',
      text: online ? 'Assessment created.' : 'Assessment saved on this phone. Marks can be entered once it has uploaded.',
    });
  };

  const remove = async (a: Assessment) => {
    const n = counts[String(a.id)] ?? 0;
    const warning = n ? `${n} mark(s) already entered for it will be deleted too.` : 'No marks have been entered for it.';
    if (!(await confirm(`Delete ${a.name}?`, warning))) return;
    setBusy(a.id);
    try {
      await runOnline((url, token) => api.deleteAssessment(url, token, a.id));
      setMessage({ tone: 'success', text: `${a.name} deleted.` });
    } catch (e) {
      setMessage({ tone: 'error', text: (e as Error).message });
    } finally {
      setBusy(null);
    }
  };

  const gradeNames = (ids: number[]) =>
    ids.length ? ids.map((id) => snapshot.grades.find((g) => g.id === id)?.name ?? '?').join(', ') : 'All classes';

  return (
    <Screen>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <Card>
        <Heading>New assessment</Heading>
        {term
          ? <Muted>For {term.name} {term.year}. Works offline and uploads when you have signal.</Muted>
          : <Notice tone="warn">There is no active term. Set one on the website first.</Notice>}
        <Field label="Assessment name" value={name} onChangeText={setName} placeholder="e.g. CAT 2, End term exam" error={errors.name} />
        <Chips options={TYPES} value={type} onChange={setType} />
        {type === 'SPECIFIC' && (
          <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: 8 }}>
            {snapshot.grades.map((g) => {
              const on = grades.includes(g.id);
              return (
                <Pressable key={g.id} accessibilityRole="checkbox" accessibilityState={{ checked: on }}
                  onPress={() => toggleGrade(g.id)}
                  style={[styles.chip, on && { backgroundColor: colors.primary, borderColor: colors.primary }]}>
                  <Text style={[styles.chipText, on && { color: '#fff' }]}>{g.name}</Text>
                </Pressable>
              );
            })}
          </View>
        )}
        {errors.grades && <Notice tone="error">{errors.grades}</Notice>}
        <Field label="Marks entry deadline (YYYY-MM-DD, optional)" value={deadline} onChangeText={setDeadline}
          placeholder="2026-03-31" autoCapitalize="none" error={errors.deadline} />
        <Button title="Create assessment" icon="add" onPress={create} disabled={!term} />
      </Card>

      <Heading>This term</Heading>
      {!snapshot.assessments.length && <Empty>No assessments yet.</Empty>}
      {snapshot.assessments.map((a) => (
        <Card key={a.id}>
          <Text style={{ fontSize: 16, fontWeight: '600', color: colors.text }}>{a.name}</Text>
          <Muted>{gradeNames(a.grade_ids)} · deadline {a.deadline ?? 'not set'}</Muted>
          {a.pending
            ? <Notice tone="warn">Waiting to upload. Marks can be entered after it syncs.</Notice>
            : <Muted>{counts[String(a.id)] ?? 0} mark(s) entered</Muted>}
          {!a.pending && editing === a.id && (
            <DeadlineEditor assessment={a} onDone={(text) => { setEditing(null); setMessage({ tone: 'success', text }); }} />
          )}
          {!a.pending && (
            <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap' }}>
              <Button title={editing === a.id ? 'Cancel' : 'Change deadline'} variant="secondary"
                onPress={() => setEditing(editing === a.id ? null : a.id)} />
              <Button title="Delete" variant="danger" onPress={() => remove(a)} disabled={!online} loading={busy === a.id} />
            </View>
          )}
        </Card>
      ))}
      {!online && <Muted>Deleting an assessment needs internet.</Muted>}
    </Screen>
  );
}
