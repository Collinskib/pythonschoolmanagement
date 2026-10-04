import { useMemo, useState } from 'react';
import { Text, View } from 'react-native';

import { Card, Chips, colors, Empty, Heading, Muted, Screen } from '@/components/ui';
import { allClasses, classLabel } from '@/lib/data';
import { useStore } from '@/lib/store';

const DAYS = ['MON', 'TUE', 'WED', 'THU', 'FRI'];
const DAY_LABELS: Record<string, string> = { MON: 'Mon', TUE: 'Tue', WED: 'Wed', THU: 'Thu', FRI: 'Fri' };

export default function Timetable() {
  const { snapshot, session } = useStore();
  const todayIdx = new Date().getDay() - 1;
  const [day, setDay] = useState(DAYS[todayIdx >= 0 && todayIdx < 5 ? todayIdx : 0]);
  const isTeacher = !!session?.user.teacher;
  const [filter, setFilter] = useState<string>(isTeacher ? 'mine' : 'all');

  const classOptions = useMemo(() => {
    if (!snapshot) return [];
    const used = new Set(snapshot.timetable.entries.map((e) => e.stream_id));
    return allClasses(snapshot).filter((c) => c.stream_id && used.has(c.stream_id));
  }, [snapshot]);

  if (!snapshot) return <Screen><Empty>No data yet — sync once with internet.</Empty></Screen>;
  const { periods, entries } = snapshot.timetable;

  const visible = entries.filter((e) => {
    if (e.day !== day) return false;
    if (filter === 'mine') return e.mine;
    if (filter === 'all') return true;
    return `s${e.stream_id}` === filter;
  });

  return (
    <Screen>
      <Heading>Timetable</Heading>
      {!entries.length ? (
        <Empty>No published timetable for the active term.</Empty>
      ) : (
        <>
          <Chips options={DAYS.map((d) => ({ value: d, label: DAY_LABELS[d] }))} value={day} onChange={setDay} />
          <Chips
            options={[
              ...(isTeacher ? [{ value: 'mine', label: 'My lessons' }] : []),
              { value: 'all', label: 'All classes' },
              ...classOptions.map((c) => ({ value: c.key, label: c.label })),
            ]}
            value={filter}
            onChange={setFilter}
          />
          {periods.map((p) => {
            const items = visible.filter((e) => e.period_id === p.id);
            if (!items.length && !p.is_break) return null;
            return (
              <Card key={p.id} style={{ gap: 6 }}>
                <Text style={{ fontWeight: '700', color: colors.text }}>
                  {p.start}–{p.end} · {p.name}
                </Text>
                {p.is_break && !items.length && <Muted>Break</Muted>}
                {items.map((e, i) => (
                  <View key={i}>
                    <Text style={{ fontSize: 15, color: colors.text }}>{e.subject}</Text>
                    <Muted>
                      {classLabel(snapshot, e.grade_id, e.stream_id)}
                      {e.teacher ? ` · ${e.teacher}` : ''}
                      {e.room ? ` · ${e.room}` : ''}
                    </Muted>
                  </View>
                ))}
              </Card>
            );
          })}
          {!visible.length && <Empty>No lessons on this day.</Empty>}
        </>
      )}
    </Screen>
  );
}
