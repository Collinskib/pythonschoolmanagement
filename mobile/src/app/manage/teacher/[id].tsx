import { router, Stack, useLocalSearchParams } from 'expo-router';
import { useMemo, useState } from 'react';
import { Text, View } from 'react-native';

import { Button, Card, Chips, colors, confirm, Empty, Field, Heading, Muted, Notice, Screen } from '@/components/ui';
import * as api from '@/lib/api';
import { allClasses, classLabel, teacherName, type ClassOption } from '@/lib/data';
import { useStore } from '@/lib/store';

const ROLES = [
  { value: 'TEACHER', label: 'Teacher' },
  { value: 'ADMIN', label: 'Admin' },
];

const classRef = (c: ClassOption | undefined) =>
  c ? (c.stream_id ? { stream_id: c.stream_id } : { grade_id: c.grade_id }) : {};

export default function TeacherDetail() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { snapshot, online, session, enqueue, runOnline } = useStore();
  const admin = snapshot?.admin;
  const teacher = admin?.teachers.find((t) => String(t.id) === id);

  const [first, setFirst] = useState(teacher?.first_name ?? '');
  const [last, setLast] = useState(teacher?.last_name ?? '');
  const [role, setRole] = useState(teacher?.role ?? 'TEACHER');
  const [password, setPassword] = useState('');
  const [fields, setFields] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: 'success' | 'error' | 'info'; text: string } | null>(null);
  const [addClass, setAddClass] = useState<string | null>(null);
  const [addSubject, setAddSubject] = useState<number | null>(null);

  const classes = useMemo(() => (snapshot ? allClasses(snapshot) : []), [snapshot]);

  if (!snapshot || !admin) return <Screen><Empty>Only administrators can manage teachers.</Empty></Screen>;
  if (!teacher) return <Screen><Empty>This teacher is no longer on the list.</Empty></Screen>;

  const subjectName = (sid: number) => snapshot.subjects.find((s) => s.id === sid)?.name ?? 'Subject';
  const nameOf = (tid: number) => {
    const t = admin.teachers.find((x) => x.id === tid);
    return t ? teacherName(t) : 'another teacher';
  };
  const mine = admin.subject_assignments.filter((a) => a.teacher_id === teacher.id);

  // --- class teacher (queued, works offline) ---
  const ctKey = !teacher.is_class_teacher ? 'none'
    : teacher.assigned_stream_id ? `s${teacher.assigned_stream_id}` : `g${teacher.assigned_grade_id}`;
  const setClassTeacher = async (key: string) => {
    if (key === ctKey) return;
    const c = classes.find((x) => x.key === key);
    if (c) {
      const taken = admin.teachers.find((t) => t.id !== teacher.id && t.is_class_teacher
        && (c.stream_id ? t.assigned_stream_id === c.stream_id
          : t.assigned_stream_id === null && t.assigned_grade_id === c.grade_id));
      if (taken) {
        setMessage({ tone: 'error', text: `${teacherName(taken)} is already class teacher of ${c.label}. Unassign them first.` });
        return;
      }
    }
    await enqueue(
      { type: 'class_teacher', data: { teacher_id: teacher.id, ...classRef(c) } },
      c ? `${teacher.first_name}: class teacher of ${c.label}` : `${teacher.first_name}: no longer class teacher`,
    );
    setMessage({ tone: 'success', text: online ? 'Saved.' : 'Saved on this phone. It will upload when you are online.' });
  };

  // --- subject teaching (queued, works offline) ---
  const chosenClass = classes.find((c) => c.key === addClass);
  const allowed = chosenClass ? admin.valid_subjects[String(chosenClass.grade_id)] : undefined;
  const subjectOptions = chosenClass
    ? snapshot.subjects.filter((s) => !allowed || allowed.includes(s.id)).map((s) => ({ value: s.id, label: s.name }))
    : [];
  const current = chosenClass && addSubject !== null
    ? admin.subject_assignments.find((a) => a.subject_id === addSubject && a.stream_id === chosenClass.stream_id
      && a.grade_id === chosenClass.grade_id)
    : undefined;

  const assign = async () => {
    if (!chosenClass || addSubject === null) return;
    await enqueue(
      { type: 'subject_assignment', data: { teacher_id: teacher.id, subject_id: addSubject, ...classRef(chosenClass) } },
      `${teacher.first_name} teaches ${subjectName(addSubject)} in ${chosenClass.label}`,
    );
    setAddSubject(null);
    setMessage({ tone: 'success', text: online ? 'Subject assigned.' : 'Saved on this phone. It will upload when you are online.' });
  };

  const unassign = async (subjectId: number, gradeId: number | null, streamId: number | null) => {
    const label = classLabel(snapshot, gradeId, streamId);
    if (!(await confirm('Remove subject?', `${teacher.first_name} will no longer teach ${subjectName(subjectId)} in ${label}.`))) return;
    await enqueue(
      { type: 'subject_assignment', data: { subject_id: subjectId, remove: true, ...(streamId ? { stream_id: streamId } : { grade_id: gradeId }) } },
      `Remove ${subjectName(subjectId)} teacher for ${label}`,
    );
  };

  // --- account (online only) ---
  const save = async () => {
    setBusy(true);
    setFields({});
    setMessage(null);
    try {
      await runOnline((url, token) => api.updateTeacher(url, token, teacher.id, {
        first_name: first.trim(), last_name: last.trim(), role, ...(password ? { password } : {}),
      }));
      setPassword('');
      setMessage({ tone: 'success', text: password ? 'Saved. Share the new password with the teacher.' : 'Saved.' });
    } catch (e) {
      if (e instanceof api.ApiError && e.fields) setFields(e.fields);
      setMessage({ tone: 'error', text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!(await confirm('Remove teacher?', `${teacherName(teacher)} will lose access and their subject assignments will be removed.`))) return;
    setBusy(true);
    try {
      await runOnline((url, token) => api.deleteTeacher(url, token, teacher.id));
      router.back();
    } catch (e) {
      setMessage({ tone: 'error', text: (e as Error).message });
      setBusy(false);
    }
  };

  return (
    <Screen>
      <Stack.Screen options={{ title: teacherName(teacher) }} />
      <View style={{ gap: 2 }}>
        <Text style={{ fontSize: 22, fontWeight: '700', color: colors.text }}>{teacherName(teacher)}</Text>
        <Muted>{teacher.username}</Muted>
      </View>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}

      <Card>
        <Heading>Class teacher</Heading>
        <Chips
          options={[{ value: 'none', label: 'None' }, ...classes.map((c) => ({ value: c.key, label: c.label }))]}
          value={ctKey}
          onChange={setClassTeacher}
        />
      </Card>

      <Card>
        <Heading>Subjects taught</Heading>
        {!mine.length && <Muted>No subjects assigned yet.</Muted>}
        {mine.map((a) => (
          <View key={`${a.subject_id}-${a.grade_id}-${a.stream_id}`} style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
            <Text style={{ flex: 1, fontSize: 15, color: colors.text }}>
              {subjectName(a.subject_id)} · {classLabel(snapshot, a.grade_id, a.stream_id)}
            </Text>
            <Button title="Remove" variant="secondary" onPress={() => unassign(a.subject_id, a.grade_id, a.stream_id)} />
          </View>
        ))}
        <Muted>Add a subject: pick a class, then a subject.</Muted>
        <Chips options={classes.map((c) => ({ value: c.key, label: c.label }))} value={addClass}
          onChange={(k) => { setAddClass(k); setAddSubject(null); }} />
        {chosenClass && (subjectOptions.length
          ? <Chips options={subjectOptions} value={addSubject} onChange={setAddSubject} />
          : <Muted>No subjects are set up for this class.</Muted>)}
        {current && current.teacher_id !== teacher.id && (
          <Notice tone="warn">{nameOf(current.teacher_id)} teaches this now and will be replaced.</Notice>
        )}
        {current && current.teacher_id === teacher.id && <Muted>Already assigned.</Muted>}
        <Button title="Assign subject" icon="add" onPress={assign}
          disabled={!chosenClass || addSubject === null || current?.teacher_id === teacher.id} />
      </Card>

      <Card>
        <Heading>Account</Heading>
        <Field label="First name" value={first} onChangeText={setFirst} error={fields.first_name} />
        <Field label="Last name" value={last} onChangeText={setLast} error={fields.last_name} />
        <Muted>Role</Muted>
        <Chips options={ROLES} value={role} onChange={setRole} />
        {fields.role && <Notice tone="error">{fields.role}</Notice>}
        <Field label="New password (optional)" value={password} onChangeText={setPassword} secureTextEntry
          error={fields.password} autoCapitalize="none" />
        {!online && <Muted>Account changes need internet.</Muted>}
        <Button title="Save account" onPress={save} loading={busy} disabled={!online} />
        {session?.user.id !== undefined && (
          <Button title="Remove teacher" variant="danger" icon="trash-outline" onPress={remove} disabled={!online || busy} />
        )}
      </Card>
    </Screen>
  );
}
