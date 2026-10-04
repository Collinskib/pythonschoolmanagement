import { useMemo, useState } from 'react';
import { Pressable, Text, View } from 'react-native';

import { Button, Card, Chips, colors, Empty, Heading, Muted, Notice, Screen } from '@/components/ui';
import {
  ATTENDANCE_LABELS, attendanceClasses, fullName, localISODate, shiftISODate, studentsInClass, type ClassOption,
} from '@/lib/data';
import { useStore } from '@/lib/store';
import type { AttendanceStatus } from '@/lib/types';

const STATUSES: AttendanceStatus[] = ['P', 'A', 'L'];
const STATUS_COLORS: Record<AttendanceStatus, string> = { P: colors.success, A: colors.danger, L: '#f59e0b' };

function Sheet({ cls, date }: { cls: ClassOption; date: string }) {
  const { snapshot, enqueue } = useStore();
  const [overrides, setOverrides] = useState<Record<number, AttendanceStatus>>({});
  const [saved, setSaved] = useState(false);
  const students = useMemo(() => (snapshot ? studentsInClass(snapshot, cls) : []), [snapshot, cls]);
  const existing = useMemo(() => {
    const map = new Map<number, AttendanceStatus>();
    for (const [sid, d, st] of snapshot?.attendance ?? []) if (d === date) map.set(sid, st);
    return map;
  }, [snapshot, date]);
  const statusOf = (id: number) => overrides[id] ?? existing.get(id) ?? 'P';
  const alreadyTaken = students.some((s) => existing.has(s.id));

  if (!students.length) return <Empty>No learners in this class.</Empty>;

  const counts = STATUSES.map((st) => `${students.filter((s) => statusOf(s.id) === st).length} ${ATTENDANCE_LABELS[st]}`);

  const save = async () => {
    await enqueue(
      {
        type: 'attendance',
        data: { stream_id: cls.stream_id!, date, records: students.map((s) => ({ student_id: s.id, status: statusOf(s.id) })) },
      },
      `Attendance ${cls.label} ${date}`,
    );
    setOverrides({});
    setSaved(true);
  };

  return (
    <View style={{ gap: 10 }}>
      {alreadyTaken && <Notice tone="info">Attendance already recorded for this day. Changes will update it.</Notice>}
      <Muted>{counts.join(' · ')}</Muted>
      <Card style={{ padding: 0, gap: 0, overflow: 'hidden' }}>
        {students.map((s) => (
          <View key={s.id} style={{ flexDirection: 'row', alignItems: 'center', padding: 12, borderBottomWidth: 1, borderColor: colors.border }}>
            <Text style={{ flex: 1, fontSize: 15, color: colors.text }}>{fullName(s)}</Text>
            <View style={{ flexDirection: 'row', gap: 6 }}>
              {STATUSES.map((st) => {
                const active = statusOf(s.id) === st;
                return (
                  <Pressable
                    key={st}
                    accessibilityLabel={`${fullName(s)} ${ATTENDANCE_LABELS[st]}`}
                    onPress={() => {
                      setSaved(false);
                      setOverrides((o) => ({ ...o, [s.id]: st }));
                    }}
                    style={{
                      width: 40, height: 36, borderRadius: 8, alignItems: 'center', justifyContent: 'center',
                      backgroundColor: active ? STATUS_COLORS[st] : '#f1f5f9',
                    }}>
                    <Text style={{ fontWeight: '700', color: active ? '#fff' : colors.muted }}>{st}</Text>
                  </Pressable>
                );
              })}
            </View>
          </View>
        ))}
      </Card>
      {saved && <Notice tone="success">Saved on this phone. It uploads automatically when there is signal.</Notice>}
      <Button title="Save attendance" onPress={save} icon="save-outline" />
    </View>
  );
}

export default function Attendance() {
  const { snapshot } = useStore();
  const classes = useMemo(() => (snapshot ? attendanceClasses(snapshot) : []), [snapshot]);
  const [classKey, setClassKey] = useState<string | null>(null);
  const [date, setDate] = useState(localISODate());
  const today = localISODate();
  const cls = classes.find((c) => c.key === classKey) ?? classes[0];

  return (
    <Screen>
      <Heading>Take attendance</Heading>
      {!classes.length ? (
        <Empty>{snapshot ? 'You have no classes to take attendance for.' : 'No data yet — sync once with internet.'}</Empty>
      ) : (
        <>
          <Chips options={classes.map((c) => ({ value: c.key, label: c.label }))} value={cls?.key ?? null} onChange={setClassKey} />
          <View style={{ flexDirection: 'row', alignItems: 'center', gap: 10 }}>
            <Button title="‹" variant="secondary" onPress={() => setDate((d) => shiftISODate(d, -1))} />
            <Text style={{ flex: 1, textAlign: 'center', fontSize: 16, fontWeight: '600', color: colors.text }}>
              {date === today ? `Today (${date})` : date}
            </Text>
            <Button title="›" variant="secondary" disabled={date >= today} onPress={() => setDate((d) => shiftISODate(d, 1))} />
          </View>
          {cls && <Sheet key={`${cls.key}|${date}`} cls={cls} date={date} />}
        </>
      )}
    </Screen>
  );
}
