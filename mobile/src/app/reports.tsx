import { randomUUID } from 'expo-crypto';
import { useEffect, useMemo, useState } from 'react';
import { Pressable, Text, View } from 'react-native';

import { Button, Card, Chips, colors, confirm, Empty, Field, Heading, Muted, Notice, Screen, styles } from '@/components/ui';
import * as api from '@/lib/api';
import { classLabel, fullName, reportClasses, timeAgo } from '@/lib/data';
import { deleteReportFile, openReportFile, saveReportFile } from '@/lib/reportFiles';
import { getJSON, setJSON } from '@/lib/storage';
import { useStore } from '@/lib/store';

interface SavedReport {
  id: string;
  title: string;
  subtitle: string;
  created_at: string;
  size: number;
}

const INDEX_KEY = 'reports';
const SYSTEMS = [
  { value: 'CBC' as const, label: 'CBC' },
  { value: '844' as const, label: '8-4-4' },
];

export default function Reports() {
  const { snapshot, online, runOnline } = useStore();
  const [saved, setSaved] = useState<SavedReport[]>([]);
  const classes = useMemo(() => (snapshot ? reportClasses(snapshot) : []), [snapshot]);
  const [mode, setMode] = useState<'class' | 'learner'>(classes.length ? 'class' : 'learner');
  const [classKey, setClassKey] = useState<string | null>(classes[0]?.key ?? null);
  const [query, setQuery] = useState('');
  const [studentId, setStudentId] = useState<number | null>(null);
  const assessments = useMemo(() => (snapshot?.assessments ?? []).filter((a) => !a.pending), [snapshot]);
  const [assessmentId, setAssessmentId] = useState<number | null>(assessments[0]?.id ?? null);
  const [system, setSystem] = useState<'CBC' | '844'>('CBC');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: 'success' | 'error' | 'info'; text: string } | null>(null);

  useEffect(() => {
    getJSON<SavedReport[]>(INDEX_KEY).then((list) => setSaved(list ?? []));
  }, []);

  const persist = async (list: SavedReport[]) => {
    setSaved(list);
    await setJSON(INDEX_KEY, list);
  };

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!snapshot || !q) return [];
    return snapshot.students
      .filter((s) => `${fullName(s)} ${s.admission_number}`.toLowerCase().includes(q))
      .slice(0, 8);
  }, [snapshot, query]);

  if (!snapshot) return <Screen><Empty>Connect once to download school data.</Empty></Screen>;

  const student = snapshot.students.find((s) => s.id === studentId);
  const chosenClass = classes.find((c) => c.key === classKey);
  const assessment = assessments.find((a) => a.id === assessmentId);
  const ready = !!assessment && (mode === 'class' ? !!chosenClass : !!student);

  const download = async () => {
    if (!assessment || !ready) return;
    const params: api.ReportCardParams = { assessment_id: assessment.id, system };
    let title: string;
    if (mode === 'class' && chosenClass) {
      if (chosenClass.stream_id) params.stream_id = chosenClass.stream_id;
      else params.grade_id = chosenClass.grade_id;
      title = `Report cards · ${chosenClass.label}`;
    } else {
      params.student_id = student!.id;
      title = `Report card · ${fullName(student!)} (${classLabel(snapshot, student!.grade_id, student!.stream_id)})`;
    }
    setBusy(true);
    setMessage({ tone: 'info', text: 'Building the report on the server… this can take a minute for a whole class.' });
    try {
      const data = await runOnline((url, token) => api.downloadReportCard(url, token, params));
      const id = randomUUID();
      await saveReportFile(id, data);
      const subtitle = `${assessment.name} · ${system === '844' ? '8-4-4' : 'CBC'}`;
      await persist([{ id, title, subtitle, created_at: new Date().toISOString(), size: data.byteLength }, ...saved]);
      setMessage({ tone: 'success', text: 'Saved on this phone. You can open or share it any time, even offline.' });
    } catch (e) {
      setMessage({ tone: 'error', text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const open = async (r: SavedReport) => {
    try {
      await openReportFile(r.id, r.title);
    } catch (e) {
      setMessage({ tone: 'error', text: (e as Error).message });
    }
  };

  const remove = async (r: SavedReport) => {
    if (!(await confirm('Delete from phone?', `${r.title} will be removed from this phone. You can download it again later.`))) return;
    await deleteReportFile(r.id).catch(() => {});
    await persist(saved.filter((x) => x.id !== r.id));
  };

  return (
    <Screen>
      <Card>
        <Heading>Download report cards</Heading>
        <Muted>The same PDF report cards as the website. Download while you have signal, then open, print or share them offline.</Muted>
        {classes.length > 0 && (
          <Chips options={[{ value: 'class', label: 'Whole class' }, { value: 'learner', label: 'One learner' }]}
            value={mode} onChange={(v) => setMode(v as 'class' | 'learner')} />
        )}
        {mode === 'class' ? (
          <Chips options={classes.map((c) => ({ value: c.key, label: c.label }))} value={classKey} onChange={setClassKey} />
        ) : (
          <View style={{ gap: 6 }}>
            <Field label="Find learner" value={query} onChangeText={setQuery} placeholder="Name or admission number" />
            {matches.map((s) => (
              <Pressable key={s.id} accessibilityRole="button" onPress={() => { setStudentId(s.id); setQuery(''); }}
                style={[styles.listItem, { borderWidth: 1, borderRadius: 10 }]}>
                <Text style={{ color: colors.text }}>{fullName(s)} · {s.admission_number} · {classLabel(snapshot, s.grade_id, s.stream_id)}</Text>
              </Pressable>
            ))}
            {student && <Muted>Selected: {fullName(student)} ({classLabel(snapshot, student.grade_id, student.stream_id)})</Muted>}
          </View>
        )}
        <Muted>Assessment</Muted>
        {assessments.length
          ? <Chips options={assessments.map((a) => ({ value: a.id, label: a.name }))} value={assessmentId} onChange={setAssessmentId} />
          : <Muted>No assessments this term.</Muted>}
        <Muted>Grading system</Muted>
        <Chips options={SYSTEMS} value={system} onChange={setSystem} />
        {message && <Notice tone={message.tone}>{message.text}</Notice>}
        {!online && <Notice tone="warn">You are offline. Downloading a new report needs internet; saved reports below still open.</Notice>}
        <Button title="Download PDF" icon="download-outline" onPress={download} loading={busy} disabled={!online || !ready} />
      </Card>

      <Heading>Saved on this phone</Heading>
      {!saved.length && <Empty>No reports downloaded yet.</Empty>}
      {saved.map((r) => (
        <Card key={r.id}>
          <Text style={{ fontSize: 16, fontWeight: '600', color: colors.text }}>{r.title}</Text>
          <Muted>{r.subtitle} · {Math.max(1, Math.round(r.size / 1024))} KB · downloaded {timeAgo(r.created_at)}</Muted>
          <View style={{ flexDirection: 'row', gap: 8, flexWrap: 'wrap' }}>
            <Button title="Open / share" icon="open-outline" onPress={() => open(r)} />
            <Button title="Delete" variant="secondary" onPress={() => remove(r)} />
          </View>
        </Card>
      ))}
    </Screen>
  );
}
