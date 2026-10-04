import { useMemo, useState } from 'react';
import { Text, TextInput, View } from 'react-native';

import { Button, Card, Chips, colors, Empty, Field, Heading, Muted, Notice, Screen, styles } from '@/components/ui';
import {
  assessmentsForGrade, fullName, markingClasses, studentsInClass, subjectsForClass, type ClassOption,
} from '@/lib/data';
import { useStore } from '@/lib/store';
import type { Assessment, Subject } from '@/lib/types';

const fmt = (n: number | null | undefined) => (n === null || n === undefined ? '' : String(n));

function Sheet({ cls, subject, assessment }: { cls: ClassOption; subject: Subject; assessment: Assessment }) {
  const { snapshot, serverTime, enqueue } = useStore();
  const students = useMemo(() => (snapshot ? studentsInClass(snapshot, cls) : []), [snapshot, cls]);
  const existing = useMemo(() => {
    const map = new Map<number, { score: number | null; max: number }>();
    for (const [sid, aid, subj, score, max] of snapshot?.marks ?? []) {
      if (aid === assessment.id && subj === subject.id) map.set(sid, { score, max });
    }
    return map;
  }, [snapshot, assessment.id, subject.id]);
  const cfg = assessment.max_scores[String(subject.id)];
  const initialMax = cfg?.max ?? existing.values().next().value?.max ?? 100;
  const [maxScore, setMaxScore] = useState(String(initialMax));
  const [inputs, setInputs] = useState<Record<number, string>>({});
  const [message, setMessage] = useState<{ tone: 'success' | 'error'; text: string } | null>(null);

  if (cfg?.multi) {
    return <Notice tone="warn">{subject.name} uses multi-paper entry for this assessment. Please enter it on the web portal.</Notice>;
  }
  if (!students.length) return <Empty>No learners in this class.</Empty>;

  const valueOf = (id: number) => inputs[id] ?? fmt(existing.get(id)?.score);
  const max = Number(maxScore);
  const invalid = (raw: string) => {
    if (raw.trim() === '') return false;
    const n = Number(raw);
    return Number.isNaN(n) || (n !== -1 && (n < 0 || n > max));
  };

  const save = async () => {
    setMessage(null);
    if (!Number.isInteger(max) || max <= 0) {
      setMessage({ tone: 'error', text: "Enter a valid 'Out of' value." });
      return;
    }
    const bad = students.filter((s) => invalid(valueOf(s.id)));
    if (bad.length) {
      setMessage({ tone: 'error', text: `Scores must be between 0 and ${max} (use -1 for absent). Check ${fullName(bad[0])}.` });
      return;
    }
    const maxChanged = max !== initialMax;
    const changed = students.filter((s) => maxChanged || (inputs[s.id] !== undefined && inputs[s.id].trim() !== fmt(existing.get(s.id)?.score)));
    if (!changed.length) {
      setMessage({ tone: 'error', text: 'No changes to save.' });
      return;
    }
    await enqueue(
      {
        type: 'marks',
        data: {
          assessment_id: assessment.id,
          subject_id: subject.id,
          max_score: max,
          synced_at: serverTime,
          scores: changed.map((s) => {
            const raw = valueOf(s.id).trim();
            return { student_id: s.id, score: raw === '' ? null : Number(raw) };
          }),
        },
      },
      `Marks ${subject.name} · ${assessment.name} · ${cls.label}`,
    );
    setInputs({});
    setMessage({ tone: 'success', text: `${changed.length} mark(s) saved on this phone. They upload automatically when there is signal.` });
  };

  return (
    <View style={{ gap: 10 }}>
      <Field label="Out of" value={maxScore} onChangeText={setMaxScore} keyboardType="number-pad" />
      <Muted>Leave blank for no mark. Enter -1 for absent.</Muted>
      <Card style={{ padding: 0, gap: 0, overflow: 'hidden' }}>
        {students.map((s) => {
          const raw = valueOf(s.id);
          return (
            <View key={s.id} style={{ flexDirection: 'row', alignItems: 'center', padding: 10, borderBottomWidth: 1, borderColor: colors.border, gap: 10 }}>
              <View style={{ flex: 1 }}>
                <Text style={{ fontSize: 15, color: colors.text }}>{fullName(s)}</Text>
                <Muted>{s.admission_number}</Muted>
              </View>
              <TextInput
                value={raw}
                accessibilityLabel={`Score for ${fullName(s)}`}
                onChangeText={(v) => setInputs((i) => ({ ...i, [s.id]: v }))}
                keyboardType="numbers-and-punctuation"
                style={[styles.input, { width: 80, textAlign: 'center' }, invalid(raw) && { borderColor: colors.danger }]}
              />
            </View>
          );
        })}
      </Card>
      {message && <Notice tone={message.tone}>{message.text}</Notice>}
      <Button title="Save marks" onPress={save} icon="save-outline" />
    </View>
  );
}

export default function Marks() {
  const { snapshot } = useStore();
  const classes = useMemo(() => (snapshot ? markingClasses(snapshot) : []), [snapshot]);
  const [classKey, setClassKey] = useState<string | null>(null);
  const [subjectId, setSubjectId] = useState<number | null>(null);
  const [assessmentId, setAssessmentId] = useState<number | null>(null);

  const cls = classes.find((c) => c.key === classKey) ?? classes[0];
  const subjects = snapshot && cls ? subjectsForClass(snapshot, cls) : [];
  const subject = subjects.find((s) => s.id === subjectId) ?? subjects[0];
  const assessments = snapshot && cls ? assessmentsForGrade(snapshot, cls.grade_id) : [];
  const assessment = assessments.find((a) => a.id === assessmentId) ?? assessments[0];

  return (
    <Screen>
      <Heading>Enter marks</Heading>
      {snapshot?.active_term && <Muted>{snapshot.active_term.name} {snapshot.active_term.year}</Muted>}
      {!classes.length ? (
        <Empty>{snapshot ? 'You have no subjects assigned to enter marks for.' : 'No data yet — sync once with internet.'}</Empty>
      ) : (
        <>
          <Muted>Class</Muted>
          <Chips options={classes.map((c) => ({ value: c.key, label: c.label }))} value={cls?.key ?? null} onChange={setClassKey} />
          <Muted>Subject</Muted>
          <Chips options={subjects.map((s) => ({ value: s.id, label: s.name }))} value={subject?.id ?? null} onChange={setSubjectId} />
          <Muted>Assessment</Muted>
          {assessments.length ? (
            <Chips options={assessments.map((a) => ({ value: a.id, label: a.name }))} value={assessment?.id ?? null} onChange={setAssessmentId} />
          ) : (
            <Notice tone="info">No assessments for this class in the active term.</Notice>
          )}
          {cls && subject && assessment && (
            <Sheet key={`${cls.key}|${subject.id}|${assessment.id}`} cls={cls} subject={subject} assessment={assessment} />
          )}
        </>
      )}
    </Screen>
  );
}
