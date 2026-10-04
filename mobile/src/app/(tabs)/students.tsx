import { router } from 'expo-router';
import { useMemo, useState } from 'react';
import { FlatList, Pressable, Text, TextInput, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Chips, colors, Empty, Muted, styles, SyncBanner } from '@/components/ui';
import { allClasses, classLabel, formatMoney, fullName, studentsInClass } from '@/lib/data';
import { useStore } from '@/lib/store';

export default function Students() {
  const { snapshot } = useStore();
  const [query, setQuery] = useState('');
  const [classKey, setClassKey] = useState<string>('all');

  const classes = useMemo(() => {
    if (!snapshot) return [];
    return allClasses(snapshot).filter((c) => studentsInClass(snapshot, c).length);
  }, [snapshot]);

  const balances = useMemo(() => {
    const map = new Map<number, number>();
    for (const f of snapshot?.fees ?? []) map.set(f.student_id, (map.get(f.student_id) ?? 0) + f.due - f.paid);
    return map;
  }, [snapshot]);

  const list = useMemo(() => {
    if (!snapshot) return [];
    const c = classes.find((x) => x.key === classKey);
    const base = c ? studentsInClass(snapshot, c) : snapshot.students;
    const q = query.trim().toLowerCase();
    if (!q) return base;
    return base.filter((s) => fullName(s).toLowerCase().includes(q) || s.admission_number.toLowerCase().includes(q));
  }, [snapshot, classes, classKey, query]);

  return (
    <SafeAreaView style={styles.screen} edges={['top', 'left', 'right']}>
      <SyncBanner />
      <View style={{ padding: 16, gap: 10 }}>
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder="Search name or admission no."
          placeholderTextColor="#94a3b8"
          style={styles.input}
        />
        <Chips
          options={[{ value: 'all', label: 'All' }, ...classes.map((c) => ({ value: c.key, label: c.label }))]}
          value={classKey}
          onChange={setClassKey}
        />
        <Muted>{list.length} learner(s)</Muted>
      </View>
      <FlatList
        data={list}
        keyExtractor={(s) => String(s.id)}
        initialNumToRender={20}
        ListEmptyComponent={<Empty>{snapshot ? 'No learners found.' : 'No data yet — sync once with internet.'}</Empty>}
        renderItem={({ item }) => {
          const bal = balances.get(item.id);
          return (
            <Pressable
              style={styles.listItem}
              onPress={() => router.push({ pathname: '/student/[id]', params: { id: String(item.id) } })}>
              <View style={styles.row}>
                <View style={{ flex: 1 }}>
                  <Text style={{ fontSize: 16, fontWeight: '600', color: colors.text }}>{fullName(item)}</Text>
                  <Muted>
                    {item.admission_number} · {snapshot ? classLabel(snapshot, item.grade_id, item.stream_id) : ''}
                  </Muted>
                </View>
                {bal !== undefined && (
                  <Text style={{ color: bal > 0 ? colors.danger : '#047857', fontWeight: '600' }}>
                    {bal > 0 ? formatMoney(bal) : 'Cleared'}
                  </Text>
                )}
              </View>
            </Pressable>
          );
        }}
      />
    </SafeAreaView>
  );
}
